"""Training tab (Gymnasion): hardware probe on recorded outputs, the recommender, data checks with line numbers,
the backends' config files, and a real detached job being cancelled without leaving processes behind."""
import json
import os
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from omega.train import adapters as A
from omega.train import data as D
from omega.train import hardware as H
from omega.train import jobs as J
from omega.train import recommend as R

GIB = 2**30


# ---- hardware: the four machines the handoff names ----------------------------------------------------------

def fake_amd_tree(root: Path, device: str, gfx_version: int, vram: int, gtt: int) -> Path:
    card = root / "sys/class/drm/card1/device"
    card.mkdir(parents=True)
    (card / "vendor").write_text("0x1002\n")
    (card / "device").write_text(f"0x{device}\n")
    (card / "mem_info_vram_total").write_text(str(vram))
    (card / "mem_info_gtt_total").write_text(str(gtt))
    cpu = root / "sys/class/kfd/kfd/topology/nodes/0"
    cpu.mkdir(parents=True)
    (cpu / "properties").write_text("cpu_cores_count 16\nsimd_count 0\ngfx_target_version 0\ndevice_id 0\n")
    gpu = root / "sys/class/kfd/kfd/topology/nodes/1"
    gpu.mkdir(parents=True)
    (gpu / "properties").write_text(f"cpu_cores_count 0\nsimd_count 80\ngfx_target_version {gfx_version}\ndevice_id {int(device, 16)}\n")
    return root


def machine(kind: str, gpus: list, ram: float) -> dict:
    primary = H.pick_primary(gpus)
    return {"os": "Linux", "os_version": "6.x", "arch": "x86_64", "cpu": "test", "cpus": 8, "ram_gib": ram,
            "ram_available_gib": ram - 2, "disk_free_gib": 500, "gpus": gpus,
            "primary": gpus.index(primary) if primary else None, "kind": kind,
            "stacks": {}, "notes": [], "manual": False}


def test_probe_780m(tmp_path):
    gpus = H.linux_amd(fake_amd_tree(tmp_path, "1900", 110003, 512 * 2**20, 24 * GIB))
    assert len(gpus) == 1
    g = gpus[0]
    assert (g["arch"], g["apu"], g["usable_gib"]) == ("gfx1103", True, 24.5)
    hw = machine("amd", gpus, 30.6)
    assert H.usable_memory_gib(hw) == 24.5
    rec = R.recommend(hw)
    assert rec["backend"] == "unsloth"
    assert "doesn't list it for Unsloth" in rec["backends"]["unsloth"]["why"]  # gfx1103: AMD builds torch, not listed


def test_probe_strix_halo(tmp_path):
    # Strix Halo with a 512 MiB carve-out and the GPU allowed to map 110 GiB of a 128 GiB machine.
    gpus = H.linux_amd(fake_amd_tree(tmp_path, "1586", 110501, 512 * 2**20, 110 * GIB))
    g = gpus[0]
    assert (g["arch"], g["apu"]) == ("gfx1151", True)
    assert g["name"].startswith("Radeon 8060S")
    hw = machine("amd", gpus, 125.0)
    assert H.usable_memory_gib(hw) == 110.5
    rec = R.recommend(hw)
    assert rec["backend"] == "unsloth" and "AMD lists gfx1151" in rec["backends"]["unsloth"]["why"]
    m = rec["backends"]["unsloth"]["methods"]
    assert m["qlora"]["max_b"] == 110 and m["lora"]["max_b"] == 32 and m["full"]["max_b"] == 4


def test_probe_nvidia():
    head = "| NVIDIA-SMI 580.95       Driver Version: 580.95       CUDA Version: 13.0     |"
    gpus = H.parse_nvidia_smi("NVIDIA GeForce RTX 4090, 24564, 580.95, 8.9\n", head)
    assert gpus == [{"vendor": "nvidia", "name": "NVIDIA GeForce RTX 4090", "arch": "sm_89", "vram_gib": 24.0, "shared_gib": 0.0,
                     "usable_gib": 24.0, "apu": False, "driver": "580.95", "cuda": "13.0"}]
    hw = machine("nvidia", gpus, 64)
    rec = R.recommend(hw)
    assert rec["backend"] == "unsloth" and rec["backends"]["unsloth"]["methods"]["qlora"]["max_b"] == 27
    from omega.train import env as E
    assert E.torch_plan(hw)["index"].endswith("/cu130")  # CUDA 13 driver: the build that knows new cards


def test_probe_cpu_only():
    hw = machine("cpu", [], 16)
    rec = R.recommend(hw)
    assert rec["backend"] == "llamafactory" and rec["cpu_only"]
    assert not rec["backends"]["unsloth"]["ok"]
    assert not rec["backends"]["llamafactory"]["methods"]["qlora"]["ok"]
    from omega.train import env as E
    assert E.torch_plan(hw)["device"] == "cpu"


def test_rocminfo_and_windows_parsing():
    text = """Agent 1\n  Name: AMD RYZEN AI MAX+ 395\n  Marketing Name: AMD RYZEN AI MAX+ 395 w/ Radeon 8060S\nAgent 2\n  Name: gfx1151\n  Uuid: GPU-XX\n  Marketing Name: AMD Radeon 8060S Graphics\n"""
    assert H.parse_rocminfo(text) == {"gfx1151": "AMD Radeon 8060S Graphics"}
    w = H.parse_windows([{"name": "AMD Radeon(TM) 8060S Graphics", "id": "pci\\ven_1002&dev_1586", "mem": 64 * GIB, "ver": "32.0"}])
    assert w[0]["arch"] == "gfx1151" and w[0]["apu"] and w[0]["usable_gib"] >= 64
    assert H.gfx_from_target_version(90010) == "gfx90a"


def test_amd_torch_plan_uses_amds_index():
    from omega.train import env as E
    hw = machine("amd", [{"vendor": "amd", "name": "x", "arch": "gfx1151", "vram_gib": 0.5, "shared_gib": 64,
                          "apu": True, "usable_gib": 64.5}], 96)
    plan = E.torch_plan(hw)
    assert plan["index"] == "https://repo.amd.com/rocm/whl-multi-arch/"
    assert plan["packages"][0] == "torch[device-gfx1151]==2.12.0+rocm7.14.0"


# ---- data ----------------------------------------------------------------------------------------------------

def test_data_formats_and_conversion(tmp_path):
    alp = tmp_path / "a.json"
    alp.write_text(json.dumps([{"instruction": "Say hi", "input": "", "output": "hi"},
                               {"instruction": "Add", "input": "2+2", "output": "4", "system": "be brief"}]), encoding="utf-8")
    info = D.inspect(alp)
    assert (info["format"], info["rows"], info["ok"], info["errors"]) == ("alpaca", 2, True, [])
    rows, _ = D.load(alp)
    assert rows[1]["messages"] == [{"role": "system", "content": "be brief"}, {"role": "user", "content": "Add\n\n2+2"},
                                   {"role": "assistant", "content": "4"}]
    out = D.convert(alp, "sharegpt", tmp_path / "conv")
    assert D.inspect(out)["format"] == "sharegpt"
    back = D.convert(out, "alpaca", tmp_path / "conv2")
    assert D.load(back)[0] == rows


def test_bad_data_gives_line_numbers_not_tracebacks(tmp_path):
    bad = tmp_path / "bad.jsonl"
    good = {"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}]}
    lines = [json.dumps(good), json.dumps(good),
             '{"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": ""}]}',
             json.dumps({"messages": [{"role": "robot", "content": "x"}, {"role": "assistant", "content": "y"}]}),
             json.dumps({"messages": [{"role": "assistant", "content": "a"}, {"role": "user", "content": "q"}]})]
    bad.write_text("\n".join(lines) + "\n", encoding="utf-8")
    info = D.inspect(bad)
    texts = [e["text"] for e in info["errors"]]
    assert texts == ["Line 3: the assistant's answer is empty.",
                     'Line 4: message 1 has role "robot"; use system, user or assistant.',
                     "Line 5: the last message must be the assistant's answer (that's what is learned)."]
    assert not info["ok"]
    broken = tmp_path / "broken.jsonl"
    broken.write_text(json.dumps(good) + "\n{\"messages\": [}\n", encoding="utf-8")
    assert D.inspect(broken)["errors"][0]["text"].startswith("Line 2, column 15: this line isn't valid JSON")
    # A broken line in the middle doesn't hide the problems after it.
    mixed = tmp_path / "mixed.jsonl"
    mixed.write_text("\n".join([json.dumps(good), '{"messages": [}', lines[2], json.dumps(good)]) + "\n", encoding="utf-8")
    info = D.inspect(mixed)
    assert [e["line"] for e in info["errors"]] == [2, 3] and info["rows"] == 4 and info["bad"] == 2
    arr = tmp_path / "arr.json"
    arr.write_text('[\n  {"instruction": "a", "output": "b"},\n  {"instruction": "c"}\n]\n', encoding="utf-8")
    assert D.inspect(arr)["errors"][0]["text"] == 'Line 3: "output" is missing or empty.'
    latin = tmp_path / "latin.jsonl"
    latin.write_bytes(json.dumps(good).encode() + b"\n" + "caf\xe9".encode("latin-1") + b"\n")
    assert D.inspect(latin)["errors"][0]["text"].startswith("Line 2: this isn't UTF-8 text")
    with pytest.raises(D.DataError):
        D.load(bad)


def test_split_is_repeatable_and_keeps_heldout_apart():
    rows = [{"messages": [{"role": "user", "content": str(i)}, {"role": "assistant", "content": str(i)}]} for i in range(50)]
    t1, h1 = D.split(rows, 0.1, 42)
    t2, h2 = D.split(rows, 0.1, 42)
    assert (t1, h1) == (t2, h2) and len(h1) == 5 and len(t1) == 45
    assert not {json.dumps(r) for r in h1} & {json.dumps(r) for r in t1}
    assert D.split(rows[:4], 0.1, 1)[1] == []  # too few to hold any back


def test_example_dataset_is_clean():
    ex = Path(__file__).resolve().parent.parent / "examples" / "training" / "unit-answers.jsonl"
    info = D.inspect(ex)
    assert info["ok"] and info["rows"] == 160 and info["format"] == "messages"


# ---- backends' config ------------------------------------------------------------------------------------------

def job_for(tmp_path, backend, **kw):
    d = tmp_path / "run"
    (d / "data").mkdir(parents=True)
    (d / "data" / "train.jsonl").write_text(json.dumps({"messages": [{"role": "user", "content": "q"},
                                                                      {"role": "assistant", "content": "a"}]}) + "\n")
    job = {"backend": backend, "kind": "sft", "method": "qlora", "model": "Qwen/Qwen3-1.7B", "model_path": "/m/qwen",
           "model_info": {"id": "Qwen/Qwen3-1.7B", "model_type": "qwen3"}, "epochs": 2, "learning_rate": 2e-4,
           "lora_rank": 16, "lora_alpha": 32, "batch_size": 2, "grad_accum": 4, "max_seq_len": 512, "seed": 7, "save_steps": 50}
    job.update(kw)
    return job, d


def test_llamafactory_config(tmp_path):
    job, d = job_for(tmp_path, "llamafactory")
    lf = A.get("llamafactory", tmp_path / "train")
    import yaml
    cfg = yaml.safe_load(lf.build_config(job, d).read_text())
    assert cfg["template"] == "qwen3" and cfg["enable_thinking"] is False
    assert cfg["quantization_bit"] == 4 and cfg["finetuning_type"] == "lora"
    assert cfg["model_name_or_path"] == "/m/qwen" and cfg["dataset"] == "omega_train"
    info = json.loads((d / "data" / "dataset_info.json").read_text())
    assert info["omega_train"]["formatting"] == "sharegpt" and info["omega_train"]["tags"]["role_tag"] == "role"
    job2, d2 = job_for(tmp_path / "x", "llamafactory", model_info={"id": "someone/unknown-model", "model_type": "zzz"})
    assert "template" not in yaml.safe_load(lf.build_config(job2, d2).read_text())  # the model's own template
    assert lf.parse_progress('{"current_steps": 3, "total_steps": 9, "loss": 1.5, "lr": 1e-4, "epoch": 0.3, "remaining_time": "0:00:42"}') == \
        {"step": 3, "total": 9, "loss": 1.5, "lr": 1e-4, "epoch": 0.3, "eta": 42.0}


def test_unsloth_config_and_progress(tmp_path):
    job, d = job_for(tmp_path, "unsloth")
    un = A.get("unsloth", tmp_path / "train")
    cfg = json.loads(un.build_config(job, d).read_text())
    assert cfg["model"] == "/m/qwen" and cfg["method"] == "qlora" and cfg["adapter_dir"].endswith("adapter")
    line = '  4%|▎         | 2/54 [00:16<05:52,  6.79s/it]OMEGA_PROGRESS {"step": 2, "total": 54, "loss": 1.98}'
    assert un.parse_progress(line) == {"step": 2, "total": 54, "loss": 1.98}
    assert un.packages({"device": "rocm"}) == ["unsloth[amd]", "bitsandbytes"]


def test_supports_says_why(tmp_path):
    hw = machine("cpu", [], 16)
    un = A.get("unsloth", tmp_path)
    ok, why = un.supports(hw, {"billions": 0.1}, "lora")
    assert not ok and "NVIDIA or AMD" in why
    lf = A.get("llamafactory", tmp_path)
    assert lf.supports(hw, {"billions": 0.1}, "lora")[0]
    ok, why = lf.supports(hw, {"billions": 30}, "lora")
    assert not ok and "≈" in why
    assert not lf.supports(hw, {"gguf_only": True}, "lora")[0]


# ---- a detached job, cancelled ------------------------------------------------------------------------------------

FAKE_DRIVER = r'''
import json, os, signal, subprocess, sys, time
d = sys.argv[-1]
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
def st(**kw):
    p = os.path.join(d, "status.json"); s = json.load(open(p)); s.update(kw, pid=os.getpid(), updated=time.time())
    json.dump(s, open(p + ".tmp", "w")); os.replace(p + ".tmp", p)
def stop(*a):
    child.terminate(); st(state="cancelled", stage_text="Cancelled"); sys.exit(1)
signal.signal(signal.SIGTERM, stop)
st(state="training", stage_text="Training")
while True:
    time.sleep(0.2)
'''


def test_cancel_leaves_no_processes(tmp_path, monkeypatch):
    script = tmp_path / "fake_driver.py"
    script.write_text(FAKE_DRIVER)
    monkeypatch.setattr(J, "driver_cmd", lambda d: [sys.executable, str(script), "--omega-train-job", str(d)])
    jobs = J.Jobs(tmp_path / "train")
    d = jobs.create(jobs.runs, J.new_id("cancel test"), {"name": "cancel test", "backend": "unsloth"})
    jobs.launch(d)
    for _ in range(100):
        if jobs.status(d).get("state") == "training" and len(jobs.leftovers(d)) >= 1:
            break
        time.sleep(0.1)
    assert jobs.status(d)["state"] == "training"
    assert jobs.active()["id"] == d.name
    st = jobs.cancel(d, wait_s=20)
    assert st["state"] == "cancelled"
    time.sleep(0.5)
    assert jobs.leftovers(d) == []
    assert jobs.active() is None


# ---- the routes -----------------------------------------------------------------------------------------------------

def test_train_routes(cfg, tmp_path):
    from omega.server import create_app
    app = create_app(cfg)
    with TestClient(app) as c:
        o = c.get("/api/train").json()
        assert o["hardware"]["os"] in ("Linux", "Windows", "macOS") and "recommend" in o
        assert o["example_data"].endswith("unit-answers.jsonl")
        bad = tmp_path / "bad.jsonl"
        bad.write_text('{"messages": [{"role": "user", "content": "q"}]}\n', encoding="utf-8")
        r = c.post("/api/train/data", json={"path": str(bad)}).json()
        assert r["errors"][0]["text"].startswith("Line 1:")
        mdir = tmp_path / "tiny-model"
        mdir.mkdir()
        (mdir / "config.json").write_text(json.dumps({"model_type": "llama", "torch_dtype": "bfloat16"}))
        (mdir / "model.safetensors").write_bytes(b"\0" * 2_000_000)
        m = c.post("/api/train/model", json={"path": str(mdir)}).json()
        assert m["model_type"] == "llama" and m["billions"] == 0.0 and "fits" in m
        (tmp_path / "only.gguf").write_bytes(b"GGUF")
        g = c.post("/api/train/model", json={"path": str(tmp_path / "only.gguf")}).json()
        assert g["gguf_only"] and g["warnings"]
        # Not installed: a clear refusal, nothing started.
        r = c.post("/api/train/runs", json={"backend": "llamafactory", "model": str(mdir), "data": o["example_data"]})
        assert r.status_code == 409 and "install it first" in r.json()["detail"]
        assert c.get("/api/train/runs").json() == []
        b = c.get("/api/train/browse", params={"path": str(tmp_path), "kind": "data"}).json()
        assert any(e["name"] == "bad.jsonl" for e in b["entries"]) and not any(e["name"] == "only.gguf" for e in b["entries"])


def test_small_models_need_less_overhead():
    # 1B and up: the handoff's rule unchanged; below that, the measured reality (135M LoRA peaked under 1 GB).
    assert R.need_gib(1.7, "qlora") == 4.2 and R.need_gib(8, "lora") == 21.0
    assert R.need_gib(0.135, "lora") == 1.6
    assert R.max_size(3.0, "lora") == 0.36    # an 8 GB Mac can still train a small model


def test_llamafactory_on_cpu_loads_in_float32(tmp_path, monkeypatch):
    lf = A.get("llamafactory", tmp_path)
    monkeypatch.setattr(lf, "info", lambda: {"torch_plan": {"device": "cpu"}})
    cmd = lf.command(tmp_path / "c.yaml", tmp_path)
    assert cmd[1].endswith("lf_cpu.py") and cmd[2].endswith("c.yaml")
    assert lf.env({})["OMP_NUM_THREADS"].isdigit()
    monkeypatch.setattr(lf, "info", lambda: {"torch_plan": {"device": "rocm", "gfx": "gfx1151"}})
    assert "llamafactory-cli" in lf.command(tmp_path / "c.yaml", tmp_path)[0]


def test_llama_tag_from_version():
    from omega.train.driver import tag_from_version
    assert tag_from_version("version: 13171 (5e1f2a3)\nbuilt with cc") == "b13171"
    assert tag_from_version("version: 1.1.1 (5e1f2a3)") == "v1.1.1"
    assert tag_from_version("version: v1.2.0-b13200") == "v1.2.0"
    assert tag_from_version("version: 1 (unknown)") == ""      # a build without git history: use the latest
    assert tag_from_version("") == ""


def test_converter_falls_back_to_main_branch(tmp_path, monkeypatch):
    from omega.train import driver as d
    asked = []

    class Resp:
        status_code = 404
        def __enter__(self): return self
        def __exit__(self, *a): return False

    monkeypatch.setattr(d, "latest_llama_tag", lambda: "")
    monkeypatch.setattr(d.httpx, "stream", lambda m, url, **k: asked.append(url) or Resp())
    with pytest.raises(RuntimeError):
        d.llama_src(tmp_path, "", lambda *_: None)
    assert asked == ["https://github.com/ggml-org/llama.cpp/archive/refs/heads/master.tar.gz"]
