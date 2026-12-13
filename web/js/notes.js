/* Notes & tasks: Markdown notes with AI help (tidy, summarise, continue, find to-dos), a task list, and a calendar
   of due tasks and lesson quizzes that exports to an .ics file. */
(() => {
  const O = window.O, $ = O.$, esc = O.esc, el = O.el, md = O.md;
  const root = $('#view-notes');
  const N = { note: null, tab: 'notes', timer: null, month: null, day: null };
  const tabs = (on) => `<div class="tabs">${[['notes', 'Notes'], ['tasks', 'Tasks'], ['calendar', 'Calendar']]
    .map(([k, label]) => `<button data-tab="${k}" class="${k === on ? 'on' : ''}">${label}</button>`).join('')}</div>`;
  const wireTabs = () => O.$$('.tabs button', root).forEach((b) => { b.onclick = () => { N.tab = b.dataset.tab; render(); }; });
  const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

  async function openNote(id) {
    N.tab = 'notes';
    N.note = id ? await O.api(`/api/notes/${id}`) : { text: '' };
    render();
    O.refreshList();
  }

  function render() {
    if (N.tab === 'tasks') return tasks();
    if (N.tab === 'calendar') return calendar();
    const n = N.note || { text: '' };
    root.innerHTML = `<div class="page">${tabs('notes')}
      <div class="card note-ed">
        <div class="note-bar"><span class="hint" id="n-state">${n.id ? 'Saved' : 'New note'}</span><div class="spacer"></div>
          <button class="mini" data-a="tidy">✨ Tidy</button><button class="mini" data-a="summarize">Summarise</button>
          <button class="mini" data-a="continue">Continue</button><button class="mini" data-a="todos">Find to-dos</button>
          <button class="mini" id="n-preview">Preview</button>${n.id ? '<button class="mini" id="n-del">Delete</button>' : ''}</div>
        <textarea id="n-text" placeholder="# Title\n\nWrite in Markdown. Saved on the node as you type.">${esc(n.text)}</textarea>
        <div class="md note-preview" id="n-view" hidden></div>
        <div id="n-ai"></div></div></div>`;
    wireTabs();
    const ta = $('#n-text');
    ta.oninput = () => { clearTimeout(N.timer); $('#n-state').textContent = 'Saving…'; N.timer = setTimeout(save, 700); };
    $('#n-preview').onclick = (e) => {
      const v = $('#n-view'), showing = !v.hidden;
      v.hidden = showing; ta.hidden = !showing; e.target.textContent = showing ? 'Preview' : 'Edit';
      if (!showing) v.innerHTML = md(ta.value);
    };
    if (n.id) $('#n-del').onclick = async () => { if (!confirm('Delete this note?')) return; await O.api(`/api/notes/${n.id}`, { method: 'DELETE' }); N.note = null; O.refreshList(); openNote(null); };
    O.$$('[data-a]', root).forEach((b) => { b.onclick = () => assist(b.dataset.a, b); });
    ta.focus();
  }

  async function save() {
    const text = $('#n-text').value;
    try {
      N.note = await O.post('/api/notes', { id: N.note?.id, text });
      $('#n-state').textContent = 'Saved'; O.refreshList();
    } catch (e) { $('#n-state').textContent = O.explain(e.message).title; }
  }

  async function assist(action, btn) {
    const text = $('#n-text').value;
    if (!text.trim()) { O.toast('Write something first.'); return; }
    const box = $('#n-ai'); btn.disabled = true;
    box.innerHTML = '<p class="progress-note">Asking the model…</p>';
    try {
      const r = await O.post('/api/notes/assist', { action, text });
      box.innerHTML = `<div class="ai-out"><div class="section-label">Suggestion</div><div class="md">${md(r.text)}</div><div class="actions"></div></div>`;
      const acts = box.querySelector('.actions');
      const add = (label, fn) => { const b = el(`<button class="btn ghost small">${label}</button>`); b.onclick = fn; acts.append(b); };
      if (action === 'tidy') add('Replace the note', () => { $('#n-text').value = r.text; save(); box.innerHTML = ''; });
      if (action === 'continue') add('Add to the note', () => { $('#n-text').value = text.trimEnd() + '\n\n' + r.text; save(); box.innerHTML = ''; });
      if (action === 'summarize') add('Add at the top', () => { $('#n-text').value = '## Summary\n' + r.text + '\n\n' + text; save(); box.innerHTML = ''; });
      if (action === 'todos' && !/\(none\)/.test(r.text)) add('Add them to Tasks', async () => {
        const items = r.text.split('\n').map((l) => l.replace(/^\s*[-*•]\s*(\[ \]\s*)?/, '').trim()).filter(Boolean);
        for (const t of items) await O.post('/api/tasks', { title: t });
        O.toast(`${items.length} task${items.length > 1 ? 's' : ''} added`); box.innerHTML = '';
      });
      add('Dismiss', () => { box.innerHTML = ''; });
    } catch (e) { box.replaceChildren(O.oopsBox(e.message)); }
    btn.disabled = false;
  }

  async function tasks() {
    const list = await O.api('/api/tasks');
    const today = iso(new Date());
    root.innerHTML = `<div class="page">${tabs('tasks')}
      <div class="card"><div class="task-add"><input id="t-title" placeholder="Add a task"><input id="t-due" type="date"><button class="btn accent small" id="t-add">Add</button></div>
      <div class="tasks">${list.map((t) => `<div class="task ${t.done ? 'done' : ''} ${!t.done && t.due && t.due < today ? 'late' : ''}" data-id="${t.id}">
        <input type="checkbox" ${t.done ? 'checked' : ''} aria-label="Done"><span class="tt">${esc(t.title)}</span>
        ${t.due ? `<span class="pill ${!t.done && t.due < today ? 'bad' : t.due === today ? 'warn' : ''}">${t.due === today ? 'today' : esc(t.due)}</span>` : ''}
        <button class="mini del" aria-label="Delete">✕</button></div>`).join('') || '<p class="hint">No tasks. Add one above, or use “Find to-dos” on a note.</p>'}</div></div></div>`;
    wireTabs();
    const add = async () => {
      const title = $('#t-title').value.trim(); if (!title) return;
      await O.post('/api/tasks', { title, due: $('#t-due').value }); tasks();
    };
    $('#t-add').onclick = add; $('#t-title').addEventListener('keydown', (e) => { if (e.key === 'Enter') add(); });
    O.$$('.task', root).forEach((row) => {
      row.querySelector('input').onchange = async (e) => { await O.post('/api/tasks', { id: row.dataset.id, done: e.target.checked }); tasks(); };
      row.querySelector('.del').onclick = async () => { await O.api(`/api/tasks/${row.dataset.id}`, { method: 'DELETE' }); tasks(); };
    });
    $('#t-title').focus();
  }

  async function calendar() {
    const [list, lessons] = await Promise.all([O.api('/api/tasks'), O.api('/api/learn/lessons').catch(() => [])]);
    const now = new Date(), today = iso(now);
    const m = N.month || new Date(now.getFullYear(), now.getMonth(), 1);
    N.month = m; N.day = N.day || today;
    const byDay = {};
    const put = (day, item) => (byDay[day] = byDay[day] || []).push(item);
    list.filter((t) => t.due).forEach((t) => put(t.due, { kind: 'task', t }));
    lessons.filter((l) => l.quiz_at && ['cooldown', 'quiz_ready'].includes(l.stage))
      .forEach((l) => put(iso(new Date(l.quiz_at * 1000)), { kind: 'quiz', l }));
    const first = new Date(m.getFullYear(), m.getMonth(), 1), lead = (first.getDay() + 6) % 7;  // weeks start on Monday
    const days = new Date(m.getFullYear(), m.getMonth() + 1, 0).getDate();
    const cells = [];
    for (let i = 0; i < lead; i++) cells.push('<div class="cal-cell blank"></div>');
    for (let d = 1; d <= days; d++) {
      const key = iso(new Date(m.getFullYear(), m.getMonth(), d)), items = byDay[key] || [];
      const dot = (x) => x.kind === 'quiz' ? 'quiz' : x.t.done ? 'done' : key < today ? 'late' : '';
      cells.push(`<button class="cal-cell ${key === today ? 'today' : ''} ${key === N.day ? 'sel' : ''}" data-day="${key}" aria-label="${key}, ${items.length} item${items.length === 1 ? '' : 's'}">
        <span class="cal-n">${d}</span><span class="cal-dots">${items.slice(0, 4).map((x) => `<i class="${dot(x)}"></i>`).join('')}</span></button>`);
    }
    const month = m.toLocaleDateString(undefined, { month: 'long', year: 'numeric' });
    const sel = byDay[N.day] || [];
    const nice = new Date(N.day + 'T12:00').toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' });
    const week = [...Array(7)].map((_, i) => new Date(2024, 0, 1 + i).toLocaleDateString(undefined, { weekday: 'short' }));
    const quizRow = (l) => `<div class="task quiz"><span class="cal-ico" aria-hidden="true">🕯️</span><span class="tt">Recall quiz: ${esc(l.title || l.topic)}</span>
      <span class="pill ${l.stage === 'quiz_ready' ? 'good' : ''}">${l.stage === 'quiz_ready' ? 'ready' : new Date(l.quiz_at * 1000).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })}</span>
      <button class="mini" data-lesson="${l.id}">Open</button></div>`;
    const taskRow = (t) => `<div class="task ${t.done ? 'done' : ''}" data-id="${t.id}"><input type="checkbox" ${t.done ? 'checked' : ''} aria-label="Done"><span class="tt">${esc(t.title)}</span></div>`;
    root.innerHTML = `<div class="page">${tabs('calendar')}
      <div class="card"><div class="cal-bar"><button class="mini" id="c-prev" aria-label="Previous month">‹</button>
        <h3>${esc(month)}</h3><button class="mini" id="c-next" aria-label="Next month">›</button><div class="spacer"></div>
        <button class="mini" id="c-today">Today</button>
        <button class="mini" id="c-ics" title="A calendar file with due tasks and quiz times, for your phone or another calendar">⇩ Export .ics</button></div>
        <div class="cal-grid">${week.map((w) => `<div class="cal-head">${esc(w)}</div>`).join('')}${cells.join('')}</div></div>
      <div class="card"><h3>${esc(nice)}</h3>
        <div class="tasks">${sel.map((x) => x.kind === 'quiz' ? quizRow(x.l) : taskRow(x.t)).join('') || '<p class="hint">Nothing on this day.</p>'}</div>
        <div class="task-add"><input id="c-title" placeholder="Add a task for this day"><button class="btn accent small" id="c-add">Add</button></div></div></div>`;
    wireTabs();
    const go = (k) => { N.month = new Date(m.getFullYear(), m.getMonth() + k, 1); calendar(); };
    $('#c-prev').onclick = () => go(-1);
    $('#c-next').onclick = () => go(1);
    $('#c-today').onclick = () => { N.month = null; N.day = today; calendar(); };
    O.$$('.cal-cell[data-day]', root).forEach((c) => { c.onclick = () => { N.day = c.dataset.day; calendar(); }; });
    O.$$('[data-lesson]', root).forEach((b) => { b.onclick = () => O.show('learn', b.dataset.lesson); });
    O.$$('.task[data-id] input', root).forEach((i) => {
      i.onchange = async (e) => { await O.post('/api/tasks', { id: i.closest('.task').dataset.id, done: e.target.checked }); calendar(); };
    });
    const add = async () => {
      const title = $('#c-title').value.trim();
      if (!title) return;
      await O.post('/api/tasks', { title, due: N.day });
      calendar();
    };
    $('#c-add').onclick = add;
    $('#c-title').addEventListener('keydown', (e) => { if (e.key === 'Enter') add(); });
    $('#c-ics').onclick = async () => {
      try {
        const r = await fetch('/api/calendar.ics', { headers: O.headers(false) });
        if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`);
        const link = document.createElement('a');
        link.download = 'omega.ics';
        link.href = URL.createObjectURL(await r.blob());
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 4000);
        O.toast('Calendar file saved. Open it with your calendar app to add the dates.', 5000);
      } catch (e) { O.toast(O.explain(e.message).title, 5000); }
    };
  }

  O.register('notes', {
    title: 'Notes & tasks', listTitle: 'Notes', newLabel: '＋ New note', emptyList: 'No notes yet.', mood: 'chat',
    onNew: () => openNote(null),
    open: (arg) => (N.note && !arg ? render() : openNote(arg || null)),
    async list() {
      const all = await O.api('/api/notes');
      return all.map((n) => ({ title: n.title, sub: O.ago(n.updated), active: N.note?.id === n.id && N.tab === 'notes', open: () => openNote(n.id) }));
    },
  });
})();
