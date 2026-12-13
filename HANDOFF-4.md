# Omega Lab — Training Tab Handoff ("Gymnasion", γυμνάσιον)

> **For the agent picking this up:** read this whole file before writing code. It records what we expect to build and why, so you can check the finished work against it. If an implementation choice turns out to change the *direction* (which backend, what gets bundled, what the user is promised), stop and ask Tommy. Don't resolve it silently.

---

## 1. What we're building (in one paragraph)

Omega gets a new top-level **Training** tab. When it opens, Omega detects the machine's hardware (GPU vendor/model, VRAM, system RAM, unified-memory APU or not, OS). It recommends a training backend and the largest model size this machine can realistically train with each method. The user picks a base model through a file-browser dropdown and selects `.json`/`.jsonl` training data the same way. They adjust settings (method, epochs, learning rate, etc.) or keep the defaults, then press **Go**. Out comes a trained model (LoRA adapter, merged weights or GGUF) that Omega can load straight into chat. Omega does **not** implement training itself. It wraps existing open-source trainers.

## 2. Decisions already made (don't relitigate)

- **Wrap, don't build, the trainer.** Training engines come from existing projects. Omega owns the UX, hardware detection, recommendations, data handling and post-training checks.
- **Two backends at launch, user's choice, with a recommendation:**
  - **Unsloth**: official AMD support (incl. Strix Halo / Ryzen AI Max, RDNA 3+), Windows/WSL/Linux, exports LoRA / merged / GGUF.
  - **LLaMA-Factory**: broad model coverage, many methods (SFT, DPO, KTO, ORPO, etc.), runs on ROCm (AMD publishes Strix Halo playbooks for it).
- **Own tab** in Omega, not a separate app.
- **Hardware support target: as broad as possible**, with AMD as a first-class target (not an afterthought). NVIDIA, AMD dGPU, AMD APU (780M / Strix Halo), Apple Silicon where the backends support it, CPU-only shown as "not recommended for training".

## 3. Licensing constraint (important; verified Dec 2026)

- **Unsloth core library: Apache-2.0.** OK to call from Omega.
- **Unsloth Studio UI: AGPL-3.0.** Do **not** copy or embed Studio's UI code into Omega unless Tommy explicitly decides Omega takes on AGPL obligations. Drive Unsloth through its **core Python library / CLI**, not its web UI.
- **LLaMA-Factory: Apache-2.0** (re-confirm the LICENSE file in the repo before shipping).
- Backends are installed as **separate dependencies** (own venv per backend), invoked as subprocesses. Omega talks to them over CLI args / config files / stdout logs, not imports. This keeps licenses clean and isolates their dependency hell from Omega.
- → **Direction question for Tommy (if it comes up):** Omega's own license choice affects whether any AGPL code can ever be pulled in.

## 4. Architecture

```
Omega UI (Training tab)
   │
   ├── HardwareProbe → detects GPU/VRAM/RAM/APU/OS/driver stack
   ├── Recommender → backend + max model size per method
   ├── DataPrep → validates & converts user .json/.jsonl
   ├── JobRunner → builds backend config, launches subprocess, streams logs/loss
   │ ├── UnslothAdapter
   │ └── LlamaFactoryAdapter
   ├── PostTrain → export (LoRA / merged / GGUF) + verification step
   └── Registry → registers output model so Omega chat can load it
```

**Adapter interface** (every backend implements this, so a third backend can be added later):

```
is_installed() -> bool
install(target_dir) # isolated venv, logs streamed to UI
supports(hardware, model, method) -> (bool, reason)
build_config(job) -> path # backend-native config file
launch(config) -> process handle
parse_progress(log_line) -> {step, total, loss, lr, eta} | None
export(run_dir, format) -> output_path # lora | merged | gguf
```

## 5. Hardware detection

Detect and display:
- OS + arch
- GPU vendor, model, architecture (e.g. gfx1103 = 780M, gfx1151 = Strix Halo 8060S)
- Dedicated VRAM, or for APUs **usable shared memory** (APUs train out of system RAM, so report what the GPU can actually allocate, not just the BIOS carve-out)
- System RAM, free disk space in the output directory
- Driver stack present: CUDA version / ROCm version / Vulkan / Metal

Suggested probes: `nvidia-smi`, `rocminfo` / `amd-smi`, `/sys/class/drm`, `lspci`, `torch.cuda.is_available()` + `torch.version.hip` (run inside the backend venv), `system_profiler` on macOS. Fail soft: unknown hardware → show raw info + "manual mode".

## 6. Recommender

Output, per backend: **supported? / recommended method / largest model size per method / why.**

Starting memory heuristics (**rough; calibrate with real test runs before trusting them**):

| Method | Approx. memory need |
|---|---|
| QLoRA (4-bit base) | ~0.6–0.8 GB per 1B params + 2–4 GB overhead |
| LoRA (16-bit base) | ~2–2.5 GB per 1B params + overhead |
| Full fine-tune (16-bit, Adam) | ~16+ GB per 1B params |

Context length and batch size move these a lot. Show them as "≈", and let the user override.

Backend choice heuristic (initial, revise after testing):
- AMD APU / Strix Halo / RDNA 3+ → lean **Unsloth** (official AMD optimization)
- Wants DPO/KTO/ORPO/reward modelling or an unusual architecture → **LLaMA-Factory**
- Model not supported by one backend → recommend the other
- Always show *why* in one line.

## 7. UI flow

1. Open tab → hardware card + recommendation (auto-run probe, cache result, "re-scan" button).
2. **Backend**: two cards, recommended one highlighted, install button if missing.
3. **Base model**: file-browser dropdown (local dirs; HF safetensors folders) + optional HF ID field. Warn if the model is GGUF-only (most trainers need safetensors).
4. **Data**: file-browser for `.json` / `.jsonl`. Validate on select: show row count, detected format (Alpaca / ShareGPT / chat messages), 3 sample rows, errors with line numbers. Offer auto-convert between formats.
5. **Settings**: simple mode (method, epochs, "intensity" preset = LR + rank bundle) and advanced drawer (LR, LoRA rank/alpha, batch, grad accumulation, max seq len, seed).
6. **Go** → live log, loss chart, ETA, cancel button. Survives UI reload (job runs detached; UI reattaches).
7. **Done** → export format choice → verification step (below) → "Load in chat" button.

## 8. Verification (Pŷr-style, mandatory)

A run isn't "done" until:
- Export file exists and loads in the inference stack (llama.cpp for GGUF).
- A held-out sample of the training data (default 10%, user-adjustable, split **before** training) is run through base vs. trained model, with outputs shown side by side.
- Training loss curve is saved with the run.
- Run metadata saved: base model hash, data file hash, all settings, backend + version, hardware. So any run can be reproduced.

## 9. Out of scope (v1)

- Writing our own training kernels/engine
- Multi-node / distributed training across lab nodes (later: could route jobs to a lab node over Tailscale)
- Dataset *generation* (later: build datasets from Alexandria)
- Mobile/Termux training

## 10. Acceptance checklist

- [ ] Hardware probe correctly identifies: one NVIDIA box, the 780M machine, Strix Halo, and a CPU-only box
- [ ] Recommender output matches a real test run on at least two machines (record actual peak memory)
- [ ] Unsloth adapter: QLoRA on a small model (~0.8–3B) completes end-to-end on AMD and exports GGUF
- [ ] LLaMA-Factory adapter: same job completes end-to-end
- [ ] Bad data file produces a readable error with a line number, not a stack trace
- [ ] Cancel mid-run leaves no zombie processes and a resumable or cleanly-failed state
- [ ] Trained model loads in Omega chat with one click
- [ ] No AGPL code copied into the Omega repo

## 11. Open questions for Tommy

- Omega's own license (affects AGPL options)
- Should training jobs be routable to a lab node over Tailscale in v1, or v2?
- Default held-out split size
