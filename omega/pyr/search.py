"""Pŷr search for OMEGA: queries → retrieval → cited answer → coverage revision → checks → six rules."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Awaitable, Callable

from ..llm import LLM
from . import anchors, claims as cl, prompts
from .retrieval import Retriever

Progress = Callable[[str], Awaitable[None]]


async def _noop(_: str) -> None:
    return None


async def search(question: str, llm: LLM, model: str, search_cfg, cache_dir: Path,
                 progress: Progress = _noop) -> dict:
    await progress("Writing search queries")
    reply = await llm.complete(model, [{"role": "system", "content": prompts.QUERY_SYSTEM},
                                       {"role": "user", "content": prompts.query_user(question)}],
                               temperature=0.2)
    queries = prompts.parse_queries(reply, question)
    await progress("Searching: " + "; ".join(queries))

    retriever = Retriever(search_cfg, cache_dir)
    passages = await retriever.retrieve(question, queries)
    now = time.time()
    for p in passages:
        anchors.rate_source(p, now, search_cfg.cache_days)
    await progress(f"Kept {len(passages)} passages")

    if not passages:
        return {"question": question, "queries": queries, "answer": "The sources I can reach returned nothing "
                "usable for this question, so I can't give a checked answer.", "passages": [], "claims": [],
                "summary": anchors.summary([], None, search_cfg.verify), "notes": retriever.notes}

    user = prompts.search_user(question, passages)
    msgs = [{"role": "system", "content": prompts.SEARCH_SYSTEM}, {"role": "user", "content": user}]
    await progress("Writing the cited answer")
    draft = await llm.complete(model, msgs, temperature=0.3)
    body, spec = cl.split_speculation(draft)
    parsed = cl.parse(body)
    cov = cl.Coverage.of(parsed)

    if search_cfg.verify and cov.needs_revision:
        await progress(f"Only {cov.cited} of {cov.statements} statements cited; asking for a rewrite")
        revised = await llm.complete(model, [msgs[0], {"role": "user", "content": prompts.revision_user(
            user, draft, cov.cited, cov.statements)}], temperature=0.2)
        r_body, r_spec = cl.split_speculation(revised)
        r_parsed = cl.parse(r_body)
        r_cov = cl.Coverage.of(r_parsed)
        if cov.accept(r_cov, r_body):
            body, spec, parsed, cov = r_body, r_spec or spec, r_parsed, r_cov

    by_id = {p["id"]: p for p in passages}
    out_claims = []
    for c in parsed:
        d = cl.as_dict(c)
        if search_cfg.verify and c.kind == "cited":
            d["check"] = cl.as_dict(cl.check(c, by_id))
        d["flags"] = anchors.review_claim(d, by_id) if search_cfg.verify else []
        out_claims.append(d)
    await progress("Checked citations")
    return {
        "question": question,
        "queries": queries,
        "answer": body,
        "passages": passages,
        "claims": out_claims,
        "coverage": {"cited": cov.cited, "no_source": cov.no_source, "statements": cov.statements},
        "summary": anchors.summary(out_claims, spec, search_cfg.verify),
        "notes": retriever.notes,
    }


def as_markdown(result: dict) -> str:
    """A search result as plain Markdown, for plan steps and readouts."""
    lines = [result["answer"], ""]
    s = result["summary"]
    if s.get("speculation"):
        lines.append(f"Speculation: {s['speculation']['level']} — {s['speculation']['reason']}")
    uncited = s.get("uncited", 0)
    lines.append(f"Checks: {s['supported']} of {s['cited']} cited claims passed, {s['cited'] - s['supported']} need checking; "
                 f"{uncited} statement{'s' if uncited != 1 else ''} had no citation.")
    for c in result["claims"]:
        if c.get("flags"):
            lines.append(f"- Flagged: \"{c['text'][:120]}\" — {'; '.join(c['flags'])}")
    lines += ["", "Sources:"]
    lines += [f"- [{p['id']}] {p['tier']}: {p['title']} — {p['url']}" for p in result["passages"]]
    return "\n".join(lines)
