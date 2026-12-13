"""A small JSON document store: one file per record, written atomically.

Used for chat sessions, lessons, character sheets, notes, tasks and comparisons. Each kind is a folder
under the data directory; ids are short random hex, so a path can never be built from user text.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from pathlib import Path

ID = re.compile(r"^[a-z0-9-]{4,40}$")


class Store:
    def __init__(self, root: Path, kind: str):
        self.dir = (root / kind)
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, rid: str) -> Path:
        if not ID.match(rid or ""):
            raise KeyError(rid)
        return self.dir / f"{rid}.json"

    def new_id(self) -> str:
        return time.strftime("%Y%m%d") + "-" + secrets.token_hex(4)

    def get(self, rid: str) -> dict:
        p = self._path(rid)
        if not p.exists():
            raise KeyError(rid)
        return json.loads(p.read_text(encoding="utf-8"))

    def put(self, doc: dict) -> dict:
        doc.setdefault("id", self.new_id())
        doc.setdefault("created", time.time())
        doc["updated"] = time.time()
        p = self._path(doc["id"])
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)
        return doc

    def delete(self, rid: str) -> None:
        self._path(rid).unlink(missing_ok=True)

    def all(self) -> list[dict]:
        out = []
        for p in self.dir.glob("*.json"):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
        return sorted(out, key=lambda d: -d.get("updated", 0))
