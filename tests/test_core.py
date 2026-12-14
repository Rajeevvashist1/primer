import json

import pytest

from primer import teacher, youtube
from primer.chunking import fmt_time, segment_transcript
from primer.config import load_settings, set_env_value
from primer.course import COURSE_SYSTEM, DIGEST_SYSTEM, Course, digest_segments, normalize_lessons
from primer import repo as repo_mod
from primer.errors import ConfigError, LLMError, RepoError, TranscriptError
from primer.llm import GeminiLLM, candidate_models, parse_json, rank_models
from primer.pipeline import Pipeline
from primer.youtube import Snippet, extract_video_id


class FakeLLM:
    """Answers each kind of request deterministically and counts calls."""

    def __init__(self):
        self.calls = 0

    def generate(self, prompt, *, system=None, json_output=False, temperature=0.4):
        self.calls += 1
        if system == DIGEST_SYSTEM:
            import re

            indexes = [int(i) for i in re.findall(r"### Segment (\d+)", prompt)]
            return json.dumps(
                [{"index": i, "topic": f"Topic {i}", "summary": f"About {i}", "key_terms": ["x"]} for i in indexes]
            )
        if system == COURSE_SYSTEM:
            return json.dumps(
                {
                    "summary": "A video.",
                    "lessons": [
                        {"title": "Basics", "goal": "Learn", "start_segment": 0, "end_segment": 1, "concepts": []},
                        {"title": "More", "goal": "Learn more", "start_segment": 2, "end_segment": 99, "concepts": []},
                    ],
                }
            )
        return "## The big idea\nHello"


def make_snippets(minutes=35):
    return [Snippet(text=f"sentence {i}", start=i * 10.0, duration=10.0) for i in range(minutes * 6)]


@pytest.mark.parametrize(
    "value",
    [
        "dQw4w9WgXcQ",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123&t=42s",
        "https://youtu.be/dQw4w9WgXcQ?si=abc",
        "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
        "youtube.com/shorts/dQw4w9WgXcQ",
        "https://www.youtube.com/embed/dQw4w9WgXcQ",
        "https://www.youtube.com/live/dQw4w9WgXcQ?feature=share",
    ],
)
def test_extract_video_id(value):
    assert extract_video_id(value) == "dQw4w9WgXcQ"


@pytest.mark.parametrize("value", ["", "hello", "https://example.com/watch?v=dQw4w9WgXcQ", "https://youtu.be/short"])
def test_extract_video_id_rejects_bad_input(value):
    with pytest.raises(TranscriptError):
        extract_video_id(value)


def test_fmt_time():
    assert fmt_time(75) == "1:15"
    assert fmt_time(3725) == "1:02:05"


def test_segmentation_covers_everything_with_markers():
    segs = segment_transcript(make_snippets(35))
    assert [s.index for s in segs] == list(range(len(segs)))
    assert len(segs) == 4  # 35 minutes at ~10 minutes per segment
    assert segs[0].start == 0 and segs[1].start >= 600
    assert "[0:00]" in segs[0].text and "[1:00]" in segs[0].text
    joined = " ".join(s.text for s in segs)
    assert "sentence 0 " in joined and "sentence 209" in joined


def test_segmentation_empty():
    assert segment_transcript([]) == []
    assert segment_transcript([Snippet("   ", 0, 1)]) == []


def test_parse_json_variants():
    assert parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json('Sure! Here it is: [1, 2]') == [1, 2]
    with pytest.raises(LLMError):
        parse_json("no json here")


def test_normalize_lessons_repairs_bad_ranges():
    digests = [{"index": i, "topic": f"T{i}"} for i in range(6)]
    raw = [
        {"title": "B", "start_segment": 3, "end_segment": 3},
        {"title": "A", "start_segment": 0, "end_segment": 2},
        {"title": "bad", "start_segment": "x"},
    ]
    lessons = normalize_lessons(raw, digests)
    # a lesson never spans more than two segments (about 20 minutes), so 3-segment lessons are split
    assert [(l.start_segment, l.end_segment) for l in lessons] == [(0, 1), (2, 2), (3, 4), (5, 5)]
    assert [l.id for l in lessons] == [1, 2, 3, 4]
    assert lessons[1].title == "A (part 2)"


def test_normalize_lessons_fallback():
    digests = [{"index": i, "topic": f"T{i}"} for i in range(9)]
    lessons = normalize_lessons("garbage", digests)
    assert lessons[0].start_segment == 0 and lessons[-1].end_segment == 8
    assert all(a.end_segment + 1 == b.start_segment for a, b in zip(lessons, lessons[1:]))


def test_digest_fills_missing_segments():
    class Lazy:
        def generate(self, *a, **k):
            return "[]"

    segs = segment_transcript(make_snippets(25))
    digests = digest_segments(Lazy(), segs)
    assert len(digests) == len(segs) and digests[0]["topic"] == "Part 1"


def test_settings_requires_key(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIMER_HOME", str(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ConfigError):
        load_settings()
    (tmp_path / ".env").write_text("GEMINI_API_KEY=abc\nPRIMER_MODEL=my-model\n")
    settings = load_settings()
    assert settings.api_key == "abc" and settings.model == "my-model"


def test_pipeline_end_to_end_and_caching(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIMER_HOME", str(tmp_path))
    monkeypatch.setenv("GEMINI_API_KEY", "abc")
    monkeypatch.setattr(youtube, "fetch_transcript", lambda vid: (make_snippets(35), "en"))
    monkeypatch.setattr(youtube, "fetch_title", lambda vid: "Demo video")
    settings = load_settings()
    llm = FakeLLM()
    pipe = Pipeline(settings, llm, log=lambda m: None)

    course, segments = pipe.prepare("https://youtu.be/dQw4w9WgXcQ")
    assert course.title == "Demo video"
    assert [(l.start_segment, l.end_segment) for l in course.lessons] == [(0, 1), (2, 3)]
    calls_after_prepare = llm.calls

    text = pipe.lesson(course, segments, course.lessons[0], "beginner")
    assert text.startswith("## The big idea")
    pipe.lesson(course, segments, course.lessons[0], "beginner")
    assert llm.calls == calls_after_prepare + 1  # second lesson read came from cache

    pipe2 = Pipeline(settings, llm, log=lambda m: None)
    course2, _ = pipe2.prepare("dQw4w9WgXcQ")
    assert llm.calls == calls_after_prepare + 1  # prepare is fully cached
    assert course2.to_dict() == course.to_dict()
    assert Course.from_dict(course.to_dict()) == course


def test_teacher_answer_uses_history(tmp_path):
    seen = {}

    class Spy:
        def generate(self, prompt, **kw):
            seen["prompt"] = prompt
            return "answer"

    from primer.course import Lesson

    segs = segment_transcript(make_snippets(12))
    course = Course("id", "T", "", [Lesson(1, "L", "g", 0, len(segs) - 1)])
    out = teacher.answer(Spy(), course, course.lessons[0], segs, "why?", [("q1", "a1")])
    assert out == "answer" and "q1" in seen["prompt"] and "why?" in seen["prompt"]


def test_candidate_models_order_and_filters():
    models = ["gemini-2.5-flash", "gemini-flash-latest", "gemini-2.5-flash-image", "gemini-2.5-pro",
              "gemini-3-flash-preview", "gemini-flash-lite-latest", "gemini-2.0-flash"]
    got = candidate_models(models, "gemini-2.5-flash")
    assert got[0] == "gemini-2.5-flash"
    assert got[1:3] == ["gemini-flash-latest", "gemini-flash-lite-latest"]
    assert "gemini-2.5-flash-image" not in got and "gemini-2.5-pro" not in got
    assert got[-1] == "gemini-3-flash-preview" and len(set(got)) == len(got)


def test_set_env_value_replaces_and_appends(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# note\nGEMINI_API_KEY=abc\nPRIMER_MODEL=old\n")
    set_env_value(env, "PRIMER_MODEL", "new")
    set_env_value(env, "OTHER", "1")
    assert env.read_text() == "# note\nGEMINI_API_KEY=abc\nPRIMER_MODEL=new\nOTHER=1\n"
    fresh = tmp_path / "x.env"
    set_env_value(fresh, "A", "b")
    assert fresh.read_text() == "A=b\n"


# ---------- model fallback ----------

class ScriptedGemini(GeminiLLM):
    """GeminiLLM whose network call is replaced by a script of outcomes per model."""

    def __init__(self, outcomes, **kw):
        super().__init__("test-key", list(outcomes), **kw)
        self.outcomes, self.tried = outcomes, []

    def _call_once(self, model, prompt, config):
        self.tried.append(model)
        result = self.outcomes[model].pop(0)
        if isinstance(result, int):
            raise LLMError("x", code=result)
        return result


def test_fallback_skips_missing_and_exhausted_models():
    llm = ScriptedGemini({"a": [404], "b": [429], "c": ["hello"]}, max_retries=0)
    assert llm.generate("hi") == "hello"
    assert llm.tried == ["a", "b", "c"]
    llm.outcomes["b"] = ["again"]
    assert llm.generate("hi") == "again"  # model "a" (404) is never tried again
    assert llm.tried[3:] == ["b"]


def test_fallback_retries_then_raises(monkeypatch):
    monkeypatch.setattr("primer.llm.time.sleep", lambda s: None)
    waits = []
    llm = ScriptedGemini({"a": [429, 429, 429]}, max_retries=2, on_wait=lambda s, c: waits.append(c))
    with pytest.raises(LLMError) as err:
        llm.generate("hi")
    assert err.value.code == 429 and len(waits) == 2


def test_fallback_does_not_hide_real_errors():
    llm = ScriptedGemini({"a": [403], "b": ["never"]}, max_retries=0)
    with pytest.raises(LLMError):
        llm.generate("hi")
    assert llm.tried == ["a"]


def test_rank_models():
    assert rank_models(["gemini-3.1-flash-lite", "gemini-3.5-flash", "gemini-3.7-flash", "gemini-4-flash-preview"]) == [
        "gemini-3.7-flash", "gemini-3.5-flash", "gemini-3.1-flash-lite", "gemini-4-flash-preview"]


# ---------- repository ingestion ----------

def make_zip(files):
    import io, zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            z.writestr("proj-main/" + name, data)
    return buf.getvalue()


@pytest.mark.parametrize("value,key", [
    ("https://github.com/owner/repo", "owner/repo"),
    ("https://github.com/owner/repo.git", "owner/repo"),
    ("github.com/owner/repo/", "owner/repo"),
    ("owner/repo", "owner/repo"),
    ("https://github.com/owner/repo/tree/dev/src/app", "owner/repo@dev:src/app"),
])
def test_parse_repo_url(value, key):
    assert repo_mod.parse_repo_url(value).key == key


@pytest.mark.parametrize("value", ["https://gitlab.com/a/b", "https://github.com/onlyowner", "nonsense"])
def test_parse_repo_url_rejects(value):
    with pytest.raises(RepoError):
        repo_mod.parse_repo_url(value)


def test_collect_files_filters_junk():
    nb = json.dumps({"cells": [{"cell_type": "markdown", "source": ["# Title"]},
                               {"cell_type": "code", "source": ["print(1)"]}]})
    zipped = make_zip({
        "README.md": "# Demo",
        "src/app.py": "print('hi')",
        "notebooks/a.ipynb": nb,
        "node_modules/x/index.js": "junk",
        ".git/config": "junk",
        "logo.png": b"\x89PNG\x00\x00",
        "package-lock.json": "{}",
        "big.py": "x" * 200_000,
        "data/rows.csv": "a,b",
        "bin.py": b"abc\x00def",
    })
    files = repo_mod.collect_files(zipped)
    assert list(files) == ["README.md", "notebooks/a.ipynb", "src/app.py"]
    assert "print(1)" in files["notebooks/a.ipynb"] and "# Title" in files["notebooks/a.ipynb"]
    assert list(repo_mod.collect_files(zipped, "src")) == ["src/app.py"]
    with pytest.raises(RepoError):
        repo_mod.collect_files(make_zip({"logo.png": b"x"}))
    with pytest.raises(RepoError):
        repo_mod.collect_files(b"not a zip")


def test_summarize_repo_validates_and_falls_back():
    files = {"README.md": "r", "a.py": "x", "b.py": "y"}

    class Good:
        def generate(self, *a, **k):
            return json.dumps({"overview": "O", "key_files": [
                {"path": "a.py", "role": "main"}, {"path": "ghost.py", "role": "fake"}, {"path": "a.py", "role": "dup"}]})

    out = repo_mod.summarize_repo(Good(), files)
    assert out == {"overview": "O", "key_files": [{"path": "a.py", "role": "main"}]}

    class Garbage:
        def generate(self, *a, **k):
            return "nope"

    out = repo_mod.summarize_repo(Garbage(), files)
    assert [k["path"] for k in out["key_files"]] == ["README.md", "a.py", "b.py"]

    class Down:
        def generate(self, *a, **k):
            raise LLMError("quota", code=429)

    with pytest.raises(LLMError):
        repo_mod.summarize_repo(Down(), files)


def test_normalize_lessons_keeps_only_known_files():
    digests = [{"index": i, "topic": f"T{i}"} for i in range(3)]
    raw = [{"title": "A", "start_segment": 0, "end_segment": 2, "files": ["a.py", "ghost.py", "a.py", "b.py"]}]
    lessons = normalize_lessons(raw, digests, ["a.py", "b.py"])
    assert lessons[0].files == ["a.py", "b.py"]


def test_code_context_budget():
    files = {f"f{i}.py": "x" * 9000 for i in range(10)}
    text = teacher.code_context(files, max_per_file=5000, max_total=12_000)
    assert text.count("### CODE:") == 2 and "[file truncated]" in text
    assert teacher.code_context(None) == ""


def test_pipeline_with_repo(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIMER_HOME", str(tmp_path))
    monkeypatch.setenv("GEMINI_API_KEY", "abc")
    monkeypatch.setattr(youtube, "fetch_transcript", lambda vid: (make_snippets(35), "en"))
    monkeypatch.setattr(youtube, "fetch_title", lambda vid: "Demo video")
    downloads = []
    monkeypatch.setattr(repo_mod, "download_zip", lambda ref: downloads.append(ref.key) or make_zip(
        {"README.md": "# Demo", "app/main.py": "print('hello from main')"}))

    class RepoLLM(FakeLLM):
        def generate(self, prompt, *, system=None, json_output=False, temperature=0.4):
            if system == repo_mod.REPO_SYSTEM:
                self.calls += 1
                return json.dumps({"overview": "Tiny app", "key_files": [{"path": "app/main.py", "role": "entry"}]})
            if system == COURSE_SYSTEM:
                self.calls += 1
                self.course_prompt = prompt
                return json.dumps({"summary": "S", "lessons": [
                    {"title": "Only", "goal": "g", "start_segment": 0, "end_segment": 3, "files": ["app/main.py"]}]})
            if system and "Primer" in system:
                self.teach_prompt = prompt
            return super().generate(prompt, system=system, json_output=json_output, temperature=temperature)

    settings = load_settings()
    llm = RepoLLM()
    pipe = Pipeline(settings, llm, log=lambda m: None)
    course, segments = pipe.prepare("dQw4w9WgXcQ", repo_url="https://github.com/o/r")
    assert course.repo == "o/r" and course.lessons[0].files == ["app/main.py"]
    assert "app/main.py: entry" in llm.course_prompt
    pipe.lesson(course, segments, course.lessons[0], "beginner")
    assert "hello from main" in llm.teach_prompt and "## The code behind it" in llm.teach_prompt

    # A later run WITHOUT --repo keeps the code lessons and downloads nothing.
    pipe2 = Pipeline(settings, llm, log=lambda m: None)
    before = llm.calls
    course2, _ = pipe2.prepare("dQw4w9WgXcQ")
    assert course2.repo == "o/r" and downloads == ["o/r"] and llm.calls == before
    assert pipe2.lesson_files(course2.lessons[0]) == {"app/main.py": "print('hello from main')"}


def test_collect_files_from_zip_path_and_local_folder(tmp_path):
    zipped = make_zip({"README.md": "# Demo", "app/main.py": "print(1)", "DATA/big.pdf": b"%PDF\x00" + b"0" * 5000})
    zip_path = tmp_path / "r.zip"
    zip_path.write_bytes(zipped)
    assert list(repo_mod.collect_files(zip_path)) == ["README.md", "app/main.py"]

    project = tmp_path / "my-project"
    (project / "app").mkdir(parents=True)
    (project / "node_modules").mkdir()
    (project / ".git").mkdir()
    (project / "README.md").write_text("# Demo")
    (project / "app" / "main.py").write_text("print(1)")
    (project / "node_modules" / "x.js").write_text("junk")
    (project / ".git" / "config").write_text("junk")
    (project / "logo.png").write_bytes(b"\x89PNG\x00")
    assert list(repo_mod.collect_local(str(project))) == ["README.md", "app/main.py"]
    assert repo_mod.is_local_folder(str(project)) and not repo_mod.is_local_folder("https://github.com/a/b")
    assert repo_mod.local_key(str(project)) == "local:my-project"


def test_pipeline_accepts_local_repo_folder(tmp_path, monkeypatch):
    home = tmp_path / "home"
    project = tmp_path / "code"
    project.mkdir()
    (project / "main.py").write_text("print('local code')")
    monkeypatch.setenv("PRIMER_HOME", str(home))
    monkeypatch.setenv("GEMINI_API_KEY", "abc")
    monkeypatch.setattr(youtube, "fetch_transcript", lambda vid: (make_snippets(15), "en"))
    monkeypatch.setattr(youtube, "fetch_title", lambda vid: "Demo")

    class L(FakeLLM):
        def generate(self, prompt, *, system=None, json_output=False, temperature=0.4):
            if system == repo_mod.REPO_SYSTEM:
                return json.dumps({"overview": "O", "key_files": [{"path": "main.py", "role": "r"}]})
            return super().generate(prompt, system=system, json_output=json_output, temperature=temperature)

    pipe = Pipeline(load_settings(), L(), log=lambda m: None)
    course, _ = pipe.prepare("dQw4w9WgXcQ", repo_url=str(project))
    assert course.repo == "local:code" and pipe.repo_files == {"main.py": "print('local code')"}
