"""Installing a trainer: each backend gets its own Python environment under Omega's data folder, so its
dependencies never touch Omega's and the two trainers never fight over versions.

Omega fetches uv (Astral's Python installer, MIT/Apache-2.0; pinned version, checked against its published
SHA-256). uv brings its own Python, so this works the same in the desktop app, on a machine without Python,
and on Windows. The PyTorch build is picked from the hardware probe:

  AMD GPU AMD builds for   AMD's own index (repo.amd.com/rocm/whl-multi-arch), torch[device-gfxNNNN] 2.12.0 +
                           ROCm 7.14: the build AMD validates Unsloth with. ROCm comes inside the wheels, so no
                           system ROCm is needed.
  NVIDIA                   PyTorch's CUDA 12.6 build (CUDA 13.0 when the driver supports it, for new cards).
  Apple Silicon            PyTorch from PyPI (Metal / MPS).
  No usable GPU            PyTorch's CPU build.

Then the backend from PyPI, with PyTorch pinned so the backend can't swap it for another build (Unsloth's own
advice), plus what the export and checks need (gguf, sentencepiece, protobuf). Everything is logged.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path

import httpx

UV_VERSION = "0.13.15"
UV_SHA256 = {
    "uv-aarch64-apple-darwin.tar.gz": "fd5de59c5e2bb987ee79ecfc4176973a0ad0befa8a8833e2dbf09a17678a6c21",
    "uv-aarch64-pc-windows-msvc.zip": "3992b7145b046670430ef0b7797c6df30072f934c944cc3cd0ef67630eef2055",
    "uv-aarch64-unknown-linux-gnu.tar.gz": "9c7ffc5ef480251577f6388ef1c09b5d717a61df5b23bdbd03ebf63ee9102767",
    "uv-x86_64-apple-darwin.tar.gz": "75e3ab5a3697d6dcc63c1a164d22e1737b7f3d14f81ee0a139eae6727f95def5",
    "uv-x86_64-pc-windows-msvc.zip": "acd56d3aa1f34368c52f7f5d3230abdf3e17f43247c396c0096821f5219b5c6c",
    "uv-x86_64-unknown-linux-gnu.tar.gz": "0bfe1e1319fcf977189b2cae1e39de6525f9412714a580b5c6d209d03e7dceab",
}
PYTHON = "3.12"
AMD_INDEX = "https://repo.amd.com/rocm/whl-multi-arch/"
PYPI = "https://pypi.org/simple"
TORCH = "2.12.1"            # PyPI / CUDA / CPU builds
AMD_TORCH = ("2.12.0+rocm7.14.0", "0.27.0+rocm7.14.0", "2.11.0+rocm7.14.0")  # torch, torchvision, torchaudio
EXTRAS = ["gguf>=0.17", "sentencepiece", "protobuf", "safetensors", "psutil"]


class InstallError(Exception):
    pass


def uv_asset() -> str:
    m = platform.machine().lower()
    arch = "aarch64" if m in ("arm64", "aarch64") else "x86_64"
    system = platform.system()
    if system == "Darwin":
        return f"uv-{arch}-apple-darwin.tar.gz"
    if system == "Windows":
        return f"uv-{arch}-pc-windows-msvc.zip"
    return f"uv-{arch}-unknown-linux-gnu.tar.gz"


def uv_path(tools: Path) -> Path:
    return tools / ("uv.exe" if os.name == "nt" else "uv")


def ensure_uv(tools: Path, log) -> Path:
    """uv in tools/, downloaded and checked the first time."""
    exe = uv_path(tools)
    if exe.exists():
        return exe
    asset = uv_asset()
    url = f"https://github.com/astral-sh/uv/releases/download/{UV_VERSION}/{asset}"
    log(f"Fetching uv {UV_VERSION} ({asset})")
    with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(60, read=300), trust_env=True) as c:
        r = c.get(url)
        r.raise_for_status()
    digest = hashlib.sha256(r.content).hexdigest()
    if digest != UV_SHA256[asset]:
        raise InstallError(f"uv's download doesn't match its published SHA-256 ({digest}); nothing was installed.")
    tools.mkdir(parents=True, exist_ok=True)
    name = exe.name
    if asset.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            member = next(n for n in z.namelist() if n.endswith("/" + name) or n == name)
            exe.write_bytes(z.read(member))
    else:
        with tarfile.open(fileobj=io.BytesIO(r.content), mode="r:gz") as t:
            member = next(m for m in t.getmembers() if m.name.endswith("/" + name) or m.name == name)
            exe.write_bytes(t.extractfile(member).read())
    exe.chmod(0o755)
    log(f"uv checked (sha256 {digest[:16]}…)")
    return exe


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def venv_bin(venv: Path, name: str) -> Path:
    return venv / ("Scripts" if os.name == "nt" else "bin") / (name + (".exe" if os.name == "nt" else ""))


def torch_plan(hw: dict) -> dict:
    """Which PyTorch build to install for this machine, and why."""
    g = hw["gpus"][hw["primary"]] if hw.get("primary") is not None else None
    kind = hw["kind"]
    if kind == "amd" and g and g.get("arch"):
        gfx = g["arch"]
        t, tv, ta = AMD_TORCH
        return {"what": f"PyTorch {t} for AMD {gfx}", "index": AMD_INDEX,
                "packages": [f"torch[device-{gfx}]=={t}", f"torchvision[device-{gfx}]=={tv}", f"torchaudio=={ta}"],
                "device": "rocm", "gfx": gfx}
    if kind == "nvidia":
        cuda = g.get("cuda", "") if g else ""
        tag = "cu130" if cuda and float(cuda.split(".")[0]) >= 13 else "cu126"
        return {"what": f"PyTorch {TORCH} with CUDA ({tag})", "index": f"https://download.pytorch.org/whl/{tag}",
                "packages": [f"torch=={TORCH}", "torchvision", "torchaudio"], "device": "cuda"}
    if kind == "apple":
        return {"what": f"PyTorch {TORCH} (Metal)", "index": PYPI,
                "packages": [f"torch=={TORCH}", "torchvision", "torchaudio"], "device": "mps"}
    if platform.system() == "Linux":
        return {"what": f"PyTorch {TORCH} (processor only)", "index": "https://download.pytorch.org/whl/cpu",
                "packages": [f"torch=={TORCH}", "torchvision", "torchaudio"], "device": "cpu"}
    return {"what": f"PyTorch {TORCH} (processor only)", "index": PYPI,
            "packages": [f"torch=={TORCH}", "torchvision", "torchaudio"], "device": "cpu"}


def run(cmd: list[str], log, env: dict | None = None, cwd: Path | None = None) -> str:
    """Run a step, every output line to the log. Raises InstallError with the last lines if it fails."""
    log("$ " + " ".join(str(c) for c in cmd))
    p = subprocess.Popen([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         encoding="utf-8", errors="replace", env={**os.environ, **(env or {})}, cwd=cwd)
    tail: list[str] = []
    for line in p.stdout:
        line = line.rstrip()
        log(line)
        tail = (tail + [line])[-15:]
    if p.wait() != 0:
        raise InstallError(f"{Path(str(cmd[0])).name} {cmd[1] if len(cmd) > 1 else ''} failed (exit {p.returncode}):\n" + "\n".join(tail))
    return "\n".join(tail)


def uv_env(tools: Path) -> dict:
    """Keep uv's Python and cache inside Omega's data folder, and its downloads patient."""
    return {"UV_PYTHON_INSTALL_DIR": str(tools / "python"), "UV_CACHE_DIR": str(tools / "uv-cache"),
            "UV_HTTP_TIMEOUT": "600", "UV_NO_PROGRESS": "1", "HF_HUB_DISABLE_XET": "1"}


def make_venv(uv: Path, venv: Path, tools: Path, log) -> Path:
    if venv_python(venv).exists():
        log(f"Using the existing environment {venv}")
        return venv_python(venv)
    run([uv, "venv", "--python", PYTHON, "--managed-python", "--seed", venv], log, uv_env(tools))
    return venv_python(venv)


def install_torch(uv: Path, py: Path, plan: dict, tools: Path, log) -> list[str]:
    # uv searches --extra-index-url before --index-url (unlike pip), and by default takes a package only from
    # the first index that has it: so the torch index goes in --extra-index-url and PyPI fills in the rest.
    cmd = [uv, "pip", "install", "--python", py, "--index-url", PYPI]
    if plan["index"] != PYPI:
        cmd += ["--extra-index-url", plan["index"]]
    log(f"Installing {plan['what']}. This is the big download (2–5 GB).")
    run(cmd + plan["packages"], log, uv_env(tools))
    # The exact builds now installed, to pin while the backend installs.
    out = subprocess.run([str(uv), "pip", "freeze", "--python", str(py)], capture_output=True, text=True,
                         env={**os.environ, **uv_env(tools)}).stdout
    return [l for l in out.splitlines() if l.split("==")[0].split(" @")[0].strip().lower() in ("torch", "torchvision", "torchaudio", "triton")
            or l.lower().startswith(("rocm", "pytorch-triton", "triton-rocm"))]


def pip_install(uv: Path, py: Path, packages: list[str], tools: Path, log, pins: list[str], plan: dict,
                extra_pins: list[str] = ()) -> None:
    pin_file = py.parent.parent / "omega-pins.txt"
    pin_file.write_text("\n".join(list(pins) + list(extra_pins)) + "\n", encoding="utf-8")
    cmd = [uv, "pip", "install", "--python", py, "--overrides", pin_file]
    if plan["index"] != PYPI:
        # The torch index stays reachable so pinned ROCm/CUDA builds resolve; everything else comes from PyPI.
        # The pins name exact builds (e.g. 2.12.0+rocm7.14.0) only the torch index has; best-match lets every
        # other package come from PyPI even when the torch index also carries an older copy.
        cmd += ["--index-url", PYPI, "--extra-index-url", plan["index"], "--index-strategy", "unsafe-best-match"]
    run(cmd + packages, log, uv_env(tools))


def check(py: Path, backend: str, log, timeout: int = 600) -> dict:
    """Run the install check inside the new environment: torch on the GPU, a small matmul, bf16, 4-bit."""
    script = Path(__file__).parent / "runners" / "check.py"
    p = subprocess.run([str(py), str(script), backend], capture_output=True, text=True, timeout=timeout,
                       encoding="utf-8", errors="replace", env={**os.environ, "PYTHONNOUSERSITE": "1"})
    for line in (p.stdout + p.stderr).splitlines()[-40:]:
        log(line)
    for line in reversed(p.stdout.splitlines()):
        if line.startswith("OMEGA_CHECK "):
            return json.loads(line[len("OMEGA_CHECK "):])
    return {"ok": False, "error": (p.stderr or p.stdout).strip().splitlines()[-1:] or ["no output"]}


def versions(uv: Path, py: Path, tools: Path) -> dict:
    out = subprocess.run([str(uv), "pip", "freeze", "--python", str(py)], capture_output=True, text=True,
                         env={**os.environ, **uv_env(tools)}).stdout
    keep = ("torch", "torchvision", "torchaudio", "transformers", "peft", "trl", "accelerate", "datasets", "unsloth",
            "unsloth-zoo", "unsloth_zoo", "llamafactory", "bitsandbytes", "gguf", "xformers", "triton")
    found = {}
    for line in out.splitlines():
        name, _, ver = line.partition("==")
        if name.lower().replace("_", "-") in {k.replace("_", "-") for k in keep}:
            found[name.lower()] = ver.split("+")[0] + ("+" + ver.split("+")[1] if "+" in ver else "")
    return found


def disk_free_gib(p: Path) -> float:
    p.mkdir(parents=True, exist_ok=True)
    return round(shutil.disk_usage(p).free / 2**30, 1)


def now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")
