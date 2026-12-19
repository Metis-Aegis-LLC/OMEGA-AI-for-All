"""A stand-in for llama-swap and Hermes: an OpenAI-compatible server with scripted replies.

It records which model each request asked for, so tests can check the swap order.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import threading
import time

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

CALLS: list[dict] = []
# What the fake answers on omega-swap's /running; None means it acts like a plain server without one.
RUNNING: dict | None = None
CLEARED: list[str] = []
# Hermes approval questions the fake asked, and the answers it got (run id -> the posted body).
ANSWERS: dict[str, dict] = {}

PLAN = {
    "title": "Pendulum check",
    "goal": "Explain the small-angle pendulum period and plot it.",
    "done_when": ["Formula stated", "Plot of period vs length exists"],
    "steps": [
        {"type": "model", "model": "coder", "title": "Derive", "prompt": "Derive T = 2*pi*sqrt(L/g).", "inputs": []},
        {"type": "figure", "model": "chat", "title": "Plot", "prompt": "Plot T vs L for L in 0.1..2 m.", "inputs": [1]},
        {"type": "hermes", "title": "Write file", "prompt": "Save the formula to notes.md", "inputs": [1]},
        {"type": "model", "model": "chat", "title": "Check", "prompt": "Check step 1.", "inputs": [1, 2]},
    ],
}

FIG = """Here it is.
```python
import numpy as np
L = np.linspace(0.1, 2, 50)
plt.plot(L, 2*np.pi*np.sqrt(L/9.81))
plt.xlabel("Length (m)"); plt.ylabel("Period (s)"); plt.title("Pendulum period")
plt.savefig("figure.png", dpi=80, bbox_inches="tight")
```
Period grows with the square root of length."""

LESSON = """## Your prior
No guess was given; this lesson covers the pendulum's period.
## Lesson
The period of a simple pendulum depends on its length and the local strength of gravity. [S1]
A pendulum about 1 metre long has a period of about 2 seconds. [S1]
That means doubling the length does not double the period. [no source]
```chart
type: bar
title: Period by length
unit: s
- 1 metre: 2 [S1]
- 4 metres: 4 [S1]
```
## Check it yourself
- S1 states the 2-second figure.
## Say it
- el péndulo — the pendulum [S1]
- dos segundos — two seconds [S1]

Speculation: settled — the passage gives the period."""

SEARCH = ("A simple pendulum's period depends on its length and gravity. [S1] "
          "For small swings the period is about 2 seconds for a 1 metre pendulum. [S1] "
          "This is my own rounding of the numbers. [no source]\n\n"
          "Speculation: settled — the passage gives the formula.")


def reply_for(model: str, messages: list[dict], path: str) -> str:
    system = next((m["content"] for m in messages if m["role"] == "system"), "")
    user = messages[-1]["content"]
    if path.startswith("/hermes"):
        return "Wrote notes.md with the formula."
    if "LESSON SHAPE" in system:
        return LESSON
    if system.startswith("You write recall quizzes"):
        return "\n".join(f"Q{i}: Question {i} about the pendulum? [S1]" for i in range(1, 6))
    if system.startswith("You are a fair, strict examiner"):
        lines = [l for l in user.splitlines() if l.startswith("Student's")]
        return "\n".join(f"G{i}: {'INCORRECT' if 'wrong' in l else 'CORRECT'} — feedback {i} [S1]" for i, l in enumerate(lines, 1))
    if system.startswith("You are the Reality Tutor. The student failed"):
        return "Think of it this way: a longer string swings slower. [S1]"
    if system.startswith("You write a lesson seed"):
        return "TARGET: the length a 2-second pendulum has\nTARGET: what sets the period\nTARGET: why mass drops out\nANALOGY: a playground swing"
    if system.startswith("You name lessons"):
        return "Pendulum periods"
    if system.startswith("Tidy this note"):
        return "# Tidy\n- tidied"
    if system.startswith("You write search queries"):
        return "pendulum period\nsimple pendulum formula"
    if "You turn a conversation into a plan" in system:
        return "Sure:\n" + json.dumps(PLAN)
    if "matplotlib" in system and "one step of a larger plan" in system:
        return FIG
    if "one step of a larger plan" in system:
        return f"Result of step from {model}: T = 2π√(L/g)."
    if "write the readout" in system.lower() or "Write the readout" in system:
        return "The job succeeded. Both done-when items are met."
    if "SOURCE PASSAGES the app retrieved" in system:
        return SEARCH
    if "draw" in user.lower():
        return "Here's a figure.\n" + FIG.replace("```python", "```figure")
    return "Hello from the fake model."


def make_app() -> FastAPI:
    app = FastAPI()

    @app.get("/v1/models")
    @app.get("/hermes/v1/models")
    async def models():
        return {"data": [{"id": "chat"}, {"id": "coder"}]}

    @app.get("/running")
    async def running():
        if RUNNING is None:
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        return RUNNING

    @app.post("/crashed/{name}/clear")
    async def clear(name: str):
        CLEARED.append(name)
        return {"ok": True}

    @app.post("/unload")
    async def unload():
        CLEARED.append("(unload)")
        return {"ok": True}

    @app.post("/hermes/v1/runs/{run_id}/approval")
    async def approval(run_id: str, request: Request):
        body = await request.json()
        if set(body) != {"choice", "request_id", "execution_generation"}:  # Hermes 0.23's strict shape
            return JSONResponse({"error": {"code": "invalid_params"}}, status_code=400)
        ANSWERS[run_id] = body
        return {"run_id": run_id, "status": "resolved"}

    @app.get("/hermes/api/sessions/{session_id}/messages")
    async def session_messages(session_id: str):
        refusals = {"fake-format": "BLOCKED (hardline): format filesystem (mkfs). This command is on the "
                                    "unconditional blocklist and cannot be executed via the agent."}
        msgs = [{"role": "tool", "timestamp": time.time(), "content": json.dumps({"output": "", "error": refusals[session_id]})}] \
            if session_id in refusals else []
        return {"object": "list", "data": msgs}

    async def completions(request: Request):
        body = await request.json()
        path = request.url.path
        CALLS.append({"model": body["model"], "path": path, "t": time.time(), "messages": body["messages"]})
        text = reply_for(body["model"], body["messages"], path)
        last = str(body["messages"][-1]["content"])
        run_id = f"chatcmpl-{len(CALLS)}"

        async def gen():
            if path.startswith("/hermes"):
                # The real Hermes API server sends each tool call as two named SSE events.
                for ev in ({"tool": "write_file", "label": "notes.md", "toolCallId": "t1", "status": "running"},
                           {"tool": "write_file", "toolCallId": "t1", "status": "completed"}):
                    yield "event: hermes.tool.progress\ndata: " + json.dumps(ev) + "\n\n"
            if path.startswith("/hermes") and "risky" in last:
                ask = {"event": "approval.request", "run_id": run_id, "request_id": f"req-{run_id}", "execution_generation": 1,
                       "command": "rm -rf build/", "description": "recursive delete", "choices": ["once", "session", "always", "deny"]}
                yield "event: approval.request\ndata: " + json.dumps(ask) + "\n\n"
                for _ in range(100):
                    if run_id in ANSWERS:
                        break
                    await asyncio.sleep(0.05)
                ok = ANSWERS.get(run_id, {}).get("choice") in ("once", "session", "always")
                text_out = "Ran it." if ok else "Did not run it."
                yield "data: " + json.dumps({"object": "chat.completion.chunk", "choices": [{"delta": {"content": text_out}}]}) + "\n\n"
                yield "data: [DONE]\n\n"
                return
            yield "data: " + json.dumps({"object": "chat.completion.chunk", "choices": [{"delta": {"reasoning_content": "thinking..."}}]}) + "\n\n"
            for i in range(0, len(text), 40):
                await asyncio.sleep(float(os.environ.get("FAKE_DELAY", "0")))
                yield "data: " + json.dumps({"object": "chat.completion.chunk", "choices": [{"delta": {"content": text[i:i + 40]}}]}) + "\n\n"
            yield "data: [DONE]\n\n"
        session = "fake-format" if "format" in last else f"fake-{len(CALLS)}"
        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"X-Hermes-Session-Id": session} if path.startswith("/hermes") else {})

    @app.post("/v1/images/generations")
    async def images(request: Request):
        body = await request.json()
        CALLS.append({"model": body["model"], "path": "/v1/images/generations", "t": time.time(), "messages": [],
                      "prompt": body["prompt"], "size": body.get("size")})
        if "fail" in body["prompt"]:
            return JSONResponse({"error": {"message": "pre-flight: only 9000 MiB MemAvailable, image needs 16384 MiB"}}, status_code=503)
        png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGP4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg=="
        return {"created": 1, "output_format": "png", "data": [{"b64_json": png}]}

    app.post("/v1/chat/completions")(completions)
    app.post("/hermes/v1/chat/completions")(completions)
    return app


def start() -> str:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(make_app(), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
            break
        except OSError:
            time.sleep(0.05)
    return f"http://127.0.0.1:{port}"
