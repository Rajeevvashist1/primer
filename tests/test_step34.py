"""Steps 3 and 4: delete/rebuild, real code only, matching what the speaker mentions, repository-only courses, project map."""
import json

from primer import repo, teacher
from primer.config import Settings
from primer.course import Course, Lesson, normalize_repo_lessons, repo_course_id
from primer.diagram import convert_diagram
from primer.errors import TranscriptError
from primer.pipeline import Pipeline
from primer.chunking import segment_transcript
from primer.youtube import Snippet

FILES = {
    "README.md": "# Demo\nA RAG demo.",
    "docs/ARCHITECTURE.md": "# Architecture\n```mermaid\ngraph TD\n A-->B\n```",
    "src/ingest.py": "import os\n\ndef load_pdf_documents(path):\n    return path\n\ndef split_chunks(text):\n    return text.split()\n",
    "src/retriever.py": "class QdrantRetriever:\n    def search(self, q):\n        return []\n",
    "docker/Dockerfile": "FROM python:3.11",
    "config.yaml": "model: x",
}


class Recorder:
    def __init__(self, reply="## Lesson map\ntext"):
        self.prompts, self.systems, self.reply = [], [], reply

    def generate(self, prompt, *, system=None, json_output=False, temperature=0.4):
        self.prompts.append(prompt)
        self.systems.append(system)
        return self.reply


def snippets(minutes, text="sentence"):
    return [Snippet(text=f"{text} {i}", start=i * 10.0, duration=10.0) for i in range(minutes * 6)]


# ---------- step 4: code vs documents ----------
def test_file_kind_never_calls_a_document_code():
    assert repo.file_kind("docs/ARCHITECTURE.md") == "doc" and repo.file_kind("README.md") == "doc"
    assert repo.file_kind("src/a.py") == "code" and repo.file_kind("web/app.tsx") == "code"
    assert repo.file_kind("config.yaml") == "config" and repo.file_kind("docker/Dockerfile") == "config"


def test_code_context_labels_documents_and_puts_code_first():
    text = teacher.code_context({"README.md": "# hi", "a.py": "print(1)", "c.yaml": "k: v"})
    assert text.index("### CODE: a.py") < text.index("### DOCUMENT (documentation, not code): README.md")
    assert "### CONFIG: c.yaml" in text


def test_prompt_has_no_code_page_when_only_documents_are_available():
    segs = segment_transcript(snippets(8))
    course = Course("v", "T", "", [Lesson(1, "L", "g", 0, 0)], kind="tutorial")
    llm = Recorder()
    teacher.teach(llm, course, course.lessons[0], segs, files={"docs/ARCHITECTURE.md": "# A"})
    assert "<Concept>: the code" not in llm.prompts[0] and "DOCUMENT" in llm.prompts[0]
    teacher.teach(llm, course, course.lessons[0], segs, files={"a.py": "print(1)"})
    assert "<Concept>: the code" in llm.prompts[1]


# ---------- step 4: matching the transcript to files and functions ----------
def test_symbols_are_extracted_from_code_only():
    assert repo.extract_symbols("a.py", FILES["src/ingest.py"]) == ["load_pdf_documents", "split_chunks"]
    assert repo.extract_symbols("a.ts", "export async function fetchUserData() {}\nconst buildIndex = async () => {}") == ["fetchUserData", "buildIndex"]
    assert repo.extract_symbols("README.md", "def not_code():") == []


def test_spoken_file_names_and_functions_are_matched():
    said = "now open ingest dot py and look at the load pdf documents function, then the qdrant retriever class"
    hits = repo.match_mentions(FILES, said)
    paths = [h["path"] for h in hits]
    assert paths[0] == "src/ingest.py" and "src/retriever.py" in paths
    assert "README.md" not in paths and "docs/ARCHITECTURE.md" not in paths  # documents never match as code
    assert "load_pdf_documents" in hits[0]["symbols"]
    assert repo.match_mentions(FILES, "we talk about nothing in particular here") == []


def test_big_file_is_cut_down_to_the_mentioned_function():
    big = "\n".join(f"def helper_{i}(x):\n    return {i}\n" for i in range(2000)) + "\ndef target_function(x):\n    return 'needle'\n"
    out = repo.excerpt("big.py", big, ["target_function"], max_chars=800)
    assert "needle" in out and "helper_5(" not in out and "lines" in out.splitlines()[0]
    assert repo.excerpt("small.py", "x = 1", ["x"], max_chars=800) == "x = 1"


def make_pipeline(tmp_path, llm, files=FILES):
    settings = Settings(api_key="k", model="m", home=tmp_path)
    pipe = Pipeline(settings, llm, log=lambda *_: None)
    pipe.repo_files = dict(files)
    return pipe


def test_lesson_files_prefer_what_the_speaker_mentions(tmp_path):
    pipe = make_pipeline(tmp_path, Recorder())
    text = "open ingest dot py"
    segs = segment_transcript([Snippet(text=text, start=0.0, duration=5.0)])
    lesson = Lesson(1, "L", "g", 0, 0, [], ["config.yaml", "README.md", "docs/ARCHITECTURE.md"])
    files = pipe.lesson_files(lesson, segs)
    assert list(files)[0] == "src/ingest.py" and "config.yaml" in files
    assert sum(1 for p in files if repo.file_kind(p) == "doc") <= 2


# ---------- step 3: delete and rebuild ----------
def prepared(tmp_path, llm):
    settings = Settings(api_key="k", model="m", home=tmp_path)
    pipe = Pipeline(settings, llm, log=lambda *_: None)
    folder = settings.data_dir / "videos" / "abcdefghijk"
    folder.mkdir(parents=True)
    (folder / "transcript.json").write_text(json.dumps(
        {"video_id": "abcdefghijk", "title": "T", "language": "en", "snippets": [vars(s) for s in snippets(12)]}))
    (folder / "course.json").write_text(json.dumps(Course("abcdefghijk", "T", "s", [Lesson(1, "L", "g", 0, 1)], kind="talk").to_dict()))
    (folder / "digests.json").write_text(json.dumps([{"index": i, "topic": "t", "summary": "s", "key_terms": [], "concepts": []} for i in range(2)]))
    course, segs = pipe.prepare("abcdefghijk")
    return pipe, course, segs, folder


def test_rebuild_lesson_replaces_only_that_lesson(tmp_path):
    llm = Recorder(reply="## First\nversion one")
    pipe, course, segs, folder = prepared(tmp_path, llm)
    lesson = course.lessons[0]
    assert "version one" in pipe.lesson(course, segs, lesson)
    llm.reply = "## First\nversion two"
    assert "version one" in pipe.lesson(course, segs, lesson)  # still cached
    assert "version two" in pipe.rebuild_lesson(course, segs, lesson)
    assert "version two" in pipe.lesson(course, segs, lesson)


def test_delete_course_removes_the_folder_and_refuses_odd_names(tmp_path):
    pipe, course, segs, folder = prepared(tmp_path, Recorder())
    pipe.delete_course("abcdefghijk")
    assert not folder.exists()
    for bad in ("", "../x", "a/b", ".hidden"):
        try:
            pipe.delete_course(bad)
        except TranscriptError:
            continue
        raise AssertionError(f"{bad!r} should be refused")


# ---------- step 4: repository-only course ----------
class RepoLLM(Recorder):
    def generate(self, prompt, *, system=None, json_output=False, temperature=0.4):
        self.prompts.append(prompt)
        self.systems.append(system)
        if json_output and "Design a learning path" in prompt:
            return json.dumps({"summary": "A RAG demo.", "lessons": [
                {"title": "Reading documents", "goal": "g", "files": ["src/ingest.py", "ghost.py", "README.md"]},
                {"title": "Search", "goal": "g2", "files": ["src/retriever.py"]},
                {"title": "Nothing real", "goal": "g3", "files": ["ghost.py"]}]})
        return self.reply


def test_normalize_repo_lessons_drops_unknown_files_and_falls_back():
    raw = [{"title": "A", "files": ["src/ingest.py", "ghost.py"]}, {"title": "B", "files": ["ghost.py"]}]
    lessons = normalize_repo_lessons(raw, FILES, [])
    assert [l.files for l in lessons] == [["src/ingest.py"]]
    fallback = normalize_repo_lessons("garbage", FILES, [{"path": "README.md", "role": ""}, {"path": "src/ingest.py", "role": ""}])
    assert fallback and fallback[0].files[0] != "README.md"  # code before documents
    assert all(l.start_segment == 0 and l.end_segment == 0 for l in fallback)


def test_repo_only_course_end_to_end(tmp_path, monkeypatch):
    llm = RepoLLM()
    settings = Settings(api_key="k", model="m", home=tmp_path)
    pipe = Pipeline(settings, llm, log=lambda *_: None)
    monkeypatch.setattr(pipe, "_load_repo", lambda url, refresh: (setattr(pipe, "repo_files", dict(FILES)) or ("o/demo", {"overview": "Demo overview.", "key_files": [{"path": "src/ingest.py", "role": "reads pdfs"}]})))
    course, segments = pipe.prepare_repo("https://github.com/o/demo")
    assert course.kind == "repo" and segments == [] and course.video_id == repo_course_id("o/demo")
    assert [l.title for l in course.lessons] == ["Reading documents", "Search"]
    assert course.lessons[0].files == ["src/ingest.py", "README.md"]
    # lesson text is written from the files alone
    text = pipe.lesson(course, segments, course.lessons[0])
    prompt = llm.prompts[-1]
    assert "TRANSCRIPT" not in prompt and "### CODE: src/ingest.py" in prompt and "### DOCUMENT" in prompt
    assert "never present it as code" in llm.systems[-1] and text.startswith("## Lesson map")
    assert pipe.coverage(course, course.lessons[0]) is None  # no concept list for a repository course
    # a second call is cached, and the course reopens from disk without a download
    calls = len(llm.prompts)
    course2, _ = pipe.prepare_repo("https://github.com/o/demo")
    assert len(llm.prompts) == calls and course2.video_id == course.video_id
    folder = settings.data_dir / "repos" / repo.folder_for_key("o/demo")  # what the real _load_repo saves
    folder.mkdir(parents=True)
    (folder / "files.json").write_text(json.dumps(FILES))
    (folder / "summary.json").write_text(json.dumps({"overview": "Demo overview.", "key_files": []}))
    reopened = Pipeline(settings, llm, log=lambda *_: None)
    again, segs2 = reopened.open(course.video_id)
    assert again.kind == "repo" and segs2 == []


def test_repo_map_lists_files_roles_and_lessons(tmp_path):
    pipe = make_pipeline(tmp_path, Recorder())
    folder = pipe.settings.data_dir / "repos" / repo.folder_for_key("o/demo")
    folder.mkdir(parents=True)
    (folder / "files.json").write_text(json.dumps(FILES))
    (folder / "summary.json").write_text(json.dumps({"overview": "Demo.", "key_files": [{"path": "src/ingest.py", "role": "reads pdfs"}, {"path": "README.md", "role": "intro"}]}))
    course = Course("v", "T", "", [Lesson(1, "L", "g", 0, 0, [], ["src/ingest.py"])], repo="o/demo")
    data = pipe.repo_map(course, [])
    ingest = next(f for f in data["files"] if f["path"] == "src/ingest.py")
    assert ingest["role"] == "reads pdfs" and ingest["kind"] == "code" and ingest["lessons"] == [1]
    assert next(f for f in data["files"] if f["path"] == "README.md")["kind"] == "doc"


# ---------- animation groundwork: several diagrams per lesson ----------
SPEC = '{"nodes":[{"id":"a","label":"A"},{"id":"b","label":"B"}],"edges":[{"from":"a","to":"b","label":"go"}]}'


def test_every_diagram_page_is_converted_not_only_the_first():
    text = f"## Intro\nx\n## Diagram\n{SPEC}\n## Middle\ny\n## Diagram: second flow\n{SPEC}\n## Recap\nz"
    out = convert_diagram(text)
    assert out.count("```mermaid") == 2 and "## Diagram: second flow" in out and "## Recap" in out
    broken = convert_diagram("## Diagram\nnot json\n## Recap\nz")
    assert "## Diagram" not in broken and "## Recap" in broken
