# First node install report: 2026-12-13

OMEGA v0.1 was installed on the first node and run through the acceptance tests in `HANDOFF.md`.
Three rough edges turned up in a real run. All three are fixed on this branch, with tests.

## What was installed and where

| Piece | How it runs | Notes |
| --- | --- | --- |
| OMEGA | `omega.service` (systemd user), 127.0.0.1:8765 | Cloned to `~/src/OMEGA-AI-for-All`. `install.sh` handled the non-default path fine. |
| Chat model | The node's existing llama-server (Vulkan build), 127.0.0.1:8080 | One large GGUF at 200k context. It was already serving other projects, so it was left as it was. |
| llama-swap | **Not installed** | See "Deviations". |
| Hermes Agent 0.23.6 | `hermes-gateway.service` (systemd user, linger on), API server on 127.0.0.1:8642 | Moved from a terminal tab to a service. Its provider was switched from a cloud model to the local llama-server (`provider: custom`). |
| Desktop launcher | `~/.local/bin/omega-open` + `omega.desktop` | Starts the service if needed, waits for `/api/health`, then opens the UI. |

The node has 128 GB of unified memory, not the 32 GB `HANDOFF.md` assumes. The chat model alone
holds about 65 GB, so a second large model still can't be loaded next to it.

## Deviations from HANDOFF.md

- **No llama-swap.** Port 8080 already belongs to a llama-server that other projects use. Putting
  llama-swap in front would mean stopping it and launching it again under llama-swap. With only one
  model, `llm.base_url` points straight at llama-server and `chat_model` is its model id. Everything
  works except the model-swap test. When a second model is wanted, llama-swap can take over 8080
  using the server's existing flags.
- **Hermes now runs on the local model.** It previously used a cloud model. Its config and `.env`
  were backed up first.

## Acceptance tests

Test job: the pendulum job from `HANDOFF.md`, run `2026-12-13-215913-1ec4`. Approval to the end of
the readout took 9 min 3 s, including one restart.

| Test | Result | Notes |
| --- | --- | --- |
| Chat streams from the chat model | Pass (API) | Reasoning arrives as `thinking` events and the answer as `text`. The light and dark UI themes were not checked by eye. |
| Search gives a cited answer, source cards, checks, speculation rating | Pass | 3 queries, 10 passages kept (Wikipedia + arXiv), 94 s. |
| "Make a plan" gives at least two steps | Pass | 5 steps (model, search, figure, model, hermes) in 62 s. |
| Running locks the chat | Pass | `POST /api/chat` returns 409 during the run. |
| `model` step on a second model swaps models | **Not tested** | Only one model, and no llama-swap. |
| `hermes` step runs through Hermes, tool progress in the ticker | Pass | 203 s, 9 tool calls. Each call was logged twice; fixed below. |
| `figure` step produces a PNG | Pass | 27 s, correct curve (0.63 s at 0.1 m, 2.84 s at 2 m). |
| `systemctl --user restart omega` mid-run resumes | Pass | Restarted during step 2. It resumed at step 2 and didn't redo step 1. |
| Readout lists each step and checks "done when" | Pass | All 5 items met. It also caught a wording error in step 1's physics. |

### Timings

The model stays loaded, so there is no swap cost. These are times to first output:

- Model steps: 1–8 s
- Hermes steps: 8–11 s
- Readout: 5 s

Every Hermes request carried about **46k prompt tokens** (Hermes's own system prompt and tool
schemas) before OMEGA's input. On a local model that prefill is most of each Hermes call's start-up
time. It's worth keeping Hermes steps few and well scoped.

## Bugs fixed on this branch

1. **Hermes tool calls appeared twice in the ticker and `run.log`.** The Hermes API server sends
   each tool call as two `hermes.tool.progress` events: `status: "running"` with a `label`, then
   `status: "completed"`. OMEGA logged both and dropped the label, which gave lines like
   `Tool: terminal` / `Tool: terminal`. Now the start is logged once with its label
   (`Tool: terminal mkdir -p ~/omega-test + 3 commands`), and the end is logged only if it failed.
   The fake server in `tests/fake_llm.py` now sends events the same way the real Hermes does.
2. **Figures weren't handed to later steps.** A figure step's output is markdown that links `N.png`
   relative to the run folder. A later step, Hermes in particular, couldn't find the file, so in the
   pendulum run Hermes rebuilt a virtualenv and re-ran the plotting code (most of its 203 s). Now
   `_inputs` puts the PNG's absolute path at the top of the input. Retested live: in a figure → Hermes
   "copy the figure" plan, Hermes copied the exact file (byte-identical) in 25 s.
3. **The log said "Asking llama-swap for this model" when there was no llama-swap.** It now says
   "Sending the step to the model (llama-swap loads it first if needed)", which is true either way.

Tests: 14 passed. The updated `test_full_run_sequential_models_and_readout` fails on the old
conductor and passes on the new one.

## Rough edges not fixed

- `/api/health` reports models under the key `llama_swap_models`, even when OMEGA talks to
  llama-server directly. It was left alone because the UI or other clients may read that key.
  Something like `models` would be clearer.
- The readout said the search step's citation checker flagged 8 of 11 claims, though the claims
  were correct and well sourced. These flags seem to be about how closely the wording matches the
  sources. That may be too strict for a confirmation question; worth a look in `omega/pyr`.
- The readout model sometimes reads `![...](N.png)` in step outputs as a broken link. It could
  be told that these are relative to the run's `out/` folder.
- pytest warns that Starlette's `TestClient` over `httpx` is deprecated.
- `HANDOFF.md` assumes a 32 GB node and a clone in `~`. Neither is required.
