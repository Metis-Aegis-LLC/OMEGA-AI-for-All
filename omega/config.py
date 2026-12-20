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
class Remote:
    """A model served by another node's OpenAI-compatible endpoint (for example another OMEGA's swapper).
    OMEGA only calls it; it never loads or unloads it."""
    base_url: str = ""
    api_key: str = ""
    description: str = ""
    timeout_s: float = 900.0


@dataclass
class Participant:
    """An external conversational participant: a mind with its own memory and rules, reached over HTTP. OMEGA sends one
    message per turn and shows the reply. It never loads, unloads, pauses or trains a participant (it has no way to)."""
    url: str = ""
    key: str = ""
    # An opaque, signed identity token for the person using this OMEGA, issued by the participant's operator.
    # Sent with every turn; the participant decides who is speaking from it, never from the message text.
    speaker_token: str = ""
    description: str = ""
    timeout_s: float = 900.0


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
    # false: this node loads no models. The swapper is never started, "free the memory" and crash-clearing are off,
    # picture models are off, and only the chat model (an already-running server OMEGA just calls) and remote_models
    # can be used.
    local_models: bool = True
    # false: the Training tab and its /api/train routes are off.
    training: bool = True
    # Models on other nodes: name -> {base_url, api_key, description}. Plan steps can use them like local ones.
    remote_models: dict = field(default_factory=dict)
    # External participants: name -> {url, key, speaker_token, description}.
    participants: dict = field(default_factory=dict)

    def usable_models(self) -> dict:
        """Every model name OMEGA may call, as name: description."""
        out = dict(self.models) if self.local_models else {
            k: v for k, v in self.models.items() if k == self.llm.chat_model}
        if not self.local_models and self.llm.chat_model not in out:
            out[self.llm.chat_model] = "The chat model."
        out.update({k: (r.description or "A model on another node.") for k, r in self.remote_models.items()})
        return out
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


def tls_files(cfg: Config) -> tuple[str, str] | None:
    """(cert, key) when both are set and both files exist, else None. OMEGA serves https only then;
    with the files missing it falls back to plain http, and everything that builds OMEGA's address must agree."""
    if not (cfg.tls_cert and cfg.tls_key):
        return None
    cert, key = os.path.expanduser(cfg.tls_cert), os.path.expanduser(cfg.tls_key)
    return (cert, key) if os.path.isfile(cert) and os.path.isfile(key) else None


def cert_name(cert: str) -> str:
    """The first exact (non-wildcard) DNS name in a certificate, or "" if it can't be read.
    A browser accepts the certificate only for that name, not for the node's IP address."""
    try:
        import ssl
        info = ssl._ssl._test_decode_cert(cert)  # stdlib; there is no public way to read a cert file's names
    except Exception:
        return ""
    for kind, value in info.get("subjectAltName", ()):
        if kind == "DNS" and "*" not in value:
            return value
    return ""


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
        elif k == "remote_models":
            cfg.remote_models = {str(n): _fill(Remote, r) for n, r in (v or {}).items() if (r or {}).get("base_url")}
        elif k == "participants":
            cfg.participants = {str(n): _fill(Participant, r) for n, r in (v or {}).items() if (r or {}).get("url")}
        elif hasattr(cfg, k) and k not in ("source", "first_run"):
            setattr(cfg, k, v)
    if not cfg.local_models:
        cfg.image_model, cfg.image_models = "", {}
    cfg.models = cfg.usable_models()
    return cfg
