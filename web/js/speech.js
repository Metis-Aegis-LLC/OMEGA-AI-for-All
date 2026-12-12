/* Speech in the browser: play what the node says, record what you say, and notice when you stop talking.
   Audio is sent to the node as 16 kHz WAV, turned into text there and never saved. */
(() => {
  const O = window.O;
  const Speech = (O.Speech = {});
  Speech.micOk = () => !!(navigator.mediaDevices?.getUserMedia) && window.isSecureContext;
  Speech.micWhy = () => window.isSecureContext ? (navigator.mediaDevices ? '' : "This browser can't record audio.")
    : 'Browsers only allow the microphone on a secure page (https, or this computer itself). Open OMEGA through its https address to talk; hearing works everywhere.';

  // ---- playing -----------------------------------------------------------------------------------
  let current = null;
  Speech.say = async (text, opts = {}) => {
    const r = await fetch('/api/speech/say', { method: 'POST', headers: O.headers(), body: JSON.stringify({ text, ...opts }) });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`);
    return URL.createObjectURL(await r.blob());
  };
  Speech.play = (url) => new Promise((resolve) => {
    Speech.stop();
    const a = new Audio(url);
    current = a;
    a.onended = a.onerror = () => { if (current === a) current = null; URL.revokeObjectURL(url); resolve(); };
    a.play().catch(() => resolve());
  });
  Speech.stop = () => { if (current) { current.pause(); current.onended?.(); current = null; } };
  /** Say it now (fetch then play). Returns when it finished playing. */
  Speech.speak = async (text, opts) => Speech.play(await Speech.say(text, opts));

  /** A queue that fetches each sentence's audio as soon as it arrives and plays them back to back. */
  Speech.queue = (opts = {}) => {
    const items = []; let playing = false, stopped = false, onIdle = null;
    async function pump() {
      if (playing) return;
      playing = true;
      while (items.length && !stopped) {
        const next = items.shift();
        let url; try { url = await next; } catch (e) { opts.onError?.(e); continue; }
        if (stopped) break;
        opts.onSpeak?.(true);
        await Speech.play(url);
      }
      playing = false; opts.onSpeak?.(false);
      if (!items.length) { onIdle?.(); onIdle = null; }
    }
    return {
      add(text) { if (stopped) return; items.push(Speech.say(text, opts.voice)); pump(); },
      stop() { stopped = true; items.length = 0; Speech.stop(); onIdle?.(); onIdle = null; },
      idle() { return new Promise((res) => { if (!playing && !items.length) res(); else onIdle = res; }); },
    };
  };

  // ---- recording -------------------------------------------------------------------------------------
  function wav16k(chunks, rate) {
    const len = chunks.reduce((n, c) => n + c.length, 0), all = new Float32Array(len);
    let o = 0; for (const c of chunks) { all.set(c, o); o += c.length; }
    const ratio = rate / 16000, n = Math.floor(len / ratio), pcm = new Int16Array(n);
    for (let i = 0; i < n; i++) {
      const s = Math.max(-1, Math.min(1, all[Math.floor(i * ratio)] || 0));
      pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    const buf = new ArrayBuffer(44 + pcm.byteLength), v = new DataView(buf);
    const w = (p, s) => [...s].forEach((ch, i) => v.setUint8(p + i, ch.charCodeAt(0)));
    w(0, 'RIFF'); v.setUint32(4, 36 + pcm.byteLength, true); w(8, 'WAVE'); w(12, 'fmt ');
    v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, 16000, true);
    v.setUint32(28, 32000, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); w(36, 'data'); v.setUint32(40, pcm.byteLength, true);
    new Int16Array(buf, 44).set(pcm);
    return new Blob([buf], { type: 'audio/wav' });
  }

  /**
   * Listen until the speaker stops (voice activity by loudness): resolves with a WAV blob, or null if
   * nothing was said. opts: {maxMs, silenceMs, onLevel(0..1), onSpeech(bool), signal: {stop}}.
   */
  Speech.record = async (opts = {}) => {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, channelCount: 1 } });
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const src = ctx.createMediaStreamSource(stream), proc = ctx.createScriptProcessor(4096, 1, 1);
    const chunks = [], pre = [];
    let floor = 0.005, talking = false, lastVoice = 0, started = 0, heard = false;
    const t0 = performance.now(), silenceMs = opts.silenceMs ?? 900, maxMs = opts.maxMs ?? 30000;
    return new Promise((resolve) => {
      let done = false;
      const finish = (ok) => {
        if (done) return; done = true;
        proc.disconnect(); src.disconnect(); stream.getTracks().forEach((t) => t.stop()); ctx.close();
        resolve(ok && heard ? wav16k(chunks, ctx.sampleRate) : null);
      };
      if (opts.signal) opts.signal.stop = () => finish(true);
      proc.onaudioprocess = (e) => {
        const x = new Float32Array(e.inputBuffer.getChannelData(0));
        let sum = 0; for (let i = 0; i < x.length; i++) sum += x[i] * x[i];
        const rms = Math.sqrt(sum / x.length), now = performance.now();
        if (!talking) floor = floor * 0.95 + rms * 0.05;
        const loud = rms > Math.max(0.012, floor * 3);
        opts.onLevel?.(Math.min(1, rms * 12));
        if (loud) { lastVoice = now; if (!talking) { talking = true; started = now; opts.onSpeech?.(true); chunks.push(...pre); } }
        if (talking) chunks.push(x); else { pre.push(x); if (pre.length > 3) pre.shift(); }
        if (talking && now - started > 250) heard = true;
        if (talking && now - lastVoice > silenceMs) { opts.onSpeech?.(false); finish(true); }
        if (now - t0 > maxMs) finish(true);
        if (!talking && opts.idleMs && now - t0 > opts.idleMs) finish(false);
      };
      src.connect(proc); proc.connect(ctx.destination);
    });
  };

  /** Record one utterance and turn it into text on the node. target/lang add Pŷr's word-by-word check. */
  Speech.hear = async (opts = {}) => {
    const blob = await Speech.record(opts);
    if (!blob) return null;
    const q = new URLSearchParams();
    if (opts.target) { q.set('target', opts.target); q.set('lang', opts.lang || 'en'); }
    const r = await fetch(`/api/speech/listen${q.toString() ? '?' + q : ''}`, { method: 'POST', headers: { ...O.headers(false), 'Content-Type': 'audio/wav' }, body: blob });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`);
    return r.json();
  };
})();
