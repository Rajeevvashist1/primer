"""Orchestrates fetch -> segment -> digest -> (repo) -> course -> lesson, caching every expensive step."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable, Optional

from . import repo as repo_mod
from . import teacher, youtube
from .chunking import Segment, segment_transcript
from .config import Settings
from .course import Course, Lesson, build_course, build_repo_course, digest_segments, repo_course_id
from .errors import TranscriptError
from .llm import LLM
from .store import read_json, read_text, write_json, write_text

MAX_CARRY = 6  # ideas a lesson can inherit from the previous one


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
        digests_stale = digests is None or len(digests) != len(segments) or any("concepts" not in d for d in digests)
        if digests_stale:
            self.log(f"Reading the video in {len(segments)} parts...")
            digests = digest_segments(
                self.llm, segments, on_progress=lambda i, n: self.log(f"  Summarising batch {i}/{n}")
            )
            write_json(folder / "digests.json", digests)

        course_data = None if refresh else read_json(folder / "course.json")
        course = Course.from_dict(course_data) if course_data else None
        if (
            digests_stale
            or course is None
            or course.lessons[-1].end_segment != len(segments) - 1
            or course.repo != repo_key
        ):
            self.log("Designing the course...")
            course = build_course(self.llm, video_id, cached["title"], digests, segments, repo_key, repo_summary)
            write_json(folder / "course.json", course.to_dict())
            shutil.rmtree(folder / "lessons", ignore_errors=True)  # old lessons no longer match
        return course, segments

    def prepare_repo(self, repo_url: str, refresh: bool = False) -> tuple[Course, list[Segment]]:
        """A course from a repository alone: no video, no transcript."""
        key, summary = self._load_repo(repo_url, refresh)
        folder = self._video_dir(repo_course_id(key))
        data = None if refresh else read_json(folder / "course.json")
        if data and data.get("repo") == key:
            return Course.from_dict(data), []
        self.log("Designing the course from the repository...")
        course = build_repo_course(self.llm, key, self.repo_files, summary)
        write_json(self._video_dir(course.video_id) / "course.json", course.to_dict())
        shutil.rmtree(self._video_dir(course.video_id) / "lessons", ignore_errors=True)
        return course, []

    def open(self, video_id: str) -> tuple[Course, list[Segment]]:
        """Reopen a saved course from the cache (video courses and repository courses alike)."""
        if video_id.startswith("repo-"):
            data = read_json(self._video_dir(video_id) / "course.json")
            if not data:
                raise TranscriptError("This course no longer exists.")
            course = Course.from_dict(data)
            if self._cached_repo(course.repo) is None:
                raise TranscriptError("The saved repository files for this course are missing. Please build it again.")
            return course, []
        return self.prepare(video_id)

    def lesson_files(self, lesson: Lesson, segments: Optional[list[Segment]] = None) -> dict[str, str]:
        """Repository files for a lesson: the ones the speaker mentions (by file or function name), then the
        files chosen when the course was designed. Big files are cut down to the functions the speaker mentions."""
        if not self.repo_files:
            return {}
        text = " ".join(s.text for s in segments[lesson.start_segment : lesson.end_segment + 1]) if segments else ""
        matches = {m["path"]: m for m in repo_mod.match_mentions(self.repo_files, text)} if text else {}
        chosen: list[str] = list(matches)
        for path in lesson.files:  # then the designer's choices; documents last and at most two
            if path in self.repo_files and path not in chosen:
                chosen.append(path)
        code = [p for p in chosen if repo_mod.file_kind(p) != "doc"][:6]
        docs = [p for p in chosen if repo_mod.file_kind(p) == "doc"][:2]
        return {
            p: repo_mod.excerpt(p, self.repo_files[p], matches.get(p, {}).get("symbols", []))
            for p in code + docs
        }

    def repo_map(self, course: Course, segments: list[Segment]) -> Optional[dict]:
        """Overview, the important files with their roles, and which lessons use each (no AI call)."""
        summary = self._cached_repo(course.repo) if course.repo else None
        if summary is None:
            return None
        usage: dict[str, list[int]] = {}
        for lesson in course.lessons:
            for path in self.lesson_files(lesson, segments):
                usage.setdefault(path, []).append(lesson.id)
        roles = {k["path"]: k.get("role", "") for k in summary.get("key_files", [])}
        paths = list(dict.fromkeys([*roles, *usage]))
        return {
            "repo": course.repo,
            "overview": summary.get("overview", ""),
            "files": [
                {"path": p, "role": roles.get(p, ""), "kind": repo_mod.file_kind(p), "lessons": usage.get(p, [])}
                for p in paths
                if p in self.repo_files
            ],
        }

    def delete_course(self, video_id: str) -> None:
        """Remove a course with its lessons and transcript. Downloaded repositories stay (other courses may use them)."""
        if not video_id or "/" in video_id or "\\" in video_id or video_id.startswith("."):
            raise TranscriptError("That course cannot be deleted.")
        shutil.rmtree(self._video_dir(video_id), ignore_errors=True)

    def rebuild_lesson(self, course: Course, segments: list[Segment], lesson: Lesson, level: str = "beginner") -> str:
        """Throw away one cached lesson (this level) and write it again."""
        for suffix in (".md", ".cov.json"):
            self._lesson_path(course, lesson, level, suffix).unlink(missing_ok=True)
        return self.lesson(course, segments, lesson, level)

    def _lesson_path(self, course: Course, lesson: Lesson, level: str, suffix: str = ".md"):
        return self._video_dir(course.video_id) / "lessons" / f"{lesson.id}_{level}_{teacher.TEACH_VERSION}{suffix}"

    def lesson(self, course: Course, segments: list[Segment], lesson: Lesson, level: str = "beginner") -> str:
        path = self._lesson_path(course, lesson, level)
        cached = read_text(path)
        if cached:
            return cached
        by_id = {c["id"]: c for c in course.concepts}
        own = [by_id[i] for i in lesson.concept_ids if i in by_id]

        carry: list[dict] = []  # ideas the previous lesson did not manage to teach move to this one
        previous = next((l for l in course.lessons if l.id == lesson.id - 1), None)
        before = read_json(self._lesson_path(course, previous, level, ".cov.json")) if previous else None
        if before:
            missed = [i for i in before.get("expected", []) if i not in before.get("covered", []) and i in by_id]
            carry = [by_id[i] for i in missed[:MAX_CARRY]]
        inside = range(lesson.start_segment, lesson.end_segment + 1)
        extra = [segments[i] for i in sorted({c["segment"] for c in carry}) if i not in inside and i < len(segments)]

        raw = teacher.teach(
            self.llm, course, lesson, segments, level, self.lesson_files(lesson, segments),
            concepts=own, carry=carry, extra=extra,
        )
        text, claimed = teacher.parse_coverage(raw)
        expected = [c["id"] for c in carry + own]
        covered = [
            c["id"]
            for c in carry + own
            if (claimed is None or c["id"] in claimed) and teacher.mentioned(c["name"], text)
        ]
        write_text(path, text)
        if expected:
            write_json(self._lesson_path(course, lesson, level, ".cov.json"), {"expected": expected, "covered": covered})
        return text

    def coverage(self, course: Course, lesson: Lesson, level: str = "beginner") -> Optional[dict]:
        """Estimated share of this lesson's key ideas that the written lesson really teaches (no extra AI call)."""
        data = read_json(self._lesson_path(course, lesson, level, ".cov.json"))
        if not data or not data.get("expected"):
            return None
        names = {c["id"]: c["name"] for c in course.concepts}
        expected, covered = data["expected"], set(data.get("covered", []))
        return {
            "covered": len([i for i in expected if i in covered]),
            "total": len(expected),
            "percent": round(100 * len([i for i in expected if i in covered]) / len(expected)),
            "missed": [names.get(i, i) for i in expected if i not in covered],
        }
