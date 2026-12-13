"""Speech on the node: Supertonic 3 speaks (31 languages, 10 voices) and Omnilingual ASR listens (1,600+).

The same open models Pŷr runs on the phone, through sherpa-onnx (Apache 2.0). Audio comes from the
browser, is turned into text here and is never saved. Models are loaded the first time they're used,
after a memory check, and unloaded again after they've been idle for a while, so they never sit in
memory beside a model load that needs the room.
"""
from __future__ import annotations

import asyncio
import io
import re
import subprocess
import tarfile
import threading
import time
import wave
from pathlib import Path

import httpx

RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
MODELS = {
    "voice": {"dir": "sherpa-onnx-supertonic-3-tts-int8-2026-05-11", "release": "tts-models", "mb": 139,
              "label": "Supertonic 3 voice (31 languages)"},
    "ears": {"dir": "sherpa-onnx-omnilingual-asr-1600-languages-300M-ctc-int8-2025-11-12", "release": "asr-models",
             "mb": 350, "label": "Omnilingual ASR listening (1,600+ languages)"},
}
NOTICE = ("Speech runs on sherpa-onnx (Apache 2.0). Supertonic 3 (Supertone Inc.) is used under the BigScience "
          "OpenRAIL-M licence: don't use it to impersonate people, to pass machine speech off as human, or for "
          "anything unlawful. Omnilingual ASR (Meta) is Apache 2.0.")

# Supertonic 3's languages (Pŷr's Languages.kt, minus Chinese, which Supertonic doesn't speak).
VOICE_LANGS = ["ar", "bg", "cs", "da", "de", "el", "en", "es", "et", "fi", "fr", "hi", "hr", "hu", "id", "it", "ja",
               "ko", "lt", "lv", "nl", "pl", "pt", "ro", "ru", "sk", "sl", "sv", "tr", "uk", "vi"]
VOICES = [f"Voice {i + 1}" for i in range(10)]  # Supertonic 3 speaker ids 0-9
IDLE_UNLOAD_S = 600
MIN_FREE_MIB = 1200
SENTENCE = re.compile(r"(?<=[.!?。！？])\s+")


def mem_available_mib() -> int:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 1 << 30


class SpeechError(Exception):
    pass


class Speech:
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self._tts = None
        self._asr = None
        self._used = 0.0
        self._lock = threading.Lock()
        self.downloading: dict[str, str] = {}

    # ---- models on disk ------------------------------------------------------------------

    def path(self, which: str) -> Path:
        return self.root / MODELS[which]["dir"]

    def installed(self, which: str) -> bool:
        p = self.path(which)
        return p.is_dir() and any(p.glob("*.onnx"))

    def status(self) -> dict:
        try:
            import sherpa_onnx  # noqa: F401
            engine = True
        except ImportError:
            engine = False
        return {"engine": engine, "notice": NOTICE, "languages": VOICE_LANGS, "voices": VOICES,
                "models": {k: {"label": v["label"], "mb": v["mb"], "installed": self.installed(k),
                               "loaded": (self._tts if k == "voice" else self._asr) is not None,
                               "downloading": self.downloading.get(k)} for k, v in MODELS.items()}}

    async def download(self, which: str) -> None:
        """Fetch one model archive from sherpa-onnx's GitHub releases and unpack it safely."""
        m = MODELS[which]
        if self.installed(which) or which in self.downloading:
            return
        self.downloading[which] = "starting"
        part = self.root / (m["dir"] + ".tar.bz2.part")
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, read=300.0), follow_redirects=True) as c:
                async with c.stream("GET", f"{RELEASES}/{m['release']}/{m['dir']}.tar.bz2") as r:
                    r.raise_for_status()
                    total = int(r.headers.get("content-length", 0))
                    got = 0
                    with open(part, "wb") as f:
                        async for chunk in r.aiter_bytes(1 << 20):
                            f.write(chunk)
                            got += len(chunk)
                            self.downloading[which] = f"{got * 100 // total}%" if total else f"{got >> 20} MB"
            self.downloading[which] = "unpacking"
            await asyncio.to_thread(self._unpack, part)
        finally:
            part.unlink(missing_ok=True)
            self.downloading.pop(which, None)

    def _unpack(self, archive: Path) -> None:
        base = self.root.resolve()
        with tarfile.open(archive, "r:bz2") as t:
            for member in t.getmembers():
                target = (base / member.name).resolve()
                if base not in target.parents or member.issym() or member.islnk():
                    raise SpeechError(f"refusing to unpack {member.name}")
            t.extractall(base, filter="data")

    # ---- loading -------------------------------------------------------------------------

    def _need(self, which: str):
        if not self.installed(which):
            raise SpeechError(f"The {MODELS[which]['label']} model isn't downloaded yet. Get it in Settings → Speech.")
        if mem_available_mib() < MIN_FREE_MIB:
            raise SpeechError("Not enough free memory on the node to load the speech model right now.")

    def tts(self):
        import sherpa_onnx as s
        with self._lock:
            if self._tts is None:
                self._need("voice")
                d = self.path("voice")
                cfg = s.OfflineTtsConfig(model=s.OfflineTtsModelConfig(
                    supertonic=s.OfflineTtsSupertonicModelConfig(
                        duration_predictor=str(d / "duration_predictor.int8.onnx"),
                        text_encoder=str(d / "text_encoder.int8.onnx"),
                        vector_estimator=str(d / "vector_estimator.int8.onnx"),
                        vocoder=str(d / "vocoder.int8.onnx"), tts_json=str(d / "tts.json"),
                        unicode_indexer=str(d / "unicode_indexer.bin"), voice_style=str(d / "voice.bin")),
                    num_threads=4))
                self._tts = s.OfflineTts(cfg)
            self._used = time.time()
            return self._tts

    def asr(self):
        import sherpa_onnx as s
        with self._lock:
            if self._asr is None:
                self._need("ears")
                d = self.path("ears")
                self._asr = s.OfflineRecognizer.from_omnilingual_asr_ctc(
                    model=str(d / "model.int8.onnx"), tokens=str(d / "tokens.txt"), num_threads=4)
            self._used = time.time()
            return self._asr

    def unload_if_idle(self) -> bool:
        with self._lock:
            if (self._tts or self._asr) and time.time() - self._used > IDLE_UNLOAD_S:
                self._tts = self._asr = None
                return True
        return False

    def unload(self) -> None:
        with self._lock:
            self._tts = self._asr = None

    # ---- speaking and listening ----------------------------------------------------------

    def say(self, text: str, lang: str = "en", voice: int = 0, speed: float = 1.0) -> bytes:
        """WAV bytes for the text. Long text is spoken sentence by sentence and joined."""
        import numpy as np
        import sherpa_onnx as s
        text = clean_for_speech(text)
        if not text:
            raise SpeechError("Nothing to say.")
        lang = lang if lang in VOICE_LANGS else "en"
        tts = self.tts()
        parts = []
        for sentence in SENTENCE.split(text)[:40]:
            g = s.GenerationConfig()
            g.sid = max(0, min(9, int(voice)))
            g.speed = max(0.4, min(1.6, float(speed)))
            g.extra = {"lang": lang}
            a = tts.generate(sentence, g)
            parts.append(np.asarray(a.samples, dtype=np.float32))
            parts.append(np.zeros(int(a.sample_rate * 0.12), dtype=np.float32))
        pcm = (np.clip(np.concatenate(parts), -1, 1) * 32767).astype("<i2")
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(tts.sample_rate)
            w.writeframes(pcm.tobytes())
        return buf.getvalue()

    def listen(self, audio: bytes) -> str:
        """Text from any audio the browser sends (WAV or WebM/Ogg/MP4 through ffmpeg)."""
        import numpy as np
        x = decode_16k(audio)
        if x.size < 1600:
            return ""
        rec = self.asr()
        st = rec.create_stream()
        st.accept_waveform(16000, x.astype(np.float32))
        rec.decode_stream(st)
        return st.result.text.strip()


def decode_16k(audio: bytes):
    import numpy as np
    if audio[:4] == b"RIFF":
        try:
            with wave.open(io.BytesIO(audio)) as w:
                if w.getsampwidth() == 2 and w.getnchannels() == 1 and w.getframerate() == 16000:
                    return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
        except wave.Error:
            pass
    try:
        out = subprocess.run(["ffmpeg", "-v", "quiet", "-i", "pipe:0", "-ar", "16000", "-ac", "1", "-f", "s16le", "-"],
                             input=audio, capture_output=True, timeout=60).stdout
    except FileNotFoundError:
        raise SpeechError("ffmpeg isn't installed on the node, so only 16 kHz WAV audio can be read.")
    return np.frombuffer(out, dtype="<i2").astype(np.float32) / 32768


MARKUP = re.compile(r"\[(?:S\d+(?:\s*[,;]\s*S?\d+)*|no source)\]|```[\s\S]*?```|[*_#`>|]|!\[[^\]]*\]\([^)]*\)", re.I)
LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")


def clean_for_speech(text: str) -> str:
    """What should be heard: no citation markers, code, Markdown symbols or link targets."""
    text = LINK.sub(r"\1", text or "")
    text = MARKUP.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()[:4000]


def words_heard(target: str, heard: str, lang: str) -> list[dict]:
    """Pŷr's SpeechCheck: each word of the target, and whether it was heard (accents, case, punctuation ignored)."""
    import unicodedata

    def fold(s: str) -> str:
        s = unicodedata.normalize("NFD", s.lower())
        s = "".join(c for c in s if unicodedata.category(c) != "Mn")
        return re.sub(r"[^\w]+", "", s)

    def units(s: str) -> list[str]:
        if lang in ("zh", "ja"):
            return [c for c in s if c.isalnum()]
        return [w for w in s.split() if fold(w)]

    want, got = units(target), [fold(w) for w in units(heard)]
    a = [fold(w) for w in want]
    dp = [[0] * (len(got) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) - 1, -1, -1):
        for j in range(len(got) - 1, -1, -1):
            dp[i][j] = dp[i + 1][j + 1] + 1 if a[i] == got[j] else max(dp[i + 1][j], dp[i][j + 1])
    at, i, j = [-1] * len(a), 0, 0  # at[i]: index of the heard word that matched target word i
    while i < len(a) and j < len(got):
        if a[i] == got[j]:
            at[i] = j
            i, j = i + 1, j + 1
        elif dp[i + 1][j] >= dp[i][j + 1]:
            i += 1
        else:
            j += 1
    ok = [x >= 0 for x in at]
    if lang not in ("zh", "ja"):
        # Recognisers sometimes glue or split words ("agua al" heard as "aguagua l"). A missed word still counts
        # when it appears whole inside the heard words between its matched neighbours.
        for k in range(len(a)):
            if ok[k] or not a[k]:
                continue
            lo = max([at[x] for x in range(k) if at[x] >= 0], default=-1) + 1
            hi = min([at[x] for x in range(k + 1, len(a)) if at[x] >= 0], default=len(got))
            ok[k] = a[k] in "".join(got[lo:hi])
    return [{"word": w, "heard": ok[k]} for k, w in enumerate(want)]
