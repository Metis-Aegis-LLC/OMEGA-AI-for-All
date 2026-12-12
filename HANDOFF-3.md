# Handoff three: Omega Lab for everyone

For Claude Code on the node. This builds on branch `v0.2-one-interface` (handoff two). Work on a new
branch from it, `v0.3-everyone`, and push a report at the end like the earlier handoffs.

Written before any code, so the build can be checked against it afterwards.

## What this is for

Omega Lab is free and open source, and it's the sample that shows what Metis Aegis can set up for
people. So v0.3 is about strangers, not the lab: someone who has never heard of llama-swap should be
able to install it on Linux, Mac or Windows, open it like any other app, pick how much the agent may
touch, and talk to it from their phone.

Four tracks, in this order:

1. **The install wizard**, with the Sandbox or Full access choice
2. **Hermes's approval questions answered in chat**
3. **Mac and Windows**, then **real installers**
4. **Phone**: Tailscale and an app icon on the home screen

## House rules (same as before, plus two)

- **This repo is public.** Never commit node names, Tailscale addresses, hostnames, usernames, keys,
  passwords or private model names. Check `git status` and the diff before every commit.
- **Don't break what's already running** on the lab node. Ask Tommy before stopping or changing any
  service.
- **Lab rules still hold for the lab:** nothing restarts itself after a crash and nothing starts at boot.
  The desktop app keeps to this: opening the app starts OMEGA, closing it stops it.
- **Security comes from Hermes and the operating system, not new code of ours.** OMEGA only sets
  Hermes's own options and passes its questions to the person. Don't write our own command filter.
- **New:** anything that would publish something about the user (a certificate, a public URL) is asked,
  never done by default.
- If a step needs a decision, ask Tommy rather than guessing.

## 0. License first

The repo has no LICENSE file, so legally nobody may copy or change it yet, which is the opposite of
the point. Tommy chose AGPL-3.0 (the license Odysseus uses). Add `LICENSE` with the AGPL-3.0 text, add
a License section to the README, and keep the font licenses in `docs/licenses`. Check every bundled or
vendored piece (fonts, `web/data/elements.json`, anything copied from Pŷr) is compatible, and list any
that isn't in the report.

## 1. The install wizard

The first time OMEGA opens with no `config.yaml`, it shows a wizard in the same look instead of the chat.
Every screen can be gone back to later from Settings.

1. **Welcome.** One sentence on what Omega Lab is, and a system check (the existing one): OS, memory, GPU,
   free disk.
2. **How much may the agent touch?** Two cards, nothing pre-picked:
   - **Sandbox (recommended).** Hermes runs commands inside a Docker container
     (`terminal.backend: docker`, `docker_forward_env: []`). It can't touch your files outside the
     container. Hermes skips its approval prompts here because the container is the boundary. If Docker
     isn't installed, the card says so and links the official installer.
   - **Full access.** Hermes runs on this computer (`terminal.backend: local`) so it can really use it.
     Dangerous commands wait for your answer in chat (track 2). The person picks the trusted folders with
     a folder picker, which sets Hermes's write sandbox (`HERMES_WRITE_SAFE_ROOT`). Approval mode stays
     `manual`; the wizard never offers `off`.
   - Under both cards, one plain line: an AI agent can make mistakes, and Sandbox keeps those mistakes
     inside the box.
3. **Models.** If a model server is already running, offer to use it. Otherwise offer one recommended
   small model for this machine's memory, with its size and license, and download it only after the
   person says yes. Advanced: point at any OpenAI-compatible address instead.
4. **Phone (optional).** Track 4.
5. **Done.** Writes `config.yaml`, writes the Hermes settings above into `~/.hermes/config.yaml` and
   `~/.hermes/.env` (back up both first, change only the keys listed here), and opens Chat.

## 2. Hermes's approval questions in chat

Today a Hermes step calls Hermes's API server with a plain chat completion. Hermes's docs say sessions
on the API server deny dangerous commands by default (`approvals.unattended_mode: deny`), except a
client that can answer: `/v1/runs` and streaming chat completions get the approval request, answered
with `POST /v1/runs/{id}/approval`. Check the exact event and body shape against the Hermes version
installed (its docs: Security, and the API server page) before writing code.

- Agent mode and `hermes` plan steps listen for the approval event and show an approval card in chat:
  the command, Hermes's reason it's flagged, and four buttons matching Hermes's own choices:
  **Once**, **This session**, **Always**, **Deny**.
- The answer goes back to Hermes with the approval endpoint. Nothing runs until it does.
- If no one answers within Hermes's `approvals.timeout`, Hermes's own default applies (deny), and the
  card says it timed out.
- During a locked plan run, the card appears above the ticker, and the run waits.
- Hermes's hardline blocks are shown as "Hermes refused this" with no buttons.
- Every question and answer is written to the run log.

## 3. Mac and Windows, then installers

**Make it run first:**

- `omega/swap.py` reads Linux-only things (`MemAvailable`, `/proc`). Use `psutil` for memory and
  process checks so the pre-flight and memory guard work on all three systems, with the same tests.
- The llama-server build per system: Metal on Apple Silicon, CUDA or Vulkan on Windows, the existing
  Vulkan build on Linux. The wizard picks the right official release.
- Hermes: follow its own install docs for Mac and Windows. If Windows needs WSL2 for Hermes, the wizard
  says so plainly, and Agent mode and `hermes` steps stay off until it's set up. Chat, Search, Learn,
  Talk, Compare, Notes and Tools must work without Hermes.
- Replace the systemd-only install with a small launcher in Python (`omega/launch.py`) that starts
  omega-swap and the server, opens the browser and stops both on quit. Keep the systemd unit for
  the lab.

**Then package it:**

- Linux: Flatpak and AppImage. Windows: an .exe installer. Mac: a .dmg (unsigned at first; the report
  says what signing and notarization would need and cost).
- Each build comes from GitHub Actions on all three systems, attached to a GitHub release.
- Opening the app starts OMEGA; closing it (or Quit in the tray menu) stops it and frees the memory.
  No autostart.

## 4. Phone: Tailscale and the home-screen app

- Add a web app manifest and a small service worker with Omega Lab's name and icon, in cream and ember,
  so phones offer "Add to Home Screen" and it opens full screen like an app.
- Phones only install web apps and allow the microphone over https. With Tailscale, the easy way is
  `tailscale serve`, which gives an https address on the tailnet. **That is a decision for the person:**
  the certificate puts the machine's tailnet name in public certificate logs. The wizard explains this in
  one sentence and asks; if they say no, OMEGA works over plain http on the tailnet without the app icon
  or microphone, and the page says why.
- The wizard checks Tailscale is installed and signed in, runs the serve command only after a yes, and
  shows a QR code of the address to scan with the phone. It also shows the access key once, to type on
  the phone.
- Approval cards (track 2) work on the phone, so the agent can be approved from anywhere.

## Done when

- [ ] `LICENSE` is AGPL-3.0, the README says so, and every bundled asset's license is checked
- [ ] A fresh account on Linux with no `config.yaml` gets the wizard and ends in a working Chat
- [ ] Sandbox: a Hermes step runs in Docker, and a file it writes outside the container's folder does not
      appear on the host
- [ ] Full access: a dangerous command shows an approval card; Deny stops it, Once runs it, and a timeout
      denies it; all three are in the run log
- [ ] Full access: Hermes can't write outside the trusted folders picked in the wizard
- [ ] OMEGA starts and chats on Mac and Windows (on real machines, or CI runners where hardware is
      needed only for the model), and every test passes on all three
- [ ] The Flatpak, AppImage, .exe and .dmg each install, open the app, and stop everything on quit
- [ ] Over `tailscale serve`, a phone installs the app from the browser and the icon opens it full screen
- [ ] Over plain http, the page explains why there's no install or microphone
- [ ] A person who has never used it (Tommy's pick) installs it from a release with no help, and the report
      lists everywhere they got stuck

## Report back

Write `reports/v0.3-<YYYY-MM-DD>.md` with screenshots of each wizard screen, the approval card on a phone,
what passed and failed from the list above, and every rough edge with the exact error. Push branch
`v0.3-everyone`.
