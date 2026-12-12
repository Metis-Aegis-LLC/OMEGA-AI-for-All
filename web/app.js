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
  applyTheme(localStorage.getItem('omega.theme'));
  $('#theme-btn').onclick = () => {
    const dark = !document.documentElement.classList.contains('dark');
    localStorage.setItem('omega.theme', dark ? 'dark' : 'light'); applyTheme(dark ? 'dark' : 'light');
  };

  // ---- rendering messages ------------------------------------------------------------------------
  function msgCard(m) {
    const who = m.role === 'user' ? 'You' : S.name;
    const card = el(`<div class="card msg ${m.role}"><div class="who">${esc(who)}${m.mode === 'search' ? ' · search' : ''}${m.label ? ' · ' + esc(m.label) : ''}</div><div class="body"></div></div>`);
    const body = card.querySelector('.body');
    if (m.search) body.append(searchView(m.search));
    else body.innerHTML = (m.thinking ? `<details class="thinking"><summary>Thinking</summary><div>${esc(m.thinking)}</div></details>` : '') +
      `<div class="md">${m.role === 'user' ? esc(m.content).replace(/\n/g, '<br>') : md(m.content)}</div>` +
      (m.figure ? `<img class="figure" src="${m.figure}${keyQ()}" alt="Figure">` : '') +
      (m.figureError ? `<p class="progress-note">The figure code failed: ${esc(m.figureError)}</p>` : '') +
      (m.runOutputs ? `<div class="section-label">Step outputs</div>${m.runOutputs}` : '');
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
      reply.content = (reply.content ? reply.content + '\n\n' : '') + `*Something went wrong: ${e.message}*`;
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
        } catch (e) { alert(e.message); }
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
    } catch (e) { note.innerHTML = `<p class="progress-note">Couldn't make a plan: ${esc(e.message)}</p>`; }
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
    lockEl.querySelector('#cancel-run').onclick = () => api(`/api/runs/${runId}/cancel`, { method: 'POST' }).catch(() => {});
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
  $('#key').value = S.key;
  $('#key').onchange = (e) => { S.key = e.target.value.trim(); localStorage.setItem('omega.key', S.key); boot(); };
  $('#new-chat').onclick = () => { S.messages = []; save(); $('#drawer').classList.remove('open'); renderAll(); };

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

  async function boot() {
    try {
      const st = await api('/api/state');
      S.name = st.assistant_name; $('#who').textContent = `with ${st.assistant_name}`;
      renderAll();
      if (st.active_run) watchRun(st.active_run);
    } catch (e) {
      renderAll();
      $('#status-note').textContent = e.message.includes('access key') ? 'Enter the access key under Runs.' : `Can't reach OMEGA: ${e.message}`;
    }
    setBusy(false);
  }
  boot();
})();
