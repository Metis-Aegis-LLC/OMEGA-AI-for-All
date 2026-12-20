/* Chat: saved sessions, pictures and files, model and thinking pickers, Search and Agent modes, plans and runs. */
(() => {
  const O = window.O, S = O.S, $ = O.$, esc = O.esc, el = O.el, md = O.md;
  // A participant is run by someone else: an image in its reply would load from their server as soon as the message
  // shows, telling them this device's address and when it read the reply (also via "//host/..." links, which the
  // Markdown renderer treats as local). Show every image in a participant's reply as a link instead.
  const noRemoteImages = (text) => String(text || '').replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (_, alt, u) => `[${alt || 'image'}](${u})`);
  const feed = $('#feed'), input = $('#input'), sendBtn = $('#send'), planBtn = $('#plan-btn');
  const C = { session: null, messages: [], mode: 'chat', attachments: [], model: null };
  O.Chat = C;

  // ---- sessions --------------------------------------------------------------------------------
  async function saveSession() {
    const firstUser = C.messages.find((m) => m.role === 'user');
    const title = firstUser ? firstUser.content.replace(/\s+/g, ' ').slice(0, 60) || 'Pictures' : 'New chat';
    const slim = C.messages.map((m) => ({ ...m, images: m.images ? m.images.map((u) => u.length > 400_000 ? null : u).filter(Boolean) : undefined }));
    const pc = C.participantConv || undefined;
    if (!C.session) C.session = await O.post('/api/sessions', { title, messages: slim, model: C.model, participant_conv: pc });
    else await O.api(`/api/sessions/${C.session.id}`, { method: 'PUT', body: JSON.stringify({ title: C.session.title === 'New chat' ? title : C.session.title, messages: slim, model: C.model, participant_conv: pc }) });
    if (C.session.title === 'New chat') C.session.title = title;
    localStorage.setItem('omega.session', C.session.id);
    if (O.view === 'chat') O.refreshList();
  }
  async function openSession(id) {
    try {
      const s = await O.api(`/api/sessions/${id}`);
      C.session = s; C.messages = s.messages || []; C.participantConv = s.participant_conv || null;
      if (s.model && (S.state?.models[s.model] || (S.state?.participants || {})[participantOf(s.model)])) C.model = s.model;
      else if (S.state?.chat_model) C.model = S.state.chat_model;
      if (C.model) $('#model-pick').value = C.model;
      localStorage.setItem('omega.session', id);
    } catch { C.session = null; C.messages = []; }
    syncPickers(); drawAttachments(); setBusy(S.busy); renderAll(); O.refreshList();
  }
  function newChat() { C.session = null; C.messages = []; C.participantConv = null; localStorage.removeItem('omega.session'); renderAll(); O.refreshList(); input.focus(); }
  C.newChat = newChat;

  // ---- rendering ---------------------------------------------------------------------------------
  const ASKED = { once: 'allowed once', session: 'allowed for this session', always: 'always allowed', deny: 'denied',
    timeout: 'no answer (treated as no)', gone: 'Hermes stopped waiting' };
  function msgCard(m, i) {
    const legacy = !m.error && m.role === 'assistant' && /\*Something went wrong: ([^*]+)\*$/.exec(m.content || '');
    if (legacy) m = { ...m, error: legacy[1], content: m.content.slice(0, legacy.index).trim() };
    const who = m.role === 'user' ? 'You' : m.participant ? m.participant : (m.mode === 'agent' ? 'Hermes' : S.name);
    const modelTag = m.model && m.role === 'assistant' && m.mode !== 'agent' && !m.participant ? O.shortModel(m.model) : '';
    const tag = [m.mode === 'search' ? 'search' : '', modelTag, m.label || ''].filter(Boolean).join(' · ');
    const card = el(`<div class="card msg ${m.role}"><div class="who">${esc(who)}${tag ? ' · ' + esc(tag) : ''}</div><div class="body"></div></div>`);
    const body = card.querySelector('.body');
    if (m.search) body.append(searchView(m.search));
    else body.innerHTML = (m.thinking ? `<details class="thinking"><summary>Thinking</summary><div>${esc(m.thinking)}</div></details>` : '') +
      (m.tools?.length ? `<details class="thinking tools"><summary>Hermes used ${m.tools.length} tool step${m.tools.length > 1 ? 's' : ''}</summary><div>${m.tools.map(esc).join('\n')}</div></details>` : '') +
      (m.images?.length ? `<div class="thumbs">${m.images.map((u) => `<img src="${u}" alt="Attached picture">`).join('')}</div>` : '') +
      (m.files?.length ? `<div class="file-chips">${m.files.map((f) => `<span class="pill">📄 ${esc(f.name)}</span>`).join('')}</div>` : '') +
      `<div class="md">${m.role === 'user' ? esc(m.content).replace(/\n/g, '<br>') : md(m.participant ? noRemoteImages(m.content) : m.content)}</div>` +
      (m.asks?.length ? `<details class="thinking tools"><summary>Hermes asked ${m.asks.length === 1 ? 'once' : m.asks.length + ' times'} before running a command</summary><div>${m.asks.map((a) => `${esc(a.command)}\n  → ${esc(ASKED[a.answer] || 'no answer (treated as no)')}`).join('\n')}</div></details>` : '') +
      (m.refused?.length ? m.refused.map((t) => `<div class="refused"><strong>Hermes refused:</strong> ${esc(t)}</div>`).join('') : '') +
      (m.figure ? `<img class="figure" src="${m.figure}${O.keyQ()}" alt="Figure">` : '') +
      (m.picture ? `<img class="figure picture" src="/api/images/${m.picture}.png${O.keyQ()}" alt="${esc(m.prompt || 'Picture')}">` : '') +
      (m.figureError ? `<p class="progress-note">The figure code failed: ${esc(m.figureError)}</p>` : '') +
      (m.runOutputs ? `<div class="section-label">Step outputs</div>${m.runOutputs}` : '') +
      (m.notices?.length ? m.notices.map((t) => `<p class="progress-note">${esc(t)}</p>`).join('') : '') +
      (m.closed ? `<p class="locked-note">This conversation was closed by ${esc(m.participant || 'the participant')}. It can't be reopened; start a new chat to talk again.</p>` : '');
    if (m.error) {
      if (!m.content && !m.search) body.querySelector('.md')?.remove();
      body.append(O.oopsBox(m.error, { retry: i === C.messages.length - 1 && m.retry ? () => retry(m) : null }));
    }
    if (m.role === 'assistant' && (m.content || m.search) && !m.error && !m.picture) {
      const bar = el('<div class="msg-actions"></div>');
      const hear = el('<button class="mini" title="Read it out loud">🔊 Hear it</button>');
      hear.onclick = () => hearIt(m, hear);
      const copy = el('<button class="mini" title="Copy the text">Copy</button>');
      copy.onclick = () => { navigator.clipboard?.writeText(m.search ? m.search.answer : m.content); O.toast('Copied'); };
      bar.append(hear, copy); card.append(bar);
    }
    return card;
  }

  async function hearIt(m, btn) {
    if (btn.dataset.playing) { O.Speech.stop(); return; }
    btn.dataset.playing = '1'; btn.textContent = '■ Stop';
    try { await O.Speech.speak(m.search ? m.search.answer : m.content); }
    catch (e) { O.toast(O.explain(e.message).title); }
    delete btn.dataset.playing; btn.textContent = '🔊 Hear it';
  }

  function searchView(r) {
    const s = r.summary || {}, spec = s.speculation;
    const specClass = !spec ? 'warn' : spec.level === 'settled' ? 'good' : spec.level === 'speculative' ? 'bad' : 'warn';
    const wrap = el(`<div>
      <div class="md">${md(r.answer)}</div>
      <div style="margin-top:12px">
        <span class="pill ${s.flagged ? 'warn' : 'good'}">${s.supported ?? 0} of ${s.cited ?? 0} cited claims passed</span>
        ${s.cited - s.supported ? `<span class="pill warn">${s.cited - s.supported} to check</span>` : ''}
        ${s.uncited ? `<span class="pill warn">${s.uncited} uncited</span>` : ''}
        <span class="pill ${specClass}" title="${esc(spec ? spec.reason : 'No rating given')}">${esc(spec ? spec.level : 'unrated')}</span>
      </div>
      ${spec && spec.reason ? `<p class="progress-note" style="margin:6px 0 0">${esc(spec.reason)}</p>` : ''}
      ${(s.notes || []).map((n) => `<p class="progress-note">${esc(n)}</p>`).join('')}
      ${(r.claims || []).some((c) => (c.flags || []).length) ? `<div class="section-label">Check these</div><ul class="flags">${
        r.claims.filter((c) => (c.flags || []).length).map((c) => `<li><em>${esc(c.text.slice(0, 160))}</em> — ${esc(c.flags.join('; '))}</li>`).join('')}</ul>` : ''}
      <div class="section-label">Sources</div>${O.sourcesHtml(r.passages)}</div>`);
    O.wireSources(wrap);
    return wrap;
  }

  const emptyEl = $('#empty');
  function renderAll() {
    feed.innerHTML = '';
    if (!C.messages.length && !S.locked) { feed.append(emptyEl); return; }
    C.messages.forEach((m, i) => feed.append(m.plan ? planCard(m.plan) : msgCard(m, i)));
    if (lockEl) feed.append(lockEl);
    feed.scrollTop = feed.scrollHeight;
  }
  C.render = renderAll;

  // ---- attachments ------------------------------------------------------------------------------
  const fileIn = $('#file-in');
  $('#attach-btn').onclick = () => fileIn.click();
  fileIn.onchange = () => { addFiles([...fileIn.files]); fileIn.value = ''; };
  feed.addEventListener('dragover', (e) => { e.preventDefault(); });
  feed.addEventListener('drop', (e) => { e.preventDefault(); addFiles([...e.dataTransfer.files]); });
  input.addEventListener('paste', (e) => {
    const files = [...(e.clipboardData?.files || [])];
    if (files.length) { e.preventDefault(); addFiles(files); }
  });

  function shrink(file) {
    return new Promise((resolve, reject) => {
      const img = new Image(), url = URL.createObjectURL(file);
      img.onload = () => {
        const max = 1280, k = Math.min(1, max / Math.max(img.width, img.height));
        const c = document.createElement('canvas'); c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
        c.getContext('2d').drawImage(img, 0, 0, c.width, c.height); URL.revokeObjectURL(url);
        resolve(c.toDataURL('image/jpeg', 0.86));
      };
      img.onerror = () => { URL.revokeObjectURL(url); reject(new Error("That picture couldn't be read.")); };
      img.src = url;
    });
  }
  /** Another view hands Chat a picture (e.g. from the gallery): attach it and open Chat. */
  O.chatAttach = async (blob, name) => {
    C.attachments.push({ kind: 'image', name, url: await shrink(blob) });
    await O.show('chat'); drawAttachments(); input.focus();
  };
  async function addFiles(files) {
    for (const f of files.slice(0, 8)) {
      try {
        if (f.type.startsWith('image/')) C.attachments.push({ kind: 'image', name: f.name, url: await shrink(f) });
        else {
          const fd = new FormData(); fd.append('file', f);
          const r = await O.api('/api/upload', { method: 'POST', body: fd });
          C.attachments.push({ kind: 'file', name: r.name, text: r.text });
          if (r.cut) O.toast(`${r.name} is long: only the first part was attached.`);
        }
      } catch (e) { O.toast(e.message.length < 120 ? e.message : O.explain(e.message).title, 4000); }
    }
    drawAttachments();
  }
  function drawAttachments() {
    const box = $('#attachments');
    box.replaceChildren(...C.attachments.map((a, i) => {
      const chip = el(a.kind === 'image' ? `<span class="att"><img src="${a.url}" alt=""><button aria-label="Remove">✕</button></span>`
        : `<span class="att file">📄 ${esc(a.name)}<button aria-label="Remove">✕</button></span>`);
      chip.querySelector('button').onclick = () => { C.attachments.splice(i, 1); drawAttachments(); };
      return chip;
    }));
    const pics = C.attachments.some((a) => a.kind === 'image');
    const sees = (C.mode === 'chat' && (S.state?.vision || []).includes(C.model)) || (C.mode === 'agent' && S.state?.hermes_vision);
    const why = C.mode === 'search' ? "Search works from text, so it won't see pictures."
      : C.mode === 'agent' ? "Hermes's model can't see pictures (sees_pictures in config.yaml)."
      : `“${esc(C.model)}” can't see pictures; pick a model that can.`;
    if (pics && !sees) box.append(el(`<span class="hint">${why}</span>`));
  }

  // ---- dictation -----------------------------------------------------------------------------------
  const dictate = $('#dictate-btn'), sig = {};
  dictate.onclick = async () => {
    if (dictate.classList.contains('rec')) { sig.stop?.(); return; }
    if (!O.Speech.micOk()) { O.toast(O.Speech.micWhy(), 6000); return; }
    dictate.classList.add('rec'); $('#status-note').textContent = 'Listening… stop talking to finish, or tap the mic.';
    try {
      const r = await O.Speech.hear({ signal: sig, silenceMs: 1400, maxMs: 60000 });
      if (r?.text) { input.value = (input.value ? input.value + ' ' : '') + r.text; autosize(); input.focus(); }
      else O.toast("Didn't catch anything.");
    } catch (e) { O.toast(O.explain(e.message).title + (e.name === 'NotAllowedError' ? ': microphone not allowed' : ''), 4000); }
    dictate.classList.remove('rec'); setBusy(S.busy);
  };

  // ---- sending -----------------------------------------------------------------------------------
  function retry(m) {
    if (S.busy || S.locked) return;
    const i = C.messages.indexOf(m);
    if (i < 1) return;
    const user = C.messages[i - 1];
    C.messages.splice(i - 1, 2); renderAll();
    if (m.mode) setMode(m.mode);
    input.value = m.retry;
    C.attachments = [...(user.images || []).map((url) => ({ kind: 'image', url })), ...(user.files || []).map((f) => ({ kind: 'file', ...f }))];
    send();
  }

  async function send() {
    const text = input.value.trim();
    if ((!text && !C.attachments.length) || S.busy || S.locked) return;
    const who = participantOf(C.model);
    if (who && C.mode === 'chat') {
      if (!text) { O.toast('Write a message to send.'); return; }
      if (C.attachments.length) O.toast('Attachments are not sent to participants; sending text only.');
    }
    input.value = ''; autosize();
    if (!C.messages.length) feed.innerHTML = '';
    const images = C.attachments.filter((a) => a.kind === 'image').map((a) => a.url);
    const files = C.attachments.filter((a) => a.kind === 'file').map((a) => ({ name: a.name, text: a.text }));
    C.attachments = []; drawAttachments();
    const userMsg = { role: 'user', content: text, mode: C.mode, ...(!(who && C.mode === 'chat') && images.length ? { images } : {}), ...(!(who && C.mode === 'chat') && files.length ? { files } : {}) };
    C.messages.push(userMsg); feed.append(msgCard(userMsg, C.messages.length - 1));
    if (who && C.mode === 'chat') return sayTo(who, text);
    const drawWhat = C.mode === 'chat' && S.state?.image_model ? (/^\/draw\s+([\s\S]+)/i.exec(text) || [])[1]?.trim() : '';
    const reply = { role: 'assistant', content: '', thinking: '', mode: C.mode, model: C.mode === 'agent' ? 'hermes' : drawWhat ? O.pictureModel() : C.model, tools: [] };
    const card = msgCard(reply, -1); feed.append(card); feed.scrollTop = feed.scrollHeight;
    const body = card.querySelector('.body');
    const note = el(`<p class="progress-note">${C.mode === 'agent' ? 'Handing it to Hermes…' : 'Loading the model…'}</p>`); body.prepend(note);
    const speak = S.prefs.speak_replies && C.mode !== 'search' && !drawWhat ? O.Speech.queue({ onError: () => {} }) : null;
    let spoken = 0;
    setBusy(true);
    try {
      if (drawWhat) {
        const stop = O.drawTicker(note, 'Drawing (the chat model steps aside meanwhile)');
        try {
          const d = await O.draw(drawWhat, { source: { chat: C.session?.id || '' } });
          Object.assign(reply, { picture: d.id, prompt: d.prompt, label: 'picture', content: `Drew: “${d.prompt}”` });
        } finally { stop(); }
        return;
      }
      const history = C.messages.filter((m) => !m.plan && (m.role === 'user' || m.role === 'assistant') && !m.error)
        .map((m) => ({ role: m.role, content: m.search ? m.search.answer : m.content, images: m.images, files: m.files }));
      await O.postStream('/api/chat', { messages: history, mode: C.mode, model: C.model, thinking: $('#think-pick').value }, (ev) => {
        if (ev.type === 'text') {
          reply.content += ev.text; note.remove(); body.querySelector('.md').innerHTML = md(reply.content);
          if (speak) { const done = reply.content.slice(spoken).match(/^[\s\S]*[.!?](\s|$)/); if (done) { speak.add(done[0]); spoken += done[0].length; } }
        }
        else if (ev.type === 'thinking') { reply.thinking += ev.text; note.textContent = 'Thinking…'; }
        else if (ev.type === 'tool') { reply.tools.push(ev.text); note.textContent = `Hermes: ${ev.text}`; }
        else if (ev.type === 'approval') {
          const ask = { command: ev.card.command, reason: ev.card.reason, answer: '' };
          (reply.asks ||= []).push(ask); note.textContent = 'Hermes is waiting for your answer…';
          body.querySelector('.md').before(O.approvalCard(ev.card, (choice) => { ask.answer = choice; }));
        }
        else if (ev.type === 'refused') (reply.refused ||= []).push(ev.text);
        else if (ev.type === 'progress') note.textContent = ev.text + '…';
        else if (ev.type === 'search') { reply.search = ev.result; reply.content = ev.result.answer; }
        else if (ev.type === 'figure') reply.figure = ev.url;
        else if (ev.type === 'figure_error') reply.figureError = ev.text;
        else if (ev.type === 'error') throw new Error(ev.text);
        feed.scrollTop = feed.scrollHeight;
      });
      if (speak && reply.content.slice(spoken).trim()) speak.add(reply.content.slice(spoken));
    } catch (e) {
      reply.error = e.message; reply.retry = text;
      if (drawWhat) delete reply.content;
      if (O.explain(e.message).kind !== 'locked') O.Settings.checkSoon();
    } finally {
      if (!reply.tools.length) delete reply.tools;
      C.messages.push(reply);
      card.replaceWith(msgCard(reply, C.messages.length - 1)); feed.scrollTop = feed.scrollHeight; setBusy(false);
      saveSession().catch(() => {});
    }
  }

  // ---- external participants (config participants): one message per turn, never OMEGA's history ----
  const participantOf = (model) => (model || '').startsWith('participant:') ? model.slice(12) : '';
  const closedHere = () => C.messages.some((m) => m.closed);
  C.closedHere = closedHere;
  async function sayTo(name, text) {
    const reply = { role: 'assistant', content: '', participant: name, model: 'participant:' + name };
    const card = msgCard(reply, -1); feed.append(card); feed.scrollTop = feed.scrollHeight;
    card.querySelector('.body').prepend(el(`<p class="progress-note">${esc(name)} is answering…</p>`));
    setBusy(true);
    try {
      if (!C.participantConv) C.participantConv = (await O.post(`/api/participants/${encodeURIComponent(name)}/conversations`)).id;
      const r = await O.post(`/api/participants/${encodeURIComponent(name)}/say`, { conversation: C.participantConv, text });
      Object.assign(reply, { content: r.reply, notices: r.notices || [], closed: !!r.closed });
    } catch (e) { reply.error = e.message; reply.retry = text; }
    finally {
      C.messages.push(reply);
      card.replaceWith(msgCard(reply, C.messages.length - 1)); feed.scrollTop = feed.scrollHeight; setBusy(false);
      saveSession().catch(() => {});
    }
  }

  // ---- plans and runs ------------------------------------------------------------------------------
  const STEP_LABEL = { model: 'model', hermes: 'Hermes', figure: 'figure', search: 'search' };
  function planCard(plan) {
    const editable = plan.status === 'awaiting_approval';
    const card = el(`<div class="card plan" data-run="${plan.run_id}">
      <div class="who" style="font-size:12px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--accent)">Plan · ${esc(plan.status.replace('_', ' '))}</div>
      <h2>${esc(plan.title)}</h2><p class="goal">${esc(plan.goal)}</p>
      ${plan.done_when.length ? `<div class="section-label">Done when</div><ul>${plan.done_when.map((d) => `<li>${esc(d)}</li>`).join('')}</ul>` : ''}
      <div class="section-label">Steps</div>
      <ol class="steps">${plan.steps.map((s) => `
        <li class="step status-${s.status}" data-n="${s.n}">
          <div class="row"><span class="n">${s.n}</span><strong>${esc(s.title)}</strong>
            <span class="pill purple">${STEP_LABEL[s.type] || s.type}</span>${s.type !== 'hermes' ? `<span class="pill">${esc(s.model)}</span>` : ''}
            ${s.inputs.length ? `<span class="pill">uses ${s.inputs.join(', ')}</span>` : ''}
            ${!editable ? `<span class="pill ${s.status === 'done' ? 'good' : s.status === 'failed' ? 'bad' : ''}">${s.status}</span>` : '<button class="remove">remove</button>'}</div>
          ${editable ? `<textarea>${esc(s.prompt)}</textarea>` : `<p style="margin:6px 0 0;font-size:14px;color:var(--muted)">${esc(s.prompt)}</p>`}
          ${s.error ? `<p class="progress-note" style="color:var(--error)">${esc(s.error)}</p>` : ''}
        </li>`).join('')}</ol>
      ${editable ? `<div class="actions"><button class="btn accent run">Run it</button><button class="btn ghost discard">Discard</button></div>` : ''}
    </div>`);
    if (editable) {
      card.querySelectorAll('.remove').forEach((b) => b.onclick = () => {
        const n = +b.closest('.step').dataset.n;
        plan.steps = plan.steps.filter((s) => s.n !== n); card.replaceWith(planCard(plan));
      });
      card.querySelector('.discard').onclick = () => { C.messages = C.messages.filter((m) => m.plan !== plan); saveSession(); renderAll(); };
      card.querySelector('.run').onclick = async () => {
        card.querySelectorAll('.step').forEach((li) => { const s = plan.steps.find((x) => x.n === +li.dataset.n); if (s) s.prompt = li.querySelector('textarea').value; });
        try {
          const edited = await O.api(`/api/runs/${plan.run_id}`, { method: 'PUT', body: JSON.stringify({ steps: plan.steps }) });
          const started = await O.post(`/api/runs/${plan.run_id}/approve`);
          Object.assign(plan, edited, started); saveSession();
          card.replaceWith(planCard(plan)); watchRun(plan.run_id);
        } catch (e) { card.querySelector('.oops')?.remove(); card.append(O.oopsBox(e.message)); }
      };
    }
    return card;
  }

  async function makePlan() {
    if (S.busy || S.locked) return;
    const history = C.messages.filter((m) => !m.plan && !m.error).map((m) => ({ role: m.role, content: m.search ? m.search.answer : m.content }));
    if (!history.length) { input.focus(); $('#status-note').textContent = 'Describe the job first, then make a plan.'; return; }
    setBusy(true);
    const note = el('<div class="card"><p class="progress-note">Writing the plan…</p></div>'); feed.append(note); feed.scrollTop = feed.scrollHeight;
    try {
      const plan = await O.post('/api/plan', { messages: history });
      note.remove(); C.messages.push({ role: 'plan', plan }); saveSession(); feed.append(planCard(plan)); feed.scrollTop = feed.scrollHeight;
    } catch (e) {
      note.innerHTML = `<p class="progress-note">Couldn't make a plan.</p>`; note.append(O.oopsBox(e.message, { retry: () => { note.remove(); makePlan(); } }));
    } finally { setBusy(false); }
  }

  let lockEl = null;
  function watchRun(runId) {
    S.locked = runId; setBusy(false); O.Living.set('working');
    lockEl?.remove();
    lockEl = el(`<div class="card lock"><div style="display:flex;align-items:center;gap:10px">
        <strong style="font-family:Fraunces,serif;font-size:20px">Working</strong><span class="pill" id="lock-count">0 of ?</span>
        <div class="spacer"></div><button class="btn ghost" id="cancel-run" style="padding:6px 14px;font-size:14px">Cancel</button></div>
      <div class="bar"><div></div></div><div class="ticker" id="ticker"></div>
      <p class="progress-note" style="margin:8px 0 0">The models are busy while the plan runs. ${esc(S.name)} is unloaded and will be back for the readout.</p></div>`);
    feed.append(lockEl); feed.scrollTop = feed.scrollHeight;
    lockEl.querySelector('#cancel-run').onclick = () => O.post(`/api/runs/${runId}/cancel`)
      .then(() => O.toast('Cancelling after the current step…')).catch((e) => O.toast(O.explain(e.message).title));
    const ticker = lockEl.querySelector('#ticker');
    const asksEl = el('<div class="asks"></div>'); ticker.before(asksEl);
    const es = new EventSource(`/api/runs/${runId}/events${O.keyQ()}`);
    es.onmessage = async (e) => {
      const ev = JSON.parse(e.data);
      if (ev.type === 'log') {
        const line = el(`<div class="line ${/ \| (\d+\/\d+|readout) \| /.test(ev.line) ? 'step' : ''}">${esc(ev.line)}</div>`);
        const atBottom = ticker.scrollTop + ticker.clientHeight >= ticker.scrollHeight - 8;
        ticker.append(line); if (atBottom) ticker.scrollTop = ticker.scrollHeight;
      } else if (ev.type === 'status') {
        lockEl.querySelector('.bar > div').style.width = `${Math.round((ev.done / ev.total) * 100)}%`;
        lockEl.querySelector('#lock-count').textContent = ev.status === 'readout' ? 'readout' : `${ev.done} of ${ev.total}`;
        const m = C.messages.find((x) => x.plan && x.plan.run_id === runId);
        if (m) { m.plan.status = ev.status; ev.steps.forEach((st, i) => { if (m.plan.steps[i]) m.plan.steps[i].status = st; }); }
        const pc = feed.querySelector(`.plan[data-run="${runId}"]`); if (pc && m) pc.replaceWith(planCard(m.plan));
      } else if (ev.type === 'approval') {
        asksEl.append(O.approvalCard(ev.card));
        O.toast('Hermes is asking before it runs a command');
      } else if (ev.type === 'end') { es.close(); await finishRun(runId); }
    };
  }
  C.watchRun = watchRun;

  async function finishRun(runId) {
    S.locked = null; O.Living.set(C.mode === 'search' ? 'search' : 'chat');
    lockEl?.remove(); lockEl = null; setBusy(false);
    const run = await O.api(`/api/runs/${runId}`);
    const m = C.messages.find((x) => x.plan && x.plan.run_id === runId);
    if (m) m.plan = { ...run, steps: run.steps.map(({ text, figure, ...s }) => s) };
    const base = `/api/runs/${runId}/files/out/`;
    const outputs = run.steps.map((s) => `<details style="margin:6px 0"><summary><strong>${s.n}. ${esc(s.title)}</strong> · ${s.status}</summary>
      <div class="md" style="padding:8px 0 0">${md(s.text || '(no output)', base)}</div></details>`).join('');
    C.messages.push({ role: 'assistant', content: run.readout_text || 'The run ended without a readout.', runOutputs: outputs, label: `Readout · ${run.title}` });
    saveSession(); renderAll();
  }

  function setBusy(b) {
    S.busy = b;
    const locked = !!S.locked, closed = participantOf(C.model) && closedHere();
    sendBtn.disabled = b || locked || closed; planBtn.disabled = b || locked || !!participantOf(C.model); input.disabled = locked || closed;
    input.placeholder = closed ? 'This conversation was closed. Start a new chat to talk again.' : locked ? 'Locked while the plan runs…' : C.mode === 'search' ? 'Ask a question to answer from sources…'
      : C.mode === 'agent' ? 'Give Hermes a job: it can use tools, files and a shell…'
      : S.state?.image_model ? 'Ask, think out loud, describe a job, or /draw a picture…' : 'Ask, think out loud, or describe a job…';
    $('#status-note').innerHTML = locked ? '<span class="locked-note">Locked: a plan is running</span>' : b ? 'Working…' : 'Enter to send · Shift+Enter for a new line';
  }
  C.setBusy = setBusy;

  // ---- runs drawer ----------------------------------------------------------------------------------
  async function openRuns() {
    $('#drawer').classList.add('open');
    const list = $('#run-list'); list.innerHTML = '<p class="progress-note">Loading…</p>';
    try {
      const runs = await O.api('/api/runs');
      list.innerHTML = runs.length ? '' : '<p class="progress-note">No runs yet. In Chat, describe a job and press Make a plan.</p>';
      runs.forEach((r) => {
        const b = el(`<button class="run-item"><strong>${esc(r.title)}</strong><small>${esc(r.status)} · ${new Date(r.created * 1000).toLocaleString()}</small></button>`);
        b.onclick = async () => {
          const run = await O.api(`/api/runs/${r.run_id}`);
          $('#drawer').classList.remove('open');
          await O.show('chat');
          const base = `/api/runs/${r.run_id}/files/out/`;
          feed.querySelector('#empty')?.remove();
          feed.append(el(`<div class="card msg assistant"><div class="who">Run · ${esc(run.status)}</div><h3>${esc(run.title)}</h3>
            <div class="md">${md(run.readout_text || '(no readout yet)')}</div><div class="section-label">Step outputs</div>
            ${run.steps.map((s) => `<details style="margin:6px 0"><summary><strong>${s.n}. ${esc(s.title)}</strong> · ${s.status}</summary><div class="md">${md(s.text || '(no output)', base)}</div></details>`).join('')}</div>`));
          feed.scrollTop = feed.scrollHeight;
        };
        list.append(b);
      });
    } catch (e) { list.innerHTML = ''; list.append(O.oopsBox(e.message)); }
  }
  $('#runs-btn').onclick = () => { O.closeSide(); openRuns(); };
  $('#drawer-close').onclick = () => $('#drawer').classList.remove('open');

  // ---- input and pickers -----------------------------------------------------------------------------
  function autosize() { input.style.height = 'auto'; input.style.height = Math.min(200, input.scrollHeight) + 'px'; }
  input.addEventListener('input', autosize);
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } });
  sendBtn.onclick = send; planBtn.onclick = makePlan;
  function syncPickers() {
    const isPart = !!participantOf(C.model);
    $('#model-pick').disabled = C.mode === 'agent';
    $('#think-pick').disabled = C.mode !== 'chat' || isPart;
    $('#attach-btn').disabled = C.mode === 'chat' && isPart;
  }
  O.syncModeSeg = () => {
    const v = O.view || 'chat';
    ['chat', 'search'].forEach((k) => $(`#mode-${k}`)?.classList.toggle('on', v === 'chat' && C.mode === k));
    $('#mode-learn')?.classList.toggle('on', v === 'learn');
    $('#mode-train')?.classList.toggle('on', v === 'train');
  };
  function setMode(m) {
    if (m !== 'chat' && m !== 'search') m = 'chat';
    if (m !== 'chat' && participantOf(C.model)) {
      if (C.messages.length) newChat();
      if (S.state?.chat_model) { C.model = S.state.chat_model; $('#model-pick').value = C.model; }
    }
    C.mode = m;
    O.syncModeSeg();
    syncPickers();
    if (!S.locked && O.view === 'chat') O.Living.set(m === 'search' ? 'search' : 'chat');
    drawAttachments(); setBusy(S.busy);
  }
  ['chat', 'search'].forEach((k) => {
    $(`#mode-${k}`).onclick = async () => {
      if (O.view !== 'chat') { O.views[O.view]?.close?.(); await O.show('chat'); }
      setMode(k);
    };
  });
  $('#mode-learn').onclick = () => { if (O.view !== 'learn') { O.views[O.view]?.close?.(); O.show('learn'); } };
  $('#mode-train').onclick = () => { if (O.view !== 'train') { O.views[O.view]?.close?.(); O.show('train'); } };
  $('#model-pick').onchange = (e) => {
    const was = participantOf(C.model), now = participantOf(e.target.value);
    if (C.messages.length && was !== now) newChat();  // a participant conversation never mixes with a model chat
    C.model = e.target.value; syncPickers(); drawAttachments(); setBusy(S.busy);
  };
  $('#think-pick').onchange = (e) => O.api('/api/prefs', { method: 'PUT', body: JSON.stringify({ chat_thinking: e.target.value }) }).catch(() => {});

  C.setup = (st) => {
    const pick = $('#model-pick');
    pick.replaceChildren(...Object.entries(st.models).map(([name, desc]) =>
      el(`<option value="${esc(name)}" title="${esc(desc)}">${esc(O.shortModel(name))}${(st.vision || []).includes(name) ? ' · sees pictures' : ''}</option>`)));
    const parts = Object.entries(st.participants || {});
    if (parts.length) {
      const g = el('<optgroup label="Participants"></optgroup>');
      parts.forEach(([name, desc]) => g.append(el(`<option value="participant:${esc(name)}" title="${esc(desc)}">${esc(name)}</option>`)));
      pick.append(g);
    }
    const known = (m) => m && (st.models[m] || (participantOf(m) && (st.participants || {})[participantOf(m)]));
    C.model = known(C.model) ? C.model : st.chat_model;
    pick.value = C.model;
    $('#think-pick').value = S.prefs.chat_thinking || 'on';
    $('#mode-train').hidden = st.training === false;
    const train = document.querySelector('.nav-item[data-view="train"]');
    if (train) train.hidden = st.training === false;  // training: false in config.yaml
    O.syncModeSeg(); syncPickers(); setBusy(S.busy);
  };

  async function migrateLocal() {
    const old = JSON.parse(localStorage.getItem('omega.messages') || '[]');
    if (!old.length) return;
    C.messages = old; await saveSession().catch(() => {}); localStorage.removeItem('omega.messages');
  }

  O.register('chat', {
    title: 'Chat', listTitle: 'Chats', newLabel: '＋ New chat', emptyList: 'No chats yet.',
    onNew: newChat,
    async open(arg) {
      if (arg === 'new') return newChat();
      if (!C.loaded) {
        C.loaded = true;
        await migrateLocal();
        const last = localStorage.getItem('omega.session');
        if (last && !C.session) await openSession(last); else renderAll();
      }
      setMode(C.mode);
    },
    async list() {
      const all = await O.api('/api/sessions');
      return all.map((s) => ({ title: s.title || 'Chat', sub: `${O.ago(s.updated)} · ${s.count} message${s.count === 1 ? '' : 's'}`,
        active: C.session?.id === s.id, open: () => openSession(s.id),
        remove: async () => { if (!confirm(`Delete the chat “${s.title}”?`)) return; await O.api(`/api/sessions/${s.id}`, { method: 'DELETE' }); if (C.session?.id === s.id) newChat(); else O.refreshList(); } }));
    },
  });
})();
