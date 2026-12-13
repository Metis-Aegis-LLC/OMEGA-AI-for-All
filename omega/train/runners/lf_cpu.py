"""LLaMA-Factory on the processor alone, run with LLaMA-Factory's own Python:  python lf_cpu.py train.yaml

LLaMA-Factory loads the base model with torch_dtype="auto", so a model stored in bfloat16 (most of them) stays
in bfloat16 even with no GPU. CPUs without native bfloat16 emulate it, and training then runs about 100 times
slower (measured on GitHub's runners: 1.5 s against 140-230 s per step for the same job, depending on the
host). Even a CPU with native bfloat16 (a Ryzen 7 8840U, AVX-512) was faster in float32: 112 s against 146 s for
the same 3 steps. So this asks Transformers for float32, then hands over to LLaMA-Factory's own training entry
point, unchanged. GPUs don't use this file."""
import sys

import torch
from transformers import modeling_utils

_load = modeling_utils.PreTrainedModel.from_pretrained.__func__


def _float32(cls, *args, **kwargs):
    for key in ("torch_dtype", "dtype"):
        if kwargs.get(key) in (None, "auto"):
            kwargs.pop(key, None)
    kwargs["dtype"] = torch.float32
    return _load(cls, *args, **kwargs)


modeling_utils.PreTrainedModel.from_pretrained = classmethod(_float32)

if __name__ == "__main__":
    from llamafactory.train.tuner import run_exp

    sys.argv = [sys.argv[0]] + sys.argv[1:]   # read_args() takes the .yaml from argv[1]
    run_exp()
