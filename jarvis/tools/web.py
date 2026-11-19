"""Web intelligence: search and page reading."""
from __future__ import annotations

import re

import httpx

from .registry import S, registry

# The user's current request (set by the agent each turn), so tools can respect what the user actually said.
CURRENT_REQUEST: dict = {}

# Free search backends fail independently and intermittently (measured here: each one 0-2 of 3 queries),
# so try several in turn and stop at the first that answers.
BACKENDS = ("auto", "yandex", "bing", "google")
# Sponsored results some engines mix in: tracking redirects, not real pages.
AD_URL = re.compile(r"bing\.com/aclick|duckduckgo\.com/y\.js|googleadservices\.com|doubleclick\.net|/aclk\?", re.I)


def web_hits(query: str, n: int = 8, news: bool = False) -> list[dict]:
    from ddgs import DDGS

    last = None
    for backend in (("auto",) if news else BACKENDS):
        try:
            with DDGS() as d:
                fn = d.news if news else d.text
                hits = [h for h in fn(query, max_results=n, backend=backend)
                        if not AD_URL.search(h.get("href") or h.get("url") or "")]
            if hits:
                return hits
        except Exception as e:  # noqa: BLE001 - "No results found" / throttled: try the next engine
            last = e
    if last and "no results" not in str(last).lower():
        raise last
    return []

UA ="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"


@registry.tool(
    "web_search",
    "Search the web (DuckDuckGo). Returns titles, URLs and snippets. Follow up with read_webpage for detail.",
    {"query": S("Search query"), "max_results": S("Number of results (default 6)", "integer"),
     "news": S("Search recent news instead", "boolean")},
    ["query"],
    category="web",
)
def web_search(query: str, max_results: int = 6, news: bool = False) -> list[dict] | str:
    results = web_hits(query, max(1, min(max_results, 8)), news)  # 8 is plenty and keeps requests small
    if not results:
        return f"No results for “{query}”. Try a shorter or differently worded query."
    return [
        {"title": r.get("title"), "url": r.get("href") or r.get("url"), "snippet": r.get("body"),
         **({"date": r["date"]} if r.get("date") else {})}
        for r in results
    ]


@registry.tool(
    "read_webpage",
    "Fetch a web page and return its main readable text.",
    {"url": S("Page URL"), "max_chars": S("Max characters (default 4000; keep it small, the cloud has a size limit)", "integer")},
    ["url"],
    category="web",
)
def read_webpage(url: str, max_chars: int = 4000) -> str:
    try:
        title, url, text = fetch_text(url)
    except PermissionError as e:
        return f"ERROR: {e}"
    return f"# {title}\n{url}\n\n{text[:min(max(int(max_chars), 500), 6000)]}"  # hard cap: one page can't blow the budget


def fetch_text(url: str, timeout: float = 15) -> tuple[str, str, str]:
    """(title, final url, readable text) of a public web page. Raises PermissionError for private addresses."""
    from bs4 import BeautifulSoup

    from ..security import public_url

    if not public_url(url):
        raise PermissionError("only public http(s) websites can be read (no localhost or private-network addresses).")
    # Follow redirects by hand so a public page can't bounce us into the local network.
    for _ in range(5):
        r = httpx.get(url, headers={"User-Agent": UA}, follow_redirects=False, timeout=timeout)
        if r.is_redirect and r.headers.get("location"):
            url = str(r.url.join(r.headers["location"]))
            if not public_url(url):
                raise PermissionError("the page redirected to a private-network address; refused.")
            continue
        break
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form", "noscript", "svg"]):
        tag.decompose()
    main = soup.find("article") or soup.find("main") or soup.body or soup
    title = soup.title.get_text(strip=True) if soup.title else url
    lines = [l.strip() for l in main.get_text("\n").splitlines()]
    return title, url, "\n".join(l for l in lines if len(l) > 1)


STOP = set("a an the and or of to in on for with is are was be by as at it this that from how what which who why "
           "best top vs versus compare comparison right now current latest about into your you my me i".split())


def _clean_url(url: str) -> str:
    """Drop tracking parameters (utm_*, msclkid, gclid…) so cited links are short and clean."""
    from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

    u = urlparse(url)
    q = [(k, v) for k, v in parse_qsl(u.query) if not re.match(r"(utm_|hstk_|msclkid|gclid|fbclid|mc_|ref$)", k)]
    return urlunparse(u._replace(query=urlencode(q)))


def _terms(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9][a-z0-9+#.-]{1,}", text.lower()) if w not in STOP}


def _best_passages(text: str, terms: set[str], budget: int) -> str:
    """Pick the passages that mention the question's terms most, in their original order, within budget."""
    paras = [p.strip() for p in re.split(r"\n{1,}", text) if 60 <= len(p.strip()) <= 1200]
    scored = []
    for i, p in enumerate(paras):
        words = _terms(p)
        hits = len(words & terms)
        if hits:
            scored.append((hits + 0.3 * bool(re.search(r"\d", p)), i, p))   # facts with numbers rank a bit higher
    keep, used = [], 0
    for _, i, p in sorted(scored, reverse=True):
        if used + len(p) > budget:
            continue
        keep.append((i, p)); used += len(p)
    return "\n".join(p for _, p in sorted(keep))


@registry.tool(
    "research",
    "Research a question on the web in ONE step: searches, reads 3-5 sources from different sites in parallel, "
    "and returns the relevant passages with numbered sources and links. Use it for any research / compare / "
    "'what's the latest' question. It already reads multiple sources, so it fully satisfies requests like "
    "'read at least three sources'; after it, answer straight away and cite [1], [2]... Don't also call "
    "web_search or read_webpage unless the digest truly lacks something.",
    {"question": S("What to find out"), "sources": S("How many sources to read (3-5, default 4)", "integer")},
    ["question"],
    category="web",
)
def research(question: str, sources: int = 4) -> str:
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime
    from urllib.parse import urlparse


    sources = max(2, min(int(sources), 5))
    year = datetime.now().year
    # Models assume their training year ("best X 2024"). Unless the user actually said that year, use today's.
    asked = CURRENT_REQUEST.get("text", "")
    question = re.sub(r"\b(20[0-4]\d)\b", lambda m: m.group(1) if m.group(1) in asked else str(year), question)
    query = question if re.search(r"\b20\d\d\b", question) else f"{question} {year}"

    hits = web_hits(query, 12)
    if not hits:  # long natural-language questions often miss; retry with just the key terms
        hits = web_hits(" ".join(sorted(_terms(question), key=question.lower().find)) + f" {year}", 12)
    if not hits:
        return f"No web results for “{question}”."
    picked, domains = [], set()
    for h in hits:  # one page per site, so the answer isn't one site's opinion
        url = h.get("href") or h.get("url") or ""
        dom = urlparse(url).netloc.removeprefix("www.")
        if url and dom not in domains:
            domains.add(dom); picked.append(h)
        if len(picked) >= sources + 2:  # spares in case some pages fail to load
            break

    def load(h):
        try:
            return h, fetch_text(h.get("href") or h.get("url"), timeout=10)
        except Exception:  # noqa: BLE001 - paywalls, blocks, timeouts: just skip that source
            return h, None

    with ThreadPoolExecutor(max_workers=6) as pool:
        loaded = [p for p in pool.map(load, picked) if p[1]]
    terms = _terms(question)
    # Keep sources that actually say something relevant (skips empty marketing/landing pages).
    pages = [p for p in loaded if _best_passages(p[1][2], terms, 400)][:sources] or loaded[:sources]
    per_source = 3000 // max(len(pages), 1)
    out = [f"Research digest for: {question}  (read {len(pages)} sources, {datetime.now():%d %b %Y})"]
    for n, (h, (title, url, text)) in enumerate(pages, 1):
        passages = _best_passages(text, terms, per_source) or text[:per_source]
        out.append(f"\n[{n}] {title}\n{_clean_url(url)}\n{passages}")
    if not pages:  # every page blocked: fall back to the search snippets themselves
        for n, h in enumerate(hits[:sources], 1):
            out.append(f"\n[{n}] {h.get('title')}\n{h.get('href') or h.get('url')}\n{h.get('body')}")
    return "\n".join(out)
