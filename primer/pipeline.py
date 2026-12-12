"""Orchestrates fetch -> segment -> digest -> (repo) -> course -> lesson, caching every expensive step."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable, Optional

from . import repo as repo_mod
from . import teacher, youtube
from .chunking import Segment, segment_transcript
from .config import Settings
from .course import Course, Lesson, build_course, digest_segments
from .errors import TranscriptError
from .llm import LLM
from .store import read_json, read_text, write_json, write_text


class Pipeline:
    def __init__(self, settings: Settings, llm: LLM, log: Callable[[str], None] = print) -> None:
        self.settings = settings
        self.llm = llm
        self.log = log
        self.repo_files: dict[str, str] = {}

    def _video_dir(self, video_id: str):
        return self.settings.data_dir / "videos" / video_id

    def _load_repo(self, repo_url: str, refresh: bool) -> tuple[str, dict]:
        if repo_mod.is_local_folder(repo_url):
            key, subdir, ref = repo_mod.local_key(repo_url), "", None
            folder_name = repo_mod.folder_for_key(key)
        else:
            ref = repo_mod.parse_repo_url(repo_url)
            key, folder_name = ref.key, ref.folder
        folder = self.settings.data_dir / "repos" / folder_name
        files = None if refresh else read_json(folder / "files.json")
        if files is None:
            if ref is None:
                self.log(f"Reading local folder {repo_url}...")
                files = repo_mod.collect_local(repo_url)
            else:
                self.log(f"Downloading repository {key} (large repositories can take a minute)...")
                source = repo_mod.download_zip(ref)
                try:
                    files = repo_mod.collect_files(source, ref.subdir)
                finally:
                    if isinstance(source, Path):
                        source.unlink(missing_ok=True)
            write_json(folder / "files.json", files)
        self.repo_files = files
        summary = None if refresh else read_json(folder / "summary.json")
        if summary is None:
            self.log(f"Studying {len(files)} files...")
            summary = repo_mod.summarize_repo(self.llm, files)
            write_json(folder / "summary.json", summary)
        return key, summary

    def _cached_repo(self, key: str) -> Optional[dict]:
        """Reuse a repository saved by an earlier run (so a later run without --repo keeps the code lessons)."""
        folder = self.settings.data_dir / "repos" / repo_mod.folder_for_key(key)
        files, summary = read_json(folder / "files.json"), read_json(folder / "summary.json")
        if files is None or summary is None:
            return None
        self.repo_files = files
        return summary

    def prepare(
        self, url: str, repo_url: Optional[str] = None, refresh: bool = False
    ) -> tuple[Course, list[Segment]]:
        video_id = youtube.extract_video_id(url)
        folder = self._video_dir(video_id)

        cached = read_json(folder / "transcript.json")
        if cached is None:
            self.log("Downloading transcript...")
            snippets, language = youtube.fetch_transcript(video_id)
            cached = {
                "video_id": video_id,
                "title": youtube.fetch_title(video_id),
                "language": language,
                "snippets": [vars(s) for s in snippets],
            }
            write_json(folder / "transcript.json", cached)
        snippets = [youtube.Snippet(**s) for s in cached["snippets"]]
        segments = segment_transcript(snippets)
        if not segments:
            raise TranscriptError("The transcript is empty.")

        repo_key, repo_summary = "", None
        previous = read_json(folder / "course.json")
        if repo_url:
            repo_key, repo_summary = self._load_repo(repo_url, refresh)
        elif previous and previous.get("repo"):
            repo_summary = self._cached_repo(previous["repo"])
            repo_key = previous["repo"] if repo_summary else ""

        digests = None if refresh else read_json(folder / "digests.json")
        if digests is None or len(digests) != len(segments):
            self.log(f"Reading the video in {len(segments)} parts...")
            digests = digest_segments(
                self.llm, segments, on_progress=lambda i, n: self.log(f"  Summarising batch {i}/{n}")
            )
            write_json(folder / "digests.json", digests)

        course_data = None if refresh else read_json(folder / "course.json")
        course = Course.from_dict(course_data) if course_data else None
        if course is None or course.lessons[-1].end_segment != len(segments) - 1 or course.repo != repo_key:
            self.log("Designing the course...")
            course = build_course(self.llm, video_id, cached["title"], digests, segments, repo_key, repo_summary)
            write_json(folder / "course.json", course.to_dict())
            shutil.rmtree(folder / "lessons", ignore_errors=True)  # old lessons no longer match
        return course, segments

    def lesson_files(self, lesson: Lesson) -> dict[str, str]:
        return {p: self.repo_files[p] for p in lesson.files if p in self.repo_files}

    def lesson(self, course: Course, segments: list[Segment], lesson: Lesson, level: str = "beginner") -> str:
        path = self._video_dir(course.video_id) / "lessons" / f"{lesson.id}_{level}_{teacher.TEACH_VERSION}.md"
        cached = read_text(path)
        if cached:
            return cached
        text = teacher.teach(self.llm, course, lesson, segments, level, self.lesson_files(lesson))
        write_text(path, text)
        return text
