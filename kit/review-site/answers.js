// answers.js: the human's answer box. Part of the game dev kit (review-site/);
// loaded by site.js. Docs: REVIEW-SITE.md ("Answering").
//
// Review pages: the review's questions (send_review.py --ask, kept in
// review.json, so they reach the page through reviews.js) become a form:
// the options with the agent's proposal preselected, "Other", and a
// **Pow Wow** box ("let's talk this through" instead of an answer), plus a
// comment per question. "Save answers" downloads answers_<review>.md.
//
// Reviews home: each Needs-you item that isn't a review gets the same kind
// of answer (proposals: Approve / Decline; decisions: a short answer) with a
// Pow Wow box; "Save" downloads decisions_<stamp>.md.
//
// Like redlines and tickets, the files land in Downloads and
// `send_review.py --collect` puts them in the game's docs/studio/inbox/;
// the producer applies the answers and takes Pow Wow items to a chat with
// the human (skill pow-wow).
(function () {
  if (window.__rvAnswers) return;
  window.__rvAnswers = true;
  const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;');
  const p2 = n => String(n).padStart(2, '0');
  const now = () => { const d = new Date();
    return {stamp: `${d.getFullYear()}${p2(d.getMonth() + 1)}${p2(d.getDate())}-${p2(d.getHours())}${p2(d.getMinutes())}${p2(d.getSeconds())}`,
            when: `${d.getFullYear()}-${p2(d.getMonth() + 1)}-${p2(d.getDate())} ${p2(d.getHours())}:${p2(d.getMinutes())}`}; };
  const download = (name, text) => { const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([text], {type: 'text/markdown'})); a.download = name; a.click(); };
  const css = document.createElement('style');
  css.textContent = `.rvans{background:#fff;border-radius:8px;box-shadow:0 1px 3px #0002;padding:.75rem 1rem;margin:0 0 1.5rem;max-width:60rem}
    .rvans h2{margin:.1rem 0 .5rem;font-size:1.1rem} .rvans .q{border-top:1px solid #eee5d8;padding:.6rem 0}
    .rvans .q:first-of-type{border-top:0} .rvans .qt{font-weight:600;margin-bottom:.3rem}
    .rvans label{display:flex;gap:.4rem;align-items:baseline;margin:.15rem 0;cursor:pointer}
    .rvans .prop{font-size:12px;color:#2e7d32;font-weight:600} .rvans input[type=text],.rvans textarea{font:14px system-ui;padding:3px 6px;flex:1}
    .rvans textarea{width:100%;box-sizing:border-box;height:2.6em;margin-top:.25rem} .rvans .row{display:flex;gap:1rem;flex-wrap:wrap;align-items:center}
    .rvans .pw{color:#7b4a12;font-weight:600} .rvans .q.talk .opts{opacity:.35;pointer-events:none}
    .rvans .foot{display:flex;gap:.75rem;align-items:center;justify-content:flex-end;margin-top:.5rem}
    .rvans button{font:600 14px system-ui;padding:6px 14px;border:0;border-radius:4px;background:#2e7d32;color:#fff;cursor:pointer}
    .rvans small{color:#7a7064} .rvans .sent{color:#2e7d32;margin:.2rem 0 .5rem}`;
  document.head.appendChild(css);

  // one question: options (radio) + Other + Pow Wow + comment
  function qHtml(k, q, kind) {
    const opts = (q.options || []).map((o, j) =>
      `<label><input type="radio" name="q${k}" value="${esc(o)}"${j === q.proposal ? ' checked' : ''}>${esc(o)}`
      + `${j === q.proposal ? ' <span class="prop">proposed</span>' : ''}</label>`).join('');
    const other = kind === 'text' || !(q.options || []).length
      ? `<label><input type="radio" name="q${k}" value="__other" ${(q.options || []).length ? '' : 'checked'}>`
        + `<input type="text" data-other="${k}" placeholder="Your answer"></label>`
      : `<label><input type="radio" name="q${k}" value="__other">Other: <input type="text" data-other="${k}" placeholder="your answer"></label>`;
    return `<div class="q" data-k="${k}"><div class="qt">${esc(q.q)}</div><div class="opts">${opts}${other}</div>`
      + `<div class="row"><label class="pw"><input type="checkbox" data-pw="${k}"> Pow Wow: let's talk this one through</label></div>`
      + `<textarea data-c="${k}" placeholder="Comment (optional)"></textarea></div>`;
  }
  function wire(box) {
    box.querySelectorAll('[data-pw]').forEach(c => c.onchange = () => c.closest('.q').classList.toggle('talk', c.checked));
    box.querySelectorAll('[data-other]').forEach(t => t.oninput = () => {
      const r = t.closest('label').querySelector('input[type=radio]'); if (r) r.checked = true; });
  }
  function read(box, k) {
    const q = box.querySelector(`.q[data-k="${k}"]`);
    if (q.querySelector('[data-pw]').checked) return {pw: true, c: q.querySelector('[data-c]').value.trim()};
    const r = q.querySelector('input[type=radio]:checked');
    let a = r ? r.value : '';
    if (a === '__other') a = (q.querySelectorAll('input[type=radio]').length > 1 ? 'Other: ' : '') + q.querySelector('[data-other]').value.trim();
    return {pw: false, a: a, c: q.querySelector('[data-c]').value.trim()};
  }
  function flash(btn, txt) { const t = btn.textContent; btn.textContent = txt; setTimeout(() => btn.textContent = t, 2500); }

  // ---- review pages
  function reviewForm() {
    const RV = window.RV || {}, R = window.REVIEWS || [];
    const me = R.find(r => r.folder === RV.here);
    if (!me || !(me.questions || []).length) return;
    const Q = me.questions;
    const box = document.createElement('div');
    box.className = 'rvans'; box.id = 'answers';
    box.innerHTML = `<h2>Your answers (${Q.length})</h2>` + Q.map((q, k) => qHtml(k, q)).join('')
      + `<textarea id="rvansall" placeholder="Anything else (optional)"></textarea>`
      + `<div class="foot"><small>Saves an answers file to Downloads; say "answered", or Claude picks it up next session.</small>`
      + `<button type="button">Save answers</button></div>`;
    // the form goes after the images (look first, then answer); a link under the note jumps to it
    const note = document.querySelector('.note'), grid = document.querySelector('.grid');
    const after = grid || note;
    if (after) after.parentNode.insertBefore(box, after.nextSibling); else document.body.appendChild(box);
    if (note && grid) {
      const j = document.createElement('p');
      j.innerHTML = `<a href="#answers" style="font-weight:600;color:#2e7d32">Answer the ${Q.length} question${Q.length > 1 ? 's' : ''} \u2193</a> <small>(below the images)</small>`;
      note.parentNode.insertBefore(j, note.nextSibling);
    }
    box.style.marginTop = '1.5rem';
    const submitted = () => {
      const t = window.RVSub && window.RVSub.when('review:' + RV.here, (window.STUDIO || {}).updated);
      if (!t) return;
      let s = box.querySelector('.sent');
      if (!s) { s = document.createElement('p'); s.className = 'sent'; box.insertBefore(s, box.children[1]); }
      s.innerHTML = `<b>\u2713 Submitted ${new Date(t).toLocaleString()}.</b> <small>It has left Needs you; saving again replaces it.</small>`;
    };
    submitted();
    wire(box);
    box.querySelector('button').onclick = e => {
      const t = now();
      let md = `---\nanswers: ${RV.here}\ntitle: ${me.title}\ndept: ${me.dept || ''}\nfiled: ${t.when}\n---\n`;
      Q.forEach((q, k) => {
        const x = read(box, k);
        md += `\n## ${k + 1}. ${q.q}\n` + (x.pw ? 'Answer: POW WOW\n' : `Answer: ${x.a}${q.options && x.a === q.options[q.proposal] ? ' (the proposal)' : ''}\n`)
          + (x.c ? `Comment: ${x.c}\n` : '');
      });
      const all = box.querySelector('#rvansall').value.trim();
      if (all) md += `\n## Anything else\n${all}\n`;
      download(`answers_${RV.here}.md`, md);
      if (window.RVSub) window.RVSub.mark(['review:' + RV.here]);
      flash(e.target, '✓ Saved to Downloads');
      submitted();
    };
  }

  // ---- Reviews home: answer Needs-you items in place
  function needsForm() {
    const nb = document.getElementById('rvneeds'), A = (window.STUDIO || {}).attention || [];
    if (!nb || !A.length || nb.dataset.answers) return;
    const R = window.REVIEWS || [];
    const nq = x => ((R.find(r => r.folder === x.review) || {}).questions || []).length;
    // every item gets a box, except a review whose own page carries an answer form
    const items = A.map((x, k) => ({x: x, k: k})).filter(o => !(o.x.kind === 'review' && nq(o.x)));
    if (!items.length) return;
    const spec = x => x.kind === 'proposal' ? {q: `${x.id} toolkit proposal: ${x.title}`, options: ['Approve', 'Decline'], proposal: -1}
      : x.kind === 'decision' && (x.options || []).length ? {q: `${x.id}: ${x.title}`, options: x.options, proposal: x.proposal ?? -1}
      : x.kind === 'review' ? {q: `${x.id} ${x.title}: what do you think?`, options: ['Looks good', 'Changes needed (say what in the comment)'], proposal: -1}
      : x.kind === 'pow wow' ? {q: `Pow Wow: ${x.title} (${x.id}). Write your thoughts here, or say "pow wow" in chat`, options: []}
      : {q: `${x.id} ${x.title}: ${x.why}`, options: []};
    nb.dataset.answers = '1';
    const box = document.createElement('div');
    box.className = 'rvans';
    box.innerHTML = `<h2>Reply here</h2>` + items.map(o => { const q = spec(o.x); return qHtml(o.k, q, q.options.length ? '' : 'text'); }).join('')
      + `<div class="foot"><small>Saves a decisions file to Downloads for Claude.</small><button type="button">Save</button></div>`;
    nb.appendChild(box);
    wire(box);
    box.querySelector('button').onclick = e => {
      const t = now();
      let md = `---\ndecisions: needs-you\nfiled: ${t.when}\n---\n`, n = 0;
      items.forEach(o => {
        const x = read(box, o.k);
        if (!x.pw && (!x.a || x.a === 'Other: ')) return;
        n++;
        md += `\n## ${o.x.kind} ${o.x.id}: ${o.x.title}\n` + (x.pw ? 'Answer: POW WOW\n' : `Answer: ${x.a}\n`) + (x.c ? `Comment: ${x.c}\n` : '');
      });
      if (!n) { flash(e.target, 'Nothing answered yet'); return; }
      download(`decisions_${t.stamp}.md`, md);
      const done = items.filter(o => { const x = read(box, o.k); return x.pw || (x.a && x.a !== 'Other: '); });
      if (window.RVSub) window.RVSub.mark(done.filter(o => !read(box, o.k).pw).map(o => window.RVSub.key(o.x)));
      flash(e.target, '✓ Saved to Downloads');
    };
  }
  window.RVAnswers = {needs: needsForm};
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', reviewForm); else reviewForm();
  needsForm();   // in case studio.js loaded first
})();
