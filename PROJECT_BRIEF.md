# Primer - project brief (for any developer or AI assistant continuing this work)

## Goal
Desktop app for Windows. The user pastes a YouTube video/playlist URL or a GitHub repo URL. Primer builds an ordered
course and a teacher explains it in plain professional English, from zero, step by step, in short pages, with code
walkthroughs, quizzes and a doubt box. Target (Dec 2026): any YouTube video of any genre, and any GitHub repo, taught so
deeply that the learner understands it without watching, plus extra background knowledge clearly labelled. Not a college
exam tool (that idea is a separate project). The whole app is in English. First user: a friend who cannot follow an 8-hour "build a RAG/agent project"
video plus its GitHub repo. Must be free to run: each user supplies their own free Gemini API key.

## Hard requirements
- All app text and UI in proper English (no Hinglish).
- Distribution: user downloads the GitHub ZIP, extracts it, double-clicks `Install Primer.bat` (creates `.venv`, installs
  requirements, creates Desktop and Start Menu shortcuts) -> app window -> user pastes the free Gemini key in the window.
  No PyInstaller, no Inno Setup, no GitHub Actions: the PyInstaller/Inno Setup installer was tried and dropped on purpose.
- Secrets never reach git: on Windows `.env` and `data/` live in `%APPDATA%\Primer`, outside the project folder (they are also
  git-ignored). An older `.env`/`data/` in the project folder is copied there once, never moved.
- Runs on the user's PC (YouTube blocks cloud IPs for transcripts).
- Never crash on rate limits: retry with backoff, show friendly messages.
- Verify library APIs before using them; do not guess. Tested versions are pinned in requirements.txt.
- Code must run on Python 3.10+ (no backslashes inside f-string expressions, etc.).

## Architecture (package `primer/`)
- `config.py` settings + paths (%APPDATA%\Primer on Windows; project folder elsewhere; PRIMER_HOME overrides; one-time legacy copy)
- `llm.py` `LLM` protocol + `GeminiLLM` (google-genai SDK, retry/backoff, JSON mode) + `list_models`
- `youtube.py` URL parsing, oEmbed title, transcript via youtube-transcript-api 1.x, then yt-dlp json3 captions as a backup; `diagnose` powers `primer check-video`
- `chunking.py` transcript -> ~10-minute `Segment`s with `[mm:ss]` markers
- `course.py` also classifies the video (`kind`: tutorial, study, exam, talk, other). Map-reduce: digest segments in batches (few LLM calls) -> one call designs lessons; `normalize_lessons` repairs any model output
- `teacher.py` (v6) lesson explanation and follow-up answers, grounded in that lesson's transcript only. Tutorials and lectures (`tutorial`, `study`) use the v5 page plan (`_page_plan`): a lesson is lesson map, then ONE page per key concept (150-300 words: the idea, how it works, what the speaker did in the video, optional common confusion, optional short `Background (not from the video)` quote), a code page when repo code exists, one `## Diagram`, recap, check, answers. The prompt receives the lesson's concept list (ids c1, c2...) and ends with `COVERED: c1, c2`; `parse_coverage` strips that line and `mentioned()` double-checks it against the lesson text. `exam`, `talk`, `other` still use the older fixed sections (to be replaced in roadmap step 6). `TEACH_VERSION` is part of the lesson cache name.
- `repo.py` GitHub zip download streamed to a temp file (no git needed; also accepts a local folder), file filtering, one-call repo summary (overview + key files); `file_kind`, `extract_symbols`, `match_mentions` (spoken names like "ingest dot py" are normalised), `excerpt`
- `pipeline.py` orchestration (also `coverage()` and the carry-over of missed concepts to the next lesson; per lesson cache files `<id>_<level>_v6.md` and `.cov.json`) + JSON/Markdown cache under `data/videos/<id>/`. Also `prepare_repo` (repository-only course, id `repo-<name>`, no segments), `open`, `lesson_files(lesson, segments)` (matched files first, big files cut to the mentioned functions, at most 6 code files + 2 documents), `repo_map`, `delete_course`, `rebuild_lesson`
- `ui/app.js` shows one page at a time (split on `## `), with a page counter and a page outline under the open lesson in the sidebar, scroll to top on every page, a coverage meter, Delete (confirm) and Rebuild, the Project map, and step-through controls under diagrams.
- `cli.py` `doctor` and `learn` commands. The future UI must reuse `Pipeline`, not the CLI.
- Tests: `tests/test_core.py` with a `FakeLLM` (run `python -m pytest`).

## Roadmap
The full plan, the reasons behind it and the research facts are in `docs/ROADMAP.md`. Short version, one small step at a time,
each ends with something visible:
1. DONE and checked on the real PC (found: 55 tiny pages per lesson, lessons read like generic AI teaching, a Mermaid error bomb, no scroll to top). Fixed in step 2.
2. DONE in code (v6), NOT yet run on the real Gemini API: concept-based planning (digest lists concepts with times), no lesson cap (lessons of 10-20 minutes), faithful lessons (follow the speaker, one 150-300 word page per concept, background only as a short labelled note), coverage meter with carry-over, scroll-to-top, mermaid only on the Diagram page.
3. DONE in code: Delete course (with a confirm step) and Rebuild lesson buttons.
4. DONE in code (not on real Gemini/GitHub yet): real code only (`repo.file_kind`: code / config / doc, a doc is never shown as code), the speaker's file and function names are matched to the repo (`repo.match_mentions`) and big files are cut to the mentioned functions (`repo.excerpt`), a Project map page, repository-only courses (leave the video link empty). Playlists are still open.
5. Screen notes for live demos: Gemini reads short YouTube clips (start/end offsets) where the transcript has little text.
6. Genre blueprints: finer video kinds, page types per kind; drop "Where to watch" from the older templates.
7. PARTLY DONE: several diagrams per lesson (every `## Diagram...` page is converted) and a Back / Play / Next step control with a caption per arrow under every diagram. NEXT: code trace and timeline animations from a JSON spec (the Diagram page type is the hook for new spec kinds).
8. Evaluation tool (classification accuracy, coverage, claim support) and a small pilot.
Old items: playlist support (yt-dlp flat extraction) stays on the list after step 4.

## Status (read first)
- Confirmed on a real Windows PC: window, course from an 8-hour video + repo, lesson cards, the frozen PyInstaller build and the Inno Setup installer (both now removed).
- Added after that, tested only with the fake LLM and in jsdom, NOT yet on the real PC: yt-dlp transcript backup, video kinds (exam/talk templates), in-window key box, AppData-only storage, `Install Primer.bat` + shortcut script (PowerShell). Verify these first.
- Models: if the saved model is gone (404), `GeminiLLM` auto-finds a working one (`find_working_models`) and saves it as PRIMER_MODEL. Google retires models for new keys, so never hard-code one.
- Step 1 was checked on the real PC. Problems seen: 55 short pages for a 31-minute lesson (five fixed pages per concept), generic filler ("common confusion"), a friend said the lessons read as if the AI taught the topic itself instead of following the video, a Mermaid "Syntax error" bomb (repo ARCHITECTURE.md contains a mermaid block and every mermaid fence was rendered), and no scroll to top on Next.
- Steps 3, 4 and the diagram controls were written after step 2, all tested only with the fake LLM and jsdom (99 Python tests, jsdom UI test). Check on the real PC after step 2 works: Delete and Rebuild, a repository-only course on a small repo, a video + repo course (lesson chips and code pages should name the files and functions the speaker says), the Project map, and the Back / Play / Next step buttons under a diagram (the dimming of arrows depends on Mermaid's SVG; the caption always works).
- Step 2 (v6) is written and tested with the fake LLM (85 Python tests, jsdom UI test) but NOT yet run against the real Gemini API. On the first run the digests and the course are rebuilt automatically (old digests have no concepts): about 8 digest calls + 1 course call, then 1 call per lesson. Check first: course has about 30 lessons for the 8-hour video, lesson 1 has about 10-20 pages that follow the speaker, the coverage meter shows, Next scrolls to the top, no error bomb.
- Known: YouTube can block transcript requests per IP. Courses already built are cached and keep working. Both methods are IP-based; a future option is letting Gemini read a short video directly from its URL.
- NOT done: playlists, repo-only mode, Manim/animation add-on, confirming the animated Mermaid diagram on screen.

## How to run and test
- Run: `python -m primer gui` (or double-click `Start Primer.bat`). CLI: `python -m primer learn <url> [--repo <url-or-folder>]`, `python -m primer doctor --fix`.
- Python tests: `python -m pytest` (99 tests, fake LLM, no network).
- UI test (headless, jsdom): `cd tests/ui && npm install && node ui.test.mjs`.
- Verified: Mermaid 12.3.0 parses our generated diagrams (checked with `mermaid.parse` in Node). NOT verified in a real window: pywebview rendering on Windows and Mermaid's visual step animation. Check these first.

## Decisions already made (do not redo)
- No teach-back or "write your answer" features. No quota-guard feature (dropped on purpose). No Hinglish mode: the whole app is English. No college/exam-night features in Primer.
- Lessons are generated one at a time when the learner opens them and cached; one large call per lesson (free Gemini keys reportedly allow only about 20 requests per day per strong Flash model), so avoid many small calls per lesson.
- "Extra knowledge" comes from the model's own knowledge, labelled `Background knowledge (not from the video)`; Google Search grounding is not available on free Gemini 3.x keys.
- No server: pywebview `js_api` (class `Api`); all state in underscore attributes; every method returns JSON or {"error": msg}.
- The model never writes Mermaid; it writes a JSON node/edge spec and `diagram.to_mermaid` builds valid text.
- Reuse small libraries (marked, Mermaid, youtube-transcript-api, google-genai), not whole platforms (OpenMAIC, OpenTutor need Docker/servers).
- Animations beyond diagrams (Manim video) are a later optional add-on; Manim needs ffmpeg/LaTeX so it is not bundled.
- Library versions: only releases at least 14 days old; verify APIs before use (yt-dlp is pinned to 2026.11.23).
- A shared API key cannot be embedded in a public repo: every user supplies their own free key through the window.

## Continuing with another AI (Claude, ChatGPT, Gemini...)
Paste this whole file plus the file(s) you want changed, then use this opening message:

"You are continuing a project called Primer. Read PROJECT_BRIEF.md fully. Do ONE task from the roadmap only, in small steps.
Do not rewrite existing working files; change the minimum. Never guess a library API: if unsure, say so and ask me to run a
check command. Keep the app text in professional English. Add or update tests. At the end list exactly which files changed
and the commands I should run to verify."
