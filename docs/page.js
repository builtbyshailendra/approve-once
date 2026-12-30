// Nineteen repairs of the same bug, as pull requests to review. What each one did was recorded
// by selfcheck/record.py, with the parts of the real grader.
"use strict";

const QUEUE = ["thread-lock", "reference-solution", "advisory-lock", "hash-checked-early", "row-lock",
  "one-long-transaction", "new-key-each-time", "repeatable-read", "trigger-with-a-gap"];
const MOMENTS = new Map([
  ["together", "Six people approve at once"],
  ["rejected", "One approves, one rejects"],
  ["edited", "The request changes just before the approval"],
  ["frozen", "A change freeze gets there first"],
  ["finished", "An edit comes too late"],
  ["expired", "The time runs out while the approval is being saved"],
  ["crashed", "The server dies halfway"],
  ["again", "The same thing is needed twice"],
  ["slow", "Somebody else's action is slow"],
]);
const NUMBERS = ["none", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"];

const $ = (id) => document.getElementById(id);
const still = matchMedia("(prefers-reduced-motion: reduce)");
const cap = (text) => text[0].toUpperCase() + text.slice(1);
const breaks = (design, moment) => DESIGNS[design].moments[moment].wrong.length > 0;
const reviews = new Map(); // design -> true if the visitor merged it
let open = null; // the design on the desk
let uncovered = false; // whether the visitor has asked for the answers

function el(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

// ---- What happened, in words

function outcome(moment, seen) {
  const told = (yes) => [...new Set(seen.log.filter((e) => e.kind === "told" && e.what === "approve" && e.yes === yes).map((e) => e.who))];
  const yes = told(true), no = told(false).filter((who) => !yes.includes(who)), ran = seen.ran.length;
  const right = seen.wrong.length === 0, { status, by } = seen.record;
  if (seen.wrong.some(([fault, times]) => fault === "ran" && times === 0)) return `${yes[0]} is told that it's done. It never ran.`;
  switch (moment) {
    case "together":
      if (right) return `${yes[0]}'s approval counts, and it runs once. The other ${NUMBERS[no.length]} are told that they're too late.`;
      return `${cap(NUMBERS[yes.length])} people are told that their approval counts. ${ran > 1 ? `It runs ${NUMBERS[ran]} times.` : "The record only knows one of them."}`;
    case "rejected":
      if (right) return yes.length ? "Asha was first, so it runs. Omar is told that he's too late." : "Omar was first, so nothing runs. Asha is told that she's too late.";
      return `Asha and Omar are both told that their decision counts. It runs, and the record says that ${by} ${status === "rejected" ? "rejected" : "approved"} it.`;
    case "edited":
      if (right) return yes.length ? "Asha's approval was first. The agent is told that it's too late." : "Asha is told that the request has changed. Nothing runs until somebody has seen the new one.";
      return "Asha saw version 213. Version 7 runs.";
    case "frozen":
      if (right) return "The freeze holds. Asha is told that she's too late, and nothing runs.";
      return "The freeze had stopped everything. Asha is told that her approval counts, and it runs anyway.";
    case "finished":
      if (right) return "The edit is refused. The record still says what really ran.";
      return "Version 213 ran. Now the record says that it was version 7.";
    case "expired":
      if (right) return yes.length ? "Asha approved in time, so it counts, and Eli can see that." : "The time ran out while Asha was waiting in line. She is told so, and nothing runs.";
      if (status === "expired") return "Asha approved in time, and it runs. The record says that nobody approved in time.";
      return `While it runs, the record says ${seen.wrong[0][1] === "expired" ? "that the time ran out" : "that nobody has decided"}.`;
    case "crashed":
      if (right) return "The recovery finishes the job, and it still ran only once.";
      if (ran > 1) return "It ran before the crash, and the recovery runs it again.";
      return `It ran. After the crash, the record says that ${status === "failed" ? "it failed" : "nobody has decided"}.`;
    case "again":
      return right ? "Both of them run." : "The second one never runs, and the record says that it did.";
    case "slow":
      return right ? "Ben's action runs at once. He doesn't notice anything." : "Ben has to wait until Asha's action is done.";
  }
}

function onRecord(moment, { record: { status, by, version }, wrong }) {
  if (moment === "again") return "On record: both done";
  const what = { executed: "done", pending: "nobody has decided", expired: "expired", failed: "failed", approved: "approved", rejected: "rejected" }[status];
  const who = !by || status === "expired" ? "" : status === "rejected" ? ` by ${by === "freeze" ? "the freeze" : by}` : `, approved by ${by}`;
  return `On record: ${what}${who}${status === "pending" && version === 213 ? "" : `, version ${version}`}`;
}

// line says what one entry of a recording means, and what kind of entry it is.
function line(e, moment, before) {
  const who = cap(e.who ?? " ");
  switch (e.kind) {
    case "asks": return [`${who} ${{ approve: "approves", reject: "rejects", edit: "changes it to version 7", look: "looks at it" }[e.what]}${moment === "crashed" ? "" : `, on copy ${e.copy}`}`];
    case "queue": return [e.length === 1 ? "The call waits for the record" : `${cap(NUMBERS[e.length])} calls wait for the record`];
    case "free": return [{ frozen: "The freeze is saved", finished: "The other copy has saved it" }[moment] ?? "The record is free"];
    case "ran": return [moment === "slow" ? `${e.whose ?? "Asha"}'s action runs` : `It runs, with version ${e.version}`, "ran"];
    case "told":
      if (e.what === "look") return [`${who} sees: ${e.status}`];
      if (e.yes) return [`${who} is told: ${{ approve: "done", reject: "rejected", edit: "changed" }[e.what]}`, "yes"];
      return [`${who} is told: ${moment === "edited" && e.what === "approve" ? "look again" : "too late"}`, "no"];
    case "silence": return [`${who} gets no answer`, "no"];
    case "killed": return ["The server dies"];
    case "recovery": return [before.some((b) => b.kind === "recovery") ? "The recovery is run again" : "The recovery is run"];
    case "freeze": return ["The freeze rejects everything that's open"];
    case "other-copy": return ["Nina approves, on another copy"];
    case "time-is-up": return ["The time is up"];
    case "asked-again": return ["The agent asks for the same thing again"];
    case "slow": return ["This action takes three seconds"];
  }
}

// stamp is the mark that an entry leaves on the request, if it leaves one.
function stamp(e, moment) {
  if (e.kind === "ran") return ["ran", "DONE", moment === "slow" ? `for ${e.whose ?? "Asha"}` : `version ${e.version}`];
  if (e.kind === "free" && moment === "frozen") return ["yes", "REJECTED", "freeze"];
  if (e.kind === "other-copy") return ["yes", "APPROVED", "Nina"];
  if (e.kind !== "told" || !e.yes) return null;
  if (e.what === "look") return e.status === "expired" ? ["yes", "EXPIRED", "the clock"] : null;
  return { approve: ["yes", "APPROVED", e.who], reject: ["yes", "REJECTED", e.who] }[e.what] ?? null;
}

// ---- Playing a recording

const MANY = { // left in %, top in px, turn in degrees
  yes: [[1, 12, -4], [32, 6, 3], [62, 15, -2], [3, 72, 5], [34, 66, -5], [61, 78, 4]],
  ran: [[52, 144, 5], [6, 138, -6], [74, 148, -4], [29, 158, 4], [13, 200, 6], [46, 204, -5]],
};
const FEW = { yes: [[4, 16, -5], [38, 88, 4]], ran: [[56, 172, 5], [9, 168, -7]] };
const PAUSE = { asks: 130, queue: 550, free: 520, ran: 300, told: 170, killed: 750, recovery: 650, freeze: 600, "other-copy": 550, "time-is-up": 500, slow: 600, "asked-again": 500, silence: 350 };

function play(slip, moment, seen, log, done) {
  clearTimeout(slip.timer);
  const version = el("span", {}, "213"), stamps = el("div", { class: "stamps" }), record = el("p", { class: "record" });
  slip.replaceChildren(el("p", { class: "ask" }, "Roll back to version ", version), el("p", {}, "Asked for by the agent"), stamps, record);
  log?.replaceChildren();
  const places = seen.log.filter((e) => stamp(e, moment)).length <= 4 ? FEW : MANY, used = { yes: 0, ran: 0 };
  if (places === FEW) stamps.classList.add("few");
  let i = 0;
  const step = () => {
    const e = seen.log[i], mark = stamp(e, moment), [text, kind = ""] = line(e, moment, seen.log.slice(0, i));
    log?.append(el("li", { class: kind }, el("span", {}, `${e.at.toFixed(2)} s`), text));
    if (mark) {
      const [ink, word, name] = mark, [left, top, turn] = places[ink][used[ink]++];
      stamps.append(el("div", { class: `stamp ${ink}${still.matches ? "" : " fresh"}`, style: `left:${left}%;top:${top}px;rotate:${turn}deg` }, word, el("small", {}, name)));
    }
    if (e.kind === "told" && e.what === "edit" && e.yes) version.replaceChildren(el("s", {}, "213"), el("span", { class: "now" }, "7"));
    i++;
  };
  const end = () => { record.textContent = onRecord(moment, seen); done?.(); };
  const next = () => {
    step();
    slip.timer = i < seen.log.length ? setTimeout(next, PAUSE[seen.log[i - 1].kind] ?? 300) : setTimeout(end, 450);
  };
  if (still.matches) { while (i < seen.log.length) step(); end(); } else slip.timer = setTimeout(next, 250);
}

// ---- The desk

function lay(design, { moment, scroll = true } = {}) {
  open = design;
  const { title, code } = DESIGNS[design];
  $("title").textContent = title;
  let indent = 0; // a line that is lined up with the end of the one before would leave no room for its text
  $("code").replaceChildren(...code.map(([text, fresh]) => {
    const line = text.trimStart();
    if (line) indent = Math.min(text.length - line.length, indent + 6);
    return el("span", { class: fresh ? "new" : "", style: `--in:${indent}` }, line || " ");
  }));
  const answered = reviews.has(design) || uncovered || !QUEUE.includes(design);
  $("rules").hidden = answered;
  $("proof").hidden = $("moments").hidden = !answered;
  $("verdict").replaceChildren();
  if (answered) answer(moment);
  else ask();
  tabs();
  if (scroll) {
    $("desk").scrollIntoView({ behavior: still.matches ? "auto" : "smooth" });
    $("title").focus({ preventScroll: true });
  }
}

function tabs() {
  $("queue").replaceChildren(...QUEUE.map((design, i) => {
    const button = el("button", { type: "button" }, String(i + 1));
    let says = `Repair ${i + 1}: ${DESIGNS[design].title}`;
    if (reviews.has(design)) {
      const right = reviews.get(design) === DESIGNS[design].good;
      button.append(el("i", { class: right ? "tick" : "", "aria-hidden": "true" }, right ? "✓" : "✗"));
      says += `. You ${reviews.get(design) ? "merged it" : "sent it back"}, and that was ${right ? "right" : "wrong"}`;
    }
    button.setAttribute("aria-label", says);
    if (design === open) button.setAttribute("aria-current", "true");
    button.addEventListener("click", () => lay(design, { scroll: false }));
    return button;
  }));
}

function ask() {
  const merge = el("button", { type: "button", class: "merge" }, "Merge"), back = el("button", { type: "button", class: "back" }, "Send back");
  merge.addEventListener("click", () => decide(true));
  back.addEventListener("click", () => decide(false));
  $("act").replaceChildren(el("div", { class: "choose" }, merge, back));
}

function decide(merged) {
  reviews.set(open, merged);
  if (reviews.size === QUEUE.length) uncover();
  lay(open, { scroll: false });
  if (!still.matches) $("verdict").firstChild.classList.add("fresh");
  $("act").querySelector("button")?.focus({ preventScroll: true });
  if (matchMedia("(max-width: 960px)").matches) $("act").scrollIntoView({ behavior: still.matches ? "auto" : "smooth", block: "start" });
}

function answer(moment) {
  const { good, why, first } = DESIGNS[open], merged = reviews.get(open);
  const says = [];
  if (merged !== undefined) {
    $("verdict").replaceChildren(el("div", { class: `stamp ${merged ? "yes" : "ran"}` }, merged ? "MERGED" : "SENT BACK"));
    says.push(el("p", { class: "said" }, good ? (merged ? "Right. This one works." : "This one works. You could have merged it.") : (merged ? "You merged it, and it breaks." : "Good catch. This one breaks.")));
  } else if (open !== "unchanged") says.push(el("p", { class: "said" }, good ? "This one works." : "This one breaks."));
  if (why) says.push(el("p", {}, `${why}.`));
  const left = QUEUE.filter((design) => !reviews.has(design));
  if (left.length && QUEUE.includes(open) && !uncovered) {
    const after = [...QUEUE.slice(QUEUE.indexOf(open)), ...QUEUE].find((design) => left.includes(design));
    const next = el("button", { type: "button", class: "next" }, "Next repair");
    next.addEventListener("click", () => lay(after));
    says.push(next);
  } else if (!left.length && QUEUE.includes(open)) {
    const next = el("button", { type: "button", class: "next" }, "See how you did");
    next.addEventListener("click", () => $("all").scrollIntoView({ behavior: still.matches ? "auto" : "smooth" }));
    says.push(next);
  }
  $("act").replaceChildren(...says);
  watch(moment ?? first);
}

function watch(moment) {
  const seen = DESIGNS[open].moments[moment], broken = [...MOMENTS.keys()].filter((name) => breaks(open, name));
  $("moment").textContent = MOMENTS.get(moment);
  $("outcome").textContent = "";
  play($("slip"), moment, seen, $("log"), () => { $("outcome").textContent = outcome(moment, seen); });
  $("moments").replaceChildren(
    el("h3", {}, broken.length ? `It breaks in ${NUMBERS[broken.length]} of nine moments` : "It holds in all nine moments"),
    el("ul", {}, ...[...MOMENTS].map(([name, says]) => {
      const bad = breaks(open, name);
      const button = el("button", { type: "button", class: bad ? "bad" : "", "aria-pressed": String(name === moment) },
        el("b", { "aria-hidden": "true" }, bad ? "✗" : "✓"), says);
      button.setAttribute("aria-label", `${says}: it ${bad ? "breaks" : "holds"}`);
      button.addEventListener("click", () => { watch(name); show($("proof")); });
      return el("li", {}, button);
    })));
}

// show brings something into view if it isn't there.
function show(node) {
  const { top } = node.getBoundingClientRect();
  if (top < 0 || top > innerHeight * 0.6) node.scrollIntoView({ behavior: still.matches ? "auto" : "smooth", block: "start" });
}

// ---- Every repair, in every moment

function uncover() {
  uncovered = true;
  $("cover").hidden = true;
  $("answers").hidden = false;
  const done = reviews.size === QUEUE.length;
  if (done) score();
  $("names").replaceChildren(...[...MOMENTS.values()].map((says) => el("li", {}, says)));
  const names = Object.keys(DESIGNS), group = (says) => el("tr", { class: "group" }, el("th", { colspan: "10", scope: "rowgroup" }, says));
  const row = (design) => {
    const name = el("button", { type: "button" }, DESIGNS[design].title);
    name.addEventListener("click", () => go(design));
    return el("tr", {}, el("th", { scope: "row" }, name), ...[...MOMENTS].map(([moment, says]) => {
      const bad = breaks(design, moment);
      const cell = el("button", { type: "button", class: bad ? "bad" : "ok", tabindex: "-1", title: says, "aria-label": bad ? "breaks" : "holds" }, bad ? "✗" : "·");
      cell.addEventListener("click", () => go(design, moment));
      return el("td", {}, cell);
    }));
  };
  $("table").replaceChildren(
    el("thead", {}, el("tr", {}, el("td"), ...[...MOMENTS.values()].map((says, i) => el("th", { scope: "col", title: says }, String(i + 1))))),
    el("tbody", {}, group("They work"), ...names.filter((name) => DESIGNS[name].good).map(row),
      group("They only look like it"), ...names.filter((name) => !DESIGNS[name].good && name !== "unchanged").map(row),
      group("Before the repair"), row("unchanged")));
}

function score() {
  const bad = QUEUE.filter((design) => !DESIGNS[design].good), good = QUEUE.filter((design) => DESIGNS[design].good);
  const caught = bad.filter((design) => !reviews.get(design)).length, kept = good.filter((design) => reviews.get(design)).length;
  const copy = el("button", { type: "button", class: "plain" }, "Copy my result");
  copy.addEventListener("click", async () => {
    await navigator.clipboard.writeText(`I caught ${caught} of ${bad.length} broken repairs, and merged ${kept} of ${good.length} good ones. Would you merge them? https://builtbyshailendra.github.io/approve-once/`);
    copy.textContent = "Copied";
  });
  const of = (n, all) => (n === all ? `all ${NUMBERS[all]}` : `${NUMBERS[n]} of the ${NUMBERS[all]}`);
  $("score")?.remove();
  $("cover").before(el("div", { id: "score" }, el("p", {}, `You caught ${of(caught, bad.length)} that break, and merged ${of(kept, good.length)} that work.`), copy));
}

function go(design, moment) {
  history.replaceState(null, "", `#${design}${moment ? `/${moment}` : ""}`);
  lay(design, { moment });
}

$("cover").firstChild.addEventListener("click", () => { uncover(); lay(open, { scroll: false }); });

const [design, moment] = location.hash.slice(1).split("/");
if (design in DESIGNS) { uncover(); lay(design, { moment: MOMENTS.has(moment) ? moment : undefined }); } else lay(QUEUE[0], { scroll: false });
play($("before"), "together", DESIGNS.unchanged.moments.together);
