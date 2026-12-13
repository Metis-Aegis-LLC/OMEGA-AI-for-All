"""Base model against trained model on the held-out rows (split off before training, never trained on), run
with a trainer's own Python: python compare.py compare-job.json.

For each held-out row (up to `max_rows`): both models answer the same prompt (greedy, so it's repeatable), next
to the answer in the data. Over all held-out rows (up to `max_loss_rows`): the average loss on the reference
answers, for base and trained. A lower held-out loss means the model learned something that carries over to
rows it never saw. Writes compare.json. Part of Omega Lab, AGPL-3.0."""
import json
import math
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import chat_text, device_name, encode, ensure_template, read_jsonl, say  # noqa: E402

job = json.load(open(sys.argv[1], encoding="utf-8"))
import torch  # noqa: E402
from transformers import AutoModelForCausalLM, AutoTokenizer  # noqa: E402

dev = device_name()
rows = read_jsonl(job["heldout"])
tok = AutoTokenizer.from_pretrained(job["tokenizer"])
ensure_template(tok)
dtype = torch.float32 if dev == "cpu" else (torch.bfloat16 if job.get("bf16") else torch.float16)


def load(path):
    kw = {"dtype": dtype, "low_cpu_mem_usage": True}
    if job.get("four_bit"):
        from transformers import BitsAndBytesConfig
        kw["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                                       bnb_4bit_compute_dtype=dtype)
        kw["device_map"] = {"": 0}
    m = AutoModelForCausalLM.from_pretrained(path, **kw)
    if not job.get("four_bit"):
        m = m.to(dev)
    m.eval()
    return m


def answer(model, msgs):
    text = chat_text(tok, msgs, add_generation_prompt=True)
    ids = tok(text, return_tensors="pt", add_special_tokens=False).to(model.device)
    with torch.no_grad():
        out = model.generate(**ids, max_new_tokens=job["max_new_tokens"], do_sample=False, pad_token_id=tok.pad_token_id)
    return tok.decode(out[0][ids["input_ids"].shape[1]:], skip_special_tokens=True).strip()


def loss(model, msgs):
    e = encode(tok, msgs, job["max_seq_len"])
    n = sum(1 for l in e["labels"] if l != -100)
    if not n:
        return None, 0
    ids = torch.tensor([e["input_ids"]], device=model.device)
    lab = torch.tensor([e["labels"]], device=model.device)
    with torch.no_grad():
        out = model(input_ids=ids, labels=lab)
    return float(out.loss), n


def ref_msgs(r):
    if "chosen" in r:
        return r["messages"] + [{"role": "assistant", "content": r["chosen"]}]
    return r["messages"]


def run(model, label):
    t = time.time()
    answers = []
    for i, r in enumerate(rows[: job["max_rows"]]):
        msgs = ref_msgs(r)
        answers.append(answer(model, msgs[:-1]))
        say("OMEGA_PROGRESS", {"phase": f"comparing ({label})", "step": i + 1, "total": min(len(rows), job["max_rows"])})
    tot, toks = 0.0, 0
    for r in rows[: job["max_loss_rows"]]:
        l, n = loss(model, ref_msgs(r))
        if l is not None and math.isfinite(l):
            tot += l * n
            toks += n
    return answers, (tot / toks if toks else None), round(time.time() - t, 1)


out = {"rows": [], "device": dev, "heldout": len(rows)}
if job.get("adapter"):
    from peft import PeftModel
    model = PeftModel.from_pretrained(load(job["base"]), job["adapter"])
    with model.disable_adapter():
        base_answers, base_loss, base_s = run(model, "base")
    trained_answers, trained_loss, trained_s = run(model, "trained")
else:  # a full fine-tune: two separate models, one at a time
    m = load(job["base"])
    base_answers, base_loss, base_s = run(m, "base")
    del m
    if dev == "cuda":
        torch.cuda.empty_cache()
    m = load(job["trained"])
    trained_answers, trained_loss, trained_s = run(m, "trained")
for i, r in enumerate(rows[: job["max_rows"]]):
    msgs = ref_msgs(r)
    out["rows"].append({"prompt": msgs[:-1], "reference": msgs[-1]["content"], "base": base_answers[i],
                        "trained": trained_answers[i]})
out.update(base_loss=base_loss, trained_loss=trained_loss, seconds={"base": base_s, "trained": trained_s},
           loss_rows=min(len(rows), job["max_loss_rows"]))
with open(job["out"], "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=2)
say("OMEGA_COMPARED", {"base_loss": base_loss, "trained_loss": trained_loss})
