"""Everyday utilities: a safe calculator, unit conversion, date maths, weather, and Notepad.

The calculator never uses eval(): the expression is parsed into a Python syntax tree and only numbers,
arithmetic operators and a whitelist of maths functions are evaluated, with limits on huge powers.
"""
from __future__ import annotations

import ast
import math
import operator
import re
import subprocess
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx

from ..config import settings
from .registry import S, registry

# ------------------------------------------------------------------ calculator
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_CONSTS = {"pi": math.pi, "e": math.e, "tau": math.tau}


def _factorial(n: float) -> int:
    if n != int(n) or n < 0 or n > 170:
        raise ValueError("factorial needs a whole number from 0 to 170")
    return math.factorial(int(n))


def _log(x: float, base: float = 10) -> float:
    return math.log(x, base)


# Trig works in degrees: "sin 30" means 0.5 to people, not sin(30 radians).
_FUNCS = {
    "sqrt": math.sqrt, "cbrt": lambda x: math.copysign(abs(x) ** (1 / 3), x), "abs": abs, "round": round,
    "floor": math.floor, "ceil": math.ceil, "factorial": _factorial, "exp": math.exp,
    "log": _log, "log10": math.log10, "log2": math.log2, "ln": math.log, "min": min, "max": max,
    "sin": lambda d: math.sin(math.radians(d)), "cos": lambda d: math.cos(math.radians(d)),
    "tan": lambda d: math.tan(math.radians(d)), "asin": lambda x: math.degrees(math.asin(x)),
    "acos": lambda x: math.degrees(math.acos(x)), "atan": lambda x: math.degrees(math.atan(x)),
}

_WORDS = [
    (r"\bto the power of\b|\braised to(?: the power of)?\b", "**"),
    (r"\bmultiplied by\b|\btimes\b", "*"),
    (r"(?<=\d)\s+into\s+(?=[\d(])", "*"),            # Indian English: "5 into 6" = 5 × 6
    (r"\bdivided by\b", "/"),
    (r"\bplus\b", "+"), (r"\bminus\b", "-"),
    (r"\bmod(?:ulo)?\b", "%"),
    (r"\bsquared\b", "**2"), (r"\bcubed\b", "**3"),
    (r"\bsquare root of\b", "sqrt "), (r"\bcube root of\b", "cbrt "),
    (r"\bpercent\b|\bper cent\b", "%"),
    (r"\bfactorial of\b", "factorial "),
]
_LEAD = re.compile(r"^\s*(?:what(?:'s| is)|whats|calculate|compute|evaluate|work out|solve|how much is|tell me)\s+", re.I)


def normalize_expression(text: str) -> str:
    """Spoken / typed maths -> a Python arithmetic expression ("15% of 240" -> "(15/100)*240")."""
    s = _LEAD.sub("", text.strip()).strip().rstrip("?=. ").strip()
    s = re.sub(r"\s*(?:equals|is equal to)\s*$", "", s, flags=re.I)
    s = s.replace("×", "*").replace("÷", "/").replace("−", "-").replace("^", "**")
    s = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", s)          # 1,000,000 -> 1000000
    for rx, rep in _WORDS:
        s = re.sub(rx, rep, s, flags=re.I)
    s = re.sub(r"(?<=[\d)])\s*[xX]\s*(?=[\d(])", "*", s)    # 4 x 5
    fn = "|".join(sorted(_FUNCS, key=len, reverse=True))
    s = re.sub(rf"\b({fn})\s+(-?[\d.]+)", r"\1(\2)", s, flags=re.I)   # sqrt 16 -> sqrt(16)
    s = re.sub(r"([\d.]+)\s*%\s*of\s+", r"(\1/100)*", s, flags=re.I)  # 15% of 240
    # "200 + 18%" means 200 plus 18 percent of 200 (as on any calculator)
    s = re.sub(r"(?<![\w.*/])([\d.]+)\s*([+-])\s*([\d.]+)\s*%(?!\s*\d)", r"\1\2(\1*\3/100)", s)
    s = re.sub(r"([\d.]+)\s*%(?!\s*[\d(])", r"(\1/100)", s)            # lone 18% -> 0.18
    s = re.sub(r"(?<=[\d)])\s*\(", "*(", s)                             # 2(3+4) -> 2*(3+4)
    return s.strip()


def _eval(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > 1000 or (abs(left) > 1 and abs(right) * math.log10(abs(left)) > 300)):
            raise ValueError("that number is too large to calculate")
        return _OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Name) and node.id.lower() in _CONSTS:
        return _CONSTS[node.id.lower()]
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id.lower() in _FUNCS
            and not node.keywords and 1 <= len(node.args) <= 2):
        return _FUNCS[node.func.id.lower()](*[_eval(a) for a in node.args])
    raise ValueError("only numbers, + - * / % ** and maths functions (sqrt, sin, log, …) are allowed")


def fmt_number(x: float) -> str:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        raise ValueError("not a number")
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        raise ValueError("the result is not a finite number")
    if isinstance(x, int) or (x.is_integer() and abs(x) < 1e15):
        return f"{int(x):,}"
    if abs(x) >= 1e15 or abs(x) < 1e-6:
        return f"{x:.8g}"
    return f"{x:,.10g}"


def evaluate(text: str) -> tuple[str, str]:
    """(expression, formatted result) or raises ValueError. Shared by the tool and the reflex layer."""
    expr = normalize_expression(text)
    if not expr or len(expr) > 200 or not re.search(r"\d|\b(?:pi|tau|e)\b", expr):
        raise ValueError("that doesn't look like a calculation")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        raise ValueError(f"couldn't read “{text.strip()}” as maths") from None
    try:
        return expr, fmt_number(_eval(tree))
    except ZeroDivisionError:
        raise ValueError("can't divide by zero") from None
    except OverflowError:
        raise ValueError("that number is too large to calculate") from None


@registry.tool(
    "calculate",
    "Exact arithmetic. ALWAYS use this for maths instead of working it out yourself. Accepts normal maths "
    "and words: '12*(3+4)', '15% of 240', '200 + 18%', 'sqrt 2', '2^10', 'sin 30' (degrees), 'log 1000', "
    "'5 factorial', 'pi*3^2'. Use one expression per call.",
    {"expression": S("The calculation, e.g. '(1200*0.18)/12' or '15% of 240'")},
    ["expression"],
    category="utility",
)
def calculate(expression: str) -> str:
    try:
        expr, result = evaluate(expression)
    except ValueError as e:
        return f"ERROR: {e}"
    shown = expr.replace("**", "^")
    return f"{shown} = {result}"


# ------------------------------------------------------------------ unit conversion
_U: dict[str, tuple[str, float]] = {}


def _units(dim: str, table: dict[str, float]) -> None:
    for names, factor in table.items():
        for n in names.split("|"):
            _U[n] = (dim, factor)


_units("length", {"m|meter|metre|meters|metres": 1, "km|kilometer|kilometre|kilometers|kilometres": 1000,
                  "cm|centimeter|centimetre|centimeters|centimetres": 0.01, "mm|millimeter|millimetre|millimeters|millimetres": 0.001,
                  "um|micron|microns|micrometer|micrometers": 1e-6, "mi|mile|miles": 1609.344, "yd|yard|yards": 0.9144,
                  "ft|foot|feet": 0.3048, "in|inch|inches": 0.0254, "nmi|nautical mile|nautical miles": 1852})
_units("mass", {"kg|kilogram|kilograms|kilo|kilos": 1, "g|gram|grams|gm": 0.001, "mg|milligram|milligrams": 1e-6,
                "lb|lbs|pound|pounds": 0.45359237, "oz|ounce|ounces": 0.028349523125,
                "t|tonne|tonnes|ton|tons|metric ton|metric tons": 1000, "st|stone|stones": 6.35029318,
                "quintal|quintals": 100})
_units("volume", {"l|liter|litre|liters|litres": 1, "ml|milliliter|millilitre|milliliters|millilitres": 0.001,
                  "gal|gallon|gallons": 3.785411784, "qt|quart|quarts": 0.946352946, "pt|pint|pints": 0.473176473,
                  "cup|cups": 0.2365882365, "fl oz|fluid ounce|fluid ounces": 0.0295735295625,
                  "tbsp|tablespoon|tablespoons": 0.01478676478125, "tsp|teaspoon|teaspoons": 0.00492892159375,
                  "m3|cubic meter|cubic metre|cubic meters|cubic metres": 1000})
_units("time", {"s|sec|secs|second|seconds": 1, "ms|millisecond|milliseconds": 0.001, "min|mins|minute|minutes": 60,
                "h|hr|hrs|hour|hours": 3600, "d|day|days": 86400, "wk|week|weeks": 604800,
                "month|months": 2629746, "yr|year|years": 31556952})
_units("data", {"bit|bits": 0.125, "b|byte|bytes": 1, "kb|kilobyte|kilobytes": 1024, "mb|megabyte|megabytes": 1024 ** 2,
                "gb|gigabyte|gigabytes": 1024 ** 3, "tb|terabyte|terabytes": 1024 ** 4})
_units("speed", {"m/s|mps|meters per second|metres per second": 1, "km/h|kmh|kph|kmph|kilometers per hour|kilometres per hour": 1 / 3.6,
                 "mph|miles per hour": 0.44704, "knot|knots|kn": 0.514444, "ft/s|feet per second": 0.3048})
_units("area", {"m2|sq m|square meter|square metre|square meters|square metres": 1, "km2|sq km|square kilometer|square kilometers": 1e6,
                "cm2|sq cm": 1e-4, "ha|hectare|hectares": 1e4, "acre|acres": 4046.8564224,
                "ft2|sq ft|square foot|square feet": 0.09290304, "mi2|sq mi|square mile|square miles": 2589988.110336})
_TEMP = {"c": "C", "celsius": "C", "centigrade": "C", "f": "F", "fahrenheit": "F", "k": "K", "kelvin": "K"}


def _unit_key(u: str) -> str:
    u = u.strip().lower().replace("°", "").replace("²", "2").replace("³", "3")
    u = re.sub(r"^(?:degrees?|deg)\s+", "", u)
    return re.sub(r"\s+", " ", u).rstrip(".")


def convert(value: float, from_unit: str, to_unit: str) -> tuple[float, str, str]:
    a, b = _unit_key(from_unit), _unit_key(to_unit)
    if a in _TEMP and b in _TEMP:
        fa, fb = _TEMP[a], _TEMP[b]
        c = value if fa == "C" else (value - 32) * 5 / 9 if fa == "F" else value - 273.15
        out = c if fb == "C" else c * 9 / 5 + 32 if fb == "F" else c + 273.15
        return out, f"°{fa}" if fa != "K" else "K", f"°{fb}" if fb != "K" else "K"
    if a not in _U or b not in _U:
        bad = a if a not in _U else b
        raise ValueError(f"I don't know the unit “{bad}”")
    (da, fa), (db, fb) = _U[a], _U[b]
    if da != db:
        raise ValueError(f"can't convert {da} ({from_unit}) to {db} ({to_unit})")
    return value * fa / fb, from_unit.strip(), to_unit.strip()


@registry.tool(
    "convert_units",
    "Convert between units: length, mass, volume, temperature, time, data size, speed, area "
    "(e.g. 5 km -> miles, 70 kg -> lb, 98.6 F -> C, 2 GB -> MB). Not currencies: use web_search for live rates.",
    {"value": S("The amount", "number"), "from_unit": S("Unit to convert from, e.g. 'km'"),
     "to_unit": S("Unit to convert to, e.g. 'miles'")},
    ["value", "from_unit", "to_unit"],
    category="utility",
)
def convert_units(value: float, from_unit: str, to_unit: str) -> str:
    try:
        out, ua, ub = convert(float(value), from_unit, to_unit)
    except ValueError as e:
        return f"ERROR: {e}"
    val = round(out, 4) if abs(out) >= 1 else float(f"{out:.6g}")  # readable aloud, still exact enough
    return f"{fmt_number(float(value))} {ua} = {fmt_number(val)} {ub}"


# ------------------------------------------------------------------ dates
_NAMED = {"christmas": (12, 25), "new year": (1, 1), "new year's day": (1, 1), "new years day": (1, 1),
          "valentine's day": (2, 14), "valentines day": (2, 14), "halloween": (10, 31), "independence day": (8, 15),
          "republic day": (1, 26), "gandhi jayanti": (10, 2)}
_FORMATS_Y = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y")
_FORMATS = ("%d %B", "%d %b", "%B %d", "%b %d")


def parse_date(text: str, future: bool = False) -> date:
    """'today', 'tomorrow', '2026-12-25', '25 December', 'Dec 25 2027', 'christmas'. With future=True a date
    without a year that has already passed this year means next year."""
    s = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", text.strip().lower().replace(",", " "))
    s = re.sub(r"\s+", " ", re.sub(r"^(?:on|the)\s+", "", s)).strip()
    today = date.today()
    if s in ("", "today", "now"):
        return today
    if s == "tomorrow":
        return today + timedelta(days=1)
    if s == "yesterday":
        return today - timedelta(days=1)
    if s in _NAMED:
        d = date(today.year, *_NAMED[s])
        return d.replace(year=today.year + 1) if future and d < today else d
    for f in _FORMATS_Y:
        try:
            return datetime.strptime(s, f).date()
        except ValueError:
            pass
    for f in _FORMATS:
        try:
            d = datetime.strptime(f"{s} {today.year}", f + " %Y").date()
            return d.replace(year=today.year + 1) if future and d < today else d
        except ValueError:
            pass
    raise ValueError(f"couldn't read the date “{text}” (try 2026-12-25 or 25 December)")


def _span(days: int) -> str:
    w, d = divmod(abs(days), 7)
    parts = [f"{w} week{'s' if w != 1 else ''}"] if w else []
    if d or not parts:
        parts.append(f"{d} day{'s' if d != 1 else ''}")
    return " ".join(parts)


@registry.tool(
    "date_calc",
    "Date maths. Days between two dates ('how many days until Christmas', 'days since 1 Jan'), or the date N "
    "days from a date ('what's the date 45 days from now'). Dates: 'today', 'tomorrow', '2026-12-25', '25 December'.",
    {"start": S("Start date (default today)"), "end": S("End date: give this to count the days between"),
     "add_days": S("Days to add to start (negative to go back)", "integer")},
    [],
    category="utility",
)
def date_calc(start: str = "today", end: str = "", add_days: int = 0) -> str:
    try:
        a = parse_date(start)
        if end:
            b = parse_date(end, future=a == date.today())
            n = (b - a).days
            return (f"From {a:%a %d %b %Y} to {b:%a %d %b %Y}: {abs(n)} day{'s' if abs(n) != 1 else ''}"
                    f" ({_span(n)}){' ago' if n < 0 else ''}.")
        b = a + timedelta(days=int(add_days))
        return f"{a:%a %d %b %Y} {'+' if add_days >= 0 else '-'} {abs(int(add_days))} days = {b:%A %d %B %Y}."
    except (ValueError, OverflowError) as e:
        return f"ERROR: {e}"


# ------------------------------------------------------------------ weather (Open-Meteo: free, no key)
WMO = {0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog",
       51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 56: "freezing drizzle", 57: "freezing drizzle",
       61: "light rain", 63: "rain", 65: "heavy rain", 66: "freezing rain", 67: "freezing rain",
       71: "light snow", 73: "snow", 75: "heavy snow", 77: "snow grains", 80: "light showers", 81: "showers",
       82: "violent showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorm",
       96: "thunderstorm with hail", 99: "thunderstorm with heavy hail"}


_GEO_CACHE: dict[str, dict] = {}   # a city doesn't move: one network round-trip saved on every repeat ask


def _geocode(place: str) -> dict | None:
    key = re.sub(r"\s+", " ", place.strip().lower())
    if key in _GEO_CACHE:
        return _GEO_CACHE[key]
    hit = _geocode_fetch(place)
    if hit:
        _GEO_CACHE[key] = hit
    return hit


def _geocode_fetch(place: str) -> dict | None:
    name, _, region = place.partition(",")
    r = httpx.get("https://geocoding-api.open-meteo.com/v1/search",
                  params={"name": name.strip(), "count": 5, "language": "en", "format": "json"}, timeout=10)
    hits = r.json().get("results") or []
    region = region.strip().lower()
    # "Hubli, India" / "Paris, Texas": prefer the hit in that country or state; among those, the real city
    # (the one with a population figure) over villages that share its name.
    hits = sorted(hits, key=lambda h: (bool(region) and region not in f"{h.get('country', '')} {h.get('admin1', '')}".lower(),
                                       -(h.get("population") or 0)))
    return hits[0] if hits else None


@registry.tool(
    "weather",
    "Current weather and the next 3 days for a city (temperature, conditions, rain chance, wind). "
    "Leave place empty to use the owner's home city.",
    {"place": S("City, optionally with country: 'Hubli, India'")},
    [],
    category="utility",
)
def weather(place: str = "") -> str:
    place = (place or settings.home_city).strip()
    if not place:
        return "ERROR: no city given and HOME_CITY isn't set. Ask the user which city."
    try:
        g = _geocode(place)
        if not g:
            return f"ERROR: couldn't find a place called “{place}”."
        f = httpx.get("https://api.open-meteo.com/v1/forecast", timeout=10, params={
            "latitude": g["latitude"], "longitude": g["longitude"], "timezone": "auto", "forecast_days": 3,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"}).json()
    except (httpx.HTTPError, ValueError) as e:
        return f"ERROR: weather service unreachable ({type(e).__name__})."
    c, d = f.get("current", {}), f.get("daily", {})
    where = ", ".join(x for x in (g.get("name"), g.get("admin1"), g.get("country")) if x)
    out = [f"{where}: now {c.get('temperature_2m')}°C (feels {c.get('apparent_temperature')}°C), "
           f"{WMO.get(c.get('weather_code'), 'unknown')}, humidity {c.get('relative_humidity_2m')}%, "
           f"wind {c.get('wind_speed_10m')} km/h."]
    for i, day in enumerate(d.get("time", [])[:3]):
        label = ("Today", "Tomorrow")[i] if i < 2 else datetime.strptime(day, "%Y-%m-%d").strftime("%A")
        out.append(f"{label}: {WMO.get(d['weather_code'][i], '?')}, {d['temperature_2m_min'][i]}–"
                   f"{d['temperature_2m_max'][i]}°C, {d['precipitation_probability_max'][i]}% chance of rain.")
    return "\n".join(out)


# ------------------------------------------------------------------ Notepad
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


def notes_dir() -> Path:
    d = Path(settings.notes_dir)
    d.mkdir(parents=True, exist_ok=True)
    return d


def note_path(title: str) -> Path:
    """A .txt path inside the notes folder for this title. Can't escape the folder (no separators, no '..')."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title or "")
    name = re.sub(r"\s+", " ", name).strip(" .")[:80]
    if name.lower().endswith(".txt"):
        name = name[:-4].strip(" .")
    if not name:
        name = f"Note {datetime.now():%Y-%m-%d %H%M}"
    if name.lower() in _RESERVED:
        name = f"_{name}"
    base = notes_dir().resolve()
    p = (base / f"{name}.txt").resolve()
    if p.parent != base:
        raise ValueError("note titles can't contain folders")
    return p


def _notepad_risk(args: dict) -> str:
    try:
        return "confirm" if args.get("mode") == "replace" and note_path(args.get("title", "")).exists() else "safe"
    except ValueError:
        return "safe"  # the tool itself will refuse it


@registry.tool(
    "notepad_write",
    "Save text as a .txt note in the owner's JARVIS Notes folder and open it in Notepad. Use this whenever "
    "the user asks to write, note or jot something in Notepad. Write plain text (no markdown). "
    "mode: new (default; never overwrites), append (add to an existing note), replace (overwrite; asks first).",
    {"text": S("The full text to put in the note"), "title": S("Short title, used as the file name"),
     "mode": S("new | append | replace", enum=["new", "append", "replace"]),
     "open_in_notepad": S("Open it in Notepad afterwards (default true)", "boolean")},
    ["text"],
    risk_fn=_notepad_risk,
    category="utility",
)
def notepad_write(text: str, title: str = "", mode: str = "new", open_in_notepad: bool = True) -> str:
    try:
        p = note_path(title)
    except ValueError as e:
        return f"ERROR: {e}"
    text = text.replace("\r\n", "\n").strip("\n") + "\n"
    if mode == "append" and p.exists():
        with open(p, "a", encoding="utf-8") as f:
            f.write("\n" + text)
        did = "Added to"
    else:
        if mode != "replace" and p.exists():  # "new": pick a free name rather than overwrite
            n = 2
            while (q := p.with_name(f"{p.stem} ({n}).txt")).exists():
                n += 1
            p = q
        did = "Replaced" if mode == "replace" and p.exists() else "Saved"
        p.write_text(text, encoding="utf-8")
    if open_in_notepad:
        subprocess.Popen(["notepad.exe", str(p)], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return f"{did} {p} ({len(text.splitlines())} lines){' and opened it in Notepad' if open_in_notepad else ''}."


def _open_notepad_text(title: str) -> tuple[str, str] | None:
    """(window title, text) of an open Notepad window, via UI Automation; None if none matches."""
    try:
        import uiautomation as auto
    except ImportError:
        return None
    with auto.UIAutomationInitializerInThread():
        wins = [w for w in auto.GetRootControl().GetChildren() if w.ClassName == "Notepad"]
        if title:
            wins = [w for w in wins if title.lower() in (w.Name or "").lower()]
        for w in wins:
            for ctl in (w.EditControl(searchDepth=3), w.DocumentControl(searchDepth=3)):
                try:
                    if ctl.Exists(0.5, 0.1):
                        try:
                            return w.Name, ctl.GetValuePattern().Value
                        except Exception:  # noqa: BLE001 - Windows 11 Notepad exposes TextPattern instead
                            return w.Name, ctl.GetTextPattern().DocumentRange.GetText(-1)
                except Exception:  # noqa: BLE001
                    continue
    return None


@registry.tool(
    "notepad_read",
    "Read text from Notepad: an open Notepad window (title filter optional) or a saved JARVIS note by title. "
    "With no title and no Notepad open, lists the saved notes.",
    {"title": S("Part of the window title or the note's title (optional)")},
    [],
    category="utility",
)
def notepad_read(title: str = "") -> str | list[str]:
    live = _open_notepad_text(title)
    if live:
        name, text = live
        return f"[open window: {name}]\n{text[:6000]}" + ("\n…[truncated]" if len(text) > 6000 else "")
    notes = sorted(notes_dir().glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
    if title:
        match = next((p for p in notes if p.stem.lower() == title.lower().removesuffix(".txt")), None) or \
            next((p for p in notes if title.lower() in p.stem.lower()), None)
        if not match:
            return f"No open Notepad window or saved note matches “{title}”."
        text = match.read_text(encoding="utf-8", errors="replace")
        return f"[saved note: {match}]\n{text[:6000]}"
    if not notes:
        return f"No Notepad window is open and there are no saved notes yet (folder: {notes_dir()})."
    return [f"{p.stem} — {datetime.fromtimestamp(p.stat().st_mtime):%d %b %H:%M}" for p in notes[:15]]
