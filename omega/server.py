"""OMEGA's web server: the UI, chat and search streams, plans and run events."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
import httpx
import yaml

from . import api as api_mod
from . import config as config_mod
from . import prompts as P
from . import phone as phone_mod
from . import setup_api
from . import swap as swap_mod
from .train import api as train_api
from . import participants as participants_api
from .conductor import Busy, Conductor
from .figures import FENCE, render
from .pyr import search as pyr_search

WEB = config_mod.ROOT / "web"


def create_app(cfg=None) -> FastAPI:
    cfg = cfg or config_mod.load()
    conductor = Conductor(cfg)
    serve = phone_mod.Serve()
    figures_dir = cfg.data / "figures"
    figures_dir.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(app):
        conductor.resume_unfinished()
        tasks = [asyncio.create_task(job()) for job in getattr(app.state, "background", [])]
        if cfg.phone_https:
            res = await serve.start(cfg.host, int(cfg.port))
            print(f"Phone address: {res['url']}" if res["ok"] else f"NOTE: the phone address didn't start: {res['error']}",
                  flush=True)
        yield
        await serve.stop()
        for t in tasks:
            t.cancel()

    app = FastAPI(title="OMEGA", lifespan=lifespan)
    app.state.cfg, app.state.conductor, app.state.serve = cfg, conductor, serve

    @app.middleware("http")
    async def key_check(request: Request, call_next):
        # Optional shared key for when the UI is reachable from other machines on the tailnet.
        if cfg.access_key and request.url.path.startswith("/api/") and request.url.path not in PUBLIC:
            given = request.headers.get("x-omega-key") or request.query_params.get("key", "")
            if not secrets.compare_digest(given, cfg.access_key):
                return JSONResponse({"detail": "access key required"}, status_code=401)
        return await call_next(request)

    app.mount("/static", StaticFiles(directory=WEB), name="static")

    @app.get("/")
    async def index():
        return FileResponse(WEB / "index.html")

    @app.get("/sw.js")
    async def service_worker():
        return FileResponse(WEB / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    @app.get("/manifest.webmanifest")
    async def manifest():
        return FileResponse(WEB / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/api/state")
    async def state():
        return {"assistant_name": cfg.assistant_name, "chat_model": cfg.llm.chat_model,
                "models": all_models(), "hermes": cfg.hermes.enabled, "active_run": conductor.active,
                "verify": cfg.search.verify, "access_key": bool(cfg.access_key), "vision": cfg.vision_models, "hermes_vision": cfg.hermes.enabled and cfg.hermes.sees_pictures,
                "image_model": cfg.image_model, "image_size": cfg.image_size, "image_models": cfg.picture_models(),
                "version": "0.4", "launched": bool(os.environ.get("OMEGA_LAUNCHED")),
                "local_models": cfg.local_models, "training": cfg.training,
                "participants": {n: p.description for n, p in cfg.participants.items()}}

    @app.post("/api/quit")
    async def quit_app():
        """Quit, from Settings: only when the desktop launcher started OMEGA. The launcher sees OMEGA stop and
        stops the swapper (freeing the model's memory) and Hermes too. Nothing restarts."""
        if not os.environ.get("OMEGA_LAUNCHED"):
            raise HTTPException(409, "OMEGA wasn't opened as the app; stop it where it was started.")
        if conductor.active:
            raise HTTPException(409, "a plan is running; cancel it or wait, then quit")
        act = app.state.train_jobs.active() if app.state.train_jobs else None
        if act:  # quitting the app stops a training run too (its checkpoints allow a resume)
            await asyncio.to_thread(app.state.train_jobs.cancel, app.state.train_jobs.find(act["id"]))
        asyncio.get_running_loop().call_later(0.5, os._exit, 0)
        return {"ok": True}

    @app.get("/api/ping")
    async def ping(request: Request):
        """No key needed: tells the page whether OMEGA is up, whether it wants a key, and whether the given one fits."""
        given = request.headers.get("x-omega-key") or request.query_params.get("key", "")
        return {"omega": "ok", "key_required": bool(cfg.access_key), "setup": cfg.first_run,
                "key_ok": not cfg.access_key or (bool(given) and secrets.compare_digest(given, cfg.access_key))}

    def swap_root() -> str:
        return re.sub(r"/v1/?$", "", cfg.llm.base_url.rstrip("/"))

    async def swap_state() -> dict:
        """The swapper's model list, plus omega-swap's /running details when it has them."""
        out: dict = {"url": swap_root()}
        try:
            out["models"] = await conductor.llm.models()
            out["ok"] = True
        except Exception as e:
            out.update(ok=False, error=_short(e))
            return out
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(5.0), trust_env=False) as c:
                r = await c.get(f"{swap_root()}/running")
            run = r.json() if r.status_code == 200 else {}
        except Exception:
            run = {}
        if isinstance(run, dict) and "crashed" in run and "current" in run:
            out.update(kind="omega-swap", current=run.get("current"), alive=run.get("alive"),
                       busy=bool(run.get("inflight")), crashed=run.get("crashed") or [],
                       load_seconds=run.get("load_seconds") or {}, mem_available_mib=run.get("mem_available_mib"),
                       events=(run.get("events") or [])[-8:])
        else:
            out["kind"] = "other"
        return out

    @app.get("/api/system")
    async def system():
        """Every part OMEGA needs, checked now, for the settings page."""
        swap, hermes = await asyncio.gather(swap_state(), hermes_state())
        models = []
        for name, desc in cfg.models.items():
            m = {"name": name, "description": desc, "chat": name == cfg.llm.chat_model,
                 "listed": name in swap.get("models", []), "loaded": swap.get("current") == name,
                 "crashed": name in swap.get("crashed", []), "load_seconds": swap.get("load_seconds", {}).get(name)}
            models.append(m)
        s = cfg.search
        sources = [n for n, on in (("Wikipedia", s.wikipedia), ("Europe PMC", s.europe_pmc), ("arXiv", s.arxiv),
                                   ("SearXNG", bool(s.searxng_url)), ("Alexandria", bool(s.alexandria_url))) if on]
        return {"omega": {"ok": True, "assistant_name": cfg.assistant_name, "chat_model": cfg.llm.chat_model,
                          "active_run": conductor.active, "key_required": bool(cfg.access_key),
                          "local_models": cfg.local_models},
                "swapper": swap, "models": models, "hermes": hermes,
                "images": [{"name": n, "description": d, "default": n == cfg.image_model,
                            "listed": n in swap.get("models", []), "loaded": swap.get("current") == n,
                            "crashed": n in swap.get("crashed", []), "load_seconds": swap.get("load_seconds", {}).get(n)}
                           for n, d in cfg.picture_models().items()],
                "search": {"sources": sources, "verify": s.verify}, "checked": time.time()}

    async def hermes_state() -> dict:
        if not cfg.hermes.enabled:
            return {"enabled": False, "ok": None}
        try:
            await conductor.hermes.models()
            return {"enabled": True, "ok": True, "model": cfg.hermes.model}
        except Exception as e:
            return {"enabled": True, "ok": False, "error": _short(e)}

    def known_model(name: str):
        if name not in all_models():
            raise HTTPException(404, f"{name} is not one of OMEGA's models")

    async def _run_test_model(name: str):
        """Loads the model (through the swapper's own pre-flight) and asks for a one-word reply."""
        known_model(name)
        if conductor.active:
            raise HTTPException(409, "a plan is running; test the models after it finishes")
        t0 = time.monotonic()
        try:
            reply = await conductor.llm.complete(name, [{"role": "user", "content": "Reply with the single word OK."}],
                                                 max_tokens=800)
        except Exception as e:
            return {"ok": False, "seconds": round(time.monotonic() - t0, 1), "error": _short(e, 400)}
        return {"ok": bool(reply), "seconds": round(time.monotonic() - t0, 1), "reply": reply[:120]}

    async def _run_clear_crash(name: str):
        """A person pressed "Allow loading again": clear omega-swap's crash marker. Nothing is loaded here."""
        if not cfg.local_models:
            raise HTTPException(409, "local models are off on this node: OMEGA doesn't load or unload models here")
        if name not in cfg.picture_models():
            known_model(name)
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(10.0), trust_env=False) as c:
                r = await c.post(f"{swap_root()}/crashed/{name}/clear")
            r.raise_for_status()
        except Exception as e:
            raise HTTPException(502, f"the swapper didn't clear it: {_short(e)}")
        return {"ok": True}

    @app.post("/api/system/models/test")
    async def test_model_body(body: dict):
        return await _run_test_model(str(body.get("name") or ""))

    @app.post("/api/system/models/clear")
    async def clear_crash_body(body: dict):
        return await _run_clear_crash(str(body.get("name") or ""))

    @app.post("/api/system/models/{name:path}/test")
    async def test_model(name: str):
        return await _run_test_model(name)

    @app.post("/api/system/models/{name:path}/clear")
    async def clear_crash(name: str):
        return await _run_clear_crash(name)

    @app.post("/api/system/unload")
    async def unload_model():
        """A person pressed "Free the memory": ask omega-swap to unload whatever is loaded. Nothing restarts."""
        if not cfg.local_models:
            raise HTTPException(409, "local models are off on this node: OMEGA doesn't load or unload models here")
        if conductor.active:
            raise HTTPException(409, "a plan is running; unload after it finishes")
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(30.0), trust_env=False) as c:
                r = await c.post(f"{swap_root()}/unload")
            r.raise_for_status()
        except Exception as e:
            raise HTTPException(502, f"the swapper didn't unload: {_short(e)}")
        return {"ok": True}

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
        mode = body.get("mode", "chat")
        avail = all_models()
        model = body.get("model") if body.get("model") in avail else cfg.llm.chat_model
        sees = (mode == "chat" and model in cfg.vision_models) or (mode == "agent" and cfg.hermes.sees_pictures)
        messages = [build_message(m, sees) for m in body.get("messages", []) if m.get("role") in ("user", "assistant")][-40:]
        if mode == "search" and not messages:
            raise HTTPException(422, "Ask a question to search.")
        params = api_mod.thinking_params(cfg, model, body.get("thinking", "on"))
        system_extra = (body.get("system") or "").strip()[:8000]

        async def gen():
            try:
                if mode == "search":
                    question = plain_text(messages[-1]["content"])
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
                elif mode == "agent":
                    if not cfg.hermes.enabled:
                        raise RuntimeError("Hermes Agent is turned off in config.yaml")
                    text, t0, session, place = [], time.time(), "", f"chat-{secrets.token_hex(4)}"
                    try:
                        async for ch in conductor.hermes.stream(cfg.hermes.model, messages):
                            if ch.kind == "text":
                                text.append(ch.text)
                                yield sse({"type": "text", "text": ch.text})
                            elif ch.kind == "thinking":
                                yield sse({"type": "thinking", "text": ch.text})
                            elif ch.kind == "session":
                                session = ch.text
                            elif ch.kind == "event" and ch.event == "approval.request":
                                card = conductor.approvals.ask(ch.text, place)
                                if card:
                                    yield sse({"type": "approval", "card": card})
                            elif ch.kind == "event":
                                yield sse({"type": "tool", "text": tool_line(ch)})
                    finally:
                        conductor.approvals.close(place)
                    for refusal in await conductor.approvals.refusals(session, t0, place):
                        yield sse({"type": "refused", "text": refusal})
                else:
                    sys_text = P.chat_system(cfg.assistant_name, cfg.models)
                    if system_extra:
                        sys_text = system_extra + "\n\n---\n\n" + sys_text
                    system = {"role": "system", "content": sys_text}
                    text = []
                    async for ch in conductor.llm.stream(model, [system] + messages, **params):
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
                yield sse({"type": "done", "model": "hermes" if mode == "agent" else model})
            except Exception as e:
                yield sse({"type": "error", "text": _part_error(e, "Hermes Agent" if mode == "agent" else "the model swapper")})

        return StreamingResponse(gen(), media_type="text/event-stream")

    def trained_models() -> dict:
        """Models trained in the Training tab and loaded into the swapper, for Chat's model list."""
        if not cfg.local_models:
            return {}
        sc = cfg.swap_config_path()
        tf = swap_mod.trained_path(sc) if sc else None
        if not tf or not tf.exists():
            return {}
        try:
            doc = yaml.safe_load(tf.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            return {}
        return {n: "Trained here (Training tab)." for n in (doc.get("models") or {})}

    def all_models() -> dict:
        return {**cfg.models, **trained_models()}

    api_mod.setup(app, cfg, conductor, cfg.data, all_models=all_models)
    setup_api.setup(app, cfg, conductor)
    if cfg.training:
        train_api.setup(app, cfg, swap_root)
    else:
        app.state.train_jobs = None  # training is off on this node: no /api/train routes at all
    participants_api.setup(app, cfg)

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
            raise HTTPException(422, f"couldn't make a plan: {_part_error(e, 'the model swapper')}")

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
        plan["readout_text"] = (conductor.dir(run_id) / "out/readout.md").read_text(encoding="utf-8") if plan.get("readout") else ""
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
        try:
            base = conductor.dir(run_id).resolve()
        except ValueError:
            raise HTTPException(404)
        p = (base / path).resolve()
        if base not in p.parents or not p.exists():
            raise HTTPException(404)
        return FileResponse(p)

    @app.post("/api/approvals/{request_id}")
    async def approve(request_id: str, body: dict):
        """The person's answer to one of Hermes's questions, passed straight to Hermes."""
        try:
            return await conductor.approvals.answer(request_id, str(body.get("choice") or ""))
        except LookupError as e:
            raise HTTPException(410, str(e))
        except ValueError as e:
            raise HTTPException(422, str(e))
        except (RuntimeError, httpx.HTTPError) as e:
            raise HTTPException(502, _short(e))

    @app.get("/api/runs/{run_id}/events")
    async def events(run_id: str, request: Request):
        """Tails run.log and reports status changes until the run ends."""
        try:
            base = conductor.dir(run_id)
        except ValueError:
            raise HTTPException(404)
        if not base.exists():
            raise HTTPException(404)

        async def gen():
            pos, last, shown = 0, None, set()
            while True:
                if await request.is_disconnected():
                    break
                for card in conductor.approvals.for_place(run_id):
                    if card["id"] not in shown:
                        shown.add(card["id"])
                        yield sse({"type": "approval", "card": card})
                log = base / "run.log"
                if log.exists():
                    with open(log, encoding="utf-8") as f:
                        f.seek(pos)
                        chunk = f.read()
                        pos = f.tell()
                    for line in chunk.splitlines():
                        yield sse({"type": "log", "line": line})
                try:
                    plan = json.loads((base / "plan.json").read_text(encoding="utf-8"))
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


PUBLIC = {"/api/ping"}


def build_message(m: dict, sees: bool) -> dict:
    """A chat message for the model: attached files inlined as text, pictures as image parts when it can see."""
    text = str(m.get("content") or "")
    for f in (m.get("files") or [])[:8]:
        text += f"\n\n[Attached file: {str(f.get('name', 'file'))[:120]}]\n```\n{str(f.get('text', ''))[:60_000]}\n```"
    images = [u for u in (m.get("images") or []) if isinstance(u, str) and u.startswith("data:image/")][:4]
    if m.get("role") == "user" and images:
        if sees:
            return {"role": "user", "content": [{"type": "text", "text": text or "(picture)"}] +
                    [{"type": "image_url", "image_url": {"url": u}} for u in images]}
        text += f"\n\n({len(images)} picture{'s' if len(images) > 1 else ''} attached, but this model can't see pictures.)"
    return {"role": m["role"], "content": text}


def plain_text(content) -> str:
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if p.get("type") == "text")
    return str(content)


def tool_line(ch) -> str:
    """Hermes tool progress as one readable line."""
    try:
        d = json.loads(ch.text)
    except (ValueError, TypeError):
        return str(ch.text)[:200]
    tool = d.get("tool") or d.get("name") or ch.event
    preview = d.get("preview") or d.get("label") or d.get("status") or ""
    return f"{tool}: {preview}"[:200] if preview else str(tool)[:200]


def _short(e: Exception, n: int = 200) -> str:
    """A readable one-line reason: httpx timeouts have an empty message, so name the exception then."""
    msg = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
    if isinstance(e, httpx.ConnectError):
        msg = "not answering (connection refused)"
    return msg[:n]


def _part_error(e: Exception, part: str) -> str:
    """Names the part that didn't answer, so the page can say which one to start."""
    if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout)):
        return f"{part} is not answering (connection refused)"
    return _short(e, 500)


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
    tls = {}
    if cfg.tls_cert and cfg.tls_key:
        cert, key = os.path.expanduser(cfg.tls_cert), os.path.expanduser(cfg.tls_key)
        if os.path.isfile(cert) and os.path.isfile(key):
            tls = {"ssl_certfile": cert, "ssl_keyfile": key}
        else:
            print("NOTE: tls_cert/tls_key are set but the files are missing, so OMEGA serves plain http. "
                  "The microphone works only over https (see README).", flush=True)
    # OMEGA_PORT lets the desktop launcher (or a second copy for testing) pick another port.
    cfg.port = int(os.environ.get("OMEGA_PORT") or cfg.port)
    if cfg.first_run:
        print(f"No config.yaml yet: open http://127.0.0.1:{cfg.port}/ on this computer to run the setup.", flush=True)
    uvicorn.run(create_app(cfg), host="127.0.0.1" if cfg.first_run else cfg.host, port=int(cfg.port), **tls)


if __name__ == "__main__":
    main()
