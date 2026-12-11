import time

from omega.pyr import anchors, claims as cl, retrieval


def passages():
    return {"S1": {"id": "S1", "kind": "encyclopedia", "url": "https://en.wikipedia.org/wiki/Ruby",
                   "text": "Ruby gets its red colour from chromium. About 1,700 carats were found."},
            "S2": {"id": "S2", "kind": "web", "url": "https://example.com/x",
                   "text": "A shocking breakthrough proves everything."}}


def test_parse_markers_and_kinds():
    text = ("Ruby is red because of chromium. [S1] It is a lovely stone and people like it a great deal. "
            "My analogy is a stained-glass window. [no source]\n"
            "## Check it yourself\n- S1 says chromium [S1]")
    got = cl.parse(text)
    kinds = [c.kind for c in got]
    assert kinds == ["cited", "uncited", "no_source"]
    assert got[0].source_ids == ["S1"]


def test_merged_markers():
    got = cl.parse("Chromium colours ruby red in the stone. [S1][S2]")
    assert got[0].source_ids == ["S1", "S2"]


def test_check_numbers_and_invalid():
    c = cl.Claim("About 1700 carats of ruby were found.", ["S1"], "cited")
    assert cl.check(c, passages()).verdict == "ok"
    c2 = cl.Claim("About 9999 carats of ruby were found.", ["S1"], "cited")
    assert cl.check(c2, passages()).verdict == "number_missing"
    c3 = cl.Claim("Ruby is red.", ["S9"], "cited")
    assert cl.check(c3, passages()).verdict == "invalid"


def test_coverage_revision_rule():
    claims = [cl.Claim("x" * 50, [], "uncited")] * 4
    assert cl.Coverage.of(claims).needs_revision
    good = [cl.Claim("a", ["S1"], "cited")] * 4
    assert not cl.Coverage.of(good).needs_revision


def test_speculation_split():
    body, spec = cl.split_speculation("Answer. [S1]\n\n**Speculation:** partly speculative — sources stop at 2020")
    assert body == "Answer. [S1]"
    assert spec == {"level": "partly speculative", "reason": "sources stop at 2020"}
    assert cl.split_speculation("No rating here.")[1] is None


def test_anchor_tiers_grabby_and_stale():
    p = anchors.rate_source(dict(passages()["S2"], title="Shocking!", retrieved_at=time.time() - 40 * 86400))
    assert p["weight"] < 0.4 and any("sensational" in f for f in p["flags"])
    assert any("stale" in f for f in p["flags"])
    j = anchors.rate_source({"kind": "journal", "title": "t", "text": "plain", "url": "u"})
    assert j["weight"] == 1.0 and j["flags"] == []


def test_anchor_claim_review():
    ps = passages()
    grabby = {"text": "This always cures ruby fading.", "source_ids": ["S1"], "kind": "cited", "check": {"verdict": "ok"}}
    assert any("second independent source" in f for f in anchors.review_claim(grabby, ps))
    web_only = {"text": "Ruby is shiny.", "source_ids": ["S2"], "kind": "cited", "check": {"verdict": "ok"}}
    assert any("unvetted" in f for f in anchors.review_claim(web_only, ps))


def test_choose_ranks_and_limits():
    items = [retrieval.found("encyclopedia", "Wikipedia", "Ruby", "", "https://w/ruby", f"ruby chromium red stone {i} " * 5)
             for i in range(6)]
    items += [retrieval.found("preprint", "arXiv", f"P{i}", "", f"https://a/{i}", f"ruby chromium red paper {i} " * 5) for i in range(5)]
    items += [retrieval.found("web", "site", "W", "", "https://w/ruby", "ruby chromium red")]
    got = retrieval.choose(items, ["ruby", "chromi", "red"], 10)
    assert sum(p["url"] == "https://w/ruby" for p in got) == 4  # 4 per article, web duplicate dropped
    assert sum(p["kind"] == "preprint" for p in got) == 3
    assert [p["id"] for p in got] == [f"S{i}" for i in range(1, len(got) + 1)]
