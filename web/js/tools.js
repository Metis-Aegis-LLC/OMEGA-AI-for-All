/* Tools from Pŷr's toolbox: a scientific calculator and the periodic table. Both work without a model. */
(() => {
  const O = window.O, $ = O.$, esc = O.esc;
  const root = $('#view-tools');
  const Calc = { expr: '', ans: 0, deg: true, history: [] };

  // ---- calculator: precedence, implicit multiplication (2π, 3(4+5)), right-to-left powers ----------------
  function evaluate(src, deg, ans) {
    const s = src.replace(/×/g, '*').replace(/÷/g, '/').replace(/−/g, '-').replace(/\s+/g, '');
    let i = 0;
    const peek = () => s[i], eat = (c) => { if (s.startsWith(c, i)) { i += c.length; return true; } return false; };
    const toRad = (x) => (deg ? x * Math.PI / 180 : x), fromRad = (x) => (deg ? x * 180 / Math.PI : x);
    const FN = { 'asin': (x) => fromRad(Math.asin(x)), 'acos': (x) => fromRad(Math.acos(x)), 'atan': (x) => fromRad(Math.atan(x)),
      'sin': (x) => Math.sin(toRad(x)), 'cos': (x) => Math.cos(toRad(x)), 'tan': (x) => Math.tan(toRad(x)),
      'ln': Math.log, 'log': Math.log10, '√': Math.sqrt, 'sqrt': Math.sqrt };
    const fact = (n) => { if (n < 0 || !Number.isInteger(n)) throw new Error('Factorial needs a whole number 0 or more'); if (n > 170) return Infinity; let r = 1; for (let k = 2; k <= n; k++) r *= k; return r; };
    function expr() { let v = term(); for (;;) { if (eat('+')) v += term(); else if (eat('-')) v -= term(); else return v; } }
    function term() {
      let v = power();
      for (;;) {
        if (eat('*')) v *= power();
        else if (eat('/')) { const d = power(); if (d === 0) throw new Error("Can't divide by zero"); v /= d; }
        else if (peek() && /[\d.(πe√a-zA]/.test(peek())) v *= power(); // implicit multiplication
        else return v;
      }
    }
    function power() { const b = unary(); if (eat('^')) return Math.pow(b, power()); return b; }
    function unary() { if (eat('-')) return -unary(); if (eat('+')) return unary(); return postfix(); }
    function postfix() { let v = atom(); while (eat('!')) v = fact(v); if (eat('E')) v *= Math.pow(10, unary()); return v; }
    function atom() {
      if (eat('(')) { const v = expr(); if (!eat(')')) throw new Error('Check the parentheses'); return v; }
      if (eat('π')) return Math.PI;
      if (eat('Ans')) return ans;
      for (const f of Object.keys(FN)) if (eat(f)) { const x = eat('(') ? (() => { const v = expr(); if (!eat(')')) throw new Error('Check the parentheses'); return v; })() : atom(); return FN[f](x); }
      if (s[i] === 'e' && !/[a-z]/.test(s[i + 1] || '')) { i++; return Math.E; }
      const m = /^\d*\.?\d+(?:\.\d+)?/.exec(s.slice(i)) || /^\d+\.?/.exec(s.slice(i));
      if (m) { i += m[0].length; return parseFloat(m[0]); }
      throw new Error(i >= s.length ? 'The expression ends too soon' : `Don't understand “${s[i]}”`);
    }
    const v = expr();
    if (i < s.length) throw new Error(s[i] === ')' ? 'Check the parentheses' : `Don't understand “${s[i]}”`);
    if (!Number.isFinite(v)) throw new Error(Number.isNaN(v) ? "That isn't a real number" : 'Too big to show');
    return v;
  }
  O.calc = evaluate;
  const fmt = (v) => { const a = Math.abs(v); return a !== 0 && (a >= 1e10 || a < 1e-6) ? v.toExponential(9).replace(/\.?0+e/, 'e') : String(+v.toPrecision(10)); };

  function calculator() {
    const keys = [['sin', 'cos', 'tan', 'π', 'e'], ['asin', 'acos', 'atan', 'ln', 'log'], ['(', ')', '^', '√', '!'],
      ['7', '8', '9', '÷', '⌫'], ['4', '5', '6', '×', 'C'], ['1', '2', '3', '−', 'Ans'], ['0', '.', '×10^', '+', '=']];
    return `<div class="card calc"><div class="section-label">Calculator</div>
      <div class="calc-screen"><div id="c-expr">${esc(Calc.expr) || '&nbsp;'}</div><div id="c-out" class="hint">&nbsp;</div></div>
      <div class="calc-keys">${keys.flat().map((k) => `<button class="${/^[\d.]$/.test(k) ? 'num' : k === '=' ? 'eq' : ''}" data-k="${esc(k)}">${esc(k)}</button>`).join('')}</div>
      <div class="calc-foot"><button class="mini" id="c-deg">${Calc.deg ? 'Degrees' : 'Radians'}</button><span class="hint">Type or tap. Enter for =.</span></div>
      <div class="calc-hist" id="c-hist">${Calc.history.map((h) => `<button class="mini" data-v="${h.v}">${esc(h.e)} = <strong>${esc(h.r)}</strong></button>`).join('')}</div></div>`;
  }
  function wireCalc() {
    const show = () => { $('#c-expr').textContent = Calc.expr || ' '; };
    const press = (k) => {
      const out = $('#c-out');
      if (k === 'C') { Calc.expr = ''; out.textContent = ' '; }
      else if (k === '⌫') Calc.expr = Calc.expr.replace(/(Ans|asin|acos|atan|sin|cos|tan|ln|log|×10\^|.)$/, '');
      else if (k === '=') {
        try {
          const v = evaluate(Calc.expr.replace(/×10\^/g, 'E'), Calc.deg, Calc.ans); Calc.ans = v; const r = fmt(v);
          Calc.history.unshift({ e: Calc.expr, r, v }); Calc.history = Calc.history.slice(0, 8);
          out.textContent = '= ' + r; out.classList.remove('err');
          $('#c-hist').innerHTML = Calc.history.map((h) => `<button class="mini" data-v="${h.v}">${esc(h.e)} = <strong>${esc(h.r)}</strong></button>`).join('');
        } catch (e) { out.textContent = e.message; out.classList.add('err'); }
      } else Calc.expr += ['sin', 'cos', 'tan', 'asin', 'acos', 'atan', 'ln', 'log', '√'].includes(k) ? k + '(' : k;
      show();
    };
    O.$$('.calc-keys button', root).forEach((b) => { b.onclick = () => press(b.dataset.k); });
    $('#c-deg').onclick = (e) => { Calc.deg = !Calc.deg; e.target.textContent = Calc.deg ? 'Degrees' : 'Radians'; };
    $('#c-hist').onclick = (e) => { const b = e.target.closest('[data-v]'); if (b) { Calc.expr += fmt(+b.dataset.v); show(); } };
    root.onkeydown = (e) => {
      if (e.target.closest('input,textarea')) return;
      const map = { Enter: '=', Backspace: '⌫', Escape: 'C', '*': '×', '/': '÷', '-': '−' };
      const k = map[e.key] || (/^[\d.+()^!]$/.test(e.key) ? e.key : null);
      if (k) { e.preventDefault(); press(k); }
    };
  }

  // ---- periodic table -----------------------------------------------------------------------------------
  let elements = null;
  const CAT = { 'alkali_metal': 'Alkali metal', 'alkaline_earth': 'Alkaline earth metal', 'transition': 'Transition metal', 'post_transition': 'Post-transition metal',
    'metalloid': 'Metalloid', 'nonmetal': 'Nonmetal', 'halogen': 'Halogen', 'noble_gas': 'Noble gas', 'lanthanoid': 'Lanthanoid', 'actinoid': 'Actinoid', 'unknown': 'Unknown' };
  async function table() {
    elements ||= await (await fetch('/static/data/elements.json')).json();
    return `<div class="card ptable-card"><div class="section-label">Periodic table</div>
      <input id="p-find" placeholder="Find an element: name, symbol or number">
      <div class="ptable-wrap"><div class="ptable">${elements.elements.map((x) => `<button class="el c-${x.c}" style="grid-row:${x.row};grid-column:${x.col}" data-n="${x.n}" title="${esc(x.name)}"><small>${x.n}</small><strong>${esc(x.s)}</strong></button>`).join('')}</div></div>
      <div id="p-detail" class="hint">Tap an element.</div>
      <p class="hint small-print">${esc(elements.source)}</p></div>`;
  }
  function wireTable() {
    const detail = (n) => {
      const x = elements.elements.find((e) => e.n === n); if (!x) return;
      O.$$('.ptable .el', root).forEach((b) => b.classList.toggle('on', +b.dataset.n === n));
      $('#p-detail').innerHTML = `<div class="el-detail"><div class="big c-${x.c}"><small>${x.n}</small><strong>${esc(x.s)}</strong></div><div>
        <h3>${esc(x.name)}</h3><p>${esc(CAT[x.c] || x.c)} · group ${x.g ?? '—'} · period ${x.p} · ${x.b}-block</p>
        <p>Standard atomic weight: <strong>${x.w ? esc(x.w) + (x.u ? ` ± ${esc(x.u)}` : '') : 'none (no stable isotopes)'}</strong></p>
        <p>Electron configuration: <strong>${esc(x.e)}</strong></p></div></div>`;
    };
    $('.ptable', root).onclick = (e) => { const b = e.target.closest('.el'); if (b) detail(+b.dataset.n); };
    $('#p-find').oninput = (e) => {
      const q = e.target.value.trim().toLowerCase(); if (!q) return;
      const x = elements.elements.find((el) => String(el.n) === q || el.s.toLowerCase() === q) || elements.elements.find((el) => el.name.toLowerCase().startsWith(q));
      if (x) detail(x.n);
    };
  }

  async function home() {
    root.innerHTML = `<div class="page tools">${calculator()}${await table()}</div>`;
    root.tabIndex = -1;
    wireCalc(); wireTable();
  }

  O.register('tools', { title: 'Tools', mood: 'learn', open: home });
})();
