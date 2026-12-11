"""Text helpers shared by retrieval ranking and citation checking (ported from Pŷr's TextUtil)."""
from __future__ import annotations

import re

STOPWORDS = {
    "about", "above", "after", "again", "against", "also", "although", "among", "another",
    "because", "been", "before", "being", "below", "between", "both", "but", "called",
    "could", "does", "doing", "down", "during", "each", "either", "else", "even", "every",
    "from", "further", "have", "having", "here", "however", "into", "itself", "just",
    "know", "known", "like", "made", "make", "makes", "many", "more", "most", "much", "must",
    "near", "need", "only", "other", "ours", "over", "same", "should", "since", "some",
    "such", "than", "that", "their", "them", "then", "there", "these", "they", "this",
    "those", "through", "thus", "under", "until", "upon", "used", "uses", "using", "very",
    "want", "were", "what", "when", "where", "whether", "which", "while", "will", "with",
    "within", "without", "would", "your", "yours", "learn", "learning", "explain", "teach",
    "work", "works", "happen", "happens", "really", "thing", "things", "something",
}

WORD = re.compile(r"[^\W\d_][\w'-]*")
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def content_words(text: str) -> list[str]:
    """Lowercase content words, 4+ letters, minus stopwords."""
    out = []
    for m in WORD.finditer(text.lower()):
        w = m.group(0).strip("'-")
        if len(w) >= 4 and w not in STOPWORDS:
            out.append(w)
    return out


def numbers(text: str) -> set[str]:
    """Distinct numbers, separators removed ("1,700" -> "1700"). Single digits ignored."""
    return {n for n in (m.group(0).replace(",", "") for m in NUMBER.finditer(text)) if len(n) >= 2}


def stem(word: str) -> str:
    """A crude stem so "fluoresces" and "fluorescence" meet: the first 6 letters."""
    return word if len(word) <= 6 else word[:6]


def contains_stem(haystack_lower: str, word: str) -> bool:
    s = stem(word)
    i = haystack_lower.find(s)
    while i >= 0:
        if i == 0 or not haystack_lower[i - 1].isalnum():
            return True
        i = haystack_lower.find(s, i + 1)
    return False


def contains_number(haystack: str, number: str) -> bool:
    return number in haystack.replace(",", "")


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    stop = cut.rfind(". ")
    return cut[: stop + 1] if stop > limit // 2 else cut + "…"
