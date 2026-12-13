"""Settings, read from config.yaml (gitignored). config.example.yaml shows every key."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class LLM:
    base_url: str = "http://127.0.0.1:8080/v1"
    api_key: str = ""
    chat_model: str = "chat"
    # Loading a model can take a while on a small node, so reads wait a long time.
    timeout_s: float = 900.0


@dataclass
class Hermes:
    enabled: bool = True
    base_url: str = "http://127.0.0.1:8642/v1"
    api_key: str = ""
    model: str = "hermes-agent"
    timeout_s: float = 3600.0
    sees_pictures: bool = False   # true when Hermes's own model reads pictures (Agent mode then sends them)
    home: str = ""                 # Hermes's HERMES_HOME, if not the default (the setup wizard edits this one)
    approval_timeout_s: int = 300  # Hermes's approvals.timeout: an unanswered question is a no after this


@dataclass
class Search:
    wikipedia: bool = True
    europe_pmc: bool = True
    arxiv: bool = True
    searxng_url: str = ""
    alexandria_url: str = ""
    verify: bool = True
    max_passages: int = 10
    cache_days: int = 30


@dataclass
class Figures:
    timeout_s: int = 60
    memory_mb: int = 2048


@dataclass
class Config:
    assistant_name: str = "OMEGA"
    host: str = "127.0.0.1"
    port: int = 8765
    access_key: str = ""
    # Optional HTTPS: browsers only allow the microphone (Say it, Talk, dictation) on a secure page.
    tls_cert: str = ""
    tls_key: str = ""
    # The person said yes to an https address for phones: OMEGA runs `tailscale serve` while it runs.
    phone_https: bool = False
    data_dir: str = "~/.local/share/omega"
    step_retries: int = 1
    # How much of an earlier step's output a later step sees inline. Longer outputs are cut, and the
    # step is told where the full file is. Keep it inside the smallest step model's context.
    step_input_chars: int = 24000
    # How much of each step's output the readout sees.
    readout_step_chars: int = 12000
    llm: LLM = field(default_factory=LLM)
    models: dict[str, str] = field(default_factory=lambda: {"chat": "The chat model."})
    hermes: Hermes = field(default_factory=Hermes)
    search: Search = field(default_factory=Search)
    figures: Figures = field(default_factory=Figures)
    # Models that can see images (llama-server with --mmproj).
    vision_models: list[str] = field(default_factory=lambda: ["chat"])
    # A picture model in the swapper (an OpenAI-style /v1/images/generations server), e.g. "image". Empty = off.
    image_model: str = ""
    image_size: str = "768x768"
    # Other picture models to offer beside image_model, as name: short description (e.g. a faster one).
    image_models: dict = field(default_factory=dict)

    def picture_models(self) -> dict:
        """Every picture model OMEGA may use, the default first, as name: description."""
        out = {self.image_model: (self.image_models or {}).get(self.image_model, "")} if self.image_model else {}
        out.update({k: str(v or "") for k, v in (self.image_models or {}).items() if k != self.image_model})
        return out
    # omega-swap's llama-swap.yaml (models trained in Omega are added beside it, in llama-swap.trained.yaml).
    # Empty: the data folder's llama-swap.yaml, else the one beside the code, like the launcher.
    swap_config: str = ""
    # The llama-server binary that runs trained GGUFs. Empty: the one the swapper's models use, else one found.
    llama_server: str = ""

    def swap_config_path(self) -> Path | None:
        if self.swap_config:
            return Path(self.swap_config).expanduser()
        for p in (self.data / "llama-swap.yaml", ROOT / "llama-swap.yaml"):
            if p.exists():
                return p
        return None
    # Per-model request fields for thinking off / low / on. "default" applies to models not listed.
    # llama.cpp's Qwen templates take a top-level reasoning_effort; Gemma ignores it.
    thinking: dict = field(default_factory=dict)
    # Where these settings live, and whether that file was missing (then the setup wizard shows).
    source: Path = field(default_factory=lambda: config_path(), repr=False)
    first_run: bool = False

    @property
    def data(self) -> Path:
        p = Path(os.path.expanduser(self.data_dir))
        p.mkdir(parents=True, exist_ok=True)
        return p


def _fill(cls, raw: dict | None):
    obj = cls()
    for k, v in (raw or {}).items():
        if hasattr(obj, k):
            setattr(obj, k, v)
    return obj


def config_path(path: str | os.PathLike | None = None) -> Path:
    """config.yaml: the given path, else OMEGA_CONFIG, else the one beside the code."""
    return Path(path or os.environ.get("OMEGA_CONFIG") or ROOT / "config.yaml").expanduser()


def reload_into(cfg: Config) -> None:
    """Read config.yaml again into the same object, so everything holding it sees the new settings."""
    new = load(cfg.source)
    for k, v in vars(new).items():
        setattr(cfg, k, v)


def load(path: str | os.PathLike | None = None) -> Config:
    path = config_path(path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    raw = raw or {}
    cfg = Config()
    cfg.source, cfg.first_run = path, not path.exists()
    if os.environ.get("OMEGA_DATA") and "data_dir" not in raw:
        cfg.data_dir = os.environ["OMEGA_DATA"]  # the installed app keeps its data in the system's usual place
    for k, v in raw.items():
        if k == "llm":
            cfg.llm = _fill(LLM, v)
        elif k == "hermes":
            cfg.hermes = _fill(Hermes, v)
        elif k == "search":
            cfg.search = _fill(Search, v)
        elif k == "figures":
            cfg.figures = _fill(Figures, v)
        elif hasattr(cfg, k) and k not in ("source", "first_run"):
            setattr(cfg, k, v)
    return cfg
