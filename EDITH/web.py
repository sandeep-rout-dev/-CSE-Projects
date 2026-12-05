"""Internet access for EDITH beyond a single search.

research_web: a Gemini researcher with Google Search and page reading (url_context) that
searches, opens the most useful pages, follows up, and returns an answer with its sources.
browse_page: read any page yourself and get its links, so you can keep clicking through a site.
"""
import html
import re
import time
import urllib.parse
import urllib.request

import config

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
# Tried in order; the free tier gives each model its own daily quota.
_MODELS = [config.MODEL, "gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-2.5-flash"]

_RESEARCHER = """You are EDITH's web researcher. Today is {today}.
Research the question on the live internet: search, open and read the most useful pages
(official sites, reputable news, documentation), follow up with more searches if the first
results are thin or disagree, and check dates so you report the latest information.
Then answer in clear plain text:
- the direct answer first, then the key facts and numbers ({length});
- say when sources disagree or something could not be confirmed;
- end with "Sources:" and the URLs you actually used."""


def research_web(question: str, depth: str = "normal") -> str:
    """Research a question on the live internet: searches Google, reads several web pages,
    follows up, and returns a summarised answer with source links. Use it for anything that
    needs more than a quick fact: comparisons, how-tos, "find out everything about...",
    product/price research, latest developments, checking claims. depth: 'quick', 'normal'
    or 'deep' (more sources, longer answer; takes longer)."""
    from google import genai
    from google.genai import types
    if not config.api_key():
        return "No Gemini key, can't research online."
    global _grounding_off_until
    length = {"quick": "3-5 sentences", "deep": "a thorough answer with sections, up to ~600 words"}.get(
        depth, "a short paragraph or a few bullet points")
    client = genai.Client(api_key=config.api_key())
    system = _RESEARCHER.format(today=time.strftime("%d %B %Y"), length=length)
    last = ""
    # 1. Gemini with Google Search built in (best), when the key's plan includes it.
    if time.time() > _grounding_off_until:
        cfg = types.GenerateContentConfig(system_instruction=system, tools=[
            types.Tool(google_search=types.GoogleSearch()), types.Tool(url_context=types.UrlContext())])
        for model in dict.fromkeys(_MODELS):
            try:
                r = client.models.generate_content(model=model, contents=question, config=cfg)
                text = (r.text or "").strip()
                if text:
                    sources = _sources(r)
                    if sources and "Sources:" not in text:
                        text += "\n\nSources:\n" + "\n".join(sources)
                    return text
            except Exception as e:  # noqa: BLE001
                last = str(e)[:200]
                if "429" in last or "RESOURCE_EXHAUSTED" in last:
                    _grounding_off_until = time.time() + 3600    # no search quota: skip for an hour
                    break
    # 2. EDITH does the browsing herself: search, read the top pages in parallel, then Gemini
    #    (no search quota needed) writes the answer from what she read.
    return _own_research(client, question, depth, system, last)


_grounding_off_until = 0.0


def _ask(client, contents: str, system: str = "") -> str:
    from google.genai import types
    last = ""
    for model in dict.fromkeys(_MODELS):
        try:
            r = client.models.generate_content(model=model, contents=contents, config=types.GenerateContentConfig(
                system_instruction=system or None))
            if (r.text or "").strip():
                return r.text.strip()
        except Exception as e:  # noqa: BLE001  (quota / overloaded → next model)
            last = str(e)[:120]
    raise RuntimeError(last or "no answer")


def _own_research(client, question: str, depth: str, system: str, why: str) -> str:
    import tools
    from concurrent.futures import ThreadPoolExecutor
    n_pages = {"quick": 3, "deep": 8}.get(depth, 5)
    queries = [question]
    if depth != "quick":
        try:                                   # a couple of sharper searches, like a person would
            extra = _ask(client, f"Write 2 short web search queries (one per line, no numbering) to "
                                 f"research this as of {time.strftime('%B %Y')}: {question}")
            queries += [q.strip(" -•\"") for q in extra.splitlines() if q.strip()][:2 if depth == "normal" else 3]
        except Exception:  # noqa: BLE001
            pass
    with ThreadPoolExecutor(4) as pool:
        result_lists = list(pool.map(tools.web_search, queries))
    urls, hits = [], []
    for results in result_lists:
        for h in results:
            u = h.get("url", "")
            if u.startswith("http") and u not in urls and not re.search(r"youtube\.com|facebook\.com|instagram\.com", u):
                urls.append(u)
                hits.append(h)
    hits = hits[:n_pages]
    if not hits:
        return f"Couldn't search the web right now ({why[:80] or 'no results'})."
    with ThreadPoolExecutor(8) as pool:
        pages = list(pool.map(lambda h: browse_page(h["url"], max_chars=3500, with_links=False), hits))
    notes = "\n\n".join(f"[{i + 1}] {h['title']} — {h['url']}\n{p}" for i, (h, p) in enumerate(zip(hits, pages)))
    try:
        answer = _ask(client, f"Question: {question}\n\nWhat I found on the web:\n{notes}\n\n"
                              "Answer the question from these pages (cite them like [2]). If they don't "
                              "answer it, say so.", system)
    except Exception as e:  # noqa: BLE001
        return f"(Couldn't summarise: {e}) Raw findings:\n\n{notes[:6000]}"
    if "Sources:" not in answer:
        answer += "\n\nSources:\n" + "\n".join(f"[{i + 1}] {h['url']}" for i, h in enumerate(hits))
    return answer


def _sources(r) -> list[str]:
    out = []
    try:
        for chunk in r.candidates[0].grounding_metadata.grounding_chunks or []:
            if chunk.web and chunk.web.uri:
                out.append(f"- {chunk.web.title or ''} {chunk.web.uri}".strip())
    except Exception:  # noqa: BLE001
        pass
    return list(dict.fromkeys(out))[:8]


def browse_page(url: str, max_chars: int = 8000, with_links: bool = True) -> str:
    """Open any web page and read it: returns the page title, its visible text and a list
    of its links. Use the links to keep browsing (open another page on the site, the next
    page of results, an article, a download page...)."""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    try:
        req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept-Language": "en-IN,en;q=0.9"})
        with urllib.request.urlopen(req, timeout=20) as r:
            final = r.geturl()
            raw = r.read(3_000_000).decode(r.headers.get_content_charset() or "utf-8", "ignore")
    except Exception as e:  # noqa: BLE001
        return f"Could not open {url}: {e}"
    title = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw)
    links, seen = [], set()
    for href, label in re.findall(r'(?is)<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', raw):
        href = urllib.parse.urljoin(final, html.unescape(href))
        label = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", label))).strip()
        if href.startswith("http") and label and href not in seen:
            seen.add(href)
            links.append(f"- {label[:80]} → {href}")
    body = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", raw)
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", body))).strip()
    page = (f"Page: {html.unescape(title.group(1)).strip() if title else final}\nURL: {final}\n\n"
            f"{text[:max_chars]}{' …' if len(text) > max_chars else ''}")
    return page + ("\n\nLinks on this page:\n" + "\n".join(links[:40]) if with_links else "")


WEB_TOOLS = [research_web, browse_page]
