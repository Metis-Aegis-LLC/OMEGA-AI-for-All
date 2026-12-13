"""Hermes's own approval questions, passed to the person and answered back.

Hermes decides what needs asking (its approvals.mode), what is refused outright (its hardline list), and
what happens with no answer (a no, after approvals.timeout). OMEGA filters nothing: it shows the question,
sends the person's choice to POST /v1/runs/{id}/approval, and writes both to a log.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

CHOICE_LABELS = {"once": "Allow once", "session": "Allow this session", "always": "Always allow", "deny": "Deny"}


class Approvals:
    def __init__(self, base_url: str, api_key: str, log_path: Path, timeout_s: int = 300, notify=None):
        self.root = base_url.rstrip("/").removesuffix("/v1")
        self.api_key = api_key
        self.log_path = Path(log_path)
        self.timeout_s = timeout_s
        self.pending: dict[str, dict] = {}
        self.notify = notify or (lambda where, text: None)  # also tells a plan's run log

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def _log(self, **entry) -> None:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), **entry}) + "\n")

    def ask(self, event_text: str, where: str) -> dict | None:
        """Hermes's approval.request event -> a card for the page (None if it is not one)."""
        try:
            ev = json.loads(event_text)
        except (TypeError, ValueError):
            return None
        if not ev.get("request_id") or not ev.get("run_id"):
            return None
        choices = [c for c in ev.get("choices") or ["once", "deny"] if c in CHOICE_LABELS]
        card = {"id": ev["request_id"], "run": ev["run_id"], "generation": ev.get("execution_generation"),
                "command": str(ev.get("command") or "")[:2000], "reason": str(ev.get("description") or ""),
                "choices": [{"choice": c, "label": CHOICE_LABELS[c]} for c in choices],
                "timeout_s": self.timeout_s, "asked": time.time(), "where": where}
        self.pending[card["id"]] = card
        self._log(where=where, event="asked", command=card["command"], reason=card["reason"],
                  choices=choices, request_id=card["id"])
        return card

    def for_place(self, where: str) -> list[dict]:
        return [c for c in self.pending.values() if c["where"] == where]

    async def answer(self, request_id: str, choice: str) -> dict:
        card = self.pending.get(request_id)
        if card is None:
            raise LookupError("This question is no longer waiting (answered, or Hermes stopped waiting).")
        if choice not in [c["choice"] for c in card["choices"]]:
            raise ValueError(f"Hermes did not offer '{choice}' for this question.")
        body = {"choice": choice, "request_id": request_id}
        if card.get("generation") is not None:
            body["execution_generation"] = card["generation"]
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0), trust_env=False) as c:
            r = await c.post(f"{self.root}/v1/runs/{card['run']}/approval", headers=self._headers(), json=body)
        self.pending.pop(request_id, None)
        ok = r.status_code == 200
        self._log(where=card["where"], event="answered", choice=choice, request_id=request_id,
                  command=card["command"], hermes=("ok" if ok else f"HTTP {r.status_code} {r.text[:200]}"))
        self.notify(card["where"], f"You answered {CHOICE_LABELS[choice].lower()}: {card['command'][:160]}"
                                   + ("" if ok else f" (Hermes didn't take it: HTTP {r.status_code})"))
        if not ok:
            raise RuntimeError(f"Hermes did not take the answer (HTTP {r.status_code}); it may have stopped waiting.")
        return {"ok": True, "choice": choice}

    def close(self, where: str) -> None:
        """The turn ended: anything still unanswered timed out, which Hermes treats as a no."""
        for card in self.for_place(where):
            self.pending.pop(card["id"], None)
            self._log(where=where, event="no answer", request_id=card["id"], command=card["command"],
                      note="Hermes treats silence as no")
            self.notify(where, f"No answer in time, so Hermes treated it as no: {card['command'][:160]}")

    async def refusals(self, session_id: str, since: float, where: str) -> list[str]:
        """Hermes's own refusals in this turn (hardline blocks, denials, sandbox write denials), read from the
        session's tool results so the person sees them even when the model's reply glosses over them."""
        if not session_id:
            return []
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(15.0), trust_env=False) as c:
                r = await c.get(f"{self.root}/api/sessions/{session_id}/messages", headers=self._headers())
            r.raise_for_status()
            msgs = r.json().get("data") or []
        except (httpx.HTTPError, ValueError):
            return []
        out = []
        for m in msgs:
            if m.get("role") != "tool" or float(m.get("timestamp") or 0) < since - 1:
                continue
            try:
                err = str((json.loads(m.get("content") or "{}") or {}).get("error") or "")
            except (TypeError, ValueError, AttributeError):
                err = ""
            if (err.startswith("BLOCKED") or "denied:" in err[:80]) and "denied by user" not in err[:80]:
                out.append(err[:600])
                self._log(where=where, event="refused by Hermes", text=err[:600])
        return out
