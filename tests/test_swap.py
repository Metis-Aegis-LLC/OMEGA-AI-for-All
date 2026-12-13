"""omega-swap: one model at a time, pre-flight before loads, crashed models stay down."""
import sys
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from omega import swap

FAKE = Path(__file__).with_name("fake_model_proc.py")


def make(tmp_path, models, monkeypatch, others=(), training=()):
    cfg = {"healthCheckTimeout": 20, "models": {
        n: dict({"cmd": f"{sys.executable} {FAKE} ${{PORT}} {n} {m.get('crash', 0)}"},
                **{k: v for k, v in m.items() if k != "crash"}) for n, m in models.items()}}
    p = tmp_path / "llama-swap.yaml"
    p.write_text(yaml.safe_dump(cfg, sort_keys=False))
    monkeypatch.setattr(swap, "other_inference", lambda pattern, own: list(others))
    monkeypatch.setattr(swap, "training_runs", lambda own: list(training))  # not this machine's real runs
    sw = swap.Swapper(p, tmp_path / "state")
    return sw, TestClient(swap.create_app(sw))


def ask(client, model, stream=False):
    return client.post("/v1/chat/completions", json={"model": model, "stream": stream,
                                                     "messages": [{"role": "user", "content": "hi"}]})


def test_nothing_loaded_until_asked_then_one_at_a_time(tmp_path, monkeypatch):
    sw, c = make(tmp_path, {"chat": {}, "alt": {}}, monkeypatch)
    with c:
        assert c.get("/running").json()["current"] is None
        assert [m["id"] for m in c.get("/v1/models").json()["data"]] == ["chat", "alt"]
        assert "hello from chat" in ask(c, "chat").text
        first = sw.proc
        assert "\" from alt\"" in ask(c, "alt", stream=True).text  # streamed in two chunks
        assert first.poll() is not None, "the previous model must be unloaded before the next loads"
        assert c.get("/running").json()["current"] == "alt"
        assert "hello from chat" in ask(c, "chat").text
    assert sw.proc is None, "stopping omega-swap unloads the model"


def test_unknown_model_is_404(tmp_path, monkeypatch):
    _, c = make(tmp_path, {"chat": {}}, monkeypatch)
    with c:
        assert ask(c, "nope").status_code == 404


def test_preflight_refuses_low_memory_and_other_servers(tmp_path, monkeypatch):
    _, c = make(tmp_path, {"big": {"minFreeMiB": 10 ** 9}}, monkeypatch)
    with c:
        r = ask(c, "big")
        assert r.status_code == 503 and "MemAvailable" in r.text
    _, c = make(tmp_path, {"chat": {}}, monkeypatch, others=["123 /usr/bin/llama-server -m x"])
    with c:
        r = ask(c, "chat")
        assert r.status_code == 503 and "another inference server" in r.text


def test_crashed_model_stays_down_until_cleared(tmp_path, monkeypatch):
    sw, c = make(tmp_path, {"chat": {"crash": 1}}, monkeypatch)
    with c:
        assert ask(c, "chat").status_code == 200
        assert ask(c, "chat").status_code >= 500          # the process dies on the second request
        r = ask(c, "chat")
        assert r.status_code == 503 and "stays down" in r.text
        assert c.get("/running").json()["crashed"] == ["chat"]
        assert c.post("/crashed/chat/clear").status_code == 200
        assert ask(c, "chat").status_code == 200           # a person cleared it, so it may load again


def test_memory_guard_stops_the_model_and_keeps_it_down(tmp_path, monkeypatch):
    """If memory runs low after loading, the model is stopped before the kernel OOM-kills something."""
    sw, c = make(tmp_path, {"chat": {}}, monkeypatch)
    sw.guard_mib, sw.guard_interval = 1000, 0.05
    free = {"mib": 20000}
    monkeypatch.setattr(swap, "mem_available_mib", lambda: free["mib"])
    with c:
        assert ask(c, "chat").status_code == 200
        proc = sw.proc
        free["mib"] = 500                      # the model's memory grew; the node is about to run out
        import time
        for _ in range(100):
            if proc.poll() is not None and sw.current is None:
                break
            time.sleep(0.05)
        assert proc.poll() is not None and sw.current is None
        assert "memory guard" in sw.marker("chat").read_text()
        free["mib"] = 20000
        r = ask(c, "chat")
        assert r.status_code == 503 and "stays down" in r.text   # not reloaded on its own


def test_image_models_swap_like_any_other(tmp_path, monkeypatch):
    sw, c = make(tmp_path, {"chat": {}, "image": {}}, monkeypatch)
    with c:
        assert "hello from chat" in ask(c, "chat").text
        chat = sw.proc
        r = c.post("/v1/images/generations", json={"model": "image", "prompt": "a cat", "size": "512x512"})
        assert r.status_code == 200 and r.json()["data"][0]["b64_json"].startswith("iVBOR")
        assert chat.poll() is not None and c.get("/running").json()["current"] == "image"


def test_image_servers_count_as_inference_processes():
    import re
    rx = re.compile(swap.INFERENCE_PATTERN)
    assert rx.search("/home/x/builds/stable-diffusion.cpp/build/bin/sd-server ")
    assert rx.search("sd-cli ")
    assert not rx.search("/usr/bin/vsd-serverless ")


def test_cross_platform_helpers(monkeypatch):
    import os
    from omega import swap
    assert swap.program_name("C:\\Program Files\\llama\\llama-server.exe") == "C:/Program Files/llama/llama-server"
    rx = __import__("re").compile(swap.INFERENCE_PATTERN)
    for exe in ("/usr/bin/llama-server", "C:\\llama\\llama-server.exe", "ollama", "/opt/sd-server"):
        assert rx.search(swap.program_name(exe) + " "), exe
    assert not rx.search(swap.program_name("/usr/bin/my-llama-server-helper") + " ")
    assert swap.split_command('"/a b/llama-server" --port 5 -m "/m n/x.gguf"') == ["/a b/llama-server", "--port", "5", "-m", "/m n/x.gguf"]
    monkeypatch.setattr(os, "name", "nt")
    assert swap.split_command('"C:\\Users\\A B\\llama-server.exe" -m "C:\\m\\x.gguf" --port 5') == \
        ["C:\\Users\\A B\\llama-server.exe", "-m", "C:\\m\\x.gguf", "--port", "5"]
    assert swap.mem_available_mib() > 0


def test_no_model_loads_while_training_and_trained_models_join_on_reload(tmp_path, monkeypatch):
    sw, c = make(tmp_path, {"chat": {}}, monkeypatch, training=["4242 /data/train/runs/x"])
    with c:
        r = ask(c, "chat")
        assert r.status_code == 409 and "training run" in r.text
        assert c.get("/running").json()["current"] is None
        monkeypatch.setattr(swap, "training_runs", lambda own: [])
        swap.trained_path(tmp_path / "llama-swap.yaml").write_text(yaml.safe_dump({"models": {"mine": {
            "cmd": f"{sys.executable} {FAKE} ${{PORT}} mine 0"}}}))
        assert c.post("/reload").status_code == 200
        assert [m["id"] for m in c.get("/v1/models").json()["data"]] == ["chat", "mine"]
        assert "hello from mine" in ask(c, "mine").text
