"""Which trainer, which method, and how big a model this machine can train.

The memory rules are the handoff's starting heuristics, shown on the page with "≈". They are rough: context
length and batch size move them a lot. Measured peaks from real runs are kept with each run (meta.json) so
they can be calibrated.
"""
from __future__ import annotations

from .hardware import usable_memory_gib

# GiB per billion parameters, and fixed overhead (activations, optimizer state of the adapter, CUDA/ROCm context).
METHODS = {
    "qlora": {"label": "QLoRA (4-bit base)", "per_b": 0.7, "overhead": 3.0,
              "about": "Least memory: the base model is loaded in 4 bits and a small adapter is trained."},
    "lora": {"label": "LoRA (16-bit base)", "per_b": 2.25, "overhead": 3.0,
             "about": "A small adapter on a 16-bit base. A little better quality than QLoRA; about three times the memory."},
    "full": {"label": "Full fine-tune", "per_b": 16.0, "overhead": 4.0,
             "about": "Every weight changes (16-bit, Adam). Needs a lot of memory; rarely needed."},
}

# Sizes people actually find on Hugging Face, in billions of parameters.
SIZES = [0.135, 0.36, 0.5, 0.6, 1.0, 1.5, 1.7, 3.0, 4.0, 7.0, 8.0, 12.0, 14.0, 24.0, 27.0, 32.0, 70.0, 72.0, 110.0]

# Small, permissively licensed models that both trainers and llama.cpp support, to start from.
STARTERS = [
    {"id": "HuggingFaceTB/SmolLM2-135M-Instruct", "b": 0.135, "license": "Apache-2.0",
     "about": "Tiny. Trains in minutes even on a processor: good for a first test of the whole flow."},
    {"id": "Qwen/Qwen3-0.6B", "b": 0.6, "license": "Apache-2.0", "about": "Small and quick; learns a style or format well."},
    {"id": "Qwen/Qwen3-1.7B", "b": 1.7, "license": "Apache-2.0", "about": "A good first real model for most machines."},
    {"id": "Qwen/Qwen3-4B", "b": 4.0, "license": "Apache-2.0", "about": "Noticeably smarter; needs about 6 GB for QLoRA."},
    {"id": "Qwen/Qwen3-8B", "b": 8.0, "license": "Apache-2.0", "about": "Strong all-rounder; about 9 GB for QLoRA."},
    {"id": "Qwen/Qwen3-14B", "b": 14.0, "license": "Apache-2.0", "about": "For machines with 16 GB or more for training."},
    {"id": "Qwen/Qwen3-32B", "b": 32.0, "license": "Apache-2.0", "about": "Big: Strix Halo or a 32 GB+ card."},
]

PREFERENCE = ("dpo", "orpo")  # training kinds that only LLaMA-Factory offers here

# AMD targets AMD itself builds PyTorch for (repo.amd.com/rocm/whl-multi-arch), and the ones it lists for Unsloth.
AMD_TORCH = {"gfx1010", "gfx1011", "gfx1012", "gfx1030", "gfx1031", "gfx1032", "gfx1033", "gfx1034", "gfx1035",
             "gfx1036", "gfx1100", "gfx1101", "gfx1102", "gfx1103", "gfx1150", "gfx1151", "gfx1152", "gfx1153",
             "gfx1200", "gfx1201", "gfx908", "gfx90a", "gfx942", "gfx950"}
AMD_UNSLOTH_LISTED = {"gfx1100", "gfx1101", "gfx1102", "gfx1150", "gfx1151", "gfx1152", "gfx1200", "gfx1201",
                      "gfx90a", "gfx942", "gfx950"}


def overhead_gib(billions: float, method: str) -> float:
    """The handoff's fixed 2-4 GB is for models of a billion parameters and up (activations, optimizer state,
    CUDA/ROCm context). Small models need far less: SmolLM2-135M peaked at 0.93 GB of GPU memory (1.65 GB for
    the whole process) for LoRA on a Radeon 780M. So below 1B it shrinks to 1 GB + 2 GB per billion; at 1B
    and above it is the handoff's figure unchanged."""
    m = METHODS[method]
    return min(m["overhead"], 1.0 + 2.0 * billions)


def need_gib(billions: float, method: str) -> float:
    return round(billions * METHODS[method]["per_b"] + overhead_gib(billions, method), 1)


def max_size(memory_gib: float, method: str) -> float:
    """Largest common model size (billions) that fits, or 0."""
    fits = [s for s in SIZES if need_gib(s, method) <= memory_gib]
    return fits[-1] if fits else 0.0


def _gpu(hw: dict) -> dict | None:
    return hw["gpus"][hw["primary"]] if hw.get("primary") is not None else None


def backend_support(hw: dict, backend: str) -> tuple[bool, str]:
    """Can this backend train on this machine at all? (yes/no, one line why)."""
    g, kind, os_name = _gpu(hw), hw["kind"], hw["os"]
    if backend == "unsloth":
        if kind == "nvidia":
            return True, "Unsloth supports NVIDIA cards on Linux and Windows."
        if kind == "amd":
            if os_name == "macOS":
                return False, "No ROCm on macOS."
            arch = g["arch"] if g else ""
            if arch in AMD_UNSLOTH_LISTED:
                return True, f"AMD lists {arch} as supported by Unsloth (ROCm 7.14, PyTorch 2.12)."
            if arch in AMD_TORCH:
                return True, (f"AMD builds PyTorch for {arch}, but doesn't list it for Unsloth: it should work, and the "
                              "install checks it.")
            return False, f"AMD doesn't build PyTorch for {arch or 'this GPU'}."
        if kind == "apple":
            return False, "Unsloth's library doesn't train on Apple Silicon; LLaMA-Factory does."
        return False, "Unsloth needs an NVIDIA or AMD graphics card."
    if backend == "llamafactory":
        if kind in ("nvidia", "apple"):
            return True, "LLaMA-Factory supports this machine's GPU."
        if kind == "amd":
            arch = g["arch"] if g else ""
            if arch in AMD_TORCH and os_name != "macOS":
                return True, f"LLaMA-Factory runs on AMD's PyTorch build for {arch}."
            return False, f"AMD doesn't build PyTorch for {arch or 'this GPU'}."
        return True, "Runs on the processor: fine for tiny models, very slow for anything else."
    return False, "Unknown trainer."


def methods_for(hw: dict, backend: str) -> dict[str, dict]:
    """Per method: available?, the largest model, the memory rule, and why."""
    mem = usable_memory_gib(hw)
    kind = hw["kind"]
    out = {}
    for name, m in METHODS.items():
        ok, why = True, m["about"]
        if name == "qlora":
            if kind in ("apple", "cpu"):
                ok, why = False, "4-bit loading (bitsandbytes) needs an NVIDIA or AMD GPU."
            elif kind == "amd":
                why = m["about"] + " On AMD it depends on bitsandbytes' ROCm build; the trainer's install checks it."
        if name == "full" and kind == "cpu":
            ok, why = False, "Not on a processor."
        out[name] = {"label": m["label"], "ok": ok, "why": why, "max_b": max_size(mem, name) if ok else 0.0,
                     "rule": f"≈ {m['per_b']} GB per billion parameters + {m['overhead']:g} GB (less below 1B)"}
    return out


def recommend(hw: dict, kind: str = "sft", installed: dict | None = None) -> dict:
    """Both backends with their verdict, and which one to use, with a one-line reason."""
    installed = installed or {}
    mem = usable_memory_gib(hw)
    backends = {}
    for b in ("unsloth", "llamafactory"):
        ok, why = backend_support(hw, b)
        ms = methods_for(hw, b)
        check = installed.get(b, {}).get("check") or {}
        if check and not check.get("bnb_4bit", True):
            ms["qlora"].update(ok=False, max_b=0.0, why="bitsandbytes' 4-bit loading didn't work in the install check.")
        if b == "unsloth" and kind in PREFERENCE:
            ok, why = False, "DPO and ORPO are offered through LLaMA-Factory here."
        best = next((m for m in ("qlora", "lora", "full") if ms[m]["ok"] and ms[m]["max_b"] > 0), None)
        backends[b] = {"ok": ok, "why": why, "methods": ms, "method": best}
    if kind in PREFERENCE:
        pick, why = "llamafactory", "DPO, ORPO and other preference training come from LLaMA-Factory."
    elif hw["kind"] in ("amd", "nvidia") and backends["unsloth"]["ok"]:
        pick = "unsloth"
        why = ("Unsloth has official AMD support and uses less memory." if hw["kind"] == "amd"
               else "Unsloth trains about twice as fast in less memory on NVIDIA.")
    elif backends["llamafactory"]["ok"]:
        pick = "llamafactory"
        why = {"apple": "LLaMA-Factory trains on Apple Silicon (MPS); Unsloth's library doesn't.",
               "cpu": "No supported GPU: LLaMA-Factory can train tiny models on the processor."}.get(
            hw["kind"], "LLaMA-Factory supports this machine.")
    else:
        pick, why = None, "Neither trainer supports this machine's GPU."
    best_method = backends[pick]["method"] if pick else None
    largest = backends[pick]["methods"][best_method]["max_b"] if pick and best_method else 0.0
    starters = [s for s in STARTERS if s["b"] <= max(largest, 0.135)]
    return {"memory_gib": mem, "backend": pick, "why": why, "backends": backends, "kind": kind,
            "cpu_only": hw["kind"] == "cpu", "starters": starters,
            "starter": (starters[-2] if len(starters) > 2 else starters[-1])["id"] if starters else ""}
