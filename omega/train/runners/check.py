"""Install check, run with a trainer's own Python: is PyTorch on the GPU, does a small matmul work, is bf16
there, does 4-bit loading (bitsandbytes) work, and which backend version is installed.
Prints one line: OMEGA_CHECK {json}. Part of Omega Lab (AGPL-3.0); it only imports the trainer's libraries."""
import json
import sys
import time
import warnings

warnings.filterwarnings("ignore")
out = {"ok": False, "backend": sys.argv[1] if len(sys.argv) > 1 else "", "python": sys.version.split()[0]}
try:
    import torch
    out["torch"] = torch.__version__
    out["hip"] = getattr(torch.version, "hip", None) or ""
    out["cuda"] = torch.version.cuda or ""
    if torch.cuda.is_available():
        dev = "cuda"
        p = torch.cuda.get_device_properties(0)
        out["device_name"] = p.name
        out["device_mem_gib"] = round(p.total_memory / 2**30, 1)
        out["arch"] = getattr(p, "gcnArchName", "") or f"sm_{p.major}{p.minor}"
    elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
        dev, out["device_name"] = "mps", "Apple GPU (MPS)"
    else:
        dev, out["device_name"] = "cpu", "processor"
    out["device"] = dev
    t = time.time()
    a = torch.randn(1024, 1024, device=dev)
    b = (a @ a).sum().item()
    if dev == "cuda":
        torch.cuda.synchronize()
    out["matmul_ms"] = round((time.time() - t) * 1000)
    out["matmul_ok"] = b == b  # not NaN
    try:
        x = torch.ones(8, 8, device=dev, dtype=torch.bfloat16)
        out["bf16"] = bool((x @ x).float().sum().item() == 512.0) and (dev != "cuda" or torch.cuda.is_bf16_supported())
    except Exception:
        out["bf16"] = False
    out["bnb_4bit"] = False
    if dev == "cuda":
        try:
            import bitsandbytes as bnb
            from bitsandbytes.nn import Linear4bit
            lin = Linear4bit(64, 64, compute_dtype=torch.bfloat16 if out["bf16"] else torch.float16, quant_type="nf4").to(dev)
            y = lin(torch.randn(2, 64, device=dev, dtype=torch.bfloat16 if out["bf16"] else torch.float16))
            out["bnb_4bit"] = bool(torch.isfinite(y).all().item())
            out["bitsandbytes"] = bnb.__version__
        except Exception as e:
            out["bnb_error"] = f"{type(e).__name__}: {e}"[:300]
    if out["backend"] == "unsloth":
        import unsloth  # noqa: F401  (patches transformers; must import first)
        out["backend_version"] = getattr(unsloth, "__version__", "")
    elif out["backend"] == "llamafactory":
        import llamafactory
        out["backend_version"] = getattr(llamafactory, "__version__", "")
    out["ok"] = bool(out["matmul_ok"])
except Exception as e:
    out["error"] = f"{type(e).__name__}: {e}"[:600]
print("OMEGA_CHECK " + json.dumps(out), flush=True)
