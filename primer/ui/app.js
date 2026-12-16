(() => {
  'use strict';
  const $ = (selector, root = document) => root.querySelector(selector);
  const state = { level: 'beginner', videoId: null, course: null, lessonId: null, sections: [], idx: 0, poll: null };
  let api = null;

  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  marked.use({ renderer: { html() { return ''; } } }); // never render raw HTML coming from the model
  const md = (text) => marked.parse(String(text || ''), { gfm: true });
  const view = () => $('#view');
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  async function call(name, ...args) {
    const result = await api[name](...args);
    if (result && result.error) throw new Error(result.error);
    return result;
  }

  function splitSections(markdown) {
    const parts = String(markdown || '').split(/^##\s+/m);
    return parts.slice(1).map((part) => {
      const newline = part.indexOf('\n');
      const title = (newline === -1 ? part : part.slice(0, newline)).trim();
      return { title, body: newline === -1 ? '' : part.slice(newline + 1).trim() };
    }).filter((s) => s.title);
  }

  function scrollTop() {
    const main = $('main');
    if (main) main.scrollTop = 0;
    if (typeof window.scrollTo === 'function') { try { window.scrollTo(0, 0); } catch (_) { /* not available */ } }
  }

  function showError(container, message) {
    container.innerHTML = `<p class="error">${esc(message)}</p>`;
  }

  // ---------- setup & home ----------
  async function init() {
    api = window.pywebview.api;
    stopPolling();
    try {
      const cfg = await call('get_config');
      if (!cfg.has_key) return showSetup(cfg);
      await showHome();
    } catch (e) { view().innerHTML = `<div class="hero"><p class="error">${esc(e.message)}</p></div>`; }
  }

  function showSetup(cfg) {
    view().innerHTML = `<div class="hero"><h1>${cfg.has_key ? 'Change your API key' : 'One-time setup'}</h1>
      <p>Primer needs a free Gemini API key. Get one at <a href="https://aistudio.google.com/apikey">aistudio.google.com/apikey</a>
      (sign in with a Google account, click "Create API key"), then paste it below.</p>
      <input id="keyInput" type="password" placeholder="Paste your API key here" autocomplete="off" spellcheck="false">
      <button id="saveKey" class="primary">Save key</button>${cfg.has_key ? ' <button id="cancelKey">Cancel</button>' : ''}
      <p class="muted">The key stays on this computer. It is saved in: ${esc(cfg.env_path)}</p>
      <div id="err" class="error"></div></div>`;
    const save = async () => {
      const button = $('#saveKey');
      button.disabled = true; button.textContent = 'Checking...';
      try { await call('save_key', $('#keyInput').value); await init(); }
      catch (e) { showError($('#err'), e.message); button.disabled = false; button.textContent = 'Save key'; }
    };
    $('#saveKey').onclick = save;
    $('#keyInput').addEventListener('keydown', (e) => { if (e.key === 'Enter') save(); });
    if (cfg.has_key) $('#cancelKey').onclick = showHome;
  }

  async function showHome() {
    stopPolling();
    state.course = null;
    view().innerHTML = `<section class="hero"><h1>Learn from any video</h1>
      <p>Paste a YouTube link. If the video comes with code, add the GitHub repository (or a folder on this PC) too. You can also learn from a repository alone: leave the video link empty.</p>
      <input id="url" placeholder="https://www.youtube.com/watch?v=..." autocomplete="off">
      <input id="repo" placeholder="GitHub repository link or local folder (optional)" autocomplete="off">
      <button id="go" class="primary">Build my course</button><div id="err" class="error"></div></section>
      <section class="library" id="library"></section>`;
    $('#go').onclick = startCourse;
    $('#url').addEventListener('keydown', (e) => { if (e.key === 'Enter') startCourse(); });
    try {
      const { courses } = await call('library');
      if (courses.length) {
        $('#library').innerHTML = '<h3>Your courses</h3>' + courses.map((c) =>
          `<div class="course-row" data-row="${esc(c.video_id)}"><button class="course-item" data-video="${esc(c.video_id)}"><span>${esc(c.title)}</span><span class="muted">${c.done}/${c.lessons} done</span></button><span class="rowact" data-act="${esc(c.video_id)}"><button class="del" data-del="${esc(c.video_id)}">Delete</button></span></div>`).join('');
        $('#library').onclick = async (e) => {
          const del = e.target.closest('[data-del]');
          if (del) { // ask once more before anything is removed
            del.parentElement.innerHTML = `<span class="small">Delete this course and its saved lessons?</span> <button class="danger" data-yes="${del.dataset.del}">Yes, delete</button> <button data-no="${del.dataset.del}">Keep</button>`;
            return;
          }
          const no = e.target.closest('[data-no]');
          if (no) { no.parentElement.innerHTML = `<button class="del" data-del="${no.dataset.no}">Delete</button>`; return; }
          const yes = e.target.closest('[data-yes]');
          if (yes) {
            try { await call('delete_course', yes.dataset.yes); } catch (err) { return showError($('#err'), err.message); }
            const row = $('#library').querySelector(`[data-row="${yes.dataset.yes}"]`);
            if (row) row.remove();
            if (!$('#library').querySelector('.course-row')) $('#library').innerHTML = '';
            return;
          }
          const b = e.target.closest('[data-video]');
          if (b) openCourse(b.dataset.video);
        };
      }
    } catch (_) { /* library is optional */ }
  }

  async function startCourse() {
    const url = $('#url').value.trim();
    const repo = $('#repo').value.trim();
    if (!url && !repo) return showError($('#err'), 'Please paste a YouTube link or a GitHub repository first.');
    try { await call('start', url, repo); } catch (e) { return showError($('#err'), e.message); }
    view().innerHTML = `<section class="progress"><h2><span class="spinner"></span>Building your course</h2>
      <p class="muted">Long videos can take a few minutes the first time. Everything is saved, so next time it opens instantly.</p>
      <ul class="log" id="log"></ul><div id="err"></div></section>`;
    state.poll = setInterval(pollJob, 1000);
  }

  async function pollJob() {
    try {
      const job = await call('job');
      const log = $('#log');
      if (log) log.innerHTML = job.log.map((line) => `<li>${esc(line)}</li>`).join('');
      if (job.state === 'done') { stopPolling(); await openCourse(job.video_id); }
      if (job.state === 'error') {
        stopPolling();
        $('.progress h2').innerHTML = 'Something went wrong';
        $('#err').innerHTML = `<p class="error">${esc(job.error)}</p><button id="back">Back</button>`;
        $('#back').onclick = showHome;
      }
    } catch (e) { stopPolling(); showError(view(), e.message); }
  }

  function stopPolling() { if (state.poll) { clearInterval(state.poll); state.poll = null; } }

  // ---------- course & lessons ----------
  async function openCourse(videoId) {
    view().innerHTML = '<p class="muted center"><span class="spinner"></span>Opening course...</p>';
    try {
      state.course = await call('course', videoId);
      state.videoId = videoId;
    } catch (e) { return showError(view(), e.message); }
    const c = state.course;
    view().innerHTML = `<div class="layout"><aside><h3>${esc(c.title)}</h3>${c.kind_label ? `<div class="meta">${esc(c.kind_label)}</div>` : ''}<p class="summary">${esc(c.summary)}</p>${c.has_repo_map ? '<button id="mapBtn" class="mapbtn">Project map</button>' : ''}<div class="overall" id="overall"></div><ol id="lessons"></ol></aside>
      <section class="stage"><div id="lessonHead"></div><div id="card"></div><div class="nav" id="nav"></div>
      <details class="ask" id="ask"><summary>Ask a question about this lesson</summary><div id="thread"></div>
      <div class="askrow"><input id="q" placeholder="Type your question..." autocomplete="off"><button id="send">Ask</button></div></details></section></div>`;
    renderLessonList();
    renderOverall();
    if ($('#mapBtn')) $('#mapBtn').onclick = openMap;
    $('#lessons').onclick = (e) => {
      const p = e.target.closest('[data-page]');
      if (p) { state.idx = Number(p.dataset.page); renderCard(); return; }
      const b = e.target.closest('[data-id]');
      if (b) openLesson(Number(b.dataset.id));
    };
    $('#send').onclick = sendQuestion;
    $('#q').addEventListener('keydown', (e) => { if (e.key === 'Enter') sendQuestion(); });
    const first = c.lessons.find((l) => !l.done) || c.lessons[0];
    if (first) openLesson(first.id);
  }

  function renderLessonList() {
    $('#lessons').innerHTML = state.course.lessons.map((l) => {
      const open = l.id === state.lessonId && state.sections.length > 1;
      const pages = open
        ? `<ol class="pages">${state.sections.map((s, i) => `<li><button class="pg ${i === state.idx ? 'cur' : ''}" data-page="${i}">${esc(s.title)}</button></li>`).join('')}</ol>`
        : '';
      return `<li class="${l.done ? 'done' : ''} ${l.id === state.lessonId ? 'active' : ''}"><button data-id="${l.id}">
        <span class="num">${l.done ? '✓' : l.id}</span><span>${esc(l.title)}<span class="goal">${esc(l.goal)}</span></span></button>${pages}</li>`;
    }).join('');
  }

  function coverageHtml(cov) {
    if (!cov) return '';
    const missed = cov.missed && cov.missed.length
      ? `<div class="muted small">Carried to the next lesson: ${cov.missed.map(esc).join('; ')}</div>` : '';
    return `<div class="cover"><div class="small">Key ideas covered (estimate): ${cov.covered} of ${cov.total} (${cov.percent}%)</div>
      <div class="bar"><i style="width:${cov.percent}%"></i></div>${missed}</div>`;
  }

  function renderOverall() {
    const box = $('#overall');
    if (!box || !state.course) return;
    const rows = state.course.lessons.map((l) => l.coverage).filter(Boolean);
    if (!rows.length) { box.innerHTML = ''; return; }
    const covered = rows.reduce((n, c) => n + c.covered, 0);
    const total = rows.reduce((n, c) => n + c.total, 0);
    const pct = total ? Math.round((100 * covered) / total) : 0;
    box.innerHTML = `<div class="small">Coverage in the ${rows.length} lesson${rows.length === 1 ? '' : 's'} prepared so far: ${pct}% of key ideas</div><div class="bar"><i style="width:${pct}%"></i></div>`;
  }

  async function openMap() {
    state.lessonId = null; state.sections = [];
    renderLessonList();
    scrollTop();
    $('#lessonHead').innerHTML = '<div class="meta">Project map</div>';
    $('#nav').innerHTML = '';
    $('#card').innerHTML = '<p class="muted"><span class="spinner"></span>Reading the project...</p>';
    try {
      const map = await call('repo_map', state.videoId);
      const rows = map.files.map((f) => `<tr><td><code>${esc(f.path)}</code><div class="muted small">${esc(f.role)}</div></td>
        <td><span class="badge ${esc(f.kind)}">${f.kind === 'doc' ? 'document' : esc(f.kind)}</span></td>
        <td>${f.lessons.length ? f.lessons.map((n) => `<button class="lnk" data-lesson="${n}">${n}</button>`).join(' ') : '<span class="muted">-</span>'}</td></tr>`).join('');
      $('#card').innerHTML = `<div class="card"><h2>Project map</h2><p>${esc(map.overview)}</p>
        <table class="map"><thead><tr><th>File</th><th>Type</th><th>Used in lesson</th></tr></thead><tbody>${rows}</tbody></table></div>`;
      $('#card').onclick = (e) => { const b = e.target.closest('[data-lesson]'); if (b) { $('#card').onclick = null; openLesson(Number(b.dataset.lesson)); } };
    } catch (e) { showError($('#card'), e.message); }
  }

  function rebuildHtml() {
    return '<div class="rebuild"><button id="rebuild" class="lnk">Rebuild this lesson</button> <span class="muted small" id="rebuildNote">Writes it again with the AI (uses one request).</span></div>';
  }

  function wireRebuild(id) {
    const btn = $('#rebuild');
    if (!btn) return;
    let armed = false;
    btn.onclick = () => {
      if (!armed) {
        armed = true; btn.textContent = 'Click again to rebuild';
        setTimeout(() => { armed = false; if (btn.isConnected) btn.textContent = 'Rebuild this lesson'; }, 4000);
        return;
      }
      openLesson(id, true);
    };
  }

  async function openLesson(id, rebuild = false) {
    state.lessonId = id; state.sections = []; state.idx = 0;
    const seq = (state.openSeq = (state.openSeq || 0) + 1);
    renderLessonList();
    scrollTop();
    const lesson = state.course.lessons.find((l) => l.id === id);
    $('#lessonHead').innerHTML = `<div class="meta">Lesson ${lesson.id} of ${state.course.lessons.length}${lesson.range ? ` · Video ${esc(lesson.range)}` : ''}</div>
      ${lesson.files.length ? `<div class="chips">${lesson.files.map((f) => `<span>${esc(f)}</span>`).join('')}</div>` : ''}`;
    $('#thread').innerHTML = '';
    $('#nav').innerHTML = '';
    $('#card').innerHTML = '<p class="muted"><span class="spinner"></span>Preparing this lesson. The first time takes up to a minute...</p>';
    try {
      const result = await call(rebuild ? 'rebuild_lesson' : 'lesson', state.videoId, id, state.level);
      if (state.lessonId !== id || state.openSeq !== seq) return; // the learner moved on, or a newer open is running
      lesson.coverage = result.coverage || lesson.coverage || null;
      $('#lessonHead').insertAdjacentHTML('beforeend', coverageHtml(result.coverage) + rebuildHtml());
      wireRebuild(id);
      renderOverall();
      state.sections = splitSections(result.markdown);
      if (!state.sections.length) state.sections = [{ title: lesson.title, body: result.markdown }];
      await renderCard();
    } catch (e) { showError($('#card'), e.message); }
  }

  async function renderCard() {
    if (state.stepTimer) { clearInterval(state.stepTimer); state.stepTimer = null; }
    const s = state.sections[state.idx];
    const isAnswers = /^answers?$/i.test(s.title);
    $('#card').innerHTML = `<div class="pageno">Page ${state.idx + 1} of ${state.sections.length}</div><div class="dots">${state.sections.map((_, i) => `<i class="${i <= state.idx ? 'on' : ''}"></i>`).join('')}</div>
      <div class="card"><h2>${esc(s.title)}</h2>${isAnswers ? '<button id="reveal">Show the answers</button><div id="answers" hidden>' + md(s.body) + '</div>' : md(s.body)}</div>`;
    if (isAnswers) $('#reveal').onclick = () => { $('#answers').hidden = false; $('#reveal').remove(); };
    const last = state.idx === state.sections.length - 1;
    $('#nav').innerHTML = `<button id="prev" ${state.idx === 0 ? 'disabled' : ''}>Back</button>
      <button id="next" class="primary">${last ? 'Complete lesson' : 'Next'}</button>`;
    $('#prev').onclick = () => { state.idx--; renderCard(); };
    $('#next').onclick = last ? completeLesson : () => { state.idx++; renderCard(); };
    renderLessonList();
    const cur = $('#lessons .pg.cur');
    if (cur && cur.scrollIntoView) cur.scrollIntoView({ block: 'nearest' });
    scrollTop();
    // Only the lesson's own Diagram page is drawn. A mermaid block in repository code stays visible as code.
    if (/^diagram\b/i.test(s.title)) await drawDiagrams($('#card'));
  }

  function parseSteps(src) {
    const labels = {};
    const steps = [];
    for (const line of src.split('\n')) {
      let m = line.match(/^\s*(n\d+)\["(.*)"\]\s*$/);
      if (m) labels[m[1]] = m[2];
      m = line.match(/^\s*(n\d+) e\d+@(?:-->\|"(.*)"\||-->) (n\d+)\s*$/);
      if (m) steps.push({ from: m[1], to: m[3], label: m[2] || '' });
    }
    return steps.map((st) => ({ ...st, a: labels[st.from] || st.from, b: labels[st.to] || st.to }));
  }

  // Step-through controls: show one arrow at a time with a caption. Works even if the SVG has no edge elements.
  function addStepControls(holder, steps) {
    if (!steps.length) return;
    const bar = document.createElement('div');
    bar.className = 'steps';
    bar.innerHTML = '<button class="sPrev">Back</button><button class="sPlay">Play steps</button><button class="sNext">Next step</button><span class="cap muted"></span>';
    holder.appendChild(bar);
    const cap = bar.querySelector('.cap');
    let k = 0;
    let timer = null;
    const edges = () => Array.from(holder.querySelectorAll('.edgePaths path, path.flowchart-link'));
    const nodeEls = (name) => Array.from(holder.querySelectorAll('g.node')).filter((el) => (el.id || '').includes(`-${name}-`));
    function show(n) {
      k = Math.max(0, Math.min(steps.length, n));
      try {
        edges().forEach((el, i) => { el.style.opacity = k === 0 || i === k - 1 ? '1' : '0.15'; el.style.strokeWidth = i === k - 1 ? '3.5px' : ''; });
        holder.querySelectorAll('g.node').forEach((el) => { el.style.opacity = k === 0 ? '1' : '0.35'; });
        if (k > 0) [steps[k - 1].from, steps[k - 1].to].forEach((name) => nodeEls(name).forEach((el) => { el.style.opacity = '1'; }));
      } catch (_) { /* styling is a bonus; the caption always works */ }
      cap.textContent = k === 0 ? `${steps.length} step${steps.length === 1 ? '' : 's'}. Press Next step or Play steps.` : `Step ${k} of ${steps.length}: ${steps[k - 1].a} → ${steps[k - 1].b}${steps[k - 1].label ? ` (${steps[k - 1].label})` : ''}`;
    }
    function stop() { if (timer) { clearInterval(timer); timer = null; state.stepTimer = null; } bar.querySelector('.sPlay').textContent = 'Play steps'; }
    bar.querySelector('.sNext').onclick = () => { stop(); show(k >= steps.length ? 0 : k + 1); };
    bar.querySelector('.sPrev').onclick = () => { stop(); show(k - 1); };
    bar.querySelector('.sPlay').onclick = () => {
      if (timer) return stop();
      if (k >= steps.length) show(0);
      bar.querySelector('.sPlay').textContent = 'Pause';
      timer = state.stepTimer = setInterval(() => { if (k >= steps.length) stop(); else show(k + 1); }, 1600);
      show(k + 1);
    };
    show(0);
  }

  async function drawDiagrams(root) {
    let n = 0;
    for (const code of root.querySelectorAll('pre > code.language-mermaid')) {
      const pre = code.parentElement;
      const id = `diagram-${Date.now()}-${n++}`;
      try {
        const { svg } = await mermaid.render(id, code.textContent);
        const holder = document.createElement('div');
        holder.className = 'diagram';
        holder.innerHTML = svg;
        pre.replaceWith(holder);
        addStepControls(holder, parseSteps(code.textContent));
      } catch (_) {
        document.querySelectorAll(`#d${id}, #${id}`).forEach((el) => el.remove()); // Mermaid leaves an error bomb in the page
        pre.insertAdjacentHTML('beforebegin', '<p class="muted">This diagram could not be drawn.</p>');
        pre.remove();
      }
    }
  }

  async function completeLesson() {
    try { await call('mark_done', state.videoId, state.lessonId, true); } catch (_) { /* progress is optional */ }
    const lessons = state.course.lessons;
    const me = lessons.find((l) => l.id === state.lessonId);
    if (me) me.done = true;
    renderLessonList();
    scrollTop();
    const next = lessons.find((l) => l.id > state.lessonId);
    $('#card').innerHTML = `<div class="card"><h2>Lesson complete</h2><p>${next ? 'Ready for the next one?' : 'You have finished the whole course.'}</p></div>`;
    $('#nav').innerHTML = next ? `<span></span><button id="nextLesson" class="primary">Start lesson ${next.id}: ${esc(next.title)}</button>` : '';
    if (next) $('#nextLesson').onclick = () => openLesson(next.id);
  }

  async function sendQuestion() {
    const input = $('#q');
    const question = input.value.trim();
    if (!question || state.lessonId == null) return;
    input.value = '';
    const thread = $('#thread');
    thread.insertAdjacentHTML('beforeend', `<div class="bubble me">${esc(question)}</div>`);
    const bubble = document.createElement('div');
    bubble.className = 'bubble';
    bubble.innerHTML = '<span class="spinner"></span>Thinking...';
    thread.appendChild(bubble);
    try {
      const result = await call('ask', state.videoId, state.lessonId, question, state.level);
      bubble.innerHTML = md(result.markdown);
    } catch (e) { bubble.innerHTML = `<span class="error">${esc(e.message)}</span>`; }
    bubble.scrollIntoView({ block: 'nearest' });
  }

  // ---------- wiring ----------
  document.addEventListener('click', (e) => {
    const link = e.target.closest('a[href]');
    if (link && /^https?:/i.test(link.getAttribute('href'))) { e.preventDefault(); api && api.open_link(link.href); }
  });
  $('#level').addEventListener('change', (e) => {
    state.level = e.target.value;
    if (state.course && state.lessonId != null) openLesson(state.lessonId);
  });
  $('#homeBtn').addEventListener('click', () => { if (api) showHome(); });
  $('#keyBtn').addEventListener('click', async () => {
    if (!api) return;
    stopPolling();
    try { showSetup(await call('get_config')); } catch (e) { showError(view(), e.message); }
  });
  const dark = window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches;
  mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', suppressErrorRendering: true, fontFamily: '"Segoe UI", system-ui, sans-serif', theme: dark ? 'dark' : 'default', flowchart: { stepDuration: 1.4, stepNumbers: true } });
  window.addEventListener('pywebviewready', init);
  window.__primer = { splitSections, state, init, scrollTop };
})();
