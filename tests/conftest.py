import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fake_llm  # noqa: E402
from omega import config  # noqa: E402

PASSAGES = [
    {"kind": "encyclopedia", "source_name": "Wikipedia", "title": "Pendulum", "detail": "Section: Period",
     "url": "https://en.wikipedia.org/wiki/Pendulum",
     "text": "The period of a simple pendulum depends on its length and the local strength of gravity. "
             "For small swings a pendulum about 1 metre long has a period of about 2 seconds."},
]


@pytest.fixture(scope="session")
def fake_url():
    return fake_llm.start()


@pytest.fixture
def cfg(tmp_path, fake_url, monkeypatch):
    c = config.Config()
    c.data_dir = str(tmp_path / "data")
    c.assistant_name = "Tester"
    c.llm.base_url = fake_url + "/v1"
    c.hermes.base_url = fake_url + "/hermes/v1"
    c.models = {"chat": "chat model", "coder": "coding model"}

    async def fake_retrieve(self, question, queries):
        import time
        return [dict(p, id=f"S{i}", score=3, retrieved_at=time.time()) for i, p in enumerate(PASSAGES, 1)]

    monkeypatch.setattr("omega.pyr.retrieval.Retriever.retrieve", fake_retrieve)
    fake_llm.CALLS.clear()
    return c
