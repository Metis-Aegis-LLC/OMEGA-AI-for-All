"""The two trainers behind one interface. Omega never imports a trainer: each lives in its own environment and
runs as a separate process, driven by a config file and read through its output. Adding a third backend means
one more class here.

  is_installed()                       -> bool
  install(hw, log)                     -> what was installed (versions, the device check)
  supports(hw, model, method, kind)    -> (bool, reason)
  build_config(job, run_dir)           -> the backend-native config file
  command(config, run_dir)             -> the command that trains (the driver launches it)
  parse_progress(line)                 -> {step, total, loss, lr, epoch, eta} or None
  export(run_dir, fmt, log)            -> the exported path (lora | merged | gguf), shared code in export.py

Licenses: Unsloth's library is Apache-2.0 (its unsloth-zoo dependency LGPL-3.0); LLaMA-Factory is Apache-2.0.
Unsloth Studio (AGPL-3.0) is never installed or used.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import yaml

from . import env as E
from . import recommend as R

RUNNERS = Path(__file__).parent / "runners"
PROGRESS = "OMEGA_PROGRESS "


class Adapter:
    name = ""
    label = ""
    license = ""
    home_url = ""

    def __init__(self, root: Path):
        self.root = root                       # Omega's data/train
        self.dir = root / "backends" / self.name
        self.venv = self.dir / "venv"
        self.state_file = self.dir / "installed.json"

    # ---- install ------------------------------------------------------------------------------------------

    def info(self) -> dict:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def is_installed(self) -> bool:
        return bool(self.info().get("ok")) and E.venv_python(self.venv).exists()

    @property
    def python(self) -> Path:
        return E.venv_python(self.venv)

    def packages(self, plan: dict) -> list[str]:
        raise NotImplementedError

    def extra_pins(self, plan: dict) -> list[str]:
        return []

    def install(self, hw: dict, log) -> dict:
        tools = self.root / "tools"
        self.dir.mkdir(parents=True, exist_ok=True)
        need = 15 if hw["kind"] in ("amd", "nvidia") else 6
        free = E.disk_free_gib(self.dir)
        if free < need:
            raise E.InstallError(f"Only {free} GB free where Omega keeps its data; installing {self.label} needs about {need} GB.")
        plan = E.torch_plan(hw)
        log(f"{E.now()}  Installing {self.label} ({self.license}) into its own environment: {self.venv}")
        uv = E.ensure_uv(tools, log)
        py = E.make_venv(uv, self.venv, tools, log)
        pins = E.install_torch(uv, py, plan, tools, log)
        log("Pinned: " + ", ".join(pins))
        names = {re.split(r"[=<> @;\[]", p, 1)[0].lower() for p in pins}
        extra = [p for p in self.extra_pins(plan) if re.split(r"[=<> @;\[]", p, 1)[0].lower() not in names]
        E.pip_install(uv, py, self.packages(plan) + E.EXTRAS, tools, log, pins, plan, extra)
        log("Checking the GPU from the new environment")
        chk = E.check(py, self.name, log)
        state = {"ok": bool(chk.get("ok")), "backend": self.name, "installed_at": E.now(), "torch_plan": plan,
                 "check": chk, "versions": E.versions(uv, py, tools)}
        self.state_file.write_text(json.dumps(state, indent=2), encoding="utf-8")
        if not chk.get("ok"):
            raise E.InstallError(f"{self.label} installed, but the check failed: {chk.get('error', 'no detail')}")
        if plan["device"] != "cpu" and chk.get("device") == "cpu":
            log(f"Warning: PyTorch can't see the GPU from this environment ({plan['what']}); training would use the processor.")
        return state

    # ---- what it can do ---------------------------------------------------------------------------------------

    def supports(self, hw: dict, model: dict, method: str, kind: str = "sft") -> tuple[bool, str]:
        ok, why = R.backend_support(hw, self.name)
        if not ok:
            return ok, why
        if model.get("gguf_only"):
            return False, "This model is GGUF only. Trainers need the original weights (a folder of .safetensors)."
        meth = R.methods_for(hw, self.name).get(method)
        if not meth or not meth["ok"]:
            return False, meth["why"] if meth else f"Unknown method {method}."
        check = self.info().get("check") or {}
        if method == "qlora" and check and not check.get("bnb_4bit"):
            return False, "4-bit loading didn't work in this trainer's install check; use LoRA."
        b = model.get("billions")
        if b and meth["max_b"] and b > meth["max_b"] * 1.15:
            return False, (f"A {b:g}B model needs ≈ {R.need_gib(b, method)} GB with {meth['label']}; this machine has "
                           f"≈ {R.usable_memory_gib(hw)} GB for training.")
        return True, why

    # ---- running ---------------------------------------------------------------------------------------------

    def build_config(self, job: dict, run_dir: Path) -> Path:
        raise NotImplementedError

    def command(self, config: Path, run_dir: Path) -> list[str]:
        raise NotImplementedError

    def env(self, job: dict) -> dict:
        out = {"PYTHONNOUSERSITE": "1", "HF_HUB_DISABLE_XET": "1", "TOKENIZERS_PARALLELISM": "false",
               "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8",
               # Unsloth compiles helper modules once; keep them with the trainer, shared by every run.
               "UNSLOTH_COMPILE_LOCATION": str(self.root / "unsloth_compiled_cache")}
        plan = self.info().get("torch_plan") or {}
        if plan.get("device") == "cpu" and "OMP_NUM_THREADS" not in os.environ:
            # Only the CPUs this process may use (containers and CI often allow fewer than the machine has);
            # more threads than that makes CPU training many times slower.
            usable = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
            out["OMP_NUM_THREADS"] = out["MKL_NUM_THREADS"] = str(max(1, usable))
        if plan.get("device") == "rocm" and plan.get("gfx") in ("gfx1101", "gfx1102", "gfx1150", "gfx1151", "gfx1200"):
            out["TORCH_ROCM_AOTRITON_ENABLE_EXPERIMENTAL"] = "1"  # LLaMA-Factory's README: fast attention on these
        return out

    def parse_progress(self, line: str) -> dict | None:
        """Our runners print OMEGA_PROGRESS {json}; the Hugging Face trainer prints {'loss': ...} dicts."""
        at = line.find(PROGRESS)  # a progress bar may share the line
        if at >= 0:
            try:
                return json.loads(line[at + len(PROGRESS):])
            except ValueError:
                return None
        return None

    def progress_file(self, run_dir: Path) -> Path | None:
        return None

    def adapter_dir(self, run_dir: Path) -> Path:
        return run_dir / "adapter"


# ---- Unsloth ---------------------------------------------------------------------------------------------------

class Unsloth(Adapter):
    name = "unsloth"
    label = "Unsloth"
    license = "Apache-2.0"
    home_url = "https://github.com/unslothai/unsloth"

    def packages(self, plan):
        if plan["device"] == "rocm":
            return ["unsloth[amd]", "bitsandbytes"]
        return ["unsloth"]

    def extra_pins(self, plan):
        # Unsloth's AMD guide: keep the CUDA builds of triton and xformers out of a ROCm environment.
        if plan["device"] == "rocm":
            return ["triton ; sys_platform == 'never'", "xformers ; sys_platform == 'never'"]
        return []

    def build_config(self, job, run_dir):
        cfg = {k: job[k] for k in ("method", "epochs", "learning_rate", "lora_rank", "lora_alpha", "batch_size",
                                   "grad_accum", "max_seq_len", "seed", "save_steps")}
        cfg.update(model=job["model_path"] or job["model"], train_file=str(run_dir / "data" / "train.jsonl"), output_dir=str(run_dir / "checkpoints"),
                   adapter_dir=str(self.adapter_dir(run_dir)), resume=bool(job.get("resume")),
                   bf16=bool((self.info().get("check") or {}).get("bf16")))
        p = run_dir / "unsloth-job.json"
        p.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
        return p

    def command(self, config, run_dir):
        return [str(self.python), str(RUNNERS / "unsloth_sft.py"), str(config)]


# ---- LLaMA-Factory ---------------------------------------------------------------------------------------------

# LLaMA-Factory needs its own template name for each model family (its README: use the same template for
# training and chat). Matched against the model's config.json model_type and name.
LF_TEMPLATES = [
    (r"qwen3[._-]?6", "qwen3_6"), (r"qwen3[._-]?5", "qwen3_5"), (r"qwen3", "qwen3"), (r"qwen2", "qwen"),
    (r"smollm", "smollm2"), (r"llama-?4", "llama4"), (r"llama-?3|llama3", "llama3"), (r"gemma-?3|gemma3", "gemma3"),
    (r"gemma", "gemma"), (r"mistral|ministral", "mistral"), (r"phi-?4|phi4", "phi4"), (r"deepseek-?v3|deepseek3", "deepseek3"),
    (r"granite", "granite3"), (r"olmo", "olmo"), (r"glm-?4", "glm4"),
]


# Templates for thinking models. Trained with enable_thinking: false, LLaMA-Factory puts the empty
# <think></think> block in the prompt (not learned), exactly where the model's own chat template puts it when
# thinking is off, which is how Omega asks. The *_nothink templates leave it out, and the model then learns
# answers that start in a place it never sees at inference (measured: 1 of 10 held-out answers kept the
# format, against 10 of 10 with the matching template).
LF_REASONING = {"qwen3", "qwen3_5", "qwen3_6"}


def lf_template(model: dict) -> str:
    """LLaMA-Factory's template for a known family; "" means leave it out, and LLaMA-Factory reads the
    model's own chat template from its tokenizer (its fallback for template: null)."""
    text = f"{model.get('model_type', '')} {model.get('id', '')}".lower()
    for rx, name in LF_TEMPLATES:
        if re.search(rx, text):
            return name
    return ""


class LlamaFactory(Adapter):
    name = "llamafactory"
    label = "LLaMA-Factory"
    license = "Apache-2.0"
    home_url = "https://github.com/hiyouga/LlamaFactory"
    VERSION = "0.9.5"

    def packages(self, plan):
        pk = [f"llamafactory=={self.VERSION}"]
        if plan["device"] in ("cuda", "rocm"):
            pk.append("bitsandbytes")
        return pk

    def build_config(self, job, run_dir):
        data_dir = run_dir / "data"
        pref = job.get("kind") in R.PREFERENCE
        info = {"omega_train": {"file_name": "train.lf.jsonl", "formatting": "sharegpt", "ranking": pref,
                                "columns": {"messages": "messages", **({"chosen": "chosen", "rejected": "rejected"} if pref else {})},
                                "tags": {"role_tag": "role", "content_tag": "content", "user_tag": "user",
                                         "assistant_tag": "assistant", "system_tag": "system"}}}
        (data_dir / "dataset_info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
        # LLaMA-Factory's preference rows carry chosen/rejected as assistant messages.
        with open(data_dir / "train.jsonl", encoding="utf-8") as src, open(data_dir / "train.lf.jsonl", "w", encoding="utf-8") as dst:
            for line in src:
                r = json.loads(line)
                if pref:
                    r = {"messages": r["messages"], "chosen": {"role": "assistant", "content": r["chosen"]},
                         "rejected": {"role": "assistant", "content": r["rejected"]}}
                dst.write(json.dumps(r, ensure_ascii=False) + "\n")
        check = self.info().get("check") or {}
        method = job["method"]
        cfg = {"model_name_or_path": job["model_path"] or job["model"], "trust_remote_code": False,
               "stage": {"dpo": "dpo", "orpo": "dpo"}.get(job.get("kind", "sft"), "sft"), "do_train": True,
               "finetuning_type": "full" if method == "full" else "lora",
               "dataset": "omega_train", "dataset_dir": str(data_dir),
               "cutoff_len": job["max_seq_len"], "overwrite_cache": True, "preprocessing_num_workers": 1,
               "dataloader_num_workers": 0, "output_dir": str(run_dir / "checkpoints"), "logging_steps": 1,
               "save_steps": job["save_steps"], "save_total_limit": 2, "plot_loss": False, "overwrite_output_dir": not job.get("resume"),
               "save_only_model": False, "report_to": "none", "per_device_train_batch_size": job["batch_size"],
               "gradient_accumulation_steps": job["grad_accum"], "learning_rate": job["learning_rate"],
               "num_train_epochs": float(job["epochs"]), "lr_scheduler_type": "cosine", "warmup_ratio": 0.1,
               "seed": job["seed"], "gradient_checkpointing": True}
        template = job.get("template") or lf_template(job["model_info"])
        if template:
            cfg["template"] = template
            if template in LF_REASONING:
                cfg["enable_thinking"] = False
        if method != "full":
            cfg.update(lora_rank=job["lora_rank"], lora_alpha=job["lora_alpha"], lora_target="all", lora_dropout=0.0)
        if method == "qlora":
            cfg.update(quantization_bit=4, quantization_method="bnb", double_quantization=False)
        if job.get("kind") == "orpo":
            cfg.update(pref_loss="orpo", pref_beta=0.1)
        elif job.get("kind") == "dpo":
            cfg.update(pref_loss="sigmoid", pref_beta=0.1)
        if check.get("device") == "cuda" or check.get("device") == "mps":
            cfg["bf16" if check.get("bf16") else "fp16"] = True
        if job.get("resume"):
            cfg["resume_from_checkpoint"] = True
        p = run_dir / "llamafactory-train.yaml"
        p.write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True), encoding="utf-8")
        return p

    def command(self, config, run_dir):
        if (self.info().get("torch_plan") or {}).get("device") == "cpu":
            return [str(self.python), str(RUNNERS / "lf_cpu.py"), str(config)]   # float32: see lf_cpu.py
        return [str(E.venv_bin(self.venv, "llamafactory-cli")), "train", str(config)]

    def env(self, job):
        return {**super().env(job), "DISABLE_VERSION_CHECK": "0", "GRADIO_ANALYTICS_ENABLED": "False",
                "LLAMAFACTORY_VERBOSITY": "INFO"}

    def progress_file(self, run_dir):
        return run_dir / "checkpoints" / "trainer_log.jsonl"

    def parse_progress(self, line):
        got = super().parse_progress(line)
        if got:
            return got
        if line.startswith("{") and "current_steps" in line:
            try:
                d = json.loads(line)
            except ValueError:
                return None
            if "loss" not in d:
                return None
            return {"step": d.get("current_steps"), "total": d.get("total_steps"), "loss": d.get("loss"),
                    "lr": d.get("lr"), "epoch": d.get("epoch"), "eta": _secs(d.get("remaining_time"))}
        return None

    def adapter_dir(self, run_dir):
        return run_dir / "checkpoints"


def _secs(hms) -> float | None:
    if not isinstance(hms, str) or ":" not in hms:
        return None
    try:
        parts = [float(x) for x in hms.split(":")]
    except ValueError:
        return None
    total = 0.0
    for p in parts:
        total = total * 60 + p
    return total


BACKENDS = {"unsloth": Unsloth, "llamafactory": LlamaFactory}


def get(name: str, root: Path) -> Adapter:
    if name not in BACKENDS:
        raise KeyError(name)
    return BACKENDS[name](root)


def ago(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))
