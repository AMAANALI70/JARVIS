"use strict";
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const h = (tag, cls, html) => { const e = document.createElement(tag); if (cls) e.className = cls; if (html != null) e.innerHTML = html; return e; };
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const clock = () => new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
const hasGsap = () => typeof window.gsap !== "undefined";
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)").matches;
const enter = (el, y = 6) => { if (hasGsap() && !reduceMotion) gsap.from(el, { y, opacity: 0, duration: 0.4, ease: "power3.out", clearProps: "transform,opacity" }); };
const TOKEN = document.querySelector('meta[name="jarvis-token"]')?.content || "";
const COLORS = { ok: "#ffffff", fail: "#ff453a", warn: "#ff9f0a", listen: "#ffffff" };

/* ---------------------------------------------------------------- markdown (escaped first, so safe) */
/** Replies open with <say>what JARVIS says out loud</say>; on screen the marker vanishes and the spoken line
 *  becomes the opening paragraph. Also hides a tag that is still arriving mid-stream ("<sa"). */
function unsay(t) {
  return t.replace(/<say\b[^>]*>\s*/gi, "").replace(/\s*<\/say>[ \t]*\n?/i, "\n\n")
    .replace(/<\/?say\b[^>]*>/gi, "").replace(/<\/?(?:s(?:a(?:y[^>]*)?)?)?$/i, "");
}
function md(src) {
  const blocks = [];
  let s = esc(unsay(src)).replace(/```(\w*)\n?([\s\S]*?)(```|$)/g, (_, _l, code) => { blocks.push(`<pre><code>${code.replace(/\n$/, "")}</code></pre>`); return `\u0000${blocks.length - 1}\u0000`; });
  s = s.replace(/`([^`\n]+)`/g, "<code>$1</code>")
       .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
       .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noreferrer">$1</a>')
       .replace(/(^|\s)(https?:\/\/[^\s<]+)/g, '$1<a href="$2" target="_blank" rel="noreferrer">$2</a>');
  const out = []; let list = null, ordered = false;
  const flush = () => { if (list) { out.push(`<${ordered ? "ol" : "ul"}>${list.join("")}</${ordered ? "ol" : "ul"}>`); list = null; } };
  const lines = s.split("\n");
  const cells = (l) => l.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    // GitHub-style table: a | row |, then a | --- | separator, then rows
    if (/^\s*\|.*\|\s*$/.test(line) && /^\s*\|?\s*:?-{3,}/.test(lines[i + 1] || "")) {
      flush();
      const head = cells(line);
      const rows = [];
      i += 2;
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(cells(lines[i++]));
      i--;
      out.push(`<div class="table-wrap"><table><thead><tr>${head.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${
        rows.map((r) => `<tr>${r.map((c) => `<td>${c.replace(/&lt;br\s*\/?&gt;/g, "<br>")}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
      continue;
    }
    const m = line.match(/^\s*([-*•]|\d+[.)])\s+(.*)/);
    if (m) { const o = /\d/.test(m[1]); if (list && o !== ordered) flush(); ordered = o; (list ??= []).push(`<li>${m[2]}</li>`); continue; }
    flush();
    const hd = line.match(/^#{1,4}\s+(.*)/);
    if (hd) out.push(`<p><b>${hd[1]}</b></p>`);
    else if (line.trim()) out.push(`<p>${line}</p>`);
  }
  flush();
  return out.join("").replace(/<p>\u0000(\d+)\u0000<\/p>|\u0000(\d+)\u0000/g, (_, a, b) => blocks[a ?? b]);
}
/** Plain spoken-style text for the headline: no markdown, no code, no URLs. */
function plain(text) {
  return unsay(text).replace(/```[\s\S]*?```/g, " ").replace(/`([^`]*)`/g, "$1").replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/https?:\/\/\S+/g, "").replace(/[*_#>|]+/g, "").replace(/\s+/g, " ").trim();
}
/** Split a reply into a spoken-style headline (first sentence) and the rest (shown formatted below). */
function splitReply(text) {
  // What JARVIS says out loud is the headline, whole (it's 1-3 sentences); the screen detail sits below.
  const said = text.match(/^\s*<say\b[^>]*>([\s\S]*?)(?:<\/say>|$)/i);
  if (said && said[1].trim() && plain(said[1]).length <= 260)
    return { head: plain(said[1]), rest: unsay(text.slice(said[0].length)).trim() };
  const src = unsay(text).trim();
  const firstBlock = src.split(/\n\s*\n|\n(?=\s*(?:[-*•]|\d+[.)])\s)/)[0];      // stop before a list or new paragraph
  if (/^\s*(?:[-*•]|\d+[.)])\s|```/.test(firstBlock)) return { head: "", rest: src };  // starts with a list/code
  const sentence = firstBlock.match(/^[\s\S]{8,170}?[.!?](?=\s|$)/);          // first sentence, raw markdown
  if (sentence) return { head: plain(sentence[0]), rest: src.slice(sentence[0].length).trim() };
  if (firstBlock.length <= 170) return { head: plain(firstBlock), rest: src.slice(firstBlock.length).trim() };
  return { head: "", rest: src };                                               // one long sentence: show it all below
}
function setWords(el, text) {
  el.innerHTML = "";
  text.split(/(\s+)/).forEach((part) => {
    if (!part) return;
    if (/^\s+$/.test(part)) el.appendChild(document.createTextNode(part));
    else { const s = document.createElement("span"); s.className = "w"; s.textContent = part; el.appendChild(s); }
  });
  return $$(".w", el);
}

/* ---------------------------------------------------------------- state */
const STATE_LABEL = { idle: "Standby", thinking: "Thinking", working: "Working", approval: "Needs your approval", listening: "Listening", transcribing: "Transcribing", speaking: "Speaking" };
let busy = false, ws, greeted = false, turn = null, voiceOn = true, lastState = null, unread = 0;
const pending = new Map();
const recent = [];

const GLYPHS = "▖▘▝▗▚▞░▒/\\<>_-=+*";
function scramble(el, text) {
  if (reduceMotion || el.textContent === text) { el.textContent = text; return; }
  cancelAnimationFrame(el._raf);
  const start = performance.now(), dur = 360;
  const step = (now) => {
    const p = Math.min(1, (now - start) / dur), shown = Math.floor(p * text.length);
    el.textContent = text.slice(0, shown) + [...text.slice(shown)].map((c) => (c === " " ? " " : GLYPHS[(Math.random() * GLYPHS.length) | 0])).join("");
    if (p < 1) el._raf = requestAnimationFrame(step);
  };
  el._raf = requestAnimationFrame(step);
}
function setState(s) {
  if (document.documentElement.dataset.state === s) return;
  document.documentElement.dataset.state = s;
  scramble($("#state-label"), STATE_LABEL[s] || s);
  window.JarvisOrb?.setState(s);
  $("#composer").classList.toggle("is-lit", s === "thinking" || s === "working" || s === "transcribing");
  syncStop();
  if (s === "idle") island("ready", "Ready");
  else if (s === "thinking") island("work", "Thinking…");
  else if (s === "listening") island("listen", "Listening");
  else if (s === "transcribing") island("work", "Transcribing…");
  else if (s === "speaking") island("speak", "Speaking");
}
function setBusy(b) {
  busy = b;
  if (!b && $("#player").paused) setState("idle");
  syncStop();
}
/** Stop is offered whenever JARVIS is doing anything: listening, transcribing, thinking, working or speaking. */
function syncStop() {
  const active = busy || document.documentElement.dataset.state !== "idle";
  $("#stop").classList.toggle("hidden", !active);
  $("#send").classList.toggle("hidden", active);
}
const caption = (t) => { $("#caption").textContent = t; };

/* ---------------------------------------------------------------- Dynamic Island */
let islandT0 = 0, islandTimer = 0;
function island(mode, text, meta = "") {
  const el = $("#island");
  const before = el.offsetWidth;
  el.dataset.mode = mode;
  $("#island-text").textContent = text;
  $("#island-meta").textContent = meta;
  clearInterval(islandTimer);
  if (mode === "work") {
    islandT0 = performance.now();
    islandTimer = setInterval(() => { $("#island-meta").textContent = ((performance.now() - islandT0) / 1000).toFixed(1) + "s"; }, 100);
  }
  if (hasGsap() && !reduceMotion) {
    el.style.width = "auto"; const after = el.offsetWidth;
    gsap.fromTo(el, { width: before }, { width: after, duration: 0.45, ease: "expo.out", clearProps: "width" });
  }
}

/* ---------------------------------------------------------------- headline: the word moment */
let speakTarget = null;      // { words, timer }
/** Wrap the words of formatted HTML (code untouched) so the voice can light them up too. */
function wrapWords(root) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode: (n) => (n.parentElement.closest("pre, code") || !n.nodeValue.trim() ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT),
  });
  const nodes = []; while (walker.nextNode()) nodes.push(walker.currentNode);
  for (const n of nodes) {
    const frag = document.createDocumentFragment();
    n.nodeValue.split(/(\s+)/).forEach((part) => {
      if (!part) return;
      if (/^\s+$/.test(part)) frag.appendChild(document.createTextNode(part));
      else { const s = document.createElement("span"); s.className = "w"; s.textContent = part; frag.appendChild(s); }
    });
    n.replaceWith(frag);
  }
  return $$(".w", root);
}
/** Headline = first sentence in display type; the rest of the reply sits below it, fully formatted. */
function renderReply(text, lit) {
  const { head, rest } = splitReply(text);
  const hl = $("#headline"), ans = $("#answer");
  hl.classList.toggle("hidden", !head);
  ans.classList.toggle("hidden", !rest);
  document.documentElement.classList.toggle("has-answer", rest.length > 140);  // orb steps back only for long answers
  hl.classList.toggle("is-plain", lit); ans.classList.toggle("is-plain", lit);
  const words = head ? setWords(hl, head) : [];
  ans.innerHTML = rest ? md(rest) : "";
  return words.concat(rest ? wrapWords(ans) : []);
}
/** A new request: the previous answer steps aside, the headline waits for the new reply. */
function clearReply() {
  $("#answer").classList.add("hidden"); $("#answer").innerHTML = "";
  document.documentElement.classList.remove("has-answer");
  $("#headline").classList.remove("hidden");
  setWords($("#headline"), "…").forEach((w) => w.classList.add("lit"));
}
function showReply(text, { greeting = false } = {}) {
  const words = renderReply(text, !voiceOn);
  $("#answer").scrollTop = 0;
  if (hasGsap() && !reduceMotion) gsap.fromTo(["#headline", "#answer"], { y: 8, opacity: 0 }, { y: 0, opacity: 1, duration: 0.5, ease: "power3.out", stagger: 0.06 });
  lightAll(speakTarget);
  if (voiceOn && !streamedTurn) speakTarget = { words, timer: setTimeout(() => lightAll(speakTarget), 9000) };
  else { speakTarget = null; words.forEach((w) => w.classList.add("lit")); }
  if (!greeting) caption("");
}
function lightAll(target) {
  if (!target) return;
  clearTimeout(target.timer);
  target.words.forEach((w) => w.classList.add("lit"));
  if (speakTarget === target) speakTarget = null;
}

/* ---------------------------------------------------------------- conversation drawer */
const scroller = $("#convo-scroll");
const toBottom = () => { scroller.scrollTop = scroller.scrollHeight; };
function bump() {
  if (drawerOpen("drawer-convo")) return;
  unread++;
  const b = $("#convo-badge"); b.textContent = unread; b.classList.remove("hidden");
  if (hasGsap() && !reduceMotion) gsap.fromTo(b, { scale: 1.4 }, { scale: 1, duration: 0.4, ease: "back.out(3)" });
}
function userMsg(text) {
  hideChips();
  const m = h("div", "msg msg--user");
  m.appendChild(h("div", "body", md(text)));
  $("#messages").appendChild(m); toBottom();
}
function newTurn() {
  const m = h("div", "msg msg--jarvis");
  const meta = h("div", "msg__meta", `<span class="who">JARVIS</span><span class="route"></span><span class="t">${clock()}</span>`);
  const flow = h("div", "flow"), body = h("div", "body");
  m.append(meta, flow, body);
  $("#messages").appendChild(m);
  turn = { el: m, meta, flow, body, steps: null, text: "", t0: performance.now() };
  return turn;
}
const currentTurn = () => turn || newTurn();
function stream(t) {
  const tr = currentTurn();
  tr.text += t;
  tr.body.innerHTML = md(tr.text); tr.body.classList.add("caret");
  renderReply(tr.text, true);             // stream straight onto the main screen
  const ans = $("#answer"); ans.scrollTop = ans.scrollHeight;
  toBottom();
}
function finish(text, greeting) {
  const tr = currentTurn();
  tr.body.innerHTML = md(text); tr.body.classList.remove("caret");
  if (!greeting) tr.meta.querySelector(".t").textContent = `${clock()} · ${((performance.now() - tr.t0) / 1000).toFixed(1)}s`;
  if (tr.steps) settlePipeline(tr.steps);
  showReply(text, { greeting });
  if (!greeting) bump();
  turn = null; toBottom();
}
/** Past conversations from memory, shown above this session (once per page load). */
function renderHistory(messages) {
  if (renderHistory.done || !messages?.length) return;
  renderHistory.done = true;
  const frag = document.createDocumentFragment();
  let lastDay = "";
  for (const m of messages) {
    const d = new Date(m.created), day = d.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" });
    if (day !== lastDay) { lastDay = day; frag.appendChild(h("div", "msg__meta day", esc(day))); }
    const t = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
    if (m.role === "user") { const e = h("div", "msg msg--user past"); e.appendChild(h("div", "body", md(m.content))); frag.appendChild(e); }
    else frag.appendChild(h("div", "msg msg--jarvis past", `<div class="msg__meta"><span class="who">JARVIS</span><span>${t}</span></div><div class="body">${md(m.content)}</div>`));
  }
  frag.appendChild(h("div", "msg__meta day", "Now"));
  $("#messages").prepend(frag);
}
function systemMsg(text) {
  const m = h("div", "msg msg--system", `<div class="msg__meta"><span class="who">Reminder</span><span>${clock()}</span></div><div class="body">${md(text)}</div>`);
  $("#messages").appendChild(m); bump(); toBottom();
}

/* steps pipeline */
const stepEls = {};
function ensurePipeline(tr) {
  if (tr.steps) return tr.steps;
  tr.steps = h("div", "steps is-live", `<span class="steps__fill"></span><span class="steps__pulse"></span>`);
  tr.flow.appendChild(tr.steps);
  return tr.steps;
}
function pulseTo(pipe, s) {
  if (!hasGsap() || reduceMotion || !s.offsetHeight) return;
  const pulse = $(".steps__pulse", pipe), y = s.offsetTop + s.offsetHeight / 2 - 12;
  gsap.killTweensOf(pulse);
  gsap.fromTo(pulse, { y: Math.max(0, y - 60), opacity: 0 }, { y, opacity: 1, duration: 0.9, ease: "power2.inOut", repeat: -1, repeatDelay: 0.15 });
}
function settlePipeline(pipe) { pipe.classList.remove("is-live"); if (hasGsap()) gsap.killTweensOf($(".steps__pulse", pipe)); }
const pretty = (n) => n.replace(/_/g, " ").replace(/^\w/, (c) => c.toUpperCase());
function stepStart(m) {
  const tr = currentTurn(), pipe = ensurePipeline(tr);
  pipe.classList.add("is-live");
  const args = Object.values(m.args || {}).filter((v) => v !== false && v !== "" && v != null && v !== 0)
    .map((v) => (typeof v === "string" ? v : JSON.stringify(v))).join(" · ");
  const s = h("div", "step");
  s.innerHTML = `<button class="step__row" type="button"><span class="step__icon"></span><span class="step__name">${esc(pretty(m.name))}<span>${esc(args.slice(0, 80))}</span></span><span class="step__time">…</span></button><pre class="step__out"></pre>`;
  s.querySelector(".step__row").onclick = () => s.classList.toggle("is-open");
  s._t0 = performance.now(); s._pipe = pipe;
  pipe.appendChild(s); stepEls[m.id] = s;
  requestAnimationFrame(() => pulseTo(pipe, s));
  island("work", pretty(m.name) + (args ? " · " + args.slice(0, 40) : ""));
  caption(pretty(m.name) + "…");
  log(m.risk === "confirm" ? "wait" : "", `<b>${esc(pretty(m.name))}</b> ${esc(args.slice(0, 80))}`);
  toBottom();
}
function stepEnd(m) {
  const s = stepEls[m.id]; if (!s) return;
  s.classList.add(m.ok ? "is-ok" : "is-fail"); s.classList.remove("is-wait");
  s.querySelector(".step__time").textContent = ((performance.now() - s._t0) / 1000).toFixed(1) + "s";
  s.querySelector(".step__out").textContent = m.result;
  $(".steps__fill", s._pipe).style.height = Math.max(0, s.offsetTop + s.offsetHeight / 2 - 22) + "px";
  window.JarvisOrb?.ripple(m.ok ? COLORS.ok : COLORS.fail);
  if (!m.ok) island("error", pretty(m.name) + " failed");
  log(m.ok ? "ok" : "fail", `<b>${esc(pretty(m.name))}</b> ${m.ok ? "done" : esc(m.result.split("\n")[0].slice(0, 100))}`);
}

/* ---------------------------------------------------------------- approval sheet */
function approval(m) {
  pending.set(m.id, m);
  Object.values(stepEls).at(-1)?.classList.add("is-wait");
  if (pending.size > 1) return;              // shown one at a time
  showSheet(m);
}
function showSheet(m) {
  $("#sheet-tool").textContent = pretty(m.tool);
  $("#sheet-reason").textContent = m.reason || "This action can change things on your PC.";
  $("#sheet-args").textContent = JSON.stringify(m.args, null, 2);
  const sh = $("#sheet"); sh.classList.remove("hidden"); sh.dataset.id = m.id;
  $(".stage__text").style.visibility = "hidden";
  if (hasGsap() && !reduceMotion) gsap.fromTo(sh, { y: 16, opacity: 0, scale: 0.97 }, { y: 0, opacity: 1, scale: 1, duration: 0.35, ease: "expo.out" });
  setState("approval"); island("approve", "Approval needed", "Y / N");
  window.JarvisOrb?.ripple(COLORS.warn);
  $("#sheet-allow").focus();
}
function answer(id, ok) {
  if (!pending.has(id)) return;
  send({ type: "confirm", id, approved: ok });
  pending.delete(id);
  log(ok ? "ok" : "fail", `${ok ? "Allowed" : "Denied"} <b>${esc(pretty($("#sheet-tool").textContent))}</b>`);
  const next = pending.values().next().value;
  if (next) { showSheet(next); return; }
  $("#sheet").classList.add("hidden"); $(".stage__text").style.visibility = "";
  setState(ok ? "working" : "thinking");
}
const currentApproval = () => $("#sheet").dataset.id;

/* ---------------------------------------------------------------- suggestions */
const ICONS = {
  app: '<rect x="4" y="5" width="16" height="14" rx="2"/><path d="M4 9h16"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 3v2M12 19v2M3 12h2M19 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M5.6 18.4 7 17M17 7l1.4-1.4"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.5 2.8 2.5 15.2 0 18M12 3c-2.5 2.8-2.5 15.2 0 18"/>',
  bell: '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20a2 2 0 0 0 4 0"/>',
  code: '<path d="m8 8-4 4 4 4M16 8l4 4-4 4"/>',
};
const SUGGESTIONS = [
  { icon: "sun", title: "Brief me", prompt: "Give me my daily briefing" },
  { icon: "app", title: "Open Notepad and type…", prompt: "Open Notepad and type Good morning! Here is my plan for today:" },
  { icon: "folder", title: "Tidy Downloads", prompt: "Preview how you would organize my Downloads folder (dry run only)" },
  { icon: "globe", title: "Research", prompt: "Research the best free note-taking tools for developers and summarise the top 3 with sources" },
  { icon: "bell", title: "Remind me in 20 min", prompt: "Remind me in 20 minutes to stretch" },
  { icon: "code", title: "Inspect a project", prompt: "Give me an overview of the project at D:\\J.A.R.V.I.S" },
];
function showChips() {
  const c = $("#chips"); if (c.children.length) return;
  SUGGESTIONS.slice(0, 5).forEach((s) => {   // one clean row; the rest live in Ctrl+K
    const b = h("button", "chip", `<svg viewBox="0 0 24 24">${ICONS[s.icon]}</svg>${esc(s.title)}`);
    b.type = "button"; b.onclick = () => run(s.prompt); c.appendChild(b);
  });
  if (hasGsap() && !reduceMotion) gsap.from(c.children, { y: 8, opacity: 0, duration: 0.5, stagger: 0.04, ease: "power3.out", delay: 0.6, clearProps: "transform,opacity" });
}
function hideChips() {
  const c = $("#chips"); if (!c.children.length) return;
  if (hasGsap() && !reduceMotion) gsap.to(c, { opacity: 0, y: 6, duration: 0.25, onComplete: () => { c.innerHTML = ""; gsap.set(c, { clearProps: "all" }); } });
  else c.innerHTML = "";
}

/* ---------------------------------------------------------------- drawers */
const drawerOpen = (id) => $("#" + id).classList.contains("is-open");
function openDrawer(id) {
  const d = $("#" + id), left = id === "drawer-convo";
  ["drawer-convo", "drawer-work"].filter((x) => x !== id && drawerOpen(x)).forEach(closeDrawer);
  d.classList.add("is-open"); $("#scrim").classList.remove("hidden");
  $(left ? "#btn-convo" : "#btn-work").setAttribute("aria-expanded", "true");
  if (left) { unread = 0; $("#convo-badge").classList.add("hidden"); toBottom(); }
  if (hasGsap() && !reduceMotion) {
    gsap.fromTo(d, { x: left ? "-105%" : "105%" }, { x: "0%", duration: 0.55, ease: "expo.out" });
    gsap.fromTo("#scrim", { opacity: 0 }, { opacity: 1, duration: 0.3 });
  } else d.style.transform = "translateX(0)";
}
function closeDrawer(id) {
  const d = $("#" + id), left = id === "drawer-convo";
  if (!drawerOpen(id)) return;
  $(left ? "#btn-convo" : "#btn-work").setAttribute("aria-expanded", "false");
  const done = () => { d.classList.remove("is-open"); d.style.transform = ""; if (!drawerOpen("drawer-convo") && !drawerOpen("drawer-work")) $("#scrim").classList.add("hidden"); };
  if (hasGsap() && !reduceMotion) gsap.to(d, { x: left ? "-105%" : "105%", duration: 0.35, ease: "power3.in", onComplete: done });
  else done();
}
const toggleDrawer = (id) => (drawerOpen(id) ? closeDrawer(id) : openDrawer(id));

/* ---------------------------------------------------------------- workspace */
function log(kind, html) {
  const li = h("li", kind, `<i></i><span>${html}</span><time>${clock()}</time>`);
  $("#log").prepend(li);
  while ($("#log").children.length > 200) $("#log").lastChild.remove();
}
function renderState(st) {
  lastState = st;
  const stat = (id, on, label) => { const e = $(id); e.classList.toggle("is-on", on); e.classList.toggle("is-off", !on); if (label != null) e.querySelector("span").textContent = label; };
  stat("#st-local", st.brain.local.online, st.brain.local.model + (st.brain.local.online ? "" : " · offline"));
  stat("#st-cloud", st.brain.cloud.online, st.brain.cloud.configured ? st.brain.cloud.model.split("/").pop() : "No key");
  setMode(st.brain.mode);
  voiceOn = st.voice_reply; $("#voice-toggle").checked = st.voice_reply;
  $("#convo-toggle").checked = st.conversation !== false;
  if (st.presence) {
    $("#wake-toggle").checked = st.presence.wake;
    renderWake(st.presence);
    $("#autostart-toggle").checked = st.presence.autostart;
    if (!renderState.hinted) {
      renderState.hinted = true;
      const talk = st.presence.hotkey_talk.replace(/\b\w/g, (c) => c.toUpperCase());
      caption(st.presence.wake ? `Say “Hey JARVIS”, or press ${talk} from any app.` : `Press ${talk} from any app, or tap the orb.`);
    }
    if (st.presence.wake_error) log("error", `Wake word: ${esc(st.presence.wake_error)}`);
  }
  if (st.memory_path) $("#memory-where").textContent = `Stored on this PC: ${st.memory_path}`;
  const fill = (sel, items, fn, empty) => { const u = $(sel); u.innerHTML = ""; if (!items.length) u.appendChild(h("li", "empty", empty)); items.forEach((x) => u.appendChild(h("li", "", fn(x)))); };
  fill("#task-list", st.tasks, (t) => `${esc(t.title)}<small>${t.priority}${t.due ? " · due " + esc(t.due.replace("T", " ")) : ""}</small>`, "Nothing open.");
  fill("#reminder-list", st.reminders, (r) => `${esc(r.text)}<small>${esc(r.due.replace("T", " "))}</small>`, "No reminders.");
  fill("#fact-list", st.facts, (f) => `${esc(f.fact)}<small>${f.category} · #${f.id}</small>`, "Nothing yet. Tell JARVIS about your projects and preferences.");
  const groups = {};
  st.tools.forEach((t) => (groups[t.category] ??= []).push(t));
  $("#tool-list").innerHTML = Object.entries(groups).map(([g, ts]) =>
    `<div class="tool-group"><h4>${g}</h4>${ts.map((t) => `<span class="tool ${t.risk}" title="${t.risk === "confirm" ? "Asks before running" : "Runs immediately"}">${t.name}</span>`).join("")}</div>`).join("");
}
function setMode(mode) {
  const btns = $$("#mode-seg button"), i = Math.max(0, btns.findIndex((b) => b.dataset.mode === mode));
  btns.forEach((b, j) => b.classList.toggle("is-active", j === i));
  $(".seg__thumb").style.transform = `translateX(${btns[i].offsetLeft - 2}px)`;
}
function showTab(name) {
  const btns = $$("#tabs button"), i = btns.findIndex((b) => b.dataset.tab === name);
  btns.forEach((x, j) => x.classList.toggle("is-active", j === i));
  $$(".pane").forEach((p) => p.classList.toggle("hidden", p.id !== "pane-" + name));
  $(".tabs__thumb").style.transform = `translateX(${i * 100}%)`;
}

const series = { cpu: [], ram: [] };
function spark(id, v) {
  const arr = series[id]; arr.push(v); if (arr.length > 60) arr.shift();
  $(`#t-${id}`).textContent = Math.round(v) + "%";
  const cv = $(`#sp-${id}`), dpr = Math.min(devicePixelRatio || 1, 2), w = cv.clientWidth, hgt = cv.clientHeight;
  if (!w) return;
  if (cv.width !== Math.round(w * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(hgt * dpr); }
  const g = cv.getContext("2d"); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.clearRect(0, 0, w, hgt);
  const col = v > 80 ? "255,159,10" : "255,255,255", x = (i) => (i / 59) * w, y = (val) => hgt - 2 - (val / 100) * (hgt - 4), off = 60 - arr.length;
  g.beginPath(); arr.forEach((val, i) => (i ? g.lineTo(x(i + off), y(val)) : g.moveTo(x(i + off), y(val))));
  g.lineWidth = 1.25; g.strokeStyle = `rgba(${col},.85)`; g.stroke();
  g.lineTo(x(59), hgt); g.lineTo(x(off), hgt); g.closePath();
  const grd = g.createLinearGradient(0, 0, 0, hgt); grd.addColorStop(0, `rgba(${col},.18)`); grd.addColorStop(1, `rgba(${col},0)`);
  g.fillStyle = grd; g.fill();
}

/* ---------------------------------------------------------------- socket */
function connect() {
  ws = new WebSocket(`ws://${location.host}/ws?t=${encodeURIComponent(TOKEN)}`);
  ws.onopen = () => { $("#st-link").classList.add("is-on"); $("#st-link").classList.remove("is-off"); if (!greeted) { greeted = true; send({ type: "greet" }); } };
  ws.onclose = () => { $("#st-link").classList.remove("is-on"); $("#st-link").classList.add("is-off"); island("error", "Reconnecting…"); setTimeout(connect, 1500); };
  ws.onmessage = (e) => handle(JSON.parse(e.data));
}
const send = (o) => ws && ws.readyState === 1 && ws.send(JSON.stringify(o));

function handle(m) {
  switch (m.type) {
    case "state": renderState(m); break;
    case "history": renderHistory(m.messages); break;
    case "enroll": enrollEvent(m); break;
    case "user": streamedTurn = false; if (m.spoken) { userMsg(m.text); clearReply(); caption(`“${m.text}”`); } setBusy(true); setState("thinking"); break;
    case "brain": {
      const tr = currentTurn(), reflex = m.where === "reflex";
      tr.meta.querySelector(".route").innerHTML = reflex
        ? `<span class="badge badge--reflex" title="Instant command, no model used">Instant · ${Math.round(m.confidence * 100)}%</span>`
        : `<span class="badge">${esc(m.label.replace(/^(local|cloud):/, "$1 · ").split("/").pop())}</span>`;
      log("route", reflex ? `Instant <b>${esc(m.label.split(" · ")[1])}</b> ${Math.round(m.confidence * 100)}%` : `Routed to <b>${esc(m.label)}</b>`);
      break;
    }
    case "thinking": setState("thinking"); break;
    case "token": stream(m.text); break;
    case "token_reset": if (turn) { turn.text = ""; turn.body.innerHTML = ""; turn.body.classList.remove("caret"); } break;
    case "tool_start": setState("working"); stepStart(m); break;
    case "tool_end": stepEnd(m); break;
    case "confirm": approval(m); break;
    case "ratelimit": caption(`Cloud rate limit — resuming in ${m.seconds}s.`); island("work", "Waiting for cloud", `${m.seconds}s`); break;
    case "activity": log(m.kind === "error" ? "error" : m.kind === "wait" ? "wait" : "", esc(m.text)); break;
    case "final": finish(m.text, m.greeting); if (!m.greeting) setBusy(false); else showChips(); break;
    case "idle": setBusy(false); break;
    case "stopped": stopSpeaking(); settleStopped(); if (m.quiet) caption("Listening…"); break;
    case "audio": playAudio(m.mp3, { stream: m.stream }); break;
    case "listening":
      $("#mic").classList.toggle("is-live", m.on);
      if (m.on) { stopSpeaking(); setState("listening"); caption(m.wake ? "Yes? I'm listening…" : m.follow_up ? "Still listening… say “that's all” when you're done." : "Listening…"); window.JarvisOrb?.ripple(COLORS.listen); if (m.wake) log("route", "Wake word <b>Hey JARVIS</b>"); }
      else if (m.transcribing) { setState("transcribing"); window.JarvisOrb?.setLevel(0); }
      else if (!busy) { setState("idle"); window.JarvisOrb?.setLevel(0); }
      break;
    case "conversation": if (!busy) { setState("idle"); caption("Standing by. Say “Hey JARVIS” when you need me."); } break;
    case "level": window.JarvisOrb?.setLevel(m.v); break;
    case "telemetry":
      spark("cpu", m.cpu); spark("ram", m.ram);
      if (m.wake) {
        const e = $("#st-wake"), w = m.wake;
        e.classList.toggle("is-on", w.on && !w.muted); e.classList.toggle("is-off", !w.on);
        e.querySelector("span").textContent = !w.on ? "Off" : w.muted ? "Paused while busy" : `Listening · peak ${Math.round(w.peak * 100)}%`;
      }
      break;
    case "reminder": toast(m.text); systemMsg(m.text); window.JarvisOrb?.ripple(COLORS.warn); break;
  }
}

/* ---------------------------------------------------------------- voice output */
// Replies arrive as a queue of clips (one per sentence, while the answer is still being written),
// or as one clip for short answers. They play back to back; "speaking" covers the whole queue.
let actx, analyser;
const audioQ = [];
let qPlaying = false, streamedTurn = false;
function playAudio(b64, opts = {}) {
  if (opts.stream) streamedTurn = true;
  audioQ.push(b64);
  if (!qPlaying) playNext();
}
function playNext() {
  const p = $("#player");
  const b64 = audioQ.shift();
  if (!b64) {                                     // queue drained: JARVIS has finished speaking
    qPlaying = false;
    send({ type: "playback", on: false });
    window.JarvisOrb?.setLevel(0); window.JarvisOrb?.setSpectrum(null);
    lightAll(speakTarget);
    if (!busy) setState("idle");
    return;
  }
  qPlaying = true;
  p.src = "data:audio/mpeg;base64," + b64;
  try {
    if (!actx) {
      actx = new AudioContext(); analyser = actx.createAnalyser(); analyser.fftSize = 256; analyser.smoothingTimeConstant = 0.6;
      actx.createMediaElementSource(p).connect(analyser); analyser.connect(actx.destination);
    }
    actx.resume();
  } catch { /* visualiser optional */ }
  const target = streamedTurn ? null : speakTarget;   // karaoke lighting only for single-clip replies
  p.play().then(() => {
    setState("speaking");
    send({ type: "playback", on: true, seconds: (isFinite(p.duration) ? p.duration : 8) + audioQ.length * 4 });
    if (target) clearTimeout(target.timer);
    const words = target ? target.words : [], cum = [];
    let total = 0; words.forEach((w) => { total += w.textContent.length + 2; cum.push(total); });
    const buf = new Uint8Array(analyser ? analyser.frequencyBinCount : 0), bins = new Float32Array(48);
    const tick = () => {
      if (p.paused || p.ended) return;
      if (analyser) {
        analyser.getByteFrequencyData(buf); let s = 0;
        for (let i = 0; i < 48; i++) { bins[i] = Math.min(1, (buf[i + 2] / 255) ** 1.6 * 1.5); s += bins[i]; }
        window.JarvisOrb?.setSpectrum(bins); window.JarvisOrb?.setLevel(Math.min(1, (s / 48) * 1.8));
      }
      if (words.length && p.duration) {
        const reach = (p.currentTime / p.duration) * total * 1.04;
        for (let i = 0; i < words.length && cum[i] <= reach + 3; i++) words[i].classList.add("lit");
      }
      requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }).catch(() => playNext());
}
// Clip boundaries use the audio element's own events (a hidden window runs no animation frames).
$("#player").addEventListener("ended", () => playNext());
$("#player").addEventListener("error", () => { if (qPlaying) playNext(); });

function stopSpeaking() {
  const p = $("#player");
  audioQ.length = 0;
  const was = qPlaying;
  qPlaying = false;
  p.pause(); p.currentTime = 0;
  if (was) send({ type: "playback", on: false });
  window.JarvisOrb?.setLevel(0); window.JarvisOrb?.setSpectrum(null); lightAll(speakTarget);
}
function toast(t) {
  const x = $("#toast"); x.textContent = t; x.classList.remove("hidden");
  if (hasGsap()) gsap.fromTo(x, { y: -8, opacity: 0 }, { y: 0, opacity: 1, duration: 0.3, ease: "power3.out" });
  clearTimeout(toast.t); toast.t = setTimeout(() => x.classList.add("hidden"), 8000);
}

/* ---------------------------------------------------------------- input */
const input = $("#input");
function run(text) {
  text = text.trim();
  if (!text || busy) return;
  stopSpeaking(); streamedTurn = false; userMsg(text); turn = null; clearReply();
  send({ type: "chat", text });
  recent.unshift(text); recent.splice(8);
  caption(`“${text.length > 90 ? text.slice(0, 88) + "…" : text}”`);
  setBusy(true); setState("thinking");
}
function submit() { const t = input.value; if (!t.trim() || busy) return; input.value = ""; input.style.height = ""; run(t); }
function listen() { stopSpeaking(); window.JarvisOrb?.pulse(); send({ type: "listen" }); }  // interrupts if busy
function cancel() {
  send({ type: "cancel" });   // the server stops listening, thinking, tools and speech
  stopSpeaking();
  for (const id of [...pending.keys()]) answer(id, false);
  settleStopped();
}
/** Back to Standby at once, without waiting for the server to confirm. */
function settleStopped() {
  if (turn) {
    turn.body.classList.remove("caret");
    if (!turn.text) turn.body.innerHTML = md("Stopped.");
    if (turn.steps) settlePipeline(turn.steps);
    turn = null;
  }
  $("#sheet").classList.add("hidden"); $(".stage__text").style.visibility = "";
  $("#mic").classList.remove("is-live");
  window.JarvisOrb?.setLevel(0);
  busy = false;
  setState("idle");
  syncStop();
  caption("Stopped.");
}
function setVoice(on) { voiceOn = on; $("#voice-toggle").checked = on; send({ type: "voice_reply", on }); if (!on) stopSpeaking(); }

/* ---------------------------------------------------------------- command palette */
const pal = { el: $("#palette"), input: $("#palette-input"), list: $("#palette-list"), items: [], idx: 0 };
function paletteActions() {
  const mode = lastState?.brain.mode, pr = lastState?.presence || {};
  return [
    { group: "Actions", label: "Talk to JARVIS", hint: "Ctrl Alt J", run: listen },
    { group: "Actions", label: "Open conversation", hint: "Ctrl [", run: () => openDrawer("drawer-convo") },
    { group: "Actions", label: "Open workspace", hint: "Ctrl ]", run: () => openDrawer("drawer-work") },
    { group: "Actions", label: voiceOn ? "Mute spoken replies" : "Turn on spoken replies", run: () => setVoice(!voiceOn) },
    { group: "Actions", label: "Stop current task", hint: "Esc", run: cancel },
    { group: "Actions", label: "Open live pipeline (how each request flows, timings, causes)", hint: "/pipeline", run: () => window.open("/pipeline", "_blank") },
    { group: "Presence", label: pr.wake ? "Stop listening for “Hey JARVIS”" : "Listen for “Hey JARVIS”", run: () => send({ type: "wake", on: !pr.wake }) },
    { group: "Presence", label: pr.autostart ? "Don't launch at login" : "Launch at login", run: () => send({ type: "autostart", on: !pr.autostart }) },
    ...["auto", "local", "cloud"].filter((m) => m !== mode).map((m) => ({ group: "Routing", label: { auto: "Switch to Auto", local: "Switch to Private (local only)", cloud: "Switch to Cloud" }[m], run: () => { setMode(m); send({ type: "set_mode", mode: m }); } })),
    ...recent.map((r) => ({ group: "Recent", label: r, run: () => run(r) })),
    ...SUGGESTIONS.map((s) => ({ group: "Suggestions", label: s.prompt, run: () => run(s.prompt) })),
  ];
}
function renderPalette() {
  const q = pal.input.value.trim().toLowerCase();
  const score = (label) => { const l = label.toLowerCase(); if (!q) return 1; if (l.includes(q)) return 2 - l.indexOf(q) / 100; let i = 0; for (const c of l) if (c === q[i]) i++; return i === q.length ? 0.5 : 0; };
  let items = paletteActions().map((a) => ({ ...a, s: score(a.label) })).filter((a) => a.s > 0);
  if (q) items.sort((a, b) => b.s - a.s);
  if (q) items.unshift({ group: "Ask", label: `Ask JARVIS “${pal.input.value.trim()}”`, hint: "Enter", run: () => run(pal.input.value) });
  pal.items = items.slice(0, 40); pal.idx = 0; pal.list.innerHTML = "";
  let group = null;
  pal.items.forEach((a, i) => {
    if (a.group !== group) { group = a.group; pal.list.appendChild(h("li", "palette__group", esc(group))); }
    const li = h("li", "palette__item" + (i === 0 ? " is-active" : ""), `<span>${esc(a.label)}</span>${a.hint ? `<small>${esc(a.hint)}</small>` : ""}`);
    li.onmouseenter = () => movePalette(i - pal.idx); li.onclick = () => choosePalette(i);
    pal.list.appendChild(li);
  });
}
function movePalette(d) {
  const lis = $$(".palette__item", pal.list); if (!lis.length) return;
  lis[pal.idx]?.classList.remove("is-active"); pal.idx = (pal.idx + d + lis.length) % lis.length;
  lis[pal.idx].classList.add("is-active"); lis[pal.idx].scrollIntoView({ block: "nearest" });
}
function choosePalette(i) { const a = pal.items[i ?? pal.idx]; closePalette(); a?.run(); }
function openPalette() {
  pal.el.classList.remove("hidden"); pal.input.value = ""; renderPalette(); pal.input.focus();
  if (hasGsap() && !reduceMotion) gsap.fromTo(".palette__card", { y: -10, opacity: 0, scale: 0.98 }, { y: 0, opacity: 1, scale: 1, duration: 0.3, ease: "expo.out" });
}
function closePalette() { pal.el.classList.add("hidden"); input.focus(); }
pal.input.addEventListener("input", renderPalette);
pal.input.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown") { e.preventDefault(); movePalette(1); }
  else if (e.key === "ArrowUp") { e.preventDefault(); movePalette(-1); }
  else if (e.key === "Enter") { e.preventDefault(); choosePalette(); }
  else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closePalette(); }
});
pal.el.addEventListener("mousedown", (e) => { if (e.target === pal.el) closePalette(); });

/* ---------------------------------------------------------------- wake sensitivity */
const sensToThr = (s) => +(0.9 - s * 0.0075).toFixed(3);       // slider 0..100 -> threshold 0.90..0.15
const thrToSens = (t) => Math.round((0.9 - t) / 0.0075);
const sensLabel = (s) => (s >= 85 ? "Very high" : s >= 65 ? "High" : s >= 40 ? "Balanced" : "Low");
function renderWake(pr) {
  if (!pr) return;
  if (document.activeElement !== $("#sens")) $("#sens").value = thrToSens(pr.wake_threshold);
  $("#sens-value").textContent = sensLabel(+$("#sens").value);
  const n = pr.enrolled || {};
  $("#voice-profile").textContent = pr.wake_personal ? "Personal voice profile active"
    : n.positive ? `${n.positive} recordings, not trained yet` : "Not set up — improves wake for your accent";
  $("#enroll-open").textContent = pr.wake_personal ? "Redo" : "Teach JARVIS";
}
$("#sens").addEventListener("input", (e) => { $("#sens-value").textContent = sensLabel(+e.target.value); });
$("#sens").addEventListener("change", (e) => send({ type: "wake_threshold", value: sensToThr(+e.target.value) }));

/* ---------------------------------------------------------------- voice enrollment */
const ENROLL = [
  { kind: "positive", lead: "Say it the way you normally would. Five times, a little differently each time.", phrases: Array(5).fill("“Hey JARVIS”") },
  { kind: "alike", lead: "Now these look-alikes, so JARVIS learns what isn't its name.", phrases: ["“Hey Travis”", "“Hey Marvis”", "“Hey Harvey”", "“Hey there”"] },
  { kind: "talk", lead: "Last one: read this out loud at a normal pace.", phrases: ["I'm going to finish the report, call the team at five, and then head out for a walk."] },
];
const en = { step: 0, take: 0, busy: false };
function enrollRender() {
  const s = ENROLL[en.step];
  $$(".enroll__steps i").forEach((d, i) => { d.className = i < en.step ? "done" : i === en.step ? "now" : ""; });
  if (!s) {
    $("#enroll-lead").textContent = "Training on your recordings. This takes a few seconds.";
    $("#enroll-phrase").textContent = ""; $("#enroll-takes").innerHTML = "";
    return;
  }
  $("#enroll-lead").textContent = s.lead;
  const ph = $("#enroll-phrase"); ph.textContent = s.phrases[en.take]; ph.classList.toggle("small", s.kind === "talk");
  $("#enroll-takes").innerHTML = s.phrases.map((_, i) => `<i class="${i < en.take ? "ok" : ""}"></i>`).join("");
  $("#enroll-go").textContent = en.take === 0 && en.step === 0 ? "Record" : "Record next";
}
function openEnroll() {
  Object.assign(en, { step: 0, take: 0, busy: false });
  $("#enroll-status").textContent = ""; $("#enroll-status").classList.remove("err");
  $("#enroll-reset").classList.toggle("hidden", !lastState?.presence?.wake_personal);
  $("#enroll").classList.remove("hidden"); enrollRender();
  send({ type: "enroll", action: "reset" });   // a fresh profile each time
  if (hasGsap() && !reduceMotion) gsap.fromTo(".modal__card", { y: 12, opacity: 0, scale: 0.97 }, { y: 0, opacity: 1, scale: 1, duration: 0.4, ease: "expo.out" });
}
function closeEnroll() { $("#enroll").classList.add("hidden"); }
function enrollRecord() {
  if (en.busy) return;
  const s = ENROLL[en.step]; if (!s) return;
  en.busy = true;
  const dot = $$("#enroll-takes i")[en.take]; dot?.classList.add("rec");
  $("#enroll-status").classList.remove("err");
  $("#enroll-status").textContent = s.kind === "talk" ? "Recording for 6 seconds…" : "Listening… say it now";
  $("#enroll-go").disabled = true;
  send({ type: "enroll", action: "record", kind: s.kind === "positive" ? "positive" : "negative" });
}
function enrollEvent(m) {
  $("#enroll-go").disabled = false;
  en.busy = false;
  if (m.action === "record") {
    if (!m.ok) { $("#enroll-status").textContent = m.error; $("#enroll-status").classList.add("err"); enrollRender(); return; }
    $("#enroll-status").textContent = "Got it.";
    en.take++;
    if (en.take >= ENROLL[en.step].phrases.length) { en.step++; en.take = 0; }
    enrollRender();
    if (en.step >= ENROLL.length) { en.busy = true; $("#enroll-go").disabled = true; send({ type: "enroll", action: "train" }); }
  } else if (m.action === "train") {
    $$(".enroll__steps i").forEach((d) => (d.className = "done"));
    if (m.ok) {
      $("#enroll-lead").textContent = "JARVIS now knows how you say its name.";
      $("#enroll-phrase").textContent = "All set."; $("#enroll-phrase").classList.remove("small");
      $("#enroll-status").textContent = "Try it: say “Hey JARVIS” from anywhere.";
      $("#enroll-go").textContent = "Done"; $("#enroll-go").onclick = closeEnroll;
      log("ok", "Voice profile <b>trained</b>");
    } else { $("#enroll-status").textContent = m.error; $("#enroll-status").classList.add("err"); $("#enroll-go").textContent = "Start over"; $("#enroll-go").onclick = openEnroll; }
  } else if (m.action === "reset" && !$("#enroll").classList.contains("hidden") && en.step === 0 && en.take === 0) {
    $("#enroll-reset").classList.add("hidden");
  }
}
$("#enroll-open").onclick = openEnroll;
$("#enroll-cancel").onclick = closeEnroll;
$("#enroll-go").onclick = enrollRecord;
$("#enroll-reset").onclick = () => { send({ type: "enroll", action: "reset" }); closeEnroll(); toast("Voice profile removed."); };

/* ---------------------------------------------------------------- wiring */
$("#composer").addEventListener("submit", (e) => { e.preventDefault(); submit(); });
input.addEventListener("input", () => { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 160) + "px"; });
input.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); } });
$("#stop").onclick = cancel; $("#mic").onclick = listen; $("#orb").onclick = listen;
$("#orb").onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); listen(); } };
$("#sheet-allow").onclick = () => answer(currentApproval(), true);
$("#sheet-deny").onclick = () => answer(currentApproval(), false);
$("#btn-convo").onclick = () => toggleDrawer("drawer-convo");
$("#btn-work").onclick = () => toggleDrawer("drawer-work");
$("#scrim").onclick = () => { closeDrawer("drawer-convo"); closeDrawer("drawer-work"); };
$$("[data-close]").forEach((b) => (b.onclick = () => closeDrawer(b.dataset.close)));
$("#voice-toggle").onchange = (e) => setVoice(e.target.checked);
$("#convo-toggle").onchange = (e) => send({ type: "conversation_mode", on: e.target.checked });
$("#wake-toggle").onchange = (e) => send({ type: "wake", on: e.target.checked });
$("#autostart-toggle").onchange = (e) => send({ type: "autostart", on: e.target.checked });
$$("#mode-seg button").forEach((b) => (b.onclick = () => { setMode(b.dataset.mode); send({ type: "set_mode", mode: b.dataset.mode }); }));
$$("#tabs button").forEach((b) => (b.onclick = () => showTab(b.dataset.tab)));
document.addEventListener("keydown", (e) => {
  const paletteOpen = !pal.el.classList.contains("hidden");
  if (e.ctrlKey && (e.key === "k" || e.key === "K")) { e.preventDefault(); paletteOpen ? closePalette() : openPalette(); return; }
  if (paletteOpen) return;
  if (e.ctrlKey && e.key === "[") { e.preventDefault(); toggleDrawer("drawer-convo"); return; }
  if (e.ctrlKey && e.key === "]") { e.preventDefault(); toggleDrawer("drawer-work"); return; }
  const typing = document.activeElement === input && input.value;
  if (pending.size && !typing && (e.key === "y" || e.key === "Y")) { e.preventDefault(); answer(currentApproval(), true); }
  else if (pending.size && !typing && (e.key === "n" || e.key === "N")) { e.preventDefault(); answer(currentApproval(), false); }
  else if (e.ctrlKey && e.code === "Space") { e.preventDefault(); listen(); }
  else if (e.key === "Escape") {
    if (drawerOpen("drawer-convo") || drawerOpen("drawer-work")) { closeDrawer("drawer-convo"); closeDrawer("drawer-work"); }
    else cancel();
  }
});
addEventListener("resize", () => lastState && setMode(lastState.brain.mode));

/* ---------------------------------------------------------------- clock + greeting headline */
function tickClock() { $("#clock").textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false }); }
setInterval(tickClock, 1000); tickClock();
(() => { const hr = new Date().getHours(); $("#headline").textContent = `Good ${hr < 12 ? "morning" : hr < 18 ? "afternoon" : "evening"}.`; })();
island("ready", "Ready");

/* ---------------------------------------------------------------- entrance, once */
let introDone = false;
function intro() {
  if (introDone || !hasGsap() || reduceMotion) return;
  introDone = true;
  gsap.timeline({ defaults: { ease: "expo.out" } })
    .from(".top", { y: -12, opacity: 0, duration: 0.7 })
    .from(".orb", { scale: 0.86, opacity: 0, duration: 1.4 }, 0.1)
    .from(".stage__text > *", { y: 14, opacity: 0, duration: 0.9, stagger: 0.07 }, 0.35)
    .from(".edge", { opacity: 0, duration: 0.6, stagger: 0.08, clearProps: "opacity" }, 0.6)
    .from(".composer", { y: 20, opacity: 0, duration: 0.9, clearProps: "transform,opacity" }, 0.5);
  window.JarvisOrb?.intro();
}
if (window.JarvisOrb) intro(); else addEventListener("orb-ready", intro, { once: true });
setTimeout(() => { if (!window.JarvisOrb) { $("#orb").classList.add("no-webgl"); intro(); } }, 3500);

connect();
input.focus();
// Deep links: #conversation or #workspace open that drawer on load.
if (location.hash === "#conversation") setTimeout(() => openDrawer("drawer-convo"), 300);
if (location.hash.startsWith("#workspace")) setTimeout(() => { openDrawer("drawer-work"); const t = location.hash.split("/")[1]; if (t) showTab(t); }, 300);
