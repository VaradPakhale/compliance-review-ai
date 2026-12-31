// Draws the page. All text goes in through textContent, so a document can never add HTML.

import * as api from "./api.js";

const MAX_BYTES = 400_000; // 100,000 characters of up to 4 bytes. The API checks the exact limit.

const $ = (id) => document.getElementById(id);

let review = null; // the review data on screen
let selected = null; // the number of the selected flag
let uploading = false;
let deciding = false;
const analysing = new Set(); // ids of documents the AI is working on
let lookingUp = null; // the id of the document whose past decisions are being loaded

// --- Small helpers ---

function make(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function setText(id, text) {
  $(id).textContent = text;
  $(id).hidden = !text;
}

/** True if the mouse was selecting text to copy, not clicking. A key press has detail 0. */
const isSelecting = (event) => event.detail > 0 && !getSelection().isCollapsed;

/** Return the nodes of a list of names and values. */
const makeLines = (lines) =>
  lines.flatMap(([name, value]) => [make("dt", "", name), make("dd", "", value)]);

const TYPE_NAMES = {
  INVESTMENT_AGREEMENT: "investment agreement",
  ACCOUNT_AGREEMENT: "account agreement",
  NEWSLETTER: "newsletter",
  BROCHURE: "brochure",
  OTHER: "other",
};

const capital = (text) => text[0].toUpperCase() + text.slice(1);

const showTime = (iso) =>
  new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

// The address holds only the random document id, so Back and reload work.
const openId = () => location.hash.slice(1);

/** Ask a yes or no question. Escape and Cancel both mean no. */
function ask(title, text, yes) {
  const dialog = $("dialog");
  $("dialog-title").textContent = title;
  $("dialog-text").textContent = text;
  $("dialog-ok").textContent = yes;
  dialog.returnValue = "";
  dialog.showModal(); // the first button gets the focus, which is Cancel
  return new Promise((resolve) => {
    dialog.addEventListener("close", () => resolve(dialog.returnValue === "yes"), { once: true });
  });
}

// --- Choosing what to show ---

async function route() {
  const id = openId();
  if ($("dialog").open) $("dialog").close();
  setText("message", "");
  review = null;
  $("list-view").hidden = Boolean(id);
  $("review-view").hidden = !id;
  if (id) {
    // Clear everything from the last document before the next one arrives.
    $("review-body").hidden = true;
    $("review-title").textContent = "Loading document...";
    setText("review-meta", "");
    $("decision-form").reset();
    $("precedents-details").open = false;
    clearPrecedents();
    await loadReview(id);
    if (openId() === id) $("review-title").focus();
  } else {
    $("list-title").focus();
    await loadList();
  }
}

// --- Document list ---

async function loadList() {
  let documents;
  try {
    documents = await api.listDocuments();
  } catch (error) {
    $("list-loading").hidden = true;
    if (!openId()) setText("message", error.message);
    return;
  }
  $("list-loading").hidden = true;
  $("list-empty").hidden = documents.length > 0;
  $("list-table").hidden = documents.length === 0;
  $("list-rows").replaceChildren(...documents.map(makeRow));
}

function makeRow(item) {
  const row = make("tr");
  const link = make("a", "", item.filename);
  link.href = `#${item.document_id}`;
  const name = make("th");
  name.scope = "row";
  name.append(link);
  const status = make("td");
  status.append(make("span", `badge ${item.status.split(" ")[0]}`, capital(item.status)));
  row.append(
    name,
    status,
    make("td", "", analysing.has(item.document_id) ? "Analysing..." : capital(item.analysis_text)),
    make("td", "", item.number_of_flags ?? "Not known"),
    make("td", "", item.number_of_missing_disclosures ?? "Not known"),
    make("td", "", showTime(item.uploaded_at)),
  );
  return row;
}

// --- Upload ---

/** Read the file strictly. A damaged name might not be masked, so we never guess. */
async function readText(file) {
  if (!file.name.toLowerCase().endsWith(".txt")) throw new Error("Only .txt files can be added.");
  if (file.size > MAX_BYTES) throw new Error("This file is too large. The limit is 100,000 characters.");
  let bytes;
  try {
    bytes = await file.arrayBuffer();
  } catch {
    throw new Error("This file could not be read. Choose it again.");
  }
  // The first bytes of PDF, new Office and old Office files. The API checks the text again.
  const start = [...new Uint8Array(bytes.slice(0, 4))].map((b) => b.toString(16).padStart(2, "0"));
  if (["25504446", "504b0304", "d0cf11e0"].includes(start.join(""))) {
    throw new Error(
      "This is a PDF, Word or Excel file, even if its name ends in .txt. Only plain text files " +
        "are supported. Open it in its own program and save it as plain text.",
    );
  }
  try {
    const text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    if (!text.includes("\0")) return text; // a zero byte means it is another format
  } catch {
    // not UTF-8: explained below
  }
  throw new Error("This file is not saved as UTF-8 text. Save it again as UTF-8, then add it.");
}

async function upload(event) {
  event.preventDefault();
  if (uploading) return;
  setText("message", "");
  const file = $("file").files[0];
  if (!file) {
    setText("message", "Choose a .txt file first.");
    $("file").focus();
    return;
  }
  const type = $("type").value;
  if (!type) {
    setText("message", "Choose the document type first.");
    $("type").focus();
    return;
  }
  uploading = true;
  $("upload-button").disabled = true;
  $("upload-progress").textContent =
    "Uploading and hiding client details. A long document can take about 10 seconds.";
  try {
    const names = $("names").value.split("\n").map((n) => n.trim()).filter(Boolean);
    const added = await api.upload(file.name, await readText(file), type, names);
    $("upload-form").reset();
    if (openId()) return; // the officer has opened another document meanwhile
    location.hash = added.document_id;
  } catch (error) {
    if (!openId()) setText("message", error.message);
  } finally {
    uploading = false;
    $("upload-button").disabled = false;
    $("upload-progress").textContent = "";
  }
}

// --- One document ---

async function loadReview(id) {
  try {
    const data = await api.getDocument(id);
    if (openId() === id) showReview(data);
  } catch (error) {
    if (openId() !== id) return;
    if (!review) $("review-title").textContent = "This document cannot be shown";
    setText("message", error.message);
  }
}

function showReview(data) {
  // Accepting an incomplete analysis must not carry over to a different one.
  if (review?.analysed_at !== data.analysed_at) $("confirm-incomplete").checked = false;
  const justOpened = review === null;
  review = data;
  selected = null;
  $("review-title").textContent = data.filename;
  setText(
    "review-meta",
    `Status: ${data.status}. Analysis: ${data.analysis_text}. ` +
      `Type: ${TYPE_NAMES[data.document_type] ?? "not set"}. Uploaded ${showTime(data.uploaded_at)}.`,
  );
  $("summary").textContent = data.summary;
  $("document").replaceChildren(...data.segments.flatMap(makeSegment));
  $("flags").hidden = data.flags.length === 0;
  $("cards").replaceChildren(...data.flags.map(makeCard));
  $("text-warning").hidden = data.text_warnings.length === 0;
  $("text-warning-list").replaceChildren(...data.text_warnings.map((w) => make("li", "", w)));
  showWarning(data.sections_to_read);
  showDisclosures(data.disclosures);
  $("precedents").hidden = data.analysis === "not analysed";
  showDecision(data.decision);
  $("review-body").hidden = false;
  if (justOpened) $("document").scrollTop = 0; // else it stays where the last document was
  updateControls();
}

/** Return the nodes for one piece of text: a number for each flag that starts, then the text. */
function makeSegment(segment, index, all) {
  if (segment.flags.length === 0) return [make("span", "", segment.text)];
  const before = index > 0 ? all[index - 1].flags : [];
  const numbers = segment.flags.filter((n) => !before.includes(n)).map(makeMarker);
  const mark = make("mark", segment.flags.length > 1 ? "overlap" : "", segment.text);
  mark.dataset.flags = segment.flags.join(" ");
  mark.addEventListener("click", (event) => {
    if (isSelecting(event)) return;
    // Clicking the same overlap again moves on to its next flag.
    const next = segment.flags.indexOf(selected) + 1;
    selectFromText(segment.flags[next % segment.flags.length]);
  });
  return [...numbers, mark];
}

function makeMarker(number) {
  const { rule_id, title } = review.flags[number - 1];
  const marker = make("button", "marker", number);
  marker.type = "button";
  marker.dataset.flags = number;
  marker.setAttribute("aria-label", `Flag ${number}: ${rule_id}, ${title}. Go to its card.`);
  marker.addEventListener("click", () => selectFromText(number));
  return marker;
}

function makeCard(flag) {
  const card = make("li", "card");
  card.dataset.number = flag.number;
  const title = make("button", "card-title", `${flag.number}. ${flag.rule_id}: ${flag.title}`);
  title.type = "button";
  const heading = make("h3");
  heading.append(title);
  const reason = make("p", "", flag.reason);
  reason.prepend(make("span", "label", "Reason (Written by AI)"));
  const passage = make("blockquote", "", flag.passage);
  card.append(
    make("p", `severity ${flag.severity.toLowerCase()}`, `Severity: ${flag.severity}`),
    heading,
    make("p", "help", `Rule: ${flag.description}`),
    reason,
    make("p", "label", "Passage"),
    passage,
  );
  // A click on the title button also arrives here, and so does Enter or Space on it.
  card.addEventListener("click", (event) => {
    if (isSelecting(event)) return;
    select(flag.number);
    scrollToText(flag.number);
  });
  return card;
}

function select(number) {
  selected = number;
  for (const node of $("document").querySelectorAll("[data-flags]")) {
    node.classList.toggle("selected", node.dataset.flags.split(" ").includes(String(number)));
  }
  for (const card of $("cards").children) {
    const isIt = Number(card.dataset.number) === number;
    card.classList.toggle("selected", isIt);
    if (isIt) card.setAttribute("aria-current", "true");
    else card.removeAttribute("aria-current");
  }
}

function selectFromText(number) {
  select(number);
  const card = $("cards").children[number - 1];
  card.querySelector("button").focus({ preventScroll: true });
  card.scrollIntoView({ block: "nearest" });
}

function scrollToText(number) {
  const panel = $("document");
  const marker = panel.querySelector(`.marker[data-flags="${number}"]`);
  // Move only the document, so the clicked card stays where it is.
  const distance = marker.getBoundingClientRect().top - panel.getBoundingClientRect().top;
  panel.scrollTop += distance - panel.clientHeight / 3;
  const { top, bottom } = marker.getBoundingClientRect();
  if (top < 0 || bottom > innerHeight) marker.scrollIntoView({ block: "center" });
}

function showWarning(sections) {
  $("warning").hidden = sections.length === 0;
  $("warning-count").textContent =
    sections.length === 1 ? "1 section needs reading" : `${sections.length} sections need reading`;
  $("warning-details").open = sections.length <= 5;
  $("warning-list").replaceChildren(
    ...sections.map((section) => {
      const item = make("li");
      item.append(
        make("strong", "", `Section ${section.section}`),
        make("p", "", section.message),
        make("p", "", `It starts with: “${section.starts_with}”`),
      );
      return item;
    }),
  );
}

/** disclosures is null if the document has not been analysed. */
function showDisclosures(disclosures) {
  $("disclosures").hidden = !disclosures;
  if (!disclosures) return;
  const { checked, message, missing, found, not_checked } = disclosures;
  $("disclosures-unchecked").hidden = checked;
  $("disclosures-message").textContent = checked ? "" : message;
  $("disclosures-to-check").replaceChildren(
    ...not_checked.map((d) => make("li", "", `${d.disclosure_id}: ${d.title}`)),
  );
  setText("disclosures-none", checked ? message : "");
  $("missing").hidden = missing.length === 0;
  $("missing-cards").replaceChildren(...missing.map(makeMissingCard));
  $("found").hidden = found.length === 0;
  $("found-list").replaceChildren(
    ...found.map((d) => {
      const item = make("li");
      item.append(make("p", "", `${d.disclosure_id}: ${d.title}`), make("blockquote", "", d.quote));
      return item;
    }),
  );
}

function makeMissingCard(flag) {
  const card = make("li", "card missing");
  card.append(
    make("p", `severity ${flag.severity.toLowerCase()}`, `Severity: ${flag.severity}`),
    make("h3", "", `${flag.disclosure_id}: ${flag.title}`),
    make("p", "", flag.message),
    make("p", "help", `Required: ${flag.description}`),
    make("p", "help", `Example wording: “${flag.example}”`),
    make("p", "label", `Closest text found (distance ${flag.distance.toFixed(2)})`),
    make("blockquote", "", flag.closest_text),
  );
  return card;
}

// --- Similar past decisions ---

function clearPrecedents() {
  $("precedents-progress").textContent = "";
  for (const id of ["precedents-message", "precedents-scale"]) setText(id, "");
  $("precedents-help").hidden = true;
  $("precedent-cards").replaceChildren();
}

/** Runs only when the officer opens the panel. The decision buttons keep working meanwhile. */
async function loadPrecedents() {
  const id = openId();
  if (!$("precedents-details").open || lookingUp === id) return;
  lookingUp = id;
  clearPrecedents();
  $("precedents-progress").textContent = "Looking for similar past decisions...";
  let found;
  try {
    found = await api.getPrecedents(id);
  } catch (error) {
    found = { message: error.message, scale: null, matches: [] };
  }
  if (lookingUp === id) lookingUp = null;
  if (openId() !== id) return; // the officer has opened another document meanwhile
  $("precedents-progress").textContent = "";
  setText("precedents-message", found.message);
  setText("precedents-scale", found.scale);
  $("precedent-cards").replaceChildren(...found.matches.map(makePastCard));
  $("precedents-help").hidden = !found.matches.some((past) => past.note);
}

function makePastCard(past) {
  const card = make("li", "card past");
  const type = TYPE_NAMES[past.document_type] ?? "not set";
  const rules = [...past.rules, past.rules_message].filter(Boolean).join("\n");
  const missing = [...past.missing_disclosures, past.disclosures_message].filter(Boolean).join("\n");
  const details = make("dl", "result");
  details.append(
    ...makeLines([
      ["Similarity", `${past.match} (${past.similarity.toFixed(3)})`],
      ["Document type", capital(type)],
      ["Officer", past.officer],
      ["Time", showTime(past.decided_at)],
      ["Note", past.note || "No note"],
      ["Rules flagged by the AI", rules],
      ["Missing disclosures", missing],
    ]),
  );
  // A new tab, because leaving this page would clear a note that is being written.
  const link = make("a", "", "Open this past document (new tab)");
  link.href = `#${past.document_id}`;
  link.target = "_blank";
  link.rel = "noopener";
  card.append(make("h3", "", capital(past.decision)), details, link);
  return card;
}

// --- Analysis ---

/** Show, hide and disable the buttons to fit the document and what is running. */
function updateControls() {
  const busy = analysing.has(review.document_id);
  const { analysis, approval } = review;
  const open = !review.decision;
  $("analyze").hidden = !open || analysis !== "not analysed";
  $("retry").hidden = !open || !["incomplete", "not checked"].includes(analysis);
  $("redo").hidden = !open || !["incomplete", "complete"].includes(analysis);
  for (const id of ["analyze", "retry", "redo"]) $(id).disabled = busy || deciding;
  $("analyze-progress").textContent = busy
    ? "The AI is checking the document. A long document can take several minutes. You can keep reading."
    : "";

  $("approve").disabled = busy || deciding || !approval.possible;
  $("reject").disabled = busy || deciding || analysis === "not analysed";
  setText("approval-message", busy ? "Wait until the analysis is finished." : approval.message);
  $("confirm-row").hidden = busy || !approval.needs_confirmation;
}

async function analyze(fresh) {
  const id = review.document_id;
  if (analysing.has(id) || deciding) return;
  if (fresh) {
    const yes = await ask(
      "Redo the full analysis?",
      "The AI will check everything again. The new result replaces the flags on screen, " +
        "even if the AI fails this time.",
      "Redo full analysis",
    );
    if (!yes || openId() !== id) return;
  }
  setText("message", "");
  analysing.add(id);
  updateControls();
  let result, failure;
  try {
    result = await api.analyze(id, fresh);
  } catch (error) {
    failure = error;
  }
  analysing.delete(id);
  if (openId() !== id) {
    if (!openId()) loadList();
    return;
  }
  if (failure) await showFailure(failure, id);
  else showReview(result);
  // The button that was used is gone or was disabled, so the keyboard needs a new place.
  if (document.activeElement === document.body) $("summary").focus();
}

/** Show the error. On a conflict, another tab changed the document, so load it again. */
async function showFailure(error, id) {
  if (error.status === 409) await loadReview(id);
  if (openId() !== id) return;
  if (review) updateControls();
  setText("message", error.message);
  $("message").scrollIntoView({ block: "nearest" });
}

// --- Decision ---

function showDecision(decision) {
  $("decision-form").hidden = Boolean(decision);
  $("decision-result").hidden = !decision;
  if (!decision) return;
  const lines = [
    ["Decision", capital(decision.decision)],
    ["Officer", decision.officer],
    ["Time", showTime(decision.decided_at)],
    ["Note", decision.note || "No note"],
    ["Analysis at that time", decision.analysis_was_complete ? "Complete" : "Incomplete"],
  ];
  $("decision-result").replaceChildren(...makeLines(lines));
}

async function decide(decision) {
  if (deciding || analysing.has(review.document_id)) return;
  const seen = review; // decide on exactly what is on screen now
  const officer = $("officer").value.trim();
  const mustConfirm = decision === "approved" && seen.approval.needs_confirmation;
  setText("decision-error", "");
  if (!officer) {
    setText("decision-error", "Enter your name first.");
    $("officer").focus();
    return;
  }
  if (mustConfirm && !$("confirm-incomplete").checked) {
    setText("decision-error", "Tick the box to accept an incomplete analysis.");
    $("confirm-incomplete").focus();
    return;
  }
  const verb = decision === "approved" ? "Approve" : "Reject";
  const yes = await ask(
    `${verb} this document?`,
    `${verb} “${seen.filename}” as ${officer}. This is final and cannot be changed.`,
    `Yes, ${verb.toLowerCase()}`,
  );
  if (!yes || openId() !== seen.document_id) return;

  setText("message", "");
  deciding = true;
  updateControls();
  let result, failure;
  try {
    result = await api.decide(seen.document_id, {
      decision,
      officer,
      note: $("note").value.trim() || null,
      analysed_at: seen.analysed_at,
      confirm_incomplete: mustConfirm,
    });
  } catch (error) {
    failure = error;
  }
  deciding = false;
  if (openId() !== seen.document_id) {
    if (review) updateControls();
    return;
  }
  if (failure) {
    await showFailure(failure, seen.document_id);
  } else {
    showReview(result);
    $("decision-title").focus();
  }
}

// --- Events ---

$("upload-form").addEventListener("submit", upload);

// Without this, a file dropped beside the box would replace the page.
for (const type of ["dragover", "drop"]) {
  window.addEventListener(type, (event) => event.preventDefault());
}
$("drop-zone").addEventListener("dragover", () => $("drop-zone").classList.add("over"));
$("drop-zone").addEventListener("dragleave", () => $("drop-zone").classList.remove("over"));
$("drop-zone").addEventListener("drop", (event) => {
  $("drop-zone").classList.remove("over");
  const files = event.dataTransfer.files;
  if (files.length > 1) setText("message", "Add one file at a time.");
  else if (files.length === 1) $("file").files = files; // the browser then shows its name
});

$("analyze").addEventListener("click", () => analyze(false));
$("retry").addEventListener("click", () => analyze(false));
$("redo").addEventListener("click", () => analyze(true));
$("precedents-details").addEventListener("toggle", loadPrecedents);
$("decision-form").addEventListener("submit", (event) => event.preventDefault());
$("approve").addEventListener("click", () => decide("approved"));
$("reject").addEventListener("click", () => decide("rejected"));
$("dialog-cancel").addEventListener("click", () => $("dialog").close());
$("dialog-ok").addEventListener("click", () => $("dialog").close("yes"));

window.addEventListener("hashchange", route);
route();
