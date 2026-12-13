"""Get the base model before training, run with a trainer's own Python: python fetch.py MODEL.
A folder is used as is; a Hugging Face id is downloaded into the usual Hugging Face cache (weights, tokenizer,
config only). Prints OMEGA_MODEL {"path": ..., "revision": ...}. Part of Omega Lab, AGPL-3.0."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import local_model, say  # noqa: E402

path, revision = local_model(sys.argv[1])
say("OMEGA_MODEL", {"path": path, "revision": revision})
