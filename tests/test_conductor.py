import asyncio
import json

import fake_llm
from fastapi.testclient import TestClient

from omega.conductor import Conductor
from omega.figures import render
from omega.server import create_app

CONVO = [{"role": "user", "content": "Explain the pendulum period and plot it."}]


def run(coro):
    return asyncio.run(coro)


async def wait_done(c: Conductor, run_id: str, timeout=60):
    for _ in range(timeout * 10):
        if c.active is None and c.load(run_id)["status"] in ("done", "failed", "cancelled"):
            return c.load(run_id)
        await asyncio.sleep(0.1)
    raise TimeoutError(c.load(run_id))


def test_figure_render(tmp_path):
    code = "plt.plot([1,2],[3,4]); plt.savefig('figure.png')"
    res = run(render(code, tmp_path / "f.png"))
    assert res.ok and (tmp_path / "f.png").stat().st_size > 1000
    bad = run(render("raise SystemExit(3)", tmp_path / "g.png"))
    assert not bad.ok


def test_full_run_sequential_models_and_readout(cfg):
    async def go():
        c = Conductor(cfg)
        plan = await c.make_plan(CONVO)
        assert plan["status"] == "awaiting_approval" and len(plan["steps"]) == 4
        assert [s["type"] for s in plan["steps"]] == ["model", "figure", "hermes", "model"]
        fake_llm.CALLS.clear()
        c.approve(plan["run_id"])
        return c, await wait_done(c, plan["run_id"])

    c, plan = run(go())
    assert plan["status"] == "done", plan
    assert all(s["status"] == "done" for s in plan["steps"])
    d = c.dir(plan["run_id"])
    assert (d / "out/2.png").exists()
    assert "notes.md" in (d / "out/3.md").read_text()
    assert "succeeded" in (d / "out/readout.md").read_text()
    order = [(x["model"], x["path"].startswith("/hermes")) for x in fake_llm.CALLS]
    # step 1 on coder, step 2 on chat, step 3 via Hermes, step 4 chat, then the chat model for the readout
    assert order == [("coder", False), ("chat", False), ("hermes-agent", True), ("chat", False), ("chat", False)]
    log = (d / "run.log").read_text()
    assert "Tool: write_file" in log and "Readout written" in log and "Lock released" in log
    # Each Hermes tool call is logged once, with its label, and never as "completed".
    assert log.count("Tool: write_file") == 1 and "Tool: write_file notes.md" in log
    assert "completed" not in log
    # OMEGA may talk to llama-swap, omega-swap or llama-server directly; the log doesn't name one.
    assert "Asking llama-swap" not in log


def test_resume_skips_done_steps(cfg):
    async def go():
        c = Conductor(cfg)
        plan = await c.make_plan(CONVO)
        # Pretend OMEGA died after step 1 finished and while step 2 was running.
        plan["status"] = "running"
        plan["steps"][0].update(status="done", output="out/1.md")
        (c.dir(plan["run_id"]) / "out/1.md").write_text("already done")
        plan["steps"][1]["status"] = "running"
        c.save(plan)
        fake_llm.CALLS.clear()
        c2 = Conductor(cfg)  # a fresh process
        assert c2.resume_unfinished() == [plan["run_id"]]
        return c2, await wait_done(c2, plan["run_id"])

    c2, plan = run(go())
    assert plan["status"] == "done"
    assert (c2.dir(plan["run_id"]) / "out/1.md").read_text() == "already done"
    assert fake_llm.CALLS[0]["model"] == "chat"  # resumed at step 2, never re-ran step 1 on coder
    assert "resuming" in (c2.dir(plan["run_id"]) / "run.log").read_text()


def test_lock_blocks_second_run(cfg):
    async def go():
        c = Conductor(cfg)
        p1 = await c.make_plan(CONVO)
        p2 = await c.make_plan(CONVO)
        c.approve(p1["run_id"])
        try:
            c.approve(p2["run_id"])
            raise AssertionError("second run should be locked out")
        except Exception as e:
            assert "Busy" in type(e).__name__
        await wait_done(c, p1["run_id"])
    run(go())


def sse_events(resp):
    return [json.loads(line[5:]) for line in resp.text.splitlines() if line.startswith("data:")]


def test_server_chat_search_and_figure(cfg):
    with TestClient(create_app(cfg)) as client:
        assert client.get("/api/state").json()["assistant_name"] == "Tester"
        r = client.post("/api/chat", json={"messages": [{"role": "user", "content": "hi"}], "mode": "chat"})
        ev = sse_events(r)
        assert "".join(e["text"] for e in ev if e["type"] == "text") == "Hello from the fake model."
        assert any(e["type"] == "thinking" for e in ev)

        r = client.post("/api/chat", json={"messages": [{"role": "user", "content": "please draw it"}]})
        fig = [e for e in sse_events(r) if e["type"] == "figure"]
        assert fig and client.get(fig[0]["url"]).status_code == 200

        r = client.post("/api/chat", json={"messages": [{"role": "user", "content": "pendulum period?"}], "mode": "search"})
        res = [e for e in sse_events(r) if e["type"] == "search"][0]["result"]
        assert res["summary"]["cited"] == 2 and res["summary"]["speculation"]["level"] == "settled"
        assert res["passages"][0]["tier"].startswith("Encyclopedia")
        assert [c["check"]["verdict"] for c in res["claims"] if c["kind"] == "cited"] == ["ok", "ok"]


def test_server_access_key(cfg):
    cfg.access_key = "s3cret"
    with TestClient(create_app(cfg)) as client:
        assert client.get("/api/state").status_code == 401
        assert client.get("/api/state", headers={"X-Omega-Key": "s3cret"}).status_code == 200
        assert client.get("/").status_code == 200


def test_long_inputs_are_cut_with_a_pointer_and_hermes_gets_full_file_paths(cfg):
    """A long step output used to be cut at 8000 characters with no way to reach the rest, so a Hermes
    step saved half a document, and it had to guess where a figure was. Now the cut says where the
    full output is, and a Hermes step gets every earlier step's files by absolute path."""
    cfg.step_input_chars = 1000

    async def go():
        c = Conductor(cfg)
        plan = await c.make_plan(CONVO)
        # Pretend steps 1 and 2 are done, step 1 with a long output and step 2 with a figure.
        plan["status"] = "running"
        d = c.dir(plan["run_id"])
        (d / "out/1.md").write_text("x" * 5000 + "THE END")
        (d / "out/2.md").write_text("![Plot](2.png)")
        (d / "out/2.png").write_bytes(b"png")
        plan["steps"][0].update(status="done", output="out/1.md")
        plan["steps"][1].update(status="done", output="out/2.md")
        plan["steps"][2]["inputs"] = [1, 2]
        c.save(plan)
        fake_llm.CALLS.clear()
        c.resume_unfinished()
        return c, await wait_done(c, plan["run_id"])

    c, plan = run(go())
    assert plan["status"] == "done"
    d = c.dir(plan["run_id"])
    hermes = next(x for x in fake_llm.CALLS if x["path"].startswith("/hermes"))
    text = hermes["messages"][-1]["content"]
    assert "THE END" not in text and f"cut for length at 1000 of 5007 characters. The full output is in {d / 'out/1.md'}" in text
    assert "FILES FROM EARLIER STEPS" in text
    assert f"- step 1: {d / 'out/1.md'}" in text and f"- step 2: {d / 'out/2.png'}" in text
    model_step = next(x for x in fake_llm.CALLS if x["model"] == "chat" and "OUTPUT OF STEP" in x["messages"][-1]["content"])
    assert "FILES FROM EARLIER STEPS" not in model_step["messages"][-1]["content"]  # only Hermes can open files
