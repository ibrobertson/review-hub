// site.js: the review site's menu bar, department summaries, Needs-you badge
// and + Ticket form.
// Part of the game dev kit (review-site/); copied into every game's site as
// _site/site.js and loaded by reviews.js. Docs: REVIEW-SITE.md.

(function () {
  // One menu bar on every page of a game's review site. Data: window.REVIEWS
  // and window.DEPTS (reviews.js, from indexer.py) and window.STUDIO
  // (studio.js: Needs you, department numbers; written by board.py and
  // published with send_review.py --board).
  const R = window.REVIEWS || [], D = window.DEPTS || [], el = document.getElementById('rvnav');
  if (!el) return;
  const parts = location.pathname.split('/'), file = parts[parts.length - 1] || 'index.html';
  const here = parts[parts.length - 2], i = R.findIndex(r => r.folder === here);
  const inReview = i >= 0, base = inReview ? '../' : '';
  const page = inReview ? 'review' : file === 'roadmap.html' ? 'roadmap'
    : file.startsWith('dept-') ? 'dept' : 'home';
  const dept = inReview ? R[i].dept : page === 'dept' ? file.slice(5, -5) : '';
  window.RV = {base: base, here: inReview ? here : '', page: page, dept: dept};
  // What the human has saved from this browser (answers, decisions), kept in
  // localStorage per game: those items leave Needs you at once instead of
  // waiting for the producer to collect them and republish the board. A mark
  // only counts while it is newer than the published board (STUDIO.updated):
  // once the producer republishes, the board is the truth again.
  const gkey = 'rvSubmitted:' + parts.slice(0, parts.length - (inReview ? 2 : 1)).join('/');
  const subLoad = () => { try { return JSON.parse(localStorage.getItem(gkey)) || {}; } catch (e) { return {}; } };
  window.RVSub = {
    key: x => x.kind === 'review' ? 'review:' + x.review : x.kind === 'decision' || x.kind === 'pow wow' ? x.kind + ' ' + x.id + ' ' + x.title : x.kind + ' ' + x.id,
    mark(keys) { const m = subLoad(), t = Date.now(); keys.forEach(k => m[k] = t);
      try { localStorage.setItem(gkey, JSON.stringify(m)); } catch (e) {} },
    when(k, updated) {   // ms of a submission newer than the board, else 0
      const t = subLoad()[k] || 0, u = updated ? new Date(updated.replace(' ', 'T')).getTime() : 0;
      return t > u ? t : 0; },
    prune(updated) {     // drop marks the published board already accounts for
      const m = subLoad(), u = updated ? new Date(updated.replace(' ', 'T')).getTime() : 0;
      Object.keys(m).forEach(k => { if (m[k] <= u) delete m[k]; });
      try { localStorage.setItem(gkey, JSON.stringify(m)); } catch (e) {} },
  };
  const game = (document.title.split(':')[0] || 'Reviews').trim();
  const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;');
  const dname = id => (D.find(d => d.id === id) || {name: id}).name;
  const css = document.createElement('style');
  css.textContent = `#rvnav{position:sticky;top:0;z-index:15;display:flex;gap:.4rem;align-items:center;flex-wrap:wrap;
      margin:-2rem -2rem 1rem;padding:.45rem 2rem;background:#2b2620;color:#f6f3ee;font:14px system-ui}
    #rvnav a{color:#f6f3ee;text-decoration:none;padding:3px 10px;border:1px solid #f6f3ee40;border-radius:4px;white-space:nowrap}
    #rvnav a:hover{background:#f6f3ee22} #rvnav a.on{background:#f6f3ee;color:#2b2620}
    #rvnav a.off{opacity:.3;pointer-events:none} #rvnav .brand{font-weight:700;margin-right:.4rem;letter-spacing:.02em;border:0!important}
    #rvnav .dd{position:relative} #rvnav .dd>a::after{content:' ▾';opacity:.7}
    #rvnav .menu{display:none;position:absolute;top:100%;left:0;background:#2b2620;padding:.35rem;border-radius:0 0 6px 6px;
      min-width:16rem;max-height:70vh;overflow:auto;box-shadow:0 6px 16px #0007;z-index:16}
    #rvnav .dd:hover .menu,#rvnav .dd:focus-within .menu{display:grid;gap:1px}
    #rvnav .menu a{border:0;padding:5px 8px;white-space:normal;display:flex;justify-content:space-between;gap:1rem}
    #rvnav .menu small{opacity:.6} #rvnav .menu hr{border:0;border-top:1px solid #f6f3ee33;margin:3px 0}
    #rvnav .sep{width:1px;align-self:stretch;background:#f6f3ee33;margin:0 .3rem}
    #rvnav .tag{font-weight:600;opacity:.85}
    #rvnav select{flex:1;min-width:10rem;max-width:28rem;font:14px system-ui;padding:3px}
    #rvnav .n{opacity:.7;white-space:nowrap} #rvright{margin-left:auto;display:flex;gap:.5rem;align-items:center}
    #rvnav .need{background:#b23a1e;border-color:#b23a1e;font-weight:600}`;
  document.head.appendChild(css);
  const count = id => R.filter(r => r.dept === id).length;
  const reviewsMenu = `<a href="${base}index.html"><b>All departments</b><small>${R.length}</small></a><hr>`
    + D.map(d => `<a href="${base}dept-${d.id}.html"${d.id === dept ? ' class="on"' : ''}>${esc(d.name)}<small>${count(d.id)}</small></a>`).join('');
  // on a review page, Older/Newer stay inside its department
  const DR = inReview ? R.filter(r => r.dept === dept) : [], j = DR.findIndex(r => r.folder === here);
  const link = (k, txt) => { const r = DR[k]; return `<a class="${r ? '' : 'off'}" href="${r ? base + r.folder + '/index.html' : '#'}">${txt}</a>`; };
  const onReviews = ['home', 'dept', 'review'].includes(page);
  // the game name is a menu of every game on the review site (games.js, written by indexer.py)
  const slug = location.pathname.split('/')[location.pathname.split('/').length - (inReview ? 3 : 2)];
  let html = (window.REVIEW_SITE
      ? `<div class="dd"><a class="brand" href="${base}../index.html" title="All games">${esc(game)}</a>`
        + `<div class="menu" id="rvgames"><a href="${base}../index.html"><b>All games</b></a><hr>`
        + `<a class="on" href="${base}index.html">${esc(game)}</a></div></div>`
      : `<span class="brand">${esc(game)}</span>`)
    + `<div class="dd"><a href="${base}index.html"${onReviews ? ' class="on"' : ''}>Reviews${dept ? ': ' + esc(dname(dept)) : ''}</a>`
    + `<div class="menu">${reviewsMenu}</div></div>`
    + `<a href="${base}roadmap.html"${page === 'roadmap' ? ' class="on"' : ''}>Roadmap</a>`
    ;
  if (inReview) {
    const opts = DR.map((r, k) => `<option value="${r.folder}"${k === j ? ' selected' : ''}>${esc(r.time)}  ${esc(r.title)}</option>`).join('');
    html += `<span class="sep"></span><span class="tag">${esc(dname(dept))}</span>${link(j + 1, '◀ Older')}`
      + `<select title="Jump to a ${esc(dname(dept))} review">${opts}</select>`
      + `${link(j - 1, 'Newer ▶')}<span class="n">${DR.length - j} of ${DR.length}</span>`;
  }
  el.innerHTML = html + '<span id="rvright"></span>';
  const sel = el.querySelector('select');
  if (sel) sel.onchange = e => location.href = '../' + e.target.value + '/index.html';
  document.addEventListener('keydown', e => {
    if (!inReview || /TEXTAREA|INPUT|SELECT/.test(e.target.tagName) || document.getElementById('rvv')?.style.display === 'flex'
        || document.getElementById('tkm')?.style.display === 'flex') return;
    const k = e.key === 'ArrowLeft' ? j + 1 : e.key === 'ArrowRight' ? j - 1 : null;
    if (k !== null && DR[k]) location.href = '../' + DR[k].folder + '/index.html';
  });

  if (window.REVIEW_SITE) {
    const gs = document.createElement('script');
    gs.src = base + '../games.js';
    gs.onload = () => {
      const G = window.GAMES || [];
      if (!G.length) return;
      document.getElementById('rvgames').innerHTML = `<a href="${base}../index.html"><b>All games</b><small>${G.length}</small></a><hr>`
        + G.map(g => `<a href="${base}../${g.slug}/index.html"${g.slug === slug ? ' class="on"' : ''}>${esc(g.name)}`
          + `<small>${g.reviews} reviews${g.latest ? ' \u00b7 ' + esc(g.latest.slice(0, 10)) : ''}</small></a>`).join('');
    };
    document.head.appendChild(gs);
  }
  if (inReview || page === 'home') { const an = document.createElement('script'); an.src = base + '_site/answers.js'; document.head.appendChild(an); }
  if (inReview) { const vw = document.createElement('script'); vw.src = base + '_site/viewer.js'; document.head.appendChild(vw); }

  // studio.js: Needs-you badge and list, department numbers
  const st = document.createElement('script');
  st.src = base + 'studio.js';
  st.onload = () => {
    const S = window.STUDIO || {};
    window.RVSub.prune(S.updated);
    const all = S.attention || [];
    const sent = all.filter(x => window.RVSub.when(window.RVSub.key(x), S.updated));
    const A = S.attention = all.filter(x => !sent.includes(x));
    if (A.length) {
      const n = document.createElement('a');
      n.className = 'need'; n.href = base + 'index.html#needs';
      n.textContent = 'Needs you: ' + A.length;
      n.title = A.map(x => x.kind + ' ' + x.id + ': ' + x.title).join('\n');
      const right = document.getElementById('rvright');
      right.insertBefore(n, right.firstChild);
    }
    const nb = document.getElementById('rvneeds');
    if (nb) nb.innerHTML = A.length
      ? `<h2 id="needs" class="w">Needs you (${A.length})</h2><ul>` + A.map(x => `<li><b>${esc(x.kind === 'pow wow' ? 'Pow Wow' : x.kind)}</b> ${esc(x.id)} ${esc(x.title)}: ${esc(x.why)}`
          + (x.review ? (n => ` <a href="${base}${esc(x.review)}/index.html${n ? '#answers' : ''}">${n ? `answer ${n} question${n > 1 ? 's' : ''} there` : 'open review'}</a>`)
              (x.kind === 'review' ? ((R.find(r => r.folder === x.review) || {}).questions || []).length : 0) : '') + '</li>').join('') + '</ul>'
      + (A.length ? '<p class="upd">Every item can be answered here or on its review page; Save puts the file in Downloads for Claude.</p>' : '')
      : `<p id="needs" class="upd">Nothing needs you right now.</p>`;
    if (nb && sent.length) nb.insertAdjacentHTML('beforeend', `<p class="upd">Submitted, waiting for Claude to collect (${sent.length}): `
      + sent.map(x => `${esc(x.id)} ${esc(x.title)}`).join('; ') + '</p>');
    if (nb && window.RVAnswers) window.RVAnswers.needs();
    const ms = S.milestone || 'M1', deps = S.depts || {};
    document.querySelectorAll('.sum[data-dept]').forEach(s => {
      const x = deps[s.dataset.dept];
      s.innerHTML = x ? `<span>${x.open} open</span><span>${x.cur_open} ${ms} open</span><span>${x.in_progress} in progress</span>`
        + (x.waiting ? `<span class="w">${x.waiting} waiting on you</span>` : '') + `<span>${x.done} done</span>` : '<span>no backlog</span>';
    });
    const box = document.getElementById('rvdept');
    if (box) {
      const x = deps[box.dataset.dept];
      if (!x) { box.innerHTML = '<p class="empty">No backlog for this department yet.</p>'; return; }
      const row = (k, v, w) => `<div class="k${w ? ' w' : ''}"><b>${v}</b><span>${k}</span></div>`;
      box.innerHTML = `<div class="kpis">${row('open', x.open)}${row(ms + ' open', x.cur_open)}${row('in progress', x.in_progress)}`
        + `${row('waiting on you', x.waiting, x.waiting)}${row('done', x.done)}${row('total', x.total)}</div>`
        + (x.orders && x.orders.length ? `<h2>Work orders</h2><ul class="wo">` + x.orders.map(o =>
            `<li><b>${esc(o.id)}</b> ${esc(o.title)} <small>${esc(o.status)}${o.owner ? ' · ' + esc(o.owner) : ''}</small></li>`).join('') + '</ul>' : '')
        + (x.backlog_html ? `<details><summary><b>Backlog</b> <small>${x.open} open of ${x.total}</small></summary>${x.backlog_html}</details>` : '')
        + (S.updated ? `<p class="upd">Numbers as of ${esc(S.updated)} (the producer publishes them with send_review.py --board).</p>` : '');
    }
  };
  document.head.appendChild(st);
})();

(function () {
  // "+ Ticket": the human files a ticket from any review page or the overview.
  // It downloads ticket_<stamp>_<slug>.md (like Redline); `send_review.py
  // --collect` puts it in the game's docs/studio/inbox/ for the producer.
  const slot = document.getElementById('rvright');
  if (!slot) return;
  const here = (window.RV || {}).here || '';
  const css = document.createElement('style');
  css.textContent = `#tkb{font:600 13px system-ui;background:#2e7d32;color:#fff;border:0;border-radius:4px;padding:4px 12px;cursor:pointer}
    #tkm{position:fixed;inset:0;background:#000a;display:none;align-items:center;justify-content:center;z-index:20}
    #tkm form{background:#f6f3ee;color:#2b2620;border-radius:8px;padding:1rem 1.25rem;width:min(40rem,94vw);font:14px system-ui;display:grid;gap:.5rem}
    #tkm label{display:grid;gap:.15rem;font-weight:600} #tkm input,#tkm select,#tkm textarea{font:14px system-ui;padding:4px 6px}
    #tkm textarea{height:9em} #tkm .row{display:grid;grid-template-columns:repeat(4,1fr);gap:.5rem}
    #tkm .btns{display:flex;gap:.5rem;justify-content:flex-end} #tkm button{font:600 14px system-ui;padding:6px 14px;border:0;border-radius:4px;cursor:pointer}
    #tkm .ok{background:#2e7d32;color:#fff} #tkm small{color:#7a7064;font-weight:400}`;
  document.head.appendChild(css);
  const sel = (id, opts) => `<select id="${id}">${opts.map(o => `<option>${o}</option>`).join('')}</select>`;
  const b = document.createElement('button'); b.id = 'tkb'; b.textContent = '+ Ticket'; b.type = 'button';
  slot.appendChild(b);
  const m = document.createElement('div'); m.id = 'tkm';
  m.innerHTML = `<form><b>New ticket for the studio</b>
    <label>Title<input id="tkt" required placeholder="One line: what you want or what's wrong"></label>
    <div class="row">
      <label>Type${sel('tky', ['bug', 'idea', 'art note', 'task', 'question'])}</label>
      <label>Area${sel('tka', ['unsure', ...(window.DEPTS || []).map(d => d.id), 'kit'])}</label>
      <label>Priority${sel('tkp', ['soon', 'now', 'later'])}</label>
      <label>Milestone${sel('tkms', ['producer decides', 'M1', 'M2', 'M3', 'M4', 'M5', 'M6', 'parked'])}</label>
    </div>
    <label>Details<textarea id="tkd" placeholder="What, where, why. Mention image names from this review if it's about one."></textarea></label>
    <small>${here ? 'Linked to this review: ' + here : 'Not linked to a review'}. Saves a ticket file to Downloads; tell Claude, or it's picked up with the next redline collect.</small>
    <div class="btns"><button type="button" id="tkx">Cancel</button><button class="ok">Save ticket</button></div></form>`;
  document.body.appendChild(m);
  const v = id => document.getElementById(id).value.trim();
  b.onclick = () => {
    m.style.display = 'flex';
    const dep = (window.RV || {}).dept;
    if (dep && [...document.getElementById('tka').options].some(o => o.value === dep)) document.getElementById('tka').value = dep;
    document.getElementById('tkt').focus();
  };
  document.getElementById('tkx').onclick = () => m.style.display = 'none';
  m.querySelector('form').onsubmit = e => {
    e.preventDefault();
    const d = new Date(), p = n => String(n).padStart(2, '0');
    const stamp = `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}${p(d.getSeconds())}`;
    const when = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
    const title = v('tkt').replace(/\n/g, ' ');
    const md = `---\nticket: T-${stamp}\ntitle: ${title}\ntype: ${v('tky')}\narea: ${v('tka')}\npriority: ${v('tkp')}\n`
      + `milestone: ${v('tkms')}\nreview: ${here}\nfiled: ${when}\n---\n\n${v('tkd')}\n`;
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([md], {type: 'text/markdown'}));
    a.download = `ticket_${stamp}_${title.toLowerCase().replace(/[^a-z0-9]+/g, '-').slice(0, 40).replace(/-+$/, '')}.md`;
    a.click(); m.style.display = 'none'; m.querySelector('form').reset();
    b.textContent = '✓ Ticket saved'; setTimeout(() => b.textContent = '+ Ticket', 2500);
  };
})();
