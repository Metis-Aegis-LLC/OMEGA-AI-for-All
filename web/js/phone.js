/* Phone: the wizard's phone step (Tailscale), the home-screen app (manifest and service worker), and a plain
   note on http pages explaining why there's no install button or microphone there. */
(() => {
  const O = window.O, S = O.S, esc = O.esc, el = O.el;

  // ---- the home-screen app ---------------------------------------------------------------------------
  if ('serviceWorker' in navigator && window.isSecureContext) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }
  const local = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);
  if (!window.isSecureContext && !local && !sessionStorage.getItem('omega.httpnote')) {
    addEventListener('load', () => {
      const n = el(`<div class="http-note" role="note"><span>This page is plain http, so phones won't offer to install it as an app
        and won't let it use the microphone. Both need an https address: Settings → Setup → Phone.</span>
        <button class="link-btn" type="button">OK</button></div>`);
      n.querySelector('button').onclick = () => { sessionStorage.setItem('omega.httpnote', '1'); n.remove(); };
      document.body.append(n);
    });
  }

  // ---- the wizard's phone step ------------------------------------------------------------------------
  O.WizardPhone = (W, refresh) => {
    const box = el(`<div><h1>Phone <span class="pill">optional</span></h1>
      <p class="lead">Use Omega Lab from your phone, from anywhere, over Tailscale: a free private network between your own devices.</p>
      <div class="phone-body"><p class="hint">Checking Tailscale…</p></div></div>`);
    const body = box.querySelector('.phone-body');
    O.api('/api/setup/phone').then((p) => draw(p)).catch((e) => { body.innerHTML = `<p class="hint">${esc(e.message)}</p>`; });

    function draw(p) {
      if (!p.installed) {
        body.innerHTML = `<p class="notice">Tailscale isn't installed on this computer. <a href="${esc(p.download)}" target="_blank" rel="noopener">Get Tailscale</a>
          on this computer and your phone, then come back here from Settings. You can skip this for now.</p>`;
        W.phone = ''; return refresh();
      }
      if (!p.signed_in) {
        body.innerHTML = '<p class="notice">Tailscale is installed but not signed in. Sign in on this computer and on your phone, then come back here from Settings.</p>';
        W.phone = ''; return refresh();
      }
      if (p.serving) return serving(p);
      body.innerHTML = `<div class="wz-cards" role="radiogroup" aria-label="Phone access">
          <button class="wz-card" role="radio" data-p="serve" type="button"><strong>Yes, an https address</strong>
            <span>Your phone can install Omega Lab as an app and use the microphone. To get the address, Tailscale publishes
              this computer's tailnet name (<code>${esc(p.dns_name)}</code>) in public certificate logs.</span></button>
          <button class="wz-card" role="radio" data-p="http" type="button"><strong>No, plain http on the tailnet</strong>
            <span>Works in the phone's browser at <code>${esc(p.http_url)}</code>, but without the app icon or the microphone:
              phones only allow those on https pages.</span></button></div>
        <p><button class="link-btn" type="button" id="phone-skip">Not now</button></p>
        <div class="phone-now"></div>`;
      const mark = (v) => { W.phone = v; body.querySelectorAll('.wz-card').forEach((c) => c.setAttribute('aria-checked', String(c.dataset.p === v))); refresh(); now(v, p); };
      body.querySelectorAll('.wz-card').forEach((c) => { c.setAttribute('aria-checked', 'false'); c.onclick = () => mark(c.dataset.p); });
      body.querySelector('#phone-skip').onclick = () => mark('');
      if (W.phone) mark(W.phone);
    }

    // After the first setup, the choice can be carried out right here.
    function now(v, p) {
      const pane = body.querySelector('.phone-now');
      pane.innerHTML = '';
      if (W.firstRun || !v) return;
      if (v === 'serve') {
        const b = el('<button class="btn accent small" type="button">Set up the https address now</button>');
        b.onclick = async () => {
          b.disabled = true; pane.querySelector('.hint')?.remove();
          const r = await O.post('/api/setup/phone/serve').catch((e) => ({ ok: false, error: e.message }));
          if (r.ok) serving({ ...p, serving: r.url, qr: r.qr });
          else { pane.append(el(`<p class="hint pre">${esc(r.error)}</p>`)); b.disabled = false; }
        };
        pane.append(b);
      } else if (!p.on_tailnet) {
        pane.append(el(`<p class="hint">To listen on the tailnet, run the setup's last step (Save), then restart Omega Lab.</p>`));
      }
    }

    async function serving(p) {
      const qr = p.qr || (await O.post('/api/setup/phone/qr', { url: p.serving })).svg;
      body.innerHTML = `<p class="notice">Your phone address: <a href="${esc(p.serving)}">${esc(p.serving)}</a></p>
        <div class="qr" aria-label="QR code of the phone address">${qr}</div>
        <p class="hint">Scan it with the phone's camera, then use the browser's “Add to Home Screen”.</p>
        <button class="btn ghost small" type="button" id="phone-stop">Stop the https address</button>`;
      body.querySelector('#phone-stop').onclick = async () => {
        await O.api('/api/setup/phone/serve', { method: 'DELETE' }).catch(() => {});
        O.toast('The https address is off'); W.phone = ''; draw({ ...p, serving: '' });
      };
      W.phone = ''; refresh();
    }
    return box;
  };

  /** Run after the first setup is saved, when the person picked the https address. */
  O.WizardPhoneServe = async () => O.post('/api/setup/phone/serve').catch((e) => ({ ok: false, error: e.message }));

  /** The phone part of the wizard's last screen: address, QR code, and the access key shown this once. */
  O.WizardPhoneResult = (r) => {
    const p = r.phone;
    if (!p.ok) return el(`<div><p class="notice">The https address didn't start:</p><p class="hint pre">${esc(p.error || '')}</p>
      <p class="hint">Omega Lab works without it; try again later from Settings → Setup → Phone.</p></div>`);
    const box = el(`<div><div class="section-label">Your phone</div>
      <p>Open <a href="${esc(p.url)}">${esc(p.url)}</a> on the phone, or scan this:</p>
      <div class="qr" aria-label="QR code of the phone address">${p.qr}</div>
      <p>The phone will ask for this access key. It's shown here once, so type it in now:</p>
      <p><span class="key-once">${esc(r.access_key)}</span></p>
      <p class="hint">Then use the browser's “Add to Home Screen” to get the app icon.</p></div>`);
    return box;
  };
})();
