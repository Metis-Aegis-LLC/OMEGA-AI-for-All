/* Notes & tasks: Markdown notes with AI help (tidy, summarise, continue, find to-dos) and a simple task list. */
(() => {
  const O = window.O, $ = O.$, esc = O.esc, el = O.el, md = O.md;
  const root = $('#view-notes');
  const N = { note: null, tab: 'notes', timer: null };

  async function openNote(id) {
    N.tab = 'notes';
    N.note = id ? await O.api(`/api/notes/${id}`) : { text: '' };
    render();
    O.refreshList();
  }

  function render() {
    if (N.tab === 'tasks') return tasks();
    const n = N.note || { text: '' };
    root.innerHTML = `<div class="page"><div class="tabs"><button class="on">Notes</button><button id="n-tasks">Tasks</button></div>
      <div class="card note-ed">
        <div class="note-bar"><span class="hint" id="n-state">${n.id ? 'Saved' : 'New note'}</span><div class="spacer"></div>
          <button class="mini" data-a="tidy">✨ Tidy</button><button class="mini" data-a="summarize">Summarise</button>
          <button class="mini" data-a="continue">Continue</button><button class="mini" data-a="todos">Find to-dos</button>
          <button class="mini" id="n-preview">Preview</button>${n.id ? '<button class="mini" id="n-del">Delete</button>' : ''}</div>
        <textarea id="n-text" placeholder="# Title\n\nWrite in Markdown. Saved on the node as you type.">${esc(n.text)}</textarea>
        <div class="md note-preview" id="n-view" hidden></div>
        <div id="n-ai"></div></div></div>`;
    $('#n-tasks').onclick = () => { N.tab = 'tasks'; render(); };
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
    const today = new Date().toISOString().slice(0, 10);
    root.innerHTML = `<div class="page"><div class="tabs"><button id="n-notes">Notes</button><button class="on">Tasks</button></div>
      <div class="card"><div class="task-add"><input id="t-title" placeholder="Add a task"><input id="t-due" type="date"><button class="btn accent small" id="t-add">Add</button></div>
      <div class="tasks">${list.map((t) => `<div class="task ${t.done ? 'done' : ''} ${!t.done && t.due && t.due < today ? 'late' : ''}" data-id="${t.id}">
        <input type="checkbox" ${t.done ? 'checked' : ''} aria-label="Done"><span class="tt">${esc(t.title)}</span>
        ${t.due ? `<span class="pill ${!t.done && t.due < today ? 'bad' : t.due === today ? 'warn' : ''}">${t.due === today ? 'today' : esc(t.due)}</span>` : ''}
        <button class="mini del" aria-label="Delete">✕</button></div>`).join('') || '<p class="hint">No tasks. Add one above, or use “Find to-dos” on a note.</p>'}</div></div></div>`;
    $('#n-notes').onclick = () => { N.tab = 'notes'; render(); };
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
