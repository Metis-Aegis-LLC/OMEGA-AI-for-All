"""Training data: read a .json or .jsonl file, say what format it is, find every problem with its line number,
convert between formats, and split off the held-out rows before training.

Formats understood (one per row):
  alpaca    {"instruction": ..., "input": ..., "output": ..., "system": ...}
  sharegpt  {"conversations": [{"from": "human"|"gpt"|"system", "value": ...}, ...]}
  messages  {"messages": [{"role": "system"|"user"|"assistant", "content": ...}, ...]}   (OpenAI chat style)
  preference {"prompt" or "instruction": ..., "chosen": ..., "rejected": ...}           (for DPO / ORPO)

Inside Omega every row becomes {"messages": [...]} (plus "chosen"/"rejected" for preference rows), and the
trainers get that.
"""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path

FORMATS = ("messages", "sharegpt", "alpaca", "preference")
SHAREGPT_ROLES = {"human": "user", "user": "user", "gpt": "assistant", "assistant": "assistant", "system": "system",
                  "model": "assistant", "bot": "assistant"}
MAX_ERRORS = 50
MAX_BYTES = 2 * 2**30


class DataError(Exception):
    """A problem with the file as a whole (not a row)."""


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def read_rows(path: Path, broken: list | None = None) -> list[tuple[int, object]]:
    """(line number, parsed value) for each row. Raises DataError with a line number for broken JSON; given a
    `broken` list, a .jsonl file's broken lines go there instead (each line stands alone), so every problem in
    the file can be listed at once."""
    if path.suffix.lower() not in (".json", ".jsonl"):
        raise DataError(f"{path.name}: training data must be a .json or .jsonl file.")
    if path.stat().st_size > MAX_BYTES:
        raise DataError(f"{path.name} is over 2 GB. Split it into smaller files.")
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        line = raw[:e.start].count(b"\n") + 1
        raise DataError(f"Line {line}: this isn't UTF-8 text (byte {e.start}). Save the file as UTF-8.")
    if not text.strip():
        raise DataError(f"{path.name} is empty.")
    stripped = text.lstrip()
    if path.suffix.lower() == ".jsonl" or not stripped.startswith("["):
        rows = []
        for n, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                rows.append((n, json.loads(line)))
            except json.JSONDecodeError as e:
                if path.suffix.lower() == ".json" and n == 1 and stripped.startswith("{") and not rows:
                    # A .json file holding one object (maybe spread over lines): read it whole.
                    return _whole_json(text)
                msg = f"Line {n}, column {e.colno}: this line isn't valid JSON ({e.msg})."
                if broken is None:
                    raise DataError(msg)
                broken.append((n, msg))
        if broken and not rows:
            raise DataError(broken[0][1])
        return rows
    return _whole_json(text)


def _whole_json(text: str) -> list[tuple[int, object]]:
    dec = json.JSONDecoder()
    start = len(text) - len(text.lstrip())
    if text[start] != "[":
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as e:
            raise DataError(f"Line {e.lineno}, column {e.colno}: the file isn't valid JSON ({e.msg}).")
        if isinstance(obj, dict) and isinstance(obj.get("data"), list):
            return [(1, r) for r in obj["data"]]
        return [(1, obj)]
    # A JSON array: decode it item by item so every row keeps its line number.
    rows, pos = [], start + 1
    while True:
        while pos < len(text) and text[pos] in " \t\r\n,":
            pos += 1
        if pos >= len(text):
            raise DataError(f"Line {_line_of(text, pos)}: the file ends before the closing ].")
        if text[pos] == "]":
            break
        try:
            obj, end = dec.raw_decode(text, pos)
        except json.JSONDecodeError as e:
            raise DataError(f"Line {e.lineno}, column {e.colno}: this isn't valid JSON ({e.msg}).")
        rows.append((_line_of(text, pos), obj))
        pos = end
    return rows


def detect(row: object) -> str:
    if not isinstance(row, dict):
        return ""
    if "chosen" in row and "rejected" in row:
        return "preference"
    if isinstance(row.get("messages"), list):
        return "messages"
    if isinstance(row.get("conversations"), list):
        return "sharegpt"
    if "instruction" in row or ("output" in row and ("input" in row or "prompt" in row)):
        return "alpaca"
    return ""


def _text(v) -> str | None:
    """Content as text: strings, or OpenAI-style lists of {"type": "text", "text": ...} parts."""
    if isinstance(v, str):
        return v
    if isinstance(v, list) and all(isinstance(p, dict) for p in v):
        parts = [p.get("text") for p in v if p.get("type", "text") == "text"]
        if all(isinstance(p, str) for p in parts) and parts:
            return "".join(parts)
    return None


def to_messages(row: dict, fmt: str) -> tuple[dict | None, str]:
    """A row as Omega's {"messages": [...]} (+ chosen/rejected), or (None, the problem in plain words)."""
    if fmt == "messages":
        msgs = []
        for i, m in enumerate(row["messages"]):
            if not isinstance(m, dict) or "role" not in m:
                return None, f"message {i + 1} has no \"role\""
            role = m["role"]
            if role not in ("system", "user", "assistant", "tool"):
                return None, f"message {i + 1} has role \"{role}\"; use system, user or assistant"
            content = _text(m.get("content"))
            if content is None:
                return None, f"message {i + 1} has no text \"content\""
            msgs.append({"role": role, "content": content})
        return _check_turns(msgs)
    if fmt == "sharegpt":
        msgs = []
        if isinstance(row.get("system"), str) and row["system"].strip():
            msgs.append({"role": "system", "content": row["system"]})
        for i, m in enumerate(row["conversations"]):
            if not isinstance(m, dict):
                return None, f"turn {i + 1} isn't an object"
            who = m.get("from", m.get("role"))
            role = SHAREGPT_ROLES.get(str(who).lower())
            if role is None:
                return None, f"turn {i + 1} is from \"{who}\"; use human, gpt or system"
            content = _text(m.get("value", m.get("content")))
            if content is None:
                return None, f"turn {i + 1} has no text \"value\""
            msgs.append({"role": role, "content": content})
        return _check_turns(msgs)
    if fmt == "alpaca":
        ins = row.get("instruction", row.get("prompt"))
        out = row.get("output", row.get("response"))
        if not isinstance(ins, str) or not ins.strip():
            return None, "\"instruction\" is missing or empty"
        if not isinstance(out, str) or not out.strip():
            return None, "\"output\" is missing or empty"
        user = ins if not row.get("input") else f"{ins}\n\n{row['input']}"
        msgs = [{"role": "system", "content": row["system"]}] if isinstance(row.get("system"), str) and row["system"].strip() else []
        for pair in row.get("history") or []:
            if isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) for x in pair):
                msgs += [{"role": "user", "content": pair[0]}, {"role": "assistant", "content": pair[1]}]
            else:
                return None, "\"history\" must be a list of [question, answer] pairs"
        msgs += [{"role": "user", "content": user}, {"role": "assistant", "content": out}]
        return {"messages": msgs}, ""
    if fmt == "preference":
        chosen, rejected = _text(row.get("chosen")), _text(row.get("rejected"))
        if isinstance(row.get("chosen"), list) and isinstance(row["chosen"][-1:][0] if row["chosen"] else None, dict):
            chosen = _text(row["chosen"][-1].get("content"))
        if isinstance(row.get("rejected"), list) and isinstance(row["rejected"][-1:][0] if row["rejected"] else None, dict):
            rejected = _text(row["rejected"][-1].get("content"))
        if not chosen or not rejected:
            return None, "\"chosen\" and \"rejected\" must both be answers (text)"
        if isinstance(row.get("messages"), list):
            base, err = to_messages({"messages": row["messages"] + [{"role": "assistant", "content": chosen}]}, "messages")
            if not base:
                return None, err
            msgs = base["messages"][:-1]
        else:
            prompt = row.get("prompt", row.get("instruction", row.get("question")))
            if not isinstance(prompt, str) or not prompt.strip():
                return None, "a preference row needs a \"prompt\" (or \"messages\")"
            msgs = [{"role": "user", "content": prompt}]
        return {"messages": msgs, "chosen": chosen, "rejected": rejected}, ""
    return None, "unknown format"


def _check_turns(msgs: list[dict]) -> tuple[dict | None, str]:
    turns = [m for m in msgs if m["role"] != "system"]
    if not turns:
        return None, "there are no user or assistant messages"
    if turns[-1]["role"] != "assistant":
        return None, "the last message must be the assistant's answer (that's what is learned)"
    if not turns[-1]["content"].strip():
        return None, "the assistant's answer is empty"
    if not any(m["role"] == "user" for m in turns):
        return None, "there is no user message"
    return {"messages": msgs}, ""


def inspect(path: Path, limit_errors: int = MAX_ERRORS) -> dict:
    """Everything the page shows when a file is picked. Never raises for a bad file: problems come back as
    errors with line numbers."""
    out = {"path": str(path), "name": path.name, "rows": 0, "format": "", "samples": [], "errors": [], "warnings": [],
           "ok": False, "formats_seen": {}}
    broken: list[tuple[int, str]] = []
    try:
        rows = read_rows(path, broken)
    except DataError as e:
        out["errors"].append({"line": None, "text": str(e)})
        return out
    except OSError as e:
        out["errors"].append({"line": None, "text": f"Can't read the file: {e.strerror or e}"})
        return out
    seen: dict[str, int] = {}
    for _, r in rows:
        f = detect(r)
        seen[f or "unknown"] = seen.get(f or "unknown", 0) + 1
    out["formats_seen"] = seen
    known = {k: v for k, v in seen.items() if k != "unknown"}
    if not known:
        out["errors"].append({"line": rows[0][0] if rows else None,
                              "text": "No row looks like training data. Each row needs \"messages\", \"conversations\", "
                                      "\"instruction\"+\"output\", or \"prompt\"+\"chosen\"+\"rejected\"."})
        return out
    fmt = max(known, key=known.get)
    out["format"] = fmt
    good = []
    for line, r in rows:
        f = detect(r)
        if f != fmt:
            if len(out["errors"]) < limit_errors:
                what = "isn't an object" if not isinstance(r, dict) else (
                    f"looks like {f} but most rows are {fmt}" if f else "doesn't match any format")
                out["errors"].append({"line": line, "text": f"Line {line}: this row {what}."})
            continue
        conv, err = to_messages(r, fmt)
        if conv is None:
            if len(out["errors"]) < limit_errors:
                out["errors"].append({"line": line, "text": f"Line {line}: {err}."})
            continue
        good.append(conv)
    if broken:
        out["errors"] = sorted(out["errors"] + [{"line": n, "text": t} for n, t in broken],
                               key=lambda e: e["line"] or 0)[:limit_errors]
    bad = len(rows) + len(broken) - len(good)
    out["rows"], out["usable"], out["bad"] = len(rows) + len(broken), len(good), bad
    out["samples"] = [_short(g) for g in good[:3]]
    if bad > len(out["errors"]):
        out["warnings"].append(f"{bad} rows have problems; the first {len(out['errors'])} are listed.")
    if len(good) < 10:
        out["warnings"].append(f"Only {len(good)} usable row{'' if len(good) == 1 else 's'}. A useful run needs at least a few dozen; a hundred or more is better.")
    out["ok"] = bad == 0 and len(good) >= 2
    return out


def _short(row: dict, n: int = 400) -> dict:
    cut = lambda s: s if len(s) <= n else s[:n] + "…"
    out = {"messages": [{"role": m["role"], "content": cut(m["content"])} for m in row["messages"]]}
    for k in ("chosen", "rejected"):
        if k in row:
            out[k] = cut(row[k])
    return out


def load(path: Path) -> tuple[list[dict], str]:
    """The usable rows as Omega's messages form, and the format. Raises DataError if any row is bad."""
    info = inspect(path, limit_errors=5)
    if info["errors"]:
        raise DataError(info["errors"][0]["text"])
    rows = [to_messages(r, info["format"])[0] for _, r in read_rows(path)]
    return rows, info["format"]


def convert(path: Path, target: str, out_dir: Path) -> Path:
    """Write a copy of the data in another format (the original is never changed). Returns the new file."""
    rows, fmt = load(path)
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / f"{path.stem}.{target}.jsonl"
    with open(dest, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(from_messages(r, target), ensure_ascii=False) + "\n")
    return dest


def from_messages(row: dict, target: str) -> dict:
    msgs = row["messages"]
    if target == "messages":
        return {k: v for k, v in row.items()}
    if target == "sharegpt":
        system = next((m["content"] for m in msgs if m["role"] == "system"), None)
        conv = [{"from": {"user": "human", "assistant": "gpt"}.get(m["role"], m["role"]), "value": m["content"]}
                for m in msgs if m["role"] != "system"]
        return {"conversations": conv, **({"system": system} if system else {})}
    if target == "alpaca":
        system = next((m["content"] for m in msgs if m["role"] == "system"), None)
        turns = [m for m in msgs if m["role"] != "system"]
        if "chosen" in row:
            raise DataError("Preference data can't be written as Alpaca; keep it as messages.")
        hist = [[turns[i]["content"], turns[i + 1]["content"]] for i in range(0, len(turns) - 2, 2)]
        out = {"instruction": turns[-2]["content"], "input": "", "output": turns[-1]["content"]}
        if hist:
            out["history"] = hist
        if system:
            out["system"] = system
        return out
    raise DataError(f"Unknown format {target!r}.")


def split(rows: list[dict], heldout_frac: float, seed: int) -> tuple[list[dict], list[dict]]:
    """Shuffle with the run's seed and keep heldout_frac aside (at least one row once there are 5 or more)."""
    idx = list(range(len(rows)))
    random.Random(seed).shuffle(idx)
    k = 0
    if heldout_frac > 0 and len(rows) >= 5:
        k = max(1, round(len(rows) * heldout_frac))
        k = min(k, len(rows) - 2)
    held = [rows[i] for i in idx[:k]]
    train = [rows[i] for i in idx[k:]]
    return train, held


def write_jsonl(rows: list[dict], path: Path) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
