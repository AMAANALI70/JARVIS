/* JARVIS · Live Pipeline
 * Every request is a "turn" that flows through the stages below. The server traces each stage (status,
 * start/end, details) and streams it here over the same authenticated socket the main window uses.
 * Workflow = the node graph, lit up live. Turn Timings = waterfall + latency history. The panel explains
 * each turn: latency breakdown against the 3 s target, the spoken reply, and a plain-English cause analysis. */
"use strict";

const $ = (s, r = document) => r.querySelector(s);
const TOKEN = document.querySelector('meta[name="jarvis-token"]')?.content || "";
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtMs = (ms) => ms == null ? "–" : ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(ms < 10000 ? 2 : 1)} s`;
const fmtS = (ms) => (ms / 1000).toFixed(2);
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

/* ---------------------------------------------------------------- icons */
const ICON = {
  trigger: '<path d="M12 12h.01"/><path d="M8.5 8.5a5 5 0 0 0 0 7M15.5 8.5a5 5 0 0 1 0 7M5.6 5.6a9 9 0 0 0 0 12.8M18.4 5.6a9 9 0 0 1 0 12.8"/>',
  verify: '<path d="M12 3l7 3v6c0 4.2-3 7.5-7 9-4-1.5-7-4.8-7-9V6z"/><path d="M9 12l2 2 4-4"/>',
  record: '<path d="M3 12h3l3-7 4 14 3-7h5"/>',
  stt: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
  reflex: '<path d="M13 2L4 14h7l-1 8 9-12h-7z"/>',
  skill: '<path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/><path d="M4 19V5M9 7h6M9 11h4"/>',
  router: '<circle cx="6" cy="5" r="2"/><circle cx="6" cy="19" r="2"/><circle cx="18" cy="8" r="2"/><path d="M6 7v10M18 10a6 6 0 0 1-6 6H8"/>',
  llm: '<path d="M12 3l1.8 4.7 4.7 1.8-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/><path d="M19 15l.8 2.2 2.2.8-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z"/>',
  guard: '<rect x="5" y="11" width="14" height="10" rx="2.5"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
  tools: '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-.6-.6-2.4z"/>',
  say: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/>',
  tts: '<path d="M11 5L6 9H3v6h3l5 4z"/><path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 5.5a9 9 0 0 1 0 13"/>',
  heard: '<path d="M4 15v-3a8 8 0 0 1 16 0v3"/><rect x="3" y="14" width="5" height="7" rx="2"/><rect x="16" y="14" width="5" height="7" rx="2"/>',
  memory: '<circle cx="6" cy="6" r="2.2"/><circle cx="18" cy="7" r="2.2"/><circle cx="12" cy="18" r="2.2"/><path d="M8.2 6.2l7.6.6M7 8l4 8M17 9l-4 7"/>',
  check: '<path d="M5 12l5 5L20 7"/>', x: '<path d="M6 6l12 12M18 6L6 18"/>',
  warn: '<path d="M12 8v5M12 16.5v.5"/>', info: '<path d="M12 11v6M12 7.5v.5"/>',
};
const svg = (name) => `<svg viewBox="0 0 24 24">${ICON[name] || ""}</svg>`;

/* ---------------------------------------------------------------- the graph */
const CX = 60, RX = 400;            // centre and right columns (left edge of a 250 px node)
const NODES = [
  { id: "trigger", g: "listen", x: CX, y: 64, c: "#30d158", title: "Trigger", sub: () => "wake word · hotkey · typed" },
  { id: "verify", g: "listen", x: CX, y: 150, c: "#64d2ff", title: "Wake check", sub: (i) => i.wake || "voice profile · echo guard" },
  { id: "record", g: "listen", x: CX, y: 236, c: "#ff453a", title: "Voice activity", sub: (i) => `energy VAD · ${i.silence_tail ?? 1.2} s silence ends it` },
  { id: "stt", g: "listen", x: CX, y: 322, c: "#0a84ff", title: "Speech to text", sub: (i) => i.stt || "Whisper" },
  { id: "reflex", g: "think", x: CX, y: 452, c: "#ffd60a", title: "Reflex layer", sub: () => "instant commands · no AI" },
  { id: "skill", g: "think", x: RX, y: 530, c: "#bf5af2", title: "Skills", sub: (i) => `${i.skills ?? 7} playbooks · trigger match` },
  { id: "router", g: "think", x: RX, y: 616, c: "#5e5ce6", title: "Brain router", sub: (i) => `${i.mode || "auto"} mode · tool scoping` },
  { id: "llm", g: "think", x: RX, y: 702, c: "#ff9f0a", title: "LLM", sub: (i, t) => modelOf(t) || i.cloud || "cloud model" },
  { id: "guard", g: "think", x: CX, y: 702, c: "#66d4cf", title: "Guard rails", sub: () => "approvals · tainted-turn check" },
  { id: "tools", g: "think", x: CX, y: 788, c: "#ac8e68", title: "Tools", sub: (i) => `${i.tools ?? 50} tools · registry` },
  { id: "say", g: "speak", x: CX, y: 920, c: "#8e8e93", title: "Spoken line", sub: () => "<say> · mood · screen detail" },
  { id: "tts", g: "speak", x: CX, y: 1006, c: "#ff375f", title: "Voice synthesis", sub: (i) => i.tts || "edge-tts" },
  { id: "heard", g: "speak", x: CX, y: 1092, c: "#30d158", title: "You hear it", sub: () => "playback in the JARVIS window" },
  { id: "memory", g: "speak", x: RX, y: 1006, c: "#7c5cff", title: "Second Brain", sub: (i) => i.vault === false ? "vault not found" : "Obsidian · daily log + memory" },
];
const NODE = Object.fromEntries(NODES.map((n) => [n.id, n]));
const GROUPS = [
  { id: "listen", label: "Listening", y0: 24, y1: 394 },
  { id: "think", label: "Thinking", y0: 412, y1: 858 },
  { id: "speak", label: "Responding", y0: 878, y1: 1162 },
];
// path: which route an edge belongs to (instant = reflex handled it, ai = model, aitools = model used tools)
const EDGES = [
  { from: "trigger", to: "verify" }, { from: "verify", to: "record" }, { from: "record", to: "stt" },
  { from: "stt", to: "reflex" },
  { from: "reflex", to: "skill", fa: "right", ta: "top", path: "ai" },
  { from: "reflex", to: "guard", path: "instant" },
  { from: "skill", to: "router" }, { from: "router", to: "llm" },
  { from: "llm", to: "guard", fa: "left", ta: "right", path: "aitools" },
  { from: "guard", to: "tools" },
  { from: "tools", to: "llm", fa: "right", ta: "bottom", path: "aitools" },
  { from: "tools", to: "say", path: "instant" },
  { from: "llm", to: "say", fa: "right", ta: "right", path: "ai", bend: 120 },
  { from: "say", to: "tts" }, { from: "tts", to: "heard" },
  { from: "say", to: "memory", fa: "right", ta: "left", aside: true },
];
const SEG = {
  end_of_turn: { name: "End of turn", c: "#ff9f0a", tip: "silence JARVIS waits for, to know you've finished" },
  stt: { name: "Speech to text", c: "#0a84ff", tip: "transcribing what you said" },
  think: { name: "Thinking", c: "#bf5af2", tip: "reflex / skills / LLM / tools until the spoken line is ready" },
  tts: { name: "Voice synthesis", c: "#ff375f", tip: "turning the spoken line into audio" },
  playback: { name: "Playback", c: "#8e8e93", tip: "audio reaching the window and starting to play" },
};
const STAGE_NAME = Object.fromEntries(NODES.map((n) => [n.id, n.title]));

/* ---------------------------------------------------------------- state */
const S = {
  turns: new Map(), sel: null, follow: true, info: {}, view: "workflow",
  replay: null, focus: null, live: { s: "wait", text: "Connecting…" }, wakeOn: true,
  pan: { x: 0, y: 0, k: 1 }, sized: false,
};
const sortedTurns = () => [...S.turns.values()].sort((a, b) => a.id - b.id);
const selTurn = () => S.turns.get(S.sel) || null;
const modelOf = (t) => (t?.route && t.route !== "reflex") ? t.route.replace(/^(cloud|local):/, "").split("/").pop() : "";
const nowRel = (t) => Date.now() - t.t0 * 1000;

/** Status of a stage at "now" (or at the replay clock). */
function stageStatus(t, id) {
  const s = t?.stages?.[id];
  if (!s) return "idle";
  if (S.replay && S.replay.id === t.id) {
    const rt = S.replay.at;
    if (s.start == null || rt < s.start) return "idle";
    if (s.end == null || rt < s.end) return s.status === "skipped" ? "skipped" : "live";
    return s.status;
  }
  return s.status;
}
function stageMs(t, id) {
  const s = t?.stages?.[id];
  if (!s || s.status === "skipped") return null;
  if (S.replay && S.replay.id === t.id) {
    if (s.start == null || S.replay.at < s.start) return null;
    return Math.min(S.replay.at, s.end ?? S.replay.at) - s.start;
  }
  if (s.ms != null) return s.ms;
  if (s.status === "live" && s.start != null) return nowRel(t) - s.start;
  return null;
}
const D = (t, id) => t?.stages?.[id]?.detail || {};

const DETAIL = {
  trigger: (d) => [d.how, d.score != null ? `score ${d.score}` : null, d.during].filter(Boolean).join(" · "),
  verify: (d) => d.why || [d.how, d.heard ? `“${d.heard}”` : null].filter(Boolean).join(" · ") || d.note || "",
  record: (d) => d.speech_s != null ? `${d.speech_s} s captured` : "listening…",
  stt: (d) => d.text ? `“${d.text}”` : d.error || d.note || "",
  reflex: (d) => d.hit ? `${d.intent || "command"} · ${Math.round((d.confidence || 0) * 100)}% sure` : d.note || "",
  skill: (d) => d.name || d.note || "",
  router: (d) => [d.brain, d.tools ? `${d.tools} tools in scope` : null].filter(Boolean).join(" · "),
  llm: (d) => [d.steps ? `${d.steps} step${d.steps > 1 ? "s" : ""}` : null, d.first_token_ms != null ? `first token ${fmtMs(d.first_token_ms)}` : null,
               d.waiting ? `rate-limited ${Math.round(d.waiting)} s` : null, d.error].filter(Boolean).join(" · "),
  guard: (d) => d.waiting_for ? (d.approved == null ? `waiting for you: ${d.waiting_for}` : d.approved ? `approved after ${fmtMs(d.waited_ms)}` : "you declined")
                              : d.note || "",
  tools: (d) => (d.calls || []).join(", ") || d.note || "",
  say: (d, t) => t?.said ? `“${t.said}”` : "",
  tts: (d) => d.error || (d.clips ? `${d.clips} clip${d.clips > 1 ? "s" : ""}` : d.sentence ? `“${d.sentence}”` : d.note || ""),
  heard: (d) => d.via || d.note || "",
  memory: (d) => d.error || (d.vault === false ? "vault missing" : d.vault ? `logged${d.memory_synced ? " · memory synced" : ""}` : ""),
};

/* ---------------------------------------------------------------- build the canvas once */
const world = $("#world"), edgesSvg = $("#edges");
const nodeEls = {}, edgeEls = [], labelEls = [];
let geo = {};

function buildGraph() {
  $("#groups").innerHTML = GROUPS.map((g) => `<div class="group" id="g-${g.id}" style="left:${CX - 34}px;top:${g.y0}px;width:${RX + 250 + 34 - (CX - 34)}px;height:${g.y1 - g.y0}px">
      <div class="group__label"><i></i>${g.label.toUpperCase()}</div></div>`).join("");
  const host = $("#nodes");
  for (const n of NODES) {
    const el = document.createElement("div");
    el.className = "node"; el.dataset.id = n.id; el.dataset.s = "idle";
    el.style.left = `${n.x}px`; el.style.top = `${n.y}px`;
    el.style.setProperty("--c", n.c);
    el.innerHTML = `<span class="node__icon">${svg(n.id)}</span><span class="node__title">${n.title}</span>
      <span class="node__status"></span><span class="node__sub"></span>`;
    el.addEventListener("mouseenter", (e) => showNodeTip(n.id, e));
    el.addEventListener("mousemove", moveTip);
    el.addEventListener("mouseleave", hideTip);
    el.addEventListener("click", () => { S.focus = S.focus === n.id ? null : n.id; render(); });
    host.appendChild(el); nodeEls[n.id] = el;
  }
  edgesSvg.innerHTML = `<defs>${["idle", "done", "live", "err"].map((k) =>
    `<marker id="ah-${k}" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
       <path d="M0 1.5L9 5L0 8.5z" style="fill:${k === "live" ? "var(--edge-live)" : k === "err" ? "var(--red)" : k === "done" ? "var(--edge-done)" : "var(--edge)"}"/></marker>`).join("")}</defs>`;
  for (const e of EDGES) {
    const p = document.createElementNS("http://www.w3.org/2000/svg", "path");
    p.setAttribute("class", "edge");
    edgesSvg.appendChild(p);
    const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    dot.setAttribute("r", "3.6"); dot.setAttribute("class", "pulse"); dot.style.display = "none";
    edgesSvg.appendChild(dot);
    const lab = document.createElement("div"); lab.className = "elabel hidden"; world.appendChild(lab);
    edgeEls.push({ e, p, dot }); labelEls.push(lab);
  }
  layoutEdges();
}

function anchor(id, side) {
  const g = geo[id], [x, y, w, h] = [g.x, g.y, g.w, g.h];
  return { top: [x + w / 2, y, 0, -1], bottom: [x + w / 2, y + h, 0, 1], left: [x, y + h / 2, -1, 0], right: [x + w, y + h / 2, 1, 0] }[side];
}
function bez(p0, p1, p2, p3, t) {
  const u = 1 - t;
  return [u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0],
          u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1]];
}
function layoutEdges() {
  for (const n of NODES) { const el = nodeEls[n.id]; geo[n.id] = { x: n.x, y: n.y, w: el.offsetWidth || 260, h: el.offsetHeight || 60 }; }
  edgeEls.forEach(({ e, p, dot }, i) => {
    const a = anchor(e.from, e.fa || "bottom"), b = anchor(e.to, e.ta || "top");
    const dist = Math.hypot(b[0] - a[0], b[1] - a[1]);
    const k = e.bend || clamp(dist * 0.42, 26, 140);
    const p0 = [a[0], a[1]], p1 = [a[0] + a[2] * k, a[1] + a[3] * k], p2 = [b[0] + b[2] * k, b[1] + b[3] * k], p3 = [b[0], b[1]];
    const d = `M${p0} C${p1} ${p2} ${p3}`;
    p.setAttribute("d", d);
    dot.innerHTML = `<animateMotion dur="1.1s" repeatCount="indefinite" path="${d}"/>`;
    const m = bez(p0, p1, p2, p3, e.ta === "right" && e.fa === "right" ? 0.5 : 0.5);
    Object.assign(labelEls[i].style, { left: `${m[0]}px`, top: `${m[1]}px` });
  });
}

/* ---------------------------------------------------------------- per-turn rendering */
function routeOf(t) { return !t?.route ? null : t.route === "reflex" ? "instant" : "ai"; }
function edgeState(e, t) {
  if (!t) return "idle";
  const a = stageStatus(t, e.from), b = stageStatus(t, e.to), r = routeOf(t);
  if (e.path === "instant" && r === "ai") return "skipped";
  if ((e.path === "ai" || e.path === "aitools") && r === "instant") return "skipped";
  if (e.path === "aitools" && r === "ai") {
    const tools = stageStatus(t, "tools");
    if (tools === "skipped" || (tools === "idle" && t.done)) return "skipped";
  }
  if (a === "skipped" && (e.from === "verify" || e.from === "record" || e.from === "stt")) {
    // typed requests jump straight to the reflex layer: keep the spine readable
    return b === "idle" ? "idle" : "skipped";
  }
  if (b === "error") return a === "idle" ? "idle" : "err";
  if (a === "skipped" || b === "skipped") return "skipped";
  if (b === "live") return "live";
  if (a === "error" && b === "idle") return "err";
  if ((a === "done" || a === "error") && b === "done") return "done";
  return "idle";
}
function edgeLabel(e, t) {
  if (!t) return "";
  const key = `${e.from}>${e.to}`, d = (id) => D(t, id);
  switch (key) {
    case "verify>record": return d("verify").how && stageStatus(t, "verify") === "done" ? d("verify").how : "";
    case "record>stt": return d("record").speech_s != null ? `speech ${d("record").speech_s} s` : "";
    case "stt>reflex": return t.source === "typed" ? "typed" : stageMs(t, "stt") != null && stageStatus(t, "stt") === "done" ? `transcript · ${fmtMs(stageMs(t, "stt"))}` : "";
    case "reflex>guard": return routeOf(t) === "instant" ? `instant · ${Math.round((d("reflex").confidence || 0) * 100)}%` : "";
    case "reflex>skill": return routeOf(t) === "ai" ? "to the AI" : "";
    case "router>llm": return d("router").tools ? `${d("router").tools} tools` : "";
    case "llm>guard": { const n = (d("tools").calls || []).length; return routeOf(t) === "ai" && n ? `${n} tool call${n > 1 ? "s" : ""}` : ""; }
    case "tools>llm": return routeOf(t) === "ai" && t.llm_steps > 1 ? `results ↺ ×${t.llm_steps - 1}` : "";
    case "llm>say": return d("llm").first_token_ms != null ? `first token ${fmtMs(d("llm").first_token_ms)}` : "";
    case "tools>say": return routeOf(t) === "instant" && stageStatus(t, "say") === "done" ? "result" : "";
    case "say>tts": return t.mood ? t.mood : "";
    case "tts>heard": { const m = t.marks || {}; return m.audio != null && (m.say_ready ?? m.final) != null ? `first audio ${fmtMs(m.audio - (m.say_ready ?? m.final))}` : ""; }
    default: return "";
  }
}

function slowestStage(t) {
  if (!t?.latency?.total || t.latency.total <= (S.info.target_ms || 3000)) return null;
  let best = null, bms = 0;
  for (const id of ["verify", "stt", "reflex", "skill", "router", "llm", "guard", "tools", "tts"]) {
    const ms = t.stages?.[id]?.ms;
    if (t.stages?.[id]?.status !== "skipped" && ms != null && ms > bms) { best = id; bms = ms; }
  }
  return bms > 400 ? best : null;
}

function renderGraph() {
  const t = selTurn();
  const slow = S.replay ? null : slowestStage(t);
  for (const n of NODES) {
    const el = nodeEls[n.id], st = stageStatus(t, n.id), ms = stageMs(t, n.id);
    el.dataset.s = st;
    el.classList.toggle("is-slow", slow === n.id);
    el.classList.toggle("is-focus", S.focus === n.id);
    const status = st === "live" ? `${ms != null ? fmtMs(ms) : ""}<span class="spin"></span>`
      : st === "done" ? `${ms != null && ms > 0 ? fmtMs(ms) : ""}<span class="tick">${svg("check")}</span>`
      : st === "error" ? `${ms != null && ms > 0 ? fmtMs(ms) : ""}<span class="tick tick--err">${svg("x")}</span>`
      : st === "skipped" ? `skipped <span class="tick tick--skip"></span>` : "";
    el.querySelector(".node__status").innerHTML = status;
    const detail = t && st !== "idle" ? (DETAIL[n.id]?.(D(t, n.id), t) || "") : "";
    el.querySelector(".node__sub").innerHTML = `<b>${esc(n.sub(S.info, t))}</b>${detail ? ` &nbsp;${esc(detail)}` : ""}`;
  }
  for (const g of GROUPS) {
    const live = t && NODES.some((n) => n.g === g.id && stageStatus(t, n.id) === "live");
    $(`#g-${g.id}`).classList.toggle("is-live", !!live);
  }
  edgeEls.forEach(({ e, p, dot }, i) => {
    const s = edgeState(e, t);
    p.setAttribute("class", `edge is-${s}${e.aside ? " is-aside" : ""}`);
    p.setAttribute("marker-end", `url(#ah-${s === "skipped" ? "idle" : s})`);
    dot.style.display = s === "live" ? "" : "none";
    const lab = labelEls[i], text = s === "skipped" ? "" : edgeLabel(e, t);
    lab.textContent = text;
    lab.className = `elabel${text ? "" : " hidden"}${s === "live" ? " is-live" : ""}`;
  });
}

/* ---------------------------------------------------------------- right panel */
function sourceLabel(t) {
  return { wake: "Voice", button: "Voice", "follow-up": "Follow-up", typed: "Typed" }[t.source] || t.source;
}
function turnTitle(t) {
  const parts = [`Turn ${t.id}`, sourceLabel(t)];
  if (t.route) parts.push(t.route === "reflex" ? "Instant" : t.route.startsWith("local") ? "Local" : "Cloud");
  if (t.skill) parts.push(t.skill);
  if (!t.route && t.outcome) parts.push(t.outcome);
  return parts.join(" · ");
}

function renderPanel() {
  const t = selTurn(), all = sortedTurns();
  $("#turn-title").textContent = t ? turnTitle(t) : "No turns yet: say “Hey JARVIS” or send a request";
  $("#follow").classList.toggle("is-on", S.follow);
  const target = S.info.target_ms || 3000;

  // latency
  const lat = t?.latency || {};
  const total = lat.total ?? (t && !t.done && t.marks?.quiet != null ? nowRel(t) - t.marks.quiet : null);
  $("#lat-num").textContent = total != null ? fmtS(total) : "–";
  const badge = $("#lat-badge");
  if (total != null && (lat.total != null || !t.done)) {
    const over = total > target;
    badge.textContent = lat.total == null ? "In progress" : over ? `Over ${target / 1000} s` : `Under ${target / 1000} s`;
    badge.className = `badge ${lat.total == null ? "badge--info" : over ? "badge--bad" : "badge--good"}`;
  } else {
    badge.textContent = t?.outcome ? t.outcome : ""; badge.className = `badge ${t?.outcome ? "badge--info" : ""}`;
  }
  const start = t?.source === "typed" ? "You press Enter" : "You go quiet";
  const end = lat.via === "shown" ? "the reply is on screen" : lat.via === "audio" ? "JARVIS's voice is sent" : "you hear JARVIS";
  $("#lat-caption").textContent = `${start} → ${end} · target ${target / 1000} s`;
  const segs = lat.segments || [];
  const scale = Math.max(total || 0, target) * 1.08;
  $("#segbar").innerHTML = segs.map((s) => `<span class="segbar__seg" style="width:${(s.ms / scale) * 100}%;background:${SEG[s.name]?.c || "#888"}" title="${esc(SEG[s.name]?.name)} ${fmtMs(s.ms)}"></span>`).join("")
    + `<i class="segbar__target" data-l="${target / 1000} s" style="left:${(target / scale) * 100}%"></i>`;
  const order = ["end_of_turn", "stt", "think", "tts", "playback"];
  const byName = Object.fromEntries(segs.map((s) => [s.name, s.ms]));
  $("#seg-rows").innerHTML = order.filter((n) => byName[n] != null || (n !== "end_of_turn" && n !== "stt") || t?.source !== "typed").map((n) => {
    const ms = byName[n];
    return `<div class="seg-row" title="${esc(SEG[n].tip)}"><i style="background:${SEG[n].c}"></i><span>${SEG[n].name}</span>
      ${ms != null && total ? `<small>${Math.round((ms / total) * 100)}%</small>` : ""}<b>${ms != null ? fmtMs(ms) : "–"}</b></div>`;
  }).join("");

  // reply
  $("#reply-you").textContent = t?.text ? `You: “${t.text}”` : t ? (t.source === "typed" ? "" : DETAIL.stt(D(t, "stt")) || "") : "";
  $("#reply-said").textContent = t?.said ? `“${t.said}”` : "";
  const chips = [];
  if (t?.mood) chips.push(`<span class="chip chip--mood">${esc(t.mood)}</span>`);
  if (t?.route) chips.push(`<span class="chip">${esc(t.route === "reflex" ? "instant · no AI" : modelOf(t))}</span>`);
  if (t?.skill) chips.push(`<span class="chip">skill: ${esc(t.skill)}</span>`);
  const calls = D(t, "tools").calls || [];
  if (calls.length) chips.push(`<span class="chip">${calls.length} tool${calls.length > 1 ? "s" : ""}</span>`);
  if (t?.outcome) chips.push(`<span class="chip ${/false|nothing|stopped|error|interrupt|ignored/.test(t.outcome) ? "chip--bad" : "chip--good"}">${esc(t.outcome)}</span>`);
  $("#reply-chips").innerHTML = chips.join("");

  // causes
  const causes = t ? analyse(t) : [];
  $("#cause-sub").textContent = t ? (t.done ? "" : "updating live") : "";
  $("#causes").innerHTML = causes.length ? causes.map((c) => `<li class="cause" data-sev="${c.sev}" data-stage="${c.stage || ""}">
      <span class="cause__icon">${svg(c.sev === "good" ? "check" : c.sev === "info" ? "info" : "warn")}</span>
      <b>${esc(c.title)}</b><p>${esc(c.text)}</p></li>`).join("")
    : `<li class="muted">Nothing to explain yet.</li>`;

  // conversation
  $("#convo-count").textContent = `${all.length} turn${all.length === 1 ? "" : "s"}`;
  const box = $("#convo"), atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  box.innerHTML = all.map((x) => {
    const tot = x.latency?.total, cls = tot == null ? "" : tot > target ? "bad" : "good";
    const time = new Date(x.t0 * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false });
    const you = x.text ? `<div class="bub bub--you">${esc(x.text)}</div>`
      : `<div class="bub bub--note">${esc(x.outcome || (x.done ? "no request" : "listening…"))}${D(x, "verify").heard ? ` · heard “${esc(D(x, "verify").heard)}”` : ""}</div>`;
    const jar = x.said ? `<div class="bub bub--jarvis">${esc(x.said)}</div>` : "";
    return `<div class="cturn${x.id === S.sel ? " is-sel" : ""}" data-id="${x.id}">
      <div class="cturn__meta"><span>#${x.id} · ${esc(sourceLabel(x))} · ${time}</span><b class="${cls}">${tot != null ? fmtS(tot) + " s" : x.done ? "" : "live"}</b></div>${you}${jar}</div>`;
  }).join("");
  if (atBottom || S.follow) box.scrollTop = box.scrollHeight;
}

/* ---------------------------------------------------------------- cause analysis */
function analyse(t) {
  const out = [], target = S.info.target_ms || 3000, d = (id) => D(t, id), ms = (id) => t.stages?.[id]?.ms;
  const lat = t.latency?.total;
  const o = t.outcome || "";
  if (o === "false wake") out.push({ sev: "med", stage: "verify", title: "Wake word rejected",
    text: `Something sounded like “Hey JARVIS” (score ${d("trigger").score ?? "?"}) but the check said no${d("verify").heard ? `: it heard “${d("verify").heard}”` : ""}. If it was really you, lower the wake threshold in Workspace or record more voice samples.` });
  if (o.startsWith("ignored")) out.push({ sev: "info", stage: "verify", title: "Ignored its own voice",
    text: "JARVIS was saying its own name, so the echo guard ignored the wake word. This is expected. Say “Hey JARVIS” again after it finishes, or press Ctrl+Alt+J." });
  if (o === "nothing heard") out.push({ sev: "med", stage: "record", title: "No request after the wake word",
    text: `It woke up but heard no speech afterwards (${d("record").speech_s ?? 0} s captured). Start talking within a second or two of the wake word, or say it all in one breath.` });
  if (o === "stopped" || o === "interrupted") out.push({ sev: "info", title: o === "stopped" ? "Stopped" : "Interrupted",
    text: o === "stopped" ? "You pressed Stop (or Esc), so everything after that point was cancelled." : "A new “Hey JARVIS” cut this turn off (barge-in)." });
  for (const e of t.errors || []) out.push({ sev: "high", stage: /^\w+:/.test(e) ? "tools" : "llm", title: "Error", text: e });
  if (t.stages?.tts?.status === "error") out.push({ sev: "high", stage: "tts", title: "Voice synthesis failed",
    text: d("tts").error || "The online voice didn't return audio, so this reply was silent. A retry runs automatically; check the internet connection." });

  const waits = (t.waits || []).reduce((a, b) => a + b, 0);
  if (waits > 0) out.push({ sev: "high", stage: "llm", title: `Waited ${Math.round(waits)} s for the cloud rate limit`,
    text: "Groq's free tier allows about 8,000 tokens a minute, and back-to-back requests have to wait their turn. Leave a short gap between requests, or move to a paid tier." });
  if (d("guard").waited_ms > 1500) out.push({ sev: "med", stage: "guard", title: `Waited ${fmtMs(d("guard").waited_ms)} for your approval`,
    text: `“${d("guard").waiting_for || "an action"}” needed your OK${d("guard").approved === false ? ", and you declined it" : ""}. Approvals count towards the wait.` });
  if (d("llm").first_token_ms > 2500) out.push({ sev: "med", stage: "llm", title: `The AI took ${fmtMs(d("llm").first_token_ms)} to start answering`,
    text: modelOf(t).match(/qwen|llama|local/i) || t.route.startsWith("local") ? "The local model runs on the CPU, which is slow. Cloud mode answers much faster." : "The cloud model was slow to respond. It's usually under a second, so this is likely load on the provider's side." });
  if (t.llm_steps >= 3) out.push({ sev: "info", stage: "llm", title: `${t.llm_steps} AI round-trips`,
    text: `It called tools ${t.llm_steps - 1} times before answering. Each round-trip adds roughly a second. A skill or a more specific request can cut this down.` });
  for (const s of t.spans || []) {
    if (s.lane === "tools" && s.end != null && s.end - s.start > 2000) out.push({ sev: "med", stage: "tools", title: `${s.label} took ${fmtMs(s.end - s.start)}`,
      text: /web|research|read_webpage|weather/.test(s.label) ? "That tool waits on the internet: search engines and web pages can be slow." : "This tool did a lot of work, or waited on another program." });
  }
  if (ms("stt") > 1500) out.push({ sev: "med", stage: "stt", title: `Transcription took ${fmtMs(ms("stt"))}`,
    text: /faster-whisper|CPU/i.test(S.info.stt || "") ? "Local Whisper on the CPU is slow. STT_ENGINE=groq is several times faster." : "The cloud transcription was slow, possibly because of the network." });
  const segs = Object.fromEntries((t.latency?.segments || []).map((s) => [s.name, s.ms]));
  if (segs.tts > 1500) out.push({ sev: "med", stage: "tts", title: `Voice synthesis took ${fmtMs(segs.tts)}`,
    text: "The online neural voice was slow to return the first sentence. Shorter spoken lines start sooner." });
  if (segs.playback > 900) out.push({ sev: "info", stage: "heard", title: `Playback started ${fmtMs(segs.playback)} after the audio was sent`,
    text: "The window took a while to start the audio. It may have been busy, or still finishing the previous clip." });
  if (t.route === "reflex") out.push({ sev: "good", stage: "reflex", title: "Instant path: no AI needed",
    text: `The reflex layer recognised “${d("reflex").intent || "the command"}” (${Math.round((d("reflex").confidence || 0) * 100)}% sure) and acted directly.` });
  if (t.skill) out.push({ sev: "info", stage: "skill", title: `Skill “${t.skill}” guided the answer`, text: "Its playbook steps and tools were loaded for this request." });

  if (lat != null) {
    const slow = slowestStage(t);
    if (lat <= target) out.unshift({ sev: "good", title: `Under the ${target / 1000} s target (${fmtS(lat)} s)`, text: "From the moment you finished to the moment JARVIS started answering." });
    else if (slow) out.unshift({ sev: "high", stage: slow, title: `Slowest stage: ${STAGE_NAME[slow]} (${fmtMs(t.stages[slow].ms)})`,
      text: `That's ${Math.round((t.stages[slow].ms / lat) * 100)}% of the ${fmtS(lat)} s you waited.` });
    if (t.source !== "typed" && segs.end_of_turn) out.push({ sev: "info", stage: "record", title: `${fmtMs(segs.end_of_turn)} to know you'd finished`,
      text: "JARVIS waits for a short silence before it's sure you've stopped talking. Every voice turn includes this." });
  }
  const rank = { high: 0, med: 1, good: 2, info: 3 };
  return out.slice(0, 1).concat(out.slice(1).sort((a, b) => rank[a.sev] - rank[b.sev])).slice(0, 8);
}

/* ---------------------------------------------------------------- timings view */
function renderTimings() {
  const t = selTurn(), target = S.info.target_ms || 3000;
  $("#wf-title").textContent = t ? turnTitle(t) : "";
  const wf = $("#waterfall");
  if (!t) { wf.innerHTML = `<div class="wf-empty">No turn selected yet.</div>`; }
  else {
    const rows = [];
    const add = (name, color, bars) => rows.push({ name, color, bars });
    const st = (id) => t.stages?.[id];
    const bar = (id, label) => { const s = st(id); if (!s || s.start == null) return [];
      return [{ start: s.start, end: s.end ?? nowRel(t), label: label ?? (s.ms != null ? fmtMs(s.ms) : ""), kind: s.status === "skipped" ? "skip" : s.status === "error" ? "error" : "work" }]; };
    for (const id of ["verify", "record", "stt", "reflex", "skill", "router"]) {
      const s = st(id); if (!s || s.status === "skipped") continue;
      add(STAGE_NAME[id], NODE[id].c, bar(id));
    }
    const llmBars = (t.spans || []).filter((s) => s.lane === "llm").map((s) => ({ start: s.start, end: s.end ?? nowRel(t), label: s.label, kind: s.kind === "wait" ? "wait" : "work", tick: s.first }));
    if (llmBars.length) add("LLM", NODE.llm.c, llmBars);
    const guard = (t.spans || []).filter((s) => s.lane === "guard").map((s) => ({ start: s.start, end: s.end ?? nowRel(t), label: "your approval", kind: "wait" }));
    if (guard.length) add("Approval", NODE.guard.c, guard);
    const tools = (t.spans || []).filter((s) => s.lane === "tools").map((s) => ({ start: s.start, end: s.end ?? nowRel(t), label: s.label, kind: s.kind === "error" ? "error" : "work" }));
    if (tools.length) add("Tools", NODE.tools.c, tools);
    const m = t.marks || {};
    if (m.tts_start != null || m.audio != null) add("Voice synthesis", NODE.tts.c, [{ start: m.tts_start ?? m.final ?? m.audio, end: m.audio ?? nowRel(t), label: m.audio != null ? fmtMs(m.audio - (m.tts_start ?? m.final ?? m.audio)) : "", kind: "work" }]);
    if (m.heard != null) add("You hear it", NODE.heard.c, [{ start: m.audio ?? m.heard, end: m.heard, label: "", kind: "work", tick: m.heard }]);
    if (st("memory")?.start != null) add("Second Brain", NODE.memory.c, bar("memory"));
    const ends = rows.flatMap((r) => r.bars.map((b) => b.end)).concat([m.heard ?? 0, (m.quiet ?? 0) + target]);
    const max = Math.max(1000, ...ends.filter((x) => x != null)) * 1.04;
    const X = (v) => `${(clamp(v, 0, max) / max) * 100}%`;
    const step = [100, 250, 500, 1000, 2000, 5000, 10000, 20000, 30000, 60000].find((s) => max / s <= 8) || 120000;
    let axis = ""; for (let v = 0; v <= max; v += step) axis += `<span style="left:${X(v)}">${v ? fmtMs(v) : "0"}</span>`;
    const marks = [];
    if (m.quiet != null) marks.push(`<div class="wf-mark" style="left:${X(m.quiet)}"><span>${t.source === "typed" ? "sent" : "you went quiet"}</span></div>`);
    if (m.quiet != null) marks.push(`<div class="wf-mark wf-mark--target" style="left:${X(m.quiet + target)}"><span>target</span></div>`);
    if (m.heard != null) marks.push(`<div class="wf-mark wf-mark--heard" style="left:${X(m.heard)}"><span>you heard it</span></div>`);
    wf.innerHTML = `<div class="wf-axis">${axis}</div><div class="wf-marks">${marks.join("")}</div>` + rows.map((r) => `<div class="wf-row">
      <span class="wf-name"><i style="background:${r.color}"></i>${esc(r.name)}</span><div class="wf-track">${r.bars.map((b) => `
        <div class="wf-bar wf-bar--${b.kind}" style="left:${X(b.start)};width:calc(${X(b.end)} - ${X(b.start)});background:${r.color}" title="${esc(r.name)}: ${esc(b.label)} (${fmtMs(b.start)} → ${fmtMs(b.end)})">${esc(b.label)}</div>
        ${b.tick != null && b.tick !== b.end ? `<i class="wf-tick" style="left:${X(b.tick)}" title="first token"></i>` : ""}`).join("")}</div></div>`).join("");
  }

  // stats over every turn with a latency
  const all = sortedTurns(), withLat = all.filter((x) => x.latency?.total != null), ls = withLat.map((x) => x.latency.total).sort((a, b) => a - b);
  const pct = (p) => ls.length ? ls[clamp(Math.ceil(p * ls.length) - 1, 0, ls.length - 1)] : null;   // nearest-rank
  const med = (arr) => { const s = arr.slice().sort((a, b) => a - b), n = s.length;
    return n ? (n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2) : null; };
  const inst = med(withLat.filter((x) => x.route === "reflex").map((x) => x.latency.total));
  const ai = med(withLat.filter((x) => x.route && x.route !== "reflex").map((x) => x.latency.total));
  const slowCount = {}; withLat.forEach((x) => { const s = slowestStage(x); if (s) slowCount[s] = (slowCount[s] || 0) + 1; });
  const topSlow = Object.entries(slowCount).sort((a, b) => b[1] - a[1])[0];
  const falseWakes = all.filter((x) => x.outcome === "false wake").length;
  const under = ls.length ? Math.round((ls.filter((v) => v <= target).length / ls.length) * 100) : null;
  const stat = (k, v, u = "") => `<div class="stat"><small>${k}</small><b>${v ?? "–"}</b>${u ? `<span>${u}</span>` : ""}</div>`;
  $("#stats").innerHTML = stat("Median", ls.length ? fmtS(med(ls)) : null, "s") + stat("90th percentile", pct(0.9) != null ? fmtS(pct(0.9)) : null, "s")
    + stat("Under target", under, "%") + stat("Instant replies", inst != null ? fmtS(inst) : null, "s median")
    + stat("AI replies", ai != null ? fmtS(ai) : null, "s median") + stat("Most common bottleneck", topSlow ? STAGE_NAME[topSlow[0]] : "none", topSlow ? `${topSlow[1]}×` : "")
    + stat("False wakes", falseWakes, `of ${all.filter((x) => x.source === "wake").length} wakes`);

  // history chart
  const recent = all.slice(-40), hmax = Math.max(target * 1.6, ...recent.map((x) => x.latency?.total || 0)) * 1.05;
  const H = (v) => `${(v / hmax) * 100}%`;
  $("#history-chart").innerHTML = `<div class="haxis" style="bottom:calc(22px + ${(0)}%)"><span>0</span></div>
    <div class="haxis haxis--target" style="bottom:calc(22px + (100% - 30px) * ${target / hmax})"><span>${target / 1000}s</span></div>`
    + recent.map((x) => {
      const tot = x.latency?.total;
      if (tot == null) return `<div class="hbar hbar--none${x.id === S.sel ? " is-sel" : ""}" data-id="${x.id}" style="height:8%" title="#${x.id}: ${esc(x.outcome || "no latency")}"><small>${x.id}</small></div>`;
      return `<div class="hbar${x.id === S.sel ? " is-sel" : ""}" data-id="${x.id}" style="height:calc((100% - 30px) * ${tot / hmax})" title="#${x.id} · ${fmtS(tot)} s · ${esc(x.text || x.outcome || "")}">
        ${(x.latency.segments || []).map((s) => `<span style="height:${(s.ms / tot) * 100}%;background:${SEG[s.name]?.c}"></span>`).join("")}<small>${x.id}</small></div>`;
    }).join("");
  $("#seg-legend").innerHTML = Object.values(SEG).map((s) => `<span title="${esc(s.tip)}"><i style="background:${s.c}"></i>${s.name}</span>`).join("");
}

/* ---------------------------------------------------------------- tooltips */
const tip = $("#tip");
function showNodeTip(id, ev) {
  const t = selTurn(), s = t?.stages?.[id], n = NODE[id];
  const rows = s ? Object.entries(s.detail || {}).filter(([, v]) => v !== "" && v != null).map(([k, v]) =>
    `<div><span class="muted">${esc(k.replace(/_/g, " "))}:</span> ${esc(Array.isArray(v) ? v.join(", ") : typeof v === "object" ? JSON.stringify(v) : v)}</div>`).join("") : "";
  tip.innerHTML = `<b>${esc(n.title)}</b> <span class="muted">${esc(n.sub(S.info, t))}</span>
    ${s ? `<div style="margin-top:6px">${esc(s.status)}${s.ms != null ? ` · ${fmtMs(s.ms)}` : ""}${s.start != null ? ` · starts at +${fmtMs(s.start)}` : ""}</div>${rows}` : `<div class="muted" style="margin-top:4px">Not reached in this turn.</div>`}`;
  tip.classList.remove("hidden"); moveTip(ev);
}
function moveTip(ev) { tip.style.left = `${Math.min(ev.clientX + 14, innerWidth - 330)}px`; tip.style.top = `${Math.min(ev.clientY + 14, innerHeight - tip.offsetHeight - 10)}px`; }
function hideTip() { tip.classList.add("hidden"); }

/* ---------------------------------------------------------------- status pill + clock */
function setLive(s, text) { S.live = { s, text }; const p = $("#status"); p.dataset.s = s; $("#status-text").textContent = text; }
let speakTimer = null;
function idleText() { return S.wakeOn ? "Waiting for “Hey JARVIS”" : "Ready"; }
function onEvent(m) {
  switch (m.type) {
    case "listening":
      if (m.on) setLive("listen", m.follow_up ? "Listening (conversation)…" : "Listening…");
      else if (m.transcribing) setLive("think", "Transcribing…");
      break;
    case "user": case "thinking": setLive("think", "Thinking…"); break;
    case "tool_start": setLive("think", `Running ${m.name}…`); break;
    case "confirm": setLive("wait", `Waiting for your approval: ${m.tool}`); break;
    case "ratelimit": setLive("wait", `Rate-limited, resuming in ${m.seconds}s`); break;
    case "audio": setLive("speak", "Speaking"); clearTimeout(speakTimer); speakTimer = setTimeout(() => setLive("idle", idleText()), 4000); break;
    case "idle": case "stopped": if (S.live.s !== "speak") setLive("idle", idleText()); break;
    case "telemetry": S.wakeOn = !!m.wake?.on; if (S.live.s === "idle") setLive("idle", idleText()); break;
  }
}
setInterval(() => {
  const t = selTurn();
  if (t && !t.done) { const s = nowRel(t) / 1000; $("#clock").textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${(s % 60).toFixed(1).padStart(4, "0")}`; }
  else $("#clock").textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
  if ((t && !t.done) || S.replay) schedule();
}, 100);

/* ---------------------------------------------------------------- render loop */
let pending = false;
function schedule() { if (!pending) { pending = true; requestAnimationFrame(() => { pending = false; render(); }); } }
function render() {
  renderGraph();
  renderPanel();
  if (S.view === "timings") renderTimings();
}

/* ---------------------------------------------------------------- socket */
let ws, retry = 0;
function connect() {
  ws = new WebSocket(`ws://${location.host}/ws?t=${encodeURIComponent(TOKEN)}`);
  ws.onopen = () => { retry = 0; setLive("idle", idleText()); };
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.type === "trace_history") {
      S.info = m.info || {}; S.wakeOn = S.info.wake_on !== false;
      for (const t of m.turns || []) S.turns.set(t.id, t);
      const last = sortedTurns().slice(-1)[0];
      if (last && (S.follow || S.sel == null)) S.sel = last.id;
      setLive("idle", idleText()); schedule(); return;
    }
    if (m.type === "trace" && m.turn) {
      const t = m.turn, isNew = !S.turns.has(t.id);
      S.turns.set(t.id, t);
      if (S.turns.size > 120) S.turns.delete(sortedTurns()[0].id);
      // follow the newest turn, except a wake being checked while another turn is still live (it may be false)
      const cur = selTurn();
      if (isNew && S.follow && (t.source !== "wake" || !cur || cur.done)) { S.sel = t.id; S.focus = null; S.replay = null; }
      else if (S.follow && t.source === "wake" && !t.done && t.stages?.record) S.sel = t.id;   // adopted: it's real
      schedule(); return;
    }
    if (m.type === "state" && m.presence) S.wakeOn = !!m.presence.wake;
    onEvent(m);
  };
  ws.onclose = () => { setLive("off", "Disconnected, retrying…"); setTimeout(connect, Math.min(8000, 600 * 2 ** retry++)); };
}

/* ---------------------------------------------------------------- pan & zoom */
const vp = $("#viewport");
function applyPan() { world.style.transform = `translate(${S.pan.x}px, ${S.pan.y}px) scale(${S.pan.k})`; $("#zoom-level").textContent = `${Math.round(S.pan.k * 100)}%`; }
function fit() {
  const r = vp.getBoundingClientRect(), W = RX + 250 + 70, Hh = GROUPS[GROUPS.length - 1].y1 + 30;
  const k = clamp(Math.min((r.width - 40) / W, (r.height - 110) / Hh), 0.35, 1.15);
  S.pan = { k, x: (r.width - W * k) / 2 + 20 * k, y: 56 };
  applyPan();
}
function zoomAt(f, cx, cy) {
  const k = clamp(S.pan.k * f, 0.3, 2.2), r = vp.getBoundingClientRect();
  cx ??= r.width / 2; cy ??= r.height / 2;
  S.pan.x = cx - ((cx - S.pan.x) / S.pan.k) * k; S.pan.y = cy - ((cy - S.pan.y) / S.pan.k) * k; S.pan.k = k; applyPan();
}
let drag = null;
vp.addEventListener("pointerdown", (e) => { if (e.target.closest(".node")) return; drag = { x: e.clientX, y: e.clientY, px: S.pan.x, py: S.pan.y }; vp.classList.add("dragging"); vp.setPointerCapture(e.pointerId); });
vp.addEventListener("pointermove", (e) => { if (!drag) return; S.pan.x = drag.px + e.clientX - drag.x; S.pan.y = drag.py + e.clientY - drag.y; applyPan(); });
vp.addEventListener("pointerup", () => { drag = null; vp.classList.remove("dragging"); });
vp.addEventListener("wheel", (e) => {
  e.preventDefault();
  const r = vp.getBoundingClientRect();
  if (e.ctrlKey || e.metaKey) zoomAt(Math.exp(-e.deltaY * 0.0022), e.clientX - r.left, e.clientY - r.top);
  else { S.pan.x -= e.deltaX; S.pan.y -= e.deltaY; applyPan(); }
}, { passive: false });
$("#zoom-in").onclick = () => zoomAt(1.15);
$("#zoom-out").onclick = () => zoomAt(1 / 1.15);
$("#zoom-fit").onclick = fit;
addEventListener("resize", () => { if (S.view === "workflow") fit(); });

/* ---------------------------------------------------------------- replay: play a finished turn back in real time */
$("#replay").onclick = () => {
  const t = selTurn(); if (!t) return;
  const ends = Object.values(t.stages || {}).map((s) => s.end ?? 0).concat(Object.values(t.marks || {}));
  const total = Math.max(500, ...ends.filter((v) => v != null));
  const speed = Math.max(1, total / 8000);         // long turns play faster: never more than ~8 s
  const start = performance.now();
  S.replay = { id: t.id, at: 0 };
  const tick = () => {
    if (!S.replay) return;
    S.replay.at = (performance.now() - start) * speed;
    if (S.replay.at >= total) { S.replay = null; schedule(); return; }
    schedule(); requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
};

/* ---------------------------------------------------------------- controls */
function selectTurn(id, { follow = false } = {}) {
  if (!S.turns.has(id)) return;
  S.sel = id; S.focus = null; S.replay = null;
  const last = sortedTurns().slice(-1)[0];
  S.follow = follow || (last && last.id === id && S.follow);
  if (!follow && last && last.id !== id) S.follow = false;
  schedule();
}
$("#convo").addEventListener("click", (e) => { const c = e.target.closest(".cturn"); if (c) selectTurn(+c.dataset.id); });
$("#history-chart").addEventListener("click", (e) => { const b = e.target.closest(".hbar"); if (b) selectTurn(+b.dataset.id); });
$("#causes").addEventListener("click", (e) => {
  const c = e.target.closest(".cause"); if (!c?.dataset.stage) return;
  S.focus = c.dataset.stage; if (S.view !== "workflow") switchView("workflow"); schedule();
});
$("#prev").onclick = () => { const ids = sortedTurns().map((t) => t.id), i = ids.indexOf(S.sel); if (i > 0) selectTurn(ids[i - 1]); };
$("#next").onclick = () => { const ids = sortedTurns().map((t) => t.id), i = ids.indexOf(S.sel); if (i >= 0 && i < ids.length - 1) selectTurn(ids[i + 1]); };
$("#follow").onclick = () => { S.follow = !S.follow; if (S.follow) { const last = sortedTurns().slice(-1)[0]; if (last) S.sel = last.id; } schedule(); };
function switchView(v) {
  S.view = v;
  document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("is-on", b.dataset.view === v));
  $("#view-workflow").classList.toggle("hidden", v !== "workflow");
  $("#view-timings").classList.toggle("hidden", v !== "timings");
  if (v === "workflow") requestAnimationFrame(fit);
  schedule();
}
document.querySelectorAll(".tab").forEach((b) => b.addEventListener("click", () => switchView(b.dataset.view)));
$("#panel-toggle").onclick = () => { $("#layout").classList.toggle("no-panel"); requestAnimationFrame(fit); };
const themeKey = "jarvis-pipeline-theme";
function setTheme(th) { document.documentElement.dataset.theme = th; try { localStorage.setItem(themeKey, th); } catch { /* private mode */ } }
try { const saved = localStorage.getItem(themeKey); if (saved) document.documentElement.dataset.theme = saved; } catch { /* ignore */ }
$("#theme").onclick = () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
$("#ask").addEventListener("submit", (e) => {
  e.preventDefault();
  const v = $("#ask-input").value.trim();
  if (!v || ws?.readyState !== 1) return;
  ws.send(JSON.stringify({ type: "chat", text: v }));
  $("#ask-input").value = ""; S.follow = true;
});
addEventListener("keydown", (e) => {
  if (e.target.matches("input")) return;
  if (e.key === "ArrowLeft") $("#prev").click();
  else if (e.key === "ArrowRight") $("#next").click();
  else if (e.key === "f") fit();
  else if (e.key === "l") $("#follow").click();
});

/* ---------------------------------------------------------------- go */
buildGraph();
requestAnimationFrame(() => { layoutEdges(); fit(); render(); });
connect();
