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
      <p>Paste a YouTube link. If the video comes with code, add the GitHub repository (or a folder on this PC) too.</p>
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
          `<button class="course-item" data-video="${esc(c.video_id)}"><span>${esc(c.title)}</span><span class="muted">${c.done}/${c.lessons} done</span></button>`).join('');
        $('#library').onclick = (e) => { const b = e.target.closest('[data-video]'); if (b) openCourse(b.dataset.video); };
      }
    } catch (_) { /* library is optional */ }
  }

  async function startCourse() {
    const url = $('#url').value.trim();
    if (!url) return showError($('#err'), 'Please paste a YouTube link first.');
    try { await call('start', url, $('#repo').value.trim()); } catch (e) { return showError($('#err'), e.message); }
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
    view().innerHTML = `<div class="layout"><aside><h3>${esc(c.title)}</h3>${c.kind_label ? `<div class="meta">${esc(c.kind_label)}</div>` : ''}<p class="summary">${esc(c.summary)}</p><ol id="lessons"></ol></aside>
      <section class="stage"><div id="lessonHead"></div><div id="card"></div><div class="nav" id="nav"></div>
      <details class="ask" id="ask"><summary>Ask a question about this lesson</summary><div id="thread"></div>
      <div class="askrow"><input id="q" placeholder="Type your question..." autocomplete="off"><button id="send">Ask</button></div></details></section></div>`;
    renderLessonList();
    $('#lessons').onclick = (e) => { const b = e.target.closest('[data-id]'); if (b) openLesson(Number(b.dataset.id)); };
    $('#send').onclick = sendQuestion;
    $('#q').addEventListener('keydown', (e) => { if (e.key === 'Enter') sendQuestion(); });
    const first = c.lessons.find((l) => !l.done) || c.lessons[0];
    if (first) openLesson(first.id);
  }

  function renderLessonList() {
    $('#lessons').innerHTML = state.course.lessons.map((l) =>
      `<li class="${l.done ? 'done' : ''} ${l.id === state.lessonId ? 'active' : ''}"><button data-id="${l.id}">
        <span class="num">${l.done ? '✓' : l.id}</span><span>${esc(l.title)}<span class="goal">${esc(l.goal)}</span></span></button></li>`).join('');
  }

  async function openLesson(id) {
    state.lessonId = id; state.sections = []; state.idx = 0;
    renderLessonList();
    const lesson = state.course.lessons.find((l) => l.id === id);
    $('#lessonHead').innerHTML = `<div class="meta">Lesson ${lesson.id} of ${state.course.lessons.length} · Video ${esc(lesson.range)}</div>
      ${lesson.files.length ? `<div class="chips">${lesson.files.map((f) => `<span>${esc(f)}</span>`).join('')}</div>` : ''}`;
    $('#thread').innerHTML = '';
    $('#nav').innerHTML = '';
    $('#card').innerHTML = '<p class="muted"><span class="spinner"></span>Preparing this lesson. The first time takes up to a minute...</p>';
    try {
      const result = await call('lesson', state.videoId, id, state.level);
      if (state.lessonId !== id) return; // the learner moved on
      state.sections = splitSections(result.markdown);
      if (!state.sections.length) state.sections = [{ title: lesson.title, body: result.markdown }];
      await renderCard();
    } catch (e) { showError($('#card'), e.message); }
  }

  async function renderCard() {
    const s = state.sections[state.idx];
    const isAnswers = /^answers?$/i.test(s.title);
    $('#card').innerHTML = `<div class="dots">${state.sections.map((_, i) => `<i class="${i <= state.idx ? 'on' : ''}"></i>`).join('')}</div>
      <div class="card"><h2>${esc(s.title)}</h2>${isAnswers ? '<button id="reveal">Show the answers</button><div id="answers" hidden>' + md(s.body) + '</div>' : md(s.body)}</div>`;
    if (isAnswers) $('#reveal').onclick = () => { $('#answers').hidden = false; $('#reveal').remove(); };
    const last = state.idx === state.sections.length - 1;
    $('#nav').innerHTML = `<button id="prev" ${state.idx === 0 ? 'disabled' : ''}>Back</button>
      <button id="next" class="primary">${last ? 'Complete lesson' : 'Next'}</button>`;
    $('#prev').onclick = () => { state.idx--; renderCard(); };
    $('#next').onclick = last ? completeLesson : () => { state.idx++; renderCard(); };
    await drawDiagrams($('#card'));
  }

  async function drawDiagrams(root) {
    let n = 0;
    for (const code of root.querySelectorAll('pre > code.language-mermaid')) {
      const pre = code.parentElement;
      try {
        const { svg } = await mermaid.render(`diagram-${Date.now()}-${n++}`, code.textContent);
        const holder = document.createElement('div');
        holder.className = 'diagram';
        holder.innerHTML = svg;
        pre.replaceWith(holder);
      } catch (_) {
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
  mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', theme: dark ? 'dark' : 'default', flowchart: { stepDuration: 1.4, stepNumbers: true } });
  window.addEventListener('pywebviewready', init);
  window.__primer = { splitSections, state, init };
})();
