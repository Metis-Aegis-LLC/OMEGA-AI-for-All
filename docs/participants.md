# External participants, remote models, and a node that loads no models

## External participants
A participant is a mind with its own memory, identity checks and rules that OMEGA talks to but doesn't run. It is an
HTTP endpoint (config `participants`) with two routes:

- `GET <url>/info` → `{"name": …}` (used by the settings check)
- `POST <url>/turn` with `{"conversation": "<id>", "text": "<the person's message>"}` and the headers
  `Authorization: Bearer <key>` and `X-Speaker-Token: <speaker_token>`
  → `{"reply": "…", "closed": false, "notices": ["plain lines"], "turn": 3}`

Rules OMEGA keeps:
- **One message per turn.** OMEGA's own chat history is never sent; the participant keeps its own memory.
- **The speaker comes from the signed token,** which the participant's operator issues for the person using this OMEGA.
  OMEGA never claims an identity from what someone types.
- **`closed: true` closes the conversation for good.** OMEGA refuses later messages to it before sending anything, and
  the Chat input is locked. A participant may also answer `409 {"closed": true}`.
- **Notices** are shown as plain lines under the reply. They're copies; the participant's own alert channels stay the
  real ones.
- **There is no load, unload, pause, resume or train call.** OMEGA can't do any of those to a participant.

In Chat, participants appear in the model picker under "Participants". Plans and Search don't use them.

## Remote models
`remote_models: {name: {base_url, api_key, description}}`. Plan steps (and Chat) can use these like local models;
OMEGA sends each request to that model's own endpoint and never asks it to load or unload anything.

## A node that loads no models
`local_models: false` makes OMEGA a pure client on this node:
- no swapper is started, "Free the memory" and "Allow loading again" are refused, and picture models are off;
- only the chat model (an already-running server that OMEGA just calls) and `remote_models` can be used. Any other
  model name is refused before a request is made.

`training: false` turns the Training tab and its routes off.
