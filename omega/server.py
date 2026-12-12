"""OMEGA's web server: the UI, chat and search streams, plans and run events."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import config as config_mod
from . import prompts as P
from .conductor import Busy, Conductor
from .figures import FENCE, render
from .pyr import search as pyr_search

WEB = config_mod.ROOT / "web"


def create_app(cfg=None) -> FastAPI:
    cfg = cfg or config_mod.load()
    conductor = Conductor(cfg)
    figures_dir = cfg.data / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(app):
        conductor.resume_unfinished()
        yield

    app = FastAPI(title="OMEGA", lifespan=lifespan)
    app.state.cfg, app.state.conductor = cfg, conductor

    @app.middleware("http")
    async def key_check(request: Request, call_next):
        # Optional shared key for when the UI is reachable from other machines on the tailnet.
        if cfg.access_key and request.url.path.startswith("/api/"):
            given = request.headers.get("x-omega-key") or request.query_params.get("key", "")
            if not secrets.compare_digest(given, cfg.access_key):
                return JSONResponse({"detail": "access key required"}, status_code=401)
        return await call_next(request)

    app.mount("/static", StaticFiles(directory=WEB), name="static")

    @app.get("/")
    async def index():
        return FileResponse(WEB / "index.html")

    @app.get("/api/state")
    async def state():
        return {"assistant_name": cfg.assistant_name, "chat_model": cfg.llm.chat_model,
                "models": cfg.models, "hermes": cfg.hermes.enabled, "active_run": conductor.active,
                "verify": cfg.search.verify, "access_key": bool(cfg.access_key)}

    @app.get("/api/health")
    async def health():
        out = {"omega": "ok"}
        try:
            out["llama_swap_models"] = await conductor.llm.models()
        except Exception as e:
            out["llama_swap"] = f"unreachable: {e}"
        if cfg.hermes.enabled:
            try:
                await conductor.hermes.models()
                out["hermes"] = "ok"
            except Exception as e:
                out["hermes"] = f"unreachable: {e}"
        return out

    def sse(obj: dict) -> str:
        return f"data: {json.dumps(obj)}\n\n"

    # ---- chat and search -----------------------------------------------------------

    @app.post("/api/chat")
    async def chat(body: dict):
        if conductor.active:
            raise HTTPException(409, f"locked: run {conductor.active} is in progress")
        messages = [m for m in body.get("messages", []) if m.get("role") in ("user", "assistant")][-40:]
        mode = body.get("mode", "chat")

        async def gen():
            try:
                if mode == "search":
                    question = messages[-1]["content"]
                    queue: asyncio.Queue = asyncio.Queue()

                    async def progress(msg: str):
                        await queue.put({"type": "progress", "text": msg})

                    task = asyncio.create_task(pyr_search.search(
                        question, conductor.llm, cfg.llm.chat_model, cfg.search, cfg.data / "cache", progress))
                    while not task.done() or not queue.empty():
                        try:
                            yield sse(await asyncio.wait_for(queue.get(), 0.5))
                        except asyncio.TimeoutError:
                            yield ": keepalive\n\n"
                    yield sse({"type": "search", "result": task.result()})
                else:
                    system = {"role": "system", "content": P.chat_system(cfg.assistant_name, cfg.models)}
                    text = []
                    async for ch in conductor.llm.stream(cfg.llm.chat_model, [system] + messages):
                        if ch.kind in ("text", "thinking"):
                            if ch.kind == "text":
                                text.append(ch.text)
                            yield sse({"type": ch.kind, "text": ch.text})
                    full = "".join(text)
                    m = FENCE.search(full) if "```figure" in full else None
                    if m:
                        yield sse({"type": "progress", "text": "Drawing the figure"})
                        name = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}.png"
                        res = await render(m.group(1), figures_dir / name, cfg.figures.timeout_s, cfg.figures.memory_mb)
                        if res.ok:
                            yield sse({"type": "figure", "url": f"/api/figures/{name}"})
                        else:
                            yield sse({"type": "figure_error", "text": res.error})
                yield sse({"type": "done"})
            except Exception as e:
                yield sse({"type": "error", "text": str(e)})

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.get("/api/figures/{name}")
    async def figure(name: str):
        p = (figures_dir / name).resolve()
        if p.parent != figures_dir.resolve() or not p.exists():
            raise HTTPException(404)
        return FileResponse(p)

    # ---- plans and runs ------------------------------------------------------------

    @app.post("/api/plan")
    async def plan(body: dict):
        try:
            return await conductor.make_plan(body.get("messages", []))
        except Busy as b:
            raise HTTPException(409, f"locked: run {b} is in progress")
        except Exception as e:
            raise HTTPException(422, f"couldn't make a plan: {e}")

    @app.get("/api/runs")
    async def runs():
        return conductor.list_runs()

    @app.get("/api/runs/{run_id}")
    async def run(run_id: str):
        try:
            plan = conductor.load(run_id)
        except (FileNotFoundError, ValueError):
            raise HTTPException(404)
        for s in plan["steps"]:
            s["text"] = conductor.read_output(run_id, s)
            s["figure"] = f"/api/runs/{run_id}/files/out/{s['n']}.png" if s["type"] == "figure" and s["status"] == "done" else None
        plan["readout_text"] = (conductor.dir(run_id) / "out/readout.md").read_text() if plan.get("readout") else ""
        return plan

    @app.put("/api/runs/{run_id}")
    async def edit(run_id: str, body: dict):
        try:
            return conductor.update_plan(run_id, body)
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/runs/{run_id}/approve")
    async def approve(run_id: str):
        try:
            return conductor.approve(run_id)
        except Busy as b:
            raise HTTPException(409, f"locked: run {b} is in progress")
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/runs/{run_id}/cancel")
    async def cancel(run_id: str):
        conductor.cancel(run_id)
        return {"ok": True}

    @app.get("/api/runs/{run_id}/files/{path:path}")
    async def run_file(run_id: str, path: str):
        base = conductor.dir(run_id)
        p = (base / path).resolve()
        if base not in p.parents or not p.exists():
            raise HTTPException(404)
        return FileResponse(p)

    @app.get("/api/runs/{run_id}/events")
    async def events(run_id: str, request: Request):
        """Tails run.log and reports status changes until the run ends."""
        base = conductor.dir(run_id)

        async def gen():
            pos, last = 0, None
            while True:
                if await request.is_disconnected():
                    break
                log = base / "run.log"
                if log.exists():
                    with open(log) as f:
                        f.seek(pos)
                        chunk = f.read()
                        pos = f.tell()
                    for line in chunk.splitlines():
                        yield sse({"type": "log", "line": line})
                try:
                    plan = json.loads((base / "plan.json").read_text())
                except (FileNotFoundError, json.JSONDecodeError):
                    plan = None
                if plan:
                    snap = (plan["status"], tuple(s["status"] for s in plan["steps"]))
                    if snap != last:
                        last = snap
                        done = sum(s["status"] == "done" for s in plan["steps"])
                        yield sse({"type": "status", "status": plan["status"], "done": done,
                                   "total": len(plan["steps"]), "steps": [s["status"] for s in plan["steps"]]})
                    if plan["status"] in ("done", "failed", "cancelled") and conductor.active != run_id:
                        yield sse({"type": "end", "status": plan["status"]})
                        break
                await asyncio.sleep(0.5)

        return StreamingResponse(gen(), media_type="text/event-stream")

    return app


class RedactKey(logging.Filter):
    """Keeps the access key out of the access log: image and event URLs carry it as ?key=."""
    PATTERN = re.compile(r"([?&]key=)[^&\s\"]+")

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.args = tuple(self.PATTERN.sub(r"\1***", a) if isinstance(a, str) else a for a in record.args)
        return True


def main():
    import uvicorn
    cfg = config_mod.load()
    logging.getLogger("uvicorn.access").addFilter(RedactKey())
    uvicorn.run(create_app(cfg), host=cfg.host, port=int(cfg.port))


if __name__ == "__main__":
    main()
