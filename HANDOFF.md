# Handoff: install and test OMEGA v0.1 on the first node

For Claude Code on the node. Work through the steps in order, record what happened, and push a
report. The plan this build follows is `docs/v0.1-plan.md`.

## House rules

- **This repo is public.** Never commit node names, Tailscale addresses, hostnames, usernames, keys,
  passwords or private model names. Those go only in `config.yaml` and `llama-swap.yaml`, which git
  ignores. Check `git status` and the diff before every commit.
- **Don't break what's already running.** This node may already serve a model over llama-server for
  other projects, or run other services. Before you start anything, list running services and ports
  (`systemctl --user list-units --type=service`, `ss -ltnp`). Don't stop or change any of them without
  asking Tommy first. If an existing model server holds memory OMEGA needs, stop and ask.
- **Memory is tight (32 GB shared with the GPU).** Only one model may be loaded at a time. That is
  what llama-swap is for.
- If a step needs a decision (which model file, which port), ask Tommy rather than guessing.

## 1. Get the code and run the tests

```bash
cd ~ && git clone https://github.com/Metis-Aegis-LLC/OMEGA-AI-for-All.git || (cd ~/OMEGA-AI-for-All && git pull)
cd ~/OMEGA-AI-for-All && bash scripts/install.sh
.venv/bin/python -m pytest -q        # expect: 14 passed
```

## 2. llama-swap

1. Check for it: `which llama-swap`. If missing, install the latest Linux release binary from
   github.com/mostlygeek/llama-swap into `~/.local/bin`.
2. Find the node's llama-server (the Vulkan build already used on this node) and the model files on disk.
   Ask Tommy which GGUF is the chat model and which, if any, should be a second step model.
3. `cp scripts/llama-swap.example.yaml llama-swap.yaml` and fill in real paths and flags. Keep the
   flags this node already uses successfully for each model (context size, KV cache types).
4. Pick a free port (8080 if nothing uses it). Run it as a systemd user service listening on 127.0.0.1.
5. Check: `curl -s 127.0.0.1:<port>/v1/models` lists the models, and a chat request to each model
   returns text. Note how long each model takes to load: that's the swap cost per step.

## 3. Hermes Agent

1. Check for it: `which hermes`. If missing, install it following its own docs.
2. Point Hermes's model provider at llama-swap as a custom OpenAI-compatible endpoint
   (`http://127.0.0.1:<llama-swap port>/v1`, model = the llama-swap name it should use).
3. Turn on its API server: in `~/.hermes/.env` set `API_SERVER_ENABLED=true` and
   `API_SERVER_KEY=<a new random key>`. Run `hermes gateway` as a systemd user service.
   It should log "API server listening on http://127.0.0.1:8642".
4. Check: `curl -s -H "Authorization: Bearer <key>" 127.0.0.1:8642/health`.

## 4. Configure and start OMEGA

1. Edit `config.yaml`: `assistant_name`, `llm.base_url` (llama-swap), `llm.chat_model`, `models`
   (every llama-swap model steps may use, with one-line descriptions), `hermes.api_key`.
2. To reach it from Tommy's phone: set `host` to this node's Tailscale IP and `access_key` to a new
   random key. Give Tommy the key in chat, never in a file in the repo.
3. `systemctl --user enable --now omega`, then `curl -s http://<host>:8765/api/health`.

## 5. Acceptance tests (from docs/v0.1-plan.md)

Run each one for real and record pass or fail, with timings and anything odd:

- [ ] Chat streams from the chat model, in light and dark
- [ ] Search mode gives a cited answer with source cards, check results and a speculation rating
- [ ] "Make a plan" on a real job gives a plan card with at least two steps
- [ ] Running it locks the chat; the progress bar and ticker move
- [ ] A `model` step on a second model swaps models, and the chat model comes back for the readout
- [ ] A `hermes` step runs through Hermes and its tool progress shows in the ticker
- [ ] A `figure` step produces a PNG in the chat
- [ ] `systemctl --user restart omega` mid-run resumes at the first unfinished step
- [ ] The readout lists each step and checks the plan's "done when" items

A good real test job: "Explain why a pendulum's period depends on its length, check the formula
against sources, plot period against length from 0.1 to 2 m, and have Hermes save the result to a
markdown file in ~/omega-test."

## 6. Report back

Write `reports/first-node-<YYYY-MM-DD>.md` with: what was installed and where (no addresses or
keys), test results, model load times, and every bug or rough edge with the exact error. Fix small
bugs in OMEGA itself if they're clear, with a test, in the same branch. Then:

```bash
git checkout -b first-node-report
git add reports/ omega/ web/ tests/   # never config.yaml or llama-swap.yaml
git commit -m "First node install report"
git push -u origin first-node-report
```
