"""End-to-end check of the Training tab on whatever machine runs it: install a trainer, fine-tune a tiny model
on the example data, export GGUF, and require the verification to pass; then start a second run and cancel it
mid-training, and require that nothing it started is left running.

    python packaging/train_smoke.py [--backend llamafactory] [--data-dir DIR] [--reuse-backends DIR]

Uses the same API the Training tab uses. Downloads: the trainer (a few GB), SmolLM2-135M-Instruct (270 MB),
and the official llama.cpp build for this machine if no llama-server is on PATH."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from omega import config as config_mod  # noqa: E402
from omega import wizard as W  # noqa: E402

MODEL = "HuggingFaceTB/SmolLM2-135M-Instruct"


for stream in (sys.stdout, sys.stderr):   # Windows consoles default to cp1252, which has no "≈"
    if hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")


def say(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def get_llama(dest: Path) -> str:
    found = W.find_llama_server() or W.find_llama_server(dest)
    if found:
        return str(found)
    rel = asyncio.run(W.llama_release())
    if not rel:
        sys.exit("no official llama.cpp build for this machine")
    dest.mkdir(parents=True, exist_ok=True)
    archive = dest / rel["name"]
    say("downloading", rel["name"], f"({rel['bytes'] / 2**20:.0f} MB)")
    h = hashlib.sha256()
    with httpx.stream("GET", rel["url"], follow_redirects=True, timeout=120) as r, open(archive, "wb") as f:
        r.raise_for_status()
        for chunk in r.iter_bytes(1 << 20):
            h.update(chunk)
            f.write(chunk)
    if rel.get("sha256") and h.hexdigest() != rel["sha256"]:
        sys.exit("llama.cpp download doesn't match its checksum")
    W.unpack_llama(archive)
    found = W.find_llama_server(dest)
    if not found:
        sys.exit("llama-server not found after unpacking")
    if os.name != "nt":
        found.chmod(0o755)
    return str(found)


def wait(c: TestClient, job_id: str, until: set[str], limit_s: float, show_log: bool = True) -> dict:
    t0, off, last = time.time(), 0, ""
    while True:
        j = c.get(f"/api/train/jobs/{job_id}", params={"log_from": off}).json()
        off = j["log_offset"]
        if show_log and j.get("log"):
            for line in j["log"].splitlines():
                if line.startswith("== ") or "OMEGA_ERROR" in line or "Error" in line[:40]:
                    say("  |", line[:200])
        stage = f"{j['state']}: {j.get('stage_text', '')} {json.dumps(j.get('progress') or {})[:80]}"
        if stage != last:
            say(stage)
            last = stage
        if j["state"] in until:
            return j
        if time.time() - t0 > limit_s:
            sys.exit(f"timed out after {limit_s:.0f} s in state {j['state']}")
        time.sleep(3)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", default="llamafactory")
    ap.add_argument("--data-dir", default="")
    ap.add_argument("--reuse-backends", default="", help="an existing train/backends folder to link in (local runs)")
    ap.add_argument("--skip-cancel", action="store_true")
    a = ap.parse_args()

    data = Path(a.data_dir or tempfile.mkdtemp(prefix="omega-train-smoke-"))
    cfg = config_mod.Config()
    cfg.data_dir = str(data)
    cfg.llm.base_url = "http://127.0.0.1:9/v1"   # no model server: nothing to unload
    (data / "train").mkdir(parents=True, exist_ok=True)
    if a.reuse_backends:
        link = data / "train" / "backends"
        if not link.exists():
            link.symlink_to(Path(a.reuse_backends).expanduser().resolve(), target_is_directory=True)
    cfg.llama_server = get_llama(data / "llama.cpp")
    say("llama-server:", Path(cfg.llama_server).name)

    from omega.server import create_app
    with TestClient(create_app(cfg)) as c:
        o = c.get("/api/train").json()
        hw, rec = o["hardware"], o["recommend"]
        g = hw["gpus"][hw["primary"]] if hw["primary"] is not None else None
        say("machine:", hw["os"], hw["arch"], "|", hw["kind"], "|", g["name"] if g else "no GPU", "| memory for training ≈",
            o["memory_gib"], "GB")
        say("recommended:", rec["backend"], "-", rec["why"])
        say("cpus:", os.cpu_count(), "usable:", len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else "?")
        b = rec["backends"][a.backend]
        if not b["ok"]:
            sys.exit(f"{a.backend} can't run here: {b['why']}")
        if not b["method"]:
            sys.exit(f"the recommender finds no method that fits {o['memory_gib']} GB: {json.dumps(b['methods'])[:400]}")
        if not o["backends"][a.backend]["installed"]:
            r = c.post("/api/train/install", json={"backend": a.backend})
            assert r.status_code == 200, r.text
            j = wait(c, r.json()["id"], {"done", "failed", "cancelled"}, 3600)
            if j["state"] != "done":
                print(j.get("log", "")[-4000:])
                sys.exit(f"install {j['state']}: {j.get('error')}")
        chk = c.get("/api/train").json()["backends"][a.backend]
        say("installed:", chk["torch"], "|", json.dumps(chk.get("check"))[:200])

        method = b["method"] if b["method"] != "qlora" or hw["kind"] in ("nvidia", "amd") else "lora"
        body = {"backend": a.backend, "model": MODEL, "data": o["example_data"], "method": method, "epochs": 1,
                "max_seq_len": 256, "batch_size": 4, "grad_accum": 2, "learning_rate": 5e-4, "name": "smoke",
                "export": "gguf", "gguf_quant": "q8_0", "compare_rows": 4, "max_new_tokens": 48}
        r = c.post("/api/train/runs", json=body)
        assert r.status_code == 200, r.text
        rid = r.json()["id"]
        say("run", rid, "method", method)
        j = wait(c, rid, {"done", "failed", "cancelled"}, 5400)
        if j["state"] != "done":
            print(j.get("log", "")[-6000:])
            sys.exit(f"run {j['state']}: {j.get('error')}")
        v, m = j["verdict"], j["meta"]["measured"]
        say("held-out loss", round(v["base_loss"], 3), "->", round(v["trained_loss"], 3), "| gguf loaded:", v["gguf_loaded"],
            "| peak process", m["peak_process_memory_gib"], "GB, gpu", m["peak_gpu_memory_gib"], "GB")
        assert v["gguf_loaded"], "the GGUF didn't load in llama.cpp"
        assert v["trained_loss"] < v["base_loss"], "training didn't lower the held-out loss"
        for row in j["compare"]["rows"][:2]:
            say("  asked:", row["prompt"][-1]["content"][:60], "| trained:", row["trained"][:70])

        if not a.skip_cancel:
            r = c.post("/api/train/runs", json={**body, "name": "smoke cancel", "epochs": 20})
            assert r.status_code == 200, r.text
            cid = r.json()["id"]
            t0 = time.time()
            while True:
                j = c.get(f"/api/train/jobs/{cid}").json()
                if j["state"] == "training" and (j.get("progress") or {}).get("step"):
                    break
                if j["state"] in ("failed", "done") or time.time() - t0 > 1800:
                    sys.exit(f"the cancel run didn't reach training: {j['state']} {j.get('error')}")
                time.sleep(2)
            say("cancelling at step", j["progress"]["step"])
            r = c.post(f"/api/train/jobs/{cid}/cancel")
            assert r.status_code == 200, r.text
            j = c.get(f"/api/train/jobs/{cid}").json()
            assert j["state"] == "cancelled", j["state"]
            app_jobs = c.app.state.train_jobs
            time.sleep(2)
            left = app_jobs.leftovers(app_jobs.find(cid))
            assert not left, f"processes left after cancel: {left}"
            say("cancelled cleanly; resumable:", j.get("resumable"))
    say("training smoke test passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
