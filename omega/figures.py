"""Scientific figures drawn from code the model writes.

The model writes matplotlib code that saves `figure.png`. It runs in a separate Python process,
in its own empty folder, with a time limit and a memory limit. This is containment against
mistakes (a runaway loop, a huge array), not a security sandbox: the code runs as your user.
Only run it with models you load yourself.
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import sys
import tempfile
import textwrap
from dataclasses import dataclass
from pathlib import Path

FENCE = re.compile(r"```(?:figure|python|py)?\s*\n(.*?)```", re.S)

FIGURE_RULES = textwrap.dedent("""
    To draw a figure, write Python that uses matplotlib (numpy is available) and saves exactly one
    file named figure.png with plt.savefig("figure.png", dpi=150, bbox_inches="tight").
    No network access, no reading files, no plt.show(). Label axes with units and give the figure a
    title. Use only numbers you were given or that you compute in the code itself; never invent data.
    For diagrams (flows, cycles, structures) draw boxes and arrows with matplotlib patches and annotate.
""").strip()

# Applied before the model's code runs: a clean style that matches Pŷr's cream and ember palette.
PRELUDE = textwrap.dedent("""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams.update({
        "figure.facecolor": "#FFFBF5", "axes.facecolor": "#FFFDF9", "savefig.facecolor": "#FFFBF5",
        "axes.edgecolor": "#CDBEB1", "axes.labelcolor": "#2B2420", "text.color": "#2B2420",
        "xtick.color": "#5E5047", "ytick.color": "#5E5047", "axes.grid": True, "grid.color": "#EADFD5",
        "axes.spines.top": False, "axes.spines.right": False, "font.size": 11,
        "axes.prop_cycle": matplotlib.cycler(color=["#B5482F", "#6E58B5", "#2C7F78", "#C99A2E", "#B04E78", "#3E7FB8"]),
    })
""")

# Memory and CPU caps where the system has them (Linux; macOS may refuse the memory cap). Windows has no
# `resource` module, so there the time limit below is the only cap.
LIMITS = textwrap.dedent("""
    try:
        import resource
    except ImportError:
        resource = None
    if resource:
        for _what, _n in ((resource.RLIMIT_AS, {mem}), (resource.RLIMIT_CPU, {cpu})):
            try:
                resource.setrlimit(_what, (_n, _n))
            except (ValueError, OSError):
                pass
""")


@dataclass
class FigureResult:
    ok: bool
    png: Path | None
    code: str
    error: str = ""


def extract_code(text: str) -> str:
    m = FENCE.search(text)
    return (m.group(1) if m else text).strip()


def python_cmd(script: Path) -> list[str]:
    """Python for the figure job: this interpreter, or inside the bundled app the app itself."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--run", "pyscript", str(script)]
    return [sys.executable, "-I", str(script)]


def job_env(work: Path) -> dict:
    """A bare environment for the figure job: no keys or tokens from OMEGA's own environment."""
    env = {"MPLBACKEND": "Agg", "HOME": str(work), "MPLCONFIGDIR": str(work)}
    if os.name == "nt":
        env.update({k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ},
                   PATH=os.environ.get("SYSTEMROOT", "C:\\Windows") + "\\System32", TEMP=str(work), TMP=str(work),
                   USERPROFILE=str(work))
    else:
        env["PATH"] = "/usr/bin:/bin"
    return env


async def render(code: str, out_png: Path, timeout_s: int = 60, memory_mb: int = 2048) -> FigureResult:
    work = Path(tempfile.mkdtemp(prefix="omega-fig-"))
    try:
        script = work / "figure_job.py"
        limits = LIMITS.format(mem=memory_mb * 1024 * 1024, cpu=timeout_s)
        script.write_text(limits + PRELUDE + "\n" + code + "\n", encoding="utf-8")
        proc = await asyncio.create_subprocess_exec(
            *python_cmd(script), cwd=str(work),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            env=job_env(work),
        )
        try:
            _, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_s + 5)
        except asyncio.TimeoutError:
            proc.kill()
            return FigureResult(False, None, code, f"timed out after {timeout_s} s")
        png = work / "figure.png"
        if proc.returncode != 0 or not png.exists():
            msg = err.decode(errors="replace").strip().splitlines()[-6:]
            return FigureResult(False, None, code, "\n".join(msg) or "no figure.png was saved")
        out_png.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(png, out_png)
        return FigureResult(True, out_png, code)
    finally:
        shutil.rmtree(work, ignore_errors=True)
