/* OMEGA front end: chat, search, plans, the locked run view. No framework, no build step. */
(() => {
  const $ = (s) => document.querySelector(s);
  const feed = $('#feed'), input = $('#input'), sendBtn = $('#send'), planBtn = $('#plan-btn');
  const S = {
    messages: JSON.parse(localStorage.getItem('omega.messages') || '[]'),
    mode: 'chat', busy: false, locked: null, name: 'OMEGA',
    key: localStorage.getItem('omega.key') || '',
  };

  // ---- helpers ------------------------------------------------------------------------------
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const keyQ = () => (S.key ? `?key=${encodeURIComponent(S.key)}` : '');
  const headers = () => ({ 'Content-Type': 'application/json', ...(S.key ? { 'X-Omega-Key': S.key } : {}) });
  async function api(path, opts = {}) {
    const r = await fetch(path, { ...opts, headers: headers() });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`);
    return r.json();
  }
  function save() { localStorage.setItem('omega.messages', JSON.stringify(S.messages.slice(-80))); }
  function scrollDown() { feed.scrollTop = feed.scrollHeight; }
  function el(html) { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; }

  /** Small, safe Markdown: escape first, then add formatting. imgBase rewrites relative images. */
  function md(src, imgBase = '') {
    const blocks = [];
    let text = String(src || '').replace(/```(\w*)\n([\s\S]*?)```/g, (_, lang, code) => {
      const pre = `<pre><code>${esc(code.replace(/\n$/, ''))}</code></pre>`;
      blocks.push(lang === 'figure' ? `<details class="thinking"><summary>Figure code</summary>${pre}</details>` : pre);
      return `\u0000${blocks.length - 1}\u0000`;
    });
    text = esc(text);
    const inline = (s) => s
      .replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (_, alt, u) => /^(https?:|\/)/.test(u) || !imgBase ? `<img alt="${alt}" src="${u}">` : `<img alt="${alt}" src="${imgBase}${u}${keyQ()}">`)
      .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
      .replace(/`([^`]+)`/g, '<code>$1</code>')
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*\w])\*([^*\s][^*]*?)\*(?!\w)/g, '$1<em>$2</em>')
      .replace(/\[(S\d+(?:\s*[,;]\s*S?\d+)*)\]/g, (_, ids) => ids.split(/[,;]/).map((i) => `<span class="cite" data-s="S${i.replace(/\D/g, '')}">S${i.replace(/\D/g, '')}</span>`).join(''))
      .replace(/\[no source\]/gi, '<span class="cite nosrc" title="The model\'s own reasoning, not from a source">reasoning</span>');
    const out = []; let list = null;
    for (const raw of text.split('\n')) {
      const line = raw.trimEnd();
      const h = line.match(/^(#{1,3})\s+(.*)/), li = line.match(/^\s*(?:[-*•]|(\d+)[.)])\s+(.*)/);
      if (li) {
        const kind = li[1] ? 'ol' : 'ul';
        if (!list || list !== kind) { if (list) out.push(`</${list}>`); out.push(`<${kind}>`); list = kind; }
        out.push(`<li>${inline(li[2])}</li>`); continue;
      }
      if (list) { out.push(`</${list}>`); list = null; }
      if (h) out.push(`<h${h[1].length + 1}>${inline(h[2])}</h${h[1].length + 1}>`);
      else if (/^\u0000\d+\u0000$/.test(line)) out.push(line);
      else if (line.trim()) out.push(`<p>${inline(line)}</p>`);
    }
    if (list) out.push(`</${list}>`);
    return out.join('\n').replace(/\u0000(\d+)\u0000/g, (_, i) => blocks[+i]);
  }

  // ---- friendly errors -------------------------------------------------------------------------
  /** Turns a raw error into words a person can act on, plus what to do next. */
  function explain(raw) {
    const m = String(raw || '');
    if (/access key/i.test(m)) return { kind: 'key', title: `${S.name} needs its access key`,
      text: "This browser doesn't have the key yet, or it has changed. Add it in Settings, then try again." };
    if (/failed to fetch|networkerror|load failed|network request failed/i.test(m)) return { kind: 'offline', title: `Can't reach ${S.name}`,
      text: "The OMEGA server isn't answering. Check that it's running on the node and that this device is on the same network." };
    if (/crashed earlier|stays down until/i.test(m)) return { kind: 'crashed', title: 'The model is switched off after a crash',
      text: 'For safety, a model that crashed stays off until a person allows it again. The system check shows it, with a button to allow it.' };
    if (/memavailable|not enough memory|memory guard/i.test(m)) return { kind: 'memory', title: 'Not enough free memory to load the model',
      text: 'Something else on the node is using the memory. The system check shows how much is free.' };
    if (/locked|is in progress/i.test(m)) return { kind: 'locked', warn: true, title: 'A plan is running',
      text: 'The chat is locked until the plan finishes. You can follow it above, or cancel it.' };
    if (/HTTP 50[234]|unreachable|not answering|connection refused|connection attempts failed|connecterror|readerror|readtimeout/i.test(m)) return { kind: 'down',
      title: "A part of OMEGA isn't answering", text: 'Run the system check to see which part, and how to bring it back.' };
    return { kind: 'other', title: 'Something went wrong', text: 'The system check can tell you whether every part is working.' };
  }

  /** The error box: what happened, what to do, and a button that does it. */
  function oopsBox(raw, { retry } = {}) {
    const x = explain(raw);
    const box = el(`<div class="oops ${x.warn ? 'warn' : ''}" role="alert"><strong>${esc(x.title)}</strong><p>${esc(x.text)}</p>
      <div class="actions"></div><details><summary>Details</summary>${esc(raw)}</details></div>`);
    const acts = box.querySelector('.actions');
    const add = (label, fn, cls = 'ghost') => { const b = el(`<button class="btn ${cls}">${label}</button>`); b.onclick = fn; acts.append(b); };
    if (x.kind === 'key') add('Open settings', () => Settings.open('key'), 'accent');
    else if (x.kind !== 'locked') add('Check the system', () => Settings.open('check'), 'accent');
    if (retry && x.kind !== 'locked') add('Try again', retry);
    return box;
  }

  function toast(text, ms = 2600) {
    const t = $('#toast'); t.textContent = text; t.classList.add('show');
    clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove('show'), ms);
  }

  // ---- living background (Pŷr's, with a working mood that flickers like a fire) -------------------
  const Living = (() => {
    const c = $('#living'), ctx = c.getContext('2d');
    const moods = {
      chat: { light: ['#FFC9A8', '#FFE7A3', '#F9B8D0', '#CDBDF7'], dark: ['#C86A45', '#C99A2E', '#B04E78', '#765CC9'] },
      search: { light: ['#B8DCF8', '#BDEBD3', '#CDBDF7', '#FFE7A3'], dark: ['#3E7FB8', '#3C9A78', '#765CC9', '#C99A2E'] },
      working: { light: ['#FFC9A8', '#FFE7A3', '#F9B8D0', '#FFC9A8'], dark: ['#C86A45', '#C99A2E', '#B04E78', '#C86A45'] },
    };
    const paths = [[1, 2, 0, 1.3], [2, 1, 2.1, 0.4], [3, 2, 4.2, 2.7], [1, 3, 5.3, 3.9]];
    const LOOP = 90000, FAST = 7000, TAU = Math.PI * 2, SCALE = 0.25;
    const reduce = matchMedia('(prefers-reduced-motion: reduce)');
    let mood = 'chat', heat = 0, target = 0, last = 0;
    const cur = [[0, 0, 0], [0, 0, 0], [0, 0, 0], [0, 0, 0]];
    const hex = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
    const fit = () => { c.width = Math.max(1, innerWidth * SCALE | 0); c.height = Math.max(1, innerHeight * SCALE | 0); };
    function draw(ms) {
      const dark = document.documentElement.classList.contains('dark');
      const want = (dark ? moods[mood].dark : moods[mood].light).map(hex);
      cur.forEach((col, i) => col.forEach((v, j) => { cur[i][j] = v ? v + (want[i][j] - v) * 0.04 : want[i][j]; }));
      heat += (target - heat) * 0.03;
      const w = c.width, h = c.height, long = Math.max(w, h), strength = dark ? 0.42 : 0.62;
      const t = (ms % LOOP) / LOOP, f = (ms % FAST) / FAST;
      ctx.fillStyle = dark ? '#14100E' : '#FFFBF5'; ctx.fillRect(0, 0, w, h);
      paths.forEach((p, i) => {
        const x = w * (0.5 + 0.42 * Math.sin(TAU * p[0] * t + p[2]) + heat * 0.07 * Math.sin(TAU * (i + 1) * f + p[3]));
        const y = h * (0.5 + 0.44 * Math.cos(TAU * p[1] * t + p[3]) + heat * 0.06 * Math.cos(TAU * (i + 2) * f + p[2]));
        const r = long * (0.42 + 0.05 * Math.sin(TAU * (p[0] + p[1]) * t + p[2]) + heat * 0.04 * Math.sin(TAU * f * 2 + i));
        const [R, G, B] = cur[i].map(Math.round);
        const g = ctx.createRadialGradient(x, y, 0, x, y, r);
        g.addColorStop(0, `rgba(${R},${G},${B},${strength})`); g.addColorStop(0.5, `rgba(${R},${G},${B},${strength * 0.45})`);
        g.addColorStop(1, `rgba(${R},${G},${B},0)`);
        ctx.fillStyle = g; ctx.beginPath(); ctx.arc(x, y, r, 0, TAU); ctx.fill();
      });
    }
    const t0 = performance.now() - 11700;
    function frame(now) {
      if (now - last >= (target ? 33 : 66)) { last = now; draw(reduce.matches ? 11700 : now - t0); }
      requestAnimationFrame(frame);
    }
    fit(); addEventListener('resize', fit); requestAnimationFrame(frame);
    return { set(m) { mood = m; target = m === 'working' ? 1 : 0; } };
  })();

  // ---- theme -------------------------------------------------------------------------------------
  function applyTheme(t) {
    const dark = t === 'dark' || (t !== 'light' && matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.classList.toggle('dark', dark);
    document.querySelector('meta[name=theme-color]').content = dark ? '#14100E' : '#FFFBF5';
  }
  function setTheme(t) {
    if (t === 'auto') localStorage.removeItem('omega.theme'); else localStorage.setItem('omega.theme', t);
    applyTheme(t);
    document.querySelectorAll('#theme-seg button').forEach((b) => b.setAttribute('aria-checked', String(b.dataset.theme === t)));
  }
  setTheme(localStorage.getItem('omega.theme') || 'auto');
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => applyTheme(localStorage.getItem('omega.theme')));
  $('#theme-btn').onclick = () => setTheme(document.documentElement.classList.contains('dark') ? 'light' : 'dark');
  document.querySelectorAll('#theme-seg button').forEach((b) => { b.onclick = () => setTheme(b.dataset.theme); });

  // ---- rendering messages ------------------------------------------------------------------------
  function msgCard(m) {
    const legacy = !m.error && m.role === 'assistant' && /\*Something went wrong: ([^*]+)\*$/.exec(m.content || '');
    if (legacy) m = { ...m, error: legacy[1], content: m.content.slice(0, legacy.index).trim() };
    const who = m.role === 'user' ? 'You' : S.name;
    const card = el(`<div class="card msg ${m.role}"><div class="who">${esc(who)}${m.mode === 'search' ? ' · search' : ''}${m.label ? ' · ' + esc(m.label) : ''}</div><div class="body"></div></div>`);
    const body = card.querySelector('.body');
    if (m.search) body.append(searchView(m.search));
    else body.innerHTML = (m.thinking ? `<details class="thinking"><summary>Thinking</summary><div>${esc(m.thinking)}</div></details>` : '') +
      `<div class="md">${m.role === 'user' ? esc(m.content).replace(/\n/g, '<br>') : md(m.content)}</div>` +
      (m.figure ? `<img class="figure" src="${m.figure}${keyQ()}" alt="Figure">` : '') +
      (m.figureError ? `<p class="progress-note">The figure code failed: ${esc(m.figureError)}</p>` : '') +
      (m.runOutputs ? `<div class="section-label">Step outputs</div>${m.runOutputs}` : '');
    if (m.error) {
      if (!m.content && !m.search) body.querySelector('.md')?.remove();
      body.append(oopsBox(m.error, { retry: m === S.messages[S.messages.length - 1] && m.retry ? () => retry(m) : null }));
    }
    return card;
  }

  function searchView(r) {
    const s = r.summary || {};
    const wrap = el('<div></div>');
    const spec = s.speculation;
    const specClass = !spec ? 'warn' : spec.level === 'settled' ? 'good' : spec.level === 'speculative' ? 'bad' : 'warn';
    wrap.innerHTML = `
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
      <div class="section-label">Sources</div>
      <div class="sources">${(r.passages || []).map((p) => `
        <div class="source" data-s="${p.id}">
          <div class="head"><span class="sid">${p.id}</span><span class="title">${esc(p.title)}</span>
            <span class="pill purple">${esc(p.tier || p.kind)}</span>${(p.flags || []).map((f) => `<span class="pill warn">${esc(f)}</span>`).join('')}</div>
          <div class="detail">${esc(p.source_name)} · ${esc(p.detail)} · <a href="${esc(p.url)}" target="_blank" rel="noopener">open</a> · <a href="#" class="toggle">show passage</a></div>
          <div class="text">${esc(p.text)}</div>
        </div>`).join('')}</div>`;
    wrap.addEventListener('click', (e) => {
      const cite = e.target.closest('.cite[data-s]');
      if (cite) {
        const src = wrap.querySelector(`.source[data-s="${cite.dataset.s}"]`);
        if (src) { src.classList.add('open', 'flash'); src.scrollIntoView({ behavior: 'smooth', block: 'center' }); setTimeout(() => src.classList.remove('flash'), 1600); }
      }
      if (e.target.classList.contains('toggle')) { e.preventDefault(); e.target.closest('.source').classList.toggle('open'); }
    });
    return wrap;
  }

  function renderAll() {
    feed.innerHTML = '';
    if (!S.messages.length && !S.locked) { feed.append(emptyEl); return; }
    S.messages.forEach((m) => feed.append(m.plan ? planCard(m.plan) : msgCard(m)));
    scrollDown();
  }
  const emptyEl = $('#empty');

  // ---- chat and search ---------------------------------------------------------------------------
  async function postStream(path, body, on) {
    const r = await fetch(path, { method: 'POST', headers: headers(), body: JSON.stringify(body) });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`);
    const reader = r.body.getReader(), dec = new TextDecoder();
    let buf = '';
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf('\n\n')) >= 0) {
        const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
        const data = chunk.split('\n').filter((l) => l.startsWith('data:')).map((l) => l.slice(5).trim()).join('');
        if (data) on(JSON.parse(data));
      }
    }
  }

  /** Takes the failed reply and its question off the chat and asks again. */
  function retry(m) {
    if (S.busy || S.locked) return;
    const i = S.messages.indexOf(m);
    if (i < 0) return;
    S.messages.splice(i - 1, 2); save(); renderAll();
    if (m.mode) setMode(m.mode);
    input.value = m.retry; send();
  }

  async function send() {
    const text = input.value.trim();
    if (!text || S.busy || S.locked) return;
    input.value = ''; autosize();
    if (!S.messages.length) feed.innerHTML = '';
    const userMsg = { role: 'user', content: text, mode: S.mode };
    S.messages.push(userMsg); feed.append(msgCard(userMsg));
    const reply = { role: 'assistant', content: '', thinking: '', mode: S.mode };
    const card = msgCard(reply); feed.append(card); scrollDown();
    const body = card.querySelector('.body');
    const note = el('<p class="progress-note">Loading the model…</p>'); body.prepend(note);
    setBusy(true);
    try {
      const history = S.messages.filter((m) => !m.plan && (m.role === 'user' || m.role === 'assistant'))
        .map((m) => ({ role: m.role, content: m.search ? m.search.answer : m.content }));
      await postStream('/api/chat', { messages: history, mode: S.mode }, (ev) => {
        if (ev.type === 'text') { reply.content += ev.text; note.remove(); body.querySelector('.md').innerHTML = md(reply.content); }
        else if (ev.type === 'thinking') { reply.thinking += ev.text; note.textContent = 'Thinking…'; }
        else if (ev.type === 'progress') note.textContent = ev.text + '…';
        else if (ev.type === 'search') { reply.search = ev.result; reply.content = ev.result.answer; }
        else if (ev.type === 'figure') reply.figure = ev.url;
        else if (ev.type === 'figure_error') reply.figureError = ev.text;
        else if (ev.type === 'error') throw new Error(ev.text);
        scrollDown();
      });
    } catch (e) {
      reply.error = e.message; reply.retry = text;
      if (explain(e.message).kind !== 'locked') checkSoon();
    } finally {
      S.messages.push(reply); save();
      card.replaceWith(msgCard(reply)); scrollDown(); setBusy(false);
    }
  }

  // ---- plans and runs ----------------------------------------------------------------------------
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
      card.querySelector('.discard').onclick = () => { S.messages = S.messages.filter((m) => m.plan !== plan); save(); renderAll(); };
      card.querySelector('.run').onclick = async () => {
        card.querySelectorAll('.step').forEach((li) => {
          const s = plan.steps.find((x) => x.n === +li.dataset.n); if (s) s.prompt = li.querySelector('textarea').value;
        });
        try {
          const edited = await api(`/api/runs/${plan.run_id}`, { method: 'PUT', body: JSON.stringify({ steps: plan.steps }) });
          const started = await api(`/api/runs/${plan.run_id}/approve`, { method: 'POST' });
          Object.assign(plan, edited, started); save();
          card.replaceWith(planCard(plan)); watchRun(plan.run_id);
        } catch (e) {
          card.querySelector('.oops')?.remove(); card.append(oopsBox(e.message));
        }
      };
    }
    return card;
  }

  async function makePlan() {
    if (S.busy || S.locked) return;
    const history = S.messages.filter((m) => !m.plan).map((m) => ({ role: m.role, content: m.search ? m.search.answer : m.content }));
    if (!history.length) { input.focus(); $('#status-note').textContent = 'Describe the job first, then make a plan.'; return; }
    setBusy(true);
    const note = el('<div class="card"><p class="progress-note">Writing the plan…</p></div>'); feed.append(note); scrollDown();
    try {
      const plan = await api('/api/plan', { method: 'POST', body: JSON.stringify({ messages: history }) });
      note.remove(); S.messages.push({ role: 'plan', plan }); save(); feed.append(planCard(plan)); scrollDown();
    } catch (e) {
      note.innerHTML = `<p class="progress-note">Couldn't make a plan.</p>`; note.append(oopsBox(e.message, { retry: () => { note.remove(); makePlan(); } }));
    }
    finally { setBusy(false); }
  }

  let lockEl = null;
  function watchRun(runId) {
    S.locked = runId; setBusy(false); Living.set('working');
    lockEl?.remove();
    lockEl = el(`<div class="card lock"><div style="display:flex;align-items:center;gap:10px">
        <strong style="font-family:Fraunces,serif;font-size:20px">Working</strong><span class="pill" id="lock-count">0 of ?</span>
        <div class="spacer"></div><button class="btn ghost" id="cancel-run" style="padding:6px 14px;font-size:14px">Cancel</button></div>
      <div class="bar"><div></div></div><div class="ticker" id="ticker"></div>
      <p class="progress-note" style="margin:8px 0 0">The chat is locked while the plan runs. ${esc(S.name)} is unloaded and will be back for the readout.</p></div>`);
    feed.append(lockEl); scrollDown();
    lockEl.querySelector('#cancel-run').onclick = () => api(`/api/runs/${runId}/cancel`, { method: 'POST' })
      .then(() => toast('Cancelling after the current step…')).catch((e) => toast(explain(e.message).title));
    const ticker = lockEl.querySelector('#ticker');
    const es = new EventSource(`/api/runs/${runId}/events${keyQ()}`);
    es.onmessage = async (e) => {
      const ev = JSON.parse(e.data);
      if (ev.type === 'log') {
        const line = el(`<div class="line ${/ \| (\d+\/\d+|readout) \| /.test(ev.line) ? 'step' : ''}">${esc(ev.line)}</div>`);
        const atBottom = ticker.scrollTop + ticker.clientHeight >= ticker.scrollHeight - 8;
        ticker.append(line); if (atBottom) ticker.scrollTop = ticker.scrollHeight;
      } else if (ev.type === 'status') {
        lockEl.querySelector('.bar > div').style.width = `${Math.round((ev.done / ev.total) * 100)}%`;
        lockEl.querySelector('#lock-count').textContent = ev.status === 'readout' ? 'readout' : `${ev.done} of ${ev.total}`;
        const m = S.messages.find((x) => x.plan && x.plan.run_id === runId);
        if (m) { m.plan.status = ev.status; ev.steps.forEach((st, i) => { if (m.plan.steps[i]) m.plan.steps[i].status = st; }); }
        const pc = feed.querySelector(`.plan[data-run="${runId}"]`); if (pc && m) pc.replaceWith(planCard(m.plan));
      } else if (ev.type === 'end') {
        es.close(); await finishRun(runId);
      }
    };
    es.onerror = () => { /* the browser retries on its own */ };
  }

  async function finishRun(runId) {
    S.locked = null; Living.set(S.mode === 'search' ? 'search' : 'chat');
    lockEl?.remove(); lockEl = null; setBusy(false);
    const run = await api(`/api/runs/${runId}`);
    const m = S.messages.find((x) => x.plan && x.plan.run_id === runId);
    if (m) m.plan = { ...run, steps: run.steps.map(({ text, figure, ...s }) => s) };
    const base = `/api/runs/${runId}/files/out/`;
    const outputs = run.steps.map((s) => `<details style="margin:6px 0"><summary><strong>${s.n}. ${esc(s.title)}</strong> · ${s.status}</summary>
      <div class="md" style="padding:8px 0 0">${md(s.text || '(no output)', base)}</div></details>`).join('');
    const msg = { role: 'assistant', content: run.readout_text || 'The run ended without a readout.', runOutputs: outputs, label: `Readout · ${run.title}` };
    S.messages.push(msg); save(); renderAll();
  }

  function setBusy(b) {
    S.busy = b;
    const locked = !!S.locked;
    sendBtn.disabled = b || locked; planBtn.disabled = b || locked; input.disabled = locked;
    input.placeholder = locked ? 'Locked while the plan runs…' : S.mode === 'search' ? 'Ask a question to answer from sources…' : 'Ask, think out loud, or describe a job…';
    $('#status-note').innerHTML = locked ? '<span class="locked-note">Locked: a plan is running</span>' : b ? 'Working…' : 'Enter to send · Shift+Enter for a new line';
  }

  // ---- drawer: past runs ----------------------------------------------------------------------------
  async function openDrawer() {
    $('#drawer').classList.add('open');
    const list = $('#run-list'); list.innerHTML = '<p class="progress-note">Loading…</p>';
    try {
      const runs = await api('/api/runs');
      list.innerHTML = runs.length ? '' : '<p class="progress-note">No runs yet.</p>';
      runs.forEach((r) => {
        const b = el(`<button class="run-item"><strong>${esc(r.title)}</strong><small>${esc(r.status)} · ${new Date(r.created * 1000).toLocaleString()}</small></button>`);
        b.onclick = async () => {
          const run = await api(`/api/runs/${r.run_id}`);
          $('#drawer').classList.remove('open');
          const base = `/api/runs/${r.run_id}/files/out/`;
          feed.append(el(`<div class="card msg assistant"><div class="who">Run · ${esc(run.status)}</div><h3>${esc(run.title)}</h3>
            <div class="md">${md(run.readout_text || '(no readout yet)')}</div><div class="section-label">Step outputs</div>
            ${run.steps.map((s) => `<details style="margin:6px 0"><summary><strong>${s.n}. ${esc(s.title)}</strong> · ${s.status}</summary><div class="md">${md(s.text || '(no output)', base)}</div></details>`).join('')}</div>`));
          scrollDown();
        };
        list.append(b);
      });
    } catch (e) { list.innerHTML = `<p class="progress-note">${esc(e.message)}</p>`; }
  }
  $('#runs-btn').onclick = openDrawer;
  $('#drawer-close').onclick = () => $('#drawer').classList.remove('open');
  function newChat() { S.messages = []; save(); renderAll(); toast('New chat started'); }
  $('#new-chat').onclick = () => { $('#drawer').classList.remove('open'); newChat(); };

  // ---- input ----------------------------------------------------------------------------------------
  function autosize() { input.style.height = 'auto'; input.style.height = Math.min(200, input.scrollHeight) + 'px'; }
  input.addEventListener('input', autosize);
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); } });
  sendBtn.onclick = send; planBtn.onclick = makePlan;
  function setMode(m) {
    S.mode = m; $('#mode-chat').classList.toggle('on', m === 'chat'); $('#mode-search').classList.toggle('on', m === 'search');
    if (!S.locked) Living.set(m); setBusy(S.busy);
  }
  $('#mode-chat').onclick = () => setMode('chat'); $('#mode-search').onclick = () => setMode('search');

  function noteWithButton(text, label, fn) {
    const n = $('#status-note'); n.innerHTML = `${esc(text)} `;
    const b = el(`<button class="status-btn">${esc(label)}</button>`); b.onclick = fn; n.append(b);
  }

  async function boot() {
    let ping;
    try { ping = await (await fetch('/api/ping', { headers: headers() })).json(); }
    catch { renderAll(); setBusy(false); noteWithButton("Can't reach OMEGA.", 'Check the system', () => Settings.open('check')); setDot('bad'); return; }
    if (!ping.key_ok) {
      renderAll(); setBusy(false); setDot('warn');
      noteWithButton(S.key ? "The saved access key doesn't fit." : 'OMEGA needs its access key.', 'Add the key', () => Settings.open('key'));
      if (!boot.asked) { boot.asked = true; Settings.open('key'); }
      return;
    }
    try {
      const st = await api('/api/state');
      S.name = st.assistant_name; $('#who').textContent = `with ${st.assistant_name}`;
      $('#about').textContent = `${st.assistant_name} · chat model “${st.chat_model}” · ${Object.keys(st.models).length} models`;
      renderAll(); setBusy(false);
      if (st.active_run) watchRun(st.active_run);
      Settings.check({ quiet: true });
    } catch (e) {
      renderAll(); setBusy(false);
      noteWithButton(explain(e.message).title + '.', 'Check the system', () => Settings.open('check'));
    }
  }

  // ---- settings and the system check ----------------------------------------------------------------
  function setDot(state) { const d = $('#health-dot'); d.className = `dot ${state || ''}`; }
  let checkTimer = null;
  function checkSoon() { clearTimeout(checkTimer); checkTimer = setTimeout(() => Settings.check({ quiet: true }), 400); }

  const Settings = (() => {
    const panel = $('#settings'), scrim = $('#scrim'), keyIn = $('#key'), keyStatus = $('#key-status'), parts = $('#parts');
    let lastFocus = null, checking = false;
    const GiB = (mib) => `${(mib / 1024).toFixed(1)} GiB`;

    function open(focus) {
      lastFocus = document.activeElement;
      panel.hidden = false; scrim.classList.add('open');
      keyIn.value = S.key;
      const target = focus === 'key' ? $('#set-connection') : focus === 'check' ? parts.closest('.set-group') : null;
      if (target) { target.classList.remove('attention'); void target.offsetWidth; target.classList.add('attention'); target.scrollIntoView({ block: 'nearest' }); }
      (focus === 'key' ? keyIn : $('#settings-close')).focus();
      check();
    }
    function close() { panel.hidden = true; scrim.classList.remove('open'); lastFocus?.focus?.(); }

    async function saveKey() {
      const k = keyIn.value.trim();
      keyStatus.className = 'key-status'; keyStatus.textContent = 'Checking the key…';
      try {
        const r = await (await fetch('/api/ping', { headers: k ? { 'X-Omega-Key': k } : {} })).json();
        if (!r.key_ok) { keyStatus.className = 'key-status bad'; keyStatus.textContent = k ? "That key doesn't fit. Check for a missing character." : 'A key is needed.'; return; }
        S.key = k; localStorage.setItem('omega.key', k);
        keyStatus.className = 'key-status ok'; keyStatus.textContent = r.key_required ? '✓ Key accepted. Saved in this browser.' : '✓ No key needed here.';
        toast('Connected'); boot(); check();
      } catch { keyStatus.className = 'key-status bad'; keyStatus.textContent = "Can't reach OMEGA to check the key."; }
    }

    function row({ state, name, sub = '', detail = '', desc = '', fix = '', actions = [] }) {
      const r = el(`<div class="part ${state}"><span class="dot ${state}"></span>
        <div><div class="name">${esc(name)}${sub ? `<small>${esc(sub)}</small>` : ''}</div><div class="state">${esc(detail)}</div>${desc ? `<div class="desc">${esc(desc)}</div>` : ''}</div>
        <div class="acts"></div>${fix ? `<div class="fix">${esc(fix)}</div>` : ''}</div>`);
      actions.forEach(([label, fn, cls]) => { const b = el(`<button class="btn ${cls || 'ghost'}">${esc(label)}</button>`); b.onclick = () => fn(b, r); r.querySelector('.acts').append(b); });
      return r;
    }
    function result(r, ok, text) { r.querySelector('.result')?.remove(); r.append(el(`<div class="result ${ok ? 'ok' : 'bad'}">${esc(text)}</div>`)); }

    async function testModel(m, b, r) {
      if (S.locked) { result(r, false, 'A plan is running. Test after it finishes.'); return; }
      b.disabled = true; b.textContent = 'Testing…'; r.classList.add('loading');
      result(r, true, m.loaded ? 'Asking it for a one-word reply…' : 'Loading it and asking for a one-word reply. This can take a minute…');
      try {
        const t = await api(`/api/system/models/${encodeURIComponent(m.name)}/test`, { method: 'POST' });
        if (t.ok) result(r, true, `✓ Answered in ${t.seconds} s: “${t.reply}”`);
        else { result(r, false, `✗ ${explain(t.error).title}. ${t.error}`); }
      } catch (e) { result(r, false, `✗ ${explain(e.message).title}`); }
      b.disabled = false; b.textContent = 'Test'; r.classList.remove('loading');
      check({ keepResults: true });
    }

    async function clearCrash(m, b, r) {
      if (!confirm(`Allow “${m.name}” to load again?\n\nIt was switched off after a crash or out-of-memory stop. It won't load now, only the next time it's used. If it keeps crashing, look at the node first.`)) return;
      b.disabled = true;
      try { await api(`/api/system/models/${encodeURIComponent(m.name)}/clear`, { method: 'POST' }); toast(`${m.name} may load again`); check(); }
      catch (e) { b.disabled = false; result(r, false, explain(e.message).title); }
    }

    async function check({ quiet = false, keepResults = false } = {}) {
      if (checking) return; checking = true;
      const results = keepResults ? new Map([...parts.querySelectorAll('.part')].map((p) => [p.dataset.key, p.querySelector('.result')])) : new Map();
      const btn = $('#check-btn'); btn.disabled = true; btn.textContent = 'Checking…';
      if (!quiet || !parts.children.length) parts.querySelectorAll('.part').forEach((p) => p.classList.add('loading'));
      const rows = []; let bad = 0, warn = 0;
      const push = (key, spec) => { const r = row(spec); r.dataset.key = key; if (results.get(key)) r.append(results.get(key)); rows.push(r);
        if (spec.state === 'bad') bad++; else if (spec.state === 'warn') warn++; };
      try {
        let ping;
        try { ping = await (await fetch('/api/ping', { headers: headers() })).json(); }
        catch { push('omega', { state: 'bad', name: 'OMEGA server', detail: 'Not answering',
          fix: 'Start OMEGA on the node, then reload this page. If it is running, check that this device is on the same network.' }); return; }
        if (!ping.key_ok) {
          push('omega', { state: 'warn', name: 'OMEGA server', detail: 'Running, but this browser has no working access key',
            fix: 'Enter the access key above. The other parts can be checked once it is accepted.' });
          keyStatus.className = 'key-status bad'; keyStatus.textContent = S.key ? "The saved key doesn't fit." : 'No key saved in this browser yet.';
          return;
        }
        if (ping.key_required && !keyStatus.textContent) { keyStatus.className = 'key-status ok'; keyStatus.textContent = '✓ Key accepted.'; }
        if (!ping.key_required) $('#key-hint').textContent = "This OMEGA doesn't ask for a key. You can leave this empty.";
        const st = await api('/api/system');
        const sw = st.swapper;
        push('omega', { state: 'ok', name: 'OMEGA server', detail: st.omega.active_run ? 'Running · a plan is in progress' : 'Running' });
        if (!sw.ok) push('swapper', { state: 'bad', name: 'Model swapper', detail: sw.error || 'Not answering',
          fix: `OMEGA can't reach the model swapper (${sw.url}). Start it on the node, then press Check now. Chat, search and plans all need it.` });
        else {
          const loaded = sw.current ? `“${sw.current}” loaded` : 'nothing loaded';
          push('swapper', { state: 'ok', name: 'Model swapper', sub: sw.kind === 'omega-swap' ? 'omega-swap' : '',
            detail: sw.kind === 'omega-swap' ? `Running · ${loaded}${sw.busy ? ' · answering now' : ''}` : `Running · ${sw.models.length} models (no live details from this swapper)` });
          if (sw.mem_available_mib != null) {
            const low = sw.mem_available_mib < 4096;
            push('memory', { state: low ? 'warn' : 'ok', name: 'Free memory', detail: `${GiB(sw.mem_available_mib)} available on the node`,
              fix: low ? 'Memory is low. A larger job could be stopped by the memory guard. Close other programs on the node if you can.' : '' });
          }
        }
        st.models.forEach((m) => {
          const sub = m.chat ? 'chat model' : '', desc = m.description;
          const test = ['Test', (b, r) => testModel(m, b, r)];
          if (!sw.ok) push(`m:${m.name}`, { state: 'idle', name: m.name, sub, desc, detail: 'Unknown until the swapper answers' });
          else if (m.crashed) push(`m:${m.name}`, { state: 'bad', name: m.name, sub, desc, detail: 'Switched off after a crash',
            fix: 'For safety it stays off until a person allows it again. If it was stopped on purpose, or you have fixed the cause, allow it.',
            actions: [['Allow loading again', (b, r) => clearCrash(m, b, r), 'accent']] });
          else if (!m.listed) push(`m:${m.name}`, { state: 'bad', name: m.name, sub, desc, detail: "The swapper doesn't have this model",
            fix: 'Add it to llama-swap.yaml on the node, or remove it from models in config.yaml.' });
          else if (m.loaded) push(`m:${m.name}`, { state: 'ok', name: m.name, sub, desc, detail: 'Loaded and ready', actions: [test] });
          else push(`m:${m.name}`, { state: 'ok', name: m.name, sub, desc,
            detail: `Ready · loads when needed${m.load_seconds ? ` (about ${Math.round(m.load_seconds)} s)` : ''}${sw.current ? `, swapping out “${sw.current}”` : ''}`, actions: [test] });
        });
        const h = st.hermes;
        if (!h.enabled) push('hermes', { state: 'idle', name: 'Hermes Agent', detail: 'Turned off in config.yaml. Plans won’t use tool steps.' });
        else if (h.ok) push('hermes', { state: 'ok', name: 'Hermes Agent', detail: 'Running · plans can use tool steps' });
        else push('hermes', { state: 'bad', name: 'Hermes Agent', detail: h.error || 'Not answering',
          fix: 'Chat and search still work, but plan steps that use Hermes will fail. Start the Hermes gateway on the node, then press Check now.' });
        push('search', { state: st.search.sources.length ? 'ok' : 'warn', name: 'Web search', detail: st.search.sources.length
          ? `${st.search.sources.join(', ')}${st.search.verify ? ' · claims are checked against sources' : ''}` : 'No sources turned on in config.yaml' });
        if (sw.events?.length) {
          const ev = el(`<details class="events"><summary>Recent swapper activity</summary>${sw.events.map((e) => `<div>${esc(e)}</div>`).join('')}</details>`);
          const box = el('<div class="part events-box"></div>'); box.append(ev); rows.push(box);
        }
      } catch (e) {
        push('omega', { state: 'bad', name: 'System check', detail: explain(e.message).title, fix: e.message });
      } finally {
        parts.replaceChildren(...rows);
        $('#check-summary').textContent = bad ? `${bad} part${bad > 1 ? 's' : ''} need${bad > 1 ? '' : 's'} attention.` : warn ? 'Working, with a warning.' : 'Everything is working.';
        $('#check-summary').append(el(`<span> · checked ${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</span>`));
        setDot(bad ? 'bad' : warn ? 'warn' : 'ok');
        btn.disabled = false; btn.textContent = 'Check now'; checking = false;
      }
    }

    $('#settings-btn').onclick = () => open();
    $('#settings-close').onclick = close; scrim.onclick = close;
    addEventListener('keydown', (e) => { if (e.key === 'Escape' && !panel.hidden) close(); });
    $('#key-save').onclick = saveKey;
    keyIn.addEventListener('keydown', (e) => { if (e.key === 'Enter') saveKey(); });
    $('#key-show').onclick = () => { const show = keyIn.type === 'password'; keyIn.type = show ? 'text' : 'password'; $('#key-show').textContent = show ? 'Hide' : 'Show'; };
    $('#check-btn').onclick = () => check();
    $('#clear-chat').onclick = () => { if (!S.messages.length || confirm('Start a new chat? The current conversation is cleared from this browser.')) { newChat(); close(); } };
    // A quiet check every two minutes keeps the dot on the gear honest, only while the page is visible.
    setInterval(() => { if (!document.hidden && panel.hidden && !S.busy) check({ quiet: true }); }, 120000);
    return { open, close, check };
  })();

  boot();
})();
