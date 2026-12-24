import { $, action, api as call, busy, el, say, showUser } from "/static/common.js";

const api = (path, ...rest) => call("/meeting-actions" + path, ...rest);
const PAGE = 50, POLL_MS = 1500, MAX_LINES = 5000;
const STATUS = { open: "Open", confirmed: "Confirmed", declined: "Declined", done: "Done", dismissed: "Not an action" };
const FOUND_BY = { rules: "found by rules", ai: "found by AI", "ai+rules": "found by AI and rules" };
let meeting = null, editing = null, owner = "", timer = 0;

// Dates are calendar days, so they are shown without a time zone.
const day = (iso) => new Date(`${iso}T00:00:00Z`).toLocaleDateString(undefined, { timeZone: "UTC", weekday: "short", day: "numeric", month: "short", year: "numeric" });
const live = (i) => i.kind === "action" && !["declined", "dismissed"].includes(i.status);

// New meeting
const today = new Date();
$("add").elements.meeting_date.defaultValue = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, "0")}-${String(today.getDate()).padStart(2, "0")}`;
$("file").onchange = async (e) => {
  const [file] = e.target.files, form = $("add").elements;
  if (!file) return;
  if (file.size > 2_000_000) return say("This file is too large. Use a transcript of up to 500,000 characters.", true);
  try { form.transcript.value = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer()); }
  catch { e.target.value = ""; return say(`${file.name} is not a UTF-8 text file. Save a Word document as plain text first.`, true); }
  say("");
  if (!form.title.value) form.title.value = file.name.replace(/\.[^.]+$/, "").slice(0, 200);
};
$("add").onsubmit = (e) => {
  e.preventDefault();
  const form = e.target, data = Object.fromEntries(new FormData(form));
  const body = { title: data.title.trim() || "Untitled meeting", meeting_date: data.meeting_date, transcript: data.transcript, attendees: data.attendees.split(",").map((n) => n.trim()).filter(Boolean) };
  busy(e.submitter, "Saving…", async () => { const { id } = await api("/meetings", "POST", body); form.reset(); location.hash = `#meeting/${id}`; });
};
$("sample").onclick = (e) => busy(e.target, "Adding…", async () => { location.hash = `#meeting/${(await api("/meetings/sample", "POST")).id}`; });

// Meetings
let oldest = null;
async function loadMeetings(older = false) {
  const page = await api(`/meetings?limit=${PAGE}` + (older === true ? `&before=${oldest}` : ""));
  oldest = page.at(-1)?.id ?? oldest;
  $("older").hidden = page.length < PAGE;
  if (older !== true) $("meeting-list").replaceChildren();
  $("meeting-list").append(...page.map((m) => el("tr", {}, el("td", {}, el("a", { href: `#meeting/${m.id}`, textContent: m.title })), el("td", { textContent: day(m.meeting_date) }), el("td", { textContent: m.status === "ready" ? m.open_actions : m.status === "working" ? "Reading" : "Not read" }), el("td", { textContent: m.created_by }))));
  if (older !== true && !page.length) $("meeting-list").append(el("tr", {}, el("td", { colSpan: 4 }, "No meetings yet. ", el("a", { href: "#new", textContent: "Add your first transcript." }))));
}
$("older").onclick = (e) => busy(e.target, "Loading…", () => loadMeetings(true));

// One meeting
async function openMeeting(id) { editing = null; owner = ""; $("meeting-view").replaceChildren(); show(await api(`/meetings/${id}`)); }
function show(fresh) { meeting = fresh; render(); follow(); }
const working = (m) => m.status === "working" || m.ai_status === "working";
function follow() {
  clearTimeout(timer);
  if (!meeting || !working(meeting)) return;
  const id = meeting.id;
  timer = setTimeout(async () => {
    try {
      const fresh = await api(`/meetings/${id}`);
      if (meeting?.id !== id) return;
      if (working(fresh) || editing) follow(); else show(fresh); // Wait while someone is typing.
    } catch (e) { if (meeting?.id === id) { say(e.message, true); follow(); } }
  }, POLL_MS);
}
function render() {
  const m = meeting, parts = [el("h1", { textContent: m.title }), el("small", { textContent: `${day(m.meeting_date)}. Added by ${m.created_by}` })];
  if (m.status === "working") parts.push(el("p", { className: "note", textContent: "Reading the transcript. This takes a few seconds." }));
  if (m.status === "failed") parts.push(el("p", { className: "note", textContent: `This transcript was not read. ${m.error}` }));
  if (m.status === "ready") parts.push(...results(m));
  parts.push(transcript(m), el("div", { className: "row" }, action("Delete meeting", (e) => { if (confirm(`Delete “${m.title}” and its actions?`)) busy(e.target, "Deleting…", async () => { await api(`/meetings/${m.id}`, "DELETE"); location.hash = "#meetings"; }); })));
  $("people").replaceChildren(...m.participants.map((value) => el("option", { value })));
  $("meeting-view").replaceChildren(...parts);
}
function results(m) {
  const owners = [...new Set(m.items.map((i) => i.owner).filter(Boolean))].sort();
  if (!owners.includes(owner)) owner = "";
  const select = el("select", { onchange: () => { owner = select.value; editing = null; render(); } }, el("option", { value: "", textContent: "Everyone" }), ...owners.map((value) => el("option", { value, textContent: value })));
  select.value = owner;
  const shown = m.items.filter((i) => !owner || i.owner === owner);
  const groups = [["Actions", shown.filter((i) => live(i) && i.owner)], ["Needs an owner", shown.filter((i) => live(i) && !i.owner)], ["Decisions", shown.filter((i) => i.kind === "decision" && i.status !== "dismissed")], ["Declined", shown.filter((i) => i.kind === "action" && i.status === "declined")]];
  const dismissed = shown.filter((i) => i.status === "dismissed"), file = (name, textContent) => el("a", { href: `/api/v1/meeting-actions/meetings/${m.id}/${name}`, download: "", textContent });
  return [el("div", { className: "row" }, owners.length > 0 && el("label", {}, "Show ", select), file("calendar.ics", "Calendar file"), file("report.md", "Markdown"), file("actions.csv", "CSV")),
    ...groups.filter(([, items]) => items.length).flatMap(([title, items]) => [el("h2", { textContent: `${title} (${items.length})` }), ...items.map(row)]),
    !m.items.length && el("p", { textContent: "No actions or decisions were found. The rules miss indirect wording, so the AI may find more." }),
    dismissed.length > 0 && el("details", {}, el("summary", { textContent: `${dismissed.length} dismissed` }), ...dismissed.map(row)), aiSection(m)].filter(Boolean);
}
function aiSection(m) {
  const busyNow = m.ai_status === "working", ask = action(busyNow ? "The AI is reading…" : "Look for more with AI", (e) => busy(e.target, "Starting…", async () => show(await api(`/meetings/${m.id}/ai`, "POST"))));
  ask.disabled = busyNow;
  return el("section", {}, el("h2", { textContent: "Indirect wording" }), el("p", { textContent: "The AI can find actions that are phrased less directly. The transcript is sent to Anthropic. Each finding must quote the transcript, and what you changed stays." }),
    m.ai_error && el("p", { className: "note", textContent: `The AI did not read this meeting: ${m.ai_error}` }), m.ai_status === "ready" && el("p", { textContent: "The AI has read this meeting." }), ask,
    m.rejected.length > 0 && el("details", {}, el("summary", { textContent: `${m.rejected.length} AI findings failed the checks` }), el("ul", { className: "removed" }, ...m.rejected.map((textContent) => el("li", { textContent })))));
}
// Drawing the page again removes what had the focus.
const focusItem = (i) => { const node = $(`item-${i.id}`); (node?.checkVisibility() ? node : $("meeting-view")).focus({ preventScroll: true }); };
const save = (i, change) => async () => {
  const { text, owner: who, due, status, revision } = { ...i, ...change };
  const fresh = await api(`/items/${i.id}`, "PUT", { text, owner: who, due, status, revision });
  editing = null; meeting = { ...meeting, items: meeting.items.map((x) => (x.id === fresh.id ? fresh : x)) }; render(); focusItem(i);
  return "Saved.";
};
function row(i) {
  if (editing === i.id) return el("article", { className: "item" }, editor(i));
  const due = i.due ? `Due ${day(i.due)}${i.due_phrase ? ` (“${i.due_phrase}”)` : ""}` : i.due_phrase ? `Date unclear (“${i.due_phrase}”)` : "No date";
  const facts = i.kind === "action" ? `${due}. ${STATUS[i.status]}, ` : "";
  const quick = (label, status) => action(label, (e) => busy(e.target, "Saving…", save(i, { status })));
  return el("article", { className: `item ${i.status}`, id: `item-${i.id}`, tabIndex: -1 }, el("h3", { textContent: (i.owner ? `${i.owner}: ` : "") + i.text }), el("small", { textContent: `${facts}${i.edited_by ? `changed by ${i.edited_by}` : FOUND_BY[i.source]}` }), el("blockquote", { textContent: `“${i.quote}”` }),
    ...i.notes.map((n) => el("p", { className: "check", textContent: `Check: ${n}` })),
    el("div", { className: "row" }, live(i) && (i.status === "done" ? quick("Not done yet", "open") : quick("Mark as done", "done")), i.status === "dismissed" ? quick("Restore", "open") : quick(i.kind === "action" ? "Not an action" : "Not a decision", "dismissed"),
      action("Edit", () => { editing = i.id; render(); document.querySelector(".item form input").focus(); }), action(`Show line ${i.line}`, () => showLine(i.line))));
}
function editor(i) {
  const isAction = i.kind === "action";
  const form = el("form", { className: "stack" }, el("label", { className: "full" }, isAction ? "Action" : "Decision", el("input", { name: "text", maxLength: 500, required: true, value: i.text })),
    isAction && ownerField(i), isAction && el("label", {}, "Due", el("input", { name: "due", type: "date", min: "2000-01-01", max: "2100-12-31", value: i.due ?? "" })),
    isAction && el("label", {}, "Status", el("select", { name: "status" }, ...Object.entries(STATUS).map(([value, textContent]) => el("option", { value, textContent, selected: value === i.status })))),
    el("div", { className: "row full" }, el("button", { className: "main", textContent: "Save" }), action("Cancel", () => { editing = null; render(); focusItem(i); })));
  form.onsubmit = (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    busy(e.submitter, "Saving…", save(i, isAction ? { ...data, owner: data.owner.trim() || null, due: data.due || null } : data));
  };
  return form;
}
function ownerField(i) {
  const input = el("input", { name: "owner", maxLength: 100, value: i.owner ?? "" });
  input.setAttribute("list", "people");
  return el("label", {}, "Owner", input);
}
function transcript(m) {
  const lines = m.transcript.split(/\r\n|\n|\r/), hidden = lines.length - MAX_LINES;
  return el("details", { id: "source" }, el("summary", { textContent: "Transcript" }), el("ol", { id: "transcript", tabIndex: 0, ariaLabel: "Transcript" }, ...lines.slice(0, MAX_LINES).map((text, n) => el("li", { id: `line-${n + 1}` }, el("span", { textContent: n + 1 }), text)), hidden > 0 && el("li", {}, el("span"), `${hidden} more lines are not shown.`)));
}
function showLine(line) {
  $("source").open = true;
  document.querySelectorAll("#transcript .on").forEach((n) => n.classList.remove("on"));
  const node = $(`line-${line}`);
  node?.classList.add("on"); node?.scrollIntoView({ block: "center" });
}

const VIEWS = { new: () => {}, meetings: loadMeetings, meeting: openMeeting };
async function route() {
  const [name, id] = location.hash.slice(1).split("/"), view = VIEWS[name] && (name !== "meeting" || id) ? name : "new";
  clearTimeout(timer); meeting = null;
  for (const v of Object.keys(VIEWS)) $(`${v}-view`).hidden = v !== view;
  document.querySelectorAll("nav a").forEach((a) => (a.hash === `#${view === "meeting" ? "meetings" : view}` ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  say("Loading…");
  try { await VIEWS[view](id); say(""); } catch (e) { say(e.message, true); }
}
addEventListener("hashchange", route);
showUser().then(route, (e) => say(e.message, true));
