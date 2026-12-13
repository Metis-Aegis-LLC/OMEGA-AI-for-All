/* Training (Gymnasion, γυμνάσιον): fine-tune a model on this machine with Unsloth or LLaMA-Factory.
   Omega checks the hardware, recommends a trainer and the largest model it can train, checks the data,
   runs the job detached (reloading the page reattaches), then proves the result: held-out comparison,
   the GGUF loading in llama.cpp, the loss curve, and a record to reproduce it. */
(() => {
  const O = window.O, S = O.S, $ = O.$, esc = O.esc, el = O.el;
  const root = $('#view-train');
  const T = { info: null, backend: null, model: null, data: null, kind: 'sft', method: null, poll: null, logFrom: 0,
              watching: null, form: JSON.parse(localStorage.getItem('omega.trainform') || '{}') };
  const RUNNING = ['starting', 'installing', 'fetching', 'training', 'comparing', 'exporting', 'checking', 'finishing'];
  const gb = (x) => (x == null ? '?' : `${x}`);
  const size = (b) => (b == null ? 'unknown size' : b < 1 ? `${Math.round(b * 1000)}M parameters` : `${b}B parameters`);
  const fmtS = (s) => { if (s == null || !isFinite(s)) return ''; s = Math.round(s); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60);
    return h ? `${h} h ${m} min` : m ? `${m} min ${s % 60} s` : `${s} s`; };
  const saveForm = () => localStorage.setItem('omega.trainform', JSON.stringify(T.form));
  const stop = () => { clearTimeout(T.poll); T.poll = null; };

  // ---- the overview ------------------------------------------------------------------------------------
  async function home(opts = {}) {
    stop();
    root.innerHTML = '<div class="page"><p class="hint center">Checking this machine…</p></div>';
    try { T.info = await O.api(`/api/train${opts.rescan ? '?rescan=true' : ''}`); }
    catch (e) { root.innerHTML = `<div class="page"><div class="card"><p>${esc(O.explain(e.message).title)}</p></div></div>`; return; }
    const i = T.info, rec = i.recommend;
    if (i.active) return watch(i.active.id);
    T.backend = T.backend && i.backends[T.backend] ? T.backend : (T.form.backend && i.backends[T.form.backend] ? T.form.backend : rec.backend);
    root.innerHTML = `<div class="page train">
      <div class="card hero"><h2>Train a model</h2>
        <p class="hint">Teach a model your own examples: a style, a format, your field's words. Omega runs a trusted open-source
        trainer on this machine, then checks the result on examples it never trained on.</p></div>
      ${hardwareCard(i)}
      <h3 class="step-h">1 · Trainer</h3>${backendCards(i)}
      <h3 class="step-h">2 · Base model</h3><div class="card" id="t-model"></div>
      <h3 class="step-h">3 · Training data</h3><div class="card" id="t-data"></div>
      <h3 class="step-h">4 · Settings</h3><div class="card" id="t-settings"></div>
      <div class="actions center"><button class="btn accent" id="t-go">Start training</button></div>
      <p class="hint center" id="t-why"></p></div>`;
    $('#t-rescan').onclick = () => home({ rescan: true });
    O.$$('.wz-card[data-b]', root).forEach((c) => { c.onclick = (e) => { if (e.target.closest('button.btn')) return; T.backend = c.dataset.b; T.form.backend = T.backend; saveForm(); home(); }; });
    O.$$('[data-install]', root).forEach((b) => { b.onclick = () => install(b.dataset.install); });
    modelPane(); dataPane(); settingsPane();
    $('#t-go').onclick = go;
  }

  function hardwareCard(i) {
    const h = i.hardware, g = h.primary != null ? h.gpus[h.primary] : null, rec = i.recommend;
    const gpu = g ? `${esc(g.name)}${g.arch ? ` <code>${esc(g.arch)}</code>` : ''}${g.apu ? ' · integrated, shares system memory' : ''}` : 'none the trainers can use';
    const stacks = Object.entries(h.stacks).filter(([, v]) => v).map(([k, v]) => `${k.toUpperCase()}${v === true ? '' : ' ' + esc(v)}`).join(', ') || 'none';
    const b = rec.backend ? rec.backends[rec.backend] : null;
    const sizes = b ? Object.entries(b.methods).filter(([, m]) => m.ok && m.max_b).map(([k, m]) =>
      `<span title="${esc(m.rule)}">${esc(m.label)}: ≈ ${m.max_b < 1 ? Math.round(m.max_b * 1000) + 'M' : m.max_b + 'B'}</span>`).join(' · ') : '';
    return `<div class="card hw"><div class="hw-head"><h3>This machine</h3><button class="btn ghost small" id="t-rescan">Re-scan</button></div>
      <dl class="hw-grid"><dt>System</dt><dd>${esc(h.os)} ${esc(h.os_version)} · ${esc(h.arch)} · ${esc(h.cpu)}</dd>
        <dt>Memory</dt><dd>${gb(h.ram_gib)} GB (${gb(h.ram_available_gib)} GB free at the last scan) · disk ${gb(h.disk_free_gib)} GB free</dd>
        <dt>Graphics</dt><dd>${gpu}${g ? ` · ${g.apu ? `can use ≈ ${gb(g.usable_gib)} GB` : `${gb(g.vram_gib)} GB`}` : ''}</dd>
        <dt>Drivers</dt><dd>${stacks}</dd>
        <dt>For training</dt><dd>≈ ${gb(i.memory_gib)} GB</dd></dl>
      ${h.notes.map((n) => `<p class="warn-line">${esc(n)}</p>`).join('')}
      ${rec.backend ? `<p class="rec"><strong>Recommended: ${esc(i.backends[rec.backend].label)}</strong> — ${esc(rec.why)}</p>
        <p class="hint">Largest model this machine can train: ${sizes}. <span title="The handoff's starting rule; each run records what it really used.">(≈: a rough rule; longer texts and bigger batches need more.)</span></p>`
        : `<p class="warn-line">${esc(rec.why)}</p>`}
      ${rec.cpu_only ? '<p class="warn-line">No supported GPU: training runs on the processor. Fine for a tiny test model; not recommended for anything bigger.</p>' : ''}
      <details><summary>Everything it found</summary><pre class="raw">${esc(JSON.stringify(h, null, 2))}</pre></details></div>`;
  }

  function backendCards(i) {
    const rec = i.recommend;
    return `<div class="wz-cards" role="radiogroup" aria-label="Trainer">${Object.entries(i.backends).map(([name, b]) => {
      const r = rec.backends[name], on = name === T.backend;
      const chk = b.check || {};
      return `<div class="wz-card ${on ? 'on' : ''} ${r.ok ? '' : 'off'}" role="radio" tabindex="0" aria-checked="${on}" data-b="${name}">
        <strong>${esc(b.label)} ${name === rec.backend ? '<span class="pill good">recommended</span>' : ''} <span class="pill">${esc(b.license)}</span></strong>
        <span>${esc(r.why)}</span>
        ${b.installed ? `<span class="ok-line">Installed · ${esc(b.torch)} · ${esc(chk.device_name || '')}${chk.bnb_4bit ? ' · 4-bit works' : ''}</span>`
          : r.ok ? `<span>Not installed yet: about ${i.hardware.kind === 'cpu' || i.hardware.kind === 'apple' ? '2' : '6'} GB, in its own folder.</span>
            <span><button class="btn small accent" type="button" data-install="${name}">Install ${esc(b.label)}</button></span>` : ''}
        <span class="small-print"><a href="${esc(b.url)}" target="_blank" rel="noopener">${esc(b.url.replace('https://', ''))}</a></span></div>`;
    }).join('')}</div>`;
  }

  // ---- base model -----------------------------------------------------------------------------------------
  async function modelPane() {
    const box = $('#t-model'), rec = T.info.recommend;
    const local = await O.api('/api/train/models').catch(() => []);
    const starters = rec.starters || [];
    const cur = T.form.model || rec.starter || '';
    box.innerHTML = `<label class="field">Pick a model
        <select id="t-model-pick"><option value="">—</option>
          ${local.length ? `<optgroup label="On this computer">${local.map((m) => `<option value="${esc(m.path)}">${esc(m.id)} · ${esc(size(m.billions))}</option>`).join('')}</optgroup>` : ''}
          <optgroup label="Good starting points (downloaded when training starts)">${starters.map((s) =>
            `<option value="${esc(s.id)}">${esc(s.id)} · ${esc(s.license)}</option>`).join('')}</optgroup></select></label>
      <div class="row2"><label class="field">or a Hugging Face id <input id="t-model-id" type="text" placeholder="e.g. Qwen/Qwen3-1.7B" spellcheck="false"></label>
        <button class="btn ghost small" id="t-model-browse" type="button">Browse folders…</button></div>
      <div class="picker" hidden></div><div id="t-model-info"></div>`;
    const pick = $('#t-model-pick');
    if ([...pick.options].some((o) => o.value === cur)) pick.value = cur; else $('#t-model-id').value = cur;
    pick.onchange = () => { $('#t-model-id').value = ''; chooseModel(pick.value); };
    $('#t-model-id').onchange = (e) => { pick.value = ''; chooseModel(e.target.value.trim()); };
    $('#t-model-browse').onclick = () => browse(box.querySelector('.picker'), 'model', (p) => { pick.value = ''; $('#t-model-id').value = p; chooseModel(p); });
    if (cur) chooseModel(cur);
  }

  async function chooseModel(ref) {
    const info = $('#t-model-info');
    if (ref && T.model && T.modelRef === ref) return;   // the same model again (e.g. the field lost focus)
    T.model = null; T.modelRef = ref; T.form.model = ref; saveForm();
    if (!ref) { info.innerHTML = ''; settingsPane(); return; }
    // Keep what's shown while looking, so the page doesn't jump under the pointer.
    if (info.textContent.trim()) info.classList.add('loading'); else info.innerHTML = '<p class="hint">Looking at the model…</p>';
    try {
      const body = ref.startsWith('/') || ref.startsWith('~') || /^[A-Za-z]:[\\/]/.test(ref) ? { path: ref } : { id: ref };
      T.model = await O.post('/api/train/model', body);
    } catch (e) { info.classList.remove('loading'); T.modelRef = null; info.innerHTML = `<p class="warn-line">${esc(e.message)}</p>`; settingsPane(); return; }
    if (T.modelRef !== ref) return;   // a newer pick is on its way
    info.classList.remove('loading');
    const m = T.model;
    info.innerHTML = `<p><strong>${esc(m.id)}</strong> · ${esc(size(m.billions))}${m.model_type ? ` · ${esc(m.model_type)}` : ''}${m.license ? ` · license ${esc(m.license)}` : ''}
      ${m.source === 'huggingface' ? ' · from Hugging Face' : ''}</p>${m.warnings.map((w) => `<p class="warn-line">${esc(w)}</p>`).join('')}`;
    settingsPane();
  }

  async function browse(pane, kind, onPick, path) {
    pane.hidden = false;
    let f;
    try { f = await O.api(`/api/train/browse?kind=${kind}&path=${encodeURIComponent(path ?? T.form[`dir_${kind}`] ?? '')}`); }
    catch (e) { pane.innerHTML = `<p class="hint">${esc(e.message)}</p>`; return; }
    T.form[`dir_${kind}`] = f.path; saveForm();
    pane.innerHTML = `<div class="picker-head"><code>${esc(f.path)}</code></div>
      <div class="picker-list">${f.parent ? `<button type="button" data-dir="${esc(f.parent)}">⬆ Up one folder</button>` : ''}
        ${f.entries.map((e) => e.dir ? `<button type="button" data-dir="${esc(e.path)}" ${e.model ? `data-pick="${esc(e.path)}"` : ''}>${e.model ? '🧠' : '📁'} ${esc(e.name)}${e.model ? ' <small>(a model: click to use)</small>' : ''}</button>`
          : `<button type="button" data-pick="${esc(e.path)}" ${e.gguf ? 'class="dim"' : ''}>📄 ${esc(e.name)}${e.gguf ? ' <small>(GGUF: can\'t be trained)</small>' : ''}</button>`).join('')
          || `<p class="hint">Nothing to pick here${kind === 'data' ? ' (.json or .jsonl files)' : ''}.</p>`}</div>
      <div class="picker-actions">${kind === 'model' && f.here_is_model ? '<button class="btn accent small" type="button" id="use-here">Use this folder</button>' : ''}
        <button class="btn ghost small" type="button" data-close>Close</button></div>`;
    pane.querySelectorAll('.picker-list button').forEach((b) => { b.onclick = () => {
      if (b.dataset.pick && (!b.dataset.dir || kind === 'model')) { pane.hidden = true; onPick(b.dataset.pick); }
      else browse(pane, kind, onPick, b.dataset.dir);
    }; });
    pane.querySelector('#use-here')?.addEventListener('click', () => { pane.hidden = true; onPick(f.path); });
    pane.querySelector('[data-close]').onclick = () => { pane.hidden = true; };
  }

  // ---- data -----------------------------------------------------------------------------------------------
  function dataPane() {
    const box = $('#t-data');
    box.innerHTML = `<p class="hint">A .json or .jsonl file of examples: chat conversations (messages / ShareGPT), instruction and
      answer pairs (Alpaca), or prompt + chosen + rejected answers for preference training.</p>
      <div class="row2"><label class="field">File <input id="t-data-path" type="text" placeholder="/path/to/data.jsonl" spellcheck="false"></label>
        <button class="btn ghost small" id="t-data-browse" type="button">Browse…</button>
        ${T.info.example_data ? '<button class="btn ghost small" id="t-data-example" type="button">Use the example</button>' : ''}</div>
      <div class="picker" hidden></div><div id="t-data-info"></div>`;
    $('#t-data-path').value = T.form.data || '';
    $('#t-data-path').onchange = (e) => chooseData(e.target.value.trim());
    $('#t-data-browse').onclick = () => browse(box.querySelector('.picker'), 'data', (p) => { $('#t-data-path').value = p; chooseData(p); });
    $('#t-data-example')?.addEventListener('click', () => { $('#t-data-path').value = T.info.example_data; chooseData(T.info.example_data); });
    if (T.form.data) chooseData(T.form.data);
  }

  async function chooseData(path) {
    const info = $('#t-data-info');
    T.data = null; T.form.data = path; saveForm();
    if (!path) { info.innerHTML = ''; settingsPane(); return; }
    if (info.textContent.trim()) info.classList.add('loading'); else info.innerHTML = '<p class="hint">Reading the file…</p>';
    let d;
    try { d = await O.post('/api/train/data', { path }); } catch (e) { info.classList.remove('loading'); info.innerHTML = `<p class="warn-line">${esc(e.message)}</p>`; return; }
    if (T.form.data !== path) return;
    info.classList.remove('loading');
    T.data = d;
    const fmtName = { messages: 'chat messages', sharegpt: 'ShareGPT conversations', alpaca: 'Alpaca instructions', preference: 'preference pairs (prompt, chosen, rejected)' }[d.format] || 'unknown';
    info.innerHTML = `${d.format ? `<p><strong>${d.rows} rows</strong> · ${esc(fmtName)}${d.bad ? ` · <span class="bad-text">${d.bad} with problems</span>` : ''}</p>` : ''}
      ${d.errors.length ? `<div class="data-errors"><p><strong>Problems</strong> (fix them in the file, then pick it again):</p><ul>${d.errors.map((e) => `<li>${esc(e.text)}</li>`).join('')}</ul></div>` : ''}
      ${d.warnings.map((w) => `<p class="warn-line">${esc(w)}</p>`).join('')}
      ${d.samples.length ? `<details ${d.errors.length ? '' : 'open'}><summary>${d.samples.length === 1 ? 'The first example' : `First ${d.samples.length} examples`}</summary>${d.samples.map(sample).join('')}</details>` : ''}
      ${d.format && d.format !== 'preference' && !d.errors.length ? `<p class="hint">Save a copy in another format:
        ${['messages', 'sharegpt', 'alpaca'].filter((f) => f !== d.format).map((f) => `<button class="btn ghost small" data-conv="${f}">${f}</button>`).join(' ')}</p>` : ''}`;
    O.$$('[data-conv]', info).forEach((b) => { b.onclick = async () => {
      try { const r = await O.post('/api/train/data/convert', { path, format: b.dataset.conv }); O.toast(`Saved ${r.path}`, 5000); $('#t-data-path').value = r.path; chooseData(r.path); }
      catch (e) { O.toast(e.message, 5000); }
    }; });
    if (d.format === 'preference' && T.kind === 'sft') T.kind = 'dpo';
    if (d.format && d.format !== 'preference' && T.kind !== 'sft') T.kind = 'sft';
    settingsPane();
  }

  const sample = (s) => `<div class="sample">${s.messages.map((m) => `<p class="turn ${esc(m.role)}"><b>${esc(m.role)}</b> ${esc(m.content)}</p>`).join('')}
    ${s.chosen ? `<p class="turn chosen"><b>chosen</b> ${esc(s.chosen)}</p><p class="turn rejected"><b>rejected</b> ${esc(s.rejected)}</p>` : ''}</div>`;

  // ---- settings ---------------------------------------------------------------------------------------------
  function settingsPane() {
    const box = $('#t-settings');
    if (!box || !T.info) return;
    const rec = T.info.recommend, i = T.info;
    const pref = T.data?.format === 'preference';
    const fits = T.model?.fits?.[T.backend] || {};
    const methods = (pref ? i.recommend_pref : rec).backends[T.backend]?.methods || {};
    const best = ['qlora', 'lora', 'full'].find((m) => methods[m]?.ok && fits[m]?.ok !== false);
    if (!T.method || !methods[T.method]?.ok || fits[T.method]?.ok === false) T.method = T.form.method && methods[T.form.method]?.ok && fits[T.form.method]?.ok !== false ? T.form.method : best;
    const f = T.form;
    box.innerHTML = `${pref ? `<label class="field">Kind <select id="t-kind"><option value="dpo">DPO (prefer the chosen answer)</option><option value="orpo">ORPO (DPO-like, no reference model)</option></select></label>` : ''}
      <div class="wz-cards three" role="radiogroup" aria-label="Method">${Object.entries(methods).map(([k, m]) => {
        const fit = fits[k]; const ok = m.ok && fit?.ok !== false;
        return `<button type="button" class="wz-card small ${k === T.method ? 'on' : ''}" role="radio" aria-checked="${k === T.method}" data-m="${k}" ${ok ? '' : 'disabled'}>
          <strong>${esc(m.label)}</strong><span>${esc(ok ? (i.methods[k]?.about || '') : (fit?.why || m.why))}</span>
          ${m.ok && m.max_b ? `<span class="small-print">up to ≈ ${m.max_b < 1 ? Math.round(m.max_b * 1000) + 'M' : m.max_b + 'B'} here · ${esc(m.rule)}</span>` : ''}</button>`; }).join('')}</div>
      <div class="row3"><label class="field">Epochs <input id="t-epochs" type="number" min="1" max="50" step="1" value="${esc(f.epochs ?? 3)}"></label>
        <label class="field">Intensity <select id="t-intensity">${Object.entries(i.intensity).map(([k, v]) =>
          `<option value="${k}">${k} · learning rate ${v.learning_rate}, rank ${v.lora_rank}</option>`).join('')}</select></label>
        <label class="field">Name <input id="t-name" type="text" placeholder="(from the model and data)" value="${esc(f.name || '')}"></label></div>
      <details class="adv"><summary>Advanced</summary><div class="row3">
        ${num('learning_rate', 'Learning rate', 'blank = from intensity')}${num('lora_rank', 'LoRA rank')}${num('lora_alpha', 'LoRA alpha')}
        ${num('batch_size', 'Batch size', '2')}${num('grad_accum', 'Gradient accumulation', '4')}${num('max_seq_len', 'Max length (tokens)', '1024')}
        ${num('seed', 'Seed', '42')}${num('heldout_pct', 'Held out for checking (%)', '10')}${num('save_steps', 'Checkpoint every (steps)', '50')}
        <label class="field">Export <select id="t-export"><option value="gguf">GGUF (to chat with in Omega)</option><option value="merged">Merged weights (safetensors)</option><option value="lora">LoRA adapter only</option></select></label>
        <label class="field">GGUF type <select id="t-quant"><option value="q8_0">Q8_0 (near-lossless)</option><option value="q4_k_m">Q4_K_M (smaller; needs llama-quantize)</option><option value="q6_k">Q6_K</option><option value="f16">F16 (full size)</option></select></label>
      </div><p class="hint">The held-out rows are split off before training with the seed above and never trained on; the check at the end uses them.</p></details>`;
    if ($('#t-kind')) { $('#t-kind').value = T.kind; $('#t-kind').onchange = (e) => { T.kind = e.target.value; }; }
    $('#t-intensity').value = f.intensity || 'normal';
    $('#t-export').value = f.export || 'gguf';
    $('#t-quant').value = f.gguf_quant || 'q8_0';
    O.$$('[data-m]', box).forEach((b) => { b.onclick = () => { T.method = b.dataset.m; T.form.method = T.method; saveForm(); settingsPane(); }; });
    box.querySelectorAll('input, select').forEach((x) => { x.addEventListener('change', readForm); });
    why();
  }
  const num = (k, label, ph = '') => `<label class="field">${esc(label)} <input data-k="${k}" type="number" step="any" placeholder="${esc(ph)}" value="${esc(T.form[k] ?? '')}"></label>`;

  function readForm() {
    const f = T.form;
    f.epochs = $('#t-epochs').value; f.intensity = $('#t-intensity').value; f.name = $('#t-name').value.trim();
    f.export = $('#t-export').value; f.gguf_quant = $('#t-quant').value;
    O.$$('#t-settings [data-k]').forEach((x) => { f[x.dataset.k] = x.value; });
    saveForm(); why();
  }

  function why() {
    const b = T.info.backends[T.backend], go = $('#t-go'), w = $('#t-why');
    const miss = !b?.installed ? `Install ${b?.label || 'a trainer'} first.` : !T.model ? 'Pick a base model.' : T.model.gguf_only ? 'Pick a model with .safetensors weights.'
      : !T.data ? 'Pick the training data.' : T.data.errors.length ? 'Fix the problems in the data first.' : !T.method ? 'This model is too big for this machine with any method.' : '';
    go.disabled = !!miss; w.textContent = miss;
  }

  async function go() {
    readForm();
    const f = T.form, body = { backend: T.backend, model: T.model.path || T.model.id, data: T.data.path, method: T.method, kind: T.kind,
      epochs: f.epochs, intensity: f.intensity, name: f.name, export: f.export, gguf_quant: f.gguf_quant };
    ['learning_rate', 'lora_rank', 'lora_alpha', 'batch_size', 'grad_accum', 'max_seq_len', 'seed', 'save_steps'].forEach((k) => { if (f[k] !== '' && f[k] != null) body[k] = Number(f[k]); });
    if (f.heldout_pct !== '' && f.heldout_pct != null) body.heldout = Number(f.heldout_pct) / 100;
    $('#t-go').disabled = true;
    try { const r = await O.post('/api/train/runs', body); (r.notes || []).forEach((n) => O.toast(n, 5000)); O.refreshList(); watch(r.id); }
    catch (e) { $('#t-go').disabled = false; $('#t-why').textContent = e.message; }
  }

  async function install(name) {
    try { const r = await O.post('/api/train/install', { backend: name }); watch(r.id); }
    catch (e) { O.toast(e.message, 6000); }
  }

  // ---- a job: live, then its results ------------------------------------------------------------------------
  async function watch(id) {
    stop();
    T.watching = id; T.logFrom = 0;
    root.innerHTML = `<div class="page train"><div class="card job" id="t-job"><p class="hint">Loading…</p></div></div>`;
    await tick(true);
  }

  async function tick(first) {
    const id = T.watching;
    if (!id || O.view !== 'train') return;
    let j;
    try { j = await O.api(`/api/train/jobs/${id}?log_from=${first ? 0 : T.logFrom}`); }
    catch (e) { $('#t-job').innerHTML = `<p class="warn-line">${esc(e.message)}</p><div class="actions"><button class="btn ghost" id="t-back">Back</button></div>`; $('#t-back').onclick = () => home(); return; }
    if (id !== T.watching) return;
    if (first || !$('#t-log')) drawJob(j);
    updateJob(j, first);
    if (RUNNING.includes(j.state)) T.poll = setTimeout(() => tick(false), 2000);
    else if (!$('#t-results') && j.kind === 'run') drawJob(j), updateJob(j, true);
  }

  function drawJob(j) {
    const box = $('#t-job');
    const live = RUNNING.includes(j.state);
    box.innerHTML = `<div class="hw-head"><h3>${esc(j.kind === 'install' ? `Installing ${j.backend}` : j.name)}</h3>
        <span class="pill ${j.state === 'done' ? 'good' : j.state === 'failed' ? 'bad' : j.state === 'cancelled' ? 'warn' : ''}" id="t-state">${esc(j.state)}</span></div>
      ${j.kind === 'run' ? `<p class="hint">${esc(j.job.backend)} · ${esc(j.job.method)} · ${esc(j.job.model)} · ${j.job.train_rows} rows to train on, ${j.job.heldout_rows} held out</p>` : ''}
      <p id="t-stage" class="stage"></p><div class="bar"><div id="t-bar"></div></div><p class="hint" id="t-nums"></p>
      ${j.kind === 'run' ? '<div id="t-chart" class="chart"></div>' : ''}
      <div id="t-err"></div>
      <div class="actions" id="t-acts">${live ? '<button class="btn ghost" id="t-cancel">Cancel</button>' : ''}<button class="btn ghost" id="t-back">Back to Training</button></div>
      ${j.kind === 'run' && !live ? '<div id="t-results"></div>' : ''}
      <details id="t-logbox" ${live && j.kind === 'install' ? 'open' : ''}><summary>Log</summary><pre id="t-log" class="raw log"></pre></details>`;
    $('#t-back').onclick = () => { T.watching = null; home(); };
    $('#t-cancel')?.addEventListener('click', async () => {
      if (!confirm(j.kind === 'install' ? 'Stop the install?' : 'Cancel this run? Checkpoints are kept, so it can be resumed.')) return;
      $('#t-cancel').disabled = true; $('#t-cancel').textContent = 'Stopping…';
      try { await O.post(`/api/train/jobs/${j.id}/cancel`); } catch (e) { O.toast(e.message, 5000); }
    });
  }

  function updateJob(j, first) {
    const p = j.progress || {}, live = RUNNING.includes(j.state);
    $('#t-state').textContent = j.state;
    $('#t-stage').textContent = j.stage_text || '';
    const frac = p.total ? Math.min(1, (p.step || 0) / p.total) : (j.state === 'done' ? 1 : 0);
    $('#t-bar').style.width = `${Math.round(frac * 100)}%`;
    $('#t-bar').parentElement.hidden = !live && j.state !== 'done';
    const bits = [];
    if (p.phase && p.phase !== 'training') bits.push(p.phase);
    if (p.total) bits.push(`step ${p.step || 0} of ${p.total}`);
    if (p.loss != null && live) bits.push(`loss ${Number(p.loss).toFixed(3)}`);
    if (p.eta != null && live) bits.push(`about ${fmtS(p.eta)} left`);
    if (j.started && live) bits.push(`running ${fmtS(Date.now() / 1000 - j.started)}`);
    $('#t-nums').textContent = bits.join(' · ');
    if ($('#t-chart')) $('#t-chart').innerHTML = chart(j.points || []);
    const log = $('#t-log');
    if (j.log) { log.textContent = first ? j.log : log.textContent + j.log; if (log.textContent.length > 300000) log.textContent = log.textContent.slice(-200000); log.scrollTop = log.scrollHeight; }
    T.logFrom = j.log_offset;
    if (j.state === 'failed' || j.state === 'cancelled') {
      $('#t-err').innerHTML = `${j.error ? `<p class="warn-line">${esc(j.error)}</p>` : ''}`;
      if (!$('#t-resume') && j.kind === 'run') {
        const acts = $('#t-acts');
        acts.prepend(el(`<button class="btn accent" id="t-resume">${j.resumable ? 'Resume from the last checkpoint' : 'Try again'}</button>`));
        $('#t-resume').onclick = async () => { try { await O.post(`/api/train/jobs/${j.id}/resume`); watch(j.id); } catch (e) { O.toast(e.message, 6000); } };
      }
      $('#t-cancel')?.remove();
      if (j.kind === 'install') { $('#t-logbox').open = true; }
    }
    if (j.state === 'done' && j.kind === 'install') { $('#t-cancel')?.remove(); $('#t-err').innerHTML = '<p class="ok-line">Installed and checked. Back to Training to use it.</p>'; }
    if (j.state === 'done' && j.kind === 'run' && $('#t-results') && !$('#t-results').dataset.drawn) results(j);
    if (!live) { $('#t-cancel')?.remove(); if (!$('#t-del') && j.kind === 'run') { const b = el('<button class="btn ghost" id="t-del">Delete this run</button>'); b.onclick = () => del(j); $('#t-acts').append(b); } }
  }

  function chart(points) {
    const pts = points.filter((p) => p.loss != null && p.step != null);
    if (pts.length < 2) return '';
    const W = 640, H = 180, P = 30, xs = pts.map((p) => p.step), ys = pts.map((p) => p.loss);
    const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
    const sx = (x) => P + (x - x0) / Math.max(x1 - x0, 1e-9) * (W - 2 * P), sy = (y) => H - P - (y - y0) / Math.max(y1 - y0, 1e-9) * (H - 2 * P);
    const d = pts.map((p, k) => `${k ? 'L' : 'M'}${sx(p.step).toFixed(1)},${sy(p.loss).toFixed(1)}`).join(' ');
    return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Training loss: from ${ys[0].toFixed(2)} to ${ys[ys.length - 1].toFixed(2)}">
      <line x1="${P}" y1="${H - P}" x2="${W - P}" y2="${H - P}" class="axis"/><line x1="${P}" y1="${P}" x2="${P}" y2="${H - P}" class="axis"/>
      <path d="${d}" class="line"/><text x="${P}" y="${P - 10}">training loss</text>
      <text x="${P - 4}" y="${sy(y1) + 4}" text-anchor="end">${y1.toFixed(2)}</text><text x="${P - 4}" y="${sy(y0) + 4}" text-anchor="end">${y0.toFixed(2)}</text>
      <text x="${W - P}" y="${H - P + 16}" text-anchor="end">step ${x1}</text></svg>`;
  }

  function results(j) {
    const box = $('#t-results'); box.dataset.drawn = '1';
    const c = j.compare || {}, m = j.meta || {}, g = j.gguf_check || {}, v = j.verdict || {};
    const drop = c.base_loss && c.trained_loss != null ? (1 - c.trained_loss / c.base_loss) * 100 : null;
    const good = drop != null && drop > 0;
    const outs = Object.entries(j.outputs || {}).filter(([, p]) => p);
    box.innerHTML = `<h3>Checked</h3><ul class="checks">
        ${c.base_loss != null ? `<li class="${good ? 'ok' : 'bad'}">Held-out loss <strong>${c.base_loss.toFixed(3)} → ${c.trained_loss.toFixed(3)}</strong>
          (${drop >= 0 ? '−' : '+'}${Math.abs(drop).toFixed(0)}%) on ${c.heldout} examples it never trained on.
          ${good ? 'It learned something that carries over.' : 'It got worse on new examples: try fewer epochs, a gentler intensity or more data.'}</li>`
          : '<li class="warn">No held-out examples (the data has fewer than 5 rows), so nothing to compare on.</li>'}
        ${g.loaded ? `<li class="ok">The GGUF loads in llama.cpp (${g.load_seconds} s, ${g.size_gib} GB) and answers.</li>` : j.job.export === 'gguf' ? '<li class="bad">The GGUF check didn\'t run.</li>' : ''}
        ${j.has_loss_svg ? '<li class="ok">Loss curve saved with the run.</li>' : ''}
        ${m.base_model ? `<li class="ok">Record saved: base model ${esc((m.base_model.sha256?.combined || '').slice(0, 12))}…, data ${esc((m.data?.sha256 || '').slice(0, 12))}…, every setting, ${esc(m.backend?.label)} ${esc(m.backend?.versions?.[m.backend?.name] || '')}, the hardware.</li>` : ''}
      </ul>
      <div class="actions">${g.loaded ? `<button class="btn accent" id="t-load">${j.loaded_as ? `Chat with “${esc(j.loaded_as)}”` : 'Load in chat'}</button>` : ''}</div>
      ${c.rows?.length ? `<h3>Base and trained, side by side</h3><div class="cmp-wrap"><table class="cmp"><thead><tr><th>Asked</th><th>In the data</th><th>Base</th><th>Trained</th>${g.answers ? '<th>Trained, as GGUF</th>' : ''}</tr></thead><tbody>
        ${c.rows.map((r, k) => `<tr><td>${esc(r.prompt[r.prompt.length - 1].content)}</td><td>${esc(r.reference)}</td><td>${esc(r.base)}</td><td>${esc(r.trained)}</td>${g.answers ? `<td>${esc(g.answers[k] ?? '')}</td>` : ''}</tr>`).join('')}
      </tbody></table></div>` : ''}
      <h3>Files</h3><ul class="files">${outs.map(([k, p]) => `<li><b>${esc(k)}</b> <code>${esc(p)}</code></li>`).join('')}</ul>
      <details><summary>Everything needed to reproduce it</summary><pre class="raw">${esc(JSON.stringify(m, null, 2))}</pre></details>`;
    $('#t-load')?.addEventListener('click', async () => {
      const b = $('#t-load'); b.disabled = true; b.textContent = 'Adding it to the models…';
      try {
        const r = await O.post(`/api/train/jobs/${j.id}/load`);
        S.state = await O.api('/api/state'); O.Chat.setup(S.state);
        $('#model-pick').value = r.model; $('#model-pick').dispatchEvent(new Event('change'));
        O.toast(`“${r.model}” is in Chat's model list. It loads with your first message.`, 6000);
        O.show('chat');
      } catch (e) { b.disabled = false; b.textContent = 'Load in chat'; O.toast(e.message, 6000); }
    });
  }

  async function del(j) {
    if (!confirm(`Delete “${j.name}” and everything it made (adapter, GGUF, records)?`)) return;
    try { await O.api(`/api/train/jobs/${j.id}`, { method: 'DELETE' }); T.watching = null; O.refreshList(); home(); }
    catch (e) { O.toast(e.message, 5000); }
  }

  O.register('train', {
    title: 'Training', mood: 'learn', listTitle: 'Training runs', newLabel: '＋ New run',
    open: (id) => (id ? watch(id) : home()), close: () => { stop(); T.watching = null; },
    onNew: () => { T.watching = null; home(); },
    list: async () => (await O.api('/api/train/runs').catch(() => [])).map((r) => ({
      title: r.name, sub: `${r.state}${r.verdict?.trained_loss != null && r.verdict?.base_loss ? ` · held-out loss ${r.verdict.base_loss.toFixed(2)} → ${r.verdict.trained_loss.toFixed(2)}` : ''}`,
      active: r.id === T.watching, open: () => { if (O.view !== 'train') O.show('train', r.id); else watch(r.id); } })),
  });
})();
