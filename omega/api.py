"""OMEGA v0.2's routes beside the chat: sessions, lessons, speech, character sheets, compare, notes, tasks, prefs.

Each part keeps its records in the JSON store (omega/store.py). Model calls go through the swapper like
everything else, so one model is loaded at a time and a running plan locks them all out.
"""
from __future__ import annotations

import asyncio
import datetime
import io
import json
import random
import re
import time

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse

from . import learn as L
from .speech import Speech, SpeechError, VOICE_LANGS, clean_for_speech, words_heard
from .store import Store

PREFS_DEFAULT = {
    "grade": -1,                 # Adult
    "cooldown_minutes": 180,     # Pŷr's default gap between the check and the quiz
    "language": "es>en",         # the last language pair picked for a language lesson
    "lesson_thinking": "low",    # lessons, quizzes and grading: low reasoning keeps them to a minute or two
    "chat_thinking": "on",
    "voice": 0, "voice_speed": 1.0, "voice_lang": "en",
    "speak_replies": False,
}
MAX_UPLOAD = 15 * 1024 * 1024


def sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


def thinking_params(cfg, model: str, level: str) -> dict:
    """Request fields that set how hard a model thinks: off, low or on (its default)."""
    per = (cfg.thinking or {}).get(model) or (cfg.thinking or {}).get("default") or {}
    if level in per:
        return dict(per[level] or {})
    return {"off": {"reasoning_effort": "off"}, "low": {"reasoning_effort": "low"}}.get(level, {})


def setup(app, cfg, conductor, data, all_models=None):
    available_models = all_models or (lambda: cfg.models)
    sessions, lessons = Store(data, "sessions"), Store(data, "lessons")
    sheets, notes, tasks, compares = Store(data, "sheets"), Store(data, "notes"), Store(data, "tasks"), Store(data, "compare")
    images, drawing = Store(data, "images"), asyncio.Lock()
    speech = Speech(data / "speech")
    prefs_path = data / "prefs.json"
    app.state.speech = speech
    r = APIRouter(prefix="/api")

    def prefs() -> dict:
        try:
            return {**PREFS_DEFAULT, **json.loads(prefs_path.read_text(encoding="utf-8"))}
        except (OSError, json.JSONDecodeError):
            return dict(PREFS_DEFAULT)

    def locked():
        if conductor.active:
            raise HTTPException(409, f"locked: run {conductor.active} is in progress")

    def get(store: Store, rid: str) -> dict:
        try:
            return store.get(rid)
        except KeyError:
            raise HTTPException(404, "not found")

    # ---- prefs ---------------------------------------------------------------------------------

    @r.get("/prefs")
    async def get_prefs():
        return prefs()

    @r.put("/prefs")
    async def put_prefs(body: dict):
        p = prefs()
        for k, v in body.items():
            if k in PREFS_DEFAULT and type(v) in (type(PREFS_DEFAULT[k]), int, float, bool, str):
                p[k] = v
        prefs_path.write_text(json.dumps(p), encoding="utf-8")
        return p

    # ---- chat sessions -------------------------------------------------------------------------

    @r.get("/sessions")
    async def list_sessions():
        return [{k: s.get(k) for k in ("id", "title", "updated", "sheet", "pinned")} | {"count": len(s.get("messages", []))}
                for s in sessions.all()]

    @r.post("/sessions")
    async def new_session(body: dict):
        return sessions.put({"title": (body.get("title") or "New chat")[:80], "messages": body.get("messages") or [],
                             "sheet": body.get("sheet"), "model": body.get("model"),
                             "participant_conv": body.get("participant_conv")})

    @r.get("/sessions/{sid}")
    async def get_session(sid: str):
        return get(sessions, sid)

    @r.put("/sessions/{sid}")
    async def put_session(sid: str, body: dict):
        s = get(sessions, sid)
        for k in ("title", "messages", "sheet", "model", "pinned", "participant_conv"):
            if k in body:
                s[k] = body[k]
        s["messages"] = s.get("messages", [])[-200:]
        return sessions.put(s)

    @r.delete("/sessions/{sid}")
    async def del_session(sid: str):
        sessions.delete(sid)
        return {"ok": True}

    # ---- uploads: text out of files, images kept as data URLs by the page ------------------------

    @r.post("/upload")
    async def upload(file: UploadFile = File(...)):
        raw = await file.read(MAX_UPLOAD + 1)
        if len(raw) > MAX_UPLOAD:
            raise HTTPException(413, "That file is over 15 MB.")
        name = file.filename or "file"
        if name.lower().endswith(".pdf") or raw[:4] == b"%PDF":
            try:
                from pypdf import PdfReader
                text = "\n\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(raw)).pages[:80])
            except ImportError:
                raise HTTPException(415, "Reading PDFs needs pypdf on the node (pip install pypdf).")
            except Exception as e:
                raise HTTPException(422, f"Couldn't read that PDF: {type(e).__name__}")
        else:
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                raise HTTPException(415, "Only text, code, Markdown, CSV, JSON and PDF files can be read. Images go in as pictures.")
        return {"name": name, "chars": len(text), "text": text[:120_000], "cut": len(text) > 120_000}

    # ---- lessons (Pŷr) ---------------------------------------------------------------------------

    def teacher():
        p = prefs()
        return L.Teacher(conductor.llm, cfg.llm.chat_model, cfg.search, data / "cache",
                         thinking_params(cfg, cfg.llm.chat_model, p["lesson_thinking"]))

    def lesson_view(l: dict) -> dict:
        return l | {"stage": L.stage(l), "grade_label": L.grade_label(l.get("grade", -1)),
                    "language_names": [x[0] for x in (L.language_pair(l.get("language")) or [])]}

    @r.get("/learn/languages")
    async def languages():
        return {"languages": [{"name": n, "code": c, "voice": c in VOICE_LANGS} for n, c, _ in L.LANGUAGES],
                "grades": [{"value": g, "label": L.grade_label(g)} for g in [-1] + list(range(13))]}

    @r.get("/learn/lessons")
    async def list_lessons():
        return [{k: l.get(k) for k in ("id", "title", "topic", "updated", "created", "language", "grade", "status", "quiz_at")}
                | {"stage": L.stage(l)} for l in lessons.all()]

    @r.get("/learn/lessons/{lid}")
    async def get_lesson(lid: str):
        return lesson_view(get(lessons, lid))

    @r.delete("/learn/lessons/{lid}")
    async def del_lesson(lid: str):
        lessons.delete(lid)
        return {"ok": True}

    @r.post("/learn/lessons")
    async def new_lesson(body: dict):
        locked()
        topic = (body.get("topic") or "").strip()
        if len(topic) < 3:
            raise HTTPException(422, "Say what you'd like to learn.")
        p = prefs()
        lang = body.get("language") if L.language_pair(body.get("language")) else None
        try:
            grade = int(body.get("grade", p["grade"]))
        except (TypeError, ValueError):
            raise HTTPException(422, "grade isn't valid")
        lesson = {"topic": topic[:300], "prior": (body.get("prior") or "")[:1000], "grade": grade,
                  "language": lang, "status": "writing", "attempts": [], "notes_text": ""}
        lesson = lessons.put(lesson)
        if lang:
            await put_prefs({"language": lang})

        async def gen():
            queue: asyncio.Queue = asyncio.Queue()

            async def progress(msg):
                await queue.put(msg)

            task = asyncio.create_task(teacher().create(lesson, progress))
            yield sse({"type": "started", "id": lesson["id"]})
            while not task.done() or not queue.empty():
                try:
                    yield sse({"type": "progress", "text": await asyncio.wait_for(queue.get(), 0.5)})
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
            try:
                done = task.result()
            except Exception as e:
                lesson.update(status="failed", error=str(e)[:400])
                lessons.put(lesson)
                yield sse({"type": "error", "text": str(e)[:400]})
                return
            lessons.put(done)
            yield sse({"type": "lesson", "lesson": lesson_view(done)})

        return StreamingResponse(gen(), media_type="text/event-stream")

    @r.put("/learn/lessons/{lid}/notes")
    async def lesson_notes(lid: str, body: dict):
        l = get(lessons, lid)
        if L.stage(l) == "quiz_open":
            raise HTTPException(409, "Notes close while you answer: recalling it yourself is what makes it stick.")
        l["notes_text"] = (body.get("text") or "")[:50_000]
        return lesson_view(lessons.put(l))

    @r.post("/learn/lessons/{lid}/check")
    async def finish_check(lid: str, body: dict):
        """Your verdict on each cited claim: matches or doesn't. Finishing starts the cooldown."""
        l = get(lessons, lid)
        verdicts = body.get("verdicts") or {}
        for i, c in enumerate(l.get("claims", [])):
            v = verdicts.get(str(i))
            if v in ("yes", "no"):
                c["user"] = v
        if body.get("finish"):
            cited = [c for c in l["claims"] if c.get("kind") == "cited"]
            if any(not c.get("user") for c in cited):
                raise HTTPException(422, "Check every cited claim first: open its passage and say whether it matches.")
            now = time.time()
            try:
                minutes = max(0, int(body.get("cooldown_minutes", prefs()["cooldown_minutes"])))
            except (TypeError, ValueError):
                raise HTTPException(422, "cooldown_minutes isn't valid")
            l.update(check_done_at=now, quiz_at=now + minutes * 60)
        return lesson_view(lessons.put(l))

    @r.post("/learn/lessons/{lid}/quiz")
    async def start_quiz(lid: str, body: dict | None = None):
        locked()
        l = get(lessons, lid)
        st = L.stage(l)
        if st == "cooldown" and (body or {}).get("now"):
            l["quiz_at"] = time.time()
            st = "quiz_ready"
        if st == "quiz_open":
            return lesson_view(l)
        if st != "quiz_ready":
            raise HTTPException(409, {"cooldown": "The quiz isn't ready yet: the gap before it is part of how it works.",
                                      "needs_check": "Check the lesson's citations first."}.get(st, f"Not now ({st})."))
        qs = await teacher().quiz(l)
        l.setdefault("attempts", []).append({"at": time.time(), "pending": True, "items": qs})
        return lesson_view(lessons.put(l))

    @r.post("/learn/lessons/{lid}/answers")
    async def answer_quiz(lid: str, body: dict):
        locked()
        l = get(lessons, lid)
        if L.stage(l) != "quiz_open":
            raise HTTPException(409, "There's no open quiz on this lesson.")
        att = l["attempts"][-1]
        answers = body.get("answers") or []
        if not isinstance(answers, list):
            raise HTTPException(422, "answers must be a list")
        for i, it in enumerate(att["items"]):
            raw = answers[i] if i < len(answers) else ""
            it["answer"] = ("" if raw is None else str(raw))[:2000]
        grades = await teacher().grade(l, att["items"])
        for it, g in zip(att["items"], grades):
            it.update(correct=g["correct"], feedback=g["feedback"])
        att.pop("pending", None)
        att["at"] = time.time()
        return lesson_view(lessons.put(l))

    @r.post("/learn/lessons/{lid}/reteach")
    async def reteach(lid: str):
        locked()
        l = get(lessons, lid)
        if L.stage(l) != "reteach":
            raise HTTPException(409, "A re-teach comes after a quiz that didn't pass.")
        missed = [i for i in l["attempts"][-1]["items"] if not i.get("correct")]
        l["reteach"] = await teacher().reteach(l, missed)
        l["reteach_attempt"] = len(l["attempts"]) - 1
        now = time.time()
        l["quiz_at"] = now + max(0, int(prefs()["cooldown_minutes"])) * 60
        return lesson_view(lessons.put(l))

    @r.post("/learn/lessons/{lid}/corrections")
    async def corrections(lid: str, body: dict):
        locked()
        l = get(lessons, lid)
        if L.stage(l) != "correction":
            raise HTTPException(409, "No corrections are waiting on this lesson.")
        att = l["attempts"][-1]
        todo = [i for i in att["items"] if not i.get("correct") and not i.get("correction_accepted")]
        given = body.get("corrections") or {}
        for k, it in enumerate(todo):
            it["correction"] = (given.get(str(k)) or "")[:2000]
        grades = await teacher().grade(l, todo, corrections=True)
        for it, g in zip(todo, grades):
            it.update(correction_accepted=g["correct"], correction_feedback=g["feedback"])
        return lesson_view(lessons.put(l))

    @r.post("/learn/lessons/{lid}/seed")
    async def seed(lid: str):
        locked()
        l = get(lessons, lid)
        if L.stage(l) != "seed_pending":
            raise HTTPException(409, "The seed comes after the quiz is passed and corrected.")
        s = await teacher().seed(l)
        l["seed"] = s | {"at": time.time()}
        return lesson_view(lessons.put(l))

    @r.get("/learn/progress")
    async def learn_progress():
        return L.progress(lessons.all())

    # ---- speech -----------------------------------------------------------------------------------

    @r.get("/speech")
    async def speech_status():
        return speech.status()

    @r.post("/speech/download/{which}")
    async def speech_download(which: str):
        if which not in ("voice", "ears"):
            raise HTTPException(404)
        asyncio.create_task(speech.download(which))
        await asyncio.sleep(0.2)
        return speech.status()

    @r.post("/speech/say")
    async def say(body: dict):
        p = prefs()
        try:
            wav = await asyncio.to_thread(speech.say, body.get("text", ""), body.get("lang") or p["voice_lang"],
                                          body.get("voice", p["voice"]), body.get("speed", p["voice_speed"]))
        except SpeechError as e:
            raise HTTPException(503, str(e))
        return Response(wav, media_type="audio/wav")

    @r.post("/speech/listen")
    async def listen(request: Request):
        audio = await request.body()
        if len(audio) > 20 * 1024 * 1024:
            raise HTTPException(413, "That recording is too long.")
        try:
            text = await asyncio.to_thread(speech.listen, audio)
        except SpeechError as e:
            raise HTTPException(503, str(e))
        target = request.query_params.get("target")
        out = {"text": text}
        if target:
            words = words_heard(target, text, request.query_params.get("lang", "en"))
            out |= {"words": words, "score": round(100 * sum(w["heard"] for w in words) / max(1, len(words)))}
        return out

    @r.post("/speech/unload")
    async def speech_unload():
        speech.unload()
        return speech.status()

    async def idle_unloader():
        while True:
            await asyncio.sleep(60)
            speech.unload_if_idle()

    app.state.background = [idle_unloader]

    # ---- character sheets (Hermēneus) -------------------------------------------------------------

    SHEET_FIELDS = {"name": str, "model": str, "system": str, "voice": int, "voice_lang": str, "speed": float,
                    "thinking": str, "color": str, "memory": int, "greeting": str}
    VOICE_PROMPT = ("You are talking out loud with the user, like a phone call. Answer conversationally in short turns of "
                    "one to four sentences. No Markdown, lists, code or emoji: everything you write is spoken. Ask a short "
                    "question back when it helps.")

    @r.get("/sheets")
    async def list_sheets():
        out = sheets.all()
        if not out:
            out = [sheets.put({"name": cfg.assistant_name, "model": cfg.llm.chat_model, "system": VOICE_PROMPT, "voice": 0,
                               "voice_lang": "en", "speed": 1.0, "thinking": "off", "color": "#FFC9A8", "memory": 20,
                               "greeting": "Hi. I'm listening."})]
        return out

    @r.post("/sheets")
    async def save_sheet(body: dict):
        doc = get(sheets, body["id"]) if body.get("id") else {"system": VOICE_PROMPT, "history": []}
        for k, t in SHEET_FIELDS.items():
            if k in body and body[k] is not None:
                try:
                    doc[k] = t(body[k])
                except (TypeError, ValueError):
                    raise HTTPException(422, f"{k} isn't valid")
        if not doc.get("name"):
            raise HTTPException(422, "A sheet needs a name.")
        if doc.get("model") not in list(available_models()) + ["hermes"]:
            doc["model"] = cfg.llm.chat_model
        return sheets.put(doc)

    @r.delete("/sheets/{sid}")
    async def del_sheet(sid: str):
        sheets.delete(sid)
        return {"ok": True}

    @r.post("/sheets/{sid}/forget")
    async def forget_sheet(sid: str):
        s = get(sheets, sid)
        s["history"] = []
        return sheets.put(s)

    @r.get("/sheets/export")
    async def export_sheets():
        out = [{k: s.get(k) for k in SHEET_FIELDS} for s in sheets.all()]
        return Response(json.dumps(out, indent=1, ensure_ascii=False), media_type="application/json",
                        headers={"Content-Disposition": "attachment; filename=omega-sheets.json"})

    @r.post("/talk/{sid}")
    async def talk(sid: str, body: dict):
        """One turn of a voice conversation: the reply streams as text, sentence by sentence."""
        locked()
        s = get(sheets, sid)
        said = (body.get("text") or "").strip()
        if not said:
            raise HTTPException(422, "Nothing was heard.")
        history = (s.get("history") or [])[-2 * max(1, int(s.get("memory", 20))):]
        msgs = [{"role": "system", "content": s.get("system") or VOICE_PROMPT}] + history + [{"role": "user", "content": said}]
        model = s.get("model") or cfg.llm.chat_model
        if model == "hermes" and not cfg.hermes.enabled:
            raise HTTPException(409, "Hermes Agent is turned off in config.yaml")
        client = conductor.hermes if model == "hermes" else conductor.llm
        name = cfg.hermes.model if model == "hermes" else model
        params = {} if model == "hermes" else thinking_params(cfg, model, s.get("thinking", "off"))

        async def gen():
            text, buf = [], ""
            try:
                async for ch in client.stream(name, msgs, **params):
                    if ch.kind != "text":
                        continue
                    text.append(ch.text)
                    buf += ch.text
                    while True:
                        m = re.search(r"([.!?。！？])(\s+|$)", buf)
                        if not m or m.end() == len(buf) and not m.group(2):
                            break
                        sentence, buf = buf[:m.end()].strip(), buf[m.end():]
                        if clean_for_speech(sentence):
                            yield sse({"type": "sentence", "text": sentence})
                if buf.strip():
                    yield sse({"type": "sentence", "text": buf.strip()})
                reply = "".join(text).strip()
                s2 = get(sheets, sid)
                s2["history"] = ((s2.get("history") or []) + [{"role": "user", "content": said},
                                                               {"role": "assistant", "content": reply}])[-80:]
                sheets.put(s2)
                yield sse({"type": "done", "text": reply})
            except Exception as e:
                yield sse({"type": "error", "text": str(e)[:300]})

        return StreamingResponse(gen(), media_type="text/event-stream")

    # ---- compare (blind, one model at a time) -----------------------------------------------------

    @r.post("/compare")
    async def compare(body: dict):
        locked()
        prompt = (body.get("prompt") or "").strip()
        avail = available_models()
        models = [m for m in (body.get("models") or list(avail)[:2]) if m in avail][:3]
        if not prompt or len(models) < 2:
            raise HTTPException(422, "Write a prompt and pick at least two models.")
        level = body.get("thinking", "off")
        doc = compares.put({"prompt": prompt[:8000], "models": models, "answers": [], "pick": None})

        async def gen():
            order = models[:]
            random.shuffle(order)
            yield sse({"type": "started", "id": doc["id"], "count": len(order)})
            for i, m in enumerate(order):
                yield sse({"type": "progress", "slot": i, "text": f"Loading model {i + 1} of {len(order)} and asking it…"})
                t0 = time.monotonic()
                try:
                    ans = await conductor.llm.complete(m, [{"role": "user", "content": prompt}], **thinking_params(cfg, m, level))
                    err = None
                except Exception as e:
                    ans, err = "", str(e)[:300]
                doc["answers"].append({"model": m, "text": ans, "error": err, "seconds": round(time.monotonic() - t0, 1)})
                compares.put(doc)
                yield sse({"type": "answer", "slot": i, "text": ans, "error": err, "seconds": doc["answers"][-1]["seconds"]})
            yield sse({"type": "done", "id": doc["id"]})

        return StreamingResponse(gen(), media_type="text/event-stream")

    @r.post("/compare/{cid}/pick")
    async def compare_pick(cid: str, body: dict):
        doc = get(compares, cid)
        slot = body.get("slot")
        if isinstance(slot, bool) or not isinstance(slot, int) or not (0 <= slot < len(doc.get("answers") or [])):
            raise HTTPException(422, "Pick one of the answers.")
        doc["pick"] = slot
        compares.put(doc)
        return {"models": [a["model"] for a in doc["answers"]], "pick": doc["pick"]}

    @r.get("/compare")
    async def compare_tally():
        wins: dict[str, int] = {}
        rounds = 0
        for d in compares.all():
            pick = d.get("pick")
            answers = d.get("answers") or []
            if isinstance(pick, int) and not isinstance(pick, bool) and 0 <= pick < len(answers):
                rounds += 1
                m = answers[pick]["model"]
                wins[m] = wins.get(m, 0) + 1
        return {"rounds": rounds, "wins": wins}

    # ---- notes and tasks (Odysseus) ----------------------------------------------------------------

    @r.get("/notes")
    async def list_notes():
        return [{k: n.get(k) for k in ("id", "title", "updated", "pinned")} | {"preview": (n.get("text") or "")[:120]}
                for n in notes.all()]

    @r.get("/notes/{nid}")
    async def get_note(nid: str):
        return get(notes, nid)

    @r.post("/notes")
    async def save_note(body: dict):
        doc = get(notes, body["id"]) if body.get("id") else {}
        doc["text"] = (body.get("text") or "")[:200_000]
        first = next((l.strip("# ").strip() for l in doc["text"].splitlines() if l.strip()), "")
        doc["title"] = (body.get("title") or first or "Untitled note")[:80]
        if "pinned" in body:
            doc["pinned"] = bool(body["pinned"])
        return notes.put(doc)

    @r.delete("/notes/{nid}")
    async def del_note(nid: str):
        notes.delete(nid)
        return {"ok": True}

    NOTE_ACTIONS = {
        "tidy": "Tidy this note: fix spelling and grammar, organise it under short headings with bullets where it helps. Keep every fact and the author's voice. Output only the note, in Markdown.",
        "summarize": "Summarise this note in 3-6 bullets, then list any open questions or to-dos it contains. Output Markdown only.",
        "continue": "Continue this note naturally for one or two more paragraphs in the same voice. Output only the new text.",
        "todos": "List every task or to-do in this note as one line each, starting with '- '. If there are none, reply: (none)",
    }

    @r.post("/notes/assist")
    async def note_assist(body: dict):
        locked()
        action = body.get("action")
        if action not in NOTE_ACTIONS:
            raise HTTPException(422, "Unknown note action.")
        text = (body.get("text") or "").strip()
        if not text:
            raise HTTPException(422, "The note is empty.")
        out = await conductor.llm.complete(cfg.llm.chat_model, [{"role": "system", "content": NOTE_ACTIONS[action]},
                                                                 {"role": "user", "content": text[:60_000]}],
                                           temperature=0.3, **thinking_params(cfg, cfg.llm.chat_model, "off"))
        return {"text": out}

    @r.get("/tasks")
    async def list_tasks():
        return sorted(tasks.all(), key=lambda t: (t.get("done", False), t.get("due") or "9999", -t.get("created", 0)))

    @r.post("/tasks")
    async def save_task(body: dict):
        doc = get(tasks, body["id"]) if body.get("id") else {"done": False}
        for k in ("title", "due", "done", "notes"):
            if k in body:
                doc[k] = body[k] if k == "done" else (str(body[k])[:500] if body[k] else "")
        if not doc.get("title"):
            raise HTTPException(422, "A task needs a title.")
        return tasks.put(doc)

    @r.delete("/tasks/{tid}")
    async def del_task(tid: str):
        tasks.delete(tid)
        return {"ok": True}

    # ---- pictures (drawn on the node by the swapper's image model) --------------------------------------

    @r.get("/images")
    async def list_images(lesson: str = ""):
        all_ = sorted(images.all(), key=lambda d: -d.get("created", 0))
        return [d for d in all_ if not lesson or (d.get("source") or {}).get("lesson") == lesson]

    @r.post("/images")
    async def draw(body: dict):
        locked()
        if not cfg.image_model:
            raise HTTPException(503, "No picture model is set up (image_model in config.yaml).")
        prompt = re.sub(r"\s+", " ", str(body.get("prompt") or "")).strip()[:1500]
        if not prompt:
            raise HTTPException(422, "Say what to draw.")
        size = body.get("size") or cfg.image_size
        model = body.get("model") or cfg.image_model
        if model not in cfg.picture_models():
            raise HTTPException(422, f"{model} is not one of OMEGA's picture models.")
        if size not in IMAGE_SIZES:
            raise HTTPException(422, f"Size must be one of {', '.join(IMAGE_SIZES)}.")
        if drawing.locked():
            raise HTTPException(409, "Already drawing a picture; this one can start when it finishes.")
        async with drawing:
            t0 = time.time()
            try:
                png = await conductor.llm.image(model, prompt, size)
            except Exception as e:
                raise HTTPException(502, f"the picture model didn't draw it: {e}")
            source = body.get("source") if isinstance(body.get("source"), dict) else {}
            doc = images.put({"prompt": prompt, "size": size, "model": model, "seconds": round(time.time() - t0),
                              "source": {k: str(v)[:80] for k, v in source.items() if k in ("lesson", "phrase", "chat")}})
            (images.dir / f"{doc['id']}.png").write_bytes(png_without_text(png))
            return doc

    @r.get("/images/{iid}.png")
    async def image_file(iid: str):
        get(images, iid)
        p = images.dir / f"{iid}.png"
        if not p.exists():
            raise HTTPException(404, "not found")
        return FileResponse(p, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @r.delete("/images/{iid}")
    async def del_image(iid: str):
        get(images, iid)
        images.delete(iid)
        (images.dir / f"{iid}.png").unlink(missing_ok=True)
        return {"ok": True}

    @r.get("/calendar.ics")
    async def calendar_ics():
        """Tasks with a due date and lesson quizzes still to take, as an iCalendar file to import elsewhere."""
        return Response(ics_calendar(tasks.all(), lessons.all(), cfg.assistant_name), media_type="text/calendar",
                        headers={"Content-Disposition": 'attachment; filename="omega.ics"'})

    app.include_router(r)
    return speech


IMAGE_SIZES = ("512x512", "768x768", "1024x1024", "768x1024", "1024x768")


def png_without_text(png: bytes) -> bytes:
    """Drop PNG text chunks (tEXt, zTXt, iTXt). Image servers can embed their whole generation script there,
    file paths included, and a saved picture is meant to be shared."""
    import struct
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        return png
    out, i = [png[:8]], 8
    while i + 8 <= len(png):
        (n,), kind = struct.unpack(">I", png[i:i + 4]), png[i + 4:i + 8]
        end = i + 12 + n
        if end > len(png):
            return png  # damaged: leave it as it came
        if kind not in (b"tEXt", b"zTXt", b"iTXt"):
            out.append(png[i:end])
        i = end
        if kind == b"IEND":
            break
    return b"".join(out)


def _ics_text(s: str) -> str:
    return (str(s).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r", "").replace("\n", "\\n"))[:300]


def _ics_fold(line: str) -> str:
    """RFC 5545: lines longer than 75 octets continue on the next line after a space."""
    out, b = [], line.encode()
    while len(b) > 75:
        cut = 75
        while cut and (b[cut] & 0xC0) == 0x80:  # never split a UTF-8 character
            cut -= 1
        out.append(b[:cut].decode()); b = b" " + b[cut:]
    out.append(b.decode())
    return "\r\n".join(out)


def ics_calendar(tasks: list[dict], lessons: list[dict], name: str = "OMEGA") -> str:
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//OMEGA AI for All//EN", f"X-WR-CALNAME:{_ics_text(name)}"]
    for t in tasks:
        due = str(t.get("due") or "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", due) or t.get("done"):
            continue
        d = due.replace("-", "")
        nxt = (datetime.date.fromisoformat(due) + datetime.timedelta(days=1)).strftime("%Y%m%d")
        lines += ["BEGIN:VEVENT", f"UID:task-{t['id']}@omega", f"DTSTAMP:{stamp}", f"DTSTART;VALUE=DATE:{d}",
                  f"DTEND;VALUE=DATE:{nxt}", f"SUMMARY:{_ics_text(t.get('title', 'Task'))}", "END:VEVENT"]
    for l in lessons:
        at = l.get("quiz_at")
        if not at or l.get("status") == "done" or L.stage(l) not in ("cooldown", "quiz_ready"):
            continue
        start = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(at))
        end = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(at + 15 * 60))
        lines += ["BEGIN:VEVENT", f"UID:quiz-{l['id']}-{int(at)}@omega", f"DTSTAMP:{stamp}", f"DTSTART:{start}",
                  f"DTEND:{end}", f"SUMMARY:{_ics_text('Recall quiz: ' + str(l.get('title') or l.get('topic') or 'lesson'))}",
                  "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(_ics_fold(x) for x in lines) + "\r\n"
