"""Citation markers, the automatic pre-check, citation coverage and the speculation rating
(ported from Pŷr's Lesson.kt)."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from . import textutil as tu

MARKER = re.compile(r"\[\s*(no source|S\d+(?:\s*[,;]\s*S?\d+)*)\s*]", re.I)
ID = re.compile(r"(\d+)")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[\"'(*_]?[A-Z0-9])")
LIST_PREFIX = re.compile(r"^(?:[-*•]|\d+[.)])\s+")
ITALIC = re.compile(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])")


@dataclass
class Claim:
    text: str
    source_ids: list[str]
    kind: str  # "cited", "no_source", "uncited"


def plain(text: str) -> str:
    return ITALIC.sub(r"\1", text.replace("**", "")).replace("`", "")


def _split(segment: str) -> list[str]:
    s = segment.strip().lstrip(".,;: ").strip()
    return [p.strip() for p in SENTENCE_SPLIT.split(s) if p.strip() and any(c.isalpha() for c in p)]


def parse(reply: str) -> list[Claim]:
    claims: list[Claim] = []
    pointer = False
    for raw in reply.splitlines():
        line = plain(LIST_PREFIX.sub("", raw.strip()))
        if not line:
            continue
        if line.startswith("#"):
            pointer = "check it yourself" in line.lower()
            continue
        if pointer:
            continue
        groups: list[list] = []  # [start, end, ids, no_source]
        for m in MARKER.finditer(line):
            inner = m.group(1)
            no_src = inner.lower() == "no source"
            ids = [] if no_src else [f"S{int(x)}" for x in ID.findall(inner)]
            if groups and not line[groups[-1][1]:m.start()].strip():
                g = groups[-1]
                g[1] = m.end()
                g[2] = list(dict.fromkeys(g[2] + ids))
                g[3] = g[3] or no_src
            else:
                groups.append([m.start(), m.end(), ids, no_src])
        pos = 0
        for start, end, ids, _ in groups:
            sentences = _split(line[pos:start])
            if sentences:
                for s in sentences[:-1]:
                    _uncited(claims, s)
                claims.append(Claim(sentences[-1], ids, "cited" if ids else "no_source"))
            pos = end
        for s in _split(line[pos:]):
            _uncited(claims, s)
    return claims


def _uncited(claims: list[Claim], sentence: str) -> None:
    if len(sentence) >= 40 and not sentence.endswith("?"):
        claims.append(Claim(sentence, [], "uncited"))


@dataclass
class AutoCheck:
    verdict: str  # "ok", "weak", "number_missing", "invalid"
    overlap: float
    missing_numbers: list[str] = field(default_factory=list)
    invalid_ids: list[str] = field(default_factory=list)


def check(claim: Claim, passages: dict[str, dict]) -> AutoCheck:
    invalid = [i for i in claim.source_ids if i not in passages]
    cited = [passages[i] for i in claim.source_ids if i in passages]
    if not cited:
        return AutoCheck("invalid", 0.0, [], invalid)
    joined = "\n".join(p["text"] for p in cited)
    lower = joined.lower()
    words = list(dict.fromkeys(tu.content_words(claim.text)))
    matched = [w for w in words if tu.contains_stem(lower, w)]
    overlap = 1.0 if not words else len(matched) / len(words)
    missing = sorted(n for n in tu.numbers(claim.text) if not tu.contains_number(joined, n))
    verdict = "number_missing" if missing else ("weak" if overlap < 0.35 else "ok")
    return AutoCheck(verdict, round(overlap, 2), missing, invalid)


@dataclass
class Coverage:
    cited: int
    no_source: int
    statements: int

    @property
    def fraction(self) -> float:
        return 1.0 if self.statements == 0 else self.cited / self.statements

    @property
    def score(self) -> float:
        return 1.0 if self.statements == 0 else (self.cited + 0.5 * self.no_source) / self.statements

    @property
    def needs_revision(self) -> bool:
        return self.statements >= 3 and (self.fraction < 1 / 3 or self.score < 0.5)

    def accept(self, revised: "Coverage", revised_text: str) -> bool:
        return (bool(revised_text.strip()) and revised.statements >= max(3, self.statements // 2)
                and revised.cited > self.cited and revised.score > self.score)

    @staticmethod
    def of(claims: list[Claim]) -> "Coverage":
        return Coverage(sum(c.kind == "cited" for c in claims),
                        sum(c.kind == "no_source" for c in claims), len(claims))


SPEC_LINE = re.compile(
    r"^(?:#+\s*)?(?:[-*•>]\s+)?[*_]*\s*speculation(?:\s+(?:rating|check|level|verdict))?\s*[*_]*\s*[:：—–-]\s*[*_]*\s*<?\s*"
    r"(settled|established|partly speculative|partially speculative|partly|partially|mostly speculative|highly speculative|speculative)"
    r"\b\s*>?[*_]*\s*(?:[—–\-:.,;]+\s*)?(.*)$", re.I)
SPEC_HEADING = re.compile(r"^(?:#+\s*)?[*_]*\s*speculation(?:\s+(?:rating|check|level|verdict))?\s*[*_:]*\s*$", re.I)


def split_speculation(reply: str) -> tuple[str, dict | None]:
    lines = reply.splitlines()
    idx = next((i for i in range(len(lines) - 1, -1, -1) if SPEC_LINE.match(lines[i].strip())), -1)
    if idx < 0:
        return reply.rstrip(), None
    m = SPEC_LINE.match(lines[idx].strip())
    word = m.group(1).lower()
    level = "settled" if word.startswith(("settled", "established")) else (
        "partly speculative" if word.startswith("part") else "speculative")
    reason = plain(m.group(2)).strip().strip("*_ ")
    del lines[idx]
    above = next((i for i in range(idx - 1, -1, -1) if lines[i].strip()), None)
    if above is not None and SPEC_HEADING.match(lines[above].strip()):
        del lines[above]
    return "\n".join(lines).rstrip(), {"level": level, "reason": reason}


def as_dict(obj) -> dict:
    return asdict(obj)
