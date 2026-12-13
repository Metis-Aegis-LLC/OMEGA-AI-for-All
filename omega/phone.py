"""Phone access over Tailscale.

`tailscale serve` gives OMEGA an https address on the person's tailnet, which phones need to install the
app and use the microphone. It also puts the machine's tailnet name in public certificate logs, so it only
runs after the person says yes in the wizard (config: phone_https). It runs in the foreground as OMEGA's
child: it starts when OMEGA starts and stops when OMEGA stops, and leaves no setting behind in Tailscale.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import subprocess

import segno

TAILSCALE_DOWNLOAD = "https://tailscale.com/download"


def state() -> dict:
    exe = shutil.which("tailscale")
    out = {"installed": bool(exe), "signed_in": False, "dns_name": "", "ip": "", "download": TAILSCALE_DOWNLOAD}
    if not exe:
        return out
    try:
        p = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=10)
        d = json.loads(p.stdout or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return out
    me = d.get("Self") or {}
    out["signed_in"] = d.get("BackendState") == "Running"
    out["dns_name"] = (me.get("DNSName") or "").rstrip(".")
    out["ip"] = next((ip for ip in me.get("TailscaleIPs") or [] if "." in ip), "")
    return out


def qr_svg(text: str) -> str:
    return segno.make(text, error="m").svg_inline(scale=6, border=2, dark="#2B2420", light="#FFFFFF")


class Serve:
    """A foreground `tailscale serve` for OMEGA's port, owned by this process."""

    def __init__(self):
        self.proc: asyncio.subprocess.Process | None = None
        self.url = ""
        self.error = ""

    async def start(self, host: str, port: int) -> dict:
        if self.proc and self.proc.returncode is None:
            return {"ok": True, "url": self.url}
        exe = shutil.which("tailscale")
        st = state()
        if not exe or not st["signed_in"]:
            self.error = "Tailscale isn't installed or isn't signed in."
            return {"ok": False, "error": self.error}
        target = "127.0.0.1" if host in ("", "0.0.0.0", "::") else host
        self.proc = await asyncio.create_subprocess_exec(exe, "serve", f"http://{target}:{port}",
                                                         stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                         stdin=asyncio.subprocess.DEVNULL)
        lines: list[str] = []
        try:
            while True:
                line = await asyncio.wait_for(self.proc.stdout.readline(), 8)
                if not line:
                    break
                lines.append(line.decode(errors="replace").rstrip())
                if "https://" in lines[-1]:
                    break
        except asyncio.TimeoutError:
            pass
        if self.proc.returncode is not None or not any("https://" in l for l in lines):
            text = "\n".join(lines)[-600:]
            await self.stop()
            self.error = text or "tailscale serve stopped without saying why"
            if "denied" in text.lower() or "operator" in text.lower():
                self.error += ("\nTo let Omega Lab run it, an administrator runs this once: "
                               "sudo tailscale set --operator=$USER")
            return {"ok": False, "error": self.error}
        asyncio.create_task(self._drain())
        self.url = f"https://{st['dns_name']}/"
        self.error = ""
        return {"ok": True, "url": self.url}

    async def _drain(self) -> None:
        """Keep reading its output so it never blocks on a full pipe."""
        proc = self.proc
        while proc and proc.stdout and await proc.stdout.readline():
            pass

    async def stop(self) -> None:
        proc, self.proc = self.proc, None
        if proc and proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 10)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        self.url = ""
