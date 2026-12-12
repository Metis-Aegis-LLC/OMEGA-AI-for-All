/* Compare: the same prompt to two or three models, shown blind in a shuffled order. Pick the better one,
   then the names are revealed and the tally grows. Models load one at a time, so each answer costs a swap. */
(() => {
  const O = window.O, S = O.S, $ = O.$, esc = O.esc, el = O.el, md = O.md;
  const root = $('#view-compare');
  const LETTERS = ['A', 'B', 'C'];

  async function home() {
    const st = S.state, models = Object.keys(st.models);
    const tally = await O.api('/api/compare').catch(() => ({ rounds: 0, wins: {} }));
    root.innerHTML = `<div class="page">
      <div class="card hero"><h2>Which answer is better?</h2>
        <p class="hint">One prompt goes to each model you tick. The answers come back unlabelled and shuffled; pick the better one and the names are revealed. Each model loads in turn, so this takes a little longer than a chat.</p>
        <textarea id="cmp-prompt" rows="3" placeholder="A question or task to try on each model"></textarea>
        <div class="form-grid">${models.map((m, i) => `<label class="check"><input type="checkbox" value="${esc(m)}" ${i < 2 ? 'checked' : ''}> ${esc(m)}</label>`).join('')}
          <label>Thinking <select id="cmp-think"><option value="off">Off</option><option value="low">Light</option><option value="on">Full</option></select></label></div>
        <div class="actions"><button class="btn accent" id="cmp-go">Compare</button></div></div>
      <div id="cmp-out"></div>
      ${tally.rounds ? `<div class="card"><div class="section-label">Tally · ${tally.rounds} round${tally.rounds > 1 ? 's' : ''}</div>
        ${Object.entries(tally.wins).sort((a, b) => b[1] - a[1]).map(([m, n]) => `<div class="tally-row"><span>${esc(m)}</span><div class="xpbar"><div style="width:${Math.round(100 * n / tally.rounds)}%"></div></div><span>${n}</span></div>`).join('')}</div>` : ''}</div>`;
    $('#cmp-go').onclick = run;
  }

  async function run() {
    const prompt = $('#cmp-prompt').value.trim();
    const models = O.$$('#view-compare input[type=checkbox]:checked').map((c) => c.value);
    if (!prompt) { $('#cmp-prompt').focus(); return; }
    if (models.length < 2) { O.toast('Tick at least two models.'); return; }
    const out = $('#cmp-out'), go = $('#cmp-go');
    go.disabled = true; out.innerHTML = '';
    let id = null; const cards = [];
    O.Living.set('working');
    try {
      await O.postStream('/api/compare', { prompt, models, thinking: $('#cmp-think').value }, (ev) => {
        if (ev.type === 'started') {
          id = ev.id;
          out.innerHTML = `<div class="compare-grid">${Array.from({ length: ev.count }, (_, i) => `<div class="card answer" data-slot="${i}">
            <div class="who">Answer ${LETTERS[i]}</div><div class="md"><p class="progress-note">Waiting…</p></div></div>`).join('')}</div>`;
          cards.push(...O.$$('.answer', out));
        } else if (ev.type === 'progress') cards[ev.slot].querySelector('.md').innerHTML = `<p class="progress-note">${esc(ev.text)}</p>`;
        else if (ev.type === 'answer') {
          const c = cards[ev.slot];
          c.querySelector('.md').innerHTML = ev.error ? '' : md(ev.text);
          if (ev.error) c.querySelector('.md').append(O.oopsBox(ev.error));
          c.append(el(`<p class="hint">${ev.seconds} s</p>`));
        }
      });
      cards.forEach((c, i) => {
        const b = el(`<button class="btn ghost pick">This one is better</button>`);
        b.onclick = async () => {
          const r = await O.post(`/api/compare/${id}/pick`, { slot: i });
          cards.forEach((cc, k) => { cc.querySelector('.who').textContent = `Answer ${LETTERS[k]} · ${r.models[k]}`; cc.classList.toggle('picked', k === i); cc.querySelector('.pick')?.remove(); });
          O.toast(`You picked ${r.models[i]}`);
          setTimeout(home, 2500);
        };
        c.append(b);
      });
    } catch (e) { out.replaceChildren(O.oopsBox(e.message, { retry: run })); }
    go.disabled = false; O.Living.set('compare');
  }

  O.register('compare', { title: 'Compare', mood: 'search', open: home });
})();
