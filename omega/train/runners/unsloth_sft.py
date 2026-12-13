"""Supervised fine-tuning with Unsloth's library (Apache-2.0), run with Unsloth's own Python by Omega's job
driver: python unsloth_sft.py job.json. Prints OMEGA_PROGRESS lines; saves the adapter (or, for a full
fine-tune, the whole model) to adapter_dir. Part of Omega Lab, AGPL-3.0."""
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (encode, ensure_template, fail, local_model, progress_callback, read_jsonl, say)  # noqa: E402

job = json.load(open(sys.argv[1], encoding="utf-8"))

import unsloth  # noqa: E402,F401  (Unsloth must be imported before transformers)
from unsloth import FastLanguageModel  # noqa: E402
import torch  # noqa: E402
from datasets import Dataset  # noqa: E402
from transformers import DataCollatorForSeq2Seq, Trainer, TrainingArguments  # noqa: E402

path, revision = local_model(job["model"])
say("OMEGA_MODEL", {"path": path, "revision": revision})
method = job["method"]
model, tok = FastLanguageModel.from_pretrained(
    model_name=path, max_seq_length=job["max_seq_len"], dtype=None,
    load_in_4bit=method == "qlora", full_finetuning=method == "full", random_state=job["seed"])
ensure_template(tok)
if method != "full":
    model = FastLanguageModel.get_peft_model(
        model, r=job["lora_rank"], lora_alpha=job["lora_alpha"], lora_dropout=0, bias="none",
        target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
        use_gradient_checkpointing="unsloth", random_state=job["seed"])

rows = read_jsonl(job["train_file"])
enc, skipped = [], 0
for r in rows:
    e = encode(tok, r["messages"], job["max_seq_len"])
    if any(l != -100 for l in e["labels"]):
        enc.append(e)
    else:
        skipped += 1
if skipped:
    print(f"Note: {skipped} rows had no answer left after cutting to {job['max_seq_len']} tokens and were left out.", flush=True)
if not enc:
    fail(f"No row has an answer within {job['max_seq_len']} tokens. Raise the maximum length.")
say("OMEGA_DATA", {"rows": len(enc), "skipped": skipped, "tokens": sum(len(e["input_ids"]) for e in enc)})
ds = Dataset.from_list(enc)

bf16 = bool(job.get("bf16")) and torch.cuda.is_available()
steps = math.ceil(len(enc) / (job["batch_size"] * job["grad_accum"])) * job["epochs"]
warmup = max(1, int(steps * 0.1))  # a tenth of the run (transformers 5 has no warmup_ratio)
args = TrainingArguments(
    output_dir=job["output_dir"], per_device_train_batch_size=job["batch_size"],
    gradient_accumulation_steps=job["grad_accum"], num_train_epochs=job["epochs"], learning_rate=job["learning_rate"],
    lr_scheduler_type="cosine", warmup_steps=warmup, logging_steps=1, save_steps=job["save_steps"], save_total_limit=2,
    seed=job["seed"], bf16=bf16, fp16=torch.cuda.is_available() and not bf16, optim="adamw_torch",
    report_to="none", remove_unused_columns=False, dataloader_num_workers=0, weight_decay=0.01)
trainer = Trainer(model=model, args=args, train_dataset=ds,
                  data_collator=DataCollatorForSeq2Seq(tok, padding=True, label_pad_token_id=-100),
                  callbacks=[progress_callback()])
resume = job.get("resume") and any(d.startswith("checkpoint-") for d in os.listdir(job["output_dir"])) \
    if os.path.isdir(job["output_dir"]) else False
result = trainer.train(resume_from_checkpoint=True if resume else None)
os.makedirs(job["adapter_dir"], exist_ok=True)
model.save_pretrained(job["adapter_dir"])
tok.save_pretrained(job["adapter_dir"])
peak = torch.cuda.max_memory_allocated() / 2**30 if torch.cuda.is_available() else None
say("OMEGA_DONE", {"train_loss": result.training_loss, "steps": result.global_step,
                   "seconds": result.metrics.get("train_runtime"), "peak_gpu_gib": round(peak, 2) if peak else None})
