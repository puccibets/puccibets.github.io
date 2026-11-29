"use strict";

const form = document.querySelector("form");
const status = document.getElementById("search-status");
const results = document.getElementById("search-results");
const more = document.getElementById("more-results");
const params = new URLSearchParams(location.search);
const batchSize = 50;
let matches = [];
let shown = 0;

for (const name of ["q", "year", "month", "type"]) {
  const field = form.elements[name];
  if (params.has(name)) {
    field.value = params.get(name);
    if (!field.value && field.tagName === "SELECT") field.selectedIndex = 0;
  }
}

async function fetchData(path) {
  const response = await fetch(path);
  if (!response.ok) throw new Error("Could not load " + path);
  return response;
}

async function loadCaptures(year, month) {
  if (year || month) {
    const manifest = await (await fetchData("/data/manifest.json")).json();
    const selectedMonths = manifest.months.filter(entry =>
      entry.month !== "undated" &&
      (!year || entry.month.startsWith(year + "-")) &&
      (!month || entry.month.endsWith("-" + month))
    );
    const batches = await Promise.all(
      selectedMonths.map(async entry => (await fetchData(entry.json)).json())
    );
    return batches.flat();
  }
  const text = await (await fetchData("/data/all-tweets.jsonl")).text();
  return text.trimEnd().split("\n").filter(Boolean).map(line => JSON.parse(line));
}

function createMedia(row) {
  const gallery = document.createElement("div");
  gallery.className = "archive-media";
  row.media.forEach((url, index) => {
    const attachment = document.createElement("div");
    attachment.className = "attachment";
    const link = document.createElement("a");
    link.href = url;
    link.textContent = "Open attachment " + (index + 1);
    const kind = row.media_types?.[url];
    if (kind === "image") {
      const image = document.createElement("img");
      image.src = url;
      image.alt = "Archived image " + (index + 1);
      image.loading = "lazy";
      image.decoding = "async";
      link.replaceChildren(image);
    } else if (kind === "video") {
      const video = document.createElement("video");
      video.src = url;
      video.controls = true;
      video.playsInline = true;
      video.preload = "none";
      attachment.append(video);
    }
    attachment.append(link);
    gallery.append(attachment);
  });
  return gallery;
}

function createResult(row) {
  const article = document.createElement("article");
  const title = document.createElement("h2");
  const captureLink = document.createElement("a");
  captureLink.href = row.capture_url;
  captureLink.textContent = row.handle ? row.author + " @" + row.handle : row.author;
  title.append(captureLink);

  const meta = document.createElement("p");
  meta.className = "meta";
  const label = row.source_conflict ? "Recorded publication time" : "Published";
  if (row.created_at) {
    const time = document.createElement("time");
    time.dateTime = row.created_at;
    time.textContent = row.created_at.slice(0, 19).replace("T", " ") + " UTC";
    meta.append(label + " ", time);
  } else {
    meta.textContent = label + " unknown";
  }

  const text = document.createElement("div");
  text.className = "tweet-text";
  text.textContent = row.text || "No text in this capture.";
  article.append(title, meta, text);
  if (row.media.length) article.append(createMedia(row));
  return article;
}

function showMore() {
  const batch = matches.slice(shown, shown + batchSize);
  const cards = batch.map(createResult);
  results.append(...cards);
  shown += batch.length;
  if (shown > batchSize && cards.length) cards[0].querySelector("a").focus();
  more.hidden = shown >= matches.length;
  status.textContent = matches.length
    ? "Showing " + shown + " of " + matches.length + " matching captures."
    : "No captures match these filters.";
}

async function search() {
  status.textContent = "Searching archived tweets…";
  const fields = new FormData(form);
  const terms = fields.get("q").trim().toLowerCase().split(/\s+/).filter(Boolean);
  const type = fields.get("type");
  try {
    const rows = await loadCaptures(fields.get("year"), fields.get("month"));
    matches = rows.filter(row => {
      if (type === "media" ? !row.media.length : type && type !== row.type) return false;
      const haystack = (row.text + "\n" + row.author + "\n@" + row.handle).toLowerCase();
      return terms.every(term => haystack.includes(term));
    });
    showMore();
  } catch (error) {
    console.error(error);
    status.textContent = "Search could not load the archive data. Try submitting again.";
  }
}

more.addEventListener("click", showMore);
if (["q", "year", "month", "type"].some(name => params.has(name))) search();
