"""Desktop window: pywebview shows primer/ui/index.html and calls the `Api` methods below.

Every public method returns plain JSON-able data; problems come back as {"error": "<message>"}.
All state is kept in underscore attributes so pywebview does not try to expose it to JavaScript.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Callable, Optional

from . import __version__, teacher
from .chunking import fmt_time
from .config import DEFAULT_MODEL, Settings, load_settings, set_env_value
from .diagram import convert_diagram
from .errors import PrimerError
from .llm import GeminiLLM, make_model_repair
from .pipeline import Pipeline
from .store import read_json, write_json

LLMFactory = Callable[[Settings, Callable[[int, int], None]], object]
KEY_FORMAT = re.compile(r"[A-Za-z0-9_.\-]{20,200}")
KIND_LABELS = {
    "tutorial": "Tutorial",
    "study": "Study lecture",
    "exam": "Exam preparation",
    "talk": "Talk or podcast",
    "other": "General video",
    "repo": "Repository walkthrough",
}


def _check_gemini_key(api_key: str) -> None:
    """Raise PrimerError when Google rejects the key; stay silent on network trouble (checked later)."""
    from google.genai import errors

    from .llm import list_models

    try:
        list_models(api_key)
    except errors.APIError as exc:
        if getattr(exc, "code", 0) in (400, 401, 403):
            raise PrimerError("Google did not accept this key. Please copy it again from aistudio.google.com/apikey.") from exc
    except Exception:
        return


def _gemini_factory(settings: Settings, on_wait) -> GeminiLLM:
    return GeminiLLM(settings.api_key, settings.models, on_wait=on_wait, on_models_dead=make_model_repair(settings))


def _safe(method):
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except PrimerError as exc:
            return {"error": str(exc)}
        except Exception as exc:  # never let an exception escape into the JS bridge
            return {"error": f"Unexpected error: {exc}"}

    wrapper.__name__ = method.__name__
    wrapper.__doc__ = method.__doc__
    return wrapper


class Api:
    def __init__(self, make_llm: Optional[LLMFactory] = None, check_key: Optional[Callable[[str], None]] = None) -> None:
        self._make_llm = make_llm or _gemini_factory
        self._check_key = check_key or _check_gemini_key
        self._lock = threading.RLock()
        self._job = {"state": "idle", "log": [], "error": "", "video_id": ""}
        self._open: dict[str, tuple] = {}  # video_id -> (pipeline, course, segments)
        self._history: dict[tuple, list] = {}

    # ----- helpers -----
    def _log(self, message: str) -> None:
        with self._lock:
            self._job["log"].append(message)

    def _pipeline(self) -> Pipeline:
        settings = load_settings(require_key=True)
        llm = self._make_llm(settings, lambda s, c: self._log(f"The AI service is busy ({c}); retrying in {s}s..."))
        return Pipeline(settings, llm, log=self._log)

    def _progress_path(self, settings: Settings) -> Path:
        return settings.data_dir / "progress.json"

    def _done_ids(self, settings: Settings, video_id: str) -> list[int]:
        return (read_json(self._progress_path(settings)) or {}).get(video_id, [])

    def _course_payload(self, pipeline: Pipeline, course, segments) -> dict:
        done = self._done_ids(pipeline.settings, course.video_id)
        return {
            "video_id": course.video_id,
            "title": course.title,
            "summary": course.summary,
            "repo": course.repo,
            "kind": course.kind,
            "kind_label": KIND_LABELS.get(course.kind, "General video"),
            "has_repo_map": bool(course.repo),
            "lessons": [
                {
                    "id": l.id,
                    "title": l.title,
                    "goal": l.goal,
                    "files": l.files,
                    "done": l.id in done,
                    "coverage": next(
                        (c for c in (pipeline.coverage(course, l, lv) for lv in teacher.LEVELS) if c), None
                    ),
                    "range": (
                        f"{fmt_time(segments[l.start_segment].start)} - {fmt_time(segments[l.end_segment].end)}"
                        if segments
                        else ""
                    ),
                }
                for l in course.lessons
            ],
        }

    # ----- setup -----
    @_safe
    def get_config(self) -> dict:
        settings = load_settings(require_key=False)
        return {
            "has_key": bool(settings.api_key),
            "env_path": str(settings.env_path),
            "models": settings.models,
            "version": __version__,
        }

    @_safe
    def save_key(self, key: str) -> dict:
        """Validate the pasted Gemini key, test it with Google, and store it in the settings file."""
        key = (key or "").strip()
        if not KEY_FORMAT.fullmatch(key):
            raise PrimerError("That does not look like an API key. Copy the whole key, with no spaces, and try again.")
        self._check_key(key)
        settings = load_settings(require_key=False)
        if not settings.env_path.exists():
            settings.env_path.write_text(f"PRIMER_MODEL={DEFAULT_MODEL}\n", encoding="utf-8")
        set_env_value(settings.env_path, "GEMINI_API_KEY", key)
        return {"ok": True}

    @_safe
    def open_env(self) -> dict:
        """Open the .env file (creating it from a template if needed) so the user can paste the API key."""
        settings = load_settings(require_key=False)
        if not settings.env_path.exists():
            settings.env_path.write_text(
                f"# Paste your free key after the equals sign. Get one at https://aistudio.google.com/apikey\n"
                f"GEMINI_API_KEY=\nPRIMER_MODEL={DEFAULT_MODEL}\n",
                encoding="utf-8",
            )
        if sys.platform == "win32":
            os.startfile(str(settings.env_path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(settings.env_path)])
        else:
            subprocess.Popen(["xdg-open", str(settings.env_path)])
        return {"path": str(settings.env_path)}

    @_safe
    def open_link(self, url: str) -> dict:
        if url.lower().startswith(("http://", "https://")):
            webbrowser.open(url)
        return {"ok": True}

    # ----- courses -----
    @_safe
    def library(self) -> dict:
        settings = load_settings(require_key=False)
        root = settings.data_dir / "videos"
        items = []
        for course_file in sorted(root.glob("*/course.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            data = read_json(course_file) or {}
            video_id = data.get("video_id", course_file.parent.name)
            items.append(
                {
                    "video_id": video_id,
                    "title": data.get("title", video_id),
                    "lessons": len(data.get("lessons", [])),
                    "done": len(self._done_ids(settings, video_id)),
                }
            )
        return {"courses": items}

    @_safe
    def start(self, url: str, repo: str = "") -> dict:
        if not url.strip() and not repo.strip():
            return {"error": "Paste a YouTube link, a GitHub repository link, or both."}
        with self._lock:
            if self._job["state"] == "running":
                return {"error": "A course is already being built. Please wait for it to finish."}
            pipeline = self._pipeline()  # raises a clear error if the key is missing
            self._job = {"state": "running", "log": [], "error": "", "video_id": ""}
        threading.Thread(target=self._run_job, args=(pipeline, url.strip(), repo.strip()), daemon=True).start()
        return {"ok": True}

    def _run_job(self, pipeline: Pipeline, url: str, repo: str) -> None:
        try:
            if url:
                course, segments = pipeline.prepare(url, repo_url=repo or None)
            else:  # repository only: no video
                course, segments = pipeline.prepare_repo(repo)
            with self._lock:
                self._open[course.video_id] = (pipeline, course, segments)
                self._job.update(state="done", video_id=course.video_id)
        except PrimerError as exc:
            with self._lock:
                self._job.update(state="error", error=str(exc))
        except Exception as exc:
            with self._lock:
                self._job.update(state="error", error=f"Unexpected error: {exc}")

    @_safe
    def job(self) -> dict:
        with self._lock:
            return {**self._job, "log": self._job["log"][-60:]}

    @_safe
    def course(self, video_id: str) -> dict:
        with self._lock:
            entry = self._open.get(video_id)
        if entry is None:
            pipeline = self._pipeline()
            course, segments = pipeline.open(video_id)  # fully cached: no AI calls, no network
            entry = (pipeline, course, segments)
            with self._lock:
                self._open[video_id] = entry
        return self._course_payload(*entry)

    @_safe
    def lesson(self, video_id: str, lesson_id: int, level: str = "beginner") -> dict:
        pipeline, course, segments = self._entry(video_id)
        lesson = self._find(course, lesson_id)
        text = pipeline.lesson(course, segments, lesson, level if level in teacher.LEVELS else "beginner")
        return {
            "markdown": convert_diagram(text),
            "title": lesson.title,
            "goal": lesson.goal,
            "coverage": pipeline.coverage(course, lesson, level if level in teacher.LEVELS else "beginner"),
        }

    @_safe
    def ask(self, video_id: str, lesson_id: int, question: str, level: str = "beginner") -> dict:
        pipeline, course, segments = self._entry(video_id)
        lesson = self._find(course, lesson_id)
        history = self._history.setdefault((video_id, lesson_id), [])
        reply = teacher.answer(
            pipeline.llm, course, lesson, segments, question.strip(), history,
            level if level in teacher.LEVELS else "beginner", pipeline.lesson_files(lesson, segments),
        )
        history.append((question.strip(), reply))
        return {"markdown": reply}

    @_safe
    def rebuild_lesson(self, video_id: str, lesson_id: int, level: str = "beginner") -> dict:
        """Write one lesson again (uses one AI request); the old text is replaced."""
        pipeline, course, segments = self._entry(video_id)
        lesson = self._find(course, lesson_id)
        level = level if level in teacher.LEVELS else "beginner"
        text = pipeline.rebuild_lesson(course, segments, lesson, level)
        return {
            "markdown": convert_diagram(text),
            "title": lesson.title,
            "goal": lesson.goal,
            "coverage": pipeline.coverage(course, lesson, level),
        }

    @_safe
    def delete_course(self, video_id: str) -> dict:
        """Delete a course and its saved progress. Needs no API key."""
        settings = load_settings(require_key=False)
        with self._lock:
            if self._job["state"] == "running" and self._job.get("video_id") == video_id:
                return {"error": "This course is being built right now."}
            self._open.pop(video_id, None)
            for key in [k for k in self._history if k[0] == video_id]:
                self._history.pop(key, None)
        folder = settings.data_dir / "videos" / video_id
        if not video_id or "/" in video_id or "\\" in video_id or video_id.startswith(".") or not folder.is_dir():
            return {"error": "That course does not exist."}
        import shutil

        shutil.rmtree(folder, ignore_errors=True)
        progress = read_json(self._progress_path(settings)) or {}
        if progress.pop(video_id, None) is not None:
            write_json(self._progress_path(settings), progress)
        return {"ok": True}

    @_safe
    def repo_map(self, video_id: str) -> dict:
        """The project map: overview, key files with their roles, and which lessons use each file."""
        pipeline, course, segments = self._entry(video_id)
        data = pipeline.repo_map(course, segments)
        if data is None:
            raise PrimerError("This course has no repository attached.")
        return data

    @_safe
    def mark_done(self, video_id: str, lesson_id: int, done: bool = True) -> dict:
        settings = load_settings(require_key=False)
        data = read_json(self._progress_path(settings)) or {}
        ids = set(data.get(video_id, []))
        (ids.add if done else ids.discard)(int(lesson_id))
        data[video_id] = sorted(ids)
        write_json(self._progress_path(settings), data)
        return {"done": data[video_id]}

    # ----- internals -----
    def _entry(self, video_id: str) -> tuple:
        with self._lock:
            entry = self._open.get(video_id)
        if entry is None:
            self.course(video_id)
            entry = self._open[video_id]
        return entry

    @staticmethod
    def _find(course, lesson_id: int):
        for lesson in course.lessons:
            if lesson.id == int(lesson_id):
                return lesson
        raise PrimerError("That lesson does not exist.")


def main() -> int:
    import webview  # imported here so the rest of Primer works without a display

    index = Path(__file__).resolve().parent / "ui" / "index.html"
    webview.create_window("Primer", str(index), js_api=Api(), width=1220, height=820, min_size=(960, 640))
    webview.start()
    return 0
