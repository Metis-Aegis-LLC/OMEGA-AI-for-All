/* Settings: the access key, the system check (every connected part, live), speech, learning, appearance. */
(() => {
  const O = window.O, S = O.S, $ = O.$, esc = O.esc, el = O.el;
  const panel = $('#settings'), scrim = $('#scrim'), keyIn = $('#key'), keyStatus = $('#key-status'), parts = $('#parts');
  let lastFocus = null, checking = false, checkTimer = null;
  const GiB = (mib) => `${(mib / 1024).toFixed(1)} GiB`;

  function open(focus) {
    $('#set-quit').hidden = !S.state?.launched;
    lastFocus = document.activeElement;
    panel.hidden = false; scrim.classList.add('open');
    keyIn.value = S.key;
    const target = { key: $('#set-connection'), check: parts.closest('.set-group'), speech: $('#set-speech') }[focus];
    if (target) { target.classList.remove('attention'); void target.offsetWidth; target.classList.add('attention'); target.scrollIntoView({ block: 'nearest' }); }
    (focus === 'key' ? keyIn : $('#settings-close')).focus();
    check(); speechParts(); fillPrefs();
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
      O.toast('Connected'); O.boot(); check(); speechParts(); fillPrefs();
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
      const t = await O.post('/api/system/models/test', { name: m.name });
      if (t.ok) result(r, true, `✓ Answered in ${t.seconds} s: “${t.reply}”`);
      else result(r, false, `✗ ${O.explain(t.error).title}. ${t.error}`);
    } catch (e) { result(r, false, `✗ ${O.explain(e.message).title}`); }
    b.disabled = false; b.textContent = 'Test'; r.classList.remove('loading');
    check({ keepResults: true });
  }
  async function clearCrash(m, b, r) {
    if (!confirm(`Allow “${O.shortModel(m.name)}” to load again?\n\nIt was switched off after a crash or out-of-memory stop. It won't load now, only the next time it's used. If it keeps crashing, look at the node first.`)) return;
    b.disabled = true;
    try { await O.post('/api/system/models/clear', { name: m.name }); O.toast(`${O.shortModel(m.name)} may load again`); check(); }
    catch (e) { b.disabled = false; result(r, false, O.explain(e.message).title); }
  }
  async function unload(b, r) {
    b.disabled = true;
    try { await O.api('/api/system/unload', { method: 'POST' }); O.toast('Model unloaded: its memory is free'); check(); }
    catch (e) { b.disabled = false; result(r, false, O.explain(e.message).title); }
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
      try { ping = await (await fetch('/api/ping', { headers: O.headers() })).json(); }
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
      const st = await O.api('/api/system');
      const sw = st.swapper, localModels = st.omega.local_models !== false;
      const swLabel = localModels ? 'Model swapper' : 'Model server';
      push('omega', { state: 'ok', name: 'OMEGA server', detail: st.omega.active_run ? 'Running · a plan is in progress' : 'Running' });
      if (!sw.ok) push('swapper', { state: 'bad', name: swLabel, detail: sw.error || 'Not answering',
        fix: `OMEGA can't reach the ${swLabel.toLowerCase()} (${sw.url}). Start it on the node, then press Check now. Chat, lessons, search and plans all need it.` });
      else {
        const loaded = sw.current ? `“${O.shortModel(sw.current)}” loaded` : 'nothing loaded';
        push('swapper', { state: 'ok', name: swLabel, sub: sw.kind === 'omega-swap' ? 'omega-swap' : '',
          detail: sw.kind === 'omega-swap' ? `Running · ${loaded}${sw.busy ? ' · answering now' : ''}` : `Running · ${sw.models.length} model${sw.models.length === 1 ? '' : 's'}`,
          actions: localModels && sw.kind === 'omega-swap' && sw.current && !sw.busy && !S.locked ? [['Free the memory', unload]] : [] });
        if (sw.mem_available_mib != null) {
          const low = sw.mem_available_mib < 4096;
          push('memory', { state: low ? 'warn' : 'ok', name: 'Free memory', detail: `${GiB(sw.mem_available_mib)} available on the node`,
            fix: low ? 'Memory is low. A larger job could be stopped by the memory guard. Close other programs on the node if you can.' : '' });
        }
      }
      const vision = S.state?.vision || [];
      st.models.forEach((m) => {
        const label = O.shortModel(m.name);
        const sub = [m.chat ? 'chat model' : '', vision.includes(m.name) ? 'sees pictures' : ''].filter(Boolean).join(' · '), desc = m.description;
        const test = ['Test', (b, r) => testModel(m, b, r)];
        if (!sw.ok) push(`m:${m.name}`, { state: 'idle', name: label, sub, desc, detail: `Unknown until the ${swLabel.toLowerCase()} answers` });
        else if (m.crashed) push(`m:${m.name}`, { state: 'bad', name: label, sub, desc, detail: 'Switched off after a crash',
          fix: 'For safety it stays off until a person allows it again. If it was stopped on purpose, or you have fixed the cause, allow it.',
          actions: localModels ? [['Allow loading again', (b, r) => clearCrash(m, b, r), 'accent']] : [] });
        else if (!m.listed) push(`m:${m.name}`, { state: 'bad', name: label, sub, desc, detail: `The ${swLabel.toLowerCase()} doesn't have this model`,
          fix: 'Add it to the model server, or remove it from models in config.yaml.' });
        else if (m.loaded || !localModels) push(`m:${m.name}`, { state: 'ok', name: label, sub, desc, detail: m.loaded ? 'Loaded and ready' : 'Ready', actions: [test] });
        else push(`m:${m.name}`, { state: 'ok', name: label, sub, desc,
          detail: `Ready · loads when needed${m.load_seconds ? ` (about ${Math.round(m.load_seconds)} s)` : ''}${sw.current ? `, swapping out “${O.shortModel(sw.current)}”` : ''}`, actions: [test] });
      });
      (st.images || []).forEach((im) => {
        const key = `img:${im.name}`, name = `Picture model · ${O.shortModel(im.name)}`, sub = [im.default ? 'default' : '', im.description].filter(Boolean).join(' · ');
        if (!sw.ok) push(key, { state: 'idle', name, sub, detail: `Unknown until the ${swLabel.toLowerCase()} answers` });
        else if (im.crashed) push(key, { state: 'bad', name, sub, detail: 'Switched off after a crash',
          fix: 'For safety it stays off until a person allows it again.',
          actions: localModels ? [['Allow loading again', (b, r) => clearCrash(im, b, r), 'accent']] : [] });
        else if (!im.listed) push(key, { state: 'bad', name, sub, detail: `The ${swLabel.toLowerCase()} doesn't have this model`,
          fix: 'Add it to llama-swap.yaml on the node, or take it out of image_model / image_models in config.yaml.' });
        else push(key, { state: 'ok', name, sub, detail: im.loaded ? 'Loaded · ready to draw'
          : 'Ready · loads when you draw with it, swapping out the chat model' });
      });
      const h = st.hermes;
      if (!h.enabled) push('hermes', { state: 'idle', name: 'Hermes Agent', detail: 'Turned off in config.yaml. Agent mode and tool steps are off.' });
      else if (h.ok) push('hermes', { state: 'ok', name: 'Hermes Agent', detail: 'Running · Agent mode and plan tool steps work' });
      else push('hermes', { state: 'bad', name: 'Hermes Agent', detail: h.error || 'Not answering',
        fix: 'Chat, lessons and search still work, but Agent mode and plan steps that use Hermes will fail. Start the Hermes gateway on the node, then press Check now.' });
      push('search', { state: st.search.sources.length ? 'ok' : 'warn', name: 'Web search', detail: st.search.sources.length
        ? `${st.search.sources.join(', ')}${st.search.verify ? ' · claims are checked against sources' : ''}` : 'No sources turned on in config.yaml' });
      try {
        const sp = await O.api('/api/speech');
        const have = Object.values(sp.models).filter((m) => m.installed).length;
        push('speech', { state: !sp.engine ? 'warn' : have === 2 ? 'ok' : 'idle', name: 'Speech',
          detail: !sp.engine ? 'The speech engine is not installed on the node' : have === 2
            ? `Voice and ears ready${Object.values(sp.models).some((m) => m.loaded) ? ' · loaded' : ' · load on first use'}` : `${have} of 2 speech models downloaded`,
          fix: !sp.engine ? 'Install sherpa-onnx in OMEGA’s environment (pip install sherpa-onnx), then restart OMEGA.' : have < 2 ? 'Download them under Speech, below.' : '' });
      } catch { /* older server */ }
      if (sw.events?.length) {
        const ev = el(`<details class="events"><summary>Recent swapper activity</summary>${sw.events.map((e) => `<div>${esc(e)}</div>`).join('')}</details>`);
        const box = el('<div class="part events-box"></div>'); box.append(ev); rows.push(box);
      }
    } catch (e) {
      push('omega', { state: 'bad', name: 'System check', detail: O.explain(e.message).title, fix: e.message });
    } finally {
      parts.replaceChildren(...rows);
      $('#check-summary').textContent = bad ? `${bad} part${bad > 1 ? 's' : ''} need${bad > 1 ? '' : 's'} attention.` : warn ? 'Working, with a warning.' : 'Everything is working.';
      $('#check-summary').append(el(`<span> · checked ${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}</span>`));
      O.setDot(bad ? 'bad' : warn ? 'warn' : 'ok');
      btn.disabled = false; btn.textContent = 'Check now'; checking = false;
    }
  }

  // ---- speech models and preferences -------------------------------------------------------------
  let speechPoll = null;
  async function speechParts() {
    const box = $('#speech-parts');
    let sp;
    try { sp = await O.api('/api/speech'); } catch { box.innerHTML = ''; return; }
    $('#speech-notice').textContent = sp.notice;
    $('#mic-note').textContent = O.Speech.micOk() ? '🎤 The microphone can be used on this page.' : `🎤 ${O.Speech.micWhy()}`;
    const pv = $('#pref-voice'), pl = $('#pref-voice-lang');
    if (!pv.options.length) pv.replaceChildren(...sp.voices.map((v, i) => el(`<option value="${i}">${esc(v)}</option>`)));
    if (!pl.options.length) pl.replaceChildren(...sp.languages.map((c) => el(`<option>${c}</option>`)));
    pv.value = S.prefs.voice ?? 0; pl.value = S.prefs.voice_lang || 'en';
    let downloading = false;
    box.replaceChildren(...Object.entries(sp.models).map(([k, m]) => {
      if (m.downloading) downloading = true;
      const state = !sp.engine ? 'warn' : m.installed ? 'ok' : m.downloading ? 'warn' : 'idle';
      return row({ state, name: k === 'voice' ? 'Voice (speaking)' : 'Ears (listening)', sub: m.label,
        detail: !sp.engine ? 'Needs sherpa-onnx on the node' : m.installed ? (m.loaded ? 'Downloaded · loaded now' : 'Downloaded · loads on first use')
          : m.downloading ? `Downloading: ${m.downloading}` : `Not downloaded yet (about ${m.mb} MB)`,
        actions: sp.engine && !m.installed && !m.downloading ? [['Download', async (b) => {
          b.disabled = true;
          try { await O.api(`/api/speech/download/${k}`, { method: 'POST' }); speechParts(); } catch (e) { b.disabled = false; O.toast(O.explain(e.message).title); }
        }, 'accent']] : [] });
    }));
    clearTimeout(speechPoll);
    if (downloading && !panel.hidden) speechPoll = setTimeout(speechParts, 1500);
  }

  async function fillPrefs() {
    try { S.prefs = await O.api('/api/prefs'); } catch { return; }
    const p = S.prefs;
    const g = $('#pref-grade');
    if (!g.options.length) {
      try { const L = await O.api('/api/learn/languages'); g.replaceChildren(...L.grades.map((x) => el(`<option value="${x.value}">${esc(x.label)}</option>`))); } catch { /* ignore */ }
    }
    g.value = p.grade; $('#pref-cooldown').value = p.cooldown_minutes; $('#pref-lesson-think').value = p.lesson_thinking;
    $('#pref-speed').value = p.voice_speed; $('#pref-speak').checked = !!p.speak_replies;
    $('#pref-voice').value = p.voice; $('#pref-voice-lang').value = p.voice_lang;
  }
  async function savePref(k, v) {
    try { S.prefs = await O.api('/api/prefs', { method: 'PUT', body: JSON.stringify({ [k]: v }) }); O.toast('Saved', 1200); }
    catch (e) { O.toast(O.explain(e.message).title); }
  }
  $('#pref-grade').onchange = (e) => savePref('grade', +e.target.value);
  $('#pref-cooldown').onchange = (e) => savePref('cooldown_minutes', +e.target.value);
  $('#pref-lesson-think').onchange = (e) => savePref('lesson_thinking', e.target.value);
  $('#pref-voice').onchange = (e) => savePref('voice', +e.target.value);
  $('#pref-voice-lang').onchange = (e) => savePref('voice_lang', e.target.value);
  $('#pref-speed').onchange = (e) => savePref('voice_speed', +e.target.value);
  $('#pref-speak').onchange = (e) => savePref('speak_replies', e.target.checked);
  $('#voice-test').onclick = async (e) => {
    e.target.disabled = true;
    const lang = $('#pref-voice-lang').value;
    const hello = { es: 'Hola, soy tu voz de OMEGA.', fr: 'Bonjour, je suis ta voix OMEGA.', de: 'Hallo, ich bin deine OMEGA-Stimme.', it: 'Ciao, sono la tua voce OMEGA.', pt: 'Olá, sou a tua voz do OMEGA.' }[lang]
      || `Hello. This is ${S.name}, speaking with voice ${+$('#pref-voice').value + 1}.`;
    try { await O.Speech.speak(hello, { voice: +$('#pref-voice').value, lang, speed: +$('#pref-speed').value }); }
    catch (err) { O.toast(O.explain(err.message).title, 4000); }
    e.target.disabled = false;
  };

  $('#settings-btn').onclick = () => { O.closeSide(); open(); };
  $('#settings-close').onclick = close; scrim.onclick = close;
  addEventListener('keydown', (e) => { if (e.key === 'Escape' && !panel.hidden) close(); });
  $('#key-save').onclick = saveKey;
  keyIn.addEventListener('keydown', (e) => { if (e.key === 'Enter') saveKey(); });
  $('#key-show').onclick = () => { const show = keyIn.type === 'password'; keyIn.type = show ? 'text' : 'password'; $('#key-show').textContent = show ? 'Hide' : 'Show'; };
  $('#check-btn').onclick = () => check();
  $('#clear-chat').onclick = () => { close(); O.show('chat', 'new'); };
  O.$$('#theme-seg button').forEach((b) => { b.onclick = () => O.setTheme(b.dataset.theme); });
  // A quiet check every two minutes keeps the dot on the gear honest, only while the page is visible.
  setInterval(() => { if (!document.hidden && panel.hidden && !S.busy) check({ quiet: true }); }, 120000);

  O.$$('#set-setup [data-step]').forEach((b) => { b.onclick = () => { close(); O.Wizard.open(+b.dataset.step); }; });
  $('#quit-app').onclick = async () => {
    try { await O.post('/api/quit'); document.body.innerHTML = '<main style="padding:40px;font:18px system-ui">Omega Lab has stopped. You can close this tab.</main>'; }
    catch (e) { O.toast(O.explain(e.message).title || e.message); }
  };
  O.Settings = { open, close, check, fillPrefs, checkSoon() { clearTimeout(checkTimer); checkTimer = setTimeout(() => check({ quiet: true }), 400); } };
})();
