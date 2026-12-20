"""Omega Lab's desktop launcher: opening the app starts OMEGA, closing it stops it.

    python -m omega.launch            start everything, open the browser, wait for Quit
    python -m omega.launch --no-browser

It starts, as its own children:
  - omega-swap, if there's a llama-swap.yaml and nothing already answers on 127.0.0.1:8080,
  - Hermes's gateway, if Agent mode is on, Hermes is installed and its API isn't answering yet,
  - the OMEGA server.
Quit (the tray menu, Ctrl+C, or closing the console window) stops every child it started, which frees
the model's memory. Nothing here restarts anything: a part that crashes stays down until the person opens
the app again. Nothing is set to start at boot or login.
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import signal
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

import psutil
import yaml

from . import config as config_mod

APP = "Omega Lab"
SWAP_LISTEN = os.environ.get("OMEGA_SWAP_LISTEN", "127.0.0.1:8080")


def user_dir(kind: str) -> Path:
    """Where an installed app keeps its config ("config") or data ("data") on each system."""
    system = platform.system()
    if system == "Windows":
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData/Roaming") / APP
    if system == "Darwin":
        return Path.home() / "Library/Application Support" / APP
    base = os.environ.get("XDG_CONFIG_HOME" if kind == "config" else "XDG_DATA_HOME")
    return Path(base or Path.home() / (".config" if kind == "config" else ".local/share")) / "omega-lab"


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def child_cmd(part: str, *args: str) -> list[str]:
    """A command that runs one part of OMEGA with this same Python (or this same bundled app)."""
    if frozen():
        return [sys.executable, "--run", part, *args]
    return [sys.executable, "-m", f"omega.{part}", *args]


# "Does something answer here?" checks on this node only. OMEGA's certificate names the node's tailnet name, not
# 127.0.0.1 or its IP, so these checks don't verify it; the browser, which gets the named address, does.
_LOCAL_TLS = ssl.create_default_context()
_LOCAL_TLS.check_hostname = False
_LOCAL_TLS.verify_mode = ssl.CERT_NONE


def answers(url: str, timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout, context=_LOCAL_TLS if url.startswith("https:") else None) as r:
            return r.status < 500
    except Exception:
        return False


def app_url(cfg, port: int) -> str:
    """The address to open OMEGA at. https only when the certificate files exist (else the server serves http), and then
    at the certificate's own name, so the browser accepts it."""
    local = cfg.host in ("127.0.0.1", "localhost")
    if cfg.first_run:
        return f"http://127.0.0.1:{port}/"
    files = config_mod.tls_files(cfg)
    if not files:
        return f"http://{'127.0.0.1' if local or cfg.host == '0.0.0.0' else cfg.host}:{port}/"
    name = "" if local else config_mod.cert_name(files[0])
    return f"https://{name or ('127.0.0.1' if local or cfg.host == '0.0.0.0' else cfg.host)}:{port}/"


def ping_urls(cfg, port: int, url: str) -> list[str]:
    """Where a running OMEGA would answer: the address it's opened at, and this computer's own address for it."""
    scheme = "https" if config_mod.tls_files(cfg) and not cfg.first_run else "http"
    near = "127.0.0.1" if cfg.first_run or cfg.host in ("127.0.0.1", "localhost", "0.0.0.0") else cfg.host
    return [f"{scheme}://{near}:{port}/api/ping", url + "api/ping"]


class Children:
    def __init__(self, log_dir: Path):
        self.procs: list[tuple[str, subprocess.Popen]] = []
        self.log_dir = log_dir
        log_dir.mkdir(parents=True, exist_ok=True)

    def start(self, name: str, cmd: list[str], env: dict | None = None) -> subprocess.Popen:
        log = open(self.log_dir / f"{name}.log", "ab")
        group = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
        p = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             env={**os.environ, **(env or {})}, **group)
        self.procs.append((name, p))
        print(f"Started {name} (log: {log.name})", flush=True)
        return p

    def stop_all(self) -> None:
        # Newest first: OMEGA, then Hermes, then the swapper (which unloads its model as it stops).
        for name, p in reversed(self.procs):
            if p.poll() is not None:
                continue
            print(f"Stopping {name}…", flush=True)
            try:
                if os.name == "nt":
                    p.send_signal(signal.CTRL_BREAK_EVENT)
                else:
                    os.killpg(p.pid, signal.SIGTERM)
                p.wait(timeout=60)
            except (subprocess.TimeoutExpired, OSError, ProcessLookupError):
                try:
                    kids = psutil.Process(p.pid).children(recursive=True)
                except psutil.NoSuchProcess:
                    kids = []
                for k in kids:
                    k.kill()
                p.kill()
                p.wait()
        self.procs.clear()


def swap_config(cfg) -> Path | None:
    for p in (cfg.data / "llama-swap.yaml", config_mod.ROOT / "llama-swap.yaml"):
        if p.exists():
            return p
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="omega-lab", description=__doc__.split("\n\n")[0])
    ap.add_argument("--no-browser", action="store_true", help="don't open the browser")
    ap.add_argument("--console", action="store_true", help="no tray icon; quit with Ctrl+C")
    ap.add_argument("--run", help=argparse.SUPPRESS)  # the bundled app runs its own parts this way
    a, rest = ap.parse_known_args(argv)
    if a.run:
        return run_part(a.run, rest)

    ensure_streams("launcher")
    if frozen():
        os.environ.setdefault("OMEGA_CONFIG", str(user_dir("config") / "config.yaml"))
        os.environ.setdefault("OMEGA_DATA", str(user_dir("data")))
    cfg = config_mod.load()
    port = int(os.environ.get("OMEGA_PORT") or cfg.port)
    url = app_url(cfg, port)
    pings = ping_urls(cfg, port, url)
    kids = Children(cfg.data / "logs")

    if any(answers(u) for u in pings):
        print(f"{APP} is already running; opening it.")
        if not a.no_browser:
            webbrowser.open(url)
        return 0

    sc = swap_config(cfg) if cfg.local_models else None  # local_models: false -> this node never loads a model
    if not cfg.local_models:
        print("Local models are off: no swapper is started; models run on their own servers.")
    elif sc and not answers(f"http://{SWAP_LISTEN}/health"):
        kids.start("omega-swap", child_cmd("swap", "--config", str(sc), "--listen", SWAP_LISTEN,
                                           "--state", str(cfg.data / "swap-state")))
    elif not cfg.first_run:
        print("No llama-swap.yaml: using the model server set in config.yaml as it is.")

    if not cfg.first_run and cfg.hermes.enabled and shutil.which("hermes"):
        root = cfg.hermes.base_url.rstrip("/").removesuffix("/v1")
        if not answers(f"{root}/health"):
            kids.start("hermes", [shutil.which("hermes"), "gateway", "run"])

    server = kids.start("omega", child_cmd("server"), env={"OMEGA_PORT": str(port), "OMEGA_LAUNCHED": "1"})
    for _ in range(120):
        if server.poll() is not None or any(answers(u) for u in pings):
            break
        time.sleep(0.5)
    if server.poll() is not None:
        print(f"OMEGA stopped while starting; see {kids.log_dir / 'omega.log'}. Nothing will be restarted.")
        kids.stop_all()
        return 1
    print(f"{APP} is running at {url}")
    if not a.no_browser:
        webbrowser.open(url)

    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM) + ((signal.SIGBREAK,) if os.name == "nt" else ()):
        signal.signal(sig, lambda *_: stop.set())

    def watch():
        # A crashed OMEGA isn't restarted: the app closes and says so.
        while not stop.is_set():
            if server.poll() is not None:
                print("Quit from Settings; closing." if server.returncode == 0 else
                      f"OMEGA stopped (exit {server.returncode}); closing {APP}. See {kids.log_dir / 'omega.log'}.")
                stop.set()
            time.sleep(1)
    threading.Thread(target=watch, daemon=True).start()

    tray = None if a.console else make_tray(url, stop)
    try:
        if tray:
            threading.Thread(target=lambda: (stop.wait(), tray.stop()), daemon=True).start()
            tray.run()
        else:
            print("Press Ctrl+C (or close this window) to quit; that stops everything.")
            while not stop.wait(0.5):
                pass
    finally:
        kids.stop_all()
        print(f"{APP} stopped.")
    return 0


def make_tray(url: str, stop: threading.Event):
    """A tray icon with Open and Quit, when pystray can run here; else None (console mode)."""
    try:
        import pystray
        from PIL import Image
    except Exception:
        return None
    try:
        icon = Image.open(config_mod.ROOT / "web/icons/icon-192.png")
        return pystray.Icon("omega-lab", icon, APP, pystray.Menu(
            pystray.MenuItem(f"Open {APP}", lambda: webbrowser.open(url), default=True),
            pystray.MenuItem(f"Quit {APP}", lambda: stop.set())))
    except Exception:
        return None


def ensure_streams(name: str) -> None:
    """A windowed app has no console: send print() somewhere instead of crashing on a missing stdout."""
    if sys.stdout is None or sys.stderr is None:
        d = user_dir("data") / "logs"
        d.mkdir(parents=True, exist_ok=True)
        f = open(d / f"{name}.log", "a", buffering=1, encoding="utf-8")
        sys.stdout = sys.stdout or f
        sys.stderr = sys.stderr or f


def run_part(part: str, args: list[str]) -> int:
    """Inside the bundled app: run one part in this process."""
    ensure_streams(part)
    if part == "pyscript":
        import runpy
        sys.argv = args
        runpy.run_path(args[0], run_name="__main__")
        return 0
    if part == "server":
        from .server import main as server_main
        server_main()
    elif part == "train-spawn":
        from .train.jobs import spawn
        return spawn(args)
    elif part == "train-driver":
        from .train.driver import main as driver_main
        return driver_main(args)
    elif part == "swap":
        from .swap import main as swap_main
        sys.argv = ["omega-swap", *args]
        swap_main()
    else:
        print(f"unknown part {part}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
