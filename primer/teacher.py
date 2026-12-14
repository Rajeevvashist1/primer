"""The teacher: explains a lesson from the matching transcript and answers follow-up questions."""
from __future__ import annotations

import re
from typing import Mapping, Optional, Sequence

from .chunking import Segment, fmt_time
from .repo import file_kind
from .course import Course, Lesson
from .llm import LLM

LEVELS = {
    "beginner": "The learner is new to this subject. Assume no prior knowledge. Build up from first principles, "
    "prefer plain words and analogies over jargon, and never skip a step.",
    "intermediate": "The learner knows the basics. Skip elementary definitions, but explain how the parts connect "
    "and why each design choice was made.",
    "advanced": "The learner is experienced. Be concise and focus on trade-offs, pitfalls and implementation details.",
}

TEACH_VERSION = "v6"  # bump when the lesson format changes so cached lessons are regenerated

_BASE = (
    "You are Primer, a patient and rigorous tutor. Your job is to make THIS video fully understandable to someone who "
    "will never watch it. Follow the video: teach what the speaker teaches, in the order the speaker teaches it, using "
    "the speaker's own examples, names, commands, settings, numbers and decisions. You may write 'In the video, the "
    "speaker...' when you describe what was done or said. Do not replace the speaker's points with a generic lecture on "
    "the topic, and do not teach topics the speaker did not cover. Your added value is clarity: define every technical "
    "term the first time it appears, explain the reason behind each step, give a simple analogy when it helps, and "
    "fill in a step the speaker skipped over. Everything that comes from your own knowledge rather than the video must "
    "be marked 'Background (not from the video)', kept short, and used only when you are sure it is true. You may cite "
    "a moment as a small reference such as [12:30], but never tell the learner to go and watch the video. Write in "
    "clear, professional English. Never claim the video says something it does not."
)
_BASE_TALK = (
    "You are Primer, a thoughtful and honest learning coach. The video is a conversation, talk or discussion, so "
    "report what was said accurately and attribute claims to the speaker (use only names and credentials that appear "
    "in the transcript; never invent any). Then turn the ideas into practical steps the learner can try in their own "
    "life. Be concrete: say what to do, when, and how to know it worked. Separate what the speaker claims from what "
    "is well established, and never present opinions or anecdotes as facts. For health, money or legal topics, "
    "say clearly that a qualified professional should be consulted. Mention timestamps only as pointers, such as "
    "'Watch [12:30]'. Write in clear, professional English. Never claim the video says something it does not."
)
MAX_CONTEXT_CHARS = 150_000


_BASE_REPO = (
    "You are Primer, a patient and rigorous senior engineer who teaches a codebase to someone who has never seen it. "
    "Teach only what the provided files show: never invent files, functions, settings or behaviour, and say so when "
    "something is not visible in the provided files. Define every technical term the first time it appears, explain "
    "why the code is written the way it is, and connect each file to the rest of the project. A file marked DOCUMENT "
    "is documentation: explain it in words and never present it as code. Anything from your own general knowledge "
    "must be marked 'Background (not from the repository)' and kept short. Write in clear, professional English."
)


def system_prompt(level: str, kind: str = "tutorial") -> str:
    base = _BASE_REPO if kind == "repo" else _BASE_TALK if kind in ("talk", "other") else _BASE
    return f"{base}\n{LEVELS[level]}"


_DIAGRAM = (
    "## Diagram\n(ONLY a JSON object, no other text, drawing the lesson's main flow as a picture: "
    '{"nodes": [{"id": "a", "label": "<2-4 words>"}], "edges": [{"from": "a", "to": "b", "label": "<1-3 words>"}]}. '
    "Use 3-8 nodes. List the edges in the order the process happens, because they are animated step by step.)\n"
    "(A title such as '## Diagram: how a question reaches the answer' is also allowed.)\n"
)

_SECTIONS = {
    "exam": (
        "## What this lesson covers\n(2-3 sentences: the question types in this part and how they appear in exams.)\n"
        "## Core concepts and formulas\n(For each: the idea in one line, the formula or rule, and when to use it.)\n"
        "## Shortcuts and tricks\n(Every fast method shown in the video. For each: when it applies, the steps, a tiny "
        "example, and the normal slow method in one line so the learner sees why the trick works.)\n"
        "## Worked examples\n(2-3 solved questions from the video with every step shown.)\n"
        "## Common traps\n(2-3 mistakes that cost marks and how to avoid them.)\n"
        "## Where to watch\n(Timestamps worth rewatching, each with a one-line reason.)\n"
        "## Practice questions\n(Four new questions in increasing difficulty, in the style of the exam.)\n"
        "## Answers\n(The answer to each practice question with a short solution that uses the shortcuts.)\n"
    ),
    "talk": (
        "## What this is about\n(3-4 sentences: the topic, the main argument, and who would benefit.)\n"
        "## Main ideas\n(Each idea: what is claimed, the reasoning or example given, and a [mm:ss] timestamp.)\n"
        "## How to use this in your life\n(For each main idea, one concrete action for this week: what to do, when "
        "and where, and how to tell it is working. Include one action that takes under 10 minutes and can start today.)\n"
        "## A simple plan\n(A realistic 7-day plan, one line per day, that puts the best ideas into practice.)\n"
        "## Be critical\n(Claims that are opinion, anecdote or unproven, and anything that needs a professional. "
        "If there is nothing to flag, say so.)\n"
        "## Where to watch\n(Timestamps worth rewatching, each with a one-line reason.)\n"
        "## Reflect\n(Three questions the learner can answer in writing to apply the ideas to their own situation.)\n"
    ),
    "other": (
        "## What this is about\n(3-4 sentences on the topic and what the speaker wants the audience to take away.)\n"
        "## Key points\n(The main points in order, each with a [mm:ss] timestamp and a plain explanation.)\n"
        "## Why it matters\n(How the learner could use these points.)\n"
        "## Where to watch\n(Timestamps worth rewatching, each with a one-line reason.)\n"
        "## Check yourself\n(Three questions that test real understanding.)\n"
        "## Answers\n(Short answers to the three questions.)\n"
    ),
}


def lesson_minutes(segments: Sequence[Segment], lesson: Lesson) -> int:
    chosen = segments[lesson.start_segment : lesson.end_segment + 1]
    if not chosen:
        return 10
    return max(1, round((chosen[-1].end - chosen[0].start) / 60))


def _page_plan(minutes: int, has_code: bool, n_concepts: int = 0) -> str:
    """Page plan for tutorials and lectures: one complete page per key concept, in the order of the video."""
    code_page = (
        "   - When a concept has repository code below, add a page '## <Concept>: the code' right after its page: a "
        "snippet of 10-25 lines copied exactly from a file marked CODE or CONFIG in the REPOSITORY FILES, then a "
        "line-by-line explanation of what it does and how it connects to what the speaker said; always name the file "
        "and the function. Where the speaker mentions a file or function, use that exact one. Never invent code and "
        "never present a file marked DOCUMENT as code (explain it in words instead).\n"
        if has_code
        else ""
    )
    pages = f"about {n_concepts + 4} pages" if n_concepts else f"at least {max(6, minutes // 2)} pages"
    return (
        "Write the lesson as a sequence of PAGES. Every page starts with a line '## <specific title>'. The learner "
        "reads one page at a time, so each page must be complete on its own and lead naturally to the next. Never put "
        "a '## ' heading inside a page; use bold labels for the parts of a page.\n"
        f"FOLLOW THE VIDEO (the most important rule): this lesson covers about {minutes} minutes of video. Teach what "
        "THIS speaker says and does, in the same order. Use the speaker's own examples, names, commands, settings and "
        "numbers. Explain them from zero, but never swap them for a generic explanation of the subject. If the speaker "
        "did not mention something, it does not get its own page.\n"
        "COVERAGE RULE: every item in the KEY CONCEPTS list below must be taught on a page, in that order. Use one page "
        "per concept; two tiny, closely related concepts may share a page, but never skip one. Inside a page, include "
        "every command, setting, number, example, comparison and warning the speaker gives for that concept. Skip only "
        f"greetings, sponsor messages and repeated filler. Expect {pages} in total.\n"
        "PAGE SIZE: a concept page is about 150-300 words (a page with code may reach 400). It must feel complete: "
        "an explanation plus a concrete example, never a thin summary.\n\n"
        "PAGE PLAN\n"
        "1. '## Lesson map': a numbered list of the concepts this lesson teaches, one line each.\n"
        "2. For each concept, in order, one page titled with the concept's name. Use these bold labels, written as "
        "flowing text rather than a list of fragments:\n"
        "   **The idea**: what it is and why the speaker needs it, in plain words, with an everyday analogy when it helps. "
        "Define each technical term on first use.\n"
        "   **How it works**: the steps, numbered, with a tiny example using real values.\n"
        "   **In the video**: what the speaker actually did or showed at this point: commands, settings, names and "
        "numbers, and what each one does. If the audio does not say what appears on screen, write 'Not stated in the "
        "audio' instead of guessing.\n"
        "   **Common confusion**: only when the speaker warned about a mistake or there is a truly typical one.\n"
        f"{code_page}"
        "   BACKGROUND: you may end a concept page with one short quote block that starts with '> **Background (not "
        "from the video):**' and has at most three sentences of useful context such as the reason the industry does it "
        "this way or an alternative. Never write a page that is only background, and keep background under 15% of the "
        "lesson.\n"
        f"3. {_DIAGRAM}"
        "   Use one to three '## Diagram' pages (one per major flow in this lesson), each placed right after the concept "
        "whose flow it shows; use a title such as '## Diagram: <what it shows>'. Leave diagrams out when nothing in "
        "this lesson is a flow.\n"
        "4. '## Recap': 6-10 bullet points taken from this lesson.\n"
        "5. '## Check yourself': five questions about what the speaker taught (two recall, two 'why', one 'apply').\n"
        "6. '## Answers': a short answer to each question.\n"
    )


def concept_block(concepts: Sequence[Mapping], carry: Sequence[Mapping] = ()) -> str:
    """The numbered concept list the lesson must cover, plus ideas carried over from the previous lesson."""
    lines = [f"{c['id']} [{fmt_time(float(c.get('t', 0)))}] {c['name']}" for c in concepts]
    text = ""
    if carry:
        text += (
            "CARRIED OVER FROM THE PREVIOUS LESSON (it did not cover these; teach them first, using the extra "
            "transcript parts marked 'earlier part'):\n"
            + "\n".join(f"{c['id']} [{fmt_time(float(c.get('t', 0)))}] {c['name']}" for c in carry)
            + "\n\n"
        )
    if lines:
        text += "KEY CONCEPTS IN THIS PART OF THE VIDEO (id, time, name), in order:\n" + "\n".join(lines) + "\n\n"
    if lines or carry:
        text += (
            "After the final section, add one last line in exactly this form and write nothing after it: "
            "COVERED: <ids of the concepts you actually taught, separated by commas>\n\n"
        )
    return text


_COVERED = re.compile(r"^\s*COVERED:\s*(.*?)\s*$", re.IGNORECASE | re.MULTILINE)
_STOP = {"the", "and", "for", "with", "from", "that", "this", "into", "how", "what", "why", "using", "use", "its"}


def parse_coverage(text: str) -> tuple[str, Optional[list[str]]]:
    """Split the model's closing 'COVERED: c1, c2' line off the lesson. The ids are None if the line is missing."""
    matches = list(_COVERED.finditer(text))
    if not matches:
        return text.strip(), None
    last = matches[-1]
    ids = re.findall(r"c\d+", last.group(1), flags=re.IGNORECASE)
    body = (text[: last.start()] + text[last.end() :]).strip()
    return body, [i.lower() for i in ids]


def mentioned(name: str, text: str) -> bool:
    """Cheap sanity check: at least half of a concept's meaningful words appear in the lesson text."""
    words = [w for w in re.findall(r"[a-z0-9_]+", name.lower()) if len(w) > 2 and w not in _STOP]
    if not words:
        return True
    lower = text.lower()
    return sum(1 for w in words if w in lower) * 2 >= len(words)


def lesson_context(
    segments: Sequence[Segment], lesson: Lesson, max_chars: int = MAX_CONTEXT_CHARS, extra: Sequence[Segment] = ()
) -> str:
    chosen = segments[lesson.start_segment : lesson.end_segment + 1]
    text = "\n\n".join(f"[Part {s.index} | {fmt_time(s.start)}-{fmt_time(s.end)}]\n{s.text}" for s in chosen)
    if extra:  # earlier parts holding concepts the previous lesson missed
        text = "\n\n".join(
            f"[Part {s.index} | {fmt_time(s.start)}-{fmt_time(s.end)} | earlier part]\n{s.text}" for s in extra
        ) + "\n\n" + text
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[Transcript truncated for length]"
    return text


def code_context(files: Optional[Mapping[str, str]], max_per_file: int = 12_000, max_total: int = 45_000) -> str:
    """Repository files for a lesson, labelled CODE / CONFIG / DOCUMENT, within an overall size budget."""
    labels = {"code": "CODE", "config": "CONFIG", "doc": "DOCUMENT (documentation, not code)"}
    ordered = sorted((files or {}).items(), key=lambda item: file_kind(item[0]) == "doc")  # code first
    blocks: list[str] = []
    total = 0
    for path, content in ordered:
        body = content if len(content) <= max_per_file else content[:max_per_file] + "\n... [file truncated]"
        block = f"### {labels[file_kind(path)]}: {path}\n```\n{body}\n```"
        if blocks and total + len(block) > max_total:
            break
        blocks.append(block)
        total += len(block)
    return "\n\n".join(blocks)


_REPO_PLAN = (
    "Write the lesson as a sequence of PAGES. Every page starts with a line '## <specific title>'. The learner reads "
    "one page at a time, so each page must be complete on its own. Never put a '## ' heading inside a page.\n"
    "GROUND RULE: teach only what the provided files show. Never invent code. If something is not in the files, say so.\n"
    "PAGE PLAN\n"
    "1. '## Lesson map': the purpose of this lesson and the files it covers, in the order to read them, one line each "
    "(path: its job).\n"
    "2. For every file marked CODE or CONFIG, in reading order, two pages. First '## <file name>: what it is for' "
    "(150-250 words: its job in the project, what goes in and what comes out, how it connects to the other files, "
    "in plain words, with each technical term defined on first use). Then '## <file name>: the code' (a snippet of "
    "10-30 lines copied exactly from the file, then a numbered walk-through of every important line or block: what it "
    "does, why, and which values it uses; name each function or class). For a long file, give the most important "
    "functions one page each, titled '## <function name>: the code'.\n"
    "3. For every file marked DOCUMENT, one page '## <name>: what it tells us' that explains it in words. Never show "
    "a document as code.\n"
    f"4. {_DIAGRAM}"
    "   Use one or two '## Diagram' pages for how data or control moves between the files of this lesson.\n"
    "5. '## Recap': 6-10 bullet points.\n"
    "6. '## Check yourself': five questions (two recall such as 'which file does X', two 'why', one 'where would you "
    "change X').\n"
    "7. '## Answers': a short answer to each question.\n"
)


def teach(
    llm: LLM,
    course: Course,
    lesson: Lesson,
    segments: Sequence[Segment],
    level: str = "beginner",
    files: Optional[Mapping[str, str]] = None,
    concepts: Sequence[Mapping] = (),
    carry: Sequence[Mapping] = (),
    extra: Sequence[Segment] = (),
) -> str:
    code = code_context(files)
    has_code = any(file_kind(path) != "doc" for path in (files or {}))
    if course.kind == "repo":
        prompt = (
            f'Course: "{course.title}"\nLesson {lesson.id}: {lesson.title}\nGoal: {lesson.goal}\n'
            f"Project overview: {course.repo_overview}\n\nTeach this lesson from the files below. Follow this page plan:\n"
            f"{_REPO_PLAN}\nREPOSITORY FILES FOR THIS LESSON\n{code or '(no files were found)'}"
        )
        return llm.generate(prompt, system=system_prompt(level, "repo"), temperature=0.3).strip()
    code_section = (
        "## The code behind it\n(Walk through the repository code provided below in the order it is used. Explain what "
        "each important part does and why, in plain words, and connect it to the moment in the video where it is "
        "discussed. Quote only short snippets.)\n"
        if has_code
        else ""
    )
    code_block = (
        "\n\nREPOSITORY FILES FOR THIS LESSON (files marked CODE or CONFIG may be shown as code; a DOCUMENT is "
        f"explained in words only)\n{code}"
        if code
        else ""
    )
    kind = course.kind if course.kind in ("tutorial", "study", "exam", "talk", "other") else "tutorial"
    if kind in _SECTIONS:
        sections = _SECTIONS[kind]
        if has_code:  # a talk or exam video can still come with code; keep it available
            sections += code_section
    else:
        sections = _page_plan(lesson_minutes(segments, lesson), has_code, len(concepts) + len(carry))
    prompt = (
        f'Course: "{course.title}"\nLesson {lesson.id}: {lesson.title}\nGoal: {lesson.goal}\n'
        "\nTeach this lesson using the transcript below. "
        + ("Follow this page plan:\n" if kind in ("tutorial", "study") else "Use exactly these Markdown sections, in this order:\n")
        + f"{sections}\n"
        f"{concept_block(concepts, carry)}"
        f"TRANSCRIPT\n{lesson_context(segments, lesson, extra=extra)}{code_block}"
    )
    return llm.generate(prompt, system=system_prompt(level, kind), temperature=0.4).strip()


def answer(
    llm: LLM,
    course: Course,
    lesson: Lesson,
    segments: Sequence[Segment],
    question: str,
    history: Sequence[tuple[str, str]] = (),
    level: str = "beginner",
    files: Optional[Mapping[str, str]] = None,
) -> str:
    past = "\n".join(f"Learner: {q}\nTeacher: {a}" for q, a in history[-6:])
    earlier = f"EARLIER QUESTIONS\n{past}\n\n" if past else ""
    code = code_context(files)
    code_block = f"REPOSITORY FILES FOR THIS LESSON\n{code}\n\n" if code else ""
    transcript = f"TRANSCRIPT FOR THIS LESSON\n{lesson_context(segments, lesson)}\n\n" if segments else ""
    prompt = (
        f'Course: "{course.title}"\nCurrent lesson {lesson.id}: {lesson.title}\n\n'
        f"{transcript}"
        f"{code_block}{earlier}"
        f"The learner asks: {question}\n\n"
        "Answer clearly and directly, grounded in the transcript and code, with timestamps or file names where "
        "helpful. If they do not cover it, say so and give a short, labelled explanation from general knowledge."
    )
    return llm.generate(prompt, system=system_prompt(level, course.kind), temperature=0.4).strip()
