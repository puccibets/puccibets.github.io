#!/usr/bin/env python3
"""Generate a static view of the tweet records in this site repository."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from html import escape
import calendar
import json
from mimetypes import guess_type
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
EPOCH = datetime(2010, 11, 4, 1, 42, 54, 657000, tzinfo=timezone.utc)
URI_SAFE = "!~*'()"


def date(value):
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                return parsed.astimezone(timezone.utc)
        except ValueError:
            pass
    return None


def iso(value):
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z") if value else None


def tweet_id(value):
    value = str(value)
    return value if re.fullmatch(r"[0-9]{1,20}", value) else None


def web_url(value):
    if isinstance(value, str):
        try:
            parsed = urlsplit(value)
            if parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username and not parsed.password:
                return value
        except ValueError:
            pass
    return None


def media_kind(url, local=None):
    if local:
        with local.open("rb") as image:
            header = image.read(32)
        if (header.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a"))
                or (header.startswith(b"RIFF") and header[8:12] == b"WEBP")):
            return "image"
        if header[4:8] == b"ftyp":
            return "image" if header[8:12] in {b"avif", b"avis"} else "video"
        if header.startswith(b"\x1a\x45\xdf\xa3"):
            return "video"
    mime, _ = guess_type(urlsplit(url).path)
    category = mime.partition("/")[0] if mime else ""
    return category if category in {"image", "video"} else "file"


def media_items(raw, path):
    items = {}
    for field in ("images", "videos"):
        for value in raw.get(field) or []:
            if web_url(value):
                items[value] = media_kind(value)
            elif isinstance(value, str):
                local = (path.parent / value).resolve()
                if local.is_relative_to(ROOT / "tweet_archive") and local.is_file():
                    url = "/" + quote(local.relative_to(ROOT).as_posix())
                    items[url] = media_kind(url, local)
    for media in raw.get("mediaSources") or raw.get("media") or []:
        if isinstance(media, dict):
            candidates = [media.get("url")]
            candidates.extend(variant.get("url") for variant in media.get("variants", []) if isinstance(variant, dict))
        else:
            candidates = [media]
        for item in candidates:
            if url := web_url(item):
                items.setdefault(url, media_kind(url))
    return items


def normalize(path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    id_ = tweet_id(raw.get("id"))
    if not id_:
        raise ValueError(f"Invalid tweet ID in {path.relative_to(ROOT)}")
    source = path.relative_to(ROOT).as_posix()
    original = web_url(raw.get("original_url") or raw.get("url"))
    source_parts = urlsplit(original).path.split("/") if original else []
    has_status = len(source_parts) > 3 and source_parts[2] == "status"
    handle = (raw.get("authorHandle") or raw.get("handle") or raw.get("userSlug") or "").lstrip("@")
    standard_folder = path.parent.name == id_ or path.parent.name.startswith(id_ + "_")
    conflict = not standard_folder or (has_status and (
        source_parts[3] != id_ or (handle and source_parts[1].lower() != handle.lower())
    ))
    recorded = date(raw.get("timestamp"))
    created = date(raw.get("created_at") or raw.get("createdAt"))
    date_source = "recorded" if created else None
    if not created and not conflict and 10**14 <= int(id_) < 2**64:
        created = EPOCH + timedelta(milliseconds=int(id_) >> 22)
        date_source = "snowflake"
    if not created and recorded:
        created, date_source = recorded, "recorded"

    reply = tweet_id(raw.get("reply_to") or raw.get("parentId"))
    quoted = tweet_id(raw.get("quote_id") or raw.get("quoteId"))
    conversation = tweet_id(raw.get("conversation_id") or raw.get("conversationId"))
    kind = raw.get("type")
    if kind not in {"original", "reply", "quote", "repost", "unknown"}:
        if raw.get("isRetweet"):
            kind = "repost"
        elif reply or (conversation and conversation != id_):
            kind = "reply"
        elif quoted:
            kind = "quote"
        else:
            kind = "unknown" if conflict else "original"
    fragment = "capture-" + quote(source, safe=URI_SAFE)
    attachments = media_items(raw, path)
    return {
        "id": id_,
        "author": raw.get("authorName") or raw.get("author") or handle or "Unknown author",
        "handle": handle,
        "created_at": iso(created),
        "created_at_source": date_source,
        "recorded_timestamp": iso(recorded),
        "archived_at": iso(date(raw.get("archived_at") or raw.get("capturedAt"))),
        "text": raw.get("text") or "",
        "original_url": original,
        "archive_url": f"/tweet/{id_}/",
        "capture_url": f"/tweet/{id_}/#{quote(fragment, safe=URI_SAFE)}",
        "source_json": "/" + quote(source),
        "source_conflict": bool(conflict),
        "type": kind,
        "reply_to": reply,
        "quote_id": quoted,
        "conversation_id": conversation,
        "media": list(attachments),
        "media_types": attachments,
        "likes": raw.get("likes", raw.get("likeCount")),
        "retweets": raw.get("retweets", raw.get("retweetCount")),
        "possibly_truncated": raw.get("possiblyTruncated"),
    }


def json_text(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def link(url, label):
    return f'<a href="{escape(url)}">{escape(label)}</a>'


def month_key(row):
    return row["created_at"][:7] if row["created_at"] else "undated"


def month_label(month):
    if month == "undated":
        return "Undated"
    year, number = month.split("-")
    return f"{calendar.month_name[int(number)]} {year}"


def month_path(month):
    return "/archive/" + month.replace("-", "/") + ".html"


def date_markup(value):
    return f'<time datetime="{value}">{value[:10]} {value[11:19]} UTC</time>' if value else "unknown"


def page(site, title, route, body, structured=None, script=False):
    metadata = ""
    if structured:
        data = json_text(structured).replace("<", "\\u003c")
        metadata = f'<script type="application/ld+json">{data}</script>'
    javascript = '<script src="/archive_assets/search.js" defer></script>' if script else ""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} | {escape(site["name"])} Archive</title>
<link rel="canonical" href="{escape(site["origin"] + route)}">
<link rel="stylesheet" href="/archive_assets/archive.css">
{metadata}
{javascript}
</head>
<body>
<nav aria-label="Archive navigation"><a href="/">Home</a> <a href="/archive/">Browse by month</a> <a href="/search/">Search tweets</a> <a href="/archive/#downloads">Downloads</a></nav>
<main>
<h1>{escape(title)}</h1>
{body}
</main>
</body>
</html>
"""


def media_gallery(items):
    if not items:
        return ""
    attachments = []
    for index, (url, kind) in enumerate(items.items(), 1):
        src = escape(url)
        label = f"Open attachment {index}"
        if kind == "image":
            content = (f'<a href="{src}"><img src="{src}" alt="Archived image {index}" '
                       'loading="lazy" decoding="async"></a>')
        elif kind == "video":
            content = f'<video src="{src}" controls playsinline preload="none"></video>{link(url, label)}'
        else:
            content = link(url, label)
        attachments.append(f'<div class="attachment">{content}</div>')
    return f'<div class="archive-media">{"".join(attachments)}</div>'


def article(row, known_ids, detail=False, primary=False):
    author = row["author"] + (f" @{row['handle']}" if row["handle"] else "")
    heading = escape(author) if detail else link(row["capture_url"], author)
    fragment = unquote(urlsplit(row["capture_url"]).fragment)
    attributes = f' id="{escape(fragment)}"' if detail else ""
    label = "Recorded publication time" if row["source_conflict"] else "Published"
    post_date = f'{label} {date_markup(row["created_at"])}'
    capture_date = f' · Captured {date_markup(row["archived_at"])}' if row["archived_at"] else ""
    text = escape(row["text"]) if row["text"] else "No text in this capture."
    links = [link(row["archive_url"], "Permalink") if primary else link(row["capture_url"], "Capture link")]
    if row["original_url"]:
        original_label = "Stored source URL" if row["source_conflict"] else "Original on X"
        links.append(link(row["original_url"], original_label))
    for field, label in (("reply_to", "Reply to"), ("quote_id", "Quotes")):
        target = row[field]
        if target and target != row["id"]:
            target_url = f"/tweet/{target}/" if target in known_ids else f"https://x.com/i/web/status/{target}"
            links.append(link(target_url, f"{label} {target}"))
    if detail:
        links.append(link(row["source_json"], "Source JSON"))
    return (f'<article{attributes}><h2>{heading}</h2><p class="meta">{post_date}{capture_date}</p>'
            f'<div class="tweet-text">{text}</div>{media_gallery(row["media_types"])}'
            f'<p class="links">{" · ".join(links)}</p></article>')


def search_form(months):
    years = sorted({month[:4] for month in months if month != "undated"}, reverse=True)
    year_options = "".join(f'<option>{year}</option>' for year in years)
    month_options = "".join(f'<option value="{i:02}">{calendar.month_name[i]}</option>' for i in range(1, 13))
    return f"""
<form action="/search/" method="get">
  <label class="keyword">Keywords <input type="search" name="q" placeholder="Tweet text, author, or handle"></label>
  <label>Year <select name="year"><option value="">All years</option>{year_options}</select></label>
  <label>Month <select name="month"><option value="">All months</option>{month_options}</select></label>
  <label>Type <select name="type">
    <option value="">All tweets</option><option value="original">Original tweets</option>
    <option value="reply">Replies</option><option value="quote">Quotes</option>
    <option value="repost">Reposts</option><option value="media">Tweets with media</option>
  </select></label>
  <button type="submit">Search</button>
</form>
<noscript><p>Keyword search requires JavaScript. <a href="/archive/">Browse by month</a> to read the archive.</p></noscript>
<p id="search-status" role="status"></p>
<div id="search-results"></div>
<button id="more-results" type="button" hidden>Show more results</button>
"""


def primary_capture(captures):
    # Prefer an attributable capture with a recorded date close to the tweet's publication time.
    def rank(row):
        recorded, created = date(row["recorded_timestamp"]), date(row["created_at"])
        distance = abs((recorded - created).total_seconds()) if recorded and created else float("inf")
        return row["source_conflict"], not row["text"], distance
    return min(captures, key=rank)


def build(site):
    paths = sorted((ROOT / "tweet_archive").glob("*/tweets/*/tweet.json"))
    if not paths:
        raise ValueError("No source tweet records found")
    rows = [normalize(path) for path in paths]
    rows.sort(key=lambda row: row["created_at"] or "", reverse=True)
    months, tweets = defaultdict(list), defaultdict(list)
    for row in rows:
        months[month_key(row)].append(row)
        tweets[row["id"]].append(row)
    routes = ["/", "/archive/", "/search/"]
    files = {}
    inventory = []
    month_list = []
    for month, records in months.items():
        label, route = month_label(month), month_path(month)
        data_path = f"/data/{month}"
        downloads = f'{link(data_path + ".json", "JSON")} · {link(data_path + ".txt", "Plain text")}'
        month_list.append(f"<li>{link(route, label)} ({len(records)})</li>")
        inventory.append({"month": month, "count": len(records), "html": route,
                          "json": data_path + ".json", "text": data_path + ".txt"})
        body = f"<p>{len(records)} archived captures · {downloads}</p>\n"
        body += "\n".join(article(row, tweets) for row in records)
        files[route.lstrip("/")] = page(site, label, route, body)
        files[f"data/{month}.json"] = json_text(records)
        files[f"data/{month}.txt"] = label + "\n\n" + "\n\n".join(
            f'{row["created_at"] or "Unknown publication time"} | {row["author"]} (@{row["handle"]})\n'
            f'{row["text"]}\nArchive: {site["origin"]}{row["capture_url"]}\n'
            f'{"Stored source" if row["source_conflict"] else "Original"}: {row["original_url"] or "Unknown"}\n'
            f'Captured: {row["archived_at"] or "Unknown"}'
            for row in records)
        routes.append(route)
    for id_, captures in tweets.items():
        primary = primary_capture(captures)
        route = primary["archive_url"]
        month = month_key(primary)
        body = f"<p>{link(month_path(month), month_label(month))}</p>"
        body += article(primary, tweets, detail=True, primary=True)
        alternatives = [row for row in captures if row is not primary]
        if alternatives:
            body += '<section aria-label="Additional captures"><h2>Additional captures</h2>'
            body += "\n".join(article(row, tweets, detail=True) for row in alternatives) + "</section>"
        structured = {
            "@context": "https://schema.org", "@type": "SocialMediaPosting",
            "identifier": id_, "url": site["origin"] + route, "articleBody": primary["text"],
            "author": {"@type": "Person", "name": primary["author"], "alternateName": primary["handle"]},
        }
        if primary["created_at"] and not primary["source_conflict"]:
            structured["datePublished"] = primary["created_at"]
        if primary["original_url"] and not primary["source_conflict"]:
            structured["sameAs"] = primary["original_url"]
        files[f"tweet/{id_}/index.html"] = page(site, f'{primary["author"]} · Tweet {id_}', route, body, structured)
        routes.append(route)
    archive_body = f"""<p>{len(tweets)} tweet IDs and {len(rows)} captures. Months use publication time in UTC.</p>
<ul class="months">{"".join(month_list)}</ul>
<section id="downloads"><h2>Downloads</h2><ul>
<li><a href="/data/manifest.json">Archive manifest and monthly exports</a></li>
<li><a href="/data/all-tweets.jsonl">All captures (JSON Lines)</a></li>
<li><a href="/llms.txt">Archive guide for automated readers</a></li>
</ul></section>
<section><h2>Recent tweets</h2>{"".join(article(row, tweets) for row in rows[:5])}</section>"""
    files["archive/index.html"] = page(site, f'{site["name"]} Tweet Archive', "/archive/", archive_body)
    files["search/index.html"] = page(site, "Search archived tweets", "/search/", search_form(months), script=True)
    files["data/manifest.json"] = json.dumps({
        "version": 1, "title": f'{site["name"]} Tweet Archive', "base_url": site["origin"],
        "tweet_count": len(tweets), "capture_count": len(rows),
        "all_tweets": "/data/all-tweets.jsonl", "months": inventory,
    }, ensure_ascii=False, indent=2)
    files["data/all-tweets.jsonl"] = "\n".join(map(json_text, rows))
    files["llms.txt"] = f"""# {site["name"]} Tweet Archive

> A static archive of captured public tweets. Read the monthly HTML directly or use the exports.

- [Browse by month]({site["origin"]}/archive/)
- [Archive manifest and monthly JSON and text exports]({site["origin"]}/data/manifest.json)
- [All captures in JSON Lines]({site["origin"]}/data/all-tweets.jsonl)
- [Sitemap]({site["origin"]}/sitemap.xml)

Cite archive_url for the primary capture at /tweet/{{id}}/ or capture_url for the exact capture.
Dates use UTC. created_at is publication time and archived_at is capture time.
created_at_source identifies Snowflake-derived or recorded dates. recorded_timestamp retains the original ingest timestamp field.
source_conflict flags nonstandard capture folders or mismatches with the stored source URL. Treat those dates and attributions as recorded.
type uses available reply, quote, and repost metadata. The original type can include legacy records with no relationship metadata.
Missing optional values are null. Media paths beginning with / are relative to this site's origin.
"""
    files["robots.txt"] = f'User-agent: *\nAllow: /\nSitemap: {site["origin"]}/sitemap.xml'
    urlset = ElementTree.Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
    for route in routes:
        ElementTree.SubElement(ElementTree.SubElement(urlset, "url"), "loc").text = site["origin"] + route
    ElementTree.indent(urlset)
    files["sitemap.xml"] = ElementTree.tostring(urlset, encoding="utf-8", xml_declaration=True).decode()
    return files, len(rows), len(tweets)


def write_files(files):
    for relative, content in files.items():
        path = ROOT / relative
        text = content.rstrip("\n") + "\n"
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temp:
            tmp_path = Path(temp.name)
            try:
                temp.write(text)
                temp.close()
                tmp_path.chmod(0o644)
                os.replace(tmp_path, path)
            finally:
                tmp_path.unlink(missing_ok=True)
    # Prune only routes owned by the generator.
    for pattern in ("archive/[0-9][0-9][0-9][0-9]/[0-9][0-9].html", "archive/undated.html",
                    "tweet/[0-9]*/index.html", "data/????-??.json", "data/????-??.txt",
                    "data/undated.json", "data/undated.txt"):
        for path in ROOT.glob(pattern):
            if path.relative_to(ROOT).as_posix() not in files:
                path.unlink()


if __name__ == "__main__":
    config = json.loads((ROOT / "archive_assets" / "site.json").read_text(encoding="utf-8"))
    outputs, captures, count = build(config)
    write_files(outputs)
    print(f'Generated {config["name"]} archive for {count} tweet IDs and {captures} captures.')
