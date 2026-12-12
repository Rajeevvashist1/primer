"""Command-line interface (Step 1). A desktop window will reuse the same Pipeline later."""
from __future__ import annotations

import argparse
import subprocess
import sys

from . import __version__, teacher, youtube
from .chunking import fmt_time
from .config import load_settings, set_env_value, source_dir
from .diagram import convert_diagram
from .errors import LLMError, PrimerError
from .llm import GeminiLLM, candidate_models, list_models, make_model_repair, rank_models
from .pipeline import Pipeline


def _wait_notice(seconds: int, code: int) -> None:
    print(f"  The AI service is busy ({code}). Retrying in {seconds}s...")


def _build_llm(settings) -> GeminiLLM:
    return GeminiLLM(
        settings.api_key, settings.models, on_wait=_wait_notice, on_models_dead=make_model_repair(settings, print)
    )


def cmd_doctor(args) -> int:
    ok = True

    def report(good: bool, message: str) -> None:
        nonlocal ok
        ok = ok and good
        print(f"[{'OK' if good else 'FAIL'}] {message}")

    report(sys.version_info >= (3, 10), f"Python {sys.version.split()[0]} (3.10 or newer required)")
    settings = load_settings(require_key=False)
    report(settings.env_path.exists(), f".env file at {settings.env_path}")
    report(bool(settings.api_key), "GEMINI_API_KEY is set")
    if settings.home.resolve() == source_dir().resolve():
        try:
            result = subprocess.run(["git", "check-ignore", "-q", ".env"], cwd=settings.home, capture_output=True)
            if result.returncode == 0:
                report(True, ".env is ignored by git (safe)")
            elif result.returncode == 1:
                report(False, ".env is NOT ignored by git - add '.env' to .gitignore before committing!")
            else:
                print("[--] Not a git repository yet (check again after 'git init')")
        except FileNotFoundError:
            print("[--] git not installed; skipped the .env safety check")
    else:
        report(True, "The key is stored outside the project folder, so it cannot be published by accident")
    if settings.api_key:
        models = None
        try:
            models = list_models(settings.api_key)
            report(True, f"API key works ({len(models)} models listed)")
        except Exception as exc:  # network or SDK problems
            report(False, f"Could not reach the Gemini API: {exc}")
        if models is not None:
            print("Testing models (a few seconds)...")
            working: list[str] = []
            for name in candidate_models(models, settings.models[0] if settings.models else settings.model):
                try:
                    GeminiLLM(settings.api_key, [name], max_retries=0).generate(
                        "Reply with the single word: OK", temperature=0
                    )
                    working.append(name)
                    print(f"     works : {name}")
                except LLMError as exc:
                    print(f"     failed: {name} - {str(exc)[:160]}")
            configured_ok = bool(settings.models) and settings.models[0] in working
            report(configured_ok, f"Configured model(s) '{settings.model}' can generate text")
            ranked = ",".join(rank_models(working)[:3])  # best first; the rest act as automatic fallbacks
            if not configured_ok and working:
                if args.fix:
                    set_env_value(settings.env_path, "PRIMER_MODEL", ranked)
                    print(f"     Updated .env: PRIMER_MODEL={ranked}  - run doctor again to confirm.")
                else:
                    print(f"     Fix it automatically with: python -m primer doctor --fix  (will use {ranked})")
            elif not working:
                report(False, "No model worked. Check the messages above (quota, region or key problem).")
    print("\nAll checks passed." if ok else "\nSome checks failed - fix the items marked FAIL.")
    return 0 if ok else 1


def cmd_check_video(args) -> int:
    video_id = youtube.extract_video_id(args.url)
    print(f"Testing transcript download for video {video_id}...\n")
    results = youtube.diagnose(video_id)
    for name, worked, detail in results:
        print(f"[{'OK' if worked else 'FAIL'}] {name}: {detail}")
    if any(worked for _, worked, _ in results):
        print("\nAt least one method works, so Primer can build this course.")
        return 0
    print("\nNo method worked. If both say 'blocked', YouTube is limiting this network: wait, or switch networks.")
    return 1


def cmd_gui(_args) -> int:
    from .gui import main as gui_main

    return gui_main()


def _print_map(course) -> None:
    print(f"\n{course.title}\n{'=' * min(len(course.title), 70)}")
    if course.summary:
        print(course.summary)
    print()
    for lesson in course.lessons:
        print(f"  {lesson.id:>2}. {lesson.title}")
        if lesson.goal:
            print(f"      {lesson.goal}")
        if lesson.files:
            print(f"      Code: {', '.join(lesson.files)}")
    print()


def cmd_learn(args) -> int:
    settings = load_settings()
    pipeline = Pipeline(settings, _build_llm(settings))
    course, segments = pipeline.prepare(args.url, repo_url=args.repo, refresh=args.refresh)
    _print_map(course)
    while True:
        try:
            choice = input("Open a lesson (number) or q to quit > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if choice in ("q", "quit", "exit"):
            return 0
        if not choice.isdigit() or not 1 <= int(choice) <= len(course.lessons):
            print(f"Please enter a number from 1 to {len(course.lessons)}.")
            continue
        lesson = course.lessons[int(choice) - 1]
        start, end = segments[lesson.start_segment].start, segments[lesson.end_segment].end
        print(f"\nLesson {lesson.id}: {lesson.title}  (video {fmt_time(start)} - {fmt_time(end)})\n")
        print("Preparing the lesson...")
        print("\n" + convert_diagram(pipeline.lesson(course, segments, lesson, args.level), as_mermaid=False) + "\n")
        history: list[tuple[str, str]] = []
        while True:
            try:
                question = input("Ask a question about this lesson (Enter to go back) > ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            if not question:
                break
            reply = teacher.answer(
                pipeline.llm, course, lesson, segments, question, history, args.level, pipeline.lesson_files(lesson)
            )
            history.append((question, reply))
            print("\n" + reply + "\n")
        _print_map(course)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="primer", description="Understand any video from zero.")
    parser.add_argument("--version", action="version", version=f"primer {__version__}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("gui", help="Open the Primer window").set_defaults(func=cmd_gui)

    doctor = sub.add_parser("doctor", help="Check your setup (key, model, git safety)")
    doctor.add_argument("--fix", action="store_true", help="Save a working model into .env automatically")
    doctor.set_defaults(func=cmd_doctor)

    check = sub.add_parser("check-video", help="Test which transcript method works for one video")
    check.add_argument("url", help="YouTube video URL")
    check.set_defaults(func=cmd_check_video)

    learn = sub.add_parser("learn", help="Turn a YouTube video (and its GitHub repo) into a course")
    learn.add_argument("url", help="YouTube video URL")
    learn.add_argument("--repo", help="GitHub repository that comes with the video (optional)")
    learn.add_argument("--level", choices=sorted(teacher.LEVELS), default="beginner")
    learn.add_argument("--refresh", action="store_true", help="Rebuild the course instead of using the saved one")
    learn.set_defaults(func=cmd_learn)

    args = parser.parse_args(argv)
    func = getattr(args, "func", cmd_gui)  # no command: open the window
    try:
        return func(args)
    except PrimerError as exc:
        print(f"\nError: {exc}", file=sys.stderr)
        return 1
