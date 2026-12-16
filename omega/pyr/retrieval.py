"""Retrieval: the app searches, never the model (ported from Pŷr's Retriever.kt).

Sources: Wikipedia, Europe PMC (PubMed + PMC abstracts), arXiv (titles and abstracts, CC0),
SearXNG (your own instance, optional) and a local library endpoint (optional, see docs/library-api.md).
Every result is cached with the time it was retrieved (rule 3).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

from . import textutil as tu

UA = "OMEGA/0.1 (Metis Aegis LLC; research assistant; metisaegisllc@gmail.com)"
WIKI_API = "https://en.wikipedia.org/w/api.php"
EPMC_API = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
ARXIV_API = "https://export.arxiv.org/api/query"
HEADING = re.compile(r"^=+\s*(.+?)\s*=+$")
TAGS = re.compile(r"<[^>]+>")
SKIP = {"see also", "references", "notes", "external links", "further reading", "bibliography",
        "sources", "citations", "footnotes"}
MAX_PER_ARTICLE = 4
MAX_ARXIV = 3
MAX_WEB = 5


class Retriever:
    def __init__(self, cfg, cache_dir: Path):
        self.cfg = cfg  # config.Search
        self.cache = cache_dir
        self.cache.mkdir(parents=True, exist_ok=True)
        self.notes: list[str] = []
        self._arxiv_lock = asyncio.Lock()

    # ---- cache (rule 3) ------------------------------------------------------------------

    def _key(self, *parts: str) -> Path:
        return self.cache / (hashlib.sha256("|".join(parts).encode()).hexdigest()[:24] + ".json")

    async def _cached(self, key: Path, fetch):
        max_age = self.cfg.cache_days * 86400
        if key.exists():
            data = json.loads(key.read_text(encoding="utf-8"))
            if time.time() - data.get("retrieved_at", 0) < max_age:
                return data["items"]
        items = await fetch()
        stamp = time.time()
        for it in items:
            it.setdefault("retrieved_at", stamp)
        if items:  # an empty answer may be a passing hiccup: don't remember it
            key.write_text(json.dumps({"retrieved_at": stamp, "items": items}), encoding="utf-8")
        return items

    # ---- public --------------------------------------------------------------------------

    async def retrieve(self, question: str, queries: list[str]) -> list[dict]:
        keywords = list(dict.fromkeys(tu.stem(w) for w in tu.content_words(question + " " + " ".join(queries))))
        jobs = []
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0), headers={"User-Agent": UA},
                                     follow_redirects=True) as http:
            for q in queries:
                if self.cfg.wikipedia:
                    jobs.append(self._try(f"Wikipedia for \"{q}\"", self._wikipedia(http, q)))
                if self.cfg.europe_pmc:
                    jobs.append(self._try(f"Europe PMC for \"{q}\"", self._epmc(http, q)))
            if self.cfg.arxiv and queries:
                jobs.append(self._try("arXiv", self._arxiv(http, " ".join(queries[:2]))))
            if self.cfg.alexandria_url:
                jobs.append(self._try("Library", self._library(http, question)))
            if self.cfg.searxng_url:
                jobs.append(self._try("SearXNG", self._searxng(http, question)))
            results = await asyncio.gather(*jobs)
        found = [f for r in results for f in r]
        return choose(found, keywords, self.cfg.max_passages)

    async def _try(self, label, coro):
        try:
            return await coro
        except Exception as e:  # one source failing never stops the search
            self.notes.append(f"{label} failed: {type(e).__name__}{f': {e}' if str(e) else ''}")
            return []

    # ---- sources -------------------------------------------------------------------------

    async def _get_json(self, http, url, params):
        r = await http.get(url, params=params)
        r.raise_for_status()
        return r.json()

    async def _wikipedia(self, http, query: str) -> list[dict]:
        async def fetch():
            data = await self._get_json(http, WIKI_API, {
                "action": "query", "list": "search", "srsearch": query, "srlimit": "3",
                "srnamespace": "0", "format": "json", "formatversion": "2"})
            titles = [r["title"] for r in data.get("query", {}).get("search", []) if r.get("title")]
            arts = await asyncio.gather(*(self._wiki_article(http, t) for t in titles), return_exceptions=True)
            return [p for a in arts if isinstance(a, list) for p in a]
        return await self._cached(self._key("wiki", query), fetch)

    async def _wiki_article(self, http, title: str) -> list[dict]:
        data = await self._get_json(http, WIKI_API, {
            "action": "query", "prop": "extracts", "explaintext": "1", "exsectionformat": "wiki",
            "redirects": "1", "titles": title, "format": "json", "formatversion": "2"})
        pages = data.get("query", {}).get("pages", [])
        if not pages or not pages[0].get("extract"):
            return []
        real = pages[0].get("title", title)
        url = "https://en.wikipedia.org/wiki/" + real.replace(" ", "_")
        out, section = [], "Introduction"
        for raw in pages[0]["extract"].split("\n"):
            line = raw.strip()
            if not line:
                continue
            h = HEADING.match(line)
            if h:
                section = h.group(1).strip()
                if section.lower() in SKIP:
                    break
                continue
            if len(line) >= 120:
                out.append(found("encyclopedia", "Wikipedia", real, f"Section: {section}", url, line))
        return out

    async def _epmc(self, http, query: str) -> list[dict]:
        async def fetch():
            data = await self._get_json(http, EPMC_API, {
                "query": f"({query}) AND HAS_ABSTRACT:Y AND (SRC:MED OR SRC:PMC)",
                "format": "json", "resultType": "core", "pageSize": "3"})
            out = []
            for r in data.get("resultList", {}).get("result", []):
                abstract = TAGS.sub("", r.get("abstractText", "")).strip()
                if len(abstract) < 120:
                    continue
                if r.get("pmcid"):
                    link = f"https://europepmc.org/article/PMC/{r['pmcid']}"
                elif r.get("pmid"):
                    link = f"https://pubmed.ncbi.nlm.nih.gov/{r['pmid']}/"
                elif r.get("doi"):
                    link = f"https://doi.org/{r['doi']}"
                else:
                    continue
                journal = (r.get("journalInfo") or {}).get("journal", {}).get("title", "")
                authors = r.get("authorString", "")
                authors = authors[:77] + "…" if len(authors) > 80 else authors
                detail = " · ".join(x for x in (authors, journal, str(r.get("pubYear", ""))) if x)
                title = TAGS.sub("", r.get("title", "")).strip() or "Untitled"
                out.append(found("journal", "Europe PMC", title, detail, link, abstract))
            return out
        return await self._cached(self._key("epmc", query), fetch)

    async def _arxiv(self, http, query: str) -> list[dict]:
        words = [w for w in re.split(r"[^a-z0-9]+", query.lower())
                 if len(w) >= 3 and not w.isdigit() and not tu.STOPWORDS.__contains__(w)]
        if not words:
            return []
        q = " AND ".join(f"all:{w}" for w in list(dict.fromkeys(words))[:4])

        async def fetch():
            async with self._arxiv_lock:  # arXiv asks for one request every three seconds
                r = await http.get(ARXIV_API, params={"search_query": q, "start": "0", "max_results": "5",
                                                      "sortBy": "relevance"})
                await asyncio.sleep(3)
            r.raise_for_status()
            ns = {"a": "http://www.w3.org/2005/Atom"}
            out = []
            for e in ET.fromstring(r.text).findall("a:entry", ns):
                title = " ".join((e.findtext("a:title", "", ns) or "").split())
                summary = " ".join((e.findtext("a:summary", "", ns) or "").split())
                link = e.findtext("a:id", "", ns)
                year = (e.findtext("a:published", "", ns) or "")[:4]
                authors = ", ".join(a.findtext("a:name", "", ns) for a in e.findall("a:author", ns)[:3])
                if summary and link:
                    out.append(found("preprint", "arXiv", title, " · ".join(x for x in (authors, year) if x),
                                     link, summary))
            return out
        return await self._cached(self._key("arxiv", q), fetch)

    async def _searxng(self, http, question: str) -> list[dict]:
        async def fetch():
            data = await self._get_json(http, self.cfg.searxng_url.rstrip("/") + "/search",
                                        {"q": question, "format": "json"})
            out = []
            for r in data.get("results", [])[: MAX_WEB + 2]:
                text = (r.get("content") or "").strip()
                if len(text) < 60 or not re.match(r"^https?://[^/\s]+", r.get("url") or ""):
                    continue  # some engines return host-less redirect links ("http:///go/..."), which can't be cited
                site = re.sub(r"^www\.", "", re.sub(r"^https?://([^/]+).*", r"\1", r["url"]))
                out.append(found("web", site, r.get("title", site), "Web page", r["url"], text))
            return out
        items = await self._cached(self._key("searx", question), fetch)
        # also for results cached before host-less links were left out
        return [it for it in items if re.match(r"^https?://[^/\s]+", it.get("url") or "")]

    async def _library(self, http, question: str) -> list[dict]:
        # Contract: GET {url}/search?q=...&k=8 -> {"results": [{"title","url","text","detail"}]}
        data = await self._get_json(http, self.cfg.alexandria_url.rstrip("/") + "/search",
                                    {"q": question, "k": "8"})
        stamp = time.time()
        return [dict(found("library", "Library", r.get("title", "Untitled"), r.get("detail", ""),
                           r.get("url", ""), r.get("text", "")), retrieved_at=stamp)
                for r in data.get("results", []) if r.get("text")]


def found(kind, source, title, detail, url, text) -> dict:
    return {"kind": kind, "source_name": source, "title": title, "detail": detail, "url": url, "text": text}


def _same(url: str) -> str:
    return url.strip().rstrip("/").replace("http://", "https://").lower()


def score(text: str, stems: list[str]) -> int:
    lower = text.lower()
    return sum(tu.contains_stem(lower, s) for s in stems)


def choose(items: list[dict], stems: list[str], max_passages: int = 10) -> list[dict]:
    """Rank and number passages: trusted sources by keyword match (at most 4 per article and 3
    preprints), the local library always eligible, web pages last and only if new."""
    min_score = 2 if len(stems) >= 3 else 1
    seen, trusted, web = set(), [], []
    for it in items:
        if it["text"] in seen:
            continue
        seen.add(it["text"])
        s = score(it["text"], stems)
        if it["kind"] == "web":
            if s >= 1 or not stems:
                web.append((it, s))
        elif it["kind"] == "library" or s >= min_score:
            trusted.append((it, s + (2 if it["kind"] == "library" else 0)))
    per_url: dict[str, list] = {}
    for it, s in sorted(trusted, key=lambda x: -x[1]):
        per_url.setdefault(it["url"], []).append((it, s))
    trusted = sorted((x for v in per_url.values() for x in v[:MAX_PER_ARTICLE]), key=lambda x: -x[1])
    urls = {_same(it["url"]) for it, _ in trusted}
    web = [(it, s) for it, s in web if _same(it["url"]) not in urls][:MAX_WEB]
    room = max_passages if not web else min(max_passages, max_passages + 2 - len(web))
    preprints, picked = 0, []
    for it, s in trusted:
        if it["kind"] == "preprint":
            preprints += 1
            if preprints > MAX_ARXIV:
                continue
        picked.append((it, s))
        if len(picked) >= room:
            break
    out = []
    for i, (it, s) in enumerate(picked + web, 1):
        out.append({**it, "id": f"S{i}", "text": tu.truncate(it["text"], 1500), "score": s})
    return out
