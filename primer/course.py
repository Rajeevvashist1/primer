"""Turn segments into a course map: digest each part, then design ordered lessons."""
from __future__ import annotations

import re

import math
from dataclasses import asdict, dataclass, field
from typing import Callable, Iterable, Optional

from .chunking import Segment, fmt_time
from .llm import LLM, parse_json

DIGEST_SYSTEM = (
    "You analyse parts of a video transcript for a learning app. Be factual and concise. "
    "Use only the text provided. Return JSON only."
)
COURSE_SYSTEM = (
    "You are an expert curriculum designer who turns long videos into clear, useful courses. "
    "Return JSON only."
)
KINDS = {
    "tutorial": "a programming, software or engineering tutorial or project walkthrough",
    "study": "an academic or school/college subject lecture (science, maths, theory, concepts)",
    "exam": "exam preparation such as aptitude, reasoning, quantitative or competitive-exam tricks and problem solving",
    "talk": "a podcast, interview, talk or self-improvement/productivity video where the value is ideas to apply",
    "other": "anything else",
}
ALL_KINDS = tuple(KINDS) + ("repo",)  # "repo" = a course built from a repository alone (no video)
BATCH_CHARS = 60_000
MAX_LESSON_SEGMENTS = 2  # a segment is about 10 minutes, so a lesson is 10-20 minutes


@dataclass
class Lesson:
    id: int
    title: str
    goal: str
    start_segment: int
    end_segment: int
    concepts: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)  # repo files that belong to this lesson
    concept_ids: list[str] = field(default_factory=list)  # ids of the course concepts taught in this lesson


@dataclass
class Course:
    video_id: str
    title: str
    summary: str
    lessons: list[Lesson]
    repo: str = ""  # repo key such as "owner/name", empty when no repository is attached
    repo_overview: str = ""
    kind: str = "tutorial"  # one of KINDS: decides how the teacher explains each lesson
    concepts: list[dict] = field(default_factory=list)  # every concept of the video: {id, name, segment, t}

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Course":
        return cls(
            video_id=data["video_id"],
            title=data["title"],
            summary=data.get("summary", ""),
            lessons=[Lesson(**item) for item in data["lessons"]],
            repo=data.get("repo", ""),
            repo_overview=data.get("repo_overview", ""),
            kind=data.get("kind") if data.get("kind") in ALL_KINDS else "tutorial",
            concepts=list(data.get("concepts") or []),
        )


def _batches(segments: list[Segment], limit: int) -> list[list[Segment]]:
    batches: list[list[Segment]] = []
    current: list[Segment] = []
    size = 0
    for seg in segments:
        if current and size + len(seg.text) > limit:
            batches.append(current)
            current, size = [], 0
        current.append(seg)
        size += len(seg.text)
    if current:
        batches.append(current)
    return batches


def parse_clock(value: object) -> Optional[float]:
    """Seconds for '12:30', '1:02:05' or '[12:30]'; None when it is not a clock time."""
    parts = str(value).strip().strip("[]").split(":")
    if not 2 <= len(parts) <= 3 or not all(p.strip().isdigit() for p in parts):
        return None
    seconds = 0
    for p in parts:
        seconds = seconds * 60 + int(p)
    return float(seconds)


def build_concepts(digests: list[dict]) -> list[dict]:
    """Flatten the per-segment concept lists into one ordered list with ids c1, c2, ..."""
    concepts: list[dict] = []
    for d in digests:
        for item in d.get("concepts") or []:
            name = str(item.get("name", "")).strip()
            if not name or (concepts and concepts[-1]["name"].lower() == name.lower()):
                continue
            concepts.append({"id": f"c{len(concepts) + 1}", "name": name, "segment": d["index"], "t": float(item.get("t", 0))})
    return concepts


def digest_segments(
    llm: LLM,
    segments: list[Segment],
    on_progress: Optional[Callable[[int, int], None]] = None,
    batch_chars: int = BATCH_CHARS,
) -> list[dict]:
    """One short digest (topic, summary, key terms) per segment, a few segments per LLM call."""
    digests: dict[int, dict] = {}
    by_index = {seg.index: seg for seg in segments}
    batches = _batches(segments, batch_chars)
    for number, batch in enumerate(batches, start=1):
        if on_progress:
            on_progress(number, len(batches))
        body = "\n\n".join(
            f"### Segment {s.index} [{fmt_time(s.start)} - {fmt_time(s.end)}]\n{s.text}" for s in batch
        )
        prompt = (
            "For every segment below, return a JSON array with one object per segment:\n"
            '{"index": <segment number>, "topic": "<at most 8 words>", '
            '"summary": "<1-2 sentences on what is taught>", "key_terms": ["<term>", ...], '
            '"concepts": [{"name": "<one distinct concept, step, tool, command, setting or example that is taught or '
            'shown, at most 8 words>", "time": "<mm:ss from the nearest [mm:ss] marker>"}]}\n'
            "List EVERY distinct thing the speaker teaches or demonstrates in that segment, in order, between 3 and 12 "
            "per segment. Ignore greetings, sponsor messages and filler.\n\n" + body
        )
        raw = parse_json(llm.generate(prompt, system=DIGEST_SYSTEM, json_output=True, temperature=0.2))
        for item in raw if isinstance(raw, list) else []:
            try:
                index = int(item["index"])
                seg = by_index.get(index)
                concepts = []
                for c in (item.get("concepts") or [])[:14]:
                    name = str(c.get("name", "")).strip()[:80] if isinstance(c, dict) else ""
                    if not name:
                        continue
                    t = parse_clock(c.get("time", ""))
                    if seg is not None:
                        t = seg.start if t is None else min(max(t, seg.start), seg.end)
                    concepts.append({"name": name, "t": t or 0.0})
                digests[index] = {
                    "index": index,
                    "topic": str(item.get("topic", "")).strip(),
                    "summary": str(item.get("summary", "")).strip(),
                    "key_terms": [str(t) for t in item.get("key_terms", [])][:8],
                    "concepts": concepts,
                }
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
    result = []
    for seg in segments:  # guarantee one digest per segment, even if the model skipped one
        result.append(
            digests.get(seg.index)
            or {"index": seg.index, "topic": f"Part {seg.index + 1}", "summary": seg.text[:200], "key_terms": [], "concepts": []}
        )
    return result


def _target_lessons(n_segments: int) -> int:
    """About one lesson per 15 minutes (1.5 segments). There is no upper limit: an 8-hour video gets about 32."""
    return max(1, round(n_segments / 1.5)) if n_segments else 0


def _split_long(lessons: list[Lesson]) -> list[Lesson]:
    """Cut any lesson longer than MAX_LESSON_SEGMENTS into consecutive parts, then renumber."""
    result: list[Lesson] = []
    for lesson in lessons:
        start = lesson.start_segment
        part = 1
        while start <= lesson.end_segment:
            end = min(start + MAX_LESSON_SEGMENTS - 1, lesson.end_segment)
            title = lesson.title if part == 1 else f"{lesson.title} (part {part})"
            result.append(Lesson(0, title, lesson.goal, start, end, lesson.concepts, lesson.files))
            start, part = end + 1, part + 1
    for number, lesson in enumerate(result, start=1):
        lesson.id = number
    return result


def _attach_concepts(lessons: list[Lesson], concepts: list[dict]) -> list[Lesson]:
    for lesson in lessons:
        lesson.concept_ids = [c["id"] for c in concepts if lesson.start_segment <= c["segment"] <= lesson.end_segment]
    return lessons


def normalize_lessons(
    raw: object, digests: list[dict], allowed_files: Iterable[str] = (), concepts: Optional[list[dict]] = None
) -> list[Lesson]:
    """Make lessons contiguous, ordered and covering every segment, whatever the model returned."""
    n = len(digests)
    allowed = set(allowed_files)
    items = []
    for item in raw if isinstance(raw, list) else []:
        try:
            items.append((int(item["start_segment"]), int(item["end_segment"]), item))
        except (KeyError, TypeError, ValueError):
            continue
    items.sort(key=lambda t: t[0])

    lessons: list[Lesson] = []
    cursor = 0
    for _, end, item in items:
        if cursor > n - 1:
            break
        end = min(max(end, cursor), n - 1)
        lessons.append(
            Lesson(
                id=len(lessons) + 1,
                title=str(item.get("title", "")).strip() or f"Lesson {len(lessons) + 1}",
                goal=str(item.get("goal", "")).strip(),
                start_segment=cursor,
                end_segment=end,
                concepts=[str(c) for c in item.get("concepts", [])][:8],
                files=[f for f in dict.fromkeys(map(str, item.get("files") or [])) if f in allowed][:4],
            )
        )
        cursor = end + 1
    if lessons and cursor <= n - 1:
        lessons[-1].end_segment = n - 1
    if lessons:
        return _attach_concepts(_split_long(lessons), concepts or [])

    # Fallback: equal-sized groups titled after their first segment.
    size = max(1, math.ceil(n / max(1, _target_lessons(n))))
    for start in range(0, n, size):
        end = min(start + size - 1, n - 1)
        lessons.append(
            Lesson(
                id=len(lessons) + 1,
                title=digests[start]["topic"] or f"Lesson {len(lessons) + 1}",
                goal="",
                start_segment=start,
                end_segment=end,
            )
        )
    return _attach_concepts(_split_long(lessons), concepts or [])


def build_course(
    llm: LLM,
    video_id: str,
    title: str,
    digests: list[dict],
    segments: list[Segment],
    repo_key: str = "",
    repo_summary: Optional[dict] = None,
) -> Course:
    concepts = build_concepts(digests)
    lines = "\n".join(
        f"[{d['index']}] {fmt_time(segments[d['index']].start)}-{fmt_time(segments[d['index']].end)} "
        f"{d['topic']}: {d['summary']} (ideas: {'; '.join(c['name'] for c in d.get('concepts') or []) or ', '.join(d['key_terms'])})"
        for d in digests
    )
    key_files = (repo_summary or {}).get("key_files", [])
    repo_block, files_schema = "", ""
    if key_files:
        listing = "\n".join(f"- {k['path']}: {k['role']}" for k in key_files)
        repo_block = (
            f"\nThe video comes with a code repository.\nOverview: {repo_summary.get('overview', '')}\n"
            f"Key files:\n{listing}\n"
            "For each lesson, list up to 4 of these files (exact paths) whose code the lesson explains; "
            "use an empty list when none apply.\n"
        )
        files_schema = ', "files": ["<path>"]'
    kind_list = "; ".join(f'"{name}" = {text}' for name, text in KINDS.items())
    prompt = (
        f'Video title: "{title}"\nThe video is split into {len(digests)} numbered segments (0 to {len(digests) - 1}):\n'
        f"{lines}\n{repo_block}\n"
        f"First classify the video as one of: {kind_list}.\n"
        f"Then design about {_target_lessons(len(digests))} lessons for a learner, in the order of the video. Each lesson "
        f"covers 1 or 2 consecutive segments (about 10-20 minutes) and never more than {MAX_LESSON_SEGMENTS}; together "
        "the lessons cover the whole video without overlap and without gaps. Use plain-English titles that name what "
        "the speaker teaches in that part. For a talk or podcast, make each lesson one main theme or idea; "
        "for exam preparation, make each lesson one topic or question type.\n"
        'Return JSON: {"kind": "<tutorial|study|exam|talk|other>", '
        '"summary": "<2-3 sentences on what the video is about and who it helps>", "lessons": '
        '[{"title": "...", "goal": "<what the learner will understand>", "start_segment": <int>, '
        f'"end_segment": <int, inclusive>, "concepts": ["..."]{files_schema}}}]}}'
    )
    raw = parse_json(llm.generate(prompt, system=COURSE_SYSTEM, json_output=True, temperature=0.3))
    data = raw if isinstance(raw, dict) else {}
    return Course(
        video_id=video_id,
        title=title,
        summary=str(data.get("summary", "")).strip(),
        lessons=normalize_lessons(data.get("lessons"), digests, [k["path"] for k in key_files], concepts),
        repo=repo_key,
        repo_overview=(repo_summary or {}).get("overview", ""),
        kind=str(data.get("kind", "")).strip().lower() if str(data.get("kind", "")).strip().lower() in KINDS else "other",
        concepts=concepts,
    )


def repo_course_id(repo_key: str) -> str:
    """Folder name of a course that is built from a repository alone."""
    return "repo-" + re.sub(r"[^A-Za-z0-9._-]+", "-", repo_key.replace("local:", ""))[:60].strip("-")


def normalize_repo_lessons(raw: object, files: dict[str, str], key_files: list[dict]) -> list[Lesson]:
    """Repair the model's lesson list for a repository course: known files only, every lesson has files."""
    from .repo import file_kind

    known = set(files)
    lessons: list[Lesson] = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        paths: list[str] = []
        for path in item.get("files", []) if isinstance(item.get("files"), list) else []:
            if str(path) in known and str(path) not in paths:
                paths.append(str(path))
        if not paths:
            continue
        lessons.append(Lesson(len(lessons) + 1, str(item.get("title", "")).strip() or f"Part {len(lessons) + 1}",
                              str(item.get("goal", "")).strip(), 0, 0, [], paths[:5]))
    if lessons:
        return lessons
    # Fallback: real code and configuration first, three files per lesson, in the order of the key files.
    ordered = [k["path"] for k in key_files if k["path"] in known] or list(files)
    ordered = sorted(dict.fromkeys(ordered), key=lambda p: file_kind(p) == "doc")[:30]
    for i in range(0, len(ordered), 3):
        group = ordered[i : i + 3]
        lessons.append(Lesson(len(lessons) + 1, f"Part {len(lessons) + 1}: {group[0].rsplit('/', 1)[-1]}",
                              "Understand these files and how they work together.", 0, 0, [], group))
    return lessons


def build_repo_course(llm: LLM, repo_key: str, files: dict[str, str], summary: dict) -> Course:
    """One AI call: a learning path through a repository (no video needed)."""
    from .repo import file_kind

    key_files = summary.get("key_files", [])
    listing = "\n".join(f"- {k['path']}: {k['role']}" for k in key_files)
    tree = "\n".join(f"{p} [{file_kind(p)}, {len(t)} chars]" for p, t in list(files.items())[:300])
    prompt = (
        f"Repository: {repo_key}\nOverview: {summary.get('overview', '')}\n\nKey files:\n{listing}\n\nAll files:\n{tree}\n\n"
        "Design a learning path that teaches this repository to a beginner: start with how the project is organised "
        "and its entry point, then follow the flow of the program, then supporting code and configuration. Each "
        "lesson covers 1 to 4 files that belong together (use exact paths from the list; prefer files marked code or "
        "config; a document may join a lesson only to explain the project). Use between 3 and 20 lessons.\n"
        'Return JSON: {"summary": "<2-3 sentences: what the project does and who it helps>", "lessons": '
        '[{"title": "...", "goal": "<what the learner will understand>", "files": ["<path>"]}]}'
    )
    raw = parse_json(llm.generate(prompt, system=COURSE_SYSTEM, json_output=True, temperature=0.3))
    data = raw if isinstance(raw, dict) else {}
    return Course(
        video_id=repo_course_id(repo_key),
        title=repo_key.replace("local:", ""),
        summary=str(data.get("summary", "")).strip() or summary.get("overview", ""),
        lessons=normalize_repo_lessons(data.get("lessons"), files, key_files),
        repo=repo_key,
        repo_overview=summary.get("overview", ""),
        kind="repo",
    )
