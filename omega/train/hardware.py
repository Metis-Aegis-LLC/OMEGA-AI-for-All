"""Gymnasion's hardware probe: what can this machine train with?

It reports the OS, the CPU, memory, free disk, every GPU (vendor, model, architecture such as gfx1151, its own
memory and, for integrated GPUs, how much shared memory it can really use), and the driver stacks present
(CUDA, ROCm, Vulkan, Metal). It only reads: sysfs, the kernel's KFD topology, and the vendors' own tools when
they are installed (nvidia-smi, rocminfo/amd-smi, system_profiler, PowerShell). Anything it can't place is
kept as raw text and the page offers manual mode.

Run it on its own to see what it finds:  python -m omega.train.hardware
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
from pathlib import Path

GIB = 2**30

# AMD PCI device ids -> (gfx target, friendly name, integrated?). Used when the kernel's KFD topology isn't
# there to say (Windows, or Linux without amdkfd). Sources: the amdgpu kernel driver's PCI id list and
# AMD's ROCm GPU tables.
AMD_IDS: dict[str, tuple[str, str, bool]] = {
    "15bf": ("gfx1103", "Radeon 780M (Phoenix)", True), "15c8": ("gfx1103", "Radeon 740M (Phoenix 2)", True),
    "1900": ("gfx1103", "Radeon 780M / 760M (Hawk Point)", True),
    "1901": ("gfx1103", "Radeon 740M (Hawk Point 2)", True),
    "150e": ("gfx1150", "Radeon 890M / 880M (Strix Point)", True),
    "1586": ("gfx1151", "Radeon 8060S / 8050S (Strix Halo)", True),
    "1114": ("gfx1152", "Radeon 860M / 840M (Krackan Point)", True),
    "164e": ("gfx1036", "Radeon graphics (Raphael)", True), "1681": ("gfx1035", "Radeon 680M (Rembrandt)", True),
    "744c": ("gfx1100", "Radeon RX 7900 series", False), "7448": ("gfx1100", "Radeon Pro W7900", False),
    "745e": ("gfx1100", "Radeon Pro W7800", False), "747e": ("gfx1101", "Radeon RX 7800 / 7700", False),
    "7480": ("gfx1102", "Radeon RX 7600", False), "7483": ("gfx1102", "Radeon RX 7600M", False),
    "7550": ("gfx1201", "Radeon RX 9070 series", False), "7551": ("gfx1201", "Radeon AI Pro R9700", False),
    "7590": ("gfx1200", "Radeon RX 9060 series", False),
    "73bf": ("gfx1030", "Radeon RX 6800 / 6900", False), "73df": ("gfx1031", "Radeon RX 6700", False),
    "73ff": ("gfx1032", "Radeon RX 6600", False),
    "740f": ("gfx90a", "Instinct MI210", False), "74a1": ("gfx942", "Instinct MI300X", False),
}
AMD_APU_TARGETS = {"gfx1103", "gfx1150", "gfx1151", "gfx1152", "gfx1153", "gfx1035", "gfx1036", "gfx90c"}


def _run(args: list[str], timeout: float = 15) -> str:
    """A command's output, or "" if it isn't there or fails. Never raises."""
    if not shutil.which(args[0]):
        return ""
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
        return p.stdout if p.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def gfx_from_target_version(v: int) -> str:
    """The KFD's gfx_target_version (e.g. 110003, 110501, 90010) as a gfx name (gfx1103, gfx1151, gfx90a)."""
    if v <= 0:
        return ""
    major, minor, step = v // 10000, (v // 100) % 100, v % 100
    return f"gfx{major}{minor:x}{step:x}"


def _gib(n: float) -> float:
    return round(n / GIB, 1)


# ---- per vendor -----------------------------------------------------------------------------------------

def parse_nvidia_smi(csv: str, header: str = "") -> list[dict]:
    """`nvidia-smi --query-gpu=name,memory.total,driver_version,compute_cap --format=csv,noheader,nounits`."""
    cuda = re.search(r"CUDA Version:\s*([\d.]+)", header)
    out = []
    for line in csv.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3 or not parts[1].replace(".", "").isdigit():
            continue
        vram = float(parts[1]) / 1024  # MiB -> GiB
        out.append({"vendor": "nvidia", "name": parts[0], "arch": f"sm_{parts[3].replace('.', '')}" if len(parts) > 3 and parts[3] else "",
                    "vram_gib": round(vram, 1), "shared_gib": 0.0, "usable_gib": round(vram, 1), "apu": False,
                    "driver": parts[2], "cuda": cuda.group(1) if cuda else ""})
    return out


def nvidia() -> list[dict]:
    csv = _run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version,compute_cap", "--format=csv,noheader,nounits"])
    return parse_nvidia_smi(csv, _run(["nvidia-smi"])) if csv else []


def linux_amd(sys_root: Path = Path("/")) -> list[dict]:
    """AMD GPUs from sysfs and the KFD topology (no ROCm needed). sys_root lets tests use a fake tree."""
    drm = sys_root / "sys/class/drm"
    targets: dict[str, str] = {}
    for props in sorted((sys_root / "sys/class/kfd/kfd/topology/nodes").glob("*/properties")):
        kv = dict(l.split(None, 1) for l in _read(props).splitlines() if " " in l)
        gfx = gfx_from_target_version(int(kv.get("gfx_target_version", "0")))
        if gfx:
            targets[f"{int(kv.get('device_id', '0')):04x}"] = gfx
    out = []
    for card in sorted(drm.glob("card[0-9]*")):
        if "-" in card.name:
            continue
        dev = card / "device"
        if _read(dev / "vendor") != "0x1002":
            continue
        did = _read(dev / "device").removeprefix("0x").lower()
        known = AMD_IDS.get(did)
        vram = int(_read(dev / "mem_info_vram_total") or 0)
        gtt = int(_read(dev / "mem_info_gtt_total") or 0)
        gfx = targets.get(did) or (known[0] if known else "")
        apu = (gfx in AMD_APU_TARGETS) or (known[2] if known else vram < 4 * GIB and gtt > 0)
        out.append({"vendor": "amd", "name": known[1] if known else f"AMD GPU {did}", "arch": gfx, "pci_id": f"1002:{did}",
                    "vram_gib": _gib(vram), "shared_gib": _gib(gtt) if apu else 0.0, "apu": apu,
                    # An integrated GPU trains out of system memory: its carve-out plus what it may map (GTT).
                    "usable_gib": _gib(vram + gtt) if apu else _gib(vram)})
    return out


def rocm_version() -> str:
    for p in (Path("/opt/rocm/.info/version"), Path(os.environ.get("ROCM_PATH", "/opt/rocm")) / ".info/version"):
        v = _read(p)
        if v:
            return v.split("-")[0]
    m = re.search(r"ROCm version:\s*([\d.]+)", _run(["amd-smi", "version"]))
    return m.group(1) if m else ""


def rocminfo_names() -> dict[str, str]:
    """gfx target -> marketing name, from rocminfo when it is installed."""
    return parse_rocminfo(_run(["rocminfo"], timeout=20))


def parse_rocminfo(text: str) -> dict[str, str]:
    """Each agent block has "Name: gfx1151" and, after it, "Marketing Name: AMD Radeon 8060S Graphics"."""
    out, gfx = {}, ""
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("Name:"):
            v = line.split(":", 1)[1].strip()
            gfx = v if v.startswith("gfx") else ""
        elif line.startswith("Marketing Name:") and gfx:
            out[gfx] = line.split(":", 1)[1].strip()
            gfx = ""
    return out


def windows_gpus() -> list[dict]:
    """Windows: names, PCI ids and dedicated memory from the display adapters' registry entries (AdapterRAM
    stops at 4 GiB, qwMemorySize doesn't)."""
    ps = r"""
$c='HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
Get-ChildItem $c -ErrorAction SilentlyContinue | ForEach-Object {
  $p = Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue
  if ($p.DriverDesc) { [pscustomobject]@{name=$p.DriverDesc; id=$p.MatchingDeviceId; mem=$p.'HardwareInformation.qwMemorySize'; ver=$p.DriverVersion} }
} | ConvertTo-Json -Compress"""
    raw = _run(["powershell", "-NoProfile", "-Command", ps], timeout=30)
    try:
        items = json.loads(raw) if raw.strip() else []
    except json.JSONDecodeError:
        items = []
    return parse_windows(items if isinstance(items, list) else [items])


def parse_windows(items: list[dict]) -> list[dict]:
    import psutil
    ram = psutil.virtual_memory().total
    out = []
    for it in items:
        ident = (it.get("id") or "").lower()
        m = re.search(r"ven_([0-9a-f]{4}).*dev_([0-9a-f]{4})", ident)
        if not m:
            continue
        ven, did = m.groups()
        mem = int(it.get("mem") or 0)
        if ven == "1002":
            known = AMD_IDS.get(did)
            gfx = known[0] if known else ""
            apu = gfx in AMD_APU_TARGETS or (known[2] if known else mem < 4 * GIB)
            # Windows lets an integrated GPU use up to half the memory as shared memory, plus its carve-out.
            shared = ram / 2 if apu else 0
            out.append({"vendor": "amd", "name": known[1] if known else it.get("name", "AMD GPU"), "arch": gfx,
                        "pci_id": f"1002:{did}", "vram_gib": _gib(mem), "shared_gib": _gib(shared), "apu": apu,
                        "usable_gib": _gib(mem + shared), "driver": it.get("ver", "")})
        elif ven == "8086":
            out.append({"vendor": "intel", "name": it.get("name", "Intel graphics"), "arch": "", "pci_id": f"8086:{did}",
                        "vram_gib": _gib(mem), "shared_gib": _gib(ram / 2), "apu": True, "usable_gib": 0.0})
    return out


def mac_gpu(ram: int) -> list[dict]:
    if platform.machine() != "arm64":
        return []
    chip = _run(["sysctl", "-n", "machdep.cpu.brand_string"]).strip() or "Apple Silicon"
    # Metal's recommendedMaxWorkingSetSize: about two-thirds of memory on smaller Macs, three-quarters above 36 GB.
    frac = 0.75 if ram > 36 * GIB else 0.67
    return [{"vendor": "apple", "name": chip, "arch": "mps", "vram_gib": 0.0, "shared_gib": _gib(ram * frac),
             "apu": True, "usable_gib": _gib(ram * frac)}]


def intel_linux() -> list[dict]:
    out = []
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]*")):
        if "-" not in card.name and _read(card / "device/vendor") == "0x8086":
            out.append({"vendor": "intel", "name": "Intel graphics", "arch": "", "vram_gib": 0.0, "shared_gib": 0.0,
                        "apu": True, "usable_gib": 0.0})
    return out


# ---- the whole machine ----------------------------------------------------------------------------------

def cpu_name() -> str:
    system = platform.system()
    if system == "Linux":
        for line in _read(Path("/proc/cpuinfo")).splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    if system == "Darwin":
        return _run(["sysctl", "-n", "machdep.cpu.brand_string"]).strip()
    return platform.processor() or platform.machine()


def probe(out_dir: Path | None = None) -> dict:
    import psutil
    vm = psutil.virtual_memory()
    system = platform.system()
    where = out_dir if out_dir and out_dir.exists() else Path.home()
    gpus: list[dict] = []
    if system == "Linux":
        gpus = nvidia() + linux_amd()
        names = rocminfo_names() if any(g["vendor"] == "amd" for g in gpus) else {}
        for g in gpus:
            if g["vendor"] == "amd" and names.get(g["arch"]):
                g["name"] = names[g["arch"]]
        if not gpus:
            gpus = intel_linux()
    elif system == "Windows":
        gpus = nvidia() or windows_gpus()
        if gpus and gpus[0]["vendor"] == "nvidia":
            gpus += [g for g in windows_gpus() if g["vendor"] != "nvidia"]
    elif system == "Darwin":
        gpus = mac_gpu(vm.total)
    stacks = {"cuda": next((g.get("cuda", "") for g in gpus if g["vendor"] == "nvidia"), ""),
              "rocm": rocm_version() if system == "Linux" else "",
              "vulkan": bool(shutil.which("vulkaninfo")) or Path("/usr/share/vulkan/icd.d").exists()
                        or (system == "Windows" and Path(os.environ.get("SystemRoot", "C:/Windows"), "System32/vulkan-1.dll").exists()),
              "metal": system == "Darwin" and platform.machine() == "arm64"}
    primary = pick_primary(gpus)
    kind = primary["vendor"] if primary and primary["vendor"] in ("nvidia", "amd", "apple") else "cpu"
    notes = []
    if not gpus:
        notes.append("No graphics card was found that a trainer can use. Training on the processor works for tiny models only.")
    elif kind == "cpu":
        notes.append(f"{gpus[0]['name']} isn't supported by the trainers, so this machine trains on the processor: tiny models only.")
    elif primary and primary["vendor"] == "amd" and not primary["arch"]:
        notes.append("This AMD GPU wasn't recognised. Pick its architecture in manual mode if you know it.")
    disk = shutil.disk_usage(where)
    return {"os": {"Darwin": "macOS", "Windows": "Windows", "Linux": "Linux"}.get(system, system),
            "os_version": platform.release() if system != "Darwin" else platform.mac_ver()[0],
            "arch": platform.machine(), "cpu": cpu_name(), "cpus": os.cpu_count() or 1,
            "ram_gib": _gib(vm.total), "ram_available_gib": _gib(vm.available), "disk_free_gib": _gib(disk.free),
            "gpus": gpus, "primary": gpus.index(primary) if primary else None, "kind": kind,
            "stacks": stacks, "notes": notes, "manual": kind == "cpu" and bool(gpus)}


def pick_primary(gpus: list[dict]) -> dict | None:
    """The GPU to train on: NVIDIA first, then a discrete AMD, then an integrated AMD, then Apple."""
    order = {"nvidia": 0, "amd": 1, "apple": 2}
    usable = [g for g in gpus if g["vendor"] in order]
    if not usable:
        return None
    return sorted(usable, key=lambda g: (order[g["vendor"]], g.get("apu", False), -g.get("usable_gib", 0)))[0]


def usable_memory_gib(hw: dict) -> float:
    """Memory a training run may use. Integrated GPUs share the system's memory, so leave room for the OS."""
    g = hw["gpus"][hw["primary"]] if hw.get("primary") is not None else None
    reserve = 4.0
    if g is None:
        return max(0.0, round(hw["ram_gib"] - reserve, 1))
    if g.get("apu"):
        return max(0.0, round(min(g["usable_gib"], hw["ram_gib"] - reserve), 1))
    return g["usable_gib"]


if __name__ == "__main__":
    print(json.dumps(probe(), indent=2))
