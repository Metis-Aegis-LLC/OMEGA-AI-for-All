# OMEGA

One interface for the models on one small machine. Chat with pictures and files, hand jobs to an
agent, search with every claim cited and checked, learn with Pŷr's cited lessons and recall quizzes,
talk out loud, compare models blind, and keep notes and tasks. When the talk turns into a job, OMEGA
makes a plan and runs it one model at a time, then the chat model comes back and tells you what happened.

It's built on one idea from a jumping spider: a small brain can do a lot if it takes its time,
looks at one thing at a time and checks before it jumps. OMEGA accepts slower runs in exchange for
work that's been checked.

Made by [Metis Aegis](https://github.com/Metis-Aegis-LLC). It looks and verifies like
[Pŷr](https://play.google.com/store/apps/details?id=com.metisaegis.pyr), our learning app.

## What it does

- **Chat** with your local models: pick the model and how hard it thinks, attach pictures (to a model
  that can see) and text, code or PDF files, dictate, and press **Hear it** on any reply. It can draw
  graphs and diagrams by writing matplotlib code that OMEGA runs and shows. Chats are saved on the
  node and listed in the sidebar.
- **Agent** mode hands the message to Hermes Agent, which can use its tools (files, a shell, the web);
  each tool step shows as it happens. If Hermes's model can see (`hermes.sees_pictures`), attached
  pictures go along too.
- **Search** answers only from sources OMEGA retrieves itself (Wikipedia, journal abstracts from
  Europe PMC, arXiv preprints, optionally your own SearXNG and a local library). Every sentence carries
  a citation, every citation is checked, and every answer ends with a speculation rating.
- **Plans**: "Make a plan" turns the conversation into steps. You edit and approve it; the chat locks;
  each step runs on its own model, on Hermes Agent, as a figure or as a search. A ticker shows what's
  happening. At the end the chat model is reloaded and writes a readout that checks the result
  against the plan's "done when" list.
- **Learn**: Pŷr's lessons. OMEGA finds sources first and teaches only from them, at the level you
  pick. You check every cited claim against its passage yourself; after a cooldown (three hours by
  default) a five-question recall quiz opens with the lesson hidden. Four right passes; a failed quiz
  brings a re-teach from a new angle, a pass with misses asks for corrections, and the end is a seed of
  targets to test yourself on later. Pictures come from the cited Wikipedia articles (freely licensed,
  with credits), and charts are drawn only from cited numbers, each checked against its passage.
  **Language lessons** add Wiktionary and Tatoeba as sources and a **Say it** card: hear each phrase
  (slower each time), say it, and see which words were heard. XP, levels and badges reward finishing
  checks and quizzes, never a particular answer.
- **Talk**: hands-free voice calls in Hermēneus's style. Each character sheet has a model, a system
  prompt, a voice, a speed, a colour and a memory; replies are spoken sentence by sentence as they
  stream, and a tap stops them.
- **Compare**: one prompt to two or three models, answers shown blind and shuffled; pick the better one
  to reveal the names and grow the tally.
- **Notes & tasks**: Markdown notes with AI help (tidy, summarise, continue, find to-dos), a task
  list with due dates, and a **calendar** of due tasks and lesson quiz times. "Export .ics" saves them
  as a calendar file for a phone or another calendar app.
- **Pictures**: draw on the node with a picture model (Z-Image-Turbo through stable-diffusion.cpp on our
  test node: about a minute for a 768-pixel square). A gallery keeps them; **Use in chat** hands one to
  a model that sees, `/draw …` works in Chat, and each **Say it** phrase can get a flashcard picture,
  labelled as an AI drawing and never used as a source. The picture model loads like any other model,
  so it swaps out the chat model while it draws.
- **Tools**: a scientific calculator and the periodic table (IUPAC 2024 atomic weights), from Pŷr.

Speech runs on the node with [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx): Supertonic 3 speaks
31 languages and Omnilingual ASR listens. Download both from Settings (about 500 MB in all). Audio is
turned into text on the node and never saved. Browsers only allow the microphone on https or on the
machine itself, so to talk from another device set `tls_cert` and `tls_key` in `config.yaml`
(hearing works everywhere). On a tailnet, `tailscale cert <machine>.<tailnet>.ts.net` makes the two
files; certificates are public records, so that name becomes public. They last 90 days: make a new one
and restart OMEGA before then. If the files are missing, OMEGA serves plain http and says so.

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
model, **Allow loading again** for a model the swapper switched off after a crash, and **Free the
memory** to unload the loaded model. Settings also hold the voice, the lesson level and cooldown, and
the theme. A dot on the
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
| `omega/learn.py` | Pŷr's lessons: sources, the lesson, quiz, grading, re-teach, seed, charts, XP and badges |
| `omega/speech.py` | Speaking and listening on the node (sherpa-onnx), loaded on first use, unloaded when idle |
| `omega/api.py` | Sessions, uploads, lessons, speech, sheets and calls, compare, notes, tasks, preferences |
| `omega/store.py` | One JSON file per saved thing, under the data folder |
| `web/` | The UI: cosmic cream and ember night, no build step (`web/js/` holds one file per view) |

Each run is a folder: `spec.md`, `plan.json`, `run.log` and `out/`. Delete a folder to forget a run.

Figure code runs as your user with time and memory limits. That guards against mistakes, not
attacks, so only use models you load yourself.

## Privacy

`config.yaml` and `llama-swap.yaml` hold your addresses, keys and model names and are never committed.
OMEGA sends search queries to Wikipedia, Europe PMC and arXiv (and your SearXNG if set), lesson lookups
to Wiktionary, Tatoeba and Wikimedia Commons, and downloads the speech models from GitHub when you ask;
nothing else leaves the machine. Chats, lessons, notes, tasks and sheets are JSON files in the data folder.

## License

Omega Lab is free software under the [GNU Affero General Public License v3.0](LICENSE). You may use,
study, change and share it. If you run a changed version as a service for other people, the AGPL asks you
to offer them its source too.

The fonts (Fraunces and DM Sans, SIL Open Font License) and the element data (partly MIT) keep their own
licences; see [`docs/licenses`](docs/licenses/README.md) for every bundled piece.
