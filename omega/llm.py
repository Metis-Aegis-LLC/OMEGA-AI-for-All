"""A small client for any OpenAI-compatible chat API (llama-swap, llama-server, Hermes)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import AsyncIterator

import httpx


@dataclass
class Chunk:
    kind: str  # "text", "thinking", "event" (a non-standard SSE event, e.g. Hermes tool progress),
               # or "session" (Hermes's session id, from its reply header)
    text: str
    event: str = ""


class LLM:
    def __init__(self, base_url: str, api_key: str = "", timeout_s: float = 900.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = httpx.Timeout(connect=30.0, read=timeout_s, write=60.0, pool=30.0)

    def _headers(self, extra: dict | None = None) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        h.update(extra or {})
        return h

    async def stream(self, model: str, messages: list[dict], headers: dict | None = None,
                     **params) -> AsyncIterator[Chunk]:
        body = {"model": model, "messages": messages, "stream": True, **params}
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
            async with client.stream("POST", f"{self.base_url}/chat/completions",
                                     headers=self._headers(headers), json=body) as resp:
                if resp.status_code >= 400:
                    detail = (await resp.aread()).decode(errors="replace")[:500]
                    raise RuntimeError(f"{model}: HTTP {resp.status_code} {detail}")
                if resp.headers.get("X-Hermes-Session-Id"):
                    yield Chunk("session", resp.headers["X-Hermes-Session-Id"])
                event = ""
                async for line in resp.aiter_lines():
                    if not line:
                        event = ""
                        continue
                    if line.startswith("event:"):
                        event = line[6:].strip()
                        continue
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        obj = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if event and event not in ("message", "chat.completion.chunk"):
                        yield Chunk("event", data, event)
                        continue
                    if obj.get("object") and obj["object"] not in ("chat.completion.chunk",):
                        # Hermes sends tool progress as its own object type inside the stream.
                        yield Chunk("event", data, obj["object"])
                        continue
                    for choice in obj.get("choices") or []:
                        delta = choice.get("delta") or {}
                        think = delta.get("reasoning_content") or delta.get("reasoning")
                        if think:
                            yield Chunk("thinking", think)
                        if delta.get("content"):
                            yield Chunk("text", delta["content"])

    async def complete(self, model: str, messages: list[dict], headers: dict | None = None,
                       on_progress=None, **params) -> str:
        """The whole reply as text. on_progress(chunk) is called for every chunk."""
        parts: list[str] = []
        async for ch in self.stream(model, messages, headers=headers, **params):
            if ch.kind == "text":
                parts.append(ch.text)
            if on_progress:
                await on_progress(ch)
        return strip_think("".join(parts))

    async def image(self, model: str, prompt: str, size: str, timeout_s: float = 1800.0) -> bytes:
        """One picture from an OpenAI-style /images/generations endpoint, as PNG bytes."""
        import base64
        body = {"model": model, "prompt": prompt, "size": size, "n": 1, "output_format": "png"}
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=30.0, read=timeout_s, write=60.0, pool=30.0),
                                     trust_env=False) as client:
            r = await client.post(f"{self.base_url}/images/generations", headers=self._headers(), json=body)
        if r.status_code != 200:
            try:
                msg = r.json().get("error", {}).get("message") or r.text
            except ValueError:
                msg = r.text
            raise RuntimeError(f"HTTP {r.status_code}: {str(msg)[:300]}")
        data = r.json().get("data") or []
        if not data or not data[0].get("b64_json"):
            raise RuntimeError("the image server returned no picture")
        return base64.b64decode(data[0]["b64_json"])

    async def models(self) -> list[str]:
        async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), trust_env=False) as client:
            r = await client.get(f"{self.base_url}/models", headers=self._headers())
            r.raise_for_status()
            return [m.get("id", "") for m in r.json().get("data", [])]


def strip_think(text: str) -> str:
    """Drop a <think>…</think> block some models put inline in their content."""
    if "</think>" in text:
        text = text.split("</think>", 1)[1]
    return text.strip()


class Router:
    """The model client OMEGA uses: each model name goes to its own endpoint. Remote models (config remote_models) go
    to their node; everything else goes to the main server. With local models off, a name that is neither the chat model
    nor remote is refused before any request, so nothing on this node is ever asked to load it."""

    def __init__(self, main: LLM, remotes: dict[str, LLM] | None = None, allowed: set[str] | None = None):
        self.main, self.remotes, self.allowed = main, dict(remotes or {}), allowed
        self.base_url, self.api_key = main.base_url, main.api_key

    @classmethod
    def from_config(cls, cfg) -> "Router":
        main = LLM(cfg.llm.base_url, cfg.llm.api_key, cfg.llm.timeout_s)
        remotes = {n: LLM(r.base_url, r.api_key, r.timeout_s) for n, r in (cfg.remote_models or {}).items()}
        allowed = None if cfg.local_models else {cfg.llm.chat_model, *remotes}
        return cls(main, remotes, allowed)

    def pick(self, model: str) -> LLM:
        if model in self.remotes:
            return self.remotes[model]
        if self.allowed is not None and model not in self.allowed:
            raise RuntimeError(f"{model}: not served here (local models are off on this node, and it isn't a remote model)")
        return self.main

    def is_remote(self, model: str) -> bool:
        return model in self.remotes

    async def stream(self, model: str, messages: list[dict], headers: dict | None = None, **params):
        async for ch in self.pick(model).stream(model, messages, headers=headers, **params):
            yield ch

    async def complete(self, model: str, messages: list[dict], headers: dict | None = None, on_progress=None, **params):
        return await self.pick(model).complete(model, messages, headers=headers, on_progress=on_progress, **params)

    async def image(self, model: str, prompt: str, size: str, timeout_s: float = 1800.0) -> bytes:
        return await self.pick(model).image(model, prompt, size, timeout_s)

    async def models(self) -> list[str]:
        """The main server's model list, plus the remote names (not checked here)."""
        return [*(await self.main.models()), *[n for n in self.remotes]]
