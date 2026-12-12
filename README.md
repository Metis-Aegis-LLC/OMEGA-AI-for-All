# OMEGA

A research workbench for one small machine. You talk with a chat model, search with every claim
cited and checked, and when the talk turns into a job, OMEGA makes a plan and runs it one model at
a time, then the chat model comes back and tells you what happened.

It's built on one idea from a jumping spider: a small brain can do a lot if it takes its time,
looks at one thing at a time and checks before it jumps. OMEGA accepts slower runs in exchange for
work that's been checked.

Made by [Metis Aegis](https://github.com/Metis-Aegis-LLC). It looks and verifies like
[Pŷr](https://play.google.com/store/apps/details?id=com.metisaegis.pyr), our learning app.

## What it does

- **Chat** with your local model. It can draw graphs and diagrams by writing matplotlib code that
  OMEGA runs and shows.
- **Search** answers only from sources OMEGA retrieves itself (Wikipedia, journal abstracts from
  Europe PMC, arXiv preprints, optionally your own SearXNG and a local library). Every sentence carries
  a citation, every citation is checked, and every answer ends with a speculation rating.
- **Plans**: "Make a plan" turns the conversation into steps. You edit and approve it; the chat locks;
  each step runs on its own model, on Hermes Agent, as a figure or as a search. A ticker shows what's
  happening. At the end the chat model is reloaded and writes a readout that checks the result
  against the plan's "done when" list.

## The six ingestion rules

Every source and claim goes through these, adapted from Hank Green's six anchors:

1. The more it grabs you, the more you check it: sensational wording lowers trust, and grabby claims need two independent sources.
2. The good path is the easy path: verification is on by default.
3. Everything is maintenance: sources record when they were fetched, and old ones are marked stale.
4. The unknown is still here: every answer is rated settled, partly speculative or speculative.
5. Humanity is made of trust: every claim shows its sources, their tiers and the check result.
6. Birders hear birds: journal abstracts outrank encyclopedias, which outrank preprints and web pages.

## Run it

Needs Python 3.11+, a model swapper in front of llama-server, and optionally Hermes Agent with its
API server on. The swapper can be [llama-swap](https://github.com/mostlygeek/llama-swap) or the
built-in `omega.swap`, which reads the same `llama-swap.yaml` and adds a memory check before every
load, a memory guard that stops a loaded model before the machine runs out, and never restarts a
model that crashed (see `omega/swap.py`).

```bash
bash scripts/install.sh          # virtualenv, requirements, config.yaml, systemd user unit
cp scripts/llama-swap.example.yaml llama-swap.yaml   # fill in your model paths
# edit config.yaml
.venv/bin/python -m omega.swap --config llama-swap.yaml --listen 127.0.0.1:8080   # terminal 1
.venv/bin/python -m omega.server                                                  # terminal 2
```

Nothing starts at boot and nothing restarts itself: if a model or OMEGA crashes it stays down until
you start it again, and an unfinished run resumes at its first unfinished step.

Then open http://127.0.0.1:8765. The gear button opens **Settings**: the access key (if
`config.yaml` sets one), a **system check** of every part OMEGA needs (the OMEGA server, the swapper,
free memory, each model, Hermes, web search) with a fix for anything that's down, a **Test** button per
model, and **Allow loading again** for a model the swapper switched off after a crash. A dot on the
gear shows the last check: green, amber or red. Errors in the chat say what went wrong in plain words
and carry a button to the setting or check that fixes them. Tests: `.venv/bin/python -m pytest -q` (they use a fake model server,
no GPU or network needed).

## How it's put together

| File | Job |
| --- | --- |
| `omega/server.py` | FastAPI: UI, chat and search streams, plans, run events |
| `omega/conductor.py` | Runs plans step by step, owns the lock, writes `run.log`, resumes after a crash |
| `omega/llm.py` | Client for any OpenAI-compatible API (llama-swap, Hermes) |
| `omega/swap.py` | Optional built-in swapper: one model at a time, memory pre-flight, crashed models stay down |
| `omega/figures.py` | Runs figure code in a separate process with time and memory limits |
| `omega/pyr/` | Pŷr's search: retrieval, citation parsing, checks, the six rules |
| `web/` | The UI: cosmic cream and ember night, no build step |

Each run is a folder: `spec.md`, `plan.json`, `run.log` and `out/`. Delete a folder to forget a run.

Figure code runs as your user with time and memory limits. That guards against mistakes, not
attacks, so only use models you load yourself.

## Privacy

`config.yaml` and `llama-swap.yaml` hold your addresses, keys and model names and are never committed.
OMEGA sends search queries to Wikipedia, Europe PMC and arXiv (and your SearXNG if set); nothing else
leaves the machine.

Fonts: Fraunces and DM Sans, under the SIL Open Font License (see `docs/licenses`).
