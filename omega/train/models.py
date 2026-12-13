"""Base models and files for the Training tab: what's on this machine, what a picked model is (size, family,
license, GGUF-only?), and a small file browser for picking folders and data files."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import httpx

HF_API = "https://huggingface.co/api/models/"
DATA_EXT = (".json", ".jsonl")


def hf_cache() -> Path:
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"])
    return Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub"


def _weights(p: Path) -> list[Path]:
    return [f for f in p.iterdir() if f.is_file() and f.suffix in (".safetensors", ".bin") and not f.name.startswith("training_args")]


def inspect_local(path: Path) -> dict:
    """What a local model folder (or .gguf file) is."""
    out = {"id": path.name, "path": str(path), "billions": None, "model_type": "", "license": "", "gguf_only": False,
           "warnings": [], "source": "local"}
    if path.is_file():
        if path.suffix == ".gguf":
            out.update(gguf_only=True)
            out["warnings"].append("This is a GGUF file. Trainers need the original weights: a folder with config.json "
                                   "and .safetensors files (usually the same name on Hugging Face without -GGUF).")
            return out
        raise ValueError("Pick a model folder (with config.json), not a file.")
    if not path.is_dir():
        raise ValueError("That folder doesn't exist.")
    cfg_file = path / "config.json"
    weights = _weights(path)
    if not cfg_file.exists() or not weights:
        if any(path.glob("*.gguf")):
            out["gguf_only"] = True
            out["warnings"].append("This folder only has GGUF files. Trainers need the original .safetensors weights.")
            return out
        raise ValueError("This folder doesn't look like a model: it needs config.json and .safetensors weights.")
    try:
        cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    except ValueError:
        raise ValueError("config.json in this folder isn't valid JSON.")
    out["model_type"] = cfg.get("model_type", "")
    out["architectures"] = cfg.get("architectures", [])
    if cfg.get("quantization_config"):
        out["warnings"].append("These weights are already quantized; train from the original 16-bit model if you can.")
    idx = path / "model.safetensors.index.json"
    total = 0
    if idx.exists():
        try:
            total = int(json.loads(idx.read_text(encoding="utf-8")).get("metadata", {}).get("total_size", 0))
        except (ValueError, TypeError):
            total = 0
    if not total:
        total = sum(f.stat().st_size for f in weights)
    dtype = str(cfg.get("torch_dtype") or cfg.get("dtype") or "bfloat16")
    per = 4 if "32" in dtype else 2
    out["billions"] = round(total / per / 1e9, 2)
    out["chatml"] = _chatml(path)
    lic = _readme_license(path)
    if lic:
        out["license"] = lic
    # A Hugging Face cache folder: name it by its repo.
    m = re.search(r"models--([^/\\]+)--([^/\\]+)[/\\]snapshots", str(path))
    if m:
        out["id"] = f"{m.group(1)}/{m.group(2)}"
    return out


def _chatml(path: Path) -> bool:
    try:
        t = json.loads((path / "tokenizer_config.json").read_text(encoding="utf-8"))
        return "<|im_start|>" in str(t.get("chat_template", "")) or (path / "chat_template.jinja").exists() and \
            "<|im_start|>" in (path / "chat_template.jinja").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return False


def _readme_license(path: Path) -> str:
    try:
        head = (path / "README.md").read_text(encoding="utf-8", errors="replace")[:2000]
    except OSError:
        return ""
    m = re.search(r"^license:\s*([\w.\-]+)", head, re.M)
    return m.group(1) if m else ""


def inspect_hf(repo: str, token: str = "") -> dict:
    """A Hugging Face model id: size, family and license from the Hub's API (nothing is downloaded)."""
    if not re.fullmatch(r"[A-Za-z0-9][\w.\-]*/[\w.\-]+", repo):
        raise ValueError("A Hugging Face id looks like organisation/model, e.g. Qwen/Qwen3-1.7B.")
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        r = httpx.get(HF_API + repo, timeout=20, headers=headers, follow_redirects=True)
    except httpx.HTTPError as e:
        raise ValueError(f"Couldn't reach Hugging Face: {e}")
    if r.status_code in (401, 404):
        raise ValueError(f"Hugging Face has no public model called {repo}.")
    r.raise_for_status()
    d = r.json()
    files = [s.get("rfilename", "") for s in d.get("siblings", [])]
    params = (d.get("safetensors") or {}).get("total")
    card = d.get("cardData") or {}
    out = {"id": repo, "path": "", "billions": round(params / 1e9, 2) if params else None,
           "model_type": (d.get("config") or {}).get("model_type", ""), "license": card.get("license", ""),
           "gated": bool(d.get("gated")), "gguf_only": False, "warnings": [], "source": "huggingface",
           "chatml": "<|im_start|>" in str(((d.get("config") or {}).get("tokenizer_config") or {}).get("chat_template", ""))}
    if not any(f.endswith(".safetensors") for f in files):
        if any(f.endswith(".gguf") for f in files):
            out["gguf_only"] = True
            out["warnings"].append("This repository only has GGUF files. Trainers need the original weights: try the "
                                   "same model without -GGUF in its name.")
        else:
            out["warnings"].append("This repository has no .safetensors weights.")
    if out["gated"]:
        out["warnings"].append("This model is gated: accept its license on huggingface.co and log in with "
                               "`hf auth login` on this computer before training.")
    if params is None and not out["gguf_only"]:
        m = re.search(r"(\d+(?:\.\d+)?)\s*[bB]\b", repo.split("/")[-1].replace("-", " "))
        if m:
            out["billions"] = float(m.group(1))
    return out


def local_models(extra: list[Path] = ()) -> list[dict]:
    """Models already on this computer: the Hugging Face cache and Omega's own models folder."""
    found = []
    cache = hf_cache()
    if cache.exists():
        for repo in sorted(cache.glob("models--*")):
            snaps = sorted((repo / "snapshots").glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
            for s in snaps[:1]:
                try:
                    found.append(inspect_local(s))
                except (ValueError, OSError):
                    continue
    for base in extra:
        if base.exists():
            for p in sorted(base.iterdir()):
                if p.is_dir():
                    try:
                        found.append(inspect_local(p))
                    except (ValueError, OSError):
                        continue
    return [f for f in found if not f["gguf_only"]]


def browse(path: str, kind: str) -> dict:
    """List a folder for the picker: folders, plus .json/.jsonl files (data) or model folders (model)."""
    p = Path(path).expanduser() if path else Path.home()
    if p.is_file():
        p = p.parent
    if not p.is_dir():
        raise ValueError("That folder doesn't exist.")
    entries = []
    try:
        items = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
    except PermissionError:
        raise ValueError("Omega can't read that folder.")
    for e in items:
        if e.name.startswith("."):
            continue
        try:
            if e.is_dir():
                is_model = kind == "model" and (e / "config.json").exists() and any(
                    f.suffix == ".safetensors" for f in e.iterdir() if f.is_file())
                entries.append({"name": e.name, "path": str(e), "dir": True, "model": is_model})
            elif kind == "data" and e.suffix.lower() in DATA_EXT:
                entries.append({"name": e.name, "path": str(e), "dir": False, "size": e.stat().st_size})
            elif kind == "model" and e.suffix == ".gguf":
                entries.append({"name": e.name, "path": str(e), "dir": False, "gguf": True, "size": e.stat().st_size})
        except OSError:
            continue
    parent = str(p.parent) if p.parent != p else ""
    is_model = kind == "model" and (p / "config.json").exists()
    return {"path": str(p), "parent": parent, "entries": entries[:500], "home": str(Path.home()), "here_is_model": is_model}
