// viewer.js: the image and video viewer on review pages, with markup tools.
// Click any image: it opens large, ready to mark up (pen on). Draw (red pen) |
//   Highlight (yellow) | Text (click the image, type, Enter) | Undo | Clear |
//   an overall comment. Esc or x closes it; <- / -> step through the images.
//   A redline is saved only if something was marked or commented: on Save,
//   or automatically when closing or moving on. It downloads as one PNG with
//   the marks, labels and comment: redline_<review>__<image>.png
//   (send_review.py --collect picks it up). Nothing marked, nothing saved.
// Videos: click a clip (or its Comment button): it plays large with controls,
//   speed (0.25x-1x), frame step (, and .) and "Comment at 0:03" (pauses,
//   type, Enter); Save downloads redline_<review>__<clip>.md with the
//   timestamped comments. (Drawing on video frames isn't possible: browsers
//   won't export frames of a file:// video.)
// Part of the game dev kit (review-site/); loaded by site.js on review pages,
// including pages made before it existed. Docs: REVIEW-SITE.md.
(function () {
  if (window.__rvViewer) return;
  window.__rvViewer = true;
  const FOLDER = document.body.dataset.folder || location.pathname.split('/').slice(-2, -1)[0];
  const figs = [...document.querySelectorAll('figure')].filter(f => f.querySelector('img, video'));
  if (!figs.length) return;
  const css = document.createElement('style');
  css.textContent = `#rvv{position:fixed;inset:0;background:#000d;display:none;flex-direction:column;z-index:30;font:14px system-ui}
    #rvv .bar{display:flex;gap:.4rem;align-items:center;padding:.45rem .75rem;background:#2b2620;color:#f6f3ee;flex-wrap:wrap}
    #rvv .bar b{margin-right:.5rem;max-width:30rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    #rvv button{font:600 13px system-ui;padding:5px 11px;border-radius:4px;border:1px solid #f6f3ee55;background:transparent;color:#f6f3ee;cursor:pointer}
    #rvv button.on{background:#f6f3ee;color:#2b2620} #rvv button:disabled{opacity:.35;cursor:default}
    #rvv .sw{display:inline-block;width:.7em;height:.7em;border-radius:50%;margin-right:.35em;vertical-align:-.05em}
    #rvv textarea{flex:1;min-width:14rem;height:2.4em;font:13px system-ui;padding:3px 6px;border-radius:4px;border:0}
    #rvv .save{background:#2e7d32;border-color:#2e7d32} #rvv .x{font-size:20px;line-height:1;padding:2px 10px;margin-left:.25rem}
    #rvv .stage{flex:1;display:flex;align-items:center;justify-content:center;overflow:hidden;position:relative}
    #rvv #rvvb{display:contents} #rvv #rvlist{white-space:pre-wrap;max-height:7em;overflow:auto;color:#f6f3ee}
    #rvv canvas,#rvv .only{max-width:96vw;max-height:calc(100vh - 7rem);box-shadow:0 4px 30px #000a;background:#fff}
    #rvv canvas.draw{cursor:crosshair} #rvv canvas.text{cursor:text}
    #rvv .hint{color:#f6f3eebb;font-size:12.5px;padding:.25rem .75rem;background:#2b2620}
    #rvv input.tx{position:fixed;z-index:31;font:600 16px system-ui;padding:2px 5px;border:2px solid #e53935;border-radius:3px;min-width:12rem}
    figure img{cursor:zoom-in} figure button.rl{display:none!important}`;
  document.head.appendChild(css);
  const v = document.createElement('div');
  v.id = 'rvv';
  v.innerHTML = `<div class="bar"><b id="rvcap"></b>
    <button data-mode="draw"><span class="sw" style="background:#e53935"></span>Draw</button>
    <button data-mode="hl"><span class="sw" style="background:#fdd835"></span>Highlight</button>
    <button data-mode="text"><b style="margin:0">T</b> Text</button>
    <span id="rvvb"><button data-rate="0.25">¼x</button><button data-rate="0.5">½x</button><button data-rate="1">1x</button>
    <button id="rvfb" title="Back one frame (,)">◀|</button><button id="rvff" title="Forward one frame (.)">|▶</button>
    <button id="rvcm">Comment at 0:00</button></span>
    <button id="rvund">Undo</button><button id="rvclr">Clear</button>
    <textarea id="rvnotes" placeholder="Overall comment (saved under the image)"></textarea>
    <button class="save" id="rvsave">Save redline</button>
    <button class="x" id="rvx" title="Close (Esc)">×</button></div>
    <div class="hint" id="rvhint"></div>
    <div class="stage"><canvas id="rvc"></canvas><img class="only" id="rvimg"><video class="only" id="rvvid" controls loop playsinline></video></div>
    <div class="hint" id="rvlist"></div>`;
  document.body.appendChild(v);
  const cv = v.querySelector('#rvc'), cx = cv.getContext('2d'), only = v.querySelector('#rvimg');
  const hint = v.querySelector('#rvhint'), notes = v.querySelector('#rvnotes');
  const vid = v.querySelector('#rvvid'), list = v.querySelector('#rvlist'), vbar = v.querySelector('#rvvb');
  let isVid = false, comments = [];
  const tc = s => { const m = Math.floor(s / 60), x = s - m * 60; return m + ':' + (x < 10 ? '0' : '') + x.toFixed(1); };
  const showList = () => list.textContent = comments.map(c => tc(c.t) + '  ' + c.s).join('\n');
  let idx = 0, img = null, marks = [], cur = null, mode = 'view', editable = false, name = '', input = null;
  const TAIL = ' · ← → other images · Esc or × to close (saves a redline only if you marked something)';
  const HINTS = {draw: 'Draw on the image' + TAIL, hl: 'Highlight an area' + TAIL,
    text: 'Click where the comment goes, type, Enter' + TAIL};
  let saved = true;   // nothing unsaved yet
  const dirty = () => !saved && (marks.length > 0 || notes.value.trim() !== '' || comments.length > 0);
  const upd = () => { const s = v.querySelector('#rvsave'); s.disabled = !(marks.length || notes.value.trim() || comments.length); };
  notes.oninput = () => { saved = false; upd(); };
  const fs = () => Math.max(16, Math.round(cv.width / 55));
  function redraw() {
    if (!img) return;
    cx.globalAlpha = 1; cx.drawImage(img, 0, 0);
    for (const m of marks) {
      if (m.t === 'text') {
        cx.font = `600 ${m.f}px system-ui`;
        const w = cx.measureText(m.s).width;
        cx.fillStyle = '#fffffff0'; cx.fillRect(m.x - 4, m.y - m.f, w + 8, m.f * 1.3);
        cx.strokeStyle = '#e53935'; cx.lineWidth = 2; cx.strokeRect(m.x - 4, m.y - m.f, w + 8, m.f * 1.3);
        cx.fillStyle = '#b71c1c'; cx.fillText(m.s, m.x, m.y + m.f * .1);
        continue;
      }
      cx.strokeStyle = m.c; cx.lineWidth = m.w; cx.lineCap = cx.lineJoin = 'round';
      cx.globalAlpha = m.c === '#fdd835' ? 0.55 : 1; cx.beginPath();
      m.p.forEach((q, k) => k ? cx.lineTo(q[0], q[1]) : cx.moveTo(q[0], q[1])); cx.stroke(); cx.globalAlpha = 1;
    }
  }
  function setMode(m) {
    if (!editable) m = 'view';
    commitText(); mode = m;
    v.querySelectorAll('[data-mode]').forEach(b => b.classList.toggle('on', b.dataset.mode === m));
    cv.className = m === 'draw' || m === 'hl' ? 'draw' : m === 'text' ? 'text' : '';
    hint.textContent = isVid ? 'Esc or × to close · space play/pause · , . step a frame · Comment at the current time, then Save'
      : editable ? HINTS[m] : 'Esc or × to close · ← → other images · (this image has no markup copy, so it can only be viewed)';
  }
  function open(k) {
    commitText(); autosave();
    idx = (k + figs.length) % figs.length;
    const f = figs[idx], im = f.querySelector('img'), btn = f.querySelector('button.rl'), fv = f.querySelector('video');
    isVid = !!fv; comments = []; showList(); vid.pause();
    vbar.style.display = isVid ? 'contents' : 'none';
    v.querySelectorAll('[data-mode]').forEach(b => b.style.display = isVid ? 'none' : '');
    const cap = f.querySelector('figcaption');
    v.querySelector('#rvcap').textContent = btn ? btn.dataset.cap : (cap ? cap.textContent.replace('Redline', '').trim() : '');
    name = btn ? btn.dataset.name : decodeURIComponent((im || fv).getAttribute('src'));
    editable = isVid || !!(btn && btn.dataset.src);
    marks = []; notes.value = ''; saved = true;
    v.querySelectorAll('[data-mode],#rvund,#rvclr,#rvnotes,#rvsave').forEach(e => e.disabled = !editable);
    vid.style.display = 'none';
    if (isVid) {
      img = null; cv.style.display = 'none'; only.style.display = 'none'; vid.style.display = '';
      vid.src = fv.getAttribute('src'); vid.playbackRate = 1; vid.play().catch(() => {});
    } else if (editable) {
      only.style.display = 'none'; cv.style.display = '';
      img = new Image();
      img.onload = () => { cv.width = img.width; cv.height = img.height; redraw(); };
      img.src = btn.dataset.src;
    } else {
      img = null; cv.style.display = 'none'; only.style.display = ''; only.src = im.src;
    }
    v.style.display = 'flex';
    setMode('draw'); upd();
  }
  function close() { commitText(); autosave(); vid.pause(); v.style.display = 'none'; }
  function autosave() { if (v.style.display === 'flex' && dirty()) save(); }
  const step = d => { vid.pause(); vid.currentTime = Math.max(0, vid.currentTime + d / 30); };
  v.querySelectorAll('[data-rate]').forEach(b => b.onclick = () => { vid.playbackRate = +b.dataset.rate;
    v.querySelectorAll('[data-rate]').forEach(x => x.classList.toggle('on', x === b)); });
  v.querySelector('#rvfb').onclick = () => step(-1);
  v.querySelector('#rvff').onclick = () => step(1);
  const cmb = v.querySelector('#rvcm');
  vid.ontimeupdate = () => cmb.textContent = 'Comment at ' + tc(vid.currentTime);
  cmb.onclick = () => {
    commitText(); vid.pause();
    const r = cmb.getBoundingClientRect(), t = vid.currentTime;
    input = document.createElement('input');
    input.className = 'tx'; input.placeholder = 'Comment at ' + tc(t) + ', then Enter';
    input.style.left = r.left + 'px'; input.style.top = (r.bottom + 6) + 'px';
    input.dataset.vt = t;
    document.body.appendChild(input);
    setTimeout(() => input && input.focus(), 0);
    input.onkeydown = ev => {
      if (ev.key === 'Enter') { ev.preventDefault(); commitText(); }
      else if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); commitText(true); }
    };
  };
  const pos = e => { const r = cv.getBoundingClientRect(); return [(e.clientX - r.left) * cv.width / r.width, (e.clientY - r.top) * cv.height / r.height]; };
  cv.onpointerdown = e => {
    if (mode === 'draw' || mode === 'hl') {
      cv.setPointerCapture(e.pointerId);
      const hl = mode === 'hl';
      cur = {t: 'line', c: hl ? '#fdd835' : '#e53935', w: Math.max(3, cv.width / 260) * (hl ? 4 : 1), p: [pos(e)]};
      marks.push(cur); saved = false; upd();
    } else if (mode === 'text') {
      commitText();
      const [x, y] = pos(e);
      input = document.createElement('input');
      input.className = 'tx'; input.placeholder = 'Comment, then Enter';
      input.style.left = e.clientX + 'px'; input.style.top = (e.clientY - 14) + 'px';
      input.dataset.x = x; input.dataset.y = y;
      document.body.appendChild(input);
      setTimeout(() => input && input.focus(), 0);
      input.onkeydown = ev => {
        if (ev.key === 'Enter') { ev.preventDefault(); commitText(); }
        else if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); commitText(true); }
      };
    }
  };
  cv.onpointermove = e => { if (cur) { cur.p.push(pos(e)); redraw(); } };
  cv.onpointerup = () => { cur = null; };
  function commitText(cancel) {
    if (!input) return;
    const s = input.value.trim(), x = +input.dataset.x, y = +input.dataset.y;
    const vt = input.dataset.vt;
    input.remove(); input = null;
    if (vt !== undefined) {
      if (!cancel && s) { comments.push({t: +vt, s: s}); comments.sort((a, b) => a.t - b.t); showList(); saved = false; upd(); }
      return;
    }
    if (!cancel && s) { marks.push({t: 'text', s: s, x: x, y: y, f: fs()}); redraw(); saved = false; upd(); }
  }
  v.querySelectorAll('[data-mode]').forEach(b => b.onclick = () => setMode(b.dataset.mode));
  v.querySelector('#rvund').onclick = () => { if (isVid) { comments.pop(); showList(); } else { marks.pop(); redraw(); } upd(); };
  v.querySelector('#rvclr').onclick = () => { if (isVid) { comments = []; showList(); } else { marks = []; redraw(); } upd(); };
  v.querySelector('#rvx').onclick = close;
  v.querySelector('.stage').onclick = e => { if (e.target.classList.contains('stage')) close(); };
  document.addEventListener('keydown', e => {
    if (v.style.display !== 'flex') return;
    if (e.target === notes || e.target === input) { if (e.key === 'Escape') notes.blur(); return; }
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); }
    else if (isVid && (e.key === ',' || e.key === '.')) { e.preventDefault(); step(e.key === ',' ? -1 : 1); }
    else if (isVid && e.key === ' ') { e.preventDefault(); vid.paused ? vid.play() : vid.pause(); }
    else if (!isVid && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) {
      e.preventDefault(); e.stopPropagation(); open(idx + (e.key === 'ArrowLeft' ? -1 : 1));
    }
  }, true);
  const flash = () => { const s = v.querySelector('#rvsave'); s.textContent = '✓ Saved to Downloads';
    setTimeout(() => s.textContent = 'Save redline', 2500); };
  const base = () => 'redline_' + FOLDER + '__' + name.replace(/[^A-Za-z0-9._-]+/g, '_').replace(/\.[a-z0-9]+$/i, '');
  v.querySelector('#rvsave').onclick = () => { commitText(); save(); };
  function save() {
    if (!(marks.length || notes.value.trim() || comments.length)) return;
    saved = true;
    if (isVid) {
      const md = `# Video comments: ${name}\n\nReview: ${FOLDER}\n\n` + comments.map(c => `- **${tc(c.t)}** ${c.s}`).join('\n')
        + (notes.value.trim() ? `\n\n## Overall\n\n${notes.value.trim()}\n` : '\n');
      const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([md], {type: 'text/markdown'}));
      a.download = base() + '.md'; a.click(); flash(); return;
    }
    const text = notes.value.trim(), f = fs(), lines = [];
    const out = document.createElement('canvas'), oc = out.getContext('2d');
    oc.font = f + 'px system-ui';
    const labels = marks.filter(m => m.t === 'text').map((m, k) => m.s);
    for (const para of (text || (labels.length ? '' : '(no notes)')).split('\n')) {
      if (!para && !text) continue;
      let line = ''; for (const w of para.split(' ')) {
        if (oc.measureText(line + w).width > cv.width - 2 * f) { lines.push(line); line = ''; } line += w + ' ';
      } lines.push(line);
    }
    out.width = cv.width; out.height = cv.height + (lines.length + 1.5) * f * 1.35;
    oc.fillStyle = '#fff'; oc.fillRect(0, 0, out.width, out.height); oc.drawImage(cv, 0, 0);
    oc.fillStyle = '#111'; oc.font = f + 'px system-ui';
    lines.forEach((l, k) => oc.fillText(l, f, cv.height + (k + 1.2) * f * 1.35));
    const fname = base() + '.png';
    out.toBlob(b => {
      const a = document.createElement('a'); a.href = URL.createObjectURL(b);
      a.download = fname;
      a.click(); flash();
    }, 'image/png');
  }
  // take over image clicks and Redline buttons (old pages had their own; capture phase wins)
  document.addEventListener('click', e => {
    const f = e.target.closest && e.target.closest('figure');
    if (!f || v.contains(e.target)) return;
    const k = figs.indexOf(f);
    if (k < 0) return;
    const btn = e.target.closest('button.rl'), im = e.target.closest('img, video');
    if (!btn && !im) return;
    e.preventDefault(); e.stopPropagation();
    open(k);
  }, true);
})();
