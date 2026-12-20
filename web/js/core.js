/* OMEGA core: helpers every view shares. No framework, no build step. Everything hangs off window.O. */
(() => {
  const O = (window.O = {});
  const $ = (O.$ = (s, root = document) => root.querySelector(s));
  O.$$ = (s, root = document) => [...root.querySelectorAll(s)];
  O.S = { key: localStorage.getItem('omega.key') || '', name: 'OMEGA', locked: null, busy: false, state: null, prefs: {} };
  const S = O.S;

  O.esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  O.el = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
  O.keyQ = (sep = '?') => (S.key ? `${sep}key=${encodeURIComponent(S.key)}` : '');
  O.headers = (json = true) => ({ ...(json ? { 'Content-Type': 'application/json' } : {}), ...(S.key ? { 'X-Omega-Key': S.key } : {}) });
  O.ago = (t) => {
    const s = Date.now() / 1000 - t;
    if (s < 60) return 'just now';
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    return new Date(t * 1000).toLocaleDateString([], { month: 'short', day: 'numeric' });
  };

  O.api = async (path, opts = {}) => {
    const r = await fetch(path, { ...opts, headers: { ...O.headers(!(opts.body instanceof FormData)), ...(opts.headers || {}) } });
    if (!r.ok) {
      const j = await r.json().catch(() => ({}));
      const d = j.detail;
      throw new Error(typeof d === 'string' ? d : d ? JSON.stringify(d) : `HTTP ${r.status}`);
    }
    return (r.headers.get('content-type') || '').includes('json') ? r.json() : r;
  };
  O.post = (path, body) => O.api(path, { method: 'POST', body: JSON.stringify(body || {}) });

  /** POST that streams server-sent events: on(event) for each one. */
  O.postStream = async (path, body, on) => {
    const r = await fetch(path, { method: 'POST', headers: O.headers(), body: JSON.stringify(body) });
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
        if (data) await on(JSON.parse(data));
      }
    }
  };

  /** Small, safe Markdown: escape first, then add formatting. imgBase rewrites relative images. */
  O.md = (src, imgBase = '') => {
    const esc = O.esc, blocks = [];
    let text = String(src || '').replace(/```(\w*)\n([\s\S]*?)```/g, (_, lang, code) => {
      const pre = `<pre><code>${esc(code.replace(/\n$/, ''))}</code></pre>`;
      blocks.push(lang === 'figure' ? `<details class="thinking"><summary>Figure code</summary>${pre}</details>` : pre);
      return `\u0000${blocks.length - 1}\u0000`;
    });
    text = esc(text);
    const inline = (s) => s
      .replace(/!\[([^\]]*)\]\(([^)\s]+)\)/g, (_, alt, u) => /^(https?:|\/)/.test(u) || !imgBase ? `<img alt="${alt}" src="${u}">` : `<img alt="${alt}" src="${imgBase}${u}${O.keyQ()}">`)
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
  };

  // ---- friendly errors -------------------------------------------------------------------------
  O.explain = (raw) => {
    const m = String(raw || '');
    if (/access key/i.test(m)) return { kind: 'key', title: `${S.name} needs its access key`,
      text: "This browser doesn't have the key yet, or it has changed. Add it in Settings, then try again." };
    if (/failed to fetch|networkerror|load failed|network request failed/i.test(m)) return { kind: 'offline', title: `Can't reach ${S.name}`,
      text: "The OMEGA server isn't answering. Check that it's running on the node and that this device is on the same network." };
    if (/crashed earlier|stays down until/i.test(m)) return { kind: 'crashed', title: 'The model is switched off after a crash',
      text: 'For safety, a model that crashed stays off until a person allows it again. The system check shows it, with a button to allow it.' };
    if (/speech model|downloaded yet|ffmpeg/i.test(m)) return { kind: 'speech', title: "Speech isn't ready", text: m };
    if (/memavailable|not enough (free )?memory|memory guard/i.test(m)) return { kind: 'memory', title: 'Not enough free memory',
      text: 'Something else on the node is using the memory. The system check shows how much is free.' };
    if (/locked|is in progress/i.test(m)) return { kind: 'locked', warn: true, title: 'A plan is running',
      text: 'Models are busy until the plan finishes. You can follow it in Chat, or cancel it.' };
    if (/HTTP 50[234]|unreachable|not answering|connection refused|connection attempts failed|connecterror|readerror|readtimeout/i.test(m)) return { kind: 'down',
      title: "A part of OMEGA isn't answering", text: 'Run the system check to see which part, and how to bring it back.' };
    return { kind: 'other', title: 'Something went wrong', text: m.length < 220 ? m : 'The system check can tell you whether every part is working.' };
  };
  O.oopsBox = (raw, { retry } = {}) => {
    const x = O.explain(raw);
    const box = O.el(`<div class="oops ${x.warn ? 'warn' : ''}" role="alert"><strong>${O.esc(x.title)}</strong><p>${O.esc(x.text)}</p>
      <div class="actions"></div><details><summary>Details</summary>${O.esc(raw)}</details></div>`);
    const acts = box.querySelector('.actions');
    const add = (label, fn, cls = 'ghost') => { const b = O.el(`<button class="btn ${cls}">${label}</button>`); b.onclick = fn; acts.append(b); };
    if (x.kind === 'key') add('Open settings', () => O.Settings.open('key'), 'accent');
    else if (x.kind === 'speech') add('Open speech settings', () => O.Settings.open('speech'), 'accent');
    else if (x.kind !== 'locked') add('Check the system', () => O.Settings.open('check'), 'accent');
    if (retry && x.kind !== 'locked') add('Try again', retry);
    return box;
  };
  O.toast = (text, ms = 2600) => {
    const t = $('#toast'); t.textContent = text; t.classList.add('show');
    clearTimeout(O.toast.t); O.toast.t = setTimeout(() => t.classList.remove('show'), ms);
  };
  O.setDot = (state) => { $('#health-dot').className = `dot ${state || ''}`; };

  // ---- living background (Pŷr's, with a working mood that flickers like a fire) --------------
  O.Living = (() => {
    const c = $('#living'), ctx = c.getContext('2d');
    const moods = {
      chat: { light: ['#FFC9A8', '#FFE7A3', '#F9B8D0', '#CDBDF7'], dark: ['#C86A45', '#C99A2E', '#B04E78', '#765CC9'] },
      search: { light: ['#B8DCF8', '#BDEBD3', '#CDBDF7', '#FFE7A3'], dark: ['#3E7FB8', '#3C9A78', '#765CC9', '#C99A2E'] },
      learn: { light: ['#BDEBD3', '#FFE7A3', '#B8DCF8', '#FFC9A8'], dark: ['#3C9A78', '#C99A2E', '#3E7FB8', '#C86A45'] },
      talk: { light: ['#CDBDF7', '#F9B8D0', '#B8DCF8', '#FFC9A8'], dark: ['#765CC9', '#B04E78', '#3E7FB8', '#C86A45'] },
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
    return { set(m) { mood = moods[m] ? m : 'chat'; target = m === 'working' ? 1 : 0; } };
  })();

  // ---- theme -----------------------------------------------------------------------------------
  function applyTheme(t) {
    const dark = t === 'dark' || (t !== 'light' && matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.classList.toggle('dark', dark);
    document.querySelector('meta[name=theme-color]').content = dark ? '#14100E' : '#FFFBF5';
  }
  O.setTheme = (t) => {
    if (t === 'auto') localStorage.removeItem('omega.theme'); else localStorage.setItem('omega.theme', t);
    applyTheme(t);
    O.$$('#theme-seg button').forEach((b) => b.setAttribute('aria-checked', String(b.dataset.theme === t)));
  };
  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => applyTheme(localStorage.getItem('omega.theme')));

  // ---- views and the sidebar list ----------------------------------------------------------------
  O.shortModel = (m) => (m && m.includes('/') ? m.split('/').pop().replace(/\.gguf$/i, '') : m || '');
  O.views = {};
  O.view = null;
  O.register = (name, v) => { O.views[name] = v; };
  O.show = async (name, arg) => {
    if (name === 'train' && S.state?.training === false) name = 'chat';
    const v = O.views[name];
    if (!v) return;
    O.view = name;
    localStorage.setItem('omega.view', name);
    O.$$('.view').forEach((s) => { s.hidden = s.id !== `view-${name}`; });
    O.$$('.nav-item[data-view]').forEach((b) => b.classList.toggle('on', b.dataset.view === name));
    O.$$('.top-controls').forEach((t) => { t.hidden = t.id !== `top-${name}`; });
    O.syncModeSeg?.();
    $('#view-title').textContent = v.title || name;
    $('#side-title').textContent = v.listTitle || '';
    $('#side-new').hidden = !v.onNew;
    $('#side-new').textContent = v.newLabel || '＋ New';
    $('#side-new').onclick = () => { v.onNew?.(); O.closeSide(); };
    if (!S.locked) O.Living.set(v.mood || name);
    await v.open?.(arg);
    O.refreshList();
  };
  O.refreshList = async () => {
    const v = O.views[O.view], list = $('#side-list');
    if (!v?.list) { list.innerHTML = ''; return; }
    try {
      const items = await v.list();
      list.replaceChildren(...items.map((it) => {
        const b = O.el(`<button class="side-item ${it.active ? 'on' : ''}"><span class="t">${O.esc(it.title)}</span>${it.sub ? `<small>${O.esc(it.sub)}</small>` : ''}</button>`);
        b.onclick = () => { it.open(); O.closeSide(); };
        if (it.remove) {
          const x = O.el('<span class="x" role="button" title="Delete" aria-label="Delete">✕</span>');
          x.onclick = (e) => { e.stopPropagation(); it.remove(); };
          b.append(x);
        }
        return b;
      }));
      if (!items.length) list.innerHTML = `<p class="hint side-empty">${O.esc(v.emptyList || 'Nothing here yet.')}</p>`;
    } catch (e) { list.innerHTML = `<p class="hint side-empty">${O.esc(O.explain(e.message).title)}</p>`; }
  };
  O.openSide = () => { $('#side').classList.add('open'); $('#side-scrim').classList.add('open'); };
  O.closeSide = () => { $('#side').classList.remove('open'); $('#side-scrim').classList.remove('open'); };

  /** A small SVG chart from Pŷr's checked chart spec: hollow marks are values not found in their source. */
  O.chartSvg = (spec) => {
    const pts = spec.points, W = 560, H = 240, pad = { l: 46, r: 12, t: 26, b: 46 };
    const max = Math.max(...pts.map((p) => p.value), 0) * 1.1 || 1, min = Math.min(0, ...pts.map((p) => p.value));
    const x = (i) => pad.l + (pts.length === 1 ? 0.5 : i / (pts.length - (spec.type === 'line' ? 1 : 0))) * (W - pad.l - pad.r) + (spec.type === 'line' ? 0 : (W - pad.l - pad.r) / pts.length / 2);
    const y = (v) => pad.t + (1 - (v - min) / (max - min)) * (H - pad.t - pad.b);
    const bw = Math.min(56, (W - pad.l - pad.r) / pts.length * 0.6);
    const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => min + f * (max - min));
    let g = ticks.map((v) => `<line x1="${pad.l}" x2="${W - pad.r}" y1="${y(v)}" y2="${y(v)}" class="grid"/><text x="${pad.l - 6}" y="${y(v) + 4}" text-anchor="end">${+v.toPrecision(3)}</text>`).join('');
    if (spec.type === 'line') {
      g += `<polyline class="series" fill="none" points="${pts.map((p, i) => `${x(i)},${y(p.value)}`).join(' ')}"/>`;
      g += pts.map((p, i) => `<circle cx="${x(i)}" cy="${y(p.value)}" r="5" class="${p.found ? 'mark' : 'mark hollow'}"><title>${O.esc(p.label)}: ${O.esc(p.raw)}</title></circle>`).join('');
    } else {
      g += pts.map((p, i) => `<rect x="${x(i) - bw / 2}" y="${y(Math.max(p.value, 0))}" width="${bw}" height="${Math.abs(y(p.value) - y(0))}" rx="6" class="${p.found ? 'mark' : 'mark hollow'}"><title>${O.esc(p.label)}: ${O.esc(p.raw)}</title></rect>`).join('');
    }
    g += pts.map((p, i) => `<text x="${x(i)}" y="${H - pad.b + 18}" text-anchor="middle">${O.esc(p.label.slice(0, 14))}</text>`).join('');
    const missing = pts.filter((p) => !p.found);
    return `<figure class="chart"><figcaption>${O.esc(spec.title)}${spec.unit ? ` <small>(${O.esc(spec.unit)})</small>` : ''}</figcaption>
      <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${O.esc(spec.title)}">${g}</svg>
      <p class="hint">Drawn by OMEGA from cited numbers, each checked against its passage.${missing.length ? ` <strong>Not found in its source:</strong> ${missing.map((p) => O.esc(p.label)).join(', ')} (drawn hollow).` : ''}</p></figure>`;
  };

  /** Source cards, shared by search answers and lessons. */
  O.sourcesHtml = (passages) => `<div class="sources">${(passages || []).map((p) => `
    <div class="source" data-s="${p.id}">
      <div class="head"><span class="sid">${p.id}</span><span class="title">${O.esc(p.title)}</span>
        <span class="pill purple">${O.esc(p.tier || p.kind)}</span>${(p.flags || []).map((f) => `<span class="pill warn">${O.esc(f)}</span>`).join('')}</div>
      <div class="detail">${O.esc(p.source_name)} · ${O.esc(p.detail)} · <a href="${O.esc(p.url)}" target="_blank" rel="noopener">open</a> · <a href="#" class="toggle">show passage</a></div>
      <div class="text">${O.esc(p.text)}</div>
    </div>`).join('')}</div>`;
  O.wireSources = (root) => root.addEventListener('click', (e) => {
    const cite = e.target.closest('.cite[data-s]');
    if (cite) {
      const src = root.querySelector(`.source[data-s="${cite.dataset.s}"]`);
      if (src) { src.classList.add('open', 'flash'); src.scrollIntoView({ behavior: 'smooth', block: 'center' }); setTimeout(() => src.classList.remove('flash'), 1600); }
    }
    if (e.target.classList.contains('toggle')) { e.preventDefault(); e.target.closest('.source').classList.toggle('open'); }
  });
})();
