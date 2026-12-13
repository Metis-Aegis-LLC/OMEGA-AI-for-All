/* Hermes's own questions before a risky step, shown as a card with Hermes's own choices.
   OMEGA decides nothing here: it shows what Hermes asks and sends the answer back. No answer in time is a no. */
(() => {
  const O = window.O, esc = O.esc, el = O.el;
  const DONE = { once: 'Allowed once', session: 'Allowed for this session', always: 'Always allowed', deny: 'Denied' };

  /** A card for one question; onDone(choice | 'timeout') is called once, with what happened. */
  O.approvalCard = (q, onDone = () => {}) => {
    const card = el(`<div class="card ask" role="group" aria-label="Hermes asks before running a command">
      <div class="ask-head"><strong>Hermes asks before running this</strong><span class="pill warn" aria-live="polite"></span></div>
      <pre class="ask-cmd"></pre>
      <p class="ask-why"></p>
      <div class="ask-choices">${q.choices.map((c) => `<button class="btn ${c.choice === 'deny' ? '' : 'ghost'}" data-c="${c.choice}">${esc(c.label)}</button>`).join('')}</div>
      <p class="progress-note ask-note">If nobody answers, Hermes treats it as a no.</p></div>`);
    card.querySelector('.ask-cmd').textContent = q.command;
    card.querySelector('.ask-why').textContent = q.reason ? `Why it asks: ${q.reason}` : '';
    const clock = card.querySelector('.pill'), note = card.querySelector('.ask-note');
    let finished = false;
    const finish = (text, choice) => {
      if (finished) return; finished = true; clearInterval(timer);
      card.querySelectorAll('button').forEach((b) => { b.disabled = true; });
      card.classList.add('answered'); clock.textContent = text; note.textContent = '';
      onDone(choice);
    };
    const tick = () => {
      const left = Math.round(q.asked + q.timeout_s - Date.now() / 1000);
      if (left <= 0) finish('No answer: treated as no', 'timeout');
      else clock.textContent = `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')} left`;
    };
    const timer = setInterval(tick, 1000); tick();
    card.querySelectorAll('button').forEach((b) => b.onclick = async () => {
      card.querySelectorAll('button').forEach((x) => { x.disabled = true; });
      try {
        await O.post(`/api/approvals/${encodeURIComponent(q.id)}`, { choice: b.dataset.c });
        finish(DONE[b.dataset.c] || b.dataset.c, b.dataset.c);
      } catch (e) {
        note.textContent = O.explain(e.message).title || e.message;
        if (/no longer waiting|410/.test(e.message)) finish('Hermes stopped waiting', 'gone');
        else card.querySelectorAll('button').forEach((x) => { x.disabled = false; });
      }
    });
    return card;
  };
})();
