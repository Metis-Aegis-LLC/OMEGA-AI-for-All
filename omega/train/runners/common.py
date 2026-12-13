"""Shared by Omega's runner scripts (run with a trainer's own Python, never imported by Omega itself).
Part of Omega Lab, AGPL-3.0."""
import json
import os
import sys
import time

PROGRESS = "OMEGA_PROGRESS "


def say(tag: str, obj) -> None:
    # On a line of its own: a progress bar on stderr may have left the cursor mid-line.
    print(f"\n{tag} {json.dumps(obj, ensure_ascii=False)}", flush=True)


def read_jsonl(path: str) -> list:
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def local_model(model: str) -> tuple:
    """A local folder as is; a Hugging Face id is downloaded (weights, tokenizer, config only).
    Returns (path, revision or "")."""
    if os.path.isdir(model):
        return model, ""
    from huggingface_hub import snapshot_download
    print(f"Downloading {model} from Hugging Face (weights, tokenizer and config)", flush=True)
    path = snapshot_download(model, allow_patterns=["*.json", "*.safetensors", "*.model", "*.txt", "*.jinja",
                                                     "tokenizer*", "*.tiktoken", "*.py"])
    return path, os.path.basename(path.rstrip("/\\"))


def chat_text(tok, msgs: list, add_generation_prompt: bool = False) -> str:
    """The model's own chat template. Thinking is turned off where the template has the switch (Qwen3 and
    others), the same as LLaMA-Factory's *_nothink templates, so training and chat agree."""
    try:
        return tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=add_generation_prompt,
                                       enable_thinking=False)
    except TypeError:
        return tok.apply_chat_template(msgs, tokenize=False, add_generation_prompt=add_generation_prompt)


def ensure_template(tok) -> None:
    """Base models without a chat template get a plain ChatML one (what llama.cpp also falls back to)."""
    if not getattr(tok, "chat_template", None):
        tok.chat_template = ("{% for m in messages %}<|im_start|>{{ m['role'] }}\n{{ m['content'] }}<|im_end|>\n{% endfor %}"
                             "{% if add_generation_prompt %}<|im_start|>assistant\n{% endif %}")
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token


def encode(tok, msgs: list, max_len: int) -> dict:
    """input_ids and labels: only the assistant's words are learned (-100 elsewhere). Spans come from rendering
    the conversation turn by turn with the model's own template; if a template rewrites earlier turns, the last
    answer is found by its text."""
    full = chat_text(tok, msgs)
    spans = []
    for i, m in enumerate(msgs):
        if m["role"] != "assistant":
            continue
        before = chat_text(tok, msgs[:i], add_generation_prompt=True) if i else ""
        upto = chat_text(tok, msgs[:i + 1])
        if full.startswith(before) and full.startswith(upto) and len(upto) > len(before):
            spans.append((len(before), len(upto)))
    if not spans:
        last = msgs[-1]["content"]
        at = full.rfind(last)
        if at >= 0:
            spans.append((at, len(full)))
    enc = tok(full, add_special_tokens=False, return_offsets_mapping=True, truncation=True, max_length=max_len)
    labels = []
    for tid, (a, b) in zip(enc["input_ids"], enc["offset_mapping"]):
        inside = any(s <= a < e or (a == b and s <= a < e) for s, e in spans)
        labels.append(tid if inside else -100)
    return {"input_ids": enc["input_ids"], "attention_mask": [1] * len(enc["input_ids"]), "labels": labels}


def device_name() -> str:
    import torch
    if torch.cuda.is_available():
        return "cuda"
    if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        return "mps"
    return "cpu"


def progress_callback():
    from transformers import TrainerCallback

    class Progress(TrainerCallback):
        t0 = 0.0

        def on_train_begin(self, args, state, control, **kw):
            self.t0 = time.time()
            say("OMEGA_PROGRESS", {"step": state.global_step, "total": state.max_steps, "phase": "training"})

        def on_log(self, args, state, control, logs=None, **kw):
            logs = logs or {}
            if "loss" not in logs:
                return
            step, total = state.global_step, state.max_steps
            el = time.time() - self.t0
            eta = el / max(step, 1) * (total - step) if step else None
            say("OMEGA_PROGRESS", {"step": step, "total": total, "loss": round(float(logs["loss"]), 5),
                                   "lr": logs.get("learning_rate"), "epoch": round(float(logs.get("epoch", 0)), 3),
                                   "eta": round(eta) if eta is not None else None})

    return Progress()


def fail(msg: str, code: int = 2):
    print(f"OMEGA_ERROR {json.dumps(msg)}", flush=True)
    sys.exit(code)
