"""The six ingestion rules (Hank's anchors), applied to every source and every claim.

1. The more it grabs you, the more you check it: sensational wording lowers a source's weight, and a
   grabby claim needs two independent sources before it counts as supported.
2. Make the good path the easy one: verification is on unless the setting turns it off.
3. Everything is maintenance: every source carries when it was retrieved; old ones are marked stale.
4. The unknown is still here: every answer needs a speculation rating; "not covered" is a valid answer.
5. Humanity is made of trust: every claim keeps its sources, tiers and check result, shown to the reader.
6. Birders hear birds: sources are weighted by expertise, with journal abstracts first.
"""
from __future__ import annotations

import re
import time
from urllib.parse import urlparse

# Rule 6: tiers by expertise. "library" is a curated local collection you vetted yourself.
TIERS = {
    "journal": (1.0, "Journal abstract (peer reviewed)"),
    "library": (1.0, "Your library (curated)"),
    "encyclopedia": (0.9, "Encyclopedia"),
    "preprint": (0.6, "Preprint (not peer reviewed)"),
    "web": (0.4, "Web page (not vetted)"),
}

# Rule 1: wording built to grab attention rather than inform.
GRABBY = re.compile(
    r"\b(shocking|stunning|unbelievable|mind[- ]blowing|miracle|revolutionary|game[- ]changer|"
    r"breakthrough|secret|they don'?t want|debunk(?:ed|s)?|destroys?|proves?|proven|"
    r"guaranteed|cures?|100 ?%|always|never|everyone knows|no one|nobody|best ever|worst ever)\b",
    re.I,
)

DAY = 86400


def grabby_words(text: str) -> list[str]:
    return sorted({m.group(0).lower() for m in GRABBY.finditer(text)})


def rate_source(p: dict, now: float | None = None, cache_days: int = 30) -> dict:
    """Adds tier, weight and flags to a passage dict (rules 1, 3, 6)."""
    now = now or time.time()
    weight, label = TIERS.get(p.get("kind", "web"), TIERS["web"])
    flags = []
    grab = grabby_words(p.get("title", "") + " " + p.get("text", ""))
    if len(grab) >= 2:
        weight *= 0.7
        flags.append("sensational wording: " + ", ".join(grab[:4]))
    age_days = (now - p.get("retrieved_at", now)) / DAY
    if age_days > cache_days:
        flags.append(f"retrieved {int(age_days)} days ago, may be stale")
    p.update(tier=label, weight=round(weight, 2), flags=flags)
    return p


def _site(url: str) -> str:
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def review_claim(claim: dict, passages: dict[str, dict]) -> list[str]:
    """Flags for one checked claim (rules 1, 5, 6). claim has text, source_ids, kind, check."""
    flags = []
    cited = [passages[i] for i in claim.get("source_ids", []) if i in passages]
    if claim["kind"] == "uncited":
        flags.append("states something about the world with no marker")
        return flags
    if not cited:
        return flags
    independent = {_site(p["url"]) for p in cited}
    if grabby_words(claim["text"]) and len(independent) < 2:
        flags.append("grabby claim with one source: needs a second independent source")
    kinds = {p.get("kind") for p in cited}
    if kinds == {"preprint"}:
        flags.append("rests only on a preprint")
    elif kinds <= {"web", "preprint"}:
        flags.append("rests only on unvetted web pages")
    verdict = (claim.get("check") or {}).get("verdict")
    if verdict == "number_missing":
        flags.append("a number in this claim is not in the cited passage")
    elif verdict == "weak":
        flags.append("little of this claim's wording is in the cited passage")
    elif verdict == "invalid":
        flags.append("cites a passage that does not exist")
    return flags


def summary(claims: list[dict], speculation: dict | None, verify_on: bool) -> dict:
    """Which rules fired, in plain words, for the answer card (rules 2, 4, 5)."""
    flagged = [c for c in claims if c.get("flags")]
    cited = [c for c in claims if c["kind"] == "cited"]
    supported = [c for c in cited if not c.get("flags")]
    notes = []
    if not verify_on:
        notes.append("Verification is switched off in settings.")
    if speculation is None:
        notes.append("The model gave no speculation rating, so treat the answer as unrated.")
    return {
        "claims": len(claims),
        "cited": len(cited),
        "supported": len(supported),
        "flagged": len(flagged),
        # flagged = cited claims that failed a check + statements with no citation at all
        "uncited": sum(1 for c in claims if c["kind"] == "uncited"),
        "speculation": speculation,
        "notes": notes,
    }
