"""Server helpers."""
def test_access_key_is_redacted_from_access_log():
    import logging
    from omega.server import RedactKey
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', (
        "127.0.0.1:5", "GET", "/api/figures/a.png?key=s3cret&x=1", "1.1", 200), None)
    RedactKey().filter(rec)
    assert "s3cret" not in rec.getMessage() and "key=***&x=1" in rec.getMessage()


def test_ping_needs_no_key_and_says_whether_the_key_fits(cfg):
    from fastapi.testclient import TestClient
    from omega.server import create_app
    cfg.access_key = "s3cret"
    with TestClient(create_app(cfg)) as client:
        assert client.get("/api/system").status_code == 401
        assert client.get("/api/ping").json() == {"omega": "ok", "key_required": True, "setup": False, "key_ok": False}
        assert client.get("/api/ping", headers={"X-Omega-Key": "nope"}).json()["key_ok"] is False
        assert client.get("/api/ping", headers={"X-Omega-Key": "s3cret"}).json()["key_ok"] is True


def test_system_check_reports_each_part(cfg):
    import fake_llm
    from fastapi.testclient import TestClient
    from omega.server import create_app
    fake_llm.RUNNING = {"current": "chat", "alive": True, "inflight": 0, "mem_available_mib": 11000,
                        "load_seconds": {"chat": 14.6}, "crashed": ["coder"], "events": ["loaded chat"]}
    try:
        with TestClient(create_app(cfg)) as client:
            st = client.get("/api/system").json()
    finally:
        fake_llm.RUNNING = None
    assert st["swapper"]["ok"] and st["swapper"]["kind"] == "omega-swap"
    assert st["swapper"]["mem_available_mib"] == 11000
    chat, coder = st["models"]
    assert chat["loaded"] and chat["chat"] and chat["load_seconds"] == 14.6 and not chat["crashed"]
    assert coder["crashed"] and not coder["loaded"] and coder["listed"]
    assert st["hermes"] == {"enabled": True, "ok": True, "model": "hermes-agent"}
    assert "Wikipedia" in st["search"]["sources"]


def test_system_check_with_a_plain_swapper_and_hermes_down(cfg):
    from fastapi.testclient import TestClient
    from omega.server import create_app
    cfg.hermes.base_url = "http://127.0.0.1:9/v1"  # nothing listens on the discard port
    with TestClient(create_app(cfg)) as client:
        st = client.get("/api/system").json()
    assert st["swapper"]["ok"] and st["swapper"]["kind"] == "other"
    assert st["hermes"]["ok"] is False and st["hermes"]["error"]


def test_system_check_when_the_swapper_is_down(cfg):
    from fastapi.testclient import TestClient
    from omega.server import create_app
    cfg.llm.base_url = "http://127.0.0.1:9/v1"
    with TestClient(create_app(cfg)) as client:
        st = client.get("/api/system").json()
    assert st["swapper"]["ok"] is False and "not answering" in st["swapper"]["error"]
    assert not any(m["listed"] for m in st["models"])


def test_model_test_and_clear(cfg):
    import fake_llm
    from fastapi.testclient import TestClient
    from omega.server import create_app
    fake_llm.CLEARED.clear()
    with TestClient(create_app(cfg)) as client:
        r = client.post("/api/system/models/coder/test").json()
        assert r["ok"] and r["reply"] == "Hello from the fake model."
        assert fake_llm.CALLS[-1]["model"] == "coder"
        assert client.post("/api/system/models/coder/clear").json() == {"ok": True}
        assert fake_llm.CLEARED == ["coder"]
        assert client.post("/api/system/models/nope/test").status_code == 404


def test_chat_error_names_the_part_that_is_down(cfg):
    import json
    from fastapi.testclient import TestClient
    from omega.server import create_app
    cfg.llm.base_url = "http://127.0.0.1:9/v1"
    with TestClient(create_app(cfg)) as client:
        r = client.post("/api/chat", json={"messages": [{"role": "user", "content": "hi"}]})
    ev = [json.loads(l[5:]) for l in r.text.splitlines() if l.startswith("data:")]
    assert ev[-1] == {"type": "error", "text": "the model swapper is not answering (connection refused)"}
