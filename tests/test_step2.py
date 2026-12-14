"""Step 2: concept-based planning, no 14-lesson cap, lessons of 10-20 minutes, coverage meter."""
import json
import re

from primer import teacher
from primer.chunking import segment_transcript
from primer.config import Settings
from primer.course import (
    COURSE_SYSTEM, DIGEST_SYSTEM, Course, Lesson, _target_lessons, build_concepts, digest_segments,
    normalize_lessons, parse_clock,
)
from primer.pipeline import Pipeline
from primer.youtube import Snippet


def snippets(minutes):
    return [Snippet(text=f"sentence {i}", start=i * 10.0, duration=10.0) for i in range(minutes * 6)]


class ConceptLLM:
    """Digest returns two concepts per segment; the lesson claims what the test tells it to."""

    def __init__(self, claim=None):
        self.calls, self.prompts, self.claim = 0, [], claim

    def generate(self, prompt, *, system=None, json_output=False, temperature=0.4):
        self.calls += 1
        self.prompts.append(prompt)
        if system == DIGEST_SYSTEM:
            out = []
            for i in (int(x) for x in re.findall(r"### Segment (\d+)", prompt)):
                out.append({"index": i, "topic": f"T{i}", "summary": "s", "key_terms": [],
                            "concepts": [{"name": f"Alpha{i} idea", "time": f"{i * 10}:30"}, {"name": f"Beta{i} step", "time": "bad"}]})
            return json.dumps(out)
        if system == COURSE_SYSTEM:
            return json.dumps({"kind": "tutorial", "summary": "s", "lessons": [
                {"title": "Everything", "goal": "g", "start_segment": 0, "end_segment": 99}]})
        ids = re.findall(r"^(c\d+) \[", prompt, flags=re.MULTILINE)
        claimed = ids if self.claim is None else self.claim(ids)
        body = "## Lesson map\n" + " ".join(f"Alpha{i} Beta{i}" for i in range(12))
        return body + "\nCOVERED: " + ", ".join(claimed)


def test_parse_clock():
    assert parse_clock("12:30") == 750 and parse_clock("[1:02:05]") == 3725
    assert parse_clock("soon") is None and parse_clock("12") is None


def test_no_lesson_cap_and_lessons_are_10_to_20_minutes():
    assert _target_lessons(48) == 32  # an 8-hour video is no longer squeezed into 14 lessons
    digests = [{"index": i, "topic": f"T{i}"} for i in range(48)]
    lessons = normalize_lessons([{"title": "All", "start_segment": 0, "end_segment": 47}], digests)
    assert len(lessons) == 24 and all(l.end_segment - l.start_segment <= 1 for l in lessons)
    assert lessons[-1].end_segment == 47


def test_digest_concepts_are_parsed_and_clamped():
    segs = segment_transcript(snippets(25))
    digests = digest_segments(ConceptLLM(), segs)
    assert digests[1]["concepts"][0]["t"] == 630.0 or digests[1]["concepts"][0]["t"] == segs[1].end  # clamped inside the segment
    assert all(segs[d["index"]].start <= c["t"] <= segs[d["index"]].end for d in digests for c in d["concepts"])
    concepts = build_concepts(digests)
    assert concepts[0]["id"] == "c1" and len({c["id"] for c in concepts}) == len(concepts)


def test_lessons_get_their_concept_ids():
    concepts = [{"id": "c1", "name": "a", "segment": 0, "t": 0}, {"id": "c2", "name": "b", "segment": 2, "t": 0}]
    lessons = normalize_lessons([{"title": "x", "start_segment": 0, "end_segment": 1},
                                 {"title": "y", "start_segment": 2, "end_segment": 3}],
                                [{"index": i, "topic": "t"} for i in range(4)], concepts=concepts)
    assert lessons[0].concept_ids == ["c1"] and lessons[1].concept_ids == ["c2"]


def prepared(tmp_path, llm):
    settings = Settings(api_key="k", model="m", home=tmp_path)
    pipe = Pipeline(settings, llm, log=lambda *_: None)
    folder = settings.data_dir / "videos" / "abcdefghijk"
    folder.mkdir(parents=True)
    (folder / "transcript.json").write_text(json.dumps(
        {"video_id": "abcdefghijk", "title": "T", "language": "en", "snippets": [vars(s) for s in snippets(35)]}))
    course, segs = pipe.prepare("abcdefghijk")
    return pipe, course, segs


def test_pipeline_builds_concepts_and_reports_coverage(tmp_path):
    pipe, course, segs = prepared(tmp_path, ConceptLLM())
    assert course.concepts and all(l.concept_ids for l in course.lessons)
    lesson = course.lessons[0]
    text = pipe.lesson(course, segs, lesson)
    assert "COVERED" not in text  # the bookkeeping line never reaches the learner
    cov = pipe.coverage(course, lesson)
    assert cov["percent"] == 100 and cov["total"] == len(lesson.concept_ids) and cov["missed"] == []


def test_missed_concepts_move_to_the_next_lesson(tmp_path):
    llm = ConceptLLM(claim=lambda ids: ids[:1])  # the teacher admits it taught only the first concept
    pipe, course, segs = prepared(tmp_path, llm)
    assert len(course.lessons) >= 2
    first, second = course.lessons[0], course.lessons[1]
    pipe.lesson(course, segs, first)
    cov = pipe.coverage(course, first)
    assert cov["covered"] == 1 and cov["missed"]
    pipe.lesson(course, segs, second)
    prompt = llm.prompts[-1]
    assert "CARRIED OVER FROM THE PREVIOUS LESSON" in prompt and cov["missed"][0] in prompt


def test_parse_coverage_and_mentioned():
    body, ids = teacher.parse_coverage("## A\nText\n\nCOVERED: c1, C3,c10")
    assert ids == ["c1", "c3", "c10"] and "COVERED" not in body
    assert teacher.parse_coverage("## A\nText") == ("## A\nText", None)
    assert teacher.mentioned("Vector database", "we store a vector index") is True
    assert teacher.mentioned("Qdrant collection", "nothing relevant here") is False


def test_old_course_without_concepts_still_loads():
    old = {"video_id": "v", "title": "T", "summary": "", "lessons": [
        {"id": 1, "title": "L", "goal": "", "start_segment": 0, "end_segment": 1, "concepts": [], "files": []}]}
    course = Course.from_dict(old)
    assert course.concepts == [] and course.lessons[0].concept_ids == []
