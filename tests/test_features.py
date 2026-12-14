"""Tests for the transcript fallback, video kinds, key saving and data migration."""
import json

import pytest

from primer import teacher, youtube
from primer.chunking import segment_transcript
from primer.config import migrate_legacy_files
from primer.course import COURSE_SYSTEM, Course, Lesson, build_course
from primer.errors import PrimerError, TranscriptError
from primer.gui import Api
from test_core import FakeLLM, make_snippets

JSON3 = json.dumps(
    {
        "events": [
            {"tStartMs": 0, "dDurationMs": 2000},  # window setup event without text
            {"tStartMs": 1500, "dDurationMs": 2500, "segs": [{"utf8": "Hello"}, {"utf8": " world\n"}]},
            {"tStartMs": 4000, "dDurationMs": 1000, "segs": [{"utf8": "\n"}]},
            {"tStartMs": 5000, "dDurationMs": 1000, "segs": [{"utf8": "Second line"}]},
        ]
    }
)


def test_parse_json3_keeps_text_and_timing():
    snippets = youtube.parse_json3(JSON3)
    assert [s.text for s in snippets] == ["Hello world", "Second line"]
    assert snippets[0].start == 1.5 and snippets[0].duration == 2.5
    assert youtube.parse_json3("not json") == []
    assert youtube.parse_json3("[]") == []


def test_pick_caption_prefers_english_and_manual():
    info = {
        "subtitles": {"hi": [{"ext": "json3", "url": "u-hi"}]},
        "automatic_captions": {"en": [{"ext": "vtt", "url": "x"}, {"ext": "json3", "url": "u-en-auto"}]},
    }
    assert youtube.pick_caption(info) == ("u-en-auto", "en")
    info["subtitles"]["en"] = [{"ext": "json3", "url": "u-en-manual"}]
    assert youtube.pick_caption(info) == ("u-en-manual", "en")
    assert youtube.pick_caption({"subtitles": {"hi": [{"ext": "json3", "url": "u-hi"}]}}) == ("u-hi", "hi")
    assert youtube.pick_caption({"subtitles": {"en": [{"ext": "vtt", "url": "x"}]}}) is None
    assert youtube.pick_caption({}) is None


def test_fetch_falls_back_to_ytdlp(monkeypatch):
    backup = ([youtube.Snippet("hi", 0.0, 1.0)], "en")

    def blocked(_):
        raise TranscriptError(youtube.BLOCKED_MESSAGE)

    monkeypatch.setattr(youtube, "_fetch_with_transcript_api", blocked)
    monkeypatch.setattr(youtube, "_fetch_with_ytdlp", lambda _: backup)
    assert youtube.fetch_transcript("dQw4w9WgXcQ") == backup


def test_fetch_reports_first_error_when_both_fail(monkeypatch):
    def first(_):
        raise TranscriptError("first problem")

    def second(_):
        raise TranscriptError("second problem")

    monkeypatch.setattr(youtube, "_fetch_with_transcript_api", first)
    monkeypatch.setattr(youtube, "_fetch_with_ytdlp", second)
    with pytest.raises(TranscriptError, match="first problem"):
        youtube.fetch_transcript("dQw4w9WgXcQ")


def test_unavailable_video_skips_backup(monkeypatch):
    def gone(_):
        raise youtube.UnavailableVideo("private")

    def never(_):
        raise AssertionError("backup must not run")

    monkeypatch.setattr(youtube, "_fetch_with_transcript_api", gone)
    monkeypatch.setattr(youtube, "_fetch_with_ytdlp", never)
    with pytest.raises(TranscriptError, match="private"):
        youtube.fetch_transcript("dQw4w9WgXcQ")


def test_diagnose_reports_each_method(monkeypatch):
    monkeypatch.setattr(youtube, "_fetch_with_transcript_api", lambda _: ([youtube.Snippet("a", 0, 1)], "en"))

    def broken(_):
        raise TranscriptError("nope")

    monkeypatch.setattr(youtube, "_fetch_with_ytdlp", broken)
    result = youtube.diagnose("dQw4w9WgXcQ")
    assert [(name, ok) for name, ok, _ in result] == [("youtube-transcript-api", True), ("yt-dlp", False)]


def test_migrate_legacy_files_copies_once_and_never_overwrites(tmp_path):
    legacy, home = tmp_path / "project", tmp_path / "appdata"
    (legacy / "data" / "videos").mkdir(parents=True)
    (legacy / "data" / "videos" / "x.json").write_text("{}")
    (legacy / ".env").write_text("GEMINI_API_KEY=old\n")
    home.mkdir()
    migrate_legacy_files(home, legacy)
    assert (home / ".env").read_text() == "GEMINI_API_KEY=old\n"
    assert (home / "data" / "videos" / "x.json").exists()
    (home / ".env").write_text("GEMINI_API_KEY=new\n")
    migrate_legacy_files(home, legacy)
    assert (home / ".env").read_text() == "GEMINI_API_KEY=new\n"
    assert (legacy / ".env").exists()  # the original is left alone
    migrate_legacy_files(legacy, legacy)  # same folder: nothing to do, no crash


def test_old_courses_default_to_tutorial_and_unknown_kinds_are_rejected():
    base = {"video_id": "v", "title": "T", "lessons": [{"id": 1, "title": "L", "goal": "", "start_segment": 0, "end_segment": 0}]}
    assert Course.from_dict(base).kind == "tutorial"
    assert Course.from_dict({**base, "kind": "talk"}).kind == "talk"
    assert Course.from_dict({**base, "kind": "bogus"}).kind == "tutorial"


class KindLLM(FakeLLM):
    def __init__(self, kind):
        super().__init__()
        self.kind = kind
        self.last_prompt = self.last_system = ""

    def generate(self, prompt, *, system=None, json_output=False, temperature=0.4):
        if system == COURSE_SYSTEM:
            self.last_prompt = prompt
            return json.dumps(
                {"kind": self.kind, "summary": "S", "lessons": [{"title": "A", "start_segment": 0, "end_segment": 99}]}
            )
        self.last_prompt, self.last_system = prompt, system or ""
        return "## What this is about\nx"


@pytest.mark.parametrize("raw,expected", [("exam", "exam"), ("Talk", "talk"), ("nonsense", "other"), (None, "other")])
def test_build_course_reads_kind(raw, expected):
    segs = segment_transcript(make_snippets(5))
    digests = [{"index": s.index, "topic": "t", "summary": "s", "key_terms": []} for s in segs]
    course = build_course(KindLLM(raw), "v", "Title", digests, segs)
    assert course.kind == expected


@pytest.mark.parametrize(
    "kind,must_have,must_not_have",
    [
        ("talk", ["## How to use this in your life", "## A simple plan", "## Be critical"], ["## Diagram"]),
        ("exam", ["## Shortcuts and tricks", "## Practice questions", "## Answers"], ["## Diagram"]),
        ("tutorial", ["## Lesson map", "COVERAGE RULE", "## Diagram", "## Answers"], ["## A simple plan", "## Where to watch"]),
        ("study", ["## Lesson map", "## Check yourself"], ["## Shortcuts and tricks", "## Where to watch"]),
        ("other", ["## Key points", "## Answers"], ["## Diagram"]),
    ],
)
def test_teacher_uses_a_template_per_kind(kind, must_have, must_not_have):
    segs = segment_transcript(make_snippets(5))
    course = Course("v", "T", "", [Lesson(1, "L", "g", 0, len(segs) - 1)], kind=kind)
    llm = KindLLM(kind)
    teacher.teach(llm, course, course.lessons[0], segs)
    assert "Teach this lesson" in llm.last_prompt
    for heading in must_have:
        assert heading in llm.last_prompt
    for heading in must_not_have:
        assert heading not in llm.last_prompt
    coach = kind in ("talk", "other")
    assert ("learning coach" in llm.last_system) is coach


# ----- saving the API key from the window -----
@pytest.fixture
def key_api(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIMER_HOME", str(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    checked = []
    api = Api(make_llm=lambda s, w: FakeLLM(), check_key=checked.append)
    return api, tmp_path, checked


def test_save_key_writes_env_and_reports_has_key(key_api):
    api, home, checked = key_api
    assert api.get_config()["has_key"] is False
    assert api.save_key("  test-key-example-1234567890-abc  ") == {"ok": True}
    assert checked == ["test-key-example-1234567890-abc"]
    assert "GEMINI_API_KEY=test-key-example-1234567890-abc" in (home / ".env").read_text()
    assert api.get_config()["has_key"] is True
    api.save_key("test-key-another-0987654321-xyz")  # replacing works and keeps one line
    assert (home / ".env").read_text().count("GEMINI_API_KEY=") == 1


@pytest.mark.parametrize("bad", ["", "short", "has space in the key 1234567890", "line1\nPRIMER_MODEL=evil_1234567890"])
def test_save_key_rejects_bad_input(key_api, bad):
    api, home, checked = key_api
    assert "error" in api.save_key(bad)
    assert not (home / ".env").exists() and checked == []


def test_save_key_does_not_store_a_rejected_key(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIMER_HOME", str(tmp_path))

    def reject(_key):
        raise PrimerError("Google did not accept this key.")

    api = Api(make_llm=lambda s, w: FakeLLM(), check_key=reject)
    assert "did not accept" in api.save_key("test-key-example-1234567890-abc")["error"]
    assert not (tmp_path / ".env").exists()


# ----- automatic model repair -----
from primer.errors import LLMError  # noqa: E402
from primer.llm import find_working_models, make_model_repair  # noqa: E402
from test_core import ScriptedGemini  # noqa: E402


def test_dead_models_are_repaired_once_and_retried():
    llm = ScriptedGemini({"old": [404], "new": ["fresh answer"]}, max_retries=0, on_models_dead=lambda: ["new"])
    assert llm.generate("hi") == "fresh answer"
    assert llm.tried == ["old", "new"]


def test_repair_that_finds_nothing_raises_the_original_error():
    calls = []
    llm = ScriptedGemini({"old": [404]}, max_retries=0, on_models_dead=lambda: calls.append(1) or [])
    with pytest.raises(LLMError) as err:
        llm.generate("hi")
    assert err.value.code == 404 and calls == [1]


def test_find_working_models_tests_each_candidate(monkeypatch):
    monkeypatch.setattr(
        "primer.llm.list_models",
        lambda key: ["gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-3.7-flash", "gemini-pro"],
    )
    outcome = {"gemini-2.5-flash": 404, "gemini-3.7-flash": 429, "gemini-3.5-flash": None, "gemini-3.5-flash-lite": None}

    def probe(name):
        if outcome.get(name) is not None:
            raise LLMError("x", code=outcome[name])

    found = find_working_models("key", "gemini-2.5-flash", probe=probe)
    assert found == ["gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3.7-flash"]


def test_make_model_repair_saves_the_choice(tmp_path, monkeypatch):
    from primer.config import Settings

    settings = Settings(api_key="k", model="gemini-2.5-flash", home=tmp_path)
    notes = []
    monkeypatch.setattr("primer.llm.find_working_models", lambda key, configured: ["gemini-3.5-flash", "gemini-3.5-flash-lite"])
    assert make_model_repair(settings, notes.append)() == ["gemini-3.5-flash", "gemini-3.5-flash-lite"]
    assert "PRIMER_MODEL=gemini-3.5-flash,gemini-3.5-flash-lite" in (tmp_path / ".env").read_text()
    assert notes


def test_tutorial_prompt_scales_with_lesson_length_and_never_sends_learner_back():
    segs = segment_transcript(make_snippets(35))
    course = Course("v", "T", "", [Lesson(1, "L", "g", 0, len(segs) - 1)], kind="tutorial")
    llm = KindLLM("tutorial")
    teacher.teach(llm, course, course.lessons[0], segs)
    minutes = teacher.lesson_minutes(segs, course.lessons[0])
    assert minutes > 8 and f"about {minutes} minutes" in llm.last_prompt
    assert f"at least {max(6, minutes // 2)} pages" in llm.last_prompt  # no concept list: falls back to the length rule
    assert "FOLLOW THE VIDEO" in llm.last_prompt and "Background (not from the video)" in llm.last_prompt
    assert "never tell the learner to go and watch the video" in llm.last_system
    assert "the code'" not in llm.last_prompt  # no code page without repository code


def test_tutorial_prompt_adds_code_pages_only_with_repository_code():
    segs = segment_transcript(make_snippets(5))
    course = Course("v", "T", "", [Lesson(1, "L", "g", 0, len(segs) - 1)], kind="tutorial")
    llm = KindLLM("tutorial")
    teacher.teach(llm, course, course.lessons[0], segs, files={"app/main.py": "print(1)"})
    assert "<Concept>: the code" in llm.last_prompt and "print(1)" in llm.last_prompt
