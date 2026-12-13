"""omega-swap: a small stand-in for llama-swap that reads the same llama-swap.yaml.

It keeps one model loaded at a time and loads whichever model a request names, unloading the previous
one first. Image models work the same way: an OpenAI-style image server (such as stable-diffusion.cpp's
sd-server) answers /v1/images/generations. It adds three rules that matter on a small shared-memory node:

- Pre-flight before every load: no other inference server may be running, and MemAvailable must be at
  least the model's `minFreeMiB` (default 0 = no floor).
- A model that crashes stays down. If its process exits without being asked to, omega-swap writes a
  marker and refuses to load that model again until a person clears it (`POST /crashed/<name>/clear`
  or deleting the marker file). Nothing is ever restarted automatically.
- Nothing loads at start. The first request for a model loads it.
- A memory guard: while a model is loaded, MemAvailable is checked every second. If it drops below
  `memoryGuardMiB` (default 1536, 0 = off), the model is stopped cleanly and marked like a crash, so it
  stays down. On shared-memory GPUs a model's memory can grow after loading; without the guard the
  kernel's OOM killer picks a victim, which may be any program on the machine.

Run:  python -m omega.swap --config llama-swap.yaml --listen 127.0.0.1:8080

Models trained in Omega's Training tab are kept in a second file next to the config, <name>.trained.yaml
(same format), which omega-swap reads too; POST /reload re-reads both without unloading anything. While a
training run is going (a process started with --omega-train-job), no model is loaded next to it.

Supported llama-swap keys: healthCheckTimeout, models.<name>.cmd (with ${PORT}), .env, .checkEndpoint,
.aliases. Ignored: ttl, groups, hooks and the rest. Extra keys: models.<name>.minFreeMiB, and top-level
memoryGuardMiB and inferencePattern (a regex for other inference processes, see INFERENCE_PATTERN).
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shlex
import signal
import socket
import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import psutil
import yaml
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse

INFERENCE_PATTERN = r"(^|/)(llama-server|ollama|vllm|koboldcpp|sd-server|sd-cli)( |$)"
PROXIED = ("/v1/chat/completions", "/v1/completions", "/v1/embeddings", "/v1/images/generations")


def mem_available_mib() -> int:
    """Memory free for a new model: MemAvailable on Linux, the same figure psutil gives on Mac and Windows."""
    return psutil.virtual_memory().available // 2**20


def program_name(first_arg: str) -> str:
    """A command's program as a /-path without .exe, so one pattern fits Linux, Mac and Windows."""
    name = first_arg.replace("\\", "/")
    return name[:-4] if name.lower().endswith(".exe") else name


def other_inference(pattern: str, own_pids: set[int]) -> list[str]:
    """Command lines of running processes that match the pattern, except our own children."""
    rx = re.compile(pattern)
    found = []
    for proc in psutil.process_iter(["pid", "cmdline", "status"]):
        info = proc.info
        if info["pid"] in own_pids or info["pid"] == os.getpid():
            continue
        args = info.get("cmdline") or []
        if not args or info.get("status") == psutil.STATUS_ZOMBIE:
            continue
        if rx.search(program_name(args[0]) + " "):
            found.append(f"{info['pid']} {' '.join(args)[:160]}")
    return found


def training_runs(own_pids: set[int]) -> list[str]:
    """Omega training jobs that are running (their driver carries --omega-train-job)."""
    found = []
    for proc in psutil.process_iter(["pid", "cmdline"]):
        args = proc.info.get("cmdline") or []
        if proc.info["pid"] not in own_pids and "--omega-train-job" in args:
            found.append(f"{proc.info['pid']} {args[-1]}")
    return found


def trained_path(config_path: Path) -> Path:
    return config_path.with_name(config_path.stem + ".trained.yaml")


def split_command(cmd: str) -> list[str]:
    """A cmd string from llama-swap.yaml as arguments. Windows paths keep their backslashes."""
    if os.name != "nt":
        return shlex.split(cmd)
    return [a[1:-1] if len(a) > 1 and a[0] == a[-1] == '"' else a for a in shlex.split(cmd, posix=False)]


def stop_tree(proc: subprocess.Popen, kill: bool = False) -> None:
    """Stop a model server and anything it started."""
    if os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL if kill else signal.SIGTERM)
        except ProcessLookupError:
            pass
        return
    try:
        parent = psutil.Process(proc.pid)
        for p in parent.children(recursive=True) + [parent]:
            p.kill() if kill else p.terminate()
    except psutil.NoSuchProcess:
        pass


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class SwapError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status


class Swapper:
    def __init__(self, config_path: Path, state_dir: Path):
        self.config_path = config_path
        self.guard_interval = 1.0
        self.read_config()
        self.state = state_dir
        self.state.mkdir(parents=True, exist_ok=True)
        self.log_dir = self.state / "logs"
        self.log_dir.mkdir(exist_ok=True)
        self.current: str | None = None
        self.proc: subprocess.Popen | None = None
        self.port = 0
        self.stopping = False
        self.inflight = 0
        self.loaded_at = 0.0
        self.load_seconds: dict[str, float] = {}
        self.lock = asyncio.Lock()
        self.idle = asyncio.Event()
        self.idle.set()
        self.events: list[str] = []

    def read_config(self) -> None:
        """The config, plus the trained models file beside it (models trained in Omega)."""
        raw = yaml.safe_load(self.config_path.read_text(encoding="utf-8")) or {}
        self.health_timeout = float(raw.get("healthCheckTimeout", 120))
        self.pattern = raw.get("inferencePattern") or INFERENCE_PATTERN
        self.guard_mib = int(raw.get("memoryGuardMiB", 1536))
        models = dict(raw.get("models") or {})
        tp = trained_path(self.config_path)
        if tp.exists():
            extra = (yaml.safe_load(tp.read_text(encoding="utf-8")) or {}).get("models") or {}
            models.update({k: v for k, v in extra.items() if k not in models})
        self.models, self.aliases = {}, {}
        for name, m in models.items():
            self.models[name] = m
            for a in m.get("aliases") or []:
                self.aliases[a] = name

    # ---- bookkeeping -------------------------------------------------------------------

    def note(self, msg: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        print(f"[omega-swap] {line}", flush=True)
        self.events = (self.events + [line])[-200:]

    def resolve(self, name: str) -> str:
        name = self.aliases.get(name, name)
        if name not in self.models:
            raise SwapError(404, f"unknown model {name!r}; configured: {', '.join(self.models)}")
        return name

    def marker(self, name: str) -> Path:
        return self.state / f"crashed-{re.sub(r'[^A-Za-z0-9_.-]', '_', name)}"

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    # ---- load / unload -----------------------------------------------------------------

    async def ensure(self, name: str) -> int:
        """Makes `name` the loaded model and returns its port. Waits for in-flight requests first."""
        name = self.resolve(name)
        async with self.lock:
            if not (self.current == name and self.alive()):
                if self.current and self.current != name:
                    await self.idle.wait()
                    await self.unload(f"swapping to {name}")
                elif self.current == name:  # the watcher hasn't noticed yet
                    self._record_crash(name)
                await self._load(name)
            # Counted as in flight only once attached to the loaded model, so a waiting request
            # never blocks its own swap. The caller must call end().
            self.begin()
            return self.port

    async def unload(self, why: str = "asked") -> None:
        if not self.proc:
            self.current = None
            return
        name, proc = self.current, self.proc
        self.stopping = True
        self.note(f"unloading {name} ({why})")
        stop_tree(proc)
        for _ in range(600):
            if proc.poll() is not None:
                break
            await asyncio.sleep(0.1)
        else:
            self.note(f"{name} ignored the stop request for 60 s, killing it")
            stop_tree(proc, kill=True)
            proc.wait()
        self.proc, self.current, self.port = None, None, 0
        self.stopping = False
        self.note(f"unloaded {name}; MemAvailable {mem_available_mib()} MiB")

    async def _load(self, name: str) -> int:
        m = self.models[name]
        if self.marker(name).exists():
            raise SwapError(503, f"{name} crashed earlier and stays down until a person clears it "
                                 f"({self.marker(name)}): {self.marker(name).read_text(encoding="utf-8").strip()}")
        training = training_runs(set())
        if training:
            raise SwapError(409, "a training run is using the memory; models load again when it ends: " + "; ".join(training))
        others = other_inference(self.pattern, set())
        if others:
            raise SwapError(503, "pre-flight: another inference server is running, stop it first: " + "; ".join(others))
        need, have = int(m.get("minFreeMiB", 0)), mem_available_mib()
        if have < need:
            raise SwapError(503, f"pre-flight: only {have} MiB MemAvailable, {name} needs {need} MiB")
        self.port = free_port()
        cmd = str(m["cmd"]).replace("${PORT}", str(self.port))
        env = dict(os.environ, **{k: str(v) for k, v in (m.get("env") or {}).items()}) if isinstance(m.get("env"), dict) \
            else dict(os.environ, **dict(e.split("=", 1) for e in (m.get("env") or [])))
        log = open(self.log_dir / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', name)}.log", "ab")
        self.note(f"pre-flight ok ({have} MiB available); loading {name}")
        t0 = time.time()
        group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        self.proc = subprocess.Popen(split_command(cmd), stdout=log, stderr=subprocess.STDOUT, env=env, **group)
        self.current = name
        asyncio.get_running_loop().create_task(self._watch(name, self.proc))
        check = m.get("checkEndpoint", "/health")
        last = "no answer yet"
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            while time.time() - t0 < self.health_timeout:
                if self.proc is None or self.proc.poll() is not None:
                    raise SwapError(503, f"{name} exited while loading; see {log.name}. It will not be restarted.")
                if check == "none":
                    break
                try:
                    r = await client.get(f"http://127.0.0.1:{self.port}{check}")
                    if r.status_code == 200:
                        break
                    last = f"HTTP {r.status_code} from {check}"
                except httpx.HTTPError as e:
                    last = f"{type(e).__name__} {e}".strip()
                await asyncio.sleep(0.5)
            else:
                await self.unload("health check timed out")
                tail = Path(log.name).read_text(encoding="utf-8", errors="replace")[-600:].strip()
                raise SwapError(504, f"{name} did not become healthy in {self.health_timeout:.0f} s "
                                     f"(last check: {last[:200]})" + (f"; its log ends: {tail}" if tail else ""))
        self.loaded_at = time.time()
        self.load_seconds[name] = round(self.loaded_at - t0, 1)
        self.note(f"loaded {name} in {self.load_seconds[name]} s; MemAvailable {mem_available_mib()} MiB")
        if self.guard_mib > 0:
            asyncio.get_running_loop().create_task(self._guard(name, self.proc))
        return self.port

    async def _guard(self, name: str, proc: subprocess.Popen) -> None:
        """Stops the model before the kernel's OOM killer has to choose a victim."""
        while self.proc is proc and proc.poll() is None:
            have = mem_available_mib()
            if have < self.guard_mib:
                reason = (f"{time.strftime('%Y-%m-%d %H:%M:%S')} stopped by the memory guard: MemAvailable "
                          f"{have} MiB fell below {self.guard_mib} MiB")
                self.marker(name).write_text(reason + "\n", encoding="utf-8")
                self.note(f"{name}: {reason}. It stays down until a person clears {self.marker(name)}")
                async with self.lock:
                    if self.proc is proc:
                        await self.unload("memory guard")
                return
            await asyncio.sleep(self.guard_interval)

    async def _watch(self, name: str, proc: subprocess.Popen) -> None:
        while proc.poll() is None:
            await asyncio.sleep(0.5)
        if self.proc is proc and not self.stopping:
            self._record_crash(name, proc.returncode)

    def _record_crash(self, name: str, code=None) -> None:
        msg = f"{time.strftime('%Y-%m-%d %H:%M:%S')} exit code {code}"
        self.marker(name).write_text(msg + "\n", encoding="utf-8")
        self.note(f"{name} CRASHED ({msg}). It stays down until a person clears {self.marker(name)}")
        self.proc, self.current, self.port = None, None, 0

    # ---- proxy -------------------------------------------------------------------------

    def begin(self) -> None:
        self.inflight += 1
        self.idle.clear()

    def end(self) -> None:
        self.inflight -= 1
        if self.inflight <= 0:
            self.inflight = 0
            self.idle.set()


def create_app(sw: Swapper) -> FastAPI:
    upstream = httpx.AsyncClient(timeout=httpx.Timeout(connect=30, read=3600, write=60, pool=30), trust_env=False)

    @asynccontextmanager
    async def lifespan(app):
        yield
        async with sw.lock:
            await sw.unload("omega-swap is stopping")
        await upstream.aclose()

    app = FastAPI(title="omega-swap", lifespan=lifespan)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/v1/models")
    async def models():
        return {"object": "list", "data": [{"id": n, "object": "model", "owned_by": "omega-swap"} for n in sw.models]}

    @app.get("/running")
    async def running():
        return {"current": sw.current, "alive": sw.alive(), "inflight": sw.inflight,
                "mem_available_mib": mem_available_mib(), "load_seconds": sw.load_seconds,
                "crashed": sorted(p.name[8:] for p in sw.state.glob("crashed-*")), "events": sw.events[-30:]}

    @app.post("/unload")
    async def unload():
        async with sw.lock:
            await sw.idle.wait()
            await sw.unload("asked")
        return {"ok": True}

    @app.post("/reload")
    async def reload():
        """Re-read the config and the trained models file. The loaded model stays loaded."""
        async with sw.lock:
            try:
                sw.read_config()
            except (OSError, yaml.YAMLError) as e:
                raise HTTPException(422, f"couldn't read the config: {e}")
        sw.note(f"config re-read; models: {', '.join(sw.models)}")
        return {"ok": True, "models": list(sw.models)}

    @app.post("/crashed/{name}/clear")
    async def clear(name: str):
        p = sw.marker(sw.resolve(name))
        p.unlink(missing_ok=True)
        sw.note(f"crash marker for {name} cleared by request")
        return {"ok": True}

    async def proxy(request: Request, path: str):
        body = await request.body()
        try:
            name = json.loads(body or b"{}").get("model", "")
        except json.JSONDecodeError:
            raise HTTPException(400, "body is not JSON")
        try:
            port = await sw.ensure(name)
        except SwapError as e:
            return JSONResponse({"error": {"message": str(e), "type": "omega_swap"}}, status_code=e.status)
        try:
            req = upstream.build_request("POST", f"http://127.0.0.1:{port}{path}", content=body,
                                         headers={"Content-Type": "application/json"})
            resp = await upstream.send(req, stream=True)
        except Exception as e:
            sw.end()
            return JSONResponse({"error": {"message": f"{name}: {e!r}", "type": "omega_swap"}}, status_code=502)

        async def gen():
            try:
                async for chunk in resp.aiter_raw():
                    yield chunk
            finally:
                await resp.aclose()
                sw.end()

        return StreamingResponse(gen(), status_code=resp.status_code,
                                 media_type=resp.headers.get("content-type", "application/json"))

    def route(path: str):
        async def handler(request: Request):
            return await proxy(request, path)
        return handler

    for p in PROXIED:
        app.add_api_route(p, route(p), methods=["POST"])

    return app


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--config", default="llama-swap.yaml")
    ap.add_argument("--listen", default="127.0.0.1:8080")
    ap.add_argument("--state", default=os.path.expanduser("~/.local/state/omega-swap"))
    a = ap.parse_args()
    host, port = a.listen.rsplit(":", 1)
    import uvicorn
    sw = Swapper(Path(a.config), Path(a.state))
    sw.note(f"models: {', '.join(sw.models)}; listening on {a.listen}; nothing loaded until asked")
    uvicorn.run(create_app(sw), host=host, port=int(port), log_level="warning")


if __name__ == "__main__":
    main()
