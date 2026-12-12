"""Turn segments into a course map: digest each part, then design ordered lessons."""
from __future__ import annotations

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
BATCH_CHARS = 60_000


@dataclass
class Lesson:
    id: int
    title: str
    goal: str
    start_segment: int
    end_segment: int
    concepts: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)  # repo files that belong to this lesson


@dataclass
class Course:
    video_id: str
    title: str
    summary: str
    lessons: list[Lesson]
    repo: str = ""  # repo key such as "owner/name", empty when no repository is attached
    repo_overview: str = ""
    kind: str = "tutorial"  # one of KINDS: decides how the teacher explains each lesson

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
            kind=data.get("kind") if data.get("kind") in KINDS else "tutorial",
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


def digest_segments(
    llm: LLM,
    segments: list[Segment],
    on_progress: Optional[Callable[[int, int], None]] = None,
    batch_chars: int = BATCH_CHARS,
) -> list[dict]:
    """One short digest (topic, summary, key terms) per segment, a few segments per LLM call."""
    digests: dict[int, dict] = {}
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
            '"summary": "<1-2 sentences on what is taught>", "key_terms": ["<term>", ...]}\n\n' + body
        )
        raw = parse_json(llm.generate(prompt, system=DIGEST_SYSTEM, json_output=True, temperature=0.2))
        for item in raw if isinstance(raw, list) else []:
            try:
                digests[int(item["index"])] = {
                    "index": int(item["index"]),
                    "topic": str(item.get("topic", "")).strip(),
                    "summary": str(item.get("summary", "")).strip(),
                    "key_terms": [str(t) for t in item.get("key_terms", [])][:8],
                }
            except (KeyError, TypeError, ValueError):
                continue
    result = []
    for seg in segments:  # guarantee one digest per segment, even if the model skipped one
        result.append(
            digests.get(seg.index)
            or {"index": seg.index, "topic": f"Part {seg.index + 1}", "summary": seg.text[:200], "key_terms": []}
        )
    return result


def _target_lessons(n_segments: int) -> int:
    return max(1, min(14, round(n_segments / 3))) if n_segments >= 3 else n_segments


def normalize_lessons(raw: object, digests: list[dict], allowed_files: Iterable[str] = ()) -> list[Lesson]:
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
        return lessons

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
    return lessons


def build_course(
    llm: LLM,
    video_id: str,
    title: str,
    digests: list[dict],
    segments: list[Segment],
    repo_key: str = "",
    repo_summary: Optional[dict] = None,
) -> Course:
    lines = "\n".join(
        f"[{d['index']}] {fmt_time(segments[d['index']].start)}-{fmt_time(segments[d['index']].end)} "
        f"{d['topic']}: {d['summary']} (terms: {', '.join(d['key_terms'])})"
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
        f"Then design about {_target_lessons(len(digests))} lessons for a learner, ordered so each lesson builds on the "
        "earlier ones. Each lesson covers a contiguous range of segments; together the lessons cover the whole video "
        "without overlap. Use plain-English titles. For a talk or podcast, make each lesson one main theme or idea; "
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
        lessons=normalize_lessons(data.get("lessons"), digests, [k["path"] for k in key_files]),
        repo=repo_key,
        repo_overview=(repo_summary or {}).get("overview", ""),
        kind=str(data.get("kind", "")).strip().lower() if str(data.get("kind", "")).strip().lower() in KINDS else "other",
    )
