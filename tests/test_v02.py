"""v0.2: lessons, speech helpers, sheets, compare, notes, tasks, sessions, chat with pictures."""
import json
import os
import time

import fake_llm
import pytest
from fastapi.testclient import TestClient

from omega import learn as L
from omega.server import build_message, create_app
from omega.speech import clean_for_speech, words_heard


@pytest.fixture
def client(cfg, monkeypatch):
    async def no_images(self, titles, stems, limit=4):
        return [{"url": "https://upload.wikimedia.org/x.png", "page": "https://commons.wikimedia.org/x", "caption": "A pendulum",
                 "author": "Someone", "license": "CC BY-SA 4.0"}]
    monkeypatch.setattr("omega.learn.LessonSources.article_images", no_images)

    async def lesson_sources(self, topic, queries, pair):
        one = (await self.retrieve(topic, queries))[0]  # conftest's fake passage, no network
        return [dict(one, id=f"S{i}", text=one["text"] + f" (copy {i})") for i in (1, 2, 3)]
    monkeypatch.setattr("omega.learn.LessonSources.retrieve_lesson", lesson_sources)
    with TestClient(create_app(cfg)) as c:
        yield c


def events(r):
    return [json.loads(l[5:]) for l in r.text.splitlines() if l.startswith("data:")]


def test_parsers():
    qs = L.parse_questions("Q1: What sets the period? [S1][S3]\n**Q2:** Why? [S2]\nnoise")
    assert qs == [{"question": "What sets the period?", "ids": ["S1", "S3"]}, {"question": "Why?", "ids": ["S2"]}]
    g = L.parse_grades("G1: CORRECT — good [S1]\nG2: **INCORRECT** - missed it")
    assert g[1]["correct"] and not g[2]["correct"] and g[2]["feedback"] == "missed it"
    s = L.parse_seed("TARGET: a\nTARGET: b\n- TARGET: c\nANALOGY: swing")
    assert s == {"targets": ["a", "b", "c"], "analogy": "swing"}
    pr = L.parse_practice("text\n## Say it\n- «Hola» — hello [S2]\n- adiós — goodbye\n## After")
    assert pr == [{"text": "Hola", "meaning": "hello", "ids": ["S2"]}, {"text": "adiós", "meaning": "goodbye", "ids": []}]


def test_chart_values_are_checked_against_their_passages():
    passages = [{"id": "S1", "text": "A 1 metre pendulum has a period of 2 seconds; at 1,000 m it is 63 s."}]
    text, chart = L.take_chart("Body.\n```chart\ntype: line\ntitle: T\nunit: s\n- 1 m: 2 [S1]\n- 1000 m: 1,000 [S1]\n- 9 m: 6 [S1]\n```", passages)
    assert text == "Body." and chart["type"] == "line"
    assert [p["found"] for p in chart["points"]] == [True, True, False]
    _, none = L.take_chart("```chart\n- a: 5 [S1]\n- b: 7 [S1]\n```", passages)
    assert none is None  # no value found in its source: not drawn


def test_stage_and_progress():
    now = time.time()
    l = {"claims": [{"kind": "cited", "user": "no"}], "attempts": []}
    assert L.stage(l) == "needs_check"
    l.update(check_done_at=now, quiz_at=now + 60)
    assert L.stage(l, now) == "cooldown" and L.stage(l, now + 61) == "quiz_ready"
    l["attempts"] = [{"at": now, "items": [{"correct": True}] * 3 + [{"correct": False}] * 2}]
    assert L.stage(l) == "reteach"
    l["attempts"].append({"at": now, "items": [{"correct": True}] * 4 + [{"correct": False}]})
    assert L.stage(l) == "correction"
    l["attempts"][-1]["items"][-1]["correction_accepted"] = True
    assert L.stage(l) == "seed_pending"
    p = L.progress([l])
    got = {b["id"] for b in p["badges"] if b["unlocked"]}
    assert {"first_light", "sharp_eye", "phoenix"} <= got and p["xp"] > 0 and p["title"]


def test_language_prompts_and_pairs():
    assert L.language_pair("es>en")[0][0] == "Spanish" and L.language_pair("es>es") is None and L.language_pair("xx>en") is None
    line = L.language_line(L.language_pair("fr>en"), "lesson")
    assert "learning French" in line and "## Say it" in line
    assert "grade 3" in L.grade_line(3) and L.grade_line(-1) == ""
    wikt = L.wiktionary_definitions({"es": [{"partOfSpeech": "Noun", "language": "Spanish",
                                             "definitions": [{"definition": "<b>library</b>", "examples": ["la biblioteca"]}]}]},
                                    "biblioteca", "es")
    assert wikt[0]["text"] == "biblioteca (Spanish, noun): library. Example: la biblioteca"
    tat = L.tatoeba_sentences({"data": [{"id": 5, "lang": "spa", "text": "Hola.", "translations": [[{"lang": "eng", "text": "Hi."}]]}]},
                              "eng", "spa")
    assert tat[0]["text"] == "Hola. — Hi."
    imgs = L.wikimedia_images({"query": {"pages": [
        {"title": "File:Pendulum.jpg", "imageinfo": [{"mime": "image/jpeg", "width": 800, "thumburl": "t", "descriptionurl": "d",
                                                     "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 4.0"}}}]},
        {"title": "File:Logo.svg", "imageinfo": [{"mime": "image/svg", "width": 800, "thumburl": "t", "descriptionurl": "d",
                                                 "extmetadata": {"LicenseShortName": {"value": "CC0"}}}]},
        {"title": "File:Fair.jpg", "imageinfo": [{"mime": "image/jpeg", "width": 800, "thumburl": "t", "descriptionurl": "d",
                                                 "extmetadata": {"LicenseShortName": {"value": "Fair use"}}}]}]}})
    assert [i["caption"] for i in imgs] == ["Pendulum"]


def test_speech_helpers():
    assert clean_for_speech("**Hola** [S1] means hi. [no source] ```x```") == "Hola means hi."
    w = words_heard("¿Dónde está la biblioteca?", "donde esta biblioteca", "es")
    assert [x["heard"] for x in w] == [True, True, False, True]
    glued = words_heard("Él le pidió agua al camarero.", "él le pidió aguagua l camarero", "es")
    assert all(x["heard"] for x in glued)
    missed = words_heard("Él le pidió agua al camarero.", "él le pidió camarero", "es")
    assert [x["heard"] for x in missed] == [True, True, True, False, False, True]
    assert not any(x["heard"] for x in words_heard("Yo no quiero comida.", "dónde está la biblioteca", "es"))


def test_lesson_loop_end_to_end(client):
    client.put("/api/prefs", json={"cooldown_minutes": 0})
    r = client.post("/api/learn/lessons", json={"topic": "pendulum period", "language": "es>en"})
    ev = events(r)
    lesson = next(e for e in ev if e["type"] == "lesson")["lesson"]
    assert lesson["title"] == "Pendulum periods" and lesson["stage"] == "needs_check"
    assert lesson["chart"]["points"][0]["found"] and not lesson["chart"]["points"][1]["found"]
    assert [p["text"] for p in lesson["practice"]] == ["el péndulo", "dos segundos"]
    assert lesson["images"][0]["license"] == "CC BY-SA 4.0" and lesson["language_names"] == ["Spanish", "English"]
    lid = lesson["id"]
    cited = [i for i, c in enumerate(lesson["claims"]) if c["kind"] == "cited"]
    assert client.post(f"/api/learn/lessons/{lid}/check", json={"finish": True}).status_code == 422
    l = client.post(f"/api/learn/lessons/{lid}/check", json={"verdicts": {str(i): "yes" for i in cited}, "finish": True,
                                                            "cooldown_minutes": 30}).json()
    assert l["stage"] == "cooldown"
    assert client.post(f"/api/learn/lessons/{lid}/quiz").status_code == 409
    l = client.post(f"/api/learn/lessons/{lid}/quiz", json={"now": True}).json()  # "skip the wait"
    assert l["stage"] == "quiz_open"
    client.post(f"/api/learn/lessons/{lid}/answers", json={"answers": ["a"] * 5})  # passes, then reopen a fresh lesson state
    l = client.get(f"/api/learn/lessons/{lid}").json()
    assert l["stage"] == "seed_pending"
    r2 = events(client.post("/api/learn/lessons", json={"topic": "pendulum again"}))
    lid = next(e for e in r2 if e["type"] == "lesson")["lesson"]["id"]
    l = client.post(f"/api/learn/lessons/{lid}/check", json={"verdicts": {str(i): "yes" for i in cited}, "finish": True,
                                                            "cooldown_minutes": 0}).json()
    assert l["stage"] == "quiz_ready"
    assert client.put(f"/api/learn/lessons/{lid}/notes", json={"text": "my note"}).json()["notes_text"] == "my note"
    l = client.post(f"/api/learn/lessons/{lid}/quiz").json()
    assert l["stage"] == "quiz_open" and len(l["attempts"][-1]["items"]) == 5
    assert client.put(f"/api/learn/lessons/{lid}/notes", json={"text": "peek"}).status_code == 409  # notes close in the quiz
    l = client.post(f"/api/learn/lessons/{lid}/answers", json={"answers": ["a", "b", "c", "wrong", "wrong"]}).json()
    assert l["stage"] == "reteach"
    l = client.post(f"/api/learn/lessons/{lid}/reteach").json()
    assert l["reteach"] and l["stage"] == "quiz_ready"
    client.post(f"/api/learn/lessons/{lid}/quiz")
    l = client.post(f"/api/learn/lessons/{lid}/answers", json={"answers": ["a", "b", "c", "d", "wrong"]}).json()
    assert l["stage"] == "correction"
    l = client.post(f"/api/learn/lessons/{lid}/corrections", json={"corrections": {"0": "right now"}}).json()
    assert l["stage"] == "seed_pending"
    l = client.post(f"/api/learn/lessons/{lid}/seed").json()
    assert l["stage"] == "done" and len(l["seed"]["targets"]) == 3
    p = client.get("/api/learn/progress").json()
    assert p["xp"] > 100 and any(b["id"] == "polyglot" and b["unlocked"] for b in p["badges"])


def test_chat_pictures_files_and_model_choice(client):
    m = build_message({"role": "user", "content": "what is it", "images": ["data:image/png;base64,AAAA"],
                       "files": [{"name": "a.txt", "text": "hello"}]}, sees=True)
    assert m["content"][0]["text"].startswith("what is it") and "[Attached file: a.txt]" in m["content"][0]["text"]
    assert m["content"][1] == {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
    blind = build_message({"role": "user", "content": "x", "images": ["data:image/png;base64,AAAA"]}, sees=False)
    assert "can't see pictures" in blind["content"]
    r = client.post("/api/chat", json={"messages": [{"role": "user", "content": "hi"}], "model": "coder", "thinking": "off"})
    assert events(r)[-1] == {"type": "done", "model": "coder"}
    assert fake_llm.CALLS[-1]["model"] == "coder"


def test_agent_mode_goes_to_hermes(client):
    ev = events(client.post("/api/chat", json={"messages": [{"role": "user", "content": "save a file"}], "mode": "agent"}))
    assert any(e["type"] == "tool" and "write_file" in e["text"] for e in ev)
    assert "".join(e["text"] for e in ev if e["type"] == "text") == "Wrote notes.md with the formula."


def test_agent_mode_passes_pictures_only_when_hermes_sees(client, cfg):
    pic = "data:image/png;base64,iVBORw0KGgo="
    msg = {"messages": [{"role": "user", "content": "what is this?", "images": [pic]}], "mode": "agent"}
    events(client.post("/api/chat", json=msg))
    sent = fake_llm.CALLS[-1]["messages"][-1]["content"]
    assert isinstance(sent, str) and "can't see pictures" in sent
    cfg.hermes.sees_pictures = True
    assert client.get("/api/state").json()["hermes_vision"] is True
    events(client.post("/api/chat", json=msg))
    sent = fake_llm.CALLS[-1]["messages"][-1]["content"]
    assert sent[1] == {"type": "image_url", "image_url": {"url": pic}}


def test_sessions_sheets_talk_compare_notes_tasks(client):
    s = client.post("/api/sessions", json={"title": "First"}).json()
    client.put(f"/api/sessions/{s['id']}", json={"messages": [{"role": "user", "content": "hi"}]})
    assert client.get("/api/sessions").json()[0]["count"] == 1
    sheets = client.get("/api/sheets").json()
    assert sheets[0]["name"] == "Tester"
    sh = client.post("/api/sheets", json={"name": "Coach", "model": "coder", "voice": 3, "thinking": "off"}).json()
    ev = events(client.post(f"/api/talk/{sh['id']}", json={"text": "hello"}))
    assert [e["type"] for e in ev][-1] == "done" and any(e["type"] == "sentence" for e in ev)
    assert len(client.get("/api/sheets").json()[0]["history"]) == 2
    ev = events(client.post("/api/compare", json={"prompt": "say hi", "models": ["chat", "coder"]}))
    cid = ev[0]["id"]
    assert sum(e["type"] == "answer" for e in ev) == 2
    picked = client.post(f"/api/compare/{cid}/pick", json={"slot": 1}).json()
    assert sorted(picked["models"]) == ["chat", "coder"] and client.get("/api/compare").json()["rounds"] == 1
    n = client.post("/api/notes", json={"text": "# Groceries\n- milk"}).json()
    assert n["title"] == "Groceries"
    assert client.post("/api/notes/assist", json={"action": "tidy", "text": "milk"}).json()["text"].startswith("# Tidy")
    t = client.post("/api/tasks", json={"title": "Buy milk", "due": "2026-12-13"}).json()
    client.post("/api/tasks", json={"id": t["id"], "done": True})
    assert client.get("/api/tasks").json()[0]["done"] is True
    assert client.put("/api/prefs", json={"grade": 4, "bogus": 1}).json()["grade"] == 4


def test_upload_reads_text_and_refuses_binary(client):
    r = client.post("/api/upload", files={"file": ("notes.md", b"# hi", "text/markdown")}).json()
    assert r["text"] == "# hi"
    assert client.post("/api/upload", files={"file": ("x.bin", bytes([0xff, 0xfe, 0x00, 0x81]), "application/octet-stream")}).status_code == 415


def test_unload_button_asks_the_swapper(client):
    fake_llm.CLEARED.clear()
    r = client.post("/api/system/unload")
    assert r.status_code == 200 and fake_llm.CLEARED == ["(unload)"]


def test_calendar_export_has_due_tasks_and_quizzes(client):
    client.post("/api/tasks", json={"title": "Buy chalk, string; and a weight", "due": "2026-12-31"})
    client.post("/api/tasks", json={"title": "No date"})
    done = client.post("/api/tasks", json={"title": "Old", "due": "2026-01-01"}).json()
    client.post("/api/tasks", json={"id": done["id"], "done": True})
    r = client.get("/api/calendar.ics")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/calendar")
    body = r.text
    assert body.startswith("BEGIN:VCALENDAR\r\n") and body.endswith("END:VCALENDAR\r\n")
    assert "DTSTART;VALUE=DATE:20261231" in body and "DTEND;VALUE=DATE:20270101" in body
    assert r"SUMMARY:Buy chalk\, string\; and a weight" in body
    assert body.count("BEGIN:VEVENT") == 1
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))


def test_calendar_lists_a_waiting_quiz_with_a_long_title():
    from omega.api import ics_calendar
    now = time.time()
    lesson = {"id": "abc", "title": "Pedir en un café — " + "ñ" * 60, "claims": [{"kind": "cited", "user": "yes"}],
              "attempts": [], "check_done_at": now, "quiz_at": now + 3600}
    body = ics_calendar([], [lesson, {"id": "new", "claims": [{"kind": "cited", "user": "no"}], "attempts": [], "quiz_at": now}])
    assert body.count("BEGIN:VEVENT") == 1 and "UID:quiz-abc-" in body
    unfolded = body.replace("\r\n ", "")
    assert "SUMMARY:Recall quiz: Pedir en un café — " + "ñ" * 60 in unfolded
    assert all(len(line.encode()) <= 75 for line in body.split("\r\n"))


def test_pictures_are_drawn_saved_listed_and_deleted(client, cfg):
    r = client.post("/api/images", json={"prompt": "a cat"})
    assert r.status_code == 503 and "image_model" in r.json()["detail"]
    cfg.image_model = "image"
    assert client.get("/api/state").json()["image_model"] == "image"
    assert client.post("/api/images", json={"prompt": "a cat", "size": "999x1"}).status_code == 422
    doc = client.post("/api/images", json={"prompt": "  a  space cat ", "source": {"lesson": "L1", "phrase": 2, "evil": "x"}}).json()
    assert doc["prompt"] == "a space cat" and doc["size"] == "768x768" and doc["source"] == {"lesson": "L1", "phrase": "2"}
    assert fake_llm.CALLS[-1]["model"] == "image" and fake_llm.CALLS[-1]["size"] == "768x768"
    png = client.get(f"/api/images/{doc['id']}.png")
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")
    assert [d["id"] for d in client.get("/api/images?lesson=L1").json()] == [doc["id"]]
    assert client.get("/api/images?lesson=other").json() == []
    bad = client.post("/api/images", json={"prompt": "please fail"})
    assert bad.status_code == 502 and "16384 MiB" in bad.json()["detail"]
    assert client.delete(f"/api/images/{doc['id']}").json() == {"ok": True}
    assert client.get(f"/api/images/{doc['id']}.png").status_code == 404
    assert client.get("/api/images/../../config.png").status_code == 404


def test_saved_pictures_carry_no_generation_text():
    import struct, zlib
    from omega.api import png_without_text

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
           + chunk(b"iTXt", b"dgl\0\0\0\0\0model_path = /home/someone/models/x.gguf")
           + chunk(b"tEXt", b"parameters\0a cat") + chunk(b"IDAT", zlib.compress(b"\0\0\0\0")) + chunk(b"IEND", b""))
    clean = png_without_text(png)
    assert b"/home/" not in clean and b"parameters" not in clean
    assert b"IHDR" in clean and b"IDAT" in clean and clean.endswith(chunk(b"IEND", b""))
    assert png_without_text(b"not a png") == b"not a png"


def test_two_picture_models_quality_and_fast(client, cfg):
    cfg.image_model, cfg.image_models = "image", {"image": "Quality", "image-fast": "Fast"}
    assert client.get("/api/state").json()["image_models"] == {"image": "Quality", "image-fast": "Fast"}
    assert client.post("/api/images", json={"prompt": "a cat"}).json()["model"] == "image"
    fast = client.post("/api/images", json={"prompt": "a cat", "model": "image-fast"}).json()
    assert fast["model"] == "image-fast" and fake_llm.CALLS[-1]["model"] == "image-fast"
    assert client.post("/api/images", json={"prompt": "a cat", "model": "chat"}).status_code == 422


def test_hermes_questions_are_passed_on_and_answered(client, cfg):
    """Hermes's approval.request becomes a card; the answer goes back in Hermes's exact shape and is logged."""
    seen = []
    with client.stream("POST", "/api/chat", json={"messages": [{"role": "user", "content": "do the risky thing"}],
                                                  "mode": "agent"}) as r:
        for line in r.iter_lines():
            if not line.startswith("data:"):
                continue
            ev = json.loads(line[5:])
            seen.append(ev)
            if ev["type"] == "approval":
                card = ev["card"]
                assert card["command"] == "rm -rf build/" and card["reason"] == "recursive delete"
                assert [c["choice"] for c in card["choices"]] == ["once", "session", "always", "deny"]
                assert client.post(f"/api/approvals/{card['id']}", json={"choice": "nonsense"}).status_code == 422
                assert client.post(f"/api/approvals/{card['id']}", json={"choice": "deny"}).status_code == 200
                assert client.post(f"/api/approvals/{card['id']}", json={"choice": "once"}).status_code == 410
    assert "".join(e["text"] for e in seen if e["type"] == "text") == "Did not run it."
    assert list(fake_llm.ANSWERS.values())[-1] == {"choice": "deny", "request_id": card["id"], "execution_generation": 1}
    log = [json.loads(l) for l in (cfg.data / "approvals.jsonl").read_text().splitlines()]
    assert [e["event"] for e in log[-2:]] == ["asked", "answered"] and log[-1]["choice"] == "deny"


def test_hermes_refusals_are_shown(client):
    ev = events(client.post("/api/chat", json={"messages": [{"role": "user", "content": "format the disk"}], "mode": "agent"}))
    refused = [e["text"] for e in ev if e["type"] == "refused"]
    assert len(refused) == 1 and refused[0].startswith("BLOCKED (hardline)")


def test_setup_wizard_first_run_writes_config_and_only_the_listed_hermes_keys(cfg, tmp_path, monkeypatch, fake_url):
    from omega import wizard as W
    from omega.server import create_app
    home = tmp_path / "hermes"; home.mkdir()
    (home / ".env").write_text("API_SERVER_PORT=8650\n")
    trusted = tmp_path / "projects"; trusted.mkdir()
    cfg.source, cfg.first_run = tmp_path / "config.yaml", True
    sets = []

    async def fake_set(h, k, v):
        sets.append((k, v))
        if k.isupper():
            with open(h / ".env", "a") as f:
                f.write(f"{k}={v}\n")

    async def fake_get(h, k):
        return "120" if k == "approvals.timeout" else ""
    monkeypatch.setattr(W, "hermes_set", fake_set)
    monkeypatch.setattr(W, "hermes_get", fake_get)
    monkeypatch.setattr(W, "hermes_state", lambda *a: {"installed": True, "home": str(home), "install_url": "", "api_server": False, "port": 8650, "backend": "", "trusted": []})
    with TestClient(create_app(cfg)) as c:
        assert c.get("/api/ping").json()["setup"] is True
        info = c.get("/api/setup").json()
        assert info["recommended"]["sha256"] and info["machine"]["total_gib"] > 0
        assert c.post("/api/setup/apply", json={"agent": "full", "trusted": [], "llm": {}}).status_code == 422
        r = c.post("/api/setup/apply", json={"agent": "full", "trusted": [str(trusted)],
                                              "llm": {"source": "server", "url": fake_url + "/v1", "chat_model": "chat"}})
        assert r.status_code == 200, r.text
        out = r.json()
        keys = [k for k, _ in sets]
        assert keys[:3] == ["terminal.backend", "approvals.mode", "HERMES_WRITE_SAFE_ROOT"]
        assert dict(sets)["approvals.mode"] == "manual" and dict(sets)["terminal.backend"] == "local"
        assert str(trusted) in dict(sets)["HERMES_WRITE_SAFE_ROOT"]
        assert set(keys) <= {"terminal.backend", "approvals.mode", "HERMES_WRITE_SAFE_ROOT", "API_SERVER_ENABLED",
                             "API_SERVER_KEY", "model.provider", "model.base_url", "model.default"}
        assert any(b.endswith(tuple("0123456789")) and ".env.omega-backup-" in b for b in out["backups"])
        assert cfg.first_run is False and cfg.hermes.base_url.endswith(":8650/v1") and cfg.hermes.approval_timeout_s == 120
        if os.name != "nt":  # Windows has no POSIX file modes
            assert (tmp_path / "config.yaml").stat().st_mode & 0o077 == 0
        # Now a key is needed, like everywhere else
        assert c.get("/api/setup").status_code == 401
        assert c.get("/api/setup", headers={"X-Omega-Key": out["access_key"]}).status_code == 200


def test_sandbox_sets_docker_backend_only():
    from pathlib import Path
    from omega import wizard as W
    import pytest
    mp = pytest.MonkeyPatch()
    mp.setattr(W, "docker_state", lambda: {"running": True, "env": {}})
    assert W.hermes_changes("sandbox", [], Path("/x")) == [("terminal.backend", "docker"), ("terminal.docker_forward_env", "[]")]
    # A rootless engine off PATH: Hermes is told where the CLI and the socket are, and nothing else.
    mp.setattr(W, "docker_state", lambda: {"running": True, "env": {"DOCKER_HOST": "unix:///run/user/7/docker.sock",
                                                                     "HERMES_DOCKER_BINARY": "/opt/d/docker"}})
    assert W.hermes_changes("sandbox", [], Path("/x"))[2:] == [("DOCKER_HOST", "unix:///run/user/7/docker.sock"),
                                                              ("HERMES_DOCKER_BINARY", "/opt/d/docker")]
    mp.undo()
