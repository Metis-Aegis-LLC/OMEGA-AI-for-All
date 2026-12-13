/* Learn: Pŷr's lessons. Ask → cited lesson → you check every citation → cooldown → recall quiz → re-teach,
   corrections → a seed for later. Language lessons add Wiktionary and Tatoeba and a Say it practice card. */
(() => {
  const O = window.O, S = O.S, $ = O.$, esc = O.esc, el = O.el, md = O.md;
  const root = $('#view-learn');
  const Lr = { lesson: null, langs: null, timer: null, hears: {} };
  const STAGE = {
    writing: 'Being written', needs_check: 'Check the citations', cooldown: 'Cooling down', quiz_ready: 'Quiz ready',
    quiz_open: 'Quiz in progress', reteach: 'Re-teach', correction: 'Corrections', seed_pending: 'Plant the seed', done: 'Done',
  };
  const VERDICT_NOTE = { ok: '', weak: 'Few of its words are in the passage: read closely.', number_missing: 'A number in it is not in the passage.',
    invalid: 'It cites a passage that does not exist.' };

  async function langs() { return (Lr.langs ||= await O.api('/api/learn/languages')); }

  // ---- home: new lesson + recent ------------------------------------------------------------------
  async function home() {
    clearInterval(Lr.timer); Lr.lesson = null;
    const L = await langs(), p = S.prefs;
    const [tl, nl] = (p.language || 'es>en').split('>');
    const opt = (list, v) => list.map((x) => `<option value="${x.code ?? x.value}" ${String(x.code ?? x.value) === String(v) ? 'selected' : ''}>${esc(x.name ?? x.label)}</option>`).join('');
    root.innerHTML = `<div class="page">
      <div class="card hero">
        <h2>What do you want to learn?</h2>
        <p class="hint">OMEGA finds sources first, then teaches only from them. Every claim carries a citation you check yourself. A recall quiz comes later, after a gap, because that's what makes it stick.</p>
        <textarea id="l-topic" rows="2" placeholder="e.g. why the sky is blue, how vaccines train the immune system, ordering food in a café"></textarea>
        <details class="more"><summary>Add your own guess first (optional)</summary>
          <textarea id="l-prior" rows="2" placeholder="What do you think the answer is? The lesson starts by saying which parts are right."></textarea></details>
        <div class="form-grid">
          <label>Teach at the level of <select id="l-grade">${opt(L.grades, p.grade)}</select></label>
          <label class="check"><input type="checkbox" id="l-lang"> Language lesson</label>
          <label class="lang-only">I'm learning <select id="l-target">${opt(L.languages, tl)}</select></label>
          <label class="lang-only">I speak <select id="l-native">${opt(L.languages, nl)}</select></label>
        </div>
        <div class="actions"><button class="btn accent" id="l-go">Teach me</button></div>
        <div id="l-progress"></div>
      </div>
      <div id="l-recent"></div>
    </div>`;
    const langBox = $('#l-lang'), sync = () => O.$$('.lang-only', root).forEach((x) => { x.hidden = !langBox.checked; });
    langBox.onchange = sync; sync();
    $('#l-go').onclick = create;
    $('#l-topic').addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); create(); } });
    const recent = await O.api('/api/learn/lessons').catch(() => []);
    if (recent.length) {
      $('#l-recent').innerHTML = `<div class="section-label">Your lessons</div><div class="tiles">${recent.slice(0, 12).map((l) => `
        <button class="tile" data-id="${l.id}"><strong>${esc(l.title || l.topic)}</strong>
          <span class="pill ${l.stage === 'quiz_ready' ? 'good' : l.stage === 'done' ? 'purple' : ''}">${esc(STAGE[l.stage] || l.stage)}</span>
          <small>${O.ago(l.updated)}${l.language ? ' · ' + esc(l.language.replace('>', ' from ')) : ''}</small></button>`).join('')}</div>`;
      O.$$('.tile', root).forEach((b) => { b.onclick = () => openLesson(b.dataset.id); });
    }
    $('#l-topic').focus();
  }

  async function create() {
    const topic = $('#l-topic').value.trim();
    if (topic.length < 3) { $('#l-topic').focus(); return; }
    const language = $('#l-lang').checked ? `${$('#l-target').value}>${$('#l-native').value}` : null;
    if (language && language.split('>')[0] === language.split('>')[1]) { O.toast('Pick two different languages.'); return; }
    const box = $('#l-progress'), go = $('#l-go');
    go.disabled = true; box.innerHTML = '<p class="progress-note">Starting…</p>';
    O.Living.set('working');
    let id = null;
    try {
      await O.postStream('/api/learn/lessons', { topic, prior: $('#l-prior').value, grade: +$('#l-grade').value, language }, (ev) => {
        if (ev.type === 'started') id = ev.id;
        else if (ev.type === 'progress') box.innerHTML = `<p class="progress-note">${esc(ev.text)}…</p>`;
        else if (ev.type === 'error') throw new Error(ev.text);
        else if (ev.type === 'lesson') { Lr.lesson = ev.lesson; }
      });
      O.Living.set('learn');
      if (Lr.lesson) { O.refreshList(); renderLesson(); }
    } catch (e) {
      O.Living.set('learn'); go.disabled = false;
      box.replaceChildren(O.oopsBox(e.message, { retry: create }));
      if (id) O.refreshList();
    }
  }

  async function openLesson(id) {
    try { Lr.lesson = await O.api(`/api/learn/lessons/${id}`); renderLesson(); O.refreshList(); }
    catch (e) { root.replaceChildren(O.oopsBox(e.message)); }
  }

  // ---- one lesson ---------------------------------------------------------------------------------------
  async function act(path, body, btn) {
    if (btn) { btn.disabled = true; btn.dataset.label = btn.textContent; btn.textContent = 'Working…'; }
    O.Living.set('working');
    try { Lr.lesson = await O.post(`/api/learn/lessons/${Lr.lesson.id}/${path}`, body); renderLesson(); O.refreshList(); return true; }
    catch (e) {
      if (btn) { btn.disabled = false; btn.textContent = btn.dataset.label; btn.after(O.oopsBox(e.message)); }
      else O.toast(O.explain(e.message).title);
      return false;
    } finally { O.Living.set('learn'); }
  }

  function renderLesson() {
    clearInterval(Lr.timer);
    const l = Lr.lesson, st = l.stage, quiz = st === 'quiz_open';
    if (l.status === 'no_sources' || l.status === 'failed') {
      root.innerHTML = `<div class="page"><div class="card"><h2>${esc(l.title || l.topic)}</h2></div></div>`;
      root.querySelector('.card').append(O.oopsBox(l.error || 'The lesson could not be written.', { retry: () => { home().then(() => { $('#l-topic').value = l.topic; }); } }));
      return;
    }
    const spec = l.speculation;
    root.innerHTML = `<div class="page lesson">
      <div class="card">
        <div class="lesson-head"><div><div class="kicker">${esc(STAGE[st] || st)}</div><h2>${esc(l.title || l.topic)}</h2>
          <p class="hint">${esc(l.topic)}</p></div><div class="spacer"></div>
          <div class="pills">${l.grade >= 0 ? `<span class="pill purple">${esc(l.grade_label)}</span>` : ''}
            ${l.language_names?.length ? `<span class="pill purple">${esc(l.language_names[0])} · from ${esc(l.language_names[1])}</span>` : ''}
            ${spec ? `<span class="pill ${spec.level === 'settled' ? 'good' : spec.level === 'speculative' ? 'bad' : 'warn'}" title="${esc(spec.reason)}">${esc(spec.level)}</span>` : ''}
            <button class="mini" id="l-hear">🔊 Hear it</button><button class="mini" id="l-del" title="Delete this lesson">Delete</button></div></div>
        ${quiz ? '<p class="progress-note">The lesson is hidden while you answer: recalling it yourself is what makes it stick.</p>' : `
        ${l.images?.length ? `<div class="pics">${l.images.map((im) => `<a class="pic" href="${esc(im.page)}" target="_blank" rel="noopener" title="${esc(im.caption)}">
          <img src="${esc(im.url)}" alt="${esc(im.caption)}" loading="lazy"><small>${esc(im.caption.slice(0, 90))}<br>${esc(im.author)} · ${esc(im.license)}</small></a>`).join('')}</div>
          <p class="hint small-print">Pictures from the cited Wikipedia articles, freely licensed, via Wikimedia Commons. Illustrations, not sources.</p>` : ''}
        <div class="md lesson-text">${md(l.text.split(/^## Say it/m)[0])}</div>
        ${l.chart ? O.chartSvg(l.chart) : ''}
        ${spec?.reason ? `<p class="progress-note">Speculation: ${esc(spec.level)} — ${esc(spec.reason)}</p>` : ''}`}
      </div>
      ${!quiz && l.practice?.length ? practiceCard(l) : ''}
      <div id="l-stage"></div>
      ${l.reteach && !quiz ? `<div class="card"><div class="section-label">Re-teach</div><div class="md">${md(l.reteach)}</div></div>` : ''}
      ${l.seed ? seedCard(l.seed) : ''}
      ${!quiz ? `<div class="card"><div class="section-label">Sources (${l.passages.length})</div>${O.sourcesHtml(l.passages)}
        ${(l.notes || []).length ? `<details class="more"><summary>How they were found</summary>${l.notes.map((n) => `<p class="hint">${esc(n)}</p>`).join('')}</details>` : ''}</div>` : ''}
      ${!quiz ? `<div class="card notes-card"><div class="section-label">Your notes</div>
        <textarea id="l-notes" rows="4" placeholder="Notes for this lesson. They stay on the node, are never sent to the model, and close during the quiz.">${esc(l.notes_text || '')}</textarea>
        <p class="hint" id="l-notes-state"></p></div>` : ''}
    </div>`;
    O.wireSources(root);
    $('#l-del').onclick = async () => { if (!confirm('Delete this lesson and its quiz history?')) return; await O.api(`/api/learn/lessons/${l.id}`, { method: 'DELETE' }); O.refreshList(); home(); };
    const hb = $('#l-hear');
    hb.onclick = async () => {
      if (hb.dataset.on) { O.Speech.stop(); return; }
      hb.dataset.on = 1; hb.textContent = '■ Stop';
      try { await O.Speech.speak(l.text.split(/^## (Check it yourself|Say it)/m)[0], { lang: l.language ? l.language.split('>')[1] : 'en' }); }
      catch (e) { O.toast(O.explain(e.message).title); }
      delete hb.dataset.on; hb.textContent = '🔊 Hear it';
    };
    const notes = $('#l-notes');
    if (notes) {
      let t;
      notes.oninput = () => { clearTimeout(t); $('#l-notes-state').textContent = 'Saving…'; t = setTimeout(async () => {
        try { await O.api(`/api/learn/lessons/${l.id}/notes`, { method: 'PUT', body: JSON.stringify({ text: notes.value }) }); $('#l-notes-state').textContent = 'Saved'; }
        catch (e) { $('#l-notes-state').textContent = O.explain(e.message).title; } }, 700); };
    }
    if (l.practice?.length && !quiz) wirePractice(l);
    stagePanel(l);
  }

  function seedCard(seed) {
    return `<div class="card seed"><div class="section-label">🌰 Your seed</div>
      <p class="hint">Targets to test yourself on later, with no answers on purpose. Try to explain each one from memory.</p>
      <ol>${seed.targets.map((t) => `<li>${esc(t)}</li>`).join('')}</ol>${seed.analogy ? `<p class="hint">Explained through: ${esc(seed.analogy)}</p>` : ''}</div>`;
  }

  // ---- Say it practice card ---------------------------------------------------------------------------
  function practiceCard(l) {
    return `<div class="card practice"><div class="section-label">Say it</div>
      <p class="hint">Hear each phrase (it slows down each time you press again), then say it. Words turn green when they're heard. It works best somewhere quiet.</p>
      ${l.practice.map((p, i) => `<div class="phrase" data-i="${i}"><div class="ph"><strong class="say">${esc(p.text)}</strong><small>${esc(p.meaning)}</small><div class="heard"></div></div>
        <button class="mini hear">🔊 Hear</button><button class="mini say-btn">🎤 Say</button>
        ${S.state?.image_model ? '<button class="mini pic-btn" title="Draw a picture of this phrase\'s meaning, as a flashcard">🎨 Picture</button>' : ''}
        <div class="ph-pic"></div></div>`).join('')}</div>`;
  }
  function wirePractice(l) {
    const [target] = (l.language || 'en>en').split('>');
    const showPic = (row, d) => {
      row.querySelector('.ph-pic').innerHTML = `<figure><img src="${O.pictureUrl(d)}" alt="${esc(l.practice[+row.dataset.i].meaning)}" loading="lazy">
        <figcaption class="hint">AI drawing, not a source</figcaption></figure>`;
    };
    if (S.state?.image_model) {
      O.api(`/api/images?lesson=${encodeURIComponent(l.id)}`).then((pics) => {
        [...pics].reverse().forEach((d) => { const row = root.querySelector(`.phrase[data-i="${d.source?.phrase}"]`); if (row) showPic(row, d); });
      }).catch(() => {});
    }
    O.$$('.phrase', root).forEach((row) => {
      const p = l.practice[+row.dataset.i];
      row.querySelector('.hear').onclick = async (e) => {
        const n = (Lr.hears[p.text] = (Lr.hears[p.text] || 0) + 1);
        const speed = [0.85, 0.65, 0.5][Math.min(2, n - 1)];
        e.target.disabled = true;
        try { await O.Speech.speak(p.text, { lang: target, speed }); e.target.textContent = '🔊 Slower'; }
        catch (err) { O.toast(O.explain(err.message).title, 4000); }
        e.target.disabled = false;
      };
      const picBtn = row.querySelector('.pic-btn');
      if (picBtn) picBtn.onclick = async () => {
        picBtn.disabled = true;
        const stop = O.drawTicker(picBtn, '🎨');
        try {
          showPic(row, await O.draw(`A clear, friendly illustration of this everyday scene: ${p.meaning}. No text, no letters, no words anywhere in the picture.`,
            { source: { lesson: l.id, phrase: row.dataset.i } }));
        } catch (err) { row.querySelector('.ph-pic').replaceChildren(O.oopsBox(err.message)); }
        stop(); picBtn.disabled = false; picBtn.textContent = '🎨 Again';
      };
      row.querySelector('.say-btn').onclick = async (e) => {
        if (!O.Speech.micOk()) { O.toast(O.Speech.micWhy(), 7000); return; }
        const b = e.target, out = row.querySelector('.heard');
        b.classList.add('rec'); b.textContent = '● Listening'; out.textContent = '';
        try {
          const r = await O.Speech.hear({ target: p.text, lang: target, silenceMs: 900, maxMs: 12000, idleMs: 8000 });
          if (!r) out.innerHTML = '<span class="hint">Nothing heard. Press Say, then speak.</span>';
          else out.innerHTML = r.words.map((w) => `<span class="${w.heard ? 'ok' : 'miss'}">${esc(w.word)}</span>`).join(' ') +
            ` <span class="pill ${r.score >= 80 ? 'good' : r.score >= 50 ? 'warn' : 'bad'}">${r.score}%</span><small class="hint"> heard: “${esc(r.text)}”</small>`;
        } catch (err) { out.replaceChildren(O.oopsBox(err.message)); }
        b.classList.remove('rec'); b.textContent = '🎤 Say';
      };
    });
  }

  // ---- the stage panel: check, cooldown, quiz, results, re-teach, corrections, seed ----------------------
  function stagePanel(l) {
    const box = $('#l-stage'), st = l.stage;
    const lastAttempt = (l.attempts || []).filter((a) => !a.pending).slice(-1)[0];
    if (st === 'needs_check') return checkPanel(l, box);
    if (st === 'cooldown') {
      box.innerHTML = `<div class="card"><div class="section-label">Quiz</div><p>The quiz opens in <strong id="l-left"></strong>. The gap is part of how this works: recalling after a break is what makes it stick.</p>
        ${notesReview(l)}<button class="mini" id="l-skip">Skip the wait (not recommended)</button></div>`;
      const tick = () => {
        const s = Math.max(0, Math.round(l.quiz_at - Date.now() / 1000));
        if (!s) { clearInterval(Lr.timer); openLesson(l.id); return; }
        $('#l-left').textContent = s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.floor(s % 3600 / 60)} min` : s >= 60 ? `${Math.ceil(s / 60)} min` : `${s} s`;
      };
      tick(); Lr.timer = setInterval(tick, 1000);
      $('#l-skip').onclick = (e) => act('quiz', { now: true }, e.target);
      return;
    }
    if (st === 'quiz_ready') {
      box.innerHTML = `<div class="card"><div class="section-label">Quiz</div><p>Five recall questions. No multiple choice: write what you remember, in your own words. Four right passes.</p>
        ${notesReview(l)}<div class="actions"><button class="btn accent" id="l-quiz">Take the quiz</button></div></div>`;
      $('#l-quiz').onclick = (e) => act('quiz', {}, e.target);
      if (lastAttempt) box.prepend(resultsCard(lastAttempt));
      return;
    }
    if (st === 'quiz_open') {
      const att = l.attempts[l.attempts.length - 1];
      box.innerHTML = `<div class="card quiz"><div class="section-label">Quiz · answer from memory</div>
        ${att.items.map((q, i) => `<div class="q"><p><strong>${i + 1}.</strong> ${esc(q.question)}</p><textarea rows="3" data-i="${i}" placeholder="Your answer"></textarea></div>`).join('')}
        <div class="actions"><button class="btn accent" id="l-submit">Hand it in</button></div></div>`;
      $('#l-submit').onclick = (e) => {
        const answers = O.$$('.quiz textarea', root).map((t) => t.value);
        if (answers.filter((a) => a.trim()).length < answers.length && !confirm('Some answers are blank. Hand it in anyway?')) return;
        act('answers', { answers }, e.target);
      };
      return;
    }
    if (lastAttempt) box.append(resultsCard(lastAttempt));
    if (st === 'reteach') {
      box.append(el(`<div class="card"><p>Not this time: ${score(lastAttempt)} of 5, and 4 pass. The tutor will re-teach what you missed from a different angle, then a new quiz comes after the wait.</p>
        <div class="actions"><button class="btn accent" id="l-reteach">Re-teach me</button></div></div>`));
      $('#l-reteach').onclick = (e) => act('reteach', {}, e.target);
    } else if (st === 'correction') {
      const todo = lastAttempt.items.filter((i) => !i.correct && !i.correction_accepted);
      box.append(el(`<div class="card"><div class="section-label">Corrections</div><p>Passed. Now fix the ${todo.length === 1 ? 'one you missed' : `${todo.length} you missed`}: read the feedback and write a corrected answer.</p>
        ${todo.map((q, k) => `<div class="q"><p><strong>${esc(q.question)}</strong></p>${q.correction_feedback ? `<p class="hint">Last try: ${esc(q.correction_feedback)}</p>` : ''}<textarea rows="3" data-k="${k}" placeholder="Corrected answer"></textarea></div>`).join('')}
        <div class="actions"><button class="btn accent" id="l-correct">Check my corrections</button></div></div>`));
      $('#l-correct').onclick = (e) => act('corrections', { corrections: Object.fromEntries(O.$$('textarea[data-k]', root).map((t) => [t.dataset.k, t.value])) }, e.target);
    } else if (st === 'seed_pending') {
      box.append(el(`<div class="card"><p>All done with this lesson's quiz. Plant its seed: a short list of targets to test yourself on later, without the answers.</p>
        <div class="actions"><button class="btn accent" id="l-seed">Plant the seed</button></div></div>`));
      $('#l-seed').onclick = (e) => act('seed', {}, e.target);
    }
  }
  const score = (a) => a.items.filter((i) => i.correct).length;
  function resultsCard(a) {
    return el(`<div class="card"><div class="section-label">Last quiz · ${score(a)} of ${a.items.length}</div>
      ${a.items.map((q, i) => `<div class="result-q ${q.correct ? 'ok' : q.correction_accepted ? 'fixed' : 'miss'}"><p><strong>${i + 1}. ${esc(q.question)}</strong></p>
        <p class="hint">You: ${esc(q.answer || '(blank)')}</p><div class="md">${md(q.feedback || '')}</div>
        ${q.correction ? `<p class="hint">Correction: ${esc(q.correction)} — ${q.correction_accepted ? 'accepted' : 'not yet'}${q.correction_feedback ? `: ${esc(q.correction_feedback)}` : ''}</p>` : ''}</div>`).join('')}</div>`);
  }
  function notesReview(l) {
    return l.notes_text?.trim() ? `<div class="review"><div class="section-label">Review your notes</div><div class="md">${md(l.notes_text)}</div>
      <p class="hint">Your notes close when the quiz starts.</p></div>` : '';
  }

  function checkPanel(l, box) {
    const cited = l.claims.map((c, i) => ({ ...c, i })).filter((c) => c.kind === 'cited');
    const by = Object.fromEntries(l.passages.map((p) => [p.id, p]));
    const verdicts = Object.fromEntries(cited.filter((c) => c.user).map((c) => [c.i, c.user]));
    box.innerHTML = `<div class="card check"><div class="section-label">Check it yourself</div>
      <p>Open each cited claim's passage and say whether it really says that. This is the heart of it: you, not the model, decide what's true. <span class="pill" id="l-count"></span></p>
      ${cited.map((c) => `<div class="claim" data-i="${c.i}"><p class="ct">${esc(c.text)}</p>
        ${c.check && VERDICT_NOTE[c.check.verdict] ? `<p class="hint warn-text">⚠ ${esc(VERDICT_NOTE[c.check.verdict])}${c.check.missing_numbers?.length ? ` (${esc(c.check.missing_numbers.join(', '))})` : ''}</p>` : ''}
        <details><summary>${c.source_ids.map((s) => esc(s)).join(' · ')}: read the passage</summary>${c.source_ids.map((s) => by[s] ? `<blockquote><strong>${esc(by[s].title)}</strong> · ${esc(by[s].detail)}<br>${esc(by[s].text)}</blockquote>` : '').join('')}</details>
        <div class="verdict"><button class="mini v-yes">✓ Matches</button><button class="mini v-no">✗ Doesn't match</button></div></div>`).join('')}
      <div class="form-grid"><label>Then wait before the quiz <select id="l-cool">${[0, 30, 60, 180, 480, 1440].map((m) =>
        `<option value="${m}" ${m === +S.prefs.cooldown_minutes ? 'selected' : ''}>${m ? (m < 60 ? `${m} minutes` : m < 1440 ? `${m / 60} hour${m > 60 ? 's' : ''}` : 'a day') : 'no wait'}</option>`).join('')}</select></label></div>
      <div class="actions"><button class="btn accent" id="l-finish">Finish the check</button></div></div>`;
    const paint = () => {
      O.$$('.claim', box).forEach((c) => { const v = verdicts[c.dataset.i]; c.classList.toggle('yes', v === 'yes'); c.classList.toggle('no', v === 'no'); });
      $('#l-count').textContent = `${Object.keys(verdicts).length} of ${cited.length} checked`;
      $('#l-finish').disabled = Object.keys(verdicts).length < cited.length;
    };
    O.$$('.claim', box).forEach((c) => {
      c.querySelector('.v-yes').onclick = () => { verdicts[c.dataset.i] = 'yes'; paint(); };
      c.querySelector('.v-no').onclick = () => { verdicts[c.dataset.i] = 'no'; paint(); };
    });
    $('#l-finish').onclick = (e) => act('check', { verdicts, finish: true, cooldown_minutes: +$('#l-cool').value }, e.target).then((ok) => ok && O.toast('Checked. The quiz opens after the wait.'));
    paint();
    if (!cited.length) box.querySelector('p').textContent = 'This lesson has no cited claims to check.';
  }

  // ---- progress ------------------------------------------------------------------------------------------
  async function progressView() {
    clearInterval(Lr.timer);
    const p = await O.api('/api/learn/progress');
    const span = Math.max(1, p.next_level - p.level_start), into = p.xp - p.level_start;
    root.innerHTML = `<div class="page"><div class="card hero">
      <div class="kicker">Level ${p.level}</div><h2>${esc(p.title)}</h2>
      <div class="xpbar"><div style="width:${Math.round(100 * into / span)}%"></div></div>
      <p class="hint">${p.xp} XP · ${p.next_level - p.xp} to level ${p.level + 1} · ${p.lessons} lessons, ${p.verified} checked, ${p.seeds} seeds. XP rewards finishing checks and quizzes, never a particular answer.</p></div>
      <div class="card"><div class="section-label">Badges</div><div class="badges">${p.badges.map((b) => `<div class="badge ${b.unlocked ? 'on' : ''}" title="${esc(b.how)}">
        <span class="b-icon">${b.unlocked ? b.icon : '🔒'}</span><strong>${esc(b.name)}</strong><small>${esc(b.how)}</small></div>`).join('')}</div></div>
      ${p.recent.length ? `<div class="card"><div class="section-label">Recent</div>${p.recent.map((e) => `<p class="hint">+${e.xp} XP · ${esc(e.label)} · ${O.ago(e.at)}</p>`).join('')}</div>` : ''}</div>`;
  }

  $('#learn-new-btn').onclick = () => home();
  $('#learn-progress-btn').onclick = () => progressView();

  O.register('learn', {
    title: 'Learn', listTitle: 'Lessons', newLabel: '＋ New lesson', emptyList: 'No lessons yet.', mood: 'learn',
    onNew: () => home(),
    async open(arg) { if (arg) return openLesson(arg); if (Lr.lesson) return renderLesson(); return home(); },
    async list() {
      const all = await O.api('/api/learn/lessons');
      return all.map((l) => ({ title: l.title || l.topic, sub: `${STAGE[l.stage] || l.stage} · ${O.ago(l.updated)}`, active: Lr.lesson?.id === l.id,
        open: () => openLesson(l.id) }));
    },
  });
})();
