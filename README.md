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
  each tool step shows as it happens. When Hermes asks before a risky command, the question appears as a
  card with Hermes's own choices (Allow once, Allow this session, Always allow, Deny); no answer in time
  is a no. Hermes's outright refusals show as "Hermes refused". Every question and answer is logged
  (`approvals.jsonl` in the data folder, and the run log for plans). OMEGA filters nothing itself. If Hermes's model can see (`hermes.sees_pictures`), attached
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
- **Training** (Gymnasion): fine-tune a model on your own examples, on your own computer. Omega Lab checks
  the hardware, recommends a trainer and the biggest model it can handle, checks the data file (with line
  numbers for anything wrong), runs [Unsloth](https://github.com/unslothai/unsloth) or
  [LLaMA-Factory](https://github.com/hiyouga/LLaMA-Factory) with a live loss chart, then proves the result:
  base and trained answers side by side on examples it never trained on, and the exported GGUF loaded in
  llama.cpp. One click puts the trained model in Chat. See [Training](#training) below.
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

## Install it

One line, no admin rights, free. **Windows** (PowerShell):

```powershell
irm https://raw.githubusercontent.com/Metis-Aegis-LLC/OMEGA-AI-for-All/main/install.ps1 | iex
```

**Linux (x86-64) and macOS (Apple Silicon)** (Terminal):

```sh
curl -fsSL https://raw.githubusercontent.com/Metis-Aegis-LLC/OMEGA-AI-for-All/main/install.sh | sh
```

They download the app for your system from the latest [release](https://github.com/Metis-Aegis-LLC/OMEGA-AI-for-All/releases),
check it against the release's `SHA256SUMS.txt`, and install it for you only (Windows:
`%LOCALAPPDATA%\Programs\Omega Lab`; Linux: `~/.local/opt/omega-lab` and an app-menu entry; macOS:
`~/Applications`). `OMEGA_LAB_UNINSTALL=1 sh install.sh` removes it again on Linux and macOS (Windows: Settings → Apps).
The apps aren't code-signed, because signing costs money every year; installed this way, neither Windows
nor macOS stops them with a warning. If you download a file from the release page yourself instead,
Windows may say "Windows protected your PC" (**More info → Run anyway**) and macOS may refuse to open it
the first time (right-click it → **Open**).

**Having an AI agent install it?** Point it at [AGENT-INSTALL.md](AGENT-INSTALL.md): step-by-step
instructions it can follow, including which setup questions to ask you rather than decide.

Opening the app starts Omega Lab and opens it in your browser; **Quit** (in the tray menu, or
Settings → Quit) stops it and everything it started, which frees the model's memory. Nothing starts at
login. The installers are built and tested by GitHub Actions (`.github/workflows/package.yml`): each one
is installed by the scripts above and started in CI before a release is drafted.

### Run it from source

On any system with Python 3.11+ (including Linux on ARM and Intel Macs):

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt    # Windows: .venv\Scripts\pip
.venv/bin/python -m omega.launch
```

The first time, there's no `config.yaml`, so Omega Lab opens a **setup wizard** (only on the computer
itself) instead of the chat:

1. **Welcome**: what this computer has (system, memory, graphics, free disk).
2. **How much may the agent touch?** *Sandbox* runs Hermes's commands in Docker, away from your files.
   *Full access* runs them on your computer: risky commands wait for your answer in chat, and Hermes's
   file tools may write only in the folders you pick. The wizard changes Hermes's own settings with
   Hermes's own `hermes config set`, backs up its `config.yaml` and `.env` first, and lists every key it
   changed. Approval mode stays `manual`; it never offers `off`.
3. **Models**: use a model server that's already running, download one recommended model for this
   machine's memory (shown with its size and license, downloaded only after you say yes and checked
   against its published checksum, with the official llama.cpp server), or any OpenAI-compatible address.
4. **Phone** (optional): see below.
5. **Done**: writes `config.yaml` and opens Chat. Settings → Setup reopens any step.

**Your phone.** With [Tailscale](https://tailscale.com/download) on the computer and the phone, the
wizard offers two ways. *An https address* (`tailscale serve`, run by Omega Lab while it runs): the phone
can install Omega Lab as an app from the browser and use the microphone. Getting the certificate puts
this computer's tailnet name in public certificate logs, so the wizard asks first. *Plain http on the
tailnet*: works in the phone's browser, without the app icon or microphone, because phones allow those
only on https pages (the page says so). Either way the wizard shows a QR code and the access key once.

## Training

The **Training** tab (Gymnasion) fine-tunes a model on your own examples. It wraps two trusted open-source
trainers and never builds its own: [Unsloth](https://github.com/unslothai/unsloth) (fast, low memory;
NVIDIA and AMD GPUs) and [LLaMA-Factory](https://github.com/hiyouga/LLaMA-Factory) (more models and
methods; also runs on Apple Silicon and, slowly, on the processor alone). Each is installed on request
into its own folder with its own PyTorch build: CUDA for NVIDIA, AMD's ROCm wheels (which bring their own
runtime, so no separate ROCm install) for AMD, Metal for Apple. Omega Lab drives them as separate
programs and uses none of their code.

1. **This machine**: the graphics, its memory (on an APU like the Radeon 780M or Strix Halo, the system
   memory the GPU may use) and the drivers, with the largest model each method can train here
   (≈ QLoRA 0.7 GB per billion parameters + 3 GB, LoRA 2.25 GB + 3, full fine-tuning 16 GB + 4;
   less for models under a billion parameters; every run records what it really used).
2. **Trainer**: the recommended one is marked, with the reason. Install takes a few GB.
3. **Base model**: one on the computer (a folder with `.safetensors`; GGUF files can't be trained), a
   suggested starter, or any Hugging Face id. Size, licence and fit are shown.
4. **Data**: a `.json` or `.jsonl` file of chat conversations (`messages` or ShareGPT), Alpaca
   instruction/answer pairs, or `prompt`/`chosen`/`rejected` pairs for preference training (DPO, ORPO).
   It shows the row count, the format, three examples, and every problem with its line number, and can
   save a copy in another format. `examples/training/unit-answers.jsonl` is a small set to try.
5. **Settings**: method (QLoRA, LoRA, full), epochs and intensity, with an Advanced drawer for the rest.
   10% of the rows (at least one, once there are 5 or more) are held out before training and never trained on.
6. **Start**: a live log, progress, time left and a loss chart. The run keeps going if you close the page
   or restart Omega Lab; **Cancel** stops it and everything it started, and a cancelled or failed run can
   resume from its last checkpoint. Chat models are unloaded while training, and the swapper refuses to
   load one until the run ends.

When it finishes, nothing is called done until it's checked: the held-out examples are answered by the
base model and the trained one side by side, with the held-out loss of each; the GGUF is loaded in
llama.cpp and answers the same prompts; the loss curve is saved; and `meta.json` records the base model's
and data's SHA-256, every setting, the trainer's and PyTorch's versions and the hardware, so the run can be
repeated. **Load in chat** adds the GGUF to the model list.

Tested on a Radeon 780M (gfx1103, 24 GB shared): Unsloth QLoRA on Qwen3-1.7B took 97 s for 2 epochs of the
example set and peaked at 2.6 GB of GPU memory; held-out loss fell from 3.26 to 0.05. Runs live in the data
folder under `train/runs/`, trainers under `train/backends/`.

## Run it by hand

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

`python -m omega.launch` does both of those (and starts Hermes's gateway if Agent mode is on), and Quit
stops them. Nothing starts at boot and nothing restarts itself: if a model or OMEGA crashes it stays down until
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
