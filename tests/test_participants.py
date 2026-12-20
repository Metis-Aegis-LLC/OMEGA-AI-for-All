"""Local models off, training off, remote models, and external participants."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest


class FakeParticipant:
    """A participant that checks the key and speaker token, and closes when the text says 'goodbye'."""

    def __init__(self, key="k1", token="tok-alice"):
        self.key, self.token, self.seen, self.closed = key, token, [], set()
        me = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                if self.headers.get("Authorization") != f"Bearer {me.key}":
                    return self._json(401, {"error": "unauthorized"})
                return self._json(200, {"name": "fake"})

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                me.seen.append({"path": self.path, "req": req, "auth": self.headers.get("Authorization"),
                                "speaker": self.headers.get("X-Speaker-Token")})
                if self.headers.get("Authorization") != f"Bearer {me.key}":
                    return self._json(401, {"error": "unauthorized"})
                if self.headers.get("X-Speaker-Token") != me.token:
                    return self._json(403, {"error": "speaker not verified"})
                if req["conversation"] in me.closed:
                    return self._json(409, {"closed": True, "reply": ""})
                if "goodbye" in req["text"]:
                    me.closed.add(req["conversation"])
                    return self._json(200, {"reply": "Goodbye.", "closed": True, "notices": ["The conversation has ended."]})
                return self._json(200, {"reply": "echo: " + req["text"], "closed": False, "notices": [], "turn": len(me.seen)})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1/participant"


@pytest.fixture
def fake_participant():
    fp = FakeParticipant()
    yield fp
    fp.httpd.shutdown()


def _client(cfg):
    from fastapi.testclient import TestClient
    from omega.server import create_app
    return TestClient(create_app(cfg))


def _with_participant(cfg, fp, token="tok-alice"):
    from omega.config import Participant
    cfg.participants = {"friend": Participant(url=fp.url, key="k1", speaker_token=token, description="A friend.")}
    return cfg


def test_participant_turns_carry_key_and_speaker_token_and_no_history(cfg, fake_participant):
    with _client(_with_participant(cfg, fake_participant)) as c:
        st = c.get("/api/state").json()
        assert st["participants"] == {"friend": "A friend."}
        assert "k1" not in json.dumps(c.get("/api/participants").json())  # keys are never listed
        cid = c.post("/api/participants/friend/conversations").json()["id"]
        r1 = c.post("/api/participants/friend/say", json={"conversation": cid, "text": "hello"}).json()
        r2 = c.post("/api/participants/friend/say", json={"conversation": cid, "text": "again"}).json()
        assert r1["reply"] == "echo: hello" and r2["reply"] == "echo: again" and not r2["closed"]
        assert all(s["auth"] == "Bearer k1" and s["speaker"] == "tok-alice" for s in fake_participant.seen)
        assert fake_participant.seen[-1]["req"] == {"conversation": cid, "text": "again"}  # one message, no history
        assert c.get("/api/participants/friend/info").json()["ok"]


def test_closed_by_the_participant_is_closed_for_good(cfg, fake_participant):
    with _client(_with_participant(cfg, fake_participant)) as c:
        cid = c.post("/api/participants/friend/conversations").json()["id"]
        r = c.post("/api/participants/friend/say", json={"conversation": cid, "text": "goodbye then"}).json()
        assert r["closed"] and r["notices"] == ["The conversation has ended."]
        n = len(fake_participant.seen)
        again = c.post("/api/participants/friend/say", json={"conversation": cid, "text": "wait, one more"})
        assert again.status_code == 409 and "closed by friend" in again.json()["detail"]
        assert len(fake_participant.seen) == n  # refused here, before any request
        assert c.get(f"/api/participants/friend/conversations/{cid}").json()["closed"]
        # a new conversation is a new one
        cid2 = c.post("/api/participants/friend/conversations").json()["id"]
        assert c.post("/api/participants/friend/say", json={"conversation": cid2, "text": "hi"}).json()["reply"] == "echo: hi"


def test_a_participant_that_says_closed_with_409_is_closed_here_too(cfg, fake_participant):
    with _client(_with_participant(cfg, fake_participant)) as c:
        cid = c.post("/api/participants/friend/conversations").json()["id"]
        fake_participant.closed.add(cid)  # closed on the participant's side already
        r = c.post("/api/participants/friend/say", json={"conversation": cid, "text": "hi"}).json()
        assert r["closed"]
        assert c.post("/api/participants/friend/say", json={"conversation": cid, "text": "hi"}).status_code == 409


def test_an_unverified_speaker_gets_no_reply(cfg, fake_participant):
    with _client(_with_participant(cfg, fake_participant, token="forged")) as c:
        cid = c.post("/api/participants/friend/conversations").json()["id"]
        r = c.post("/api/participants/friend/say", json={"conversation": cid, "text": "hi"})
        assert r.status_code == 502 and "403" in r.json()["detail"]


def test_bad_ids_and_unknown_participants_are_refused(cfg, fake_participant):
    with _client(_with_participant(cfg, fake_participant)) as c:
        assert c.post("/api/participants/nobody/say", json={"conversation": "abcdef12", "text": "x"}).status_code == 404
        assert c.post("/api/participants/friend/say", json={"conversation": "../../etc", "text": "x"}).status_code == 400


def _paths(app):
    return set(app.openapi().get("paths", {}))


def test_participants_have_no_load_unload_pause_or_train_route(cfg, fake_participant):
    with _client(_with_participant(cfg, fake_participant)) as c:
        ours = [p for p in _paths(c.app) if p.startswith("/api/participants")]
    assert len(ours) >= 4 and not [p for p in ours if any(w in p for w in ("load", "pause", "resume", "train", "stop", "weights"))]


def test_local_models_off(cfg, fake_url):
    from omega.config import Remote
    cfg.local_models = False
    cfg.llm.chat_model = "chat"
    cfg.image_model = ""
    cfg.remote_models = {"far": Remote(base_url=fake_url + "/v1", description="On another node.")}
    cfg.models = cfg.usable_models()
    assert set(cfg.models) == {"chat", "far"}  # 'coder' (a local swapper model) is gone
    with _client(cfg) as c:
        assert c.post("/api/system/unload").status_code == 409
        assert c.post("/api/system/models/chat/clear").status_code == 409
        st = c.get("/api/state").json()
        assert st["local_models"] is False and set(st["models"]) == {"chat", "far"}


def test_router_sends_remote_models_to_their_node_and_refuses_local_ones(cfg, fake_url):
    import asyncio

    from omega.config import Remote
    from omega.llm import Router
    cfg.local_models = False
    cfg.llm.chat_model = "chat"
    cfg.llm.base_url = "http://127.0.0.1:9/v1"  # nothing there: the remote model must not go here
    cfg.remote_models = {"far": Remote(base_url=fake_url + "/v1")}
    r = Router.from_config(cfg)
    assert r.pick("far").base_url == fake_url + "/v1" and r.is_remote("far")
    with pytest.raises(RuntimeError, match="not served here"):
        r.pick("coder")
    out = asyncio.run(r.complete("far", [{"role": "user", "content": "hi"}]))
    assert isinstance(out, str)


def test_training_off_mounts_no_train_routes(cfg):
    cfg.training = False
    with _client(cfg) as c:
        assert not [p for p in _paths(c.app) if p.startswith("/api/train")]
        assert c.get("/api/train/runs").status_code == 404
        assert c.get("/api/state").json()["training"] is False
    cfg.training = True
    with _client(cfg) as c:
        assert [p for p in _paths(c.app) if p.startswith("/api/train")]


def test_config_reads_the_new_keys(tmp_path):
    from omega import config
    p = tmp_path / "config.yaml"
    p.write_text("local_models: false\ntraining: false\nllm: {chat_model: main}\nmodels: {main: m, other: o}\n"
                 "image_model: pic\nremote_models: {far: {base_url: 'http://x/v1', description: Far}}\n"
                 "participants: {friend: {url: 'http://y', key: k, speaker_token: t}, broken: {key: k}}\n")
    c = config.load(p)
    assert c.local_models is False and c.training is False and c.image_model == ""
    assert set(c.models) == {"main", "far"} and c.models["far"] == "Far"
    assert set(c.participants) == {"friend"} and c.participants["friend"].speaker_token == "t"


def test_searxng_results_without_a_host_are_left_out():
    import asyncio

    from omega.config import Search
    from omega.pyr.retrieval import Retriever

    class R(Retriever):
        def __init__(self):
            self.cfg = Search(searxng_url="http://s")

        async def _get_json(self, http, url, params):
            long = "x" * 80
            return {"results": [{"url": "http:///go/v1/abc", "title": "a", "content": long},
                                {"url": "https://example.org/p", "title": "b", "content": long}]}

        async def _cached(self, key, fetch):
            return await fetch()

        def _key(self, *a):
            return "k"
    out = asyncio.run(R()._searxng(None, "q"))
    assert [o["url"] for o in out] == ["https://example.org/p"]


def test_listing_a_participant_shows_only_its_own_conversations(tmp_path):
    from omega.participants import Conversations
    convs = Conversations(tmp_path)
    convs.save(convs.load("foo", "aaaaaa"))
    convs.save(convs.load("foo--bar", "bbbbbb"))  # its file name also starts with "foo--"
    assert [c["id"] for c in convs.list("foo")] == ["aaaaaa"]
    assert [c["id"] for c in convs.list("foo--bar")] == ["bbbbbb"]
