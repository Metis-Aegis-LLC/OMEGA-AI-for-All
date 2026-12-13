"""Merge a trained LoRA adapter into its base model and save 16-bit safetensors, run with a trainer's own
Python: python merge.py BASE ADAPTER OUT. The merge runs on the processor in 16 bits (never on a 4-bit base,
which would lose precision), so it works the same after QLoRA or LoRA. Part of Omega Lab, AGPL-3.0."""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ensure_template, say  # noqa: E402

base, adapter, out = sys.argv[1], sys.argv[2], sys.argv[3]
import torch  # noqa: E402
from peft import PeftModel  # noqa: E402
from transformers import AutoModelForCausalLM, AutoTokenizer  # noqa: E402

dtype = torch.bfloat16
try:
    cfg = json.load(open(os.path.join(base, "config.json"), encoding="utf-8"))
    if str(cfg.get("torch_dtype") or cfg.get("dtype")) == "float16":
        dtype = torch.float16
except OSError:
    pass
print(f"Loading the base model on the processor ({dtype})", flush=True)
model = AutoModelForCausalLM.from_pretrained(base, dtype=dtype, device_map={"": "cpu"}, low_cpu_mem_usage=True)
model = PeftModel.from_pretrained(model, adapter)
print("Merging the adapter", flush=True)
model = model.merge_and_unload()
model.save_pretrained(out, safe_serialization=True, max_shard_size="5GB")
tok = AutoTokenizer.from_pretrained(adapter if os.path.exists(os.path.join(adapter, "tokenizer_config.json")) else base)
ensure_template(tok)
tok.save_pretrained(out)
say("OMEGA_MERGED", {"path": out})
