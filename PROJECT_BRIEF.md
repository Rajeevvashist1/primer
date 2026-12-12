# Primer - project brief (for any developer or AI assistant continuing this work)

## Goal
Desktop app for Windows. The user pastes a YouTube video/playlist URL or a GitHub repo URL. Primer builds an ordered
course and a teacher explains it in plain professional English, from zero, step by step, with timestamps, code
walkthroughs, quizzes and a doubt box. First user: a friend who cannot follow an 8-hour "build a RAG/agent project"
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
- `teacher.py` lesson explanation (fixed Markdown sections, a different template per `kind`; talks get a coaching tone and a life-application plan) and follow-up answers, grounded in that lesson's transcript only
- `repo.py` GitHub zip download streamed to a temp file (no git needed; also accepts a local folder), file filtering, one-call repo summary (overview + key files)
- `pipeline.py` orchestration + JSON/Markdown cache under `data/videos/<id>/`
- `cli.py` `doctor` and `learn` commands. The future UI must reuse `Pipeline`, not the CLI.
- Tests: `tests/test_core.py` with a `FakeLLM` (run `python -m pytest`).

## Roadmap (one small step at a time, each ends with something visible)
1. DONE: core pipeline + CLI for a single video (`doctor --fix` auto-selects a working model).
2. DONE: GitHub repo ingestion (`learn <video> --repo <url>`): lessons map to key code files; multi-model fallback via comma-separated PRIMER_MODEL.
3. Playlist support (yt-dlp flat extraction, one course per video + playlist overview); repo-only mode (no video).
4. DONE (3a): desktop window = pywebview + plain HTML/JS (no server). `primer/gui.py` `Api` class is the bridge; UI in `primer/ui/`. Lessons render as cards; the teacher's `## Diagram` JSON spec becomes an animated Mermaid flowchart (`primer/diagram.py`).
4b. NEXT: playlist support (yt-dlp flat extraction), repo-only mode, polish with real use (card length, diagram quality), a 'Rebuild course' button.
5. DONE (changed): distribution by ZIP + `Install Primer.bat` + `tools/make_shortcut.ps1` + in-window API key box (`Api.save_key`). Icon: `primer/ui/primer.ico`.
6. V2: animations (Manim scenes planned by the LLM), provider failover across free APIs, optional Hinglish mode.

## Status (read first)
- Confirmed on a real Windows PC: window, course from an 8-hour video + repo, lesson cards, the frozen PyInstaller build and the Inno Setup installer (both now removed).
- Added after that, tested only with the fake LLM and in jsdom, NOT yet on the real PC: yt-dlp transcript backup, video kinds (exam/talk templates), in-window key box, AppData-only storage, `Install Primer.bat` + shortcut script (PowerShell). Verify these first.
- Models: if the saved model is gone (404), `GeminiLLM` auto-finds a working one (`find_working_models`) and saves it as PRIMER_MODEL. Google retires models for new keys, so never hard-code one.
- Known: YouTube can block transcript requests per IP. Courses already built are cached and keep working. Both methods are IP-based; a future option is letting Gemini read a short video directly from its URL.
- NOT done: playlists, repo-only mode, Manim/animation add-on, confirming the animated Mermaid diagram on screen.

## How to run and test
- Run: `python -m primer gui` (or double-click `Start Primer.bat`). CLI: `python -m primer learn <url> [--repo <url-or-folder>]`, `python -m primer doctor --fix`.
- Python tests: `python -m pytest` (75 tests, fake LLM, no network).
- UI test (headless, jsdom): `cd tests/ui && npm install && node ui.test.mjs`.
- Verified: Mermaid 12.3.0 parses our generated diagrams (checked with `mermaid.parse` in Node). NOT verified in a real window: pywebview rendering on Windows and Mermaid's visual step animation. Check these first.

## Decisions already made (do not redo)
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
