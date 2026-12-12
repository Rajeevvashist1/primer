// Headless UI test. Setup (once): cd tests/ui && npm install jsdom   Run: node ui.test.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { JSDOM } from 'jsdom';

const ui = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../primer/ui');
const html = fs.readFileSync(path.join(ui, 'index.html'), 'utf8').replace(/<script[^>]*><\/script>/g, '');
const marked = fs.readFileSync(path.join(ui, 'vendor/marked.umd.js'), 'utf8');
const app = fs.readFileSync(path.join(ui, 'app.js'), 'utf8');
const tick = (ms = 30) => new Promise((r) => setTimeout(r, ms));

const LESSON = `## Why this matters
Intro with a [link](https://example.com) and <script>window.hacked = true</script>

## Diagram

\`\`\`mermaid
flowchart LR
  n1["A"]
  n2["B"]
  n1 e1@--> n2
\`\`\`

## Answers
1. Because.`;

function boot({ hasKey = true } = {}) {
  const calls = [];
  let polls = 0;
  const api = {
    get_config: async () => ({ has_key: hasKey, env_path: 'C:\\x\\.env', models: ['m'], version: '0' }),
    library: async () => ({ courses: [{ video_id: 'v1', title: 'Old course', lessons: 2, done: 1 }] }),
    start: async (...a) => (calls.push(['start', ...a]), { ok: true }),
    job: async () => (++polls < 2 ? { state: 'running', log: ['Downloading transcript...'], error: '', video_id: '' } : { state: 'done', log: [], error: '', video_id: 'v1' }),
    course: async (id) => ({ video_id: id, title: 'Demo course', summary: 'About demos.', repo: '', kind: 'talk', kind_label: 'Talk or podcast', lessons: [
      { id: 1, title: 'Basics', goal: 'Learn basics', files: ['app/main.py'], done: false, range: '0:00 - 9:00' },
      { id: 2, title: 'More', goal: 'Learn more', files: [], done: false, range: '9:00 - 18:00' }] }),
    lesson: async (...a) => (calls.push(['lesson', ...a]), { markdown: LESSON, title: 'Basics', goal: '' }),
    ask: async (...a) => (calls.push(['ask', ...a]), { markdown: 'A **clear** answer.' }),
    mark_done: async (...a) => (calls.push(['mark_done', ...a]), { done: [1] }),
    open_link: async (u) => (calls.push(['open_link', u]), { ok: true }),
    open_env: async () => (calls.push(['open_env']), { path: 'x' }),
    save_key: async (k) => (calls.push(['save_key', k]), k === 'bad' ? { error: 'Google did not accept this key.' } : { ok: true }),
  };
  const dom = new JSDOM(html, { runScripts: 'outside-only', url: 'http://localhost/', pretendToBeVisual: true });
  const w = dom.window;
  w.matchMedia = () => ({ matches: false });
  w.Element.prototype.scrollIntoView = () => {}; // not implemented in jsdom
  w.mermaid = { initialize() {}, render: async (id, src) => ({ svg: `<svg data-ok="1"><title>${src.length}</title></svg>` }) };
  w.pywebview = { api };
  w.eval(marked);
  w.eval(app);
  return { w, d: w.document, calls, ready: () => w.dispatchEvent(new w.Event('pywebviewready')) };
}

const click = (w, el) => el.dispatchEvent(new w.MouseEvent('click', { bubbles: true, cancelable: true }));

// ----- setup screen when there is no key -----
{
  const { w, d, calls, ready } = boot({ hasKey: false });
  ready(); await tick();
  assert.match(d.querySelector('.hero h1').textContent, /One-time setup/);
  d.querySelector('#keyInput').value = 'bad';
  click(w, d.querySelector('#saveKey')); await tick();
  assert.deepEqual(calls.at(-1), ['save_key', 'bad']);
  assert.match(d.querySelector('#err').textContent, /did not accept/);
  assert.equal(d.querySelector('#saveKey').disabled, false);
  d.querySelector('#keyInput').value = 'test-good-key';
  click(w, d.querySelector('#saveKey')); await tick(60);
  assert.deepEqual(calls.at(-1), ['save_key', 'test-good-key']);
}

// ----- main flow -----
const { w, d, calls, ready } = boot();
assert.equal(JSON.stringify(w.__primer.splitSections('x\n## A\nbody\n## B\n\n')), JSON.stringify([{ title: 'A', body: 'body' }, { title: 'B', body: '' }]));
ready(); await tick();
assert.match(d.querySelector('.hero h1').textContent, /Learn from any video/);
assert.equal(d.querySelectorAll('.course-item').length, 1);
click(w, d.querySelector('#keyBtn')); await tick();
assert.match(d.querySelector('.hero h1').textContent, /Change your API key/);
click(w, d.querySelector('#cancelKey')); await tick();
assert.match(d.querySelector('.hero h1').textContent, /Learn from any video/);

d.querySelector('#go').click(); await tick();
assert.match(d.querySelector('#err').textContent, /paste a YouTube link/);
d.querySelector('#url').value = 'https://youtu.be/abc'; d.querySelector('#repo').value = 'o/r';
d.querySelector('#go').click(); await tick();
assert.deepEqual(calls.at(-1), ['start', 'https://youtu.be/abc', 'o/r']);
assert.match(d.querySelector('.progress h2').textContent, /Building your course/);
await tick(2300); // two polling ticks -> job done -> course opens
assert.equal(d.querySelectorAll('#lessons li').length, 2);
assert.match(d.querySelector('aside h3').textContent, /Demo course/);
assert.match(d.querySelector('aside .meta').textContent, /Talk or podcast/);
assert.equal(d.querySelector('.chips span').textContent, 'app/main.py');
assert.deepEqual(calls.find((c) => c[0] === 'lesson'), ['lesson', 'v1', 1, 'beginner']);

// card 1: sanitised markdown + external link goes through the bridge
assert.match(d.querySelector('.card h2').textContent, /Why this matters/);
assert.equal(w.hacked, undefined);
assert.ok(!d.querySelector('#card script'));
const link = d.querySelector('.card a');
assert.equal(click(w, link), false); // default navigation prevented
assert.deepEqual(calls.at(-1), ['open_link', 'https://example.com/']);

// card 2: animated diagram rendered through Mermaid
click(w, d.querySelector('#next')); await tick();
assert.match(d.querySelector('.card h2').textContent, /Diagram/);
assert.ok(d.querySelector('.diagram svg'));

// card 3: answers hidden until revealed
click(w, d.querySelector('#next')); await tick();
assert.equal(d.querySelector('#answers').hidden, true);
click(w, d.querySelector('#reveal')); await tick();
assert.equal(d.querySelector('#answers').hidden, false);
assert.match(d.querySelector('#next').textContent, /Complete lesson/);

// complete -> progress saved -> next lesson offered
click(w, d.querySelector('#next')); await tick();
assert.deepEqual(calls.at(-1), ['mark_done', 'v1', 1, true]);
assert.match(d.querySelector('#card').textContent, /Lesson complete/);
assert.ok(d.querySelector('#lessons li.done'));
click(w, d.querySelector('#nextLesson')); await tick();
assert.equal(w.__primer.state.lessonId, 2);

// doubts
d.querySelector('#q').value = 'What is this?';
click(w, d.querySelector('#send')); await tick();
assert.deepEqual(calls.at(-1), ['ask', 'v1', 2, 'What is this?', 'beginner']);
assert.match(d.querySelector('#thread').textContent, /clear answer/);

// level switch reloads the lesson at the new level
const select = d.querySelector('#level');
select.value = 'advanced';
select.dispatchEvent(new w.Event('change')); await tick();
assert.deepEqual(calls.at(-1), ['lesson', 'v1', 2, 'advanced']);

console.log('UI tests passed');
