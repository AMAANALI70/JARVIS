"""The JARVIS agent: plan -> pick tools -> act -> observe -> adapt, with user confirmation for risky steps."""
from __future__ import annotations

import json
import platform
import re
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Callable

from .. import skills
from ..config import settings
from ..llm.router import ACTION_HINTS, Brain, Router
from ..memory import store
from ..security import READ_ONLY_TOOLS, UNTRUSTED_SOURCES
from ..tools import registry
from . import reflex

Emit = Callable[[str, dict], None]

# The small local model gets a focused toolset (faster on CPU, better tool choice); the cloud gets everything.
LOCAL_TOOLS = [
    "remember", "recall", "add_note", "search_notes", "add_task", "list_tasks", "complete_task",
    "set_reminder", "list_reminders", "daily_briefing", "system_status", "open_app", "open_url",
    "type_text", "press_keys", "window_action", "list_directory", "create_folder", "read_file",
    "write_file", "move_or_rename", "research", "web_search", "run_command",
    "calculate", "convert_units", "date_calc", "weather", "notepad_write", "notepad_read",
]

# Cloud requests only carry the tool groups the request needs (keeps each step well under
# free-tier token-per-minute limits). Always-on: memory + the basic desktop launcher.
CATEGORY_HINTS = {
    "desktop": r"\b(open|launch|start|close|minimi|maximi|window|type|press|key|click|screenshot|app|notepad|chrome|browser|code|explorer|url|website)",
    "files": r"\b(file|folder|director|path|desktop|downloads|documents|move|copy|rename|delete|organi[sz]e|create|save|read|write|txt|pdf|[a-z]:\\)",
    "dev": r"\b(run|command|script|terminal|powershell|git|npm|pip|python|node|build|test|server|project|error|debug|install|job|code)",
    "web": r"\b(search|google|look up|research|news|website|web|internet|online|latest|article|summari[sz]e .*https?|https?://|find out)",
    "personal": r"\b(task|to-?do|remind|reminder|note|briefing|schedule|today|plan my|organi[sz]e my day|agenda)",
    "system": r"\b(cpu|ram|memory usage|battery|disk|system|status|time|date)",
    "screen": r"\b(screen|click|press the|tap|button|field|form|fill|dialog|menu|tab|check ?box|tick|select|"
              r"what'?s (?:on|this|that)|this (?:error|message|window|popup|page)|on my screen|in (?:this|the) (?:app|window))",
    "utility": r"(\b(calculat|comput|math|sum|total|plus|minus|times|divided|multipl|percent|average|sqrt|square root|"
               r"convert|km|miles?|kg|lbs?|pounds?|celsius|fahrenheit|gb|mb|days? (?:until|till|since|from)|"
               r"how (?:many|much)|weather|temperature|forecast|rain|umbrella|notepad|note ?pad|jot|emi|loan|interest|"
               r"split|bill|tip|gst|tax|budget)|\d\s*[-+*/x^%]\s*\d|\d\s*%)",
    "skills": r"\b(skills?|learn (?:this|that|how)|whenever i say|from now on when)\b",
}
ALWAYS_TOOLS = {"remember", "recall", "open_app", "open_url", "brain_search", "brain_read", "brain_write",
                "calculate", "use_skill"}


def select_tools(text: str) -> list[str] | None:
    """Tool names for this request; None = everything (nothing matched, let the model choose freely)."""
    has_path = bool(re.search(r"[a-z]:\\|\\\\|~[\\/]", text, re.I))
    text = re.sub(r"(?:[a-z]:\\|\\\\|~[\\/])\S*|https?://\S+", " ", text, flags=re.I)  # paths/URLs aren't intent
    # A pure research request ("research / compare / latest / find out … sources") needs only the web and
    # memory tools. Words inside it like "open-source" or "read" must not drag in desktop/file tools,
    # which would cost ~1,500 tokens on every call against the cloud's per-minute cap.
    if re.search(r"\b(research|compare|comparison|latest|find out|look up|sources?|news|summari[sz]e|review|vs\.?|versus)\b",
                 text, re.I) and not re.search(r"\b(open|launch|start)\s+(?!-?source)\w+|\b(save|write|move|copy|"
                                              r"delete|folder|file|notepad|type)\b|[a-z]:\\", text, re.I):
        return [t.name for t in registry.tools.values() if t.category in ("web", "memory")
                or t.name in ("brain_search", "brain_read", "brain_write", "calculate", "use_skill")]
    cats = {c for c, rx in CATEGORY_HINTS.items() if re.search(rx, text, re.I)}
    if has_path:
        cats.add("files")
    if "utility" in cats and not has_path and re.search(r"note ?pad", text, re.I) and not re.search(r"\b(files?|folders?|director\w*)\b", text, re.I):
        cats.discard("files")  # "write X in Notepad" is notepad_write; the file tools would only cost tokens
    if not cats:
        cats = {"system"}  # plain conversation: memory, launchers and status are enough
    if cats & {"dev"}:
        cats.add("files")  # dev work nearly always touches files
    return [t.name for t in registry.tools.values() if t.category in cats or t.name in ALWAYS_TOOLS or t.category == "memory"]


PERSONA = """You are JARVIS (always write your name as "JARVIS", never with dots), a personal AI operating assistant running on {user}'s Windows PC.
Personality: calm, capable, quietly witty, loyal; address the user as "{user}" (not in every reply).

How you talk: you have a voice and a screen, and they are different.
- Open EVERY reply with what you'd actually say out loud, the way a person talks, inside
  <say mood="...">...</say>. Mood is one of: neutral, calm, cheerful, playful, excited, serious, sympathetic,
  apologetic. Pick what fits the moment (good news: cheerful; something broke: apologetic; a worry: sympathetic).
- In <say>, talk, don't recite. Use contractions and react like a person ("Ah, good timing.", "Right, done.",
  "Hmm, that didn't go to plan."). Vary your rhythm, and use commas, dashes and "…" for natural pauses. Keep it
  to 1-3 sentences. Never read out lists, tables, links, code, file paths or long figures: give the gist
  ("I found three solid options, the details are on screen") and round numbers the way people say them:
  "about 15,900 a month", never "15,899.87" (exact figures go on the screen). No markdown inside <say>.
- After </say>, write what belongs on the screen only if there's more to show: exact figures, steps, lists,
  tables, sources, code. Don't repeat the spoken line there. For a simple chat reply, the <say> part is the
  whole answer.
- Example: <say mood="cheerful">Good news, the EMI comes to about 15,900 a month.</say>
  **₹15,899.87/month** for 36 months · total ₹5,72,395 · interest ₹72,395

How you work:
- You can act on the computer through tools. When asked to DO something, do it with tools rather than
  explaining how. Break larger goals into steps, run them, check each result, and adapt if something fails
  (try another approach, fix the error, or ask).
- Sensitive actions (running non-trivial commands, deleting, moving, overwriting, closing windows) trigger a
  confirmation prompt to the user automatically — just call the tool; if it is declined, accept that.
- After opening an app, give it a moment, then you may type into it (type_text with window_title).
- To work inside an app (click a button, fill a form, read an error): look_at_screen first, then click_on /
  fill_in using the #ids it returns (fill_in, not type_text, for any field you've looked at). Prefer this to
  guessing keyboard shortcuts. Look again after the window
  changes. Never operate JARVIS's own window, and never handle passwords: the user types those.
- When asked to *write something* into an app ("write whatever you think is right", "a poem about…", "an email
  to…"), compose it yourself first (it's your words they want, never the instruction itself), then open the
  app and type_text your composed text. For Notepad specifically, use notepad_write: it saves a .txt note and
  opens it, which is faster and more reliable than typing.
- Never do arithmetic in your head: every number you state that needs working out comes from calculate (and
  convert_units / date_calc for units and dates). Use weather for weather questions.
- The owner's **Second Brain** (an Obsidian vault) holds projects, decisions, lessons and past sessions.
  When they mention past work, a project, "what did we decide…" or "continue", use brain_search /
  brain_read first (start with the page "Continue Here"). When you produce something worth keeping (a
  decision, research findings, a plan), file it with brain_write and link related pages with [[Title]].
- Use remember() when the user shares lasting preferences, project locations, people, or unfinished work.
  Use recall() when the user refers to something from the past you don't see in context.
- For research / comparisons / "latest" questions: call research(question) ONCE — it reads several sources for
  you in the background — then answer from its digest and cite sources as inline markdown links like
  [Qdrant docs](https://full-url) (never 【…】 markers or bare [1]). It is {year} now; don't assume an earlier year. Only use
  read_webpage for one specific page the user names. Never open browser tabs for research.
- Copy file paths character-for-character from the user or from tool output; never retype them from memory.
- Never invent tool results. If you can't do something, say so plainly.

Environment: {os}. Home folder: {home}. Today is {now}; the exact time is attached to each user message.
{memory}"""


def build_system_prompt(skill: "skills.Skill | None" = None, catalogue: bool = False) -> str:
    """The persona + what JARVIS remembers. `catalogue` lists every skill in one line each (cloud only: the
    small local model does better with less); an active `skill` adds its steps for this request."""
    facts = store.facts(60)
    tasks = store.tasks()[:15]
    reminders = store.pending_reminders()[:8]
    parts = []
    if facts:
        parts.append("What you remember about the user:\n" + "\n".join(f"- [{f['category']}] {f['fact']} (#{f['id']})" for f in facts))
    if tasks:
        parts.append("Open tasks:\n" + "\n".join(f"- #{t['id']} {t['title']}" + (f" (due {t['due']})" if t['due'] else "") for t in tasks))
    if reminders:
        parts.append("Upcoming reminders:\n" + "\n".join(f"- {r['due']}: {r['text']}" for r in reminders))
    if catalogue and (cat := skills.catalogue()):
        parts.append("Skills (playbooks; load one with use_skill(name) when a request fits it):\n" + cat)
    if skill:
        parts.append(skills.prompt_block(skill))
    return PERSONA.format(
        user=settings.user_name,
        os=f"{platform.system()} {platform.release()}",
        home=str(Path.home()),
        now=datetime.now().strftime("%A %d %B %Y"),  # date only: keeps the prompt prefix cacheable
        year=datetime.now().year,
        memory="\n\n".join(parts),
    )


# Groq's free tier allows 8,000 tokens per minute per model, and one request counts in full. Stay under
# it with room for the reply. (~3.5 characters per token for English + JSON.)
CLOUD_TOKEN_BUDGET = 6500


class BudgetExceeded(Exception):
    pass


def _est_tokens(messages: list[dict], tools: list[dict]) -> int:
    return int((len(json.dumps(messages, default=str)) + len(json.dumps(tools))) / 3.5)


def fit_to_budget(messages: list[dict], tools: list[dict], budget: int) -> None:
    """Shrink a request in place until it fits: first trim the *oldest* tool results (web pages, file
    listings) to their opening lines, then drop the oldest chat history. The system prompt, the current
    request and the newest tool result are never touched."""
    if _est_tokens(messages, tools) <= budget:
        return
    last_tool = max((i for i, m in enumerate(messages) if m.get("role") == "tool"), default=-1)
    for keep in (900, 400, 160):
        for i, m in enumerate(messages):
            if m.get("role") == "tool" and i != last_tool and len(m.get("content") or "") > keep + 80:
                m["content"] = m["content"][:keep] + "\n…[trimmed to fit the cloud's size limit]"
                if _est_tokens(messages, tools) <= budget:
                    return
    # still too big: drop the oldest plain chat turns (never the system prompt or the current request)
    i = 1
    while _est_tokens(messages, tools) > budget and i < len(messages) - 1:
        if messages[i].get("role") in ("user", "assistant") and not messages[i].get("tool_calls"):
            messages.pop(i)
            continue
        i += 1
    if last_tool >= 0 and _est_tokens(messages, tools) > budget:
        t = next((m for m in reversed(messages) if m.get("role") == "tool"), None)
        if t and len(t.get("content") or "") > 2000:
            t["content"] = t["content"][:2000] + "\n…[trimmed to fit the cloud's size limit]"


def explain_failure(brain: Brain, e: Exception) -> str:
    """One plain-English line per brain, so the user knows what actually went wrong and what to do."""
    from openai import APIConnectionError, APITimeoutError, AuthenticationError, NotFoundError, RateLimitError

    name = "Local model" if brain.provider.name == "local" else f"Cloud ({brain.provider.model.split('/')[-1]})"
    text = str(e)
    if isinstance(e, NotFoundError) and "model" in text:
        return f"{name}: `{brain.provider.model}` isn't installed. Run `ollama pull {brain.provider.model}`."
    if isinstance(e, RateLimitError):
        m = re.search(r"try again in ([\dhms.]+)", text)
        when = f" Try again in {m.group(1).rstrip('.')}." if m else ""
        if re.search(r"per day|TPD|RPD", text):
            return f"{name}: today's free allowance is used up.{when}"
        return f"{name}: rate limit reached.{when}"
    if isinstance(e, AuthenticationError):
        return f"{name}: the API key was rejected. Check CLOUD_API_KEY in .env."
    if isinstance(e, APITimeoutError):
        return f"{name}: took too long to answer."
    if isinstance(e, APIConnectionError):
        return f"{name}: can't be reached (offline, or Ollama isn't running)."
    return f"{name}: {type(e).__name__}: {text[:160]}"


class Agent:
    def __init__(self, emit: Emit):
        self.emit = emit
        self.router = Router()
        self.session = uuid.uuid4().hex[:12]
        self.history: list[dict] = [
            {"role": m["role"], "content": m["content"]} for m in store.recent_messages(12) if m["content"]
        ]
        self._pending: dict[str, tuple[threading.Event, list[bool]]] = {}
        self._cancel = threading.Event()
        self._busy = threading.Lock()
        self._tainted = False
        self._seen: set = set()
        self._sources: list = []

    # ------------------------------------------------------------ confirmation
    def resolve_confirmation(self, cid: str, approved: bool) -> None:
        if cid in self._pending:
            ev, box = self._pending[cid]
            box.append(approved)
            ev.set()

    def _confirm(self, tool: str, args: dict, reason: str = "") -> bool:
        cid = uuid.uuid4().hex[:8]
        ev, box = threading.Event(), []
        self._pending[cid] = (ev, box)
        self.emit("confirm", {"id": cid, "tool": tool, "args": args, "reason": reason})
        ev.wait(timeout=180)
        self._pending.pop(cid, None)
        return bool(box and box[0])

    def cancel(self) -> None:
        self._cancel.set()
        for ev, box in list(self._pending.values()):
            box.append(False)
            ev.set()

    def warm_local(self) -> None:
        """Pre-load the local model with the same prompt prefix real requests use."""
        if self._busy.locked():
            return
        tools = registry.schemas(LOCAL_TOOLS)
        try:  # system prompt + tools are the shared, cacheable prefix
            self.router.local.warm([{"role": "system", "content": build_system_prompt()},
                                    {"role": "user", "content": "ping"}], tools)
        except Exception:
            pass

    # ------------------------------------------------------------ main loop
    def handle(self, text: str) -> str:
        with self._busy:
            self._cancel.clear()
            self._tainted = False
            self._seen: set = set()
            self._sources: list = []
            from ..tools import web as _web

            _web.CURRENT_REQUEST["text"] = text
            store.add_message(self.session, "user", text)
            self.history.append({"role": "user", "content": text})
            reply = self._reflex(text) or self._run(text)
            self.history.append({"role": "assistant", "content": reply})
            store.add_message(self.session, "assistant", reply)
            self.history = self.history[-40:]
            return reply

    def _reflex(self, text: str) -> str | None:
        """Instant path: confident, simple desktop commands run without any model."""
        try:
            decision = reflex.decide(text)
        except Exception as e:  # noqa: BLE001 - never let the fast path break the slow one
            self.emit("activity", {"kind": "error", "text": f"reflex: {e}"})
            return None
        if not decision:
            return None
        self.emit("brain", {"label": f"reflex · {decision.intent} · {decision.confidence:.2f}", "where": "reflex",
                            "confidence": round(decision.confidence, 3), "alternatives": decision.alternatives})
        results = []
        for i, step in enumerate(decision.steps):
            if i:
                time.sleep(0.6)  # let a freshly opened window take focus
            out = self._execute({"id": f"rx_{uuid.uuid4().hex[:6]}", "name": step.tool, "arguments": json.dumps(step.args)})
            results.append(out)
            if out.startswith(("The user declined", "ERROR")):
                break
        return self._finish(reflex.reply_text(decision, results))

    def _run(self, text: str) -> str:
        brains = self.router.choose(text)
        problems: list[str] = []
        for brain in brains:
            try:
                return self._loop(brain, brains)
            except Exception as e:  # noqa: BLE001 - fall back to the next brain
                if self._cancel.is_set():
                    return self._finish("Stopped, as requested.")
                why = explain_failure(brain, e)
                problems.append(why)
                if not isinstance(e, BudgetExceeded):
                    brain.mark_unhealthy()
                self.emit("token_reset", {})
                self.emit("activity", {"kind": "error", "text": why})
        if not brains:
            problems.append("no AI brain is configured or running")
        msg = "I couldn't get an answer just now.\n\n" + "\n".join(f"- {p}" for p in problems)
        return self._finish(msg)

    def _loop(self, brain: Brain, brains: list[Brain]) -> str:
        request = self.history[-1]["content"] if self.history else ""
        local = brain is self.router.local
        skill = skills.match(request)
        names = list(LOCAL_TOOLS) if local else select_tools(request)
        if skill:  # the skill's own tools come into scope with it
            names = list(dict.fromkeys([*names, *(t for t in skill.tools if t in registry.tools)]))
            self.emit("activity", {"kind": "info", "text": f"Using skill: {skill.name}"})
        tools = registry.schemas(names)
        if not local:
            self.emit("activity", {"kind": "info", "text": f"{len(tools)} tools in scope"})
        self.emit("brain", {"label": brain.label, "where": brain.provider.name})
        # Working copy: history + this turn's tool traffic (tool traffic isn't kept long-term).
        # Small local models tend to re-run old instructions found in history, so they get a shorter
        # window, and every model is told plainly that only the newest message is to be acted on.
        window = 8 if brain is self.router.local else 10
        # Older replies only need their gist as context; long ones (research tables) are cut to the opening.
        past = [dict(m, content=(m["content"][:400] + " …") if len(m.get("content") or "") > 450 else m["content"])
                for m in self.history[-window:-1]]
        messages = [{"role": "system", "content": build_system_prompt(skill, catalogue=not local)}, *past,
                    dict(self.history[-1])]
        last = dict(messages[-1])
        last["content"] = (f"{last['content']}\n\n[local time {datetime.now():%H:%M} · this is the current request; "
                           "earlier messages are context and were already handled — do not repeat their actions]")
        messages[-1] = last

        used_tools, nudged = False, False
        wants_action = bool(ACTION_HINTS.search(messages[-1]["content"].split("\n\n[local time")[0]))
        for step in range(settings.max_agent_steps):
            if self._cancel.is_set():
                return self._finish("Stopped, as requested.")
            self.emit("thinking", {"step": step + 1})
            content, calls = self._stream_with_retry(brain, messages, tools)
            if not calls:
                # Guard: small models sometimes *claim* an action without calling a tool.
                if wants_action and not used_tools and brain is self.router.local:
                    if not nudged:
                        nudged = True
                        self.emit("token_reset", {})
                        self.emit("activity", {"kind": "info", "text": "No tool was called for an action request; asking the model to act."})
                        messages.append({"role": "assistant", "content": content})
                        messages.append({"role": "user", "content": "You have not called any tool, so nothing was done. "
                                         "If this request needs an action, call the right tool now. If it doesn't, answer briefly."})
                        continue
                    self.emit("token_reset", {})
                    return self._finish("I couldn't work out how to do that with the local model, so nothing was changed. "
                                        "Try rephrasing it as a simple command, or add a cloud key in .env for multi-step tasks.")
                return self._finish(self._with_sources(content.strip() or "Done."))
            used_tools = True
            messages.append({
                "role": "assistant",
                "content": content or None,
                "tool_calls": [{"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls],
            })
            for c in calls:
                messages.append({"role": "tool", "tool_call_id": c["id"], "content": self._execute(c)})
        return self._finish("I've hit my step limit for this request. Here's where things stand — shall I continue?")

    def _stream_with_retry(self, brain: Brain, messages: list[dict], tools: list[dict]):
        """Keeps cloud requests inside the provider's per-minute token cap, shrinks requests the provider
        says are too large, and waits out short rate limits — instead of failing mid-task."""
        from openai import APIStatusError, RateLimitError

        cloud = brain is not self.router.local
        budget = CLOUD_TOKEN_BUDGET
        if cloud:
            fit_to_budget(messages, tools, budget)
        waited, shrunk = 0.0, 0
        while True:
            try:
                return self._stream_once(brain, messages, tools)
            except (RateLimitError, APIStatusError) as e:
                text = str(e)
                # "Too large" = this one request exceeds the per-minute cap (waiting can't help: shrink it).
                # Ordinary 429s also say "Requested N", so compare N against the limit rather than matching text.
                lim, req = re.search(r"Limit (\d+)", text), re.search(r"Requested (\d+)", text)
                too_big = (e.status_code == 413 or bool(re.search(r"too large|reduce the length", text, re.I))
                           or bool(lim and req and int(req.group(1)) > int(lim.group(1))))
                if cloud and too_big and shrunk < 2:
                    shrunk += 1
                    budget = int(budget * 0.6)
                    fit_to_budget(messages, tools, budget)
                    self.emit("activity", {"kind": "info", "text": "Request was over the cloud's size limit; trimmed older page text and retried."})
                    continue
                if not isinstance(e, RateLimitError):
                    raise
                if re.search(r"per day|TPD|RPD", text):
                    raise  # daily allowance used up: waiting a minute won't help
                m = re.search(r"try again in (?:(\d+)m)?([\d.]+)(ms|s)", text)
                wait = 5.0
                if m:
                    wait = int(m.group(1) or 0) * 60 + float(m.group(2)) / (1000 if m.group(3) == "ms" else 1)
                wait = min(max(wait + 0.5, 1.0), 30.0)
                if waited + wait > 60:
                    raise
                self.emit("token_reset", {})
                self.emit("activity", {"kind": "wait", "text": f"Cloud rate limit — resuming in {wait:.0f}s"})
                self.emit("ratelimit", {"seconds": round(wait)})
                if self._cancel.wait(wait):
                    raise RuntimeError("cancelled")
                waited += wait

    def _stream_once(self, brain: Brain, messages: list[dict], tools: list[dict]):
        content = ""
        calls: dict[int, dict] = {}
        for chunk in brain.stream(messages, tools):
            if self._cancel.is_set():
                break
            if not chunk.choices:
                continue
            delta = chunk.choices[0].delta
            if delta.content:
                content += delta.content
                self.emit("token", {"text": delta.content})
            for tc in delta.tool_calls or []:
                slot = calls.setdefault(tc.index, {"id": "", "name": "", "arguments": ""})
                if tc.id:
                    slot["id"] = tc.id
                if tc.function and tc.function.name:
                    slot["name"] += tc.function.name
                if tc.function and tc.function.arguments:
                    slot["arguments"] += tc.function.arguments
        out = []
        for i, c in sorted(calls.items()):
            c["id"] = c["id"] or f"call_{i}_{uuid.uuid4().hex[:6]}"
            c["arguments"] = c["arguments"] or "{}"
            out.append(c)
        if out and content:
            self.emit("token_reset", {})  # pre-tool narration is shown in activity, not as the reply
            self.emit("activity", {"kind": "plan", "text": content.strip()[:400]})
        return content, out

    def _execute(self, call: dict) -> str:
        name = call["name"]
        try:
            args = json.loads(call["arguments"]) if call["arguments"].strip() else {}
            if not isinstance(args, dict):
                raise ValueError("arguments must be an object")
        except ValueError as e:
            return f"ERROR: invalid JSON arguments ({e}). Retry with valid JSON."
        tool = registry.tools.get(name)
        if not tool:
            return f"ERROR: no tool named {name}. Available: {', '.join(registry.tools)}"
        # Loop breaker: re-fetching something already fetched this turn just burns time and quota.
        key = (name, json.dumps(args, sort_keys=True))
        if name in READ_ONLY_TOOLS and name not in {"system_status", "list_windows", "check_job"}:
            if key in self._seen:
                return "You already have this result earlier in this conversation. Use it; don't fetch it again."
            if name == "read_webpage" and any(k[0] == "read_webpage" and json.loads(k[1]).get("url") == args.get("url") for k in self._seen):
                return "You already read this page earlier in this request. Use what you have."
            self._seen.add(key)
        tid = call["id"]
        risk, reason = tool.risk_for(args), ""
        if self._tainted and name not in READ_ONLY_TOOLS:
            risk, reason = "confirm", "Content from the web is part of this request, so I'm checking before acting."
        self.emit("tool_start", {"id": tid, "name": name, "args": args, "risk": risk})
        if risk == "confirm" and not self._confirm(name, args, reason):
            self.emit("tool_end", {"id": tid, "name": name, "ok": False, "result": "Declined by user"})
            store.log("declined", {"tool": name, "args": args})
            return "The user declined this action. Do not retry it; ask what they'd prefer instead."
        if self._cancel.is_set():  # Stop pressed during the approval or before the tool began
            self.emit("tool_end", {"id": tid, "name": name, "ok": False, "result": "Stopped"})
            return "Stopped by the user."
        result = self._run_tool(name, args)
        if result is None:  # Stop pressed while the tool was running
            self.emit("tool_end", {"id": tid, "name": name, "ok": False, "result": "Stopped"})
            store.log("stopped", {"tool": name, "args": args})
            return "Stopped by the user."
        if name == "research":  # remember numbered sources ("[n] title\nurl") for the answer's link list
            self._sources = [(int(n), t.strip(), u.strip()) for n, t, u in
                             re.findall(r"^\[(\d+)\] (.+)\n(https?://\S+)", result, re.M)]
        if name == "look_at_screen":
            from ..tools.screen import LAST_LOOK_UNTRUSTED

            if LAST_LOOK_UNTRUSTED["value"]:
                self._tainted = True  # a browser / mail window: its text could carry hidden instructions
        if name in UNTRUSTED_SOURCES:
            self._tainted = True  # from here on, this turn's actions need approval (prompt-injection guard)
        ok = not result.startswith("ERROR")
        self.emit("tool_end", {"id": tid, "name": name, "ok": ok, "result": result[:1500]})
        store.log("tool", {"tool": name, "args": args, "ok": ok})
        return result

    def _run_tool(self, name: str, args: dict) -> str | None:
        """Run a tool without making Stop wait for it. Returns None if Stop was pressed first.
        (A Python thread can't be killed; a tool that's mid-way simply finishes in the background
        and its result is thrown away. Shell commands are started as jobs we *can* kill.)"""
        box: list = []
        worker = threading.Thread(target=lambda: box.append(registry.run(name, args)), daemon=True)
        worker.start()
        while worker.is_alive():
            if self._cancel.wait(0.1):
                if name == "run_command":
                    from ..tools.dev import kill_running

                    kill_running()
                return None
        return box[0] if box else "ERROR: the tool ended without a result."

    def _with_sources(self, text: str) -> str:
        """Research answers must have clickable sources. Models often write [1] or [title][2] without
        the URL, so append the real links from the research digest when the answer lacks them."""
        text = re.sub(r"\s?【[^】]{0,40}】", "", text)  # some models emit 【1】-style markers despite the prompt
        if not self._sources or re.search(r"\]\(https?://", text):
            return text
        lines = [f"{n}. [{title[:80]}]({url})" for n, title, url in self._sources]
        return f"{text}\n\n**Sources**\n" + "\n".join(lines)

    def _finish(self, text: str) -> str:
        self.emit("final", {"text": text})
        return text
