/* Talk: Hermēneus in OMEGA. Character sheets (a model, a prompt, a voice, a colour) and a hands-free call:
   listen → hear on the node → the model answers in a stream → each sentence is spoken as it arrives → listen again.
   Tap the ring while it speaks to stop it (no talking over it yet: that needs echo cancellation). */
(() => {
  const O = window.O, S = O.S, $ = O.$, esc = O.esc, el = O.el;
  const root = $('#view-talk');
  const T = { sheets: [], call: null };
  const COLORS = ['#FFC9A8', '#FFE7A3', '#F9B8D0', '#CDBDF7', '#BDEBD3', '#B8DCF8'];

  async function load() { T.sheets = await O.api('/api/sheets'); return T.sheets; }

  async function home() {
    endCall();
    await load().catch((e) => { root.replaceChildren(O.oopsBox(e.message)); throw e; });
    root.innerHTML = `<div class="page">
      <div class="card hero"><h2>Talk it through, out loud</h2>
        <p class="hint">Each sheet is someone to talk to: a model, a way of speaking and its own voice. Speech is turned into text on the node and never saved. Tap a talk button to start a call.</p>
        ${O.Speech.micOk() ? '' : `<p class="hint warn-text">🎤 ${esc(O.Speech.micWhy())} You can still type and hear the answers.</p>`}</div>
      <div class="sheets">${T.sheets.map((s) => `<div class="sheet-card" style="--sheet:${esc(s.color || COLORS[0])}">
        <div class="sheet-top"><span class="sheet-dot"></span><div><strong>${esc(s.name)}</strong><small>${esc(s.model)} · Voice ${+(s.voice || 0) + 1} · ${esc(s.voice_lang || 'en')}</small></div></div>
        <p class="hint">${esc((s.system || '').slice(0, 110))}${(s.system || '').length > 110 ? '…' : ''}</p>
        <div class="sheet-acts"><button class="talk-btn" data-id="${s.id}" aria-label="Talk to ${esc(s.name)}">🎙</button>
          <button class="mini edit" data-id="${s.id}">Edit</button></div></div>`).join('')}
        <button class="sheet-card add" id="t-add"><span>＋</span><strong>New sheet</strong><small>Name it after a model or a role</small></button></div>
      <p class="hint small-print" id="t-notice"></p></div>`;
    O.$$('.talk-btn', root).forEach((b) => { b.onclick = () => startCall(T.sheets.find((s) => s.id === b.dataset.id)); });
    O.$$('.edit', root).forEach((b) => { b.onclick = () => editor(T.sheets.find((s) => s.id === b.dataset.id)); });
    $('#t-add').onclick = () => editor(null);
    O.api('/api/speech').then((s) => { $('#t-notice').textContent = s.notice; }).catch(() => {});
  }

  // ---- sheet editor ---------------------------------------------------------------------------------
  async function editor(s) {
    endCall();
    const sp = await O.api('/api/speech').catch(() => ({ voices: [], languages: ['en'] }));
    const st = S.state;
    s = s || { name: '', model: st.chat_model, voice: 0, voice_lang: 'en', speed: 1, thinking: 'off', color: COLORS[(T.sheets.length) % COLORS.length], memory: 20, greeting: 'Hi. I\'m listening.', system: '' };
    const models = [...Object.keys(st.models), ...(st.hermes ? ['hermes'] : [])];
    root.innerHTML = `<div class="page"><div class="card">
      <h2>${s.id ? 'Edit' : 'New'} sheet</h2>
      <div class="form-grid wide">
        <label>Name <input id="s-name" value="${esc(s.name)}" placeholder="e.g. Qwen, Coach, Spanish tutor"></label>
        <label>Model <select id="s-model">${models.map((m) => `<option ${m === s.model ? 'selected' : ''} value="${esc(m)}">${m === 'hermes' ? 'Hermes Agent (tools)' : esc(m)}</option>`).join('')}</select></label>
        <label>Voice <select id="s-voice">${sp.voices.map((v, i) => `<option value="${i}" ${i === +s.voice ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select></label>
        <label>Speaks <select id="s-lang">${sp.languages.map((c) => `<option ${c === s.voice_lang ? 'selected' : ''}>${c}</option>`).join('')}</select></label>
        <label>Speed <input id="s-speed" type="range" min="0.6" max="1.4" step="0.05" value="${s.speed || 1}"></label>
        <label>Thinking <select id="s-think">${['off', 'low', 'on'].map((t) => `<option ${t === s.thinking ? 'selected' : ''} value="${t}">${{ off: 'Off (fastest replies)', low: 'Light', on: 'Full' }[t]}</option>`).join('')}</select></label>
        <label>Remembers <select id="s-mem">${[5, 10, 20, 40].map((n) => `<option ${n === +s.memory ? 'selected' : ''} value="${n}">last ${n} turns</option>`).join('')}</select></label>
        <label>Greeting <input id="s-greet" value="${esc(s.greeting || '')}" placeholder="What it says when the call starts"></label>
      </div>
      <label class="block">How it talks (system prompt)<textarea id="s-system" rows="5" placeholder="Leave empty for OMEGA's spoken-conversation default.">${esc(s.system || '')}</textarea></label>
      <div class="swatches">${COLORS.map((c) => `<button class="swatch ${c === s.color ? 'on' : ''}" style="background:${c}" data-c="${c}" aria-label="Colour ${c}"></button>`).join('')}</div>
      <div class="actions"><button class="btn accent" id="s-save">Save</button><button class="btn ghost" id="s-test-voice">Test the voice</button>
        <button class="btn ghost" id="s-cancel">Back</button>${s.id ? '<div class="spacer"></div><button class="btn ghost" id="s-forget">Forget conversation</button><button class="btn ghost" id="s-del">Delete</button>' : ''}</div>
      <p class="hint">Clone or copy only voices you have the right to use; the voice model's licence forbids impersonating people.</p></div></div>`;
    let color = s.color;
    O.$$('.swatch', root).forEach((b) => { b.onclick = () => { color = b.dataset.c; O.$$('.swatch', root).forEach((x) => x.classList.toggle('on', x === b)); }; });
    const body = () => ({ id: s.id, name: $('#s-name').value.trim(), model: $('#s-model').value, voice: +$('#s-voice').value, voice_lang: $('#s-lang').value,
      speed: +$('#s-speed').value, thinking: $('#s-think').value, memory: +$('#s-mem').value, greeting: $('#s-greet').value, system: $('#s-system').value.trim() || undefined, color });
    $('#s-save').onclick = async () => { try { await O.post('/api/sheets', body()); O.toast('Saved'); home(); } catch (e) { $('#s-save').after(O.oopsBox(e.message)); } };
    $('#s-cancel').onclick = home;
    $('#s-test-voice').onclick = async (e) => {
      const b = body(); e.target.disabled = true;
      try { await O.Speech.speak(b.greeting || `Hello, I'm ${b.name || 'your new sheet'}.`, { voice: b.voice, lang: b.voice_lang, speed: b.speed }); }
      catch (err) { e.target.after(O.oopsBox(err.message)); }
      e.target.disabled = false;
    };
    if (s.id) {
      $('#s-forget').onclick = async () => { await O.post(`/api/sheets/${s.id}/forget`); O.toast('Conversation forgotten'); };
      $('#s-del').onclick = async () => { if (confirm(`Delete “${s.name}”?`)) { await O.api(`/api/sheets/${s.id}`, { method: 'DELETE' }); home(); } };
    }
  }

  // ---- the call ------------------------------------------------------------------------------------------
  function startCall(s) {
    endCall();
    const call = (T.call = { s, live: true, muted: false, sig: {}, queue: null, state: 'idle' });
    const mic = O.Speech.micOk();
    root.innerHTML = `<div class="page call" style="--sheet:${esc(s.color || COLORS[0])}">
      <h2 class="call-name">${esc(s.name)}</h2><p class="hint" id="c-state">Starting…</p>
      <button class="ring" id="c-ring" aria-label="Tap to stop it talking"><span class="ring-core"></span></button>
      <div class="captions" id="c-caps"></div>
      ${mic ? '' : `<p class="hint warn-text">🎤 ${esc(O.Speech.micWhy())}</p>`}
      <div class="call-type"><input id="c-type" placeholder="${mic ? 'Or type a message' : 'Type a message'}"><button class="mini" id="c-send">Send</button></div>
      <div class="actions center">${mic ? '<button class="btn ghost" id="c-mute">Mute</button>' : ''}<button class="btn accent hang" id="c-hang">Hang up</button></div></div>`;
    O.Living.set('talk');
    const set = (state, text) => { call.state = state; $('#c-state').textContent = text; $('#c-ring').dataset.state = state; };
    const cap = (who, text) => {
      const c = el(`<p class="cap ${who}"><strong>${who === 'you' ? 'You' : esc(s.name)}</strong> <span class="txt">${esc(text)}</span></p>`);
      $('#c-caps').append(c); c.scrollIntoView({ block: 'end' }); return c;
    };
    const voice = { voice: s.voice, lang: s.voice_lang, speed: s.speed };

    async function turn(text) {
      cap('you', text);
      set('thinking', 'Thinking…');
      const line = cap('them', '');
      call.queue = O.Speech.queue({ voice, onSpeak: (on) => on && call.live && set('speaking', 'Speaking · tap the ring to stop'), onError: (e) => O.toast(O.explain(e.message).title) });
      try {
        await O.postStream(`/api/talk/${s.id}`, { text }, (ev) => {
          if (!call.live) return;
          if (ev.type === 'sentence') { const t = line.querySelector('.txt'); t.textContent += (t.textContent ? ' ' : '') + ev.text; call.queue.add(ev.text); line.scrollIntoView({ block: 'end' }); }
          else if (ev.type === 'error') throw new Error(ev.text);
        });
        await call.queue.idle();
      } catch (e) { if (call.live) { line.replaceWith(O.oopsBox(e.message)); set('idle', 'Something went wrong'); } }
    }

    async function loop() {
      if (s.greeting) { set('speaking', 'Speaking'); cap('them', s.greeting); try { await O.Speech.speak(s.greeting, voice); } catch (e) { O.toast(O.explain(e.message).title, 4000); } }
      while (call.live) {
        if (!mic || call.muted) { set('idle', mic ? 'Muted · type, or unmute to talk' : 'Type a message below'); await new Promise((r) => { call.wake = r; }); continue; }
        set('listening', 'Listening…');
        let r;
        try { r = await O.Speech.hear({ signal: call.sig, silenceMs: 800, maxMs: 45000, idleMs: 20000, onLevel: (v) => $('#c-ring')?.style.setProperty('--level', v) }); }
        catch (e) {
          if (call.live) { $('#c-caps').append(O.oopsBox(e.name === 'NotAllowedError' ? 'The microphone was not allowed. Allow it for this page, or type below.' : e.message)); call.muted = true; }
          continue;
        }
        if (!call.live) break;
        if (!r?.text) continue;
        await turn(r.text);
      }
    }
    call.typed = async (text) => { call.sig.stop?.(); await turn(text); call.wake?.(); };
    $('#c-ring').onclick = () => { if (call.state === 'speaking') { call.queue?.stop(); set('idle', 'Stopped'); } else if (call.state === 'listening') call.sig.stop?.(); };
    $('#c-hang').onclick = () => { endCall(); home(); };
    const send = () => { const t = $('#c-type').value.trim(); if (t) { $('#c-type').value = ''; call.typed(t); } };
    $('#c-send').onclick = send; $('#c-type').addEventListener('keydown', (e) => { if (e.key === 'Enter') send(); });
    if (mic) $('#c-mute').onclick = (e) => { call.muted = !call.muted; e.target.textContent = call.muted ? 'Unmute' : 'Mute'; if (call.muted) call.sig.stop?.(); else call.wake?.(); };
    loop();
  }

  function endCall() {
    const c = T.call;
    if (!c) return;
    c.live = false; c.sig.stop?.(); c.queue?.stop(); O.Speech.stop(); c.wake?.(); T.call = null;
  }

  O.register('talk', {
    title: 'Talk', listTitle: 'Sheets', newLabel: '＋ New sheet', emptyList: 'No sheets yet.', mood: 'talk',
    onNew: () => editor(null),
    open: () => home(),
    close: endCall,
    async list() {
      const all = await load();
      return all.map((s) => ({ title: s.name, sub: `${s.model} · Voice ${+(s.voice || 0) + 1}`, open: () => startCall(s) }));
    },
  });
})();
