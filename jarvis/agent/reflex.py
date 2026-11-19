"""Reflex layer: instant, model-free handling of common desktop commands.

Every candidate gets a confidence score = how well the sentence matches a command pattern
x how well the target (app / window) resolves. Above the threshold JARVIS acts immediately
(milliseconds, no LLM); anything uncertain, compound or conversational falls through to the
LLM brain. Risky actions still go through the normal confirmation flow.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

THRESHOLD = 0.78

FILLER = re.compile(
    r"^(?:(?:hey|ok|okay|hi)\s+)?(?:jarvis[,\s]+)?(?:(?:can|could|would|will)\s+you\s+|please\s+|kindly\s+|"
    r"i\s+(?:want|need)\s+(?:you\s+)?to\s+|go\s+ahead\s+and\s+|just\s+)*",
    re.I,
)


@dataclass
class Step:
    tool: str
    args: dict


@dataclass
class Decision:
    intent: str
    confidence: float
    steps: list[Step] = field(default_factory=list)
    reply: str = ""
    alternatives: list[tuple[str, float]] = field(default_factory=list)


def _clean(text: str) -> str:
    t = text.strip().rstrip(".!?").strip()
    t = FILLER.sub("", t)
    return re.sub(r"\s+(?:for me|please|now|right now)$", "", t, flags=re.I).strip()


def _strip_quotes(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'“”":
        return s[1:-1]
    return s.strip("“”\"'")


def _url_like(s: str) -> bool:
    return bool(re.fullmatch(r"(https?://)?[\w-]+(\.[\w-]+)+(/\S*)?", s.strip()))


COMPOSE = re.compile(
    r"\b(you|your|yourself|ur|u)\b"                                         # refers to JARVIS: "whatever YOU feel"
    r"|\b(whatever|something|anything|some\s+\w+\s+(?:thing|words|lines|ideas)|whichever)\b"   # vague: needs choosing
    r"|^(?:a|an|some|my|our|the|today'?s|tomorrow'?s)\s"                    # a description: "a poem", "the summary"
    r"|\b(about|regarding|on the topic|describing|explaining|summar\w*|poem|haiku|story|essay|email|e-mail|letter|"
    r"joke|quote|list of|plan for|agenda|draft|paragraph|note (?:on|about|for)|message (?:to|for)|reply to|"
    r"motivat\w+|inspir\w+|creative|random|interesting|nice|funny)\b"     # a kind of writing
    r"|^(?:what|how|why|when|who|which)\b",                                 # "write what time it is"
    re.I,
)


def dictation_or_compose(body: str) -> tuple[str, str]:
    """Is the text after "type"/"write" words to type verbatim, or an instruction to compose something?

    Returns ("dictate", text) or ("compose", body). Quotes or an explicit colon always mean dictation;
    otherwise any compose signal (refers to JARVIS, vague, a kind of writing, a question) means compose.
    """
    raw = body.strip()
    if re.match(r"^[\"'“”‘’]", raw) or re.match(r"^(?:this|these words|the following|exactly)\s*:", raw, re.I):
        return "dictate", _strip_quotes(re.sub(r"^(?:this|these words|the following|exactly)\s*:\s*", "", raw, flags=re.I))
    if re.match(r"^:\s*", raw):
        return "dictate", _strip_quotes(raw.lstrip(": "))
    return ("compose", raw) if COMPOSE.search(raw) else ("dictate", _strip_quotes(raw))


def _screen_match(target: str) -> float:
    """Confidence that `target` names a clickable element in the user's current window (0 = not there)."""
    try:
        import uiautomation as auto

        from ..tools import screen

        with auto.UIAutomationInitializerInThread():
            hwnd = screen._user_window()
            if not hwnd or screen._check_allowed(hwnd):
                return 0.0
            c = screen._match_by_name(hwnd, target)
            if c is None:
                return 0.0
            name = (c.Name or "").strip().lower()
            t = target.strip().strip("'\"“”").lower()
            return 0.95 if name == t else 0.85 if name.startswith(t) else 0.0
    except Exception:  # noqa: BLE001 - never let the fast path break the slow one
        return 0.0


MATH_WORDS = re.compile(
    r"\b(?:what'?s|what is|whats|calculate|compute|evaluate|work out|solve|how much is|tell me|plus|minus|times|"
    r"multiplied|divided|by|into|of|percent|per|cent|squared|cubed|square|cube|root|sqrt|cbrt|sin|cos|tan|asin|"
    r"acos|atan|log|log10|log2|ln|exp|abs|round|floor|ceil|factorial|pi|tau|mod|modulo|to|the|power|raised|"
    r"equals|is|equal)\b", re.I)


def _utility_reflex(t: str) -> Decision | None:
    """Maths, unit conversion, day counts, weather and 'write X in Notepad': exact tools, no model needed.
    Runs before the compound-sentence check, because '1,000 + 5' or 'milk, eggs and bread' aren't compound."""
    from ..tools import utility

    low = t.lower()
    # write / note something in Notepad (dictation only; "a poem in notepad" is a writing job for the model)
    m = re.fullmatch(r"(?:write|type|put|note(?: down)?|jot(?: down)?|save)\s+(.+?)\s+(?:in|into|on|to)\s+"
                     r"(?:a\s+)?(?:new\s+)?(?:notepad|note ?pad)(?:\s+(?:file|note))?", t, re.I | re.S)
    if m:
        kind, body = dictation_or_compose(m.group(1))
        if kind == "compose":
            return None
        title = " ".join(re.sub(r"[^\w\s'-]", " ", body).split()[:6])
        return Decision("notepad_write", 0.95, [Step("notepad_write", {"text": body, "title": title})],
                        "Done, it's in Notepad.")
    # unit conversion: "convert 5 km to miles", "100 f in c", "what is 70 kg in pounds"
    m = re.fullmatch(r"(?:convert\s+|what(?:'s| is)\s+|how (?:many|much) is\s+)?(-?[\d.,]+)\s*(°?\s*[a-z][a-z/ ²³0-9]*?)\s+"
                     r"(?:to|in|into)\s+(°?\s*[a-z][a-z/ ²³0-9]*?)", low)
    if m:
        try:
            args = {"value": float(m.group(1).replace(",", "")), "from_unit": m.group(2).strip(), "to_unit": m.group(3).strip()}
        except ValueError:
            args = None
        if args and not utility.convert_units(**args).startswith("ERROR"):
            return Decision("convert", 0.95, [Step("convert_units", args)], "")
    # days until / since
    m = re.fullmatch(r"how many days (?:until|till|to|before|left (?:until|till|for)|are left (?:until|till|for))\s+(.+)", low)
    if m:
        try:
            utility.parse_date(m.group(1), future=True)
            return Decision("date_calc", 0.95, [Step("date_calc", {"end": m.group(1)})], "")
        except ValueError:
            return None
    # weather
    m = re.fullmatch(r"(?:what(?:'s| is) the |how(?:'s| is) the )?weather(?: like)?(?: (?:in|at|for) ([a-z][a-z .,'-]+?))?"
                     r"(?: today| now| right now)?", low)
    # (not "weather in Hubli, and how many days until…": a second question is a job for the model)
    if m and (m.group(1) or utility.settings.home_city) and not re.search(r"\b(and|then|also|but|plus)\b|\?.", low):
        return Decision("weather", 0.95, [Step("weather", {"place": (m.group(1) or "").strip()})], "")
    # plain maths: digits, operators and maths words only ("what's 15% of 240", "2^10", "sqrt 144")
    if re.search(r"\d", low) and not re.search(r"[a-z]{2,}", MATH_WORDS.sub(" ", low)):
        try:
            utility.evaluate(t)
        except ValueError:
            return None
        return Decision("calculate", 0.97, [Step("calculate", {"expression": t})], "")
    return None


def decide(text: str) -> Decision | None:
    """Return a confident Decision, or None to hand the request to the LLM."""
    from ..tools.desktop import find_window_scored, resolve_app

    t = _clean(text)
    low = t.lower()
    if not t or len(t) > 300:
        return None
    quick = _utility_reflex(t)
    if quick:
        return quick
    cands: list[Decision] = []

    # open X and type Y   (the one compound command worth a reflex)
    m = re.fullmatch(r"(?:open|launch|start)\s+(.+?)\s+and\s+(?:type|write)(?=[\s:])(?:\s+in(?:\s+it)?)?\s*(.+)", t, re.I | re.S)
    if m:
        kind, body = dictation_or_compose(m.group(2))
        if kind == "compose":
            return None  # "write whatever you feel is right" = a writing task: the model composes, then types
        label, target, score = resolve_app(m.group(1))
        if target is not None:
            cands.append(Decision("open_and_type", 0.95 * score, [
                Step("open_app", {"name": m.group(1)}),
                Step("type_text", {"text": body, "window_title": label if score >= 0.95 else ""}),
            ], f"Done — {label} is open and the text is in."))

    # anything else compound ("and then", "after that", ";") or multi-sentence goes to the LLM
    if not cands and (re.search(r"\b(and|then|after that|also)\b|[;,]", low) and not low.startswith(("type ", "write "))):
        return None
    if not cands and re.search(r"[.!?]\s+\w", t) and not low.startswith(("type ", "write ")):
        return None

    # open / launch an app, or a website
    m = re.fullmatch(r"(?:open|launch|start|run|fire up|bring up)\s+(?:up\s+)?(.+)", t, re.I)
    if m and not cands:
        target_txt = m.group(1).strip()
        if _url_like(target_txt):
            cands.append(Decision("open_url", 0.97, [Step("open_url", {"url": target_txt})], f"Opening {target_txt}."))
        elif not re.search(r"[\\/:]|\b(project|folder|file|my\s+\w+\s+project)\b", target_txt, re.I):
            label, target, score = resolve_app(target_txt)
            if target is not None:
                cands.append(Decision("open_app", 0.97 * score, [Step("open_app", {"name": target_txt})], f"Opening {label}."))

    # window management
    m = re.fullmatch(r"(close|quit|exit|minimi[sz]e|maximi[sz]e|restore|focus(?: on)?|switch to|go to|show)\s+(.+)", t, re.I)
    if m and not cands:
        verb, name = m.group(1).lower(), m.group(2)
        if verb in {"go to", "show"} and _url_like(name):
            cands.append(Decision("open_url", 0.95, [Step("open_url", {"url": name})], f"Opening {name}."))
        else:
            action = {"close": "close", "quit": "close", "exit": "close", "restore": "restore"}.get(verb)
            action = action or ("minimize" if verb.startswith("minimi") else "maximize" if verb.startswith("maximi") else "focus")
            win, score = find_window_scored(name)
            base = 0.95 if verb not in {"go to", "show"} else 0.8
            if win is not None:
                cands.append(Decision(f"window_{action}", base * score,
                                      [Step("window_action", {"title": win.title, "action": action})],
                                      f"{action.capitalize()}d {win.title.split(' - ')[-1]}." if action != "focus" else f"Switched to {win.title.split(' - ')[-1]}."))

    # minimise everything
    if re.fullmatch(r"(?:show (?:the )?desktop|minimi[sz]e (?:all|everything)(?: windows)?)", low):
        cands.append(Decision("show_desktop", 0.97, [Step("press_keys", {"keys": "win+d"})], "Desktop cleared."))

    # typing / key presses
    m = re.fullmatch(r"(?:type|write)(?=[\s:])(?:\s+out)?\s*(.+)", t, re.I | re.S)
    if m and not cands:
        kind, body = dictation_or_compose(m.group(1))
        if kind == "compose":
            return None  # "type a poem about rain" = compose first
        cands.append(Decision("type_text", 0.9, [Step("type_text", {"text": body})], "Typed."))
    m = re.fullmatch(r"(?:press|hit)\s+((?:(?:ctrl|control|alt|shift|win|windows|cmd|tab|enter|return|esc|escape|space|backspace|delete|del|home|end|up|down|left|right|page ?up|page ?down|f\d{1,2}|[a-z0-9])(?:\s*(?:\+|plus|and)\s*)?)+)", low)
    if m:
        keys = re.sub(r"\s*(?:\+|plus|and)\s*", "+", m.group(1).strip()).replace("control", "ctrl").replace("return", "enter").replace("escape", "esc")
        keys = keys.replace("page up", "pageup").replace("page down", "pagedown")
        cands.append(Decision("press_keys", 0.93, [Step("press_keys", {"keys": keys})], f"Pressed {keys}."))

    # click a named button / menu / tab in the window the user is using (verified to exist first)
    m = re.fullmatch(r"(?:click|press|tap|hit|select)\s+(?:on\s+)?(?:the\s+)?[\"'“]?(.+?)[\"'”]?"
                     r"(?:\s+(?:button|link|tab|menu|option|checkbox|icon))?", t, re.I)
    if m and not cands and len(m.group(1)) <= 40:
        conf = _screen_match(m.group(1))
        if conf:
            cands.append(Decision("click_on", conf, [Step("click_on", {"target": m.group(1)})], f"Clicked {m.group(1)}."))

    # web search
    # "google X" opens a browser search; a *question* ("search the web: what is …?") is for the model to
    # answer with web_search, not a browser tab.
    m = re.fullmatch(r"(?:google|search|look up)(?:\s+(?:google|the web|the internet|online|on google|on the web))?"
                     r"(?:\s+for)?\s*:?\s*(.+)", t, re.I)
    if m and not cands:
        q = m.group(1).strip()
        question = bool(re.match(r"(?:what|who|whom|whose|when|where|why|how|which|is|are|was|were|does|do|did|can|"
                                 r"could|should|will|would)\b", q, re.I)) or text.strip().endswith("?")
        if not question:
            cands.append(Decision("web_search_open", 0.85, [Step("open_url", {"url": q})], f"Searching for {q}."))

    # quick info
    if re.fullmatch(r"(?:what(?:'s| is) the time|what time is it|time|tell me the time)", low):
        cands.append(Decision("time", 0.98, [], f"It's {datetime.now():%H:%M}."))
    if re.fullmatch(r"(?:what(?:'s| is) (?:the )?date(?: today)?|what day is (?:it|today)|today's date)", low):
        cands.append(Decision("date", 0.98, [], f"It's {datetime.now():%A, %d %B}."))
    if re.fullmatch(r"(?:system status|status report|how(?:'s| is) (?:my |the )?(?:system|pc|computer)(?: doing)?|(?:cpu|ram|memory|battery)(?: usage| status)?)", low):
        cands.append(Decision("system_status", 0.95, [Step("system_status", {})], ""))
    if re.fullmatch(r"(?:take a |grab a )?screenshot|capture (?:the )?screen", low):
        cands.append(Decision("screenshot", 0.96, [Step("take_screenshot", {})], "Screenshot saved."))

    # reminders and tasks
    m = re.fullmatch(r"remind me (?:in|after) (\d+(?:\.\d+)?)\s*(min(?:ute)?s?|hours?|hrs?|seconds?|secs?)\s+(?:to\s+|about\s+|that\s+)?(.+)", t, re.I)
    if m:
        n, unit = float(m.group(1)), m.group(2).lower()
        minutes = n * 60 if unit.startswith("h") else n / 60 if unit.startswith("s") else n
        cands.append(Decision("set_reminder", 0.96, [Step("set_reminder", {"text": m.group(3), "in_minutes": minutes})], ""))
    m = re.fullmatch(r"(?:add (?:a )?task|add to (?:my )?(?:to-?do|tasks)|new task)[:\s]+(.+)", t, re.I)
    if m:
        cands.append(Decision("add_task", 0.95, [Step("add_task", {"title": m.group(1)})], f"Added: {m.group(1)}."))
    if re.fullmatch(r"(?:what are |show |list )?(?:my )?(?:tasks|to-?dos?|to-?do list)(?: for today)?", low):
        cands.append(Decision("list_tasks", 0.93, [Step("list_tasks", {})], ""))

    if not cands:
        return None
    cands.sort(key=lambda d: d.confidence, reverse=True)
    best = cands[0]
    best.alternatives = [(d.intent, round(d.confidence, 2)) for d in cands[1:3]]
    return best if best.confidence >= THRESHOLD else None


def _say_number(s: str) -> tuple[str, bool]:
    """A figure the way a person says it: '1.414213562' -> ('1.41', True = rounded)."""
    try:
        v = float(s.replace(",", ""))
    except ValueError:
        return s, False
    if v.is_integer():
        return f"{int(v):,}", False
    r = round(v, 0 if abs(v) >= 100 else 1 if abs(v) >= 10 else 2)
    out = f"{r:,.2f}".rstrip("0").rstrip(".") if not float(r).is_integer() else f"{int(r):,}"
    return out, abs(r - v) > 1e-9


def _clock(h: int, m: int) -> str:
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


_UNIT_WORDS = {"°C": "degrees Celsius", "°F": "degrees Fahrenheit", "K": "kelvin", "km/h": "kilometres an hour",
               "mph": "miles an hour", "m/s": "metres a second"}


def spoken_line(decision: Decision, results: list[str], display: str) -> tuple[str, str] | None:
    """What JARVIS says out loud for an instant command, and in what mood: a person's answer, not the
    screen text read out ("That's 360." rather than "15% of 2,400 = 360"). None = say the display as is."""
    import random

    first = results[0] if results else ""
    if first.startswith(("ERROR", "Could not", "No window")):
        return random.choice(["Hmm, that didn't work.", "Sorry, I couldn't do that.", "That one didn't go through."]), "apologetic"
    it = decision.intent
    if it == "calculate" and " = " in first:
        val, rounded = _say_number(first.rsplit(" = ", 1)[1])
        val = f"about {val}" if rounded else val
        return random.choice([f"That's {val}.", f"That comes to {val}.", f"It's {val}."]), "neutral"
    if it == "convert" and " = " in first:
        num, _, unit = first.rsplit(" = ", 1)[1].partition(" ")
        val, rounded = _say_number(num)
        return f"That's {'about ' if rounded else ''}{val} {_UNIT_WORDS.get(unit, unit)}.", "neutral"
    if it == "date_calc":
        m = re.search(r": (\d+) days?.*?(ago)?\.$", first)
        if m:
            n, ago = int(m.group(1)), bool(m.group(2))
            from ..tools.utility import _NAMED

            end = decision.steps[0].args.get("end", "").strip().lower()
            name = end.title() if end in _NAMED else "That"
            if ago:
                return f"{name} was {n} days ago.", "neutral"
            w, d = divmod(n, 7)
            weeks = f", {'just over ' if d else 'exactly '}{w} weeks" if w >= 2 else ""
            return f"{name} is {n} day{'s' if n != 1 else ''} away{weeks}.", "cheerful" if end in _NAMED else "neutral"
    if it == "weather":
        m = re.match(r"(.*?): now ([\d.-]+)°C \(feels ([\d.-]+)°C\), ([^,]+),", first)
        today = re.search(r"Today: [^,]+, ([\d.-]+)–([\d.-]+)°C, (\d+)% chance of rain", first)
        if m:
            city, t, feels, cond = m.group(1).split(",")[0], float(m.group(2)), float(m.group(3)), m.group(4)
            said_cond = {"clear sky": "clear", "mainly clear": "mostly clear"}.get(cond, cond)
            line = f"It's {round(t)} degrees and {said_cond} in {city} right now"
            line += f", though it feels more like {round(feels)}." if abs(feels - t) >= 2 else "."
            mood = "cheerful" if cond in ("clear sky", "mainly clear") and 15 <= t <= 32 else "calm"
            if today:
                hi, rain = round(float(today.group(2))), int(today.group(3))
                line += f" Today tops out around {hi}, " + (
                    "with no rain expected." if rain <= 10 else "with only a small chance of rain." if rain < 40
                    else "and there's a fair chance of rain, so maybe take an umbrella." if rain < 70
                    else "and rain's likely, so take an umbrella.")
            return line, mood
    if it == "notepad_write":
        return random.choice(["Done, it's in Notepad.", "All set, it's open in Notepad.", "Got it, saved in Notepad."]), "neutral"
    if it == "open_app" and (m := re.match(r"Opening (.+)\.$", display)):
        return random.choice([f"Opening {m.group(1)}.", f"Here's {m.group(1)}.", f"{m.group(1)}, coming right up."]), "neutral"
    if it == "time":
        now = datetime.now()
        return f"It's {_clock(now.hour, now.minute)}.", "neutral"
    if it == "add_task":
        return random.choice(["Got it, that's on your list.", "Done, I've added it to your to-dos."]), "neutral"
    if it == "set_reminder" and (m := re.search(r"set for (\w+) (\d\d):(\d\d)", first)):
        day = "" if m.group(1) == datetime.now().strftime("%A") else f" on {m.group(1)}"
        return random.choice(["Sure", "Will do", "Okay"]) + f", I'll remind you{day} at {_clock(int(m.group(2)), int(m.group(3)))}.", "neutral"
    return None


def reply_text(decision: Decision, results: list[str]) -> str:
    """The instant command's reply: a spoken line in <say> for the voice, the exact result for the screen."""
    display = summarize(decision, results)
    said = spoken_line(decision, results, display)
    if not said or said[0] == display:
        return display
    say, mood = said
    return f'<say mood="{mood}">{say}</say>\n{display}'


def summarize(decision: Decision, results: list[str]) -> str:
    """Spoken reply for steps whose result is the useful part (status, tasks, reminders)."""
    if decision.reply:
        failed = next((r for r in results if r.startswith(("ERROR", "Could not", "No window"))), None)
        return failed.split("\n")[0] if failed else decision.reply
    if decision.intent == "system_status" and results:
        import json

        s = json.loads(results[0])
        return f"CPU at {s['cpu_percent']:.0f} percent, memory at {s['memory_percent']:.0f} percent, battery {s['battery']}."
    if decision.intent == "calculate" and results and " = " in results[0] and not results[0].startswith("ERROR"):
        from ..tools.utility import _LEAD

        asked = _LEAD.sub("", decision.steps[0].args["expression"]).strip().rstrip("?= ")
        return f"{asked} = {results[0].rsplit(' = ', 1)[1]}"
    if decision.intent == "weather" and results and not results[0].startswith("ERROR"):
        return " ".join(results[0].splitlines()[:2])  # now + today; the full 3 days are in the tool card
    if decision.intent == "list_tasks" and results:
        import json

        tasks = json.loads(results[0])
        if not tasks:
            return "Your task list is clear."
        return f"You have {len(tasks)} open: " + "; ".join(t["title"] for t in tasks[:6]) + "."
    return results[0].split("\n")[0] if results else "Done."
