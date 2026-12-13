"""Routes for the setup wizard (/api/setup/...). The first run, before any access key exists, is answered
only on this computer; afterwards the routes sit behind the access key like the rest of /api."""
from __future__ import annotations

import asyncio
import ipaddress
import os
import platform
from pathlib import Path

import yaml
from fastapi import APIRouter, HTTPException, Request

from . import config as config_mod
from . import phone as phone_mod
from . import wizard as W

AGENTS = ("sandbox", "full", "off")


def setup(app, cfg, conductor) -> None:
    r = APIRouter(prefix="/api/setup")
    download = W.Download()

    def local_only(request: Request) -> None:
        if not cfg.first_run:
            return
        host = request.client.host if request.client else ""
        try:
            ok = ipaddress.ip_address(host).is_loopback
        except ValueError:
            ok = host in ("testclient", "localhost")
        if not ok:
            raise HTTPException(403, "The first setup can only be done on the computer Omega Lab runs on.")

    def models_dir() -> Path:
        return cfg.data / "models"

    def current() -> dict:
        h = W.hermes_state(cfg.hermes.home)
        agent = "off" if not cfg.hermes.enabled else {"docker": "sandbox", "local": "full"}.get(h["backend"] or "local", "")  # Hermes defaults to local
        return {"llm_url": cfg.llm.base_url, "chat_model": cfg.llm.chat_model, "hermes": cfg.hermes.enabled,
                "agent": agent, "trusted": h["trusted"], "first_run": cfg.first_run}

    @r.get("")
    async def info(request: Request):
        local_only(request)
        # The slow checks (PowerShell on Windows, `docker info`) run in threads so OMEGA keeps answering.
        m, docker, servers = await asyncio.gather(asyncio.to_thread(W.machine, cfg.data),
                                                  asyncio.to_thread(W.docker_state), W.find_servers())
        rec = dict(W.recommend(m["total_gib"]))
        rec["downloaded"] = (models_dir() / Path(rec["url"]).name).exists()
        return {"machine": m, "recommended": rec, "servers": servers, "docker": docker,
                "hermes": W.hermes_state(cfg.hermes.home), "llama_server": str(W.find_llama_server() or W.find_llama_server(cfg.data / "llama.cpp") or ""),
                "current": current(), "download": download.state}

    def update_config(**keys) -> None:
        doc = yaml.safe_load(cfg.source.read_text(encoding="utf-8")) or {} if cfg.source.exists() else {}
        doc.update(keys)
        W.write_omega_config(cfg.source, doc)
        config_mod.reload_into(cfg)

    def phone_info() -> dict:
        st = phone_mod.state()
        http_url = f"http://{st['ip']}:{cfg.port}/" if st["ip"] else ""
        return {**st, "serving": app.state.serve.url, "https": cfg.phone_https, "http_url": http_url,
                "on_tailnet": cfg.host == st["ip"] and bool(st["ip"]), "error": app.state.serve.error}

    @r.get("/phone")
    async def phone(request: Request):
        local_only(request)
        return phone_info()

    @r.post("/phone/serve")
    async def phone_serve(request: Request):
        """The person said yes: start the https address (and keep starting it with OMEGA)."""
        local_only(request)
        if cfg.first_run:
            raise HTTPException(409, "Save the setup first.")
        res = await app.state.serve.start(cfg.host, int(cfg.port))
        if res["ok"]:
            update_config(phone_https=True)
            res["qr"] = phone_mod.qr_svg(res["url"])
        return res

    @r.delete("/phone/serve")
    async def phone_stop(request: Request):
        local_only(request)
        await app.state.serve.stop()
        update_config(phone_https=False)
        return {"ok": True}

    @r.post("/phone/qr")
    async def phone_qr(request: Request, body: dict):
        local_only(request)
        url = str(body.get("url") or "")
        if not url.startswith(("http://", "https://")) or len(url) > 300:
            raise HTTPException(422, "not an address")
        return {"svg": phone_mod.qr_svg(url)}

    @r.get("/folders")
    async def folders(request: Request, path: str = ""):
        local_only(request)
        try:
            return W.folders(path)
        except (ValueError, OSError) as e:
            raise HTTPException(422, str(e))

    @r.post("/models")
    async def models_at(request: Request, body: dict):
        """The models an OpenAI-compatible address offers (the Advanced choice)."""
        local_only(request)
        url = str(body.get("url") or "").strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise HTTPException(422, "The address should start with http:// or https://")
        try:
            return {"url": url, "models": await W.list_models(url, str(body.get("api_key") or ""))}
        except Exception as e:
            raise HTTPException(502, f"No model list at {url}/models ({type(e).__name__}).")

    @r.get("/download")
    async def download_state(request: Request):
        local_only(request)
        return download.state

    @r.post("/download")
    async def download_start(request: Request, body: dict):
        """Starts a download the person said yes to: the recommended model, or the llama.cpp server."""
        local_only(request)
        what = body.get("what")
        try:
            if what == "model":
                m = W.recommend(W.memory()["total_gib"])
                download.start(m["url"], models_dir() / Path(m["url"]).name, m["sha256"], m["bytes"], m["name"])
            elif what == "llama":
                rel = await W.llama_release()
                if not rel:
                    raise HTTPException(422, f"No official llama.cpp build for {platform.system()} {platform.machine()}.")
                download.start(rel["url"], cfg.data / "llama.cpp" / rel["name"], rel["sha256"], rel["bytes"],
                               f"llama.cpp server {rel['tag']}", after=W.unpack_llama)
            else:
                raise HTTPException(422, "what must be model or llama")
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        return download.state

    @r.delete("/download")
    async def download_cancel(request: Request):
        local_only(request)
        download.cancel()
        return {"ok": True}

    @r.post("/apply")
    async def apply(request: Request, body: dict):
        """Writes config.yaml and Hermes's own settings for the choices made, after backing up both."""
        local_only(request)
        if conductor.active:
            raise HTTPException(409, "a plan is running; change the setup after it finishes")
        agent = body.get("agent")
        if agent not in AGENTS:
            raise HTTPException(422, "Pick how much the agent may touch.")
        trusted = [str(t) for t in body.get("trusted") or []]
        if agent == "full":
            if not trusted:
                raise HTTPException(422, "Pick at least one folder Hermes may write in.")
            bad = [t for t in trusted if not Path(t).expanduser().is_dir()]
            if bad:
                raise HTTPException(422, f"Not a folder: {bad[0]}")
        llm = body.get("llm") or {}
        source = llm.get("source")
        notes, backups, hermes_set = [], [], []

        if source == "download":
            m = W.recommend(W.memory()["total_gib"])
            gguf = models_dir() / Path(m["url"]).name
            server = W.find_llama_server() or W.find_llama_server(cfg.data / "llama.cpp")
            if not gguf.exists() or not server:
                raise HTTPException(422, "Download the model and the llama.cpp server first.")
            swap_yaml = cfg.data / "llama-swap.yaml"
            backups.append(W.backup(swap_yaml))
            W.swap_config(swap_yaml, server, gguf, m["ctx"], need_mib=int(m["bytes"] / 2**20) + 2048)
            url, key, chat, desc = "http://127.0.0.1:8080/v1", "", "chat", f"{m['name']} ({m['license']})"
            notes.append(f"The model server's settings are in {swap_yaml}.")
        elif source in ("server", "custom"):
            url, key, chat = str(llm.get("url") or "").rstrip("/"), str(llm.get("api_key") or ""), str(llm.get("chat_model") or "")
            if not url or not chat:
                raise HTTPException(422, "Pick the address and the model to chat with.")
            desc = "The chat model."
        else:
            raise HTTPException(422, "Pick where the models come from.")

        doc = {}
        if cfg.source.exists():
            doc = yaml.safe_load(cfg.source.read_text(encoding="utf-8")) or {}
            backups.append(W.backup(cfg.source))
        doc.setdefault("assistant_name", "OMEGA")
        doc["access_key"] = doc.get("access_key") or W.new_key()
        doc["llm"] = {**(doc.get("llm") or {}), "base_url": url, "api_key": key, "chat_model": chat}
        models = doc.get("models") or {}
        if chat not in models:
            models = {chat: desc, **{k: v for k, v in models.items() if source != "download"}}
        doc["models"] = models
        if source != "server" or "vision_models" not in doc:
            doc["vision_models"] = [v for v in doc.get("vision_models") or [] if v in models]

        hermes = {**(doc.get("hermes") or {})}
        h = W.hermes_state(cfg.hermes.home)
        if agent == "off" or not h["installed"]:
            hermes["enabled"] = False
            if agent != "off":
                notes.append("Hermes isn't installed, so Agent mode stays off. Install it, then run the setup again.")
        else:
            home = Path(h["home"])
            backups += [W.backup(home / "config.yaml"), W.backup(home / ".env")]
            changes = W.hermes_changes(agent, trusted, home)
            env = W.read_env(home / ".env")
            if env.get("API_SERVER_ENABLED", "").lower() != "true":
                changes.append(("API_SERVER_ENABLED", "true"))
            if not env.get("API_SERVER_KEY"):
                changes.append(("API_SERVER_KEY", W.new_key()))
            if not await W.hermes_get(home, "model.base_url"):
                # Hermes has no model yet: give it OMEGA's, so Agent mode can answer at all.
                changes += [("model.provider", "custom"), ("model.base_url", url), ("model.default", chat)]
            try:
                for k, v in changes:
                    await W.hermes_set(home, k, v)
            except Exception as e:
                raise HTTPException(500, f"{e}. Your earlier Hermes settings are in the backups: "
                                         + ", ".join(b for b in backups if b))
            hermes_set = [(k, "(new key)" if k == "API_SERVER_KEY" else v) for k, v in changes]
            env = W.read_env(home / ".env")
            timeout = await W.hermes_get(home, "approvals.timeout")
            hermes.update(enabled=True, base_url=f"http://127.0.0.1:{env.get('API_SERVER_PORT') or 8642}/v1",
                          api_key=env.get("API_SERVER_KEY", ""), model=hermes.get("model") or "hermes-agent",
                          approval_timeout_s=int(timeout) if timeout.isdigit() else 300)
            if agent == "sandbox" and not W.docker_state()["running"]:
                notes.append("Hermes will run commands in Docker, which isn't running yet: start Docker before Agent mode.")
            notes.append("Restart Hermes's gateway so it reads its new settings.")
        doc["hermes"] = hermes
        phone = body.get("phone") or ""
        if phone == "http":
            ip = phone_mod.state()["ip"]
            if not ip:
                raise HTTPException(422, "Tailscale isn't signed in, so there's no tailnet address to listen on.")
            doc["host"] = ip
            notes.append(f"Restart Omega Lab so it listens on the tailnet: http://{ip}:{doc.get('port', cfg.port)}/")
        W.write_omega_config(cfg.source, doc)
        config_mod.reload_into(cfg)
        conductor.connect()
        return {"ok": True, "config": str(cfg.source), "hermes": hermes_set, "backups": [b for b in backups if b],
                "notes": notes, "access_key": doc["access_key"]}

    app.include_router(r)
