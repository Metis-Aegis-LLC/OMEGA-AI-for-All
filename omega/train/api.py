"""Routes for the Training tab (Gymnasion): /api/train/... Behind the access key like the rest of /api."""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from pathlib import Path

import httpx
import psutil
import yaml
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from .. import swap as swap_mod
from .. import wizard as W
from . import adapters as A
from . import data as D
from . import hardware as H
from . import jobs as J
from . import models as M
from . import recommend as R

INTENSITY = {"gentle": {"learning_rate": 1e-4, "lora_rank": 8, "lora_alpha": 16},
             "normal": {"learning_rate": 2e-4, "lora_rank": 16, "lora_alpha": 32},
             "strong": {"learning_rate": 3e-4, "lora_rank": 32, "lora_alpha": 64}}
QUANTS = ("q8_0", "f16", "bf16", "q4_k_m", "q5_k_m", "q6_k")
VERSION = "0.4"
EXAMPLE = Path(__file__).resolve().parent.parent.parent / "examples" / "training" / "unit-answers.jsonl"


def setup(app, cfg, swap_root) -> J.Jobs:
    r = APIRouter(prefix="/api/train")
    root = cfg.data / "train"
    jobs = J.Jobs(root)
    hw_file = root / "hardware.json"
    app.state.train_jobs = jobs

    def hardware(rescan: bool = False) -> dict:
        if not rescan and hw_file.exists():
            try:
                return json.loads(hw_file.read_text(encoding="utf-8"))
            except ValueError:
                pass
        hw = H.probe(root)
        root.mkdir(parents=True, exist_ok=True)
        hw_file.write_text(json.dumps(hw, indent=2), encoding="utf-8")
        return hw

    def backends() -> dict:
        out = {}
        for name in A.BACKENDS:
            ad = A.get(name, root)
            info = ad.info()
            out[name] = {"label": ad.label, "license": ad.license, "url": ad.home_url, "installed": ad.is_installed(),
                         "versions": info.get("versions", {}), "check": info.get("check", {}),
                         "torch": (info.get("torch_plan") or {}).get("what", ""), "installed_at": info.get("installed_at")}
        return out

    def installed_checks() -> dict:
        return {n: A.get(n, root).info() for n in A.BACKENDS}

    def llama_server() -> str:
        """The llama-server that runs trained GGUFs: config, else the one the swapper's models use, else one found."""
        if cfg.llama_server:
            return str(Path(cfg.llama_server).expanduser())
        sc = cfg.swap_config_path()
        if sc and sc.exists():
            try:
                raw = yaml.safe_load(sc.read_text(encoding="utf-8")) or {}
                for m in (raw.get("models") or {}).values():
                    first = swap_mod.split_command(str(m.get("cmd", "")))[:1]
                    if first and Path(first[0]).name.startswith("llama-server"):
                        p = Path(os.path.expanduser(first[0]))
                        if p.exists():
                            return str(p)
            except (OSError, yaml.YAMLError, ValueError):
                pass
        found = W.find_llama_server() or W.find_llama_server(cfg.data / "llama.cpp")
        return str(found or "")

    def busy() -> None:
        act = jobs.active()
        if act:
            what = f"{act['backend']} is installing" if act["kind"] == "install" else f"the run “{act['name']}” is going"
            raise HTTPException(409, f"One job at a time: {what}. Wait for it or cancel it.")

    @r.get("")
    async def overview(rescan: bool = False):
        hw = await asyncio.to_thread(hardware, rescan)
        return {"hardware": hw, "memory_gib": H.usable_memory_gib(hw),
                "recommend": R.recommend(hw, "sft", installed_checks()),
                "recommend_pref": R.recommend(hw, "dpo", installed_checks()),
                "backends": backends(), "active": jobs.active(), "runs": jobs.list(),
                "llama_server": bool(llama_server()), "intensity": INTENSITY,
                "methods": {k: {"label": v["label"], "about": v["about"]} for k, v in R.METHODS.items()},
                "data_dir": str(root), "example_data": str(EXAMPLE) if EXAMPLE.exists() else "",
                "runners": (A.RUNNERS / "check.py").exists()}

    @r.get("/runs")
    async def runs():
        return jobs.list()

    @r.post("/install")
    async def install(body: dict):
        name = body.get("backend", "")
        if name not in A.BACKENDS:
            raise HTTPException(422, "Unknown trainer.")
        busy()
        hw = hardware()
        ok, why = R.backend_support(hw, name)
        if not ok:
            raise HTTPException(422, why)
        d = jobs.create(jobs.installs, J.new_id(f"install-{name}"),
                        {"install": name, "train_root": str(root), "hardware": hw})
        jobs.launch(d)
        return jobs.summary(d)

    @r.get("/jobs/{job_id}")
    async def job(job_id: str, log_from: int = 0):
        try:
            d = jobs.find(job_id)
        except KeyError:
            raise HTTPException(404, "No such job.")
        text, offset = jobs.log_tail(d, log_from)
        out = {**jobs.summary(d), "log": text, "log_offset": offset, "points": jobs.points(d)}
        if out["kind"] == "run":
            for name in ("compare", "meta", "gguf-check"):
                p = d / f"{name}.json"
                if p.exists():
                    try:
                        out[name.replace("-", "_")] = json.loads(p.read_text(encoding="utf-8"))
                    except ValueError:
                        pass
            out["job"] = {k: v for k, v in jobs.job(d).items() if k not in ("hardware",)}
            out["has_loss_svg"] = (d / "loss.svg").exists()
        return out

    @r.post("/jobs/{job_id}/cancel")
    async def cancel(job_id: str):
        try:
            d = jobs.find(job_id)
        except KeyError:
            raise HTTPException(404, "No such job.")
        return await asyncio.to_thread(jobs.cancel, d)

    @r.delete("/jobs/{job_id}")
    async def delete(job_id: str):
        try:
            d = jobs.find(job_id)
            await unload_trained(jobs.job(d).get("loaded_as", ""))
            jobs.delete(d)
        except KeyError:
            raise HTTPException(404, "No such job.")
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        return {"ok": True}

    @r.get("/jobs/{job_id}/loss.svg")
    async def loss_svg(job_id: str):
        try:
            p = jobs.find(job_id) / "loss.svg"
        except KeyError:
            raise HTTPException(404)
        if not p.exists():
            raise HTTPException(404)
        return FileResponse(p, media_type="image/svg+xml")

    # ---- picking things ----------------------------------------------------------------------------------------

    @r.get("/browse")
    async def browse(path: str = "", kind: str = "data"):
        try:
            return M.browse(path, kind)
        except ValueError as e:
            raise HTTPException(422, str(e))

    @r.get("/models")
    async def models():
        return await asyncio.to_thread(M.local_models, [root / "models"])

    @r.post("/model")
    async def model(body: dict):
        ref = (body.get("path") or body.get("id") or "").strip()
        if not ref:
            raise HTTPException(422, "Pick a model folder or type a Hugging Face id.")
        try:
            p = Path(ref).expanduser()
            info = await asyncio.to_thread(M.inspect_local, p) if (p.is_absolute() or ref.startswith("~")) and p.exists() \
                else await asyncio.to_thread(M.inspect_hf, ref)
        except ValueError as e:
            raise HTTPException(422, str(e))
        hw = hardware()
        info["fits"] = {}
        for b in A.BACKENDS:
            ad = A.get(b, root)
            info["fits"][b] = {m: dict(zip(("ok", "why"), ad.supports(hw, info, m))) for m in R.METHODS}
        return info

    @r.post("/data")
    async def data(body: dict):
        p = Path(body.get("path", "")).expanduser()
        if not p.is_file():
            raise HTTPException(422, "Pick a .json or .jsonl file.")
        return await asyncio.to_thread(D.inspect, p)

    @r.post("/data/convert")
    async def convert(body: dict):
        p = Path(body.get("path", "")).expanduser()
        target = body.get("format", "messages")
        if target not in ("messages", "sharegpt", "alpaca"):
            raise HTTPException(422, "Convert to messages, sharegpt or alpaca.")
        try:
            dest = await asyncio.to_thread(D.convert, p, target, root / "data")
        except (D.DataError, OSError) as e:
            raise HTTPException(422, str(e))
        return {"path": str(dest), "info": D.inspect(dest)}

    # ---- a run -------------------------------------------------------------------------------------------------

    async def free_memory() -> list[str]:
        """Unload the swapper's model (training needs the memory), then list any other inference servers."""
        notes = []
        try:
            async with httpx.AsyncClient(timeout=120, trust_env=False) as c:
                res = await c.post(f"{swap_root()}/unload")
                if res.status_code == 200:
                    notes.append("The chat model was unloaded for training; it comes back with your next chat after the run.")
        except httpx.HTTPError:
            pass
        others = await asyncio.to_thread(swap_mod.other_inference, swap_mod.INFERENCE_PATTERN, set())
        if others:
            raise HTTPException(409, "Another model server is using memory; stop it first: " + "; ".join(o[:120] for o in others))
        return notes

    @r.post("/runs")
    async def start(body: dict):
        busy()
        hw = hardware()
        backend = body.get("backend") or R.recommend(hw, body.get("kind", "sft"), installed_checks())["backend"]
        if backend not in A.BACKENDS:
            raise HTTPException(422, "Pick a trainer.")
        ad = A.get(backend, root)
        if not ad.is_installed():
            raise HTTPException(409, f"{ad.label} isn't installed yet: install it first.")
        kind = body.get("kind", "sft")
        if kind not in ("sft",) + R.PREFERENCE:
            raise HTTPException(422, "Kind must be sft, dpo or orpo.")
        method = body.get("method", "qlora")
        model_ref = (body.get("model") or "").strip()
        if not model_ref:
            raise HTTPException(422, "Pick a base model.")
        try:
            mp = Path(model_ref).expanduser()
            minfo = M.inspect_local(mp) if mp.exists() else await asyncio.to_thread(M.inspect_hf, model_ref)
        except ValueError as e:
            raise HTTPException(422, str(e))
        ok, why = ad.supports(hw, minfo, method, kind)
        if not ok and not body.get("anyway"):
            raise HTTPException(422, why)
        data_path = Path(body.get("data", "")).expanduser()
        if not data_path.is_file():
            raise HTTPException(422, "Pick the training data (.json or .jsonl).")
        try:
            rows, fmt = await asyncio.to_thread(D.load, data_path)
        except D.DataError as e:
            raise HTTPException(422, f"The data has a problem: {e}")
        if (kind in R.PREFERENCE) != (fmt == "preference"):
            raise HTTPException(422, "DPO and ORPO need preference data (prompt, chosen, rejected); instruction tuning "
                                     "needs conversations or instruction/output rows.")
        preset = INTENSITY.get(body.get("intensity", "normal"), INTENSITY["normal"])
        num = lambda k, d, lo, hi, t=float: max(lo, min(hi, t(body.get(k, d) if body.get(k) not in (None, "") else d)))
        try:
            job = {"name": (body.get("name") or f"{minfo['id'].split('/')[-1]} {data_path.stem}").strip()[:80],
                   "backend": backend, "kind": kind, "method": method,
                   "model": minfo["path"] or minfo["id"], "model_path": minfo["path"], "model_info": minfo,
                   "data_file": str(data_path), "data_sha256": D.sha256(data_path), "data_format": fmt,
                   "epochs": num("epochs", 3, 0.1, 50), "learning_rate": num("learning_rate", preset["learning_rate"], 1e-7, 1e-2),
                   "lora_rank": num("lora_rank", preset["lora_rank"], 1, 512, int),
                   "lora_alpha": num("lora_alpha", preset["lora_alpha"], 1, 1024, int),
                   "batch_size": num("batch_size", 2, 1, 256, int), "grad_accum": num("grad_accum", 4, 1, 512, int),
                   "max_seq_len": num("max_seq_len", 1024, 64, 131072, int), "seed": num("seed", 42, 0, 2**31 - 1, int),
                   "heldout": num("heldout", 0.1, 0.0, 0.5), "export": body.get("export", "gguf"),
                   "gguf_quant": body.get("gguf_quant", "q8_0"), "save_steps": num("save_steps", 50, 5, 100000, int),
                   "compare_rows": num("compare_rows", 10, 1, 100, int), "max_new_tokens": num("max_new_tokens", 256, 16, 4096, int),
                   "keep_merged": bool(body.get("keep_merged")), "template": body.get("template", ""),
                   "train_root": str(root), "hardware": hw, "llama_server": llama_server(), "omega_version": VERSION}
        except (TypeError, ValueError):
            raise HTTPException(422, "A setting isn't a number.")
        if method == "full":
            job["learning_rate"] = num("learning_rate", 1e-5, 1e-7, 1e-2)
        if job["export"] not in ("lora", "merged", "gguf") or job["gguf_quant"] not in QUANTS:
            raise HTTPException(422, "Export as lora, merged or gguf (q8_0, f16, bf16, q4_k_m, q5_k_m, q6_k).")
        if job["export"] == "gguf" and not job["llama_server"]:
            raise HTTPException(409, "Exporting GGUF needs llama.cpp's llama-server to check the result, and none was "
                                     "found. Set one up in Settings → Setup → Models, or export as LoRA or merged.")
        free = shutil.disk_usage(root).free / 2**30
        need_disk = (minfo.get("billions") or 1) * 2 * (3 if job["export"] != "lora" else 1) + 2
        if free < need_disk:
            raise HTTPException(409, f"Only {free:.0f} GB free; this run needs about {need_disk:.0f} GB (base model, "
                                     "merged weights and GGUF).")
        notes = await free_memory()
        if minfo.get("billions"):
            need, have = R.need_gib(minfo["billions"], method), psutil.virtual_memory().available / 2**30
            if hw["gpus"] and hw["gpus"][hw["primary"] or 0].get("apu") or hw["kind"] in ("cpu", "apple"):
                if have < need and not body.get("anyway"):
                    raise HTTPException(409, f"Only {have:.1f} GB of memory is free and this run needs ≈ {need} GB. "
                                             "Close other programs, or pick QLoRA or a smaller model.")
        train, held = D.split(rows, job["heldout"], job["seed"])
        job.update(rows=len(rows), train_rows=len(train), heldout_rows=len(held), name_slug=J.slug(job["name"]))
        d = jobs.create(jobs.runs, J.new_id(job["name"]), job)
        D.write_jsonl(train, d / "data" / "train.jsonl")
        D.write_jsonl(held, d / "data" / "heldout.jsonl")
        jobs.launch(d)
        return {**jobs.summary(d), "notes": notes}

    @r.post("/jobs/{job_id}/resume")
    async def resume(job_id: str):
        busy()
        try:
            d = jobs.find(job_id)
        except KeyError:
            raise HTTPException(404, "No such run.")
        st = jobs.status(d)
        if st.get("state") not in ("failed", "cancelled"):
            raise HTTPException(409, "Only a failed or cancelled run can be resumed.")
        job = jobs.job(d)
        out = A.get(job["backend"], root).adapter_dir(d)
        # Training already finished (its final adapter or model was saved): pick up after it.
        done = (out / "adapter_config.json").exists() or (job["method"] == "full" and (out / "config.json").exists())
        job.update(resume=bool(st.get("resumable")) and not done, skip_training=bool(done))
        J._write(d / "job.json", job)
        st.update(state="starting", error=None, stage_text="Resuming", finished=None)
        J._write(d / "status.json", st)
        await free_memory()
        jobs.launch(d)
        return jobs.summary(d)

    # ---- into chat ---------------------------------------------------------------------------------------------

    def trained_file() -> Path | None:
        sc = cfg.swap_config_path()
        return swap_mod.trained_path(sc) if sc else None

    async def reload_swapper() -> bool:
        try:
            async with httpx.AsyncClient(timeout=30, trust_env=False) as c:
                return (await c.post(f"{swap_root()}/reload")).status_code == 200
        except httpx.HTTPError:
            return False

    async def unload_trained(name: str) -> None:
        tf = trained_file()
        if not name or not tf or not tf.exists():
            return
        doc = yaml.safe_load(tf.read_text(encoding="utf-8")) or {}
        if name in (doc.get("models") or {}):
            del doc["models"][name]
            tf.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
            await reload_swapper()

    @r.post("/jobs/{job_id}/load")
    async def load_in_chat(job_id: str):
        try:
            d = jobs.find(job_id)
        except KeyError:
            raise HTTPException(404, "No such run.")
        st, job = jobs.status(d), jobs.job(d)
        gguf = (st.get("outputs") or {}).get("gguf")
        if st.get("state") != "done" or not gguf or not Path(gguf).exists():
            raise HTTPException(409, "Only a finished run exported as GGUF can be loaded in chat.")
        server = job.get("llama_server") or llama_server()
        tf = trained_file()
        if not server or not tf:
            raise HTTPException(409, "Loading in chat needs omega-swap (a llama-swap.yaml) and llama-server.")
        name = job.get("loaded_as") or f"trained-{job['name_slug']}"[:60]
        size_mib = int(Path(gguf).stat().st_size / 2**20)
        q = lambda s: f'"{s}"' if " " in s else s
        entry = {"cmd": f"{q(server)} -m {q(gguf)} --host 127.0.0.1 --port ${{PORT}} --jinja -ngl 99 -c 8192 --parallel 1",
                 "minFreeMiB": size_mib + 2048}
        doc = yaml.safe_load(tf.read_text(encoding="utf-8")) if tf.exists() else None
        doc = doc or {"models": {}}
        doc.setdefault("models", {})[name] = entry
        tf.write_text("# Models trained in Omega's Training tab. omega-swap reads this beside its config.\n"
                      + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
        job["loaded_as"] = name
        J._write(d / "job.json", job)
        if not await reload_swapper():
            raise HTTPException(502, f"Added “{name}” to {tf.name}, but the swapper didn't re-read it. Restart omega-swap.")
        return {"model": name}

    app.include_router(r)
    return jobs
