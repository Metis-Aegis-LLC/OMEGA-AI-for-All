/* The setup wizard: shown instead of Chat the first time (no config.yaml), and again from Settings.
   It asks, then writes: OMEGA's config.yaml, and Hermes's own settings through Hermes's own command.
   Nothing is downloaded or published without a yes on the page. */
(() => {
  const O = window.O, S = O.S, $ = O.$, esc = O.esc, el = O.el;
  const STEPS = ['Welcome', 'The agent', 'Models', 'Phone', 'Done'];
  const W = { step: 0, info: null, agent: '', trusted: [], llm: null, phone: '', result: null, firstRun: false };
  let root = null, poll = null;

  const gb = (bytes) => `${(bytes / 1e9).toFixed(1)} GB`;

  async function open(step = 0) {
    W.firstRun = !!S.setup;
    root?.remove();
    root = el(`<section class="wizard" role="dialog" aria-modal="true" aria-labelledby="wz-title">
      <div class="wz-inner"><ol class="wz-steps" aria-label="Setup steps"></ol><div class="wz-body"></div>
      <div class="wz-nav"><button class="btn ghost" id="wz-back" type="button">Back</button><div class="spacer"></div>
        ${W.firstRun ? '' : '<button class="btn ghost" id="wz-close" type="button">Close</button>'}
        <button class="btn accent" id="wz-next" type="button">Next</button></div></div></section>`);
    document.body.append(root);
    root.querySelector('#wz-back').onclick = () => go(W.step - 1);
    root.querySelector('#wz-next').onclick = next;
    root.querySelector('#wz-close')?.addEventListener('click', close);
    try { W.info = await O.api('/api/setup'); }
    catch (e) { root.querySelector('.wz-body').innerHTML = `<p class="hint">Couldn't read this computer's details: ${esc(e.message)}</p>`; return; }
    const cur = W.info.current;
    if (!W.firstRun) {
      W.agent = !cur.hermes ? 'off' : cur.trusted.length ? 'full' : 'sandbox';
      W.trusted = cur.trusted.slice();
      W.llm = { source: 'custom', url: cur.llm_url, chat_model: cur.chat_model, models: [cur.chat_model] };
    }
    go(step);
  }
  function close() { clearInterval(poll); root?.remove(); root = null; }

  function go(step) {
    W.step = Math.max(0, Math.min(STEPS.length - 1, step));
    root.querySelector('.wz-steps').innerHTML = STEPS.map((s, i) =>
      `<li class="${i === W.step ? 'now' : i < W.step ? 'past' : ''}" ${i === W.step ? 'aria-current="step"' : ''}>${esc(s)}</li>`).join('');
    root.querySelector('#wz-back').hidden = W.step === 0 || !!W.result;
    const body = root.querySelector('.wz-body');
    body.innerHTML = '';
    body.append([welcome, agent, models, phone, done][W.step]());
    body.querySelector('h1')?.setAttribute('id', 'wz-title');
    root.querySelector('.wz-inner').scrollTop = 0;
    refreshNext();
  }

  function refreshNext() {
    const nextBtn = root.querySelector('#wz-next');
    const ok = [true, !!W.agent && (W.agent !== 'full' || W.trusted.length > 0),
      !!(W.llm && W.llm.chat_model && W.llm.ready !== false), true, true][W.step];
    nextBtn.disabled = !ok;
    nextBtn.textContent = W.step === 4 ? (W.result ? 'Open Chat' : 'Save and finish') : 'Next';
    nextBtn.hidden = W.step === 4 && W.saving;
  }

  async function next() {
    if (W.step < 4) return go(W.step + 1);
    if (W.result) { close(); S.setup = false; location.hash = 'chat'; return O.boot(); }
    await save();
  }

  // ---- 1. Welcome ------------------------------------------------------------------------------------
  function welcome() {
    const m = W.info.machine;
    const low = m.total_gib < 8;
    return el(`<div><h1>Welcome to Omega Lab</h1>
      <p class="lead">A private AI workspace that runs on your own computer: chat, search with sources, lessons,
        and an agent that can do things for you. Nothing leaves this machine unless you ask it to.</p>
      <div class="section-label">This computer</div>
      <div class="parts">
        ${row('System', `${m.os_pretty} · ${m.arch} · ${m.cpus} processor threads`, 'ok')}
        ${row('Memory', `${m.total_gib} GB in all, ${m.available_gib} GB free now`, low ? 'warn' : 'ok',
          low ? 'Under 8 GB: only small models will fit.' : '')}
        ${row('Graphics', m.gpus.length ? m.gpus.join(', ') : 'None found; models will run on the processor (slower).', m.gpus.length ? 'ok' : 'warn')}
        ${row('Free disk', `${m.disk_free_gib} GB`, m.disk_free_gib < 10 ? 'warn' : 'ok', m.disk_free_gib < 10 ? 'Models need several GB each.' : '')}
      </div></div>`);
  }
  function row(name, text, state, note = '') {
    return `<div class="part"><span class="dot ${state}"></span><div><strong>${esc(name)}</strong><div class="hint">${esc(text)}</div>
      ${note ? `<div class="hint">${esc(note)}</div>` : ''}</div></div>`;
  }

  // ---- 2. How much may the agent touch? ---------------------------------------------------------------
  function agent() {
    const d = W.info.docker, h = W.info.hermes;
    const box = el(`<div><h1>How much may the agent touch?</h1>
      <p class="lead">Hermes Agent can run commands and write files for you. Pick how far it can reach.</p>
      ${h.installed ? '' : `<p class="notice">Hermes Agent isn't installed yet, so Agent mode will stay off.
        <a href="${esc(h.install_url)}" target="_blank" rel="noopener">How to install Hermes</a>, then run this setup again from Settings.</p>`}
      <div class="wz-cards" role="radiogroup" aria-label="How much the agent may touch">
        <button class="wz-card" role="radio" data-a="sandbox" type="button"><strong>Sandbox <span class="pill good">recommended</span></strong>
          <span>Hermes runs commands inside a Docker container. It can't touch your files outside the container,
            so it doesn't stop to ask before each command: the container is the boundary.</span>
          ${!d.installed ? `<span class="warn-line">Docker isn't installed. <a href="${esc(d.install_url)}" target="_blank" rel="noopener">Get Docker</a> (free).</span>`
            : !d.running ? '<span class="warn-line">Docker is installed but not running. Start it before using Agent mode.</span>' : ''}</button>
        <button class="wz-card" role="radio" data-a="full" type="button"><strong>Full access</strong>
          <span>Hermes runs on this computer, so it can really use it. Risky commands wait for your answer in chat.
            You pick the folders it may write files in.</span></button>
      </div>
      <p class="hint wz-caution">An AI agent can make mistakes. Sandbox keeps those mistakes inside the box.</p>
      <div class="wz-trusted" hidden><div class="section-label">Folders Hermes may write in</div><ul class="trusted-list"></ul>
        <button class="btn ghost small" type="button" id="add-folder">Add a folder</button><div class="picker" hidden></div>
        <p class="hint">This limit covers Hermes's file tools. Commands it runs can still reach other files you can reach; the risky ones wait for your yes.</p></div>
      <p><button class="link-btn" type="button" id="agent-off">Leave the agent off for now</button></p></div>`);
    const pick = (a) => {
      W.agent = a;
      box.querySelectorAll('.wz-card').forEach((c) => c.setAttribute('aria-checked', String(c.dataset.a === a)));
      box.querySelector('.wz-trusted').hidden = a !== 'full';
      box.querySelector('#agent-off').textContent = a === 'off' ? 'The agent stays off (pick a card to turn it on)' : 'Leave the agent off for now';
      refreshNext();
    };
    box.querySelectorAll('.wz-card').forEach((c) => { c.setAttribute('aria-checked', 'false'); c.onclick = () => pick(c.dataset.a); });
    box.querySelector('#agent-off').onclick = () => pick('off');
    const list = box.querySelector('.trusted-list');
    const drawList = () => {
      list.innerHTML = W.trusted.length ? W.trusted.map((t, i) => `<li><code>${esc(t)}</code> <button class="link-btn" data-i="${i}" type="button">remove</button></li>`).join('')
        : '<li class="hint">None yet.</li>';
      list.querySelectorAll('button').forEach((b) => b.onclick = () => { W.trusted.splice(+b.dataset.i, 1); drawList(); refreshNext(); });
    };
    drawList();
    box.querySelector('#add-folder').onclick = () => picker(box.querySelector('.picker'), (p) => {
      if (!W.trusted.includes(p)) W.trusted.push(p); drawList(); refreshNext();
    });
    if (W.agent) pick(W.agent);
    return box;
  }

  async function picker(pane, onPick, path = '') {
    pane.hidden = false;
    let f;
    try { f = await O.api(`/api/setup/folders?path=${encodeURIComponent(path)}`); }
    catch (e) { pane.innerHTML = `<p class="hint">${esc(e.message)}</p>`; return; }
    pane.innerHTML = `<div class="picker-head"><code>${esc(f.path)}</code></div>
      <div class="picker-list">${f.parent ? '<button type="button" data-p="..">⬆ Up one folder</button>' : ''}
      ${f.dirs.map((d) => `<button type="button" data-d="${esc(d)}">📁 ${esc(d)}</button>`).join('') || '<p class="hint">No folders inside.</p>'}</div>
      <div class="picker-actions"><button class="btn accent small" type="button" id="use-folder">Use this folder</button>
        <button class="btn ghost small" type="button" id="cancel-folder">Cancel</button></div>`;
    pane.querySelectorAll('.picker-list button').forEach((b) => b.onclick = () =>
      picker(pane, onPick, b.dataset.p ? f.parent : `${f.path}/${b.dataset.d}`));
    pane.querySelector('#use-folder').onclick = () => { pane.hidden = true; onPick(f.path); };
    pane.querySelector('#cancel-folder').onclick = () => { pane.hidden = true; };
  }

  // ---- 3. Models ---------------------------------------------------------------------------------------
  function models() {
    const rec = W.info.recommended, servers = W.info.servers;
    const box = el(`<div><h1>Models</h1>
      <p class="lead">Omega Lab talks to AI models through a model server on this computer.</p>
      <div class="wz-cards one" role="radiogroup" aria-label="Where the models come from">
        ${servers.map((s, i) => `<button class="wz-card" role="radio" data-src="server" data-i="${i}" type="button">
          <strong>Use the model server that's already running</strong>
          <span>${esc(s.what)} at <code>${esc(s.url)}</code> with ${s.models.length} model${s.models.length === 1 ? '' : 's'}.</span></button>`).join('')}
        <button class="wz-card" role="radio" data-src="download" type="button">
          <strong>Download a model for this computer</strong>
          <span>${esc(rec.name)}: ${gb(rec.bytes)}, ${esc(rec.license)} license. ${esc(rec.about)}
            ${W.info.llama_server ? '' : 'It also needs llama.cpp\'s server (about 40 MB, MIT license).'}</span></button>
      </div>
      <div class="wz-detail"></div>
      <details class="advanced"><summary>Advanced: any OpenAI-compatible address</summary>
        <div class="form-grid"><label>Address <input id="adv-url" placeholder="http://127.0.0.1:8080/v1"></label>
          <label>Key (if it needs one) <input id="adv-key" type="password" autocomplete="off"></label>
          <button class="btn ghost small" type="button" id="adv-look">Look for models</button></div></details></div>`);
    const detail = box.querySelector('.wz-detail');
    const mark = (card) => box.querySelectorAll('.wz-card').forEach((c) => c.setAttribute('aria-checked', String(c === card)));
    box.querySelectorAll('.wz-card').forEach((c) => {
      c.setAttribute('aria-checked', 'false');
      c.onclick = () => { mark(c); c.dataset.src === 'server' ? serverPick(servers[+c.dataset.i]) : downloadPick(); };
    });
    function choose(url, names, key = '') {
      W.llm = { source: url === 'download' ? 'download' : 'server', url, api_key: key, models: names, chat_model: W.llm?.models?.join() === names.join() ? W.llm.chat_model : names[0] };
      detail.innerHTML = `<label class="model-pick">Chat with <select id="chat-model">${names.map((n) =>
        `<option ${n === W.llm.chat_model ? 'selected' : ''}>${esc(n)}</option>`).join('')}</select></label>`;
      detail.querySelector('select').onchange = (e) => { W.llm.chat_model = e.target.value; };
      refreshNext();
    }
    function serverPick(s) { choose(s.url, s.models); }
    function downloadPick() {
      W.llm = { source: 'download', chat_model: 'chat', ready: rec.downloaded && !!W.info.llama_server };
      drawDownload(); refreshNext();
    }
    function drawDownload() {
      const need = [!rec.downloaded && ['model', `${rec.name} (${gb(rec.bytes)})`], !W.info.llama_server && ['llama', 'llama.cpp\'s server (about 40 MB)']].filter(Boolean);
      if (!need.length) { W.llm.ready = true; detail.innerHTML = '<p class="hint">✓ The model and its server are on this computer.</p>'; refreshNext(); return; }
      detail.innerHTML = `<p class="hint">To download: ${need.map((n) => esc(n[1])).join(' and ')}, from Hugging Face and GitHub.
        Each file is checked against its published checksum.</p>
        <button class="btn accent small" type="button" id="dl-go">Yes, download</button>
        <div class="bar" hidden><div></div></div><p class="hint" id="dl-note"></p>`;
      detail.querySelector('#dl-go').onclick = async (ev) => {
        ev.target.disabled = true;
        for (const [what] of need) {
          try { await O.post('/api/setup/download', { what }); }
          catch (e) { detail.querySelector('#dl-note').textContent = O.explain(e.message).title; ev.target.disabled = false; return; }
          const st = await follow(detail);
          if (st.status !== 'done') { ev.target.disabled = false; return; }
        }
        W.info = await O.api('/api/setup'); Object.assign(rec, W.info.recommended); drawDownload();
      };
    }
    box.querySelector('#adv-look').onclick = async () => {
      const url = box.querySelector('#adv-url').value.trim(), key = box.querySelector('#adv-key').value;
      try { const r = await O.post('/api/setup/models', { url, api_key: key }); mark(null); choose(r.url, r.models, key); W.llm.source = 'custom'; }
      catch (e) { detail.innerHTML = `<p class="hint">${esc(O.explain(e.message).title)}</p>`; }
    };
    if (W.llm) {
      const i = servers.findIndex((s) => s.url === W.llm.url);
      if (W.llm.source === 'download') { mark(box.querySelector('[data-src="download"]')); downloadPick(); }
      else if (i >= 0) { mark(box.querySelector(`[data-i="${i}"]`)); choose(W.llm.url, servers[i].models); }
      else if (W.llm.url) { box.querySelector('#adv-url').value = W.llm.url; box.querySelector('.advanced').open = true; choose(W.llm.url, W.llm.models || [W.llm.chat_model], W.llm.api_key || ''); W.llm.source = 'custom'; }
    }
    return box;
  }

  function follow(pane) {
    const bar = pane.querySelector('.bar'), note = pane.querySelector('#dl-note');
    bar.hidden = false;
    return new Promise((resolve) => {
      clearInterval(poll);
      poll = setInterval(async () => {
        let st; try { st = await O.api('/api/setup/download'); } catch { return; }
        const pct = st.total ? Math.round((st.done / st.total) * 100) : 0;
        bar.firstElementChild.style.width = `${pct}%`;
        note.textContent = st.status === 'downloading' ? `${st.label}: ${gb(st.done)} of ${gb(st.total)} (${pct}%)`
          : st.status === 'unpacking' ? `${st.label}: unpacking…` : st.status === 'failed' ? `${st.label} failed: ${st.error}` : `${st.label}: ${st.status}`;
        if (!['downloading', 'unpacking'].includes(st.status)) { clearInterval(poll); resolve(st); }
      }, 700);
    });
  }

  // ---- 4. Phone (optional) ---------------------------------------------------------------------------------
  function phone() { return O.WizardPhone ? O.WizardPhone(W, refreshNext) : el('<div><h1>Phone</h1><p class="lead">You can set this up later from Settings.</p></div>'); }

  // ---- 5. Done ---------------------------------------------------------------------------------------------
  function done() {
    if (W.result) return doneResult();
    const agentText = { sandbox: 'Sandbox: Hermes runs commands in Docker.', full: `Full access, writing only in: ${W.trusted.join(', ')}. Risky commands wait for your answer.`, off: 'The agent stays off.' }[W.agent];
    const modelText = W.llm.source === 'download' ? `${W.info.recommended.name}, downloaded to this computer.` : `“${W.llm.chat_model}” at ${W.llm.url}.`;
    return el(`<div><h1>Ready to save</h1>
      <div class="parts">${row('The agent', agentText, 'ok')}${row('Models', modelText, 'ok')}
        ${row('Phone', W.phone === 'serve' ? 'Set up the https address after saving.' : 'Not now (you can do it later from Settings).', 'ok')}</div>
      <p class="hint">Saving writes Omega Lab's config.yaml${W.agent !== 'off' && W.info.hermes.installed ? ' and Hermes\'s own settings (its config.yaml and .env are backed up first)' : ''}.</p>
      <p class="hint" id="save-note"></p></div>`);
  }

  async function save() {
    const note = root.querySelector('#save-note');
    W.saving = true; refreshNext(); note.textContent = 'Saving… (Hermes takes a few seconds per setting)';
    try {
      const llm = W.llm.source === 'download' ? { source: 'download' } : { source: W.llm.source, url: W.llm.url, api_key: W.llm.api_key || '', chat_model: W.llm.chat_model };
      W.result = await O.post('/api/setup/apply', { agent: W.agent, trusted: W.trusted, llm, phone: W.phone === 'http' ? 'http' : '' });
      S.key = W.result.access_key; localStorage.setItem('omega.key', S.key);
      if (W.phone === 'serve') W.result.phone = await O.WizardPhoneServe(W);
      else if (W.phone === 'http') {
        const p = await O.api('/api/setup/phone');
        W.result.phone = { ok: true, url: p.http_url, qr: (await O.post('/api/setup/phone/qr', { url: p.http_url })).svg };
      }
      go(4);
    } catch (e) { note.textContent = O.explain(e.message).title || e.message; }
    finally { W.saving = false; refreshNext(); }
  }

  function doneResult() {
    const r = W.result;
    const box = el(`<div><h1>All set</h1>
      <p class="lead">Omega Lab saved its settings${r.hermes.length ? ' and Hermes\'s' : ''}.</p>
      ${r.hermes.length ? `<div class="section-label">Hermes settings changed</div><ul class="plain">${r.hermes.map(([k, v]) => `<li><code>${esc(k)}</code> = <code>${esc(v)}</code></li>`).join('')}</ul>` : ''}
      ${r.backups.length ? `<p class="hint">Backups of the earlier files: ${r.backups.map((b) => `<code>${esc(b)}</code>`).join(', ')}</p>` : ''}
      ${r.notes.map((n) => `<p class="notice">${esc(n)}</p>`).join('')}
      <div class="wz-phone-result"></div></div>`);
    if (r.phone && O.WizardPhoneResult) box.querySelector('.wz-phone-result').append(O.WizardPhoneResult(r));
    return box;
  }

  O.Wizard = { open, close };
})();
