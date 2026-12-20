"""External participants: minds with their own memory and rules that OMEGA talks to, but doesn't run.

A participant is an HTTP endpoint (config `participants`). OMEGA sends one message per turn and shows the reply:
  POST <url>/turn   {"conversation": id, "text": …}
      headers  Authorization: Bearer <key>      X-Speaker-Token: <speaker_token>
  <- {"reply": …, "closed": bool, "notices": [plain lines], "turn": n}
  GET  <url>/info  <- {"name": …}
The participant decides who is speaking from the signed speaker token, never from the text. When it answers
`closed: true`, OMEGA closes that conversation for good: later messages to it are refused here, before any request.
OMEGA has no way to load, unload, pause, resume or train a participant: there is no such call.
OMEGA's own chat history is never sent; a participant keeps its own memory."""
from __future__ import annotations

import json
import re
import secrets
import time
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException

_ID = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_TEXT = 8000


class Closed(Exception):
    pass


class Conversations:
    """Each participant conversation's turns and closed state, one JSON file each, under the data folder."""

    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def path(self, name: str, cid: str) -> Path:
        if not _ID.match(cid) or not _NAME.match(re.sub(r"[^A-Za-z0-9_-]", "_", name)):
            raise ValueError("bad conversation id")
        return self.root / f"{re.sub(r'[^A-Za-z0-9_-]', '_', name)}--{cid}.json"

    def load(self, name: str, cid: str) -> dict:
        p = self.path(name, cid)
        if p.exists():
            return json.loads(p.read_text(encoding="utf-8"))
        return {"participant": name, "id": cid, "created": time.time(), "closed": False, "turns": []}

    def save(self, doc: dict) -> None:
        p = self.path(doc["participant"], doc["id"])
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        tmp.replace(p)

    def list(self, name: str) -> list[dict]:
        out = []
        for p in sorted(self.root.glob(f"{re.sub(r'[^A-Za-z0-9_-]', '_', name)}--*.json")):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if d.get("participant") != name:  # "foo--*" also matches files of a participant named "foo--bar"
                continue
            out.append({"id": d["id"], "created": d.get("created"), "closed": d.get("closed", False),
                        "turns": len(d.get("turns", []))})
        return out


async def say(p, cid: str, text: str, client: httpx.AsyncClient | None = None) -> dict:
    """One turn to participant p (a config.Participant). -> {reply, closed, notices, turn}."""
    headers = {"Content-Type": "application/json"}
    if p.key:
        headers["Authorization"] = f"Bearer {p.key}"
    if p.speaker_token:
        headers["X-Speaker-Token"] = p.speaker_token
    own = client is None
    client = client or httpx.AsyncClient(timeout=httpx.Timeout(connect=15.0, read=p.timeout_s, write=30.0, pool=15.0),
                                         trust_env=False)
    try:
        r = await client.post(p.url.rstrip("/") + "/turn", headers=headers, json={"conversation": cid, "text": text})
    finally:
        if own:
            await client.aclose()
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code == 409 and body.get("closed"):
        raise Closed(body.get("reply") or "")
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code}: {str(body.get('error') or r.text)[:200]}")
    return {"reply": str(body.get("reply") or ""), "closed": bool(body.get("closed")),
            "notices": [str(x)[:500] for x in (body.get("notices") or [])][:10], "turn": body.get("turn")}


def setup(app, cfg) -> Conversations:
    r = APIRouter(prefix="/api/participants")
    convs = Conversations(cfg.data / "participants")
    app.state.participant_convs = convs

    def get(name: str):
        p = cfg.participants.get(name)
        if p is None:
            raise HTTPException(404, f"{name} is not one of OMEGA's participants")
        return p

    @r.get("")
    async def list_participants():
        return {"participants": [{"name": n, "description": p.description} for n, p in cfg.participants.items()]}

    @r.get("/{name}/info")
    async def info(name: str):
        p = get(name)
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(10.0), trust_env=False) as c:
                x = await c.get(p.url.rstrip("/") + "/info",
                                headers={"Authorization": f"Bearer {p.key}"} if p.key else {})
            x.raise_for_status()
            return {"ok": True, "info": x.json()}
        except Exception as e:
            return {"ok": False, "error": type(e).__name__}

    @r.get("/{name}/conversations")
    async def conversations(name: str):
        get(name)
        return {"conversations": convs.list(name)}

    @r.post("/{name}/conversations")
    async def new_conversation(name: str):
        get(name)
        doc = convs.load(name, secrets.token_hex(8))
        convs.save(doc)
        return {"id": doc["id"], "closed": False}

    @r.get("/{name}/conversations/{cid}")
    async def conversation(name: str, cid: str):
        get(name)
        try:
            return convs.load(name, cid)
        except ValueError:
            raise HTTPException(400, "bad conversation id")

    @r.post("/{name}/say")
    async def say_route(name: str, body: dict):
        p = get(name)
        cid, text = str(body.get("conversation") or ""), str(body.get("text") or "").strip()
        if not text:
            raise HTTPException(400, "nothing to say")
        try:
            doc = convs.load(name, cid)
        except ValueError:
            raise HTTPException(400, "bad conversation id")
        if doc.get("closed"):
            raise HTTPException(409, f"This conversation was closed by {name}. It can't be reopened.")
        text = text[:MAX_TEXT]
        doc["turns"].append({"role": "person", "text": text, "t": time.time()})
        try:
            out = await say(p, cid, text)
        except Closed as e:
            out = {"reply": str(e), "closed": True, "notices": [], "turn": None}
        except Exception as e:
            doc["turns"].append({"role": "error", "text": str(e)[:300], "t": time.time()})
            convs.save(doc)
            raise HTTPException(502, f"{name} didn't answer: {str(e)[:200]}")
        doc["turns"].append({"role": "participant", "text": out["reply"], "notices": out["notices"], "t": time.time()})
        if out["closed"]:
            doc["closed"], doc["closed_at"] = True, time.time()
        convs.save(doc)
        return {**out, "conversation": cid}

    app.include_router(r)
    return convs
