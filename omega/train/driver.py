"""One training job, start to finish, as a process of its own (detached from Omega, so reloading the page or
restarting Omega doesn't stop it; the page reattaches by reading the run folder).

  python -m omega.train.driver --omega-train-job RUN_DIR      (a training run)
  python -m omega.train.driver --omega-train-job RUN_DIR      (an install: RUN_DIR/job.json has "install")

Stages of a run, each written to status.json as it happens:
  training   the backend trains (its own Python), progress parsed from its output
  comparing  base vs trained on the held-out rows (answers side by side, held-out loss)
  exporting  LoRA adapter / merged 16-bit weights / GGUF (llama.cpp's own converter)
  checking   the GGUF loads in llama-server and answers the held-out prompts
  done       meta.json has everything needed to reproduce the run

A run isn't "done" unless every check passed; otherwise it ends "failed" with the reason, and whatever was
already made stays in the folder. Cancel stops the whole process group; checkpoints allow a resume.
The --omega-train-job marker lets omega-swap see a training run and refuse to load a model next to it.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

import httpx
import psutil

from . import adapters as A
from . import env as E

LLAMA_TAGS = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"
TAG_RE = r"b\d+|v\d+\.\d+\.\d+"  # llama.cpp release tags: build numbers, and since late 2026 versions too
LLAMA_LATEST = "https://github.com/ggml-org/llama.cpp/releases/latest"  # redirects to .../tag/<tag>; no API limit


class Stop(Exception):
    pass


class Job:
    def __init__(self, run_dir: Path):
        self.dir = run_dir
        self.job = json.loads((run_dir / "job.json").read_text(encoding="utf-8"))
        self.log_f = open(run_dir / "run.log", "a", encoding="utf-8", buffering=1)
        self.status = self.read_status()
        self.child: subprocess.Popen | None = None
        self.peak = {"rss_gib": 0.0, "gpu_gib": 0.0, "min_available_gib": 1e9}
        self.gpu_base = None
        self._stop = threading.Event()

    # ---- bookkeeping --------------------------------------------------------------------------------------------

    def read_status(self) -> dict:
        try:
            return json.loads((self.dir / "status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def set(self, **kw) -> None:
        self.status.update(kw, updated=time.time(), pid=os.getpid())
        tmp = self.dir / "status.json.tmp"
        tmp.write_text(json.dumps(self.status, indent=2), encoding="utf-8")
        os.replace(tmp, self.dir / "status.json")

    def log(self, line: str) -> None:
        self.log_f.write(line.rstrip("\n") + "\n")

    def stage(self, name: str, text: str) -> None:
        self.log(f"\n== {time.strftime('%H:%M:%S')} {text}")
        self.set(state=name, stage_text=text, progress={})

    # ---- memory watch ----------------------------------------------------------------------------------------------

    def gpu_used_gib(self) -> float | None:
        g = self.job.get("hardware", {}).get("gpus", [])
        if not g:
            return None
        if platform.system() == "Linux":
            total, found = 0, False
            for card in Path("/sys/class/drm").glob("card[0-9]"):
                dev = card / "device"
                if (dev / "vendor").exists() and (dev / "vendor").read_text().strip() == "0x1002":
                    for f in ("mem_info_vram_used", "mem_info_gtt_used"):
                        try:
                            total += int((dev / f).read_text())
                            found = True
                        except (OSError, ValueError):
                            pass
            if found:
                return total / 2**30
        if shutil.which("nvidia-smi"):
            try:
                out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                                     capture_output=True, text=True, timeout=5).stdout
                return sum(float(x) for x in out.split()) / 1024
            except (OSError, subprocess.SubprocessError, ValueError):
                pass
        return None

    def watch(self) -> None:
        me = psutil.Process()
        self.gpu_base = self.gpu_used_gib()
        while not self._stop.wait(2.0):
            try:
                rss = sum(p.memory_info().rss for p in [me] + me.children(recursive=True))
            except psutil.Error:
                continue
            self.peak["rss_gib"] = max(self.peak["rss_gib"], rss / 2**30)
            self.peak["min_available_gib"] = min(self.peak["min_available_gib"], psutil.virtual_memory().available / 2**30)
            g = self.gpu_used_gib()
            if g is not None and self.gpu_base is not None:
                self.peak["gpu_gib"] = max(self.peak["gpu_gib"], g - self.gpu_base)

    # ---- running a step -----------------------------------------------------------------------------------------

    def run_step(self, cmd: list[str], env: dict | None = None, parse=None, tail_file: Path | None = None,
                 cwd: Path | None = None) -> list[str]:
        """Run one command, its output into run.log; parse(line) turns lines into progress."""
        self.log("$ " + " ".join(cmd))
        kw = {}
        if os.name == "nt":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        # Trainers write caches into their working folder (Unsloth: unsloth_compiled_cache), so they run in the
        # run's own folder, never wherever Omega Lab was started (which may be read-only).
        self.child = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                      errors="replace", env={**os.environ, **(env or {})}, cwd=cwd or self.dir, **kw)
        stop_tail = threading.Event()
        if tail_file:
            threading.Thread(target=self._tail, args=(tail_file, parse, stop_tail), daemon=True).start()
        tail: list[str] = []
        for line in self.child.stdout:
            line = line.rstrip("\n")
            # Progress bars redraw with \r: keep only the last frame in the log.
            if "\r" in line:
                line = line.rsplit("\r", 1)[-1]
            self.log(line)
            tail = (tail + [line])[-25:]
            if parse:
                self.progress(parse(line))
            m = re.search(r"OMEGA_(MODEL|DONE|DATA|COMPARED|MERGED) ", line)
            if m:
                tag, body = "OMEGA_" + m.group(1), line[m.end():]
                try:
                    self.status.setdefault("facts", {})[tag[6:].lower()] = json.loads(body)
                except ValueError:
                    pass
        code = self.child.wait()
        stop_tail.set()
        self.child = None
        if code != 0:
            err = next((l.split("OMEGA_ERROR ", 1)[1].strip().strip('"') for l in reversed(tail) if "OMEGA_ERROR " in l), None)
            raise RuntimeError(err or explain(tail) or f"{Path(cmd[0]).name} stopped with exit code {code}")
        return tail

    def _tail(self, path: Path, parse, stop: threading.Event) -> None:
        pos = 0
        while not stop.wait(1.0):
            try:
                with open(path, encoding="utf-8") as f:
                    f.seek(pos)
                    for line in f:
                        self.progress(parse(line.strip()) if parse else None)
                    pos = f.tell()
            except OSError:
                pass

    def progress(self, p: dict | None) -> None:
        if not p:
            return
        cur = dict(self.status.get("progress") or {})
        cur.update({k: v for k, v in p.items() if v is not None})
        self.set(progress=cur)
        if p.get("loss") is not None:
            with open(self.dir / "progress.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"step": p.get("step"), "loss": p["loss"], "lr": p.get("lr"), "t": round(time.time())}) + "\n")


def explain(tail: list[str]) -> str:
    """The most telling line of a failure, in a person's words where it's a known one."""
    text = "\n".join(tail)
    known = [
        (r"OutOfMemoryError|out of memory|HIP out of memory|CUDA out of memory|MemoryError",
         "Ran out of memory. Try QLoRA, a smaller model, a shorter maximum length or a batch size of 1."),
        (r"No space left on device", "The disk is full."),
        (r"401 Client Error|Repository Not Found|gated repo|GatedRepoError",
         "Hugging Face refused the model: it may be private or gated (accept its license on huggingface.co and add a token)."),
        (r"ConnectionError|Max retries exceeded|Temporary failure in name resolution",
         "Couldn't reach Hugging Face to download the model. Check the internet connection, or pick a model folder."),
        (r"HSA_STATUS_ERROR|hipErrorNoBinaryForGpu|invalid device function",
         "The GPU driver refused the work (ROCm). The log has the details."),
    ]
    for rx, msg in known:
        if re.search(rx, text):
            return msg
    for line in reversed(tail):
        if re.match(r"^\w*(Error|Exception)\b", line.strip()) or "Error:" in line:
            return line.strip()[:400]
    return ""


# ---- the stages -------------------------------------------------------------------------------------------------

def hash_model(path: Path) -> dict:
    """SHA-256 of each weight file, and one hash over all of them, so a run names its exact base model."""
    files = sorted([p for p in path.rglob("*") if p.is_file() and p.suffix in (".safetensors", ".bin")
                    and "checkpoint" not in p.parts], key=lambda p: p.name)
    each, total = {}, hashlib.sha256()
    for p in files:
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for block in iter(lambda: f.read(1 << 22), b""):
                h.update(block)
        each[p.name] = h.hexdigest()
        total.update(h.hexdigest().encode())
    return {"files": each, "combined": total.hexdigest() if files else ""}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def llama_tag(server: str) -> str:
    """The llama.cpp release a llama-server binary was built from (bNNNN or vX.Y.Z), or ""."""
    try:
        p = subprocess.run([server, "--version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    return tag_from_version(p.stdout + p.stderr)


def tag_from_version(text: str) -> str:
    """llama-server --version output to a release tag. Builds made without llama.cpp's git history report a
    meaningless "version: 1": that gives "" and the latest release is used instead."""
    m = re.search(r"version:\s*v?(\d+\.\d+\.\d+)\b", text)
    if m:
        return f"v{m.group(1)}"
    m = re.search(r"version:\s*(\d+)\b", text)
    return f"b{m.group(1)}" if m and int(m.group(1)) >= 1000 else ""


def latest_llama_tag() -> str:
    """The latest llama.cpp release tag. GitHub's own release page redirect first (no rate limit), then the API
    (60 calls an hour without a token, so GITHUB_TOKEN is sent when it is set)."""
    try:
        r = httpx.head(LLAMA_LATEST, timeout=30, follow_redirects=False)
        m = re.search(r"/releases/tag/(%s)$" % TAG_RE, r.headers.get("location", ""))
        if m:
            return m.group(1)
    except httpx.HTTPError:
        pass
    token = os.environ.get("GITHUB_TOKEN", "")
    try:
        r = httpx.get(LLAMA_TAGS, timeout=30, follow_redirects=True,
                      headers={"Authorization": f"Bearer {token}"} if token else {})
        tag = r.json().get("tag_name", "") if r.status_code == 200 else ""
        return tag if re.fullmatch(TAG_RE, tag or "") else ""
    except (httpx.HTTPError, ValueError):
        return ""


def llama_src(tools: Path, server: str, log) -> Path:
    """llama.cpp's own GGUF converter (convert_hf_to_gguf.py with its gguf-py), from the release matching the
    llama-server that will run the model, else the latest release, else llama.cpp's main branch. Downloaded once."""
    tags = [t for t in (llama_tag(server) if server else "",) if t]
    tags += [t for t in (latest_llama_tag(),) if t and t not in tags]
    for tag in tags + ["master"]:   # the main branch last, if no release could be found or fetched
        dest = tools / f"llama.cpp-{tag}"
        if (dest / "convert_hf_to_gguf.py").exists():
            return dest
        kind = "heads" if tag == "master" else "tags"
        url = f"https://github.com/ggml-org/llama.cpp/archive/refs/{kind}/{tag}.tar.gz"
        try:
            log(f"Fetching llama.cpp {tag}'s converter ({url})")
            with httpx.stream("GET", url, timeout=httpx.Timeout(30, read=300), follow_redirects=True) as r:
                if r.status_code != 200:
                    log(f"  not available ({r.status_code})")
                    continue
                tmp = tools / f"llama.cpp-{tag}.tar.gz"
                tools.mkdir(parents=True, exist_ok=True)
                with open(tmp, "wb") as f:
                    for chunk in r.iter_bytes():
                        f.write(chunk)
            with tarfile.open(tmp) as t:
                members = [m for m in t.getmembers() if not m.issym() and not m.islnk() and ".." not in m.name
                           and not m.name.startswith("/")]
                t.extractall(tools / f"_x-{tag}", members=members, filter="data") if sys.version_info >= (3, 12) \
                    else t.extractall(tools / f"_x-{tag}", members=members)
            root = next((tools / f"_x-{tag}").iterdir())
            shutil.move(str(root), dest)
            shutil.rmtree(tools / f"_x-{tag}", ignore_errors=True)
            tmp.unlink(missing_ok=True)
            return dest
        except (httpx.HTTPError, OSError, tarfile.TarError) as e:
            log(f"  couldn't fetch it: {e}")
    raise RuntimeError("Couldn't fetch llama.cpp's GGUF converter. Check the internet connection and export again.")


def write_loss_svg(run_dir: Path) -> None:
    pts = []
    try:
        for line in (run_dir / "progress.jsonl").read_text(encoding="utf-8").splitlines():
            d = json.loads(line)
            if d.get("loss") is not None and d.get("step") is not None:
                pts.append((d["step"], d["loss"]))
    except (OSError, ValueError):
        return
    if len(pts) < 2:
        return
    W, H, P = 640, 260, 40
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    sx = lambda x: P + (x - x0) / max(x1 - x0, 1e-9) * (W - 2 * P)
    sy = lambda y: H - P - (y - y0) / max(y1 - y0, 1e-9) * (H - 2 * P)
    path = " ".join(f"{'M' if i == 0 else 'L'}{sx(x):.1f},{sy(y):.1f}" for i, (x, y) in enumerate(pts))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="sans-serif" font-size="11">'
           f'<rect width="{W}" height="{H}" fill="#fffaf3"/>'
           f'<line x1="{P}" y1="{H-P}" x2="{W-P}" y2="{H-P}" stroke="#bbb"/><line x1="{P}" y1="{P}" x2="{P}" y2="{H-P}" stroke="#bbb"/>'
           f'<path d="{path}" fill="none" stroke="#b5482a" stroke-width="2"/>'
           f'<text x="{P}" y="{P-10}" fill="#333">training loss</text>'
           f'<text x="{P-4}" y="{sy(y1)+4:.0f}" text-anchor="end" fill="#666">{y1:.2f}</text>'
           f'<text x="{P-4}" y="{sy(y0)+4:.0f}" text-anchor="end" fill="#666">{y0:.2f}</text>'
           f'<text x="{W-P}" y="{H-P+16}" text-anchor="end" fill="#666">step {x1}</text></svg>')
    (run_dir / "loss.svg").write_text(svg, encoding="utf-8")


def gguf_check(j: Job, gguf: Path, server: str, rows: list[dict]) -> dict:
    """Load the GGUF in llama-server, the same way chat will, and ask it the held-out prompts."""
    need = gguf.stat().st_size / 2**30 + 1.0
    have = psutil.virtual_memory().available / 2**30
    if have < need:
        raise RuntimeError(f"Not enough free memory to load the GGUF for its check ({have:.1f} GB free, about {need:.1f} GB needed).")
    port = free_port()
    cmd = [server, "-m", str(gguf), "--host", "127.0.0.1", "--port", str(port), "-c", "4096", "-ngl", "99",
           "--jinja", "--parallel", "1"]
    j.log("$ " + " ".join(cmd))
    log_f = open(j.dir / "gguf-check.log", "w", encoding="utf-8")
    proc = subprocess.Popen(cmd, stdout=log_f, stderr=subprocess.STDOUT)
    t0 = time.time()
    try:
        while True:
            if proc.poll() is not None:
                log_f.flush()
                tail = (j.dir / "gguf-check.log").read_text(encoding="utf-8", errors="replace").splitlines()[-8:]
                raise RuntimeError("llama-server couldn't load the GGUF: " + (" | ".join(tail)[-500:]))
            try:
                if httpx.get(f"http://127.0.0.1:{port}/health", timeout=3, trust_env=False).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.time() - t0 > 600:
                raise RuntimeError("llama-server didn't become ready within 10 minutes.")
            time.sleep(1)
        load_s = round(time.time() - t0, 1)
        answers = []
        for i, r in enumerate(rows):
            msgs = r["messages"] if "chosen" in r else r["messages"][:-1]
            res = httpx.post(f"http://127.0.0.1:{port}/v1/chat/completions", timeout=600, trust_env=False,
                             json={"messages": msgs, "temperature": 0, "max_tokens": j.job["max_new_tokens"],
                                   "chat_template_kwargs": {"enable_thinking": False}})
            res.raise_for_status()
            answers.append(res.json()["choices"][0]["message"].get("content") or "")
            j.progress({"phase": "checking the GGUF", "step": i + 1, "total": len(rows)})
        return {"loaded": True, "load_seconds": load_s, "answers": answers, "server": Path(server).name,
                "size_gib": round(gguf.stat().st_size / 2**30, 2)}
    finally:
        proc.terminate()
        try:
            proc.wait(30)
        except subprocess.TimeoutExpired:
            proc.kill()
        log_f.close()


def run_training(j: Job) -> None:
    job, d = j.job, j.dir
    ad = A.get(job["backend"], Path(job["train_root"]))
    if not ad.is_installed():
        raise RuntimeError(f"{ad.label} isn't installed yet.")
    info = ad.info()
    tools = Path(job["train_root"]) / "tools"
    heldout = [json.loads(l) for l in (d / "data" / "heldout.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    renv = ad.env(job)

    # 0. the base model, on this computer (a Hugging Face id is downloaded once, into its usual cache)
    if not job.get("model_path") or not Path(job["model_path"]).exists():
        j.stage("fetching", f"Getting the base model {job['model']}")
        j.run_step([str(ad.python), str(A.RUNNERS / "fetch.py"), job["model"]], env=renv)
        job["model_path"] = (j.status.get("facts", {}).get("model") or {}).get("path", "")
        if not job["model_path"]:
            raise RuntimeError("The base model couldn't be fetched.")
        (d / "job.json").write_text(json.dumps(job, indent=2, ensure_ascii=False), encoding="utf-8")

    # 1. train
    if not (job.get("skip_training") and ad.adapter_dir(d).exists()):
        j.stage("training", f"Training with {ad.label}")
        config = ad.build_config(job, d)
        tail = ad.progress_file(d)
        j.run_step(ad.command(config, d), env=renv, parse=ad.parse_progress, tail_file=tail)
    facts = j.status.get("facts", {})
    model_path = job["model_path"]
    revision = (facts.get("model") or {}).get("revision", "") or job.get("model_revision", "")
    adapter = ad.adapter_dir(d)
    full = job["method"] == "full"
    write_loss_svg(d)

    # 2. compare on held-out rows
    compare: dict = {}
    if heldout:
        j.stage("comparing", f"Comparing the base and trained models on {len(heldout)} held-out rows")
        cj = {"base": model_path, "heldout": str(d / "data" / "heldout.jsonl"), "out": str(d / "compare.json"),
              "tokenizer": str(adapter), "max_new_tokens": job["max_new_tokens"], "max_seq_len": job["max_seq_len"],
              "max_rows": job["compare_rows"], "max_loss_rows": 200, "bf16": bool((info.get("check") or {}).get("bf16")),
              "four_bit": job["method"] == "qlora"}
        if full:
            cj["trained"] = str(adapter)
        else:
            cj["adapter"] = str(adapter)
        (d / "compare-job.json").write_text(json.dumps(cj, indent=2), encoding="utf-8")
        j.run_step([str(ad.python), str(A.RUNNERS / "compare.py"), str(d / "compare-job.json")], env=renv,
                   parse=ad.parse_progress)
        compare = json.loads((d / "compare.json").read_text(encoding="utf-8"))
    else:
        j.log("No held-out rows (the data has fewer than 5 rows), so there is nothing to compare on.")

    # 3. export
    fmt = job["export"]
    outputs: dict = {"lora": str(adapter) if not full else ""}
    if fmt in ("merged", "gguf"):
        j.stage("exporting", "Merging the adapter into the base model" if not full else "Using the fully trained weights")
        merged = adapter if full else d / "merged"
        if not full and not (merged / "config.json").exists():
            j.run_step([str(ad.python), str(A.RUNNERS / "merge.py"), model_path, str(adapter), str(merged)], env=renv)
        outputs["merged"] = str(merged)
        if fmt == "gguf":
            j.stage("exporting", "Converting to GGUF with llama.cpp's converter")
            src = llama_src(tools, job.get("llama_server", ""), j.log)
            q = job["gguf_quant"]
            outtype = q if q in ("q8_0", "f16", "bf16") else "f16"
            gguf = d / f"{job['name_slug']}-{outtype}.gguf"
            j.run_step([str(ad.python), str(src / "convert_hf_to_gguf.py"), str(merged), "--outfile", str(gguf),
                        "--outtype", outtype], env=renv, cwd=src)
            if q not in ("q8_0", "f16", "bf16"):
                quant = Path(job.get("llama_server", "")).with_name("llama-quantize" + (".exe" if os.name == "nt" else ""))
                if not quant.exists():
                    raise RuntimeError(f"{q.upper()} needs llama.cpp's llama-quantize next to llama-server; export as Q8_0 instead.")
                final = d / f"{job['name_slug']}-{q}.gguf"
                j.run_step([str(quant), str(gguf), str(final), q.upper()])
                gguf.unlink()
                gguf = final
            outputs["gguf"] = str(gguf)
            if not job.get("keep_merged") and not full:
                shutil.rmtree(merged, ignore_errors=True)
                outputs["merged"] = ""

    # 4. the export loads, the same way chat will load it
    check: dict = {}
    if outputs.get("gguf"):
        server = job.get("llama_server", "")
        if not server or not Path(server).exists():
            raise RuntimeError("No llama-server was found to check the GGUF with. Set one up in Settings → Setup → Models.")
        j.stage("checking", "Loading the GGUF in llama.cpp and asking it the held-out prompts")
        check = gguf_check(j, Path(outputs["gguf"]), server, heldout[: job["compare_rows"]])
        (d / "gguf-check.json").write_text(json.dumps(check, indent=2, ensure_ascii=False), encoding="utf-8")
    for k, v in outputs.items():
        if v and not Path(v).exists():
            raise RuntimeError(f"The {k} export is missing: {v}")

    # 5. what it takes to reproduce the run
    j.stage("finishing", "Writing the run's record")
    meta = {"omega_version": job.get("omega_version"), "finished": time.strftime("%Y-%m-%d %H:%M:%S"),
            "backend": {"name": ad.name, "label": ad.label, "license": ad.license, "versions": info.get("versions", {}),
                        "torch_plan": info.get("torch_plan", {}).get("what")},
            "base_model": {"id": job["model"], "path_name": Path(model_path).name, "revision": revision,
                           "sha256": hash_model(Path(model_path)) if model_path and Path(model_path).is_dir() else {}},
            "data": {"file": Path(job["data_file"]).name, "sha256": job["data_sha256"], "format": job["data_format"],
                     "rows": job["rows"], "train_rows": job["train_rows"], "heldout_rows": job["heldout_rows"],
                     "heldout_fraction": job["heldout"], "split_seed": job["seed"]},
            "settings": {k: job[k] for k in ("kind", "method", "epochs", "learning_rate", "lora_rank", "lora_alpha",
                                             "batch_size", "grad_accum", "max_seq_len", "seed", "export", "gguf_quant")},
            "hardware": {k: job["hardware"].get(k) for k in ("os", "os_version", "arch", "cpu", "ram_gib", "kind")}
                        | {"gpu": (job["hardware"]["gpus"][job["hardware"]["primary"]]
                                   if job["hardware"].get("primary") is not None else None),
                           "device_check": info.get("check", {})},
            "measured": {"peak_process_memory_gib": round(j.peak["rss_gib"], 2),
                         "peak_gpu_memory_gib": round(j.peak["gpu_gib"], 2) if j.gpu_base is not None else None,
                         "lowest_free_memory_gib": round(j.peak["min_available_gib"], 2),
                         "training": j.status.get("facts", {}).get("done"), "tokens": j.status.get("facts", {}).get("data")},
            "verification": {"heldout_rows": len(heldout), "base_loss": compare.get("base_loss"),
                             "trained_loss": compare.get("trained_loss"), "gguf_loaded": check.get("loaded"),
                             "gguf_load_seconds": check.get("load_seconds")},
            "outputs": {k: Path(v).name for k, v in outputs.items() if v},
            "config_file": next((p.name for p in d.glob("*-job.json") if p.name.startswith(ad.name)), None)
                           or next((p.name for p in d.glob("llamafactory-train.yaml")), None)}
    (d / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    write_loss_svg(d)
    j.set(state="done", stage_text="Done", outputs=outputs, finished=time.time(), progress={},
          verdict={"base_loss": compare.get("base_loss"), "trained_loss": compare.get("trained_loss"),
                   "gguf_loaded": check.get("loaded"), "heldout_rows": len(heldout)})


def run_install(j: Job) -> None:
    job = j.job
    ad = A.get(job["install"], Path(job["train_root"]))
    j.stage("installing", f"Installing {ad.label}")
    state = ad.install(job["hardware"], j.log)
    j.set(state="done", stage_text=f"{ad.label} is installed", finished=time.time(), check=state.get("check"))


def main(argv: list[str]) -> int:
    if "--omega-train-job" not in argv:
        print(__doc__)
        return 2
    run_dir = Path(argv[argv.index("--omega-train-job") + 1])
    j = Job(run_dir)

    def on_term(signum, frame):
        raise Stop()
    signal.signal(signal.SIGTERM, on_term)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, on_term)
    threading.Thread(target=j.watch, daemon=True).start()
    j.set(state="starting", started=j.status.get("started") or time.time(), error=None)
    try:
        (run_install if "install" in j.job else run_training)(j)
        return 0
    except Stop:
        if j.child and j.child.poll() is None:
            j.child.terminate()
        j.log(f"\n== {time.strftime('%H:%M:%S')} Cancelled")
        j.set(state="cancelled", stage_text="Cancelled", finished=time.time(),
              resumable=any((run_dir / "checkpoints").glob("checkpoint-*")))
        return 1
    except Exception as e:  # every failure ends as a readable status, never a silent stop
        msg = str(e) or type(e).__name__
        j.log(f"\n== {time.strftime('%H:%M:%S')} Failed: {msg}")
        j.set(state="failed", stage_text="Failed", error=msg, finished=time.time(),
              resumable=any((run_dir / "checkpoints").glob("checkpoint-*")))
        return 1
    finally:
        j._stop.set()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
