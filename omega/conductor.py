"""The conductor: the only thing that runs plans, owns the lock and decides which model is loaded.

Each run lives in runs/<run_id>/ with spec.md, plan.json, run.log and out/. plan.json is rewritten
after every status change, so a restart picks up at the first step that isn't done. llama-swap keeps
one model loaded at a time, so asking it for a step's model unloads the previous one.
"""
from __future__ import annotations

import asyncio
import json
import secrets
import time
from pathlib import Path

from . import prompts as P
from .figures import FIGURE_RULES, extract_code, render
from .approvals import Approvals
from .llm import LLM, Chunk, Router
from .pyr import search as pyr_search

STEP_TYPES = {"model", "hermes", "figure", "search"}
MAX_STEPS = 8


class Busy(Exception):
    pass


class Conductor:
    def __init__(self, cfg):
        self.cfg = cfg
        self.connect()
        self.runs_dir = cfg.data / "runs"
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.active: str | None = None
        self.task: asyncio.Task | None = None
        self._cancel: set[str] = set()

    def connect(self) -> None:
        """Clients for the model server and Hermes, from the current settings (again after the setup wizard)."""
        cfg = self.cfg
        self.llm = Router.from_config(cfg)  # remote models go to their node; with local models off, nothing loads here
        self.hermes = LLM(cfg.hermes.base_url, cfg.hermes.api_key, cfg.hermes.timeout_s)
        self.approvals = Approvals(cfg.hermes.base_url, cfg.hermes.api_key, cfg.data / "approvals.jsonl",
                                   cfg.hermes.approval_timeout_s, notify=self._approval_note)

    def _approval_note(self, where: str, text: str) -> None:
        """An answer to Hermes's question, in the plan's run log (chat questions are only in approvals.jsonl)."""
        try:
            if (self.dir(where) / "plan.json").exists():
                self.log(where, "-", "hermes", text)
        except ValueError:
            pass

    # ---- files -------------------------------------------------------------------------

    def dir(self, run_id: str) -> Path:
        d = (self.runs_dir / run_id).resolve()
        if d.parent != self.runs_dir.resolve():
            raise ValueError("bad run id")
        return d

    def load(self, run_id: str) -> dict:
        return json.loads((self.dir(run_id) / "plan.json").read_text(encoding="utf-8"))

    def save(self, plan: dict) -> None:
        d = self.dir(plan["run_id"])
        tmp = d / "plan.json.tmp"
        tmp.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        tmp.replace(d / "plan.json")

    def log(self, run_id: str, step: str, model: str, note: str) -> None:
        line = f"{time.strftime('%H:%M:%S')} | {step} | {model} | {note.replace(chr(10), ' ')[:300]}\n"
        with open(self.dir(run_id) / "run.log", "a", encoding="utf-8") as f:
            f.write(line)

    def list_runs(self) -> list[dict]:
        out = []
        for d in sorted(self.runs_dir.iterdir(), reverse=True):
            if (d / "plan.json").exists():
                p = json.loads((d / "plan.json").read_text(encoding="utf-8"))
                out.append({k: p.get(k) for k in ("run_id", "title", "status", "created")})
        return out

    # ---- planning ----------------------------------------------------------------------

    async def make_plan(self, conversation: list[dict]) -> dict:
        if self.active:
            raise Busy(self.active)
        convo = "\n\n".join(f"{m['role'].upper()}: {m['content']}" for m in conversation[-30:])
        msgs = [{"role": "system", "content": P.plan_system(self.cfg.models)},
                {"role": "user", "content": f"CONVERSATION:\n{convo}\n\nWrite the plan JSON now."}]
        reply = await self.llm.complete(self.cfg.llm.chat_model, msgs, temperature=0.2)
        try:
            raw = P.plan_from_reply(reply)
        except (ValueError, json.JSONDecodeError) as e:
            msgs += [{"role": "assistant", "content": reply},
                     {"role": "user", "content": f"That wasn't valid JSON ({e}). Output only the JSON object."}]
            raw = P.plan_from_reply(await self.llm.complete(self.cfg.llm.chat_model, msgs, temperature=0.1))
        plan = self.normalize(raw)
        d = self.dir(plan["run_id"])
        (d / "out").mkdir(parents=True, exist_ok=True)
        (d / "conversation.json").write_text(json.dumps(conversation, indent=2), encoding="utf-8")
        (d / "spec.md").write_text(self.spec_md(plan), encoding="utf-8")
        self.save(plan)
        return plan

    def normalize(self, raw: dict) -> dict:
        models = self.cfg.models or {self.cfg.llm.chat_model: "chat"}
        steps = []
        for s in (raw.get("steps") or [])[:MAX_STEPS]:
            kind = s.get("type") if s.get("type") in STEP_TYPES else "model"
            if kind == "hermes" and not self.cfg.hermes.enabled:
                kind = "model"
            model = s.get("model") if s.get("model") in models else self.cfg.llm.chat_model
            n = len(steps) + 1
            steps.append({
                "n": n, "type": kind, "model": "hermes" if kind == "hermes" else model,
                "title": str(s.get("title") or f"Step {n}")[:80], "prompt": str(s.get("prompt") or ""),
                "inputs": [int(i) for i in s.get("inputs") or [] if str(i).isdigit() and 0 < int(i) < n],
                "status": "pending", "output": None, "error": None,
            })
        if not steps:
            raise ValueError("the plan had no steps")
        stamp = time.strftime("%Y-%m-%d-%H%M%S")
        return {
            "run_id": f"{stamp}-{secrets.token_hex(2)}", "title": str(raw.get("title") or "Untitled job")[:100],
            "goal": str(raw.get("goal") or ""), "done_when": [str(x) for x in raw.get("done_when") or []],
            "created": time.time(), "status": "awaiting_approval", "steps": steps, "readout": None,
        }

    @staticmethod
    def spec_md(plan: dict) -> str:
        lines = [f"# {plan['title']}", "", "## Goal", "", plan["goal"], "", "## Done when", ""]
        lines += [f"- {x}" for x in plan["done_when"]] or ["- (none given)"]
        lines += ["", "## Steps", ""]
        lines += [f"{s['n']}. **{s['title']}** ({s['type']}, {s['model']})" for s in plan["steps"]]
        return "\n".join(lines) + "\n"

    def update_plan(self, run_id: str, edits: dict) -> dict:
        plan = self.load(run_id)
        if plan["status"] != "awaiting_approval":
            raise ValueError("only a plan waiting for approval can be edited")
        merged = {**plan, **{k: edits[k] for k in ("title", "goal", "done_when", "steps") if k in edits}}
        fresh = self.normalize(merged)
        fresh["run_id"], fresh["created"] = plan["run_id"], plan["created"]
        (self.dir(run_id) / "spec.md").write_text(self.spec_md(fresh), encoding="utf-8")
        self.save(fresh)
        return fresh

    # ---- running -----------------------------------------------------------------------

    def approve(self, run_id: str) -> dict:
        if self.active:
            raise Busy(self.active)
        plan = self.load(run_id)
        if plan["status"] != "awaiting_approval":
            raise ValueError(f"run is {plan['status']}")
        plan["status"] = "running"
        plan["started"] = time.time()
        self.save(plan)
        self._start(run_id)
        return plan

    def cancel(self, run_id: str) -> None:
        self._cancel.add(run_id)
        self.log(run_id, "-", "-", "Cancel requested: stopping after the current step")

    def resume_unfinished(self) -> list[str]:
        resumed = []
        for r in self.list_runs():
            if r["status"] in ("running", "readout") and not self.active:
                self.log(r["run_id"], "-", "-", "OMEGA restarted: resuming at the first unfinished step")
                self._start(r["run_id"])
                resumed.append(r["run_id"])
        return resumed

    def _start(self, run_id: str) -> None:
        self.active = run_id
        self.task = asyncio.create_task(self._run(run_id))

    async def _run(self, run_id: str) -> None:
        try:
            plan = self.load(run_id)
            self.log(run_id, "-", "-", f"Run started: {len(plan['steps'])} steps")
            if plan["status"] == "running":
                for step in plan["steps"]:
                    if step["status"] == "done":
                        continue
                    if run_id in self._cancel:
                        plan["status"] = "cancelled"
                        break
                    ok = await self._do_step(plan, step)
                    if not ok:
                        plan["status"] = "failed"
                        break
                if plan["status"] == "running":
                    plan["status"] = "steps_done"
                plan["outcome"] = plan["status"]
                plan["status"] = "readout"
                self.save(plan)
            await self._readout(plan)
            plan["status"] = plan.get("outcome", "done")
            if plan["status"] == "steps_done":
                plan["status"] = "done"
            plan["finished"] = time.time()
            self.save(plan)
            self.log(run_id, "-", "-", f"Run {plan['status']}. Lock released")
        except Exception as e:  # never leave the lock held
            self.log(run_id, "-", "-", f"Conductor error: {e!r}")
            try:
                plan = self.load(run_id)
                plan["status"] = "failed"
                plan["error"] = repr(e)
                self.save(plan)
            except Exception:
                pass
        finally:
            self._cancel.discard(run_id)
            self.active = None

    def step_files(self, run_id: str, n: int) -> list[Path]:
        """Every file step n left in out/: its text output plus any PNG or JSON it wrote."""
        out = self.dir(run_id) / "out"
        return sorted(p for p in out.glob(f"{n}.*") if p.is_file())

    def _inputs(self, plan: dict, step: dict) -> str:
        limit = max(1000, int(self.cfg.step_input_chars))
        parts, files = [], []
        for i in step["inputs"]:
            prev = plan["steps"][i - 1]
            text = self.read_output(plan["run_id"], prev) or "(no output)"
            paths = self.step_files(plan["run_id"], i)
            if len(text) > limit:
                where = f" The full output is in {paths[0]}." if paths else ""
                text = text[:limit] + f"\n…(cut for length at {limit} of {len(text)} characters.{where})"
            parts.append(f"OUTPUT OF STEP {i} ({prev['title']}):\n{text}")
            files += [f"- step {i}: {p}" for p in paths]
        if step["type"] == "hermes" and files:
            # Hermes can read files, so it gets the full outputs and any figures by absolute path
            # instead of guessing at relative names like "3.png" in the text above.
            parts.append("FILES FROM EARLIER STEPS (complete, use these rather than the text above when copying):\n"
                         + "\n".join(files))
        return "\n\n".join(parts)

    def read_output(self, run_id: str, step: dict) -> str:
        if not step.get("output"):
            return ""
        p = self.dir(run_id) / step["output"]
        return p.read_text(encoding="utf-8") if p.exists() else ""

    async def _do_step(self, plan: dict, step: dict) -> bool:
        run_id, label = plan["run_id"], f"{step['n']}/{len(plan['steps'])}"
        tries = 1 + max(0, int(self.cfg.step_retries))
        for attempt in range(1, tries + 1):
            step.update(status="running", error=None, started=time.time())
            self.save(plan)
            self.log(run_id, label, step["model"], f"{step['title']}: starting" + (f" (retry {attempt - 1})" if attempt > 1 else ""))
            try:
                text = await self._execute(plan, step, label)
                path = f"out/{step['n']}.md"
                (self.dir(run_id) / path).write_text(text, encoding="utf-8")
                step.update(status="done", output=path, finished=time.time())
                self.save(plan)
                self.log(run_id, label, step["model"], f"Done in {int(step['finished'] - step['started'])} s, {len(text)} characters")
                return True
            except Exception as e:
                step.update(status="failed", error=str(e)[:500])
                self.save(plan)
                self.log(run_id, label, step["model"], f"Failed: {e}")
        return False

    async def _execute(self, plan: dict, step: dict, label: str) -> str:
        run_id = plan["run_id"]
        context = f"PLAN GOAL: {plan['goal']}\n\nTHIS STEP: {step['title']}\n{step['prompt']}"
        inputs = self._inputs(plan, step)
        user = context + (f"\n\n{inputs}" if inputs else "")
        progress = self._progress(run_id, label, step["model"])

        if step["type"] == "model":
            self.log(run_id, label, step["model"], "Sending the step to the model (the model switcher loads it first if needed)")
            return await self.llm.complete(step["model"], [{"role": "system", "content": P.STEP_SYSTEM},
                                                            {"role": "user", "content": user}], on_progress=progress)

        if step["type"] == "hermes":
            self.log(run_id, label, "hermes", "Handing the step to Hermes Agent")
            t0, session = time.time(), {"id": ""}

            async def hermes_progress(ch: Chunk):
                if ch.kind == "session":
                    session["id"] = ch.text
                elif ch.kind == "event" and ch.event == "approval.request":
                    card = self.approvals.ask(ch.text, run_id)
                    if card:
                        self.log(run_id, label, "hermes", f"Hermes asks before running: {card['command'][:160]} "
                                 f"({card['reason']}). Waiting for your answer above.")
                else:
                    await progress(ch)
            try:
                return await self.hermes.complete(self.cfg.hermes.model, [{"role": "user", "content": user}],
                                                  headers={"X-Hermes-Session-Id": f"omega-{run_id}-{step['n']}"},
                                                  on_progress=hermes_progress)
            finally:
                self.approvals.close(run_id)
                for text in await self.approvals.refusals(session["id"], t0, run_id):
                    self.log(run_id, label, "hermes", f"Hermes refused: {text[:240]}")

        if step["type"] == "search":
            async def note(msg: str):
                self.log(run_id, label, step["model"], msg)
            result = await pyr_search.search(step["prompt"], self.llm, step["model"], self.cfg.search,
                                             self.cfg.data / "cache", note)
            (self.dir(run_id) / f"out/{step['n']}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
            return pyr_search.as_markdown(result)

        if step["type"] == "figure":
            msgs = [{"role": "system", "content": P.STEP_SYSTEM + "\n\n" + FIGURE_RULES
                     + "\nReply with one ```python code block and one sentence describing the figure."},
                    {"role": "user", "content": user}]
            png = self.dir(run_id) / f"out/{step['n']}.png"
            for attempt in range(2):
                reply = await self.llm.complete(step["model"], msgs, on_progress=progress)
                code = extract_code(reply)
                self.log(run_id, label, step["model"], "Running the figure code")
                res = await render(code, png, self.cfg.figures.timeout_s, self.cfg.figures.memory_mb)
                if res.ok:
                    caption = reply.split("```")[-1].strip() or step["title"]
                    return f"![{step['title']}]({step['n']}.png)\n\n{caption}\n\n```python\n{code}\n```"
                self.log(run_id, label, step["model"], f"Figure code failed: {res.error.splitlines()[-1] if res.error else ''}")
                msgs += [{"role": "assistant", "content": reply},
                         {"role": "user", "content": f"The code failed:\n{res.error}\nFix it and reply with the whole corrected code block."}]
            raise RuntimeError("figure code failed twice")

        raise ValueError(f"unknown step type {step['type']}")

    def _progress(self, run_id: str, label: str, model: str):
        state = {"t0": time.time(), "first": None, "chars": 0, "last": time.time()}

        async def on(ch: Chunk):
            now = time.time()
            if ch.kind == "event":
                try:
                    obj = json.loads(ch.text)
                    status = str(obj.get("status") or "").lower()
                    # Hermes sends each tool call twice: status "running" (with a label), then
                    # "completed". Log the start once, and the end only when it went wrong.
                    if status in ("completed", "complete", "done", "success", "succeeded"):
                        return
                    detail = obj.get("tool") or obj.get("name") or obj.get("message") or ch.event
                    preview = obj.get("label") or obj.get("preview") or obj.get("args") or ""
                    if status in ("failed", "error"):
                        preview = f"failed {obj.get('error') or preview}".strip()
                    self.log(run_id, label, model, f"Tool: {detail} {' '.join(str(preview).split())[:120]}".strip())
                except Exception:
                    self.log(run_id, label, model, f"{ch.event}: {ch.text[:150]}")
                return
            if state["first"] is None:
                state["first"] = now
                self.log(run_id, label, model, f"Model ready, first output after {int(now - state['t0'])} s")
            state["chars"] += len(ch.text)
            if now - state["last"] >= 20:
                state["last"] = now
                what = "thinking" if ch.kind == "thinking" else "writing"
                self.log(run_id, label, model, f"Still {what}: {state['chars']} characters so far")
        return on

    async def _readout(self, plan: dict) -> None:
        run_id = plan["run_id"]
        name = self.cfg.assistant_name
        self.log(run_id, "readout", self.cfg.llm.chat_model, f"Loading {name} again for the readout")
        log_text = (self.dir(run_id) / "run.log").read_text(encoding="utf-8")[-6000:]
        parts = [(self.dir(run_id) / "spec.md").read_text(encoding="utf-8"), f"OUTCOME: {plan.get('outcome', plan['status'])}"]
        for s in plan["steps"]:
            out = self.read_output(run_id, s)
            cap = max(1000, int(self.cfg.readout_step_chars))
            if len(out) > cap:
                out = out[:cap] + f"\n…(cut for this readout at {cap} of {len(out)} characters; the step's full output is saved)"
            parts.append(f"STEP {s['n']}: {s['title']} [{s['type']}, {s['model']}] status={s['status']}"
                         + (f" error={s['error']}" if s.get("error") else "") + f"\n{out or '(no output)'}")
        parts.append(f"RUN LOG (end):\n{log_text}")
        try:
            text = await self.llm.complete(self.cfg.llm.chat_model, [
                {"role": "system", "content": P.readout_system(name)},
                {"role": "user", "content": "\n\n".join(parts)}], on_progress=self._progress(run_id, "readout", self.cfg.llm.chat_model))
        except Exception as e:
            text = f"The readout couldn't be written because the chat model failed: {e}. The step outputs are saved in the run folder."
            self.log(run_id, "readout", self.cfg.llm.chat_model, f"Readout failed: {e}")
        (self.dir(run_id) / "out/readout.md").write_text(text, encoding="utf-8")
        plan["readout"] = "out/readout.md"
        self.save(plan)
        self.log(run_id, "readout", self.cfg.llm.chat_model, "Readout written")
