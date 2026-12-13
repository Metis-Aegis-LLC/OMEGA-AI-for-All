/* Pictures: draw with the node's picture model (through the swapper, one model at a time), keep a gallery,
   and hand a picture to Chat. O.draw is shared with Chat's /draw and the lesson practice cards.
   Pictures are AI drawings, never sources: lessons label them so. */
(() => {
  const O = window.O, S = O.S, $ = O.$, esc = O.esc, el = O.el;
  const root = $('#view-pictures');
  const SIZES = [['768x768', 'Square'], ['1024x1024', 'Large square (about twice as long)'],
    ['768x1024', 'Portrait'], ['1024x768', 'Landscape'], ['512x512', 'Small (quickest)']];
  const P = { busy: false, last: '' };
  /** The picture model to use: the one last picked on the Pictures page, else the default. */
  O.pictureModel = () => {
    const all = S.state?.image_models || {}, pick = localStorage.getItem('omega.picmodel');
    return pick && pick in all ? pick : S.state?.image_model;
  };
  const src = (d) => `/api/images/${d.id}.png${O.keyQ()}`;

  /** Draw one picture. Resolves to the saved picture. While it draws, the chat model is unloaded. */
  O.draw = async (prompt, opts = {}) => {
    if (!S.state?.image_model) throw new Error('No picture model is set up (image_model in config.yaml).');
    if (P.busy) throw new Error('Already drawing a picture; this one can start when it finishes.');
    P.busy = true; O.Living.set('working');
    try { return await O.post('/api/images', { prompt, size: opts.size, model: opts.model || O.pictureModel(), source: opts.source }); }
    finally { P.busy = false; if (O.view === 'pictures') O.Living.set('learn'); }
  };
  O.pictureUrl = src;

  /** A ticking "Drawing… 0:42" line; returns a function that stops it. */
  O.drawTicker = (node, what = 'Drawing') => {
    const t0 = Date.now();
    const tick = () => { const s = Math.round((Date.now() - t0) / 1000); node.textContent = `${what}… ${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
    tick(); const h = setInterval(tick, 1000);
    return () => clearInterval(h);
  };

  async function home() {
    if (!S.state?.image_model) {
      root.innerHTML = `<div class="page"><div class="card hero"><h2>Pictures</h2>
        <p>No picture model is set up yet. Add one to the swapper (an OpenAI-style image server such as stable-diffusion.cpp's
        <code>sd-server</code>) and name it in <code>config.yaml</code> as <code>image_model</code>.</p></div></div>`;
      return;
    }
    const list = await O.api('/api/images').catch(() => []);
    const size = localStorage.getItem('omega.picsize') || S.state.image_size || '768x768';
    const models = Object.entries(S.state.image_models || {});
    root.innerHTML = `<div class="page">
      <div class="card hero"><h2>Draw a picture</h2>
        <p class="hint">Drawn here on the node. While it draws, the chat model steps aside; your next chat brings it back (about 15 seconds).</p>
        <textarea id="p-prompt" rows="3" placeholder="Describe it: what's in it, where, the light, the style. e.g. a ginger cat floating in the space station, Earth in the window">${esc(P.last)}</textarea>
        <div class="actions">${models.length > 1 ? `<select id="p-model" aria-label="Picture model">${models.map(([n, d]) =>
            `<option value="${esc(n)}" ${n === O.pictureModel() ? 'selected' : ''}>${esc(d || n)}</option>`).join('')}</select>` : ''}
          <select id="p-size" aria-label="Size">${SIZES.map(([v, label]) => `<option value="${v}" ${v === size ? 'selected' : ''}>${label}</option>`).join('')}</select>
          <button class="btn accent" id="p-go">Draw</button><span class="progress-note" id="p-note"></span></div></div>
      <div class="gal-grid">${list.map((d) => `<button class="gal" data-id="${d.id}" title="${esc(d.prompt)}">
        <img src="${src(d)}" alt="${esc(d.prompt)}" loading="lazy"><span>${esc(d.prompt)}</span></button>`).join('')}</div>
      ${list.length ? '' : '<p class="hint center">Nothing drawn yet.</p>'}</div>`;
    $('#p-size').onchange = (e) => localStorage.setItem('omega.picsize', e.target.value);
    if ($('#p-model')) $('#p-model').onchange = (e) => localStorage.setItem('omega.picmodel', e.target.value);
    $('#p-go').onclick = go;
    $('#p-prompt').addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) go(); });
    O.$$('.gal', root).forEach((b) => { b.onclick = () => view(list.find((d) => d.id === b.dataset.id)); });
  }

  async function go() {
    const prompt = $('#p-prompt').value.trim();
    if (!prompt) { $('#p-prompt').focus(); return; }
    P.last = prompt;
    const btn = $('#p-go'), note = $('#p-note');
    btn.disabled = true;
    const stop = O.drawTicker(note);
    try {
      const d = await O.draw(prompt, { size: $('#p-size').value, model: $('#p-model')?.value });
      stop(); P.last = '';
      if (O.view === 'pictures') { await home(); view(d); }
      else O.toast('Your picture is ready in Pictures.', 5000);
    } catch (e) {
      stop(); btn.disabled = false; note.textContent = '';
      root.querySelector('.hero').append(O.oopsBox(e.message));
    }
  }

  function view(d) {
    if (!d) return;
    const box = el(`<div class="lightbox" role="dialog" aria-modal="true" aria-label="Picture">
      <figure><img src="${src(d)}" alt="${esc(d.prompt)}">
        <figcaption><p>${esc(d.prompt)}</p><small class="hint">${esc(d.size)} · ${esc(d.model || '')} · ${d.seconds ? `${d.seconds} s · ` : ''}${O.ago(d.created)} · AI drawing</small>
          <div class="actions"><a class="btn ghost small" download="omega-${d.id}.png" href="${src(d)}">Download</a>
            <button class="btn ghost small" data-a="chat">Use in chat</button><button class="btn ghost small" data-a="again">Draw again</button>
            <button class="btn ghost small" data-a="del">Delete</button><div class="spacer"></div><button class="btn accent small" data-a="close">Close</button></div></figcaption></figure></div>`);
    const close = () => { box.remove(); removeEventListener('keydown', esc_); };
    const esc_ = (e) => { if (e.key === 'Escape') close(); };
    addEventListener('keydown', esc_);
    box.onclick = (e) => { if (e.target === box) close(); };
    box.querySelector('[data-a=close]').onclick = close;
    box.querySelector('[data-a=again]').onclick = () => { close(); P.last = d.prompt; home().then(() => $('#p-prompt')?.focus()); };
    box.querySelector('[data-a=chat]').onclick = async () => {
      try {
        const r = await fetch(src(d)); if (!r.ok) throw new Error(`HTTP ${r.status}`);
        close(); await O.chatAttach(await r.blob(), `picture-${d.id}.png`);
      } catch (e) { O.toast(O.explain(e.message).title, 4000); }
    };
    box.querySelector('[data-a=del]').onclick = async () => {
      if (!confirm('Delete this picture?')) return;
      await O.api(`/api/images/${d.id}`, { method: 'DELETE' }); close(); home();
    };
    document.body.append(box);
    box.querySelector('[data-a=close]').focus();
  }

  O.register('pictures', { title: 'Pictures', mood: 'learn', open: home });
})();
