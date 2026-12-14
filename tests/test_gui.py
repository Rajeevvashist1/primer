import json
import time

import pytest

from primer import youtube
from primer.diagram import convert_diagram, to_mermaid
from primer.gui import Api
from test_core import FakeLLM, make_snippets

LESSON = """## Why this matters
Intro.

## Diagram
```json
{"nodes": [{"id": "a", "label": "Docs"}, {"id": "b", "label": "Chunks"}], "edges": [{"from": "a", "to": "b", "label": "split"}]}
```

## Answers
1. yes
"""


class GuiLLM(FakeLLM):
    def generate(self, prompt, *, system=None, json_output=False, temperature=0.4):
        out = super().generate(prompt, system=system, json_output=json_output, temperature=temperature)
        if out.startswith("## The big idea"):
            return LESSON if "Teach this lesson" in prompt else "An answer."
        return out


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIMER_HOME", str(tmp_path))
    monkeypatch.setenv("GEMINI_API_KEY", "abc")
    monkeypatch.setattr(youtube, "fetch_transcript", lambda vid: (make_snippets(35), "en"))
    monkeypatch.setattr(youtube, "fetch_title", lambda vid: "Demo video")
    return Api(make_llm=lambda settings, on_wait: GuiLLM())


def wait_for_job(api):
    for _ in range(100):
        job = api.job()
        if job["state"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_to_mermaid_is_valid_and_sanitised():
    spec = {"nodes": [{"id": "a", "label": 'Raw "docs" [PDF]'}, {"id": "b", "label": "Chunks"}],
            "edges": [{"from": "a", "to": "b", "label": "split|now"}, {"from": "a", "to": "ghost"}]}
    text = to_mermaid(spec)
    assert text.startswith("flowchart LR") and 'n1["Raw docs PDF"]' in text
    assert 'n1 e1@-->|"split now"| n2' in text and "e1@{ step: 1 }" in text and "ghost" not in text
    assert to_mermaid({"nodes": [{"id": "a", "label": "x"}], "edges": []}) is None
    assert to_mermaid("junk") is None


def test_convert_diagram_variants():
    out = convert_diagram(LESSON)
    assert "```mermaid" in out and "## Answers" in out and '"nodes"' not in out
    dropped = convert_diagram(LESSON, as_mermaid=False)
    assert "Diagram" not in dropped and "## Answers" in dropped
    bad = convert_diagram("## Diagram\nnot json\n\n## Answers\nx")
    assert "Diagram" not in bad and "## Answers" in bad
    assert convert_diagram("## Only\ntext") == "## Only\ntext"


def test_api_full_flow(api):
    assert api.get_config()["has_key"] is True
    assert api.library() == {"courses": []}
    assert api.start("https://youtu.be/dQw4w9WgXcQ")["ok"]
    job = wait_for_job(api)
    assert job["state"] == "done" and job["video_id"] == "dQw4w9WgXcQ"

    course = api.course("dQw4w9WgXcQ")
    assert course["title"] == "Demo video" and len(course["lessons"]) == 2
    assert course["lessons"][0]["range"].startswith("0:00")

    lesson = api.lesson("dQw4w9WgXcQ", 1, "beginner")
    assert "```mermaid" in lesson["markdown"] and "## Answers" in lesson["markdown"]
    assert api.ask("dQw4w9WgXcQ", 1, " why? ", "beginner") == {"markdown": "An answer."}
    assert "error" in api.lesson("dQw4w9WgXcQ", 99)

    assert api.mark_done("dQw4w9WgXcQ", 1)["done"] == [1]
    assert api.course("dQw4w9WgXcQ")["lessons"][0]["done"] is True
    assert api.library()["courses"][0] == {"video_id": "dQw4w9WgXcQ", "title": "Demo video", "lessons": 2, "done": 1}


def test_api_resumes_from_cache_in_new_session(api, tmp_path):
    api.start("dQw4w9WgXcQ")
    wait_for_job(api)
    class NoCalls:
        def generate(self, *a, **k):
            raise AssertionError("no AI calls expected")

    fresh = Api(make_llm=lambda s, w: NoCalls())
    assert fresh.course("dQw4w9WgXcQ")["title"] == "Demo video"


def test_api_reports_errors_instead_of_raising(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIMER_HOME", str(tmp_path))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    api = Api(make_llm=lambda s, w: GuiLLM())
    assert api.get_config()["has_key"] is False
    assert "API key" in api.start("dQw4w9WgXcQ")["error"]
    monkeypatch.setenv("GEMINI_API_KEY", "abc")
    assert api.start("not a url")["ok"]
    assert wait_for_job(api)["state"] == "error"


def test_api_rebuild_and_delete_course(api, tmp_path):
    assert "error" in api.start("", "")  # nothing to learn from
    api.start("dQw4w9WgXcQ")
    wait_for_job(api)
    api.lesson("dQw4w9WgXcQ", 1, "beginner")
    again = api.rebuild_lesson("dQw4w9WgXcQ", 1, "beginner")
    assert "## Answers" in again["markdown"] and "error" not in again
    assert "error" in api.repo_map("dQw4w9WgXcQ")  # no repository attached
    api.mark_done("dQw4w9WgXcQ", 1)
    assert api.delete_course("dQw4w9WgXcQ") == {"ok": True}
    assert api.library() == {"courses": []}
    assert not (tmp_path / "data" / "videos" / "dQw4w9WgXcQ").exists()
    assert "error" in api.delete_course("dQw4w9WgXcQ") and "error" in api.delete_course("../x")
    assert (api.mark_done("dQw4w9WgXcQ", 2)["done"]) == [2]  # progress of the deleted course was cleared before
