"""The first-run wizard's work: the machine check, the agent choice, the models, and writing the settings.

Security stays with Hermes and the operating system. The wizard only sets Hermes's own options, through
Hermes's own `hermes config set`, after backing up its config.yaml and .env. It downloads nothing and
publishes nothing unless the person says yes on the page.
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import platform
import secrets
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path

import httpx
import yaml

DOCKER_INSTALL = "https://docs.docker.com/get-started/get-docker/"
HERMES_INSTALL = "https://hermes-agent.nousresearch.com/docs/getting-started/installation"
LLAMA_RELEASES = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=10"

# One recommended model per memory size: official Qwen3 GGUFs (Apache-2.0), pinned to a revision and checked
# against Hugging Face's SHA-256 after download. min_gib is the machine's total memory.
RECOMMENDED = [
    {"id": "qwen3-30b-a3b", "min_gib": 28, "name": "Qwen3 30B-A3B (Q4_K_M)", "license": "Apache-2.0",
     "bytes": 18556685824, "ctx": 32768,
     "about": "A mixture-of-experts model: large-model answers at small-model speed.",
     "url": "https://huggingface.co/Qwen/Qwen3-30B-A3B-GGUF/resolve/e4d4bafdfb96a411a163846265362aceb0b9c63a/Qwen3-30B-A3B-Q4_K_M.gguf",
     "sha256": "0d003f6662faee786ed5da3e31b29c978de5ae5d275c8794c606a7f3c01aa8f5"},
    {"id": "qwen3-8b", "min_gib": 12, "name": "Qwen3 8B (Q4_K_M)", "license": "Apache-2.0",
     "bytes": 5027783488, "ctx": 16384,
     "about": "A good all-round model for 16 GB machines.",
     "url": "https://huggingface.co/Qwen/Qwen3-8B-GGUF/resolve/7c41481f57cb95916b40956ab2f0b139b296d974/Qwen3-8B-Q4_K_M.gguf",
     "sha256": "d98cdcbd03e17ce47681435b5150e34c1417f50b5c0019dd560e4882c5745785"},
    {"id": "qwen3-4b", "min_gib": 0, "name": "Qwen3 4B (Q4_K_M)", "license": "Apache-2.0",
     "bytes": 2497280256, "ctx": 8192,
     "about": "Small and quick; fits machines with 8 GB.",
     "url": "https://huggingface.co/Qwen/Qwen3-4B-GGUF/resolve/bc640142c66e1fdd12af0bd68f40445458f3869b/Qwen3-4B-Q4_K_M.gguf",
     "sha256": "7485fe6f11af29433bc51cab58009521f205840f5b4ae3a32fa7f92e8534fdf5"},
]

# Places a model server is often already listening, with what usually runs there.
KNOWN_SERVERS = [("http://127.0.0.1:8080/v1", "llama-swap or llama-server"), ("http://127.0.0.1:11434/v1", "Ollama"),
                 ("http://127.0.0.1:1234/v1", "LM Studio"), ("http://127.0.0.1:8000/v1", "vLLM")]


def gib(n: float) -> float:
    return round(n / 2**30, 1)


# ---- the machine ----------------------------------------------------------------------------------------

def memory() -> dict:
    import psutil
    vm = psutil.virtual_memory()
    return {"total_gib": gib(vm.total), "available_gib": gib(vm.available)}


def gpus() -> list[str]:
    system = platform.system()
    if system == "Darwin":
        return ["Apple Silicon (Metal)"] if platform.machine() == "arm64" else ["Intel Mac graphics"]
    if system == "Windows":
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command",
                                  "(Get-CimInstance Win32_VideoController).Name"],
                                 capture_output=True, text=True, timeout=15).stdout
            return [l.strip() for l in out.splitlines() if l.strip()]
        except (OSError, subprocess.SubprocessError):
            return []
    found = []
    if shutil.which("lspci"):
        try:
            out = subprocess.run(["lspci"], capture_output=True, text=True, timeout=10).stdout
            found = [l.split(": ", 1)[1] for l in out.splitlines()
                     if any(k in l for k in ("VGA compatible", "3D controller", "Display controller"))]
        except (OSError, subprocess.SubprocessError):
            pass
    if not found:
        vendors = {"0x1002": "AMD graphics", "0x10de": "NVIDIA graphics", "0x8086": "Intel graphics"}
        for card in sorted(Path("/sys/class/drm").glob("card[0-9]")):
            v = (card / "device/vendor")
            if v.exists():
                found.append(vendors.get(v.read_text(encoding="utf-8").strip(), "Graphics"))
    return found


def machine(data_dir: Path) -> dict:
    disk = shutil.disk_usage(data_dir if data_dir.exists() else Path.home())
    os_name = {"Darwin": "macOS", "Windows": "Windows", "Linux": "Linux"}.get(platform.system(), platform.system())
    pretty = ""
    if os_name == "Linux":
        try:
            rel = dict(l.split("=", 1) for l in Path("/etc/os-release").read_text(encoding="utf-8").splitlines() if "=" in l)
            pretty = rel.get("PRETTY_NAME", "").strip('"')
        except OSError:
            pass
    elif os_name == "macOS":
        pretty = f"macOS {platform.mac_ver()[0]}"
    elif os_name == "Windows":
        pretty = f"Windows {platform.release()}"
    return {"os": os_name, "os_pretty": pretty or os_name, "arch": platform.machine(), "cpus": os.cpu_count(),
            **memory(), "gpus": gpus(), "disk_free_gib": gib(disk.free)}


def recommend(total_gib: float) -> dict:
    return next(m for m in RECOMMENDED if total_gib >= m["min_gib"])


async def find_servers() -> list[dict]:
    async def probe(url: str, what: str):
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(2.0), trust_env=False) as c:
                r = await c.get(f"{url}/models")
            names = [m.get("id", "") for m in r.json().get("data", [])] if r.status_code == 200 else None
        except (httpx.HTTPError, ValueError, AttributeError):
            names = None
        return {"url": url, "what": what, "models": names} if names else None
    found = await asyncio.gather(*(probe(u, w) for u, w in KNOWN_SERVERS))
    return [f for f in found if f]


async def list_models(url: str, api_key: str = "") -> list[str]:
    url = url.rstrip("/")
    async with httpx.AsyncClient(timeout=httpx.Timeout(8.0), trust_env=False) as c:
        r = await c.get(f"{url}/models", headers={"Authorization": f"Bearer {api_key}"} if api_key else {})
    r.raise_for_status()
    return [m.get("id", "") for m in r.json().get("data", [])]


def find_docker() -> str:
    """The docker CLI: on PATH, else where Docker's static or rootless install puts it, else Docker Desktop's."""
    found = shutil.which("docker")
    if found:
        return found
    exe = "docker.exe" if os.name == "nt" else "docker"
    for d in (Path.home() / ".local/opt/docker", Path.home() / "bin", Path("/usr/local/bin"),
              Path("/Applications/Docker.app/Contents/Resources/bin"),
              Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Docker/Docker/resources/bin"):
        if (d / exe).is_file() and os.access(d / exe, os.X_OK):
            return str(d / exe)
    return ""


def docker_hosts() -> list[str]:
    """Where a Docker engine may answer: DOCKER_HOST, the default, then a rootless engine's socket."""
    hosts = [os.environ.get("DOCKER_HOST", "")]
    if os.name != "nt":
        run = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        if Path(run, "docker.sock").exists():
            hosts.append(f"unix://{run}/docker.sock")
    return list(dict.fromkeys(hosts))  # "" means Docker's own default


def docker_state() -> dict:
    """Is Docker installed, and is an engine answering? `env` holds what Hermes needs to reach it when
    that isn't the default (a rootless engine, or a docker CLI that isn't on PATH)."""
    path = find_docker()
    if not path:
        return {"installed": False, "running": False, "install_url": DOCKER_INSTALL, "env": {}}
    for host in docker_hosts():
        try:
            env = {**os.environ, "DOCKER_HOST": host} if host else os.environ
            p = subprocess.run([path, "info", "--format", "{{.ServerVersion}}"], capture_output=True, text=True,
                               timeout=8, env=env)
        except (OSError, subprocess.SubprocessError):
            continue
        if p.returncode == 0:
            extra = {}
            if host and host != os.environ.get("DOCKER_HOST"):
                extra["DOCKER_HOST"] = host
            if not shutil.which("docker"):
                extra["HERMES_DOCKER_BINARY"] = path
            return {"installed": True, "running": True, "install_url": DOCKER_INSTALL, "env": extra,
                    "version": p.stdout.strip(), "rootless": "docker.sock" in host and "/run/user/" in host}
    return {"installed": True, "running": False, "install_url": DOCKER_INSTALL, "env": {}}


def hermes_home(configured: str = "") -> Path:
    """config.yaml's hermes.home, else Hermes's own default: HERMES_HOME, else %LOCALAPPDATA%\\hermes on
    native Windows, else ~/.hermes."""
    if configured:
        return Path(configured).expanduser()
    if os.environ.get("HERMES_HOME"):
        return Path(os.environ["HERMES_HOME"]).expanduser()
    if platform.system() == "Windows" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "hermes"
    return Path.home() / ".hermes"


def hermes_state(configured_home: str = "") -> dict:
    exe = shutil.which("hermes")
    home = hermes_home(configured_home)
    state = {"installed": bool(exe), "home": str(home), "install_url": HERMES_INSTALL}
    env = read_env(home / ".env")
    state["api_server"] = env.get("API_SERVER_ENABLED", "").lower() == "true"
    state["port"] = int(env.get("API_SERVER_PORT") or 8642)
    try:
        hc = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        hc = {}
    state["backend"] = str((hc.get("terminal") or {}).get("backend") or "")
    state["trusted"] = [p for p in env.get("HERMES_WRITE_SAFE_ROOT", "").split(os.pathsep) if p and Path(p) != home]
    return state


def read_env(path: Path) -> dict:
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def folders(path: str = "") -> dict:
    """Subfolders of a folder, for the trusted-folder picker. Hidden folders are left out."""
    p = Path(path).expanduser() if path else Path.home()
    p = p.resolve()
    if not p.is_dir():
        raise ValueError(f"{p} is not a folder")
    try:
        dirs = sorted((d.name for d in p.iterdir() if d.is_dir() and not d.name.startswith(".")), key=str.lower)
    except PermissionError:
        dirs = []
    return {"path": str(p), "parent": str(p.parent) if p.parent != p else "", "dirs": dirs[:500],
            "home": str(Path.home())}


# ---- downloads (only after a yes on the page) ---------------------------------------------------------------

class Download:
    """One file at a time, checked against its SHA-256, written beside its final name until it checks out."""

    def __init__(self):
        self.state: dict = {"status": "idle"}
        self.task: asyncio.Task | None = None

    def start(self, url: str, dest: Path, sha256: str, size: int, label: str, after=None) -> None:
        if self.task and not self.task.done():
            raise RuntimeError("a download is already running")
        self.state = {"status": "downloading", "label": label, "done": 0, "total": size, "dest": str(dest)}
        self.task = asyncio.create_task(self._run(url, dest, sha256, after))

    def cancel(self) -> None:
        if self.task and not self.task.done():
            self.task.cancel()

    async def _run(self, url: str, dest: Path, sha256: str, after) -> None:
        part = dest.with_name(dest.name + ".part")
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            h = hashlib.sha256()
            async with httpx.AsyncClient(timeout=httpx.Timeout(30.0, read=120.0), follow_redirects=True) as c:
                async with c.stream("GET", url) as r:
                    r.raise_for_status()
                    self.state["total"] = int(r.headers.get("content-length") or self.state["total"] or 0)
                    with open(part, "wb") as f:
                        async for chunk in r.aiter_bytes(1 << 20):
                            f.write(chunk)
                            h.update(chunk)
                            self.state["done"] += len(chunk)
            if sha256 and h.hexdigest() != sha256:
                raise RuntimeError("the file's checksum doesn't match the published one, so it was deleted")
            part.replace(dest)
            if after:
                self.state["status"] = "unpacking"
                await asyncio.to_thread(after, dest)
            self.state["status"] = "done"
        except asyncio.CancelledError:
            self.state["status"] = "cancelled"
            raise
        except Exception as e:  # shown on the page as it is
            self.state.update(status="failed", error=str(e)[:300] or type(e).__name__)
        finally:
            if part.exists():
                part.unlink()


def llama_asset_name() -> str | None:
    """The official llama.cpp build for this machine: Vulkan on Linux and Windows, Metal on Apple Silicon."""
    system, arch = platform.system(), platform.machine().lower()
    x64 = arch in ("x86_64", "amd64")
    if system == "Linux":
        return "bin-ubuntu-vulkan-x64.tar.gz" if x64 else "bin-ubuntu-vulkan-arm64.tar.gz"
    if system == "Darwin":
        return "bin-macos-arm64.tar.gz" if arch == "arm64" else "bin-macos-x64.tar.gz"
    if system == "Windows":
        return "bin-win-vulkan-x64.zip" if x64 else "bin-win-vulkan-arm64.zip"
    return None


async def llama_release() -> dict | None:
    """The newest llama.cpp release that has this machine's build, with its size and checksum."""
    want = llama_asset_name()
    if not want:
        return None
    async with httpx.AsyncClient(timeout=httpx.Timeout(20.0)) as c:
        headers = {"Accept": "application/vnd.github+json"}
        if os.environ.get("GITHUB_TOKEN"):   # only where one is set (CI): GitHub allows 60 anonymous calls an hour
            headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
        r = await c.get(LLAMA_RELEASES, headers=headers)
    r.raise_for_status()
    for rel in r.json():
        for a in rel.get("assets", []):
            if a["name"].startswith("llama-") and a["name"].endswith(want):
                digest = (a.get("digest") or "").removeprefix("sha256:")
                return {"tag": rel["tag_name"], "name": a["name"], "url": a["browser_download_url"],
                        "bytes": a["size"], "sha256": digest, "license": "MIT"}
    return None


def unpack_llama(archive: Path) -> None:
    """Unpack the llama.cpp build next to the archive, then delete the archive."""
    out = archive.parent
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(out)
    else:
        with tarfile.open(archive) as t:
            t.extractall(out, filter="data")
    archive.unlink()
    exe = find_llama_server(out)
    if exe and platform.system() != "Windows":
        exe.chmod(0o755)


def find_llama_server(base: Path | None = None) -> Path | None:
    name = "llama-server.exe" if platform.system() == "Windows" else "llama-server"
    if base is None:
        found = shutil.which(name)
        return Path(found) if found else None
    hits = sorted(base.rglob(name))
    return hits[0] if hits else None


def swap_config(path: Path, server: Path, model: Path, ctx: int, need_mib: int) -> None:
    """A llama-swap.yaml with one model, "chat", for a model the wizard downloaded."""
    cmd = f'"{server}" --port ${{PORT}} -m "{model}" -c {ctx} -ngl 99 --jinja'
    doc = {"healthCheckTimeout": 900,
           "models": {"chat": {"cmd": cmd, "ttl": 0, "minFreeMiB": need_mib}}}
    path.write_text("# Written by the Omega Lab setup wizard. One model, started only when a chat asks for it.\n"
                    + yaml.safe_dump(doc, sort_keys=False), encoding="utf-8")


# ---- writing the settings -------------------------------------------------------------------------------------

def backup(path: Path) -> str:
    if not path.exists():
        return ""
    dest = path.with_name(f"{path.name}.omega-backup-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(path, dest)
    return str(dest)


async def hermes_set(home: Path, key: str, value: str) -> None:
    """One of Hermes's own settings, through Hermes's own command, so its files stay in its format."""
    exe = shutil.which("hermes")
    if not exe:
        raise RuntimeError("Hermes isn't installed")
    p = await asyncio.create_subprocess_exec(exe, "config", "set", key, value, stdout=asyncio.subprocess.PIPE,
                                             stderr=asyncio.subprocess.STDOUT,
                                             env={**os.environ, "HERMES_HOME": str(home)})
    out, _ = await asyncio.wait_for(p.communicate(), 120)
    if p.returncode != 0:
        raise RuntimeError(f"hermes config set {key} failed: {out.decode(errors='replace')[-300:]}")


async def hermes_get(home: Path, key: str) -> str:
    exe = shutil.which("hermes")
    if not exe:
        return ""
    p = await asyncio.create_subprocess_exec(exe, "config", "get", key, stdout=asyncio.subprocess.PIPE,
                                             stderr=asyncio.subprocess.DEVNULL,
                                             env={**os.environ, "HERMES_HOME": str(home)})
    out, _ = await asyncio.wait_for(p.communicate(), 60)
    return out.decode(errors="replace").strip() if p.returncode == 0 else ""


def hermes_changes(agent: str, trusted: list[str], home: Path) -> list[tuple[str, str]]:
    """Exactly the Hermes keys the wizard sets for each choice, nothing else."""
    if agent == "sandbox":
        # A rootless engine, or a docker CLI off PATH, needs Hermes told where it is (Hermes reads its .env).
        reach = sorted(docker_state().get("env", {}).items())
        return [("terminal.backend", "docker"), ("terminal.docker_forward_env", "[]"), *reach]
    roots = [str(Path(t).expanduser().resolve()) for t in trusted]
    # Hermes's own home stays writable too, or it couldn't save its memory, skills or schedule (its docs).
    roots.append(str(home.resolve()))
    return [("terminal.backend", "local"), ("approvals.mode", "manual"),
            ("HERMES_WRITE_SAFE_ROOT", os.pathsep.join(dict.fromkeys(roots)))]


def write_omega_config(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = ("# Written by the Omega Lab setup wizard. Change it here or run the setup again from Settings.\n"
            + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True))
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def new_key() -> str:
    return secrets.token_urlsafe(18)


def python_ok() -> bool:
    return sys.version_info >= (3, 10)
