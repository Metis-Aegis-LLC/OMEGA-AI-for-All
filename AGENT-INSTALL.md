# Installing Omega Lab: instructions for an AI agent

You are an AI agent (Claude Code, Hermes Agent, Codex, or similar) and a person asked you to install
Omega Lab on their computer. Follow these steps in order. They need no admin rights and cost nothing.

**Ground rules, before anything else:**

- **Ask the person** each question marked **ASK** below and wait for the answer. Never decide those for
  them, and never pick the riskier option to save time.
- Don't use `sudo` or an administrator prompt. Nothing here needs it. If something seems to need it,
  stop and tell the person what and why.
- Install nothing that starts by itself at boot or login. Omega Lab runs only when the person opens it.
- Download only from `github.com/Metis-Aegis-LLC/OMEGA-AI-for-All` and the links the app itself shows.
  The install scripts check every download against the release's `SHA256SUMS.txt`. If a check fails,
  stop and report it. Don't work around it.
- Don't publish anything about the person: no certificates, no public addresses, no uploads. The phone
  step below is the one place this comes up, and it is asked.

## 1. Find out what the computer is

| Check | Linux | macOS | Windows (PowerShell) |
|---|---|---|---|
| System and CPU | `uname -sm` | `uname -sm` | `[Environment]::Is64BitOperatingSystem` |
| Memory | `free -g` | `sysctl -n hw.memsize` | `(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory` |
| Free disk | `df -h ~` | `df -h ~` | `Get-PSDrive C` |

The app is built for **Linux x86-64**, **macOS on Apple Silicon (arm64)** and **64-bit Windows 10/11**.
On anything else (Linux on ARM, an Intel Mac), skip to [step 2b](#2b-from-source-any-other-computer).

It needs about 1 GB of disk for itself, plus 2–20 GB for a model, and 8 GB of memory or more. Tell the
person if the machine has less.

## 2a. Install the app (Linux x86-64, macOS arm64, Windows)

Linux or macOS:

```sh
curl -fsSL https://raw.githubusercontent.com/Metis-Aegis-LLC/OMEGA-AI-for-All/main/install.sh | sh
```

Windows (PowerShell, not as administrator):

```powershell
$env:OMEGA_LAB_NO_START = "1"
irm https://raw.githubusercontent.com/Metis-Aegis-LLC/OMEGA-AI-for-All/main/install.ps1 | iex
```

What success looks like: the last lines say `Omega Lab is installed.` and print a `Checked: sha256 …`
line before that. What gets installed:

| System | The app | Start it with |
|---|---|---|
| Linux | `~/.local/opt/omega-lab/app`, `~/.local/bin/omega-lab`, an app-menu entry | `~/.local/bin/omega-lab --no-browser` |
| macOS | `~/Applications/Omega Lab.app` (or `/Applications`) | `"$HOME/Applications/Omega Lab.app/Contents/MacOS/Omega Lab" --no-browser` |
| Windows | `%LOCALAPPDATA%\Programs\Omega Lab\Omega Lab.exe`, a Start-menu entry | `& "$env:LOCALAPPDATA\Programs\Omega Lab\Omega Lab.exe" --no-browser` |

To remove it later: `OMEGA_LAB_UNINSTALL=1 sh install.sh` (Linux/macOS), or *Settings → Apps → Omega Lab
→ Uninstall* on Windows. The person's chats and settings stay unless they delete them.

## 2b. From source (any other computer)

Needs Python 3.11 or newer and git.

```sh
git clone https://github.com/Metis-Aegis-LLC/OMEGA-AI-for-All.git omega-lab
cd omega-lab
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt          # Windows: .venv\Scripts\pip install -r requirements.txt
.venv/bin/python -m omega.launch --no-browser       # Windows: .venv\Scripts\python -m omega.launch --no-browser
```

## 3. Check that it runs

Start it (the command from the table in 2a, or the last line of 2b) and keep it running in the
background; it prints its address. Then:

```sh
curl -s http://127.0.0.1:8765/api/ping
```

Expected the first time: `{"omega":"ok","key_required":false,"setup":true,...}`. `"setup": true` means
the setup wizard is waiting.

If port 8765 is taken, start it with the environment variable `OMEGA_PORT=8790` (any free port) and use
that port everywhere below.

## 4. Setup: the person's decisions

The easiest way is for the **person** to open http://127.0.0.1:8765 in a browser on that computer and
click through the wizard (about two minutes). Recommend that, and offer to do it for them via the steps
below if they'd rather.

To do it for them, first read what the computer has:

```sh
curl -s http://127.0.0.1:8765/api/setup
```

Until setup is saved, the setup routes answer only on the computer itself (127.0.0.1); afterwards they
need the access key in an `X-Omega-Key` header. The reply contains `machine`
(memory, graphics), `recommended` (one model for this much memory: name, size, license), `servers`
(model servers already running), `docker` (whether Docker runs) and `hermes` (whether Hermes Agent is
installed).

Then ask these questions, one at a time:

1. **ASK: "Where should the AI models come from?"** Offer what applies:
   - *A model server that's already running*: only if `servers` lists one. Show its address and models.
   - *Download the recommended model*: name the model, its size in GB and its license from
     `recommended`, and say it downloads from Hugging Face along with the official llama.cpp server.
   - *Another OpenAI-compatible address* (with an API key if it needs one).
2. **ASK: "How much may the agent touch?"** (only if `hermes.installed` is true; otherwise say Agent
   mode stays off until Hermes Agent is installed, and use `"off"`):
   - `"sandbox"`: Hermes runs commands inside Docker, away from their files. Needs Docker (`docker`
     in the reply says whether it runs). **The safe default.**
   - `"full"`: Hermes runs commands on the computer itself; risky ones wait for the person's answer in
     the chat, and its file tools may write only in folders the person names. If they choose this,
     **ASK which folders**, and use only those.
   - `"off"`: no Agent mode.
3. **ASK: "Do you want to use it from your phone?"** Only offer this if Tailscale is installed and
   signed in (`curl -s http://127.0.0.1:8765/api/setup/phone`: `"ip"` is set). Choices: `""` (no),
   `"http"` (plain http on the tailnet: works in the phone's browser, but without the microphone or the
   app icon). The https choice publishes the computer's tailnet name in public certificate logs, so
   leave it to the person: tell them it's in the wizard's Phone step, and do not turn it on yourself.

If they chose the download, start the two downloads one after the other, polling each until `"status"`
is `"done"` (if it's `"failed"`, report its `"error"`):

```sh
curl -s -X POST -H 'content-type: application/json' -d '{"what":"llama"}' http://127.0.0.1:8765/api/setup/download
# poll: curl -s http://127.0.0.1:8765/api/setup/download   → wait for "status": "done"
curl -s -X POST -H 'content-type: application/json' -d '{"what":"model"}' http://127.0.0.1:8765/api/setup/download
# poll again until done (several GB: this can take a while)
```

Then save the choices (one example per case):

```sh
# Downloaded model, Agent in the sandbox, no phone:
curl -s -X POST -H 'content-type: application/json' http://127.0.0.1:8765/api/setup/apply \
  -d '{"agent":"sandbox","llm":{"source":"download"},"phone":""}'

# A server that's already running, Agent with full access to two folders:
curl -s -X POST -H 'content-type: application/json' http://127.0.0.1:8765/api/setup/apply \
  -d '{"agent":"full","trusted":["/home/alex/Projects","/home/alex/Notes"],
       "llm":{"source":"server","url":"http://127.0.0.1:8080/v1","chat_model":"chat"},"phone":""}'
```

The reply has `"ok": true`, the `notes` to pass on to the person, the Hermes settings it changed (with
backups of Hermes's files), and an `access_key`. **Give the access key to the person once, and don't
store or repeat it anywhere else.** A 422 reply says in plain words what's missing; fix that and retry.

## 5. Finish

1. Stop Omega Lab and start it again so it picks up everything: `curl -s -X POST
   -H "X-Omega-Key: <the key>" http://127.0.0.1:8765/api/quit -d '{}'`, then start it as in step 3.
2. Check: `curl -s http://127.0.0.1:8765/api/ping` now shows `"setup": false`.
3. Tell the person:
   - how to open it (app menu / Start menu / Launchpad: **Omega Lab**);
   - that **Quit** (tray icon, or Settings → Quit) stops it and frees the model's memory, and that
     nothing starts by itself;
   - anything from the `notes` in step 4 (for example: start Docker before using Agent mode).

## If something goes wrong

| What you see | What to do |
|---|---|
| `doesn't match its published SHA-256` | Stop. Report it to the person; don't retry from another source. |
| The script says the system isn't supported | Use [step 2b](#2b-from-source-any-other-computer). |
| `/api/ping` doesn't answer | Read what the start command printed; the app explains errors in plain words. |
| 403 `The first setup can only be done on the computer…` | Call it on the computer itself (127.0.0.1), not over the network. |
| 401 `access key required` | Setup is already saved: send the key as an `X-Omega-Key` header, or ask the person for it. |
| macOS: "can't be opened" when the person double-clicks | Only happens with a browser-downloaded file: right-click → Open, or System Settings → Privacy & Security → Open Anyway. |
| Windows: "Windows protected your PC" | Same cause: More info → Run anyway. `install.ps1` avoids it. |

Problems with Omega Lab itself go to https://github.com/Metis-Aegis-LLC/OMEGA-AI-for-All/issues. Don't
include the person's access key, file paths or other private details.
