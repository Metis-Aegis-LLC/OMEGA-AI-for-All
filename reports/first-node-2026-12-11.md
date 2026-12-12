# First node install report: 2026-12-11

Claude Code on the first lab node, working through `HANDOFF.md`.

**Summary.** OMEGA v0.1 is installed and was tested for real on the node. All nine acceptance tests in
the handoff pass. One real job planned 6 steps, ran them on 2 models plus Hermes, survived a hard kill
mid-step, resumed at the right step and wrote an honest readout. That run found two real bugs in how
step outputs are handed on. Both are fixed on this branch with tests, along with five smaller fixes.

The tests went 14 → 23, all passing.

**An out-of-memory kill happened during the second (verification) job.** Details and the fix are
below under "Incident". The chat model is down and stays down until Tommy clears it, per the fleet
rule that a crashed model is never restarted automatically.

Two places where I did not follow the handoff to the letter, both explained below:

1. **The swapper is a new `omega.swap`, not llama-swap.** I downloaded llama-swap v281 and its
   checksum verified. The node's agent safety check then refused to install an outside binary
   without the owner's approval. A small built-in swapper replaced it. It reads the same
   `llama-swap.yaml`, so switching back later is a one-line change.
2. **Nothing runs as an enabled or self-restarting systemd service.** The lab's fleet rules forbid
   autostart at boot or login, and auto-restart after a crash. OMEGA, the swapper and Hermes are
   started by hand from foreground launchers. The repo's unit file no longer restarts itself or
   installs into `default.target`.

## Node

- APU with a Radeon 780M iGPU, 32 GB RAM shared with the GPU, Linux, Python 3.13.
- llama-server: the node's existing Vulkan build.
- Before starting, the owner had every standing model server on this node stopped and kept off for
  the project, so nothing else was competing for memory. Nothing else was running except the
  desktop. Only inference processes were stopped.

## What was installed and where

| Piece | Where | How it runs |
| --- | --- | --- |
| OMEGA (this repo) | `~/omega-build/OMEGA-AI-for-All`, venv in `.venv` | `~/bin/run-omega.sh`, foreground |
| omega-swap (new, `omega/swap.py`) | same repo, config in gitignored `llama-swap.yaml` | `~/bin/run-omega-swap.sh`, foreground, `127.0.0.1:8080` |
| Hermes Agent v0.23.5 | already installed; OMEGA uses its own isolated profile (`~/omega-build/hermes-home`) | `~/bin/run-omega-hermes.sh` (`hermes gateway run`), API server on `127.0.0.1:8642` |
| llama-swap v281 | downloaded and checksum-verified, **not installed** (see above) | n/a |

- **Hermes profile.** It is isolated because the node's default Hermes profile has a messaging bot
  configured, which `hermes gateway` would have started too. The OMEGA profile has no messaging
  platforms and no cron jobs. It sets `agent.reasoning_effort: low`.
- **Remote access.** OMEGA listens on the node's tailnet address with a new access key, so it can be
  used from a phone. The key was given to Tommy in chat, not in any file in the repo.
- **Models in the swapper.**
  - `chat`: a 35B-A3B mixture-of-experts at IQ3_XXS, 256K context. It runs with the exact flags the
    node already uses for it.
  - `alt`: a 26B-A4B mixture-of-experts instruct model at Q4_K_M, 32K context.
  - The handoff says to ask which models to use. I picked these two (see choices below).

## Model load times (the swap cost per step)

| Model | Load (process start to healthy) | MemAvailable after load | Unload |
| --- | --- | --- | --- |
| `chat` | 13.6–16.6 s | 7.1–9.1 GiB | under 1 s, all memory back (28.5 GiB available) |
| `alt` | 8.6–9.6 s | 10.6 GiB | under 1 s |

Loading is cheap on this node. What costs time is reading a large prompt after a swap: the first
token came 36–54 s after a swap when the step had big inputs. The other big cost is the chat model
thinking at high reasoning effort: one explanation step took 257 s.

## Acceptance tests

Every test was run for real through the web UI in a headless browser on the node, except the
restart, which was a hard kill. Each test's result:

Screenshots are in [`first-node-2026-12-11/`](first-node-2026-12-11/):

- [chat, light](first-node-2026-12-11/chat-light.png)
- [chat, dark](first-node-2026-12-11/chat-dark.png)
- [search](first-node-2026-12-11/search.png)
- [plan card](first-node-2026-12-11/plan-card.png)
- [locked run](first-node-2026-12-11/locked.png)
- [figure in the readout](first-node-2026-12-11/readout-figure.png)

1. **Chat streams from the chat model, in light and dark: pass.**
   - The reply streamed in 62 s, including the first model load, and included a `figure` block that
     rendered.
   - Both themes checked.
   - Rough edge: the model wrote LaTeX (`$\tau$`), which the UI shows raw. Fixed in the prompts.
2. **Search gives a cited answer with source cards, checks and a speculation rating: pass.**
   - 65 s to the answer: 10 source cards with tiers, 12 citation markers, check pills, rated
     "settled".
   - Rough edge: the pills said "8 of 10 cited claims passed · 5 flagged". The flagged count also
     included uncited sentences, so the numbers didn't add up. Fixed.
3. **"Make a plan" gives a plan card with at least two steps: pass.**
   - 71–74 s. Six steps, using all four step types plus the second model.
   - Rough edge: the planner sometimes wires `inputs` wrong. In one plan, "Check plot code" took the
     review step as input instead of the plot step. The plan card can't edit inputs (see below).
4. **Running it locks the chat; the progress bar and ticker move: pass.**
   - The composer was disabled and "Locked: a plan is running" was shown.
   - Bar 0% → 50% → 67% → 83% → readout. The ticker streamed every log line.
   - The server also refuses chat while locked (409).
5. **A `model` step on a second model swaps models, and the chat model comes back for the readout:
   pass.**
   - The swapper log shows `chat` → `alt` (step 4) → `chat` (step 5 and the readout). Each unload
     returned all memory before the next load.
6. **A `hermes` step runs through Hermes, and its tool progress shows in the ticker: pass.**
   - 18 tool lines (execute_code, terminal, vision_analyze, write_file, …).
   - Rough edge: every tool shows twice. Most likely Hermes sends a start and an end event and the
     conductor logs both the same way. Not changed.
7. **A `figure` step produces a PNG in the chat: pass.**
   - The step-3 PNG rendered inside the readout's step outputs.
   - Figures from plain chat also render.
8. **Restart mid-run resumes at the first unfinished step: pass.**
   - I killed the server process (`kill -9`) 20 s into step 4, with steps 1–3 done.
   - After a manual restart, the log says "OMEGA restarted: resuming at the first unfinished step"
     and step 4 started again. Steps 1–3 were not rerun.
   - The page, opened fresh mid-run, came back locked at "3 of 6" and followed the run to the end.
   - The swapper saw the dropped request and was not stuck.
9. **The readout lists each step and checks the plan's "done when" items: pass.**
   - It has a section per step and a done-when table: 3 met, 1 partly met, 1 can't confirm, 1 not
     met, each with a reason.
   - It found the two bugs below by itself, including that Hermes had copied the wrong PNG.

The full real job (the handoff's pendulum job) took 27 min: 4 min explanation, 2 min search, 1 min
figure, 4 min review on the second model, 5 min assembly, 6 min Hermes, 4 min readout.

## Bugs found, with fixes on this branch

1. **Long step outputs were cut at 8,000 characters with no way to get the rest.**
   - What happened: step 5 wrote a 15,717-character document. Hermes received only the first 8,000
     characters and saved a file missing the review section and the references. The readout
     reported both done-when items as failed.
   - Fix: the limit is now `step_input_chars`, default 24,000. A cut now says where the full output
     is.
2. **Hermes didn't know where a step's files were.**
   - What happened: the figure step's output links `3.png`, a path relative to the run folder.
     Hermes couldn't find it, so it searched and copied an older figure from a chat test. The
     readout noticed from the timestamps.
   - Fix: a `hermes` step now gets a "FILES FROM EARLIER STEPS" list with the absolute path of every
     earlier input's files (`out/N.md`, `out/N.png`, `out/N.json`).
   - Test: `tests/test_conductor.py::test_long_inputs_are_cut_with_a_pointer_and_hermes_gets_full_file_paths`.
   - Checked for real with a second job: a 33,072-character explainer (5,531 words), a figure, and
     Hermes saving both. Hermes said it used the listed files. The saved `explainer.md` ends with
     the step's last section, and `period.png` is byte-identical to the figure step's PNG (same md5).
3. **The readout cut each step at 5,000 characters.** Now `readout_step_chars`, default 12,000, and
   the readout is told the full output is saved.
4. **The access key showed in the server log.** Figure and event URLs carry it as `?key=`, so
   uvicorn's access log printed it on every image load. A log filter now prints `key=***`. Test:
   `tests/test_server.py`.
5. **The search tally didn't add up.** The summary now counts uncited statements separately. The
   card shows "N of M cited claims passed", "K to check" and "U uncited", and step outputs say the
   same. Test: `tests/test_pyr.py::test_summary_counts_add_up`.
6. **A failed source said nothing.** For example, `Europe PMC for "…" failed: ` with a blank reason,
   because httpx timeouts have an empty message. The note now names the exception
   (`failed: ReadTimeout`). Europe PMC failed on 2 of 3 queries in the real run, so only one journal
   abstract was found. Test: `tests/test_pyr.py::test_failed_source_note_names_the_error`.
7. **Raw LaTeX in chat and readouts.** The chat and readout prompts now ask for plain-text math with
   Unicode (T = 2π√(L/g)).
8. **A bright white scrollbar track down the chat**, glaring in dark mode. Now a thin scrollbar in the
   theme's colors.

Also new: `omega/swap.py` with `tests/test_swap.py`. The swapper tests cover one model at a time,
nothing loaded at start, refusal on low memory or another inference server, and a crashed model
staying down until cleared. While writing the swapper I found and fixed a deadlock in it: a request
counted itself as in flight and then waited for itself before a swap.

## Incident: out-of-memory kill at the end of the verification job

- **What happened.** At 16:01:09 the kernel's OOM killer killed the chat model's llama-server.
  Hermes had just finished step 3, and the readout was starting on the same model.
- **Cause.** On this shared-memory GPU, the chat model's memory grows with use after loading. It
  started with 6.8 GiB free, and by then had held about 21k tokens of context through a long run.
  The kernel's memory report showed almost no ordinary process memory in use (about 80 MB). The RAM
  had gone to the GPU.
- **Effects.**
  - The run finished as "done", but with a fallback readout: `chat: HTTP 502 … ReadError('')`.
  - omega-swap recorded the crash (`exit code -9`) and now refuses to load `chat`, as designed.
  - Nothing else was killed, but the kernel could as easily have chosen a browser or the agent.
- **Fixes.**
  - **A memory guard in omega-swap.** While a model is loaded, the swapper checks MemAvailable
    every second. Below `memoryGuardMiB` (default 1,536 MiB) it stops the model cleanly and marks it
    down like a crash. The kernel never has to pick a victim. Test:
    `tests/test_swap.py::test_memory_guard_stops_the_model_and_keeps_it_down`.
  - **Smaller context for the chat model on this node:** 262,144 → 131,072 tokens in the local
    `llama-swap.yaml`. OMEGA's biggest prompts in these runs were about 21k tokens.
- **To bring it back:** run `curl -X POST 127.0.0.1:8080/crashed/chat/clear` on the node, or delete
  the marker file. I left this to a person on purpose. With the guard and the smaller context it
  should not recur, but that hasn't been tested yet.

## Rough edges not fixed (yours to decide)

- **The plan card can't edit step `inputs`.** It can only edit prompts and remove steps. A wrong input
  from the planner (seen once) can't be corrected without discarding the plan.
- **Every Hermes tool line shows twice in the ticker.**
- **Hermes's `vision_analyze` fails.** The error is
  `Error code: 500 - image input is not supported - hint: if this is unexpected, you may need to provide the mmproj`.
  The chat model has no vision projector loaded. Hermes falls back, but it wastes a call. Either
  turn off Hermes's vision tool in OMEGA's profile or give the chat model an mmproj.
- **Hermes used `terminal` and `execute_code`.** In other words, it has a full shell as the node's
  user. That's what the `hermes` step type is for, but it's worth deciding which toolsets OMEGA's
  Hermes profile may use.
- **"Loading OMEGA again for the readout" is logged even when the chat model is already loaded**, for
  example after a Hermes step.
- **The chat model's high reasoning effort makes steps slow.** Explanation steps took 4–5 min. A
  per-step `reasoning_effort` in the plan, or a setting, would speed up runs a lot.
- **An abandoned plan stays in `runs/` as "awaiting_approval"** if the page loses it (here, my test
  browser was closed before it saved). That's harmless, but a "Plans waiting" list in the runs
  drawer would recover it.

## Choices for Tommy

0. **Clear the chat model's crash marker** (see Incident) once you're happy with the guard. Then rerun
   the short verification job to see a full readout with the 128K context.

1. **Swapper:** keep `omega.swap`, or approve installing llama-swap.
   - *Recommendation: keep `omega.swap` on the lab nodes.* It enforces two fleet rules llama-swap
     can't: a memory check before every load, and a crashed model staying down until a person
     clears it.
   - Both read the same `llama-swap.yaml`, so it's one launcher line either way.
2. **Services:** for the lab, foreground launchers (now) or non-enabled `systemctl --user start`
   units. The fleet rules allow neither `enable` nor `Restart=`. The unit in `scripts/` now
   complies, if you prefer `systemctl`.
3. **Second model:** `alt` is the 26B-A4B instruct model already on the node. A coder model would make
   "write code, then review it" plans more useful.
4. **Hermes toolsets for OMEGA:** all (now), or file and web only.
5. **Access from the phone:** a shared key in the URL works but ends up in browser history. A
   login that sets a cookie would be better before more people use it.

## Handoff steps

| Step | Result |
| --- | --- |
| 1. Code and tests | pass: 14 passed at the start; 23 passed now |
| 2. llama-swap | done with `omega.swap` (see top); `/v1/models` lists both models, both answer |
| 3. Hermes Agent | pass: API server on 127.0.0.1:8642, `/health` ok, pointed at the swapper's `chat` model |
| 4. Configure and start OMEGA | pass: `/api/health` reports both models and Hermes ok; 401 without the key |
| 5. Acceptance tests | 9 of 9 pass |
| 6. Report | this file, on branch `first-node-report` |
