"""Training jobs on disk: start the detached driver, read its status, cancel it, list runs.

Each job (an install or a training run) is a folder with job.json, status.json, run.log and what it made.
Only one job runs at a time: training needs the machine's memory. The driver runs in its own process group
(Windows: its own process group, no console) so it survives a page reload or an Omega restart, and so a cancel
can stop it and everything it started.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import psutil

RUNNING = ("starting", "installing", "fetching", "training", "comparing", "exporting", "checking", "finishing")
FINAL = ("done", "failed", "cancelled")


def slug(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return s[:40] or "run"


def new_id(name: str) -> str:
    return f"{time.strftime('%Y%m%d-%H%M%S')}-{slug(name)[:24]}-{secrets.token_hex(2)}"


SPAWN = ("import subprocess, sys\n"
         "p = subprocess.Popen(sys.argv[1:], stdout=sys.stderr, stderr=sys.stderr, stdin=subprocess.DEVNULL,"
         " close_fds=True, start_new_session=True)\nprint(p.pid)")


def spawn(args: list[str]) -> int:
    """The middle process: start args in a session of its own, print its pid, and exit (so the system adopts it)."""
    p = subprocess.Popen(args, stdout=sys.stderr, stderr=sys.stderr, stdin=subprocess.DEVNULL, close_fds=True,
                         start_new_session=True)
    print(p.pid, flush=True)
    return 0


def spawn_cmd() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--run", "train-spawn"]
    return [sys.executable, "-c", SPAWN]


def driver_cmd(run_dir: Path) -> list[str]:
    if getattr(sys, "frozen", False):  # the desktop app: the bundled program runs the driver itself
        return [sys.executable, "--run", "train-driver", "--omega-train-job", str(run_dir)]
    return [sys.executable, "-m", "omega.train.driver", "--omega-train-job", str(run_dir)]


class Jobs:
    def __init__(self, root: Path):
        self.root = root
        self.runs = root / "runs"
        self.installs = root / "installs"
        for d in (self.runs, self.installs):
            d.mkdir(parents=True, exist_ok=True)

    # ---- reading ---------------------------------------------------------------------------------------------

    def find(self, job_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9._-]+", job_id):
            raise KeyError(job_id)
        for base in (self.runs, self.installs):
            p = base / job_id
            if (p / "job.json").exists():
                return p
        raise KeyError(job_id)

    def status(self, d: Path) -> dict:
        try:
            st = json.loads((d / "status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st = {"state": "starting"}
        if st.get("state") in RUNNING and not self._alive(st.get("pid"), d):
            age = time.time() - st.get("updated", st.get("started", 0) or 0)
            if st.get("pid") or age > 30:
                # The driver is gone without saying so (killed, crashed, or the computer restarted).
                st.update(state="failed", stage_text="Failed", finished=time.time(),
                          error=_driver_error(d) or "The training process stopped without finishing (killed, or the computer restarted).",
                          resumable=any((d / "checkpoints").glob("checkpoint-*")))
                _write(d / "status.json", st)
        return st

    @staticmethod
    def _alive(pid, d: Path) -> bool:
        if not pid:
            return False
        try:
            p = psutil.Process(int(pid))
            return p.is_running() and p.status() != psutil.STATUS_ZOMBIE and str(d) in " ".join(p.cmdline())
        except (psutil.Error, ValueError):
            return False

    def job(self, d: Path) -> dict:
        return json.loads((d / "job.json").read_text(encoding="utf-8"))

    def summary(self, d: Path) -> dict:
        j, st = self.job(d), self.status(d)
        return {"id": d.name, "name": j.get("name") or j.get("install", ""), "kind": "install" if "install" in j else "run",
                "backend": j.get("backend") or j.get("install"), "model": j.get("model", ""), "method": j.get("method", ""),
                "state": st.get("state"), "stage_text": st.get("stage_text", ""), "error": st.get("error"),
                "started": st.get("started") or j.get("created"), "finished": st.get("finished"),
                "progress": st.get("progress") or {}, "verdict": st.get("verdict"), "outputs": st.get("outputs") or {},
                "resumable": st.get("resumable", False), "loaded_as": j.get("loaded_as", "")}

    def list(self) -> list[dict]:
        out = []
        for d in sorted(self.runs.iterdir(), reverse=True):
            if (d / "job.json").exists():
                try:
                    out.append(self.summary(d))
                except (OSError, ValueError):
                    continue
        return out

    def active(self) -> dict | None:
        for base in (self.installs, self.runs):
            for d in sorted(base.iterdir(), reverse=True):
                if (d / "job.json").exists() and self.status(d).get("state") in RUNNING:
                    return self.summary(d)
        return None

    def log_tail(self, d: Path, offset: int = 0, limit: int = 200_000) -> tuple[str, int]:
        p = d / "run.log"
        if not p.exists():
            return "", 0
        size = p.stat().st_size
        if offset > size:
            offset = 0
        if size - offset > limit:
            offset = size - limit
        with open(p, "rb") as f:
            f.seek(offset)
            data = f.read()
        return data.decode("utf-8", errors="replace"), offset + len(data)

    def points(self, d: Path) -> list[dict]:
        p = d / "progress.jsonl"
        if not p.exists():
            return []
        out = []
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    # ---- starting and stopping ----------------------------------------------------------------------------------

    def create(self, base: Path, job_id: str, job: dict) -> Path:
        d = base / job_id
        (d / "data").mkdir(parents=True, exist_ok=True)
        job["created"] = time.time()
        _write(d / "job.json", job)
        _write(d / "status.json", {"state": "starting", "started": time.time(), "updated": time.time()})
        return d

    def launch(self, d: Path) -> int:
        """Start the driver so it doesn't belong to Omega's process tree: on Linux and macOS through a short-lived
        middle process (the driver is then adopted by the system), on Windows as a detached process group. So
        stopping or restarting Omega leaves a run going; Quit in the app cancels it on purpose."""
        try:
            st = json.loads((d / "status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st = {}
        st.update(state="starting", pid=None, updated=time.time(), error=None)
        _write(d / "status.json", st)
        out = open(d / "driver.out", "ab")
        cmd = driver_cmd(d)
        if os.name == "nt":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS  # no console window either
            pid = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                   close_fds=True, creationflags=flags).pid
        else:
            mid = subprocess.run(spawn_cmd() + cmd, stdout=subprocess.PIPE, stderr=out, stdin=subprocess.DEVNULL, timeout=60)
            try:
                pid = int(mid.stdout.decode().strip().splitlines()[-1])
            except (ValueError, IndexError):
                raise RuntimeError("The training process didn't start; see driver.out in the run folder.")
        st.update(pid=pid, updated=time.time())
        cur = self.status_raw(d)
        if not cur.get("pid") or cur.get("state") == "starting":
            cur.update(pid=pid, updated=time.time())
            _write(d / "status.json", cur)
        return pid

    def status_raw(self, d: Path) -> dict:
        try:
            return json.loads((d / "status.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def cancel(self, d: Path, wait_s: float = 45) -> dict:
        """Stop the driver and everything it started. Leaves a clean "cancelled" state (with resumable set
        when a checkpoint exists) and no processes behind."""
        st = self.status(d)
        pid = st.get("pid")
        if st.get("state") not in RUNNING or not pid:
            return st
        try:
            proc = psutil.Process(int(pid))
            tree = proc.children(recursive=True) + [proc]
        except psutil.Error:
            tree = []
        if os.name == "nt":
            for p in tree:
                try:
                    p.terminate()
                except psutil.Error:
                    pass
        else:
            try:
                os.killpg(int(pid), signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
        gone, alive = psutil.wait_procs(tree, timeout=wait_s)
        for p in alive:  # anything that ignored the request
            try:
                p.kill()
            except psutil.Error:
                pass
        psutil.wait_procs(alive, timeout=10)
        st = json.loads((d / "status.json").read_text(encoding="utf-8"))
        if st.get("state") in RUNNING:
            st.update(state="cancelled", stage_text="Cancelled", finished=time.time(),
                      resumable=any((d / "checkpoints").glob("checkpoint-*")))
            _write(d / "status.json", st)
        return st

    def leftovers(self, d: Path) -> list[int]:
        """Processes still working for this job (for tests and the cancel check)."""
        out = []
        for p in psutil.process_iter(["pid", "cmdline"]):
            try:
                if str(d) in " ".join(p.info.get("cmdline") or []):
                    out.append(p.info["pid"])
            except psutil.Error:
                continue
        return out

    def delete(self, d: Path) -> None:
        if self.status(d).get("state") in RUNNING:
            raise RuntimeError("Cancel the run before deleting it.")
        shutil.rmtree(d)


def _driver_error(d: Path) -> str:
    try:
        text = (d / "driver.out").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    lines = [l for l in text.splitlines() if l.strip()]
    return lines[-1][:400] if lines else ""


def _write(p: Path, obj) -> None:
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, p)
