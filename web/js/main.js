/* Boot and navigation. */
(() => {
  const O = window.O, S = O.S, $ = O.$, esc = O.esc, el = O.el;

  O.$$('.nav-item[data-view]').forEach((b) => { b.onclick = () => { closeCurrent(); O.show(b.dataset.view); O.closeSide(); }; });
  function closeCurrent() { O.views[O.view]?.close?.(); }
  $('#menu-btn').onclick = () => ($('#side').classList.contains('open') ? O.closeSide() : O.openSide());
  $('#side-scrim').onclick = O.closeSide;
  $('#theme-btn').onclick = () => {
    const dark = document.documentElement.classList.contains('dark');
    O.setTheme(dark ? 'light' : 'dark');
  };
  O.setTheme(localStorage.getItem('omega.theme') || 'auto');

  function noteWithButton(text, label, fn) {
    const n = $('#status-note'); n.innerHTML = `${esc(text)} `;
    const b = el(`<button class="status-btn">${esc(label)}</button>`); b.onclick = fn; n.append(b);
  }
  function lockedOut(text, label, fn) {
    // Before the key is accepted, only Chat's empty screen is shown, with a clear way forward.
    O.$$('.view').forEach((s) => { s.hidden = s.id !== 'view-chat'; });
    O.Chat.render(); O.Chat.setBusy(false); noteWithButton(text, label, fn);
  }

  O.boot = async function boot() {
    let ping;
    try { ping = await (await fetch('/api/ping', { headers: O.headers() })).json(); }
    catch { lockedOut("Can't reach OMEGA.", 'Check the system', () => O.Settings.open('check')); O.setDot('bad'); return; }
    S.setup = !!ping.setup;
    if (ping.setup) { O.setDot('warn'); O.Wizard.open(); return; }
    if (!ping.key_ok) {
      O.setDot('warn');
      lockedOut(S.key ? "The saved access key doesn't fit." : 'OMEGA needs its access key.', 'Add the key', () => O.Settings.open('key'));
      if (!boot.asked) { boot.asked = true; O.Settings.open('key'); }
      return;
    }
    try {
      const [st, prefs] = await Promise.all([O.api('/api/state'), O.api('/api/prefs').catch(() => ({}))]);
      S.state = st; S.prefs = prefs; S.name = st.assistant_name;
      $('#who').textContent = `with ${st.assistant_name}`;
      $('#about').textContent = `${st.assistant_name} ${st.version ? 'v' + st.version : ''} · chat model “${O.shortModel(st.chat_model)}” · ${Object.keys(st.models).length} models${(st.vision || []).length ? ` · sees pictures: ${st.vision.map(O.shortModel).join(', ')}` : ''}`;
      if (st.training === false) delete O.views.train;
      O.Chat.setup(st);
      const hash = location.hash.slice(1), start = O.views[hash] ? hash : localStorage.getItem('omega.view') || 'chat';
      await O.show(O.views[start] ? start : 'chat');
      O.Chat.setBusy(false);
      if (st.active_run) O.Chat.watchRun(st.active_run);
      O.Settings.check({ quiet: true });
    } catch (e) {
      lockedOut(O.explain(e.message).title + '.', 'Check the system', () => O.Settings.open('check'));
    }
  };
  addEventListener('hashchange', () => { const v = location.hash.slice(1); if (O.views[v] && v !== O.view) { closeCurrent(); O.show(v); } });
  O.boot();
})();
