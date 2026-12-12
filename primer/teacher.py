"""The teacher: explains a lesson from the matching transcript and answers follow-up questions."""
from __future__ import annotations

from typing import Mapping, Optional, Sequence

from .chunking import Segment, fmt_time
from .course import Course, Lesson
from .llm import LLM

LEVELS = {
    "beginner": "The learner is new to this subject. Assume no prior knowledge. Build up from first principles, "
    "prefer plain words and analogies over jargon, and never skip a step.",
    "intermediate": "The learner knows the basics. Skip elementary definitions, but explain how the parts connect "
    "and why each design choice was made.",
    "advanced": "The learner is experienced. Be concise and focus on trade-offs, pitfalls and implementation details.",
}

TEACH_VERSION = "v4"  # bump when the lesson format changes so cached lessons are regenerated

_BASE = (
    "You are Primer, a patient and rigorous tutor. Your job is to TEACH the concepts, not to summarise the video. "
    "Never narrate the video ('the speaker says', 'in this section the video covers'). Explain each idea directly, "
    "in your own words, as a great teacher would at a whiteboard. For every concept cover: the problem it solves, "
    "an everyday analogy, how it works in small steps, and one tiny concrete example. Use the video transcript as "
    "the source of truth for WHAT to teach, and mention timestamps only as pointers to rewatch, such as "
    "'Watch [12:30] for the live demo'. Write in clear, professional English and define every technical term the "
    "first time you use it. If the transcript is vague or skips a step, fill the gap briefly under the label "
    "'Added context'. Never claim the video says something it does not."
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


def system_prompt(level: str, kind: str = "tutorial") -> str:
    base = _BASE_TALK if kind in ("talk", "other") else _BASE
    return f"{base}\n{LEVELS[level]}"


_DIAGRAM = (
    "## Diagram\n(ONLY a JSON object, no other text, drawing the lesson's main flow as a picture: "
    '{"nodes": [{"id": "a", "label": "<2-4 words>"}], "edges": [{"from": "a", "to": "b", "label": "<1-3 words>"}]}. '
    "Use 3-8 nodes. List the edges in the order the process happens, because they are animated step by step.)\n"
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


def lesson_context(segments: Sequence[Segment], lesson: Lesson, max_chars: int = MAX_CONTEXT_CHARS) -> str:
    chosen = segments[lesson.start_segment : lesson.end_segment + 1]
    text = "\n\n".join(f"[Part {s.index} | {fmt_time(s.start)}-{fmt_time(s.end)}]\n{s.text}" for s in chosen)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n\n[Transcript truncated for length]"
    return text


def code_context(files: Optional[Mapping[str, str]], max_per_file: int = 12_000, max_total: int = 40_000) -> str:
    """Repository files for a lesson, each truncated, within an overall size budget."""
    blocks: list[str] = []
    total = 0
    for path, content in (files or {}).items():
        body = content if len(content) <= max_per_file else content[:max_per_file] + "\n... [file truncated]"
        block = f"### FILE: {path}\n```\n{body}\n```"
        if blocks and total + len(block) > max_total:
            break
        blocks.append(block)
        total += len(block)
    return "\n\n".join(blocks)


def teach(
    llm: LLM,
    course: Course,
    lesson: Lesson,
    segments: Sequence[Segment],
    level: str = "beginner",
    files: Optional[Mapping[str, str]] = None,
) -> str:
    code = code_context(files)
    code_section = (
        "## The code behind it\n(Walk through the repository code provided below in the order it is used. Explain what "
        "each important part does and why, in plain words, and connect it to the moment in the video where it is "
        "discussed. Quote only short snippets.)\n"
        if code
        else ""
    )
    code_block = f"\n\nREPOSITORY CODE FOR THIS LESSON\n{code}" if code else ""
    kind = course.kind if course.kind in ("tutorial", "study", "exam", "talk", "other") else "tutorial"
    if kind in _SECTIONS:
        sections = _SECTIONS[kind]
        if code:  # a talk or exam video can still come with code; keep it available
            sections += code_section
    else:
        sections = (
            "## Why this matters\n(3-4 sentences: the real-world problem this lesson solves, before any jargon.)\n"
            "## The core ideas\n(One short subsection per concept, each following: the problem it solves, an everyday "
            "analogy, how it works in small numbered steps, and one tiny concrete example. Include any commands or code "
            "from the video, explained line by line.)\n"
            f"{_DIAGRAM}"
            "## Common mistakes\n(2-3 mistakes beginners make here and how to avoid them.)\n"
            "## Where to watch\n(Timestamps in the video worth rewatching, each with a one-line reason.)\n"
            f"{code_section}"
            "## Key terms\n(Bullet list: term - plain definition.)\n"
            "## Check yourself\n(Three questions that test real understanding.)\n"
            "## Answers\n(Short answers to the three questions.)\n"
        )
    prompt = (
        f'Course: "{course.title}"\nLesson {lesson.id}: {lesson.title}\nGoal: {lesson.goal}\n'
        "\nTeach this lesson using the transcript below. Use exactly these Markdown sections, in this order:\n"
        f"{sections}\n"
        f"TRANSCRIPT\n{lesson_context(segments, lesson)}{code_block}"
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
    code_block = f"REPOSITORY CODE FOR THIS LESSON\n{code}\n\n" if code else ""
    prompt = (
        f'Course: "{course.title}"\nCurrent lesson {lesson.id}: {lesson.title}\n\n'
        f"TRANSCRIPT FOR THIS LESSON\n{lesson_context(segments, lesson)}\n\n"
        f"{code_block}{earlier}"
        f"The learner asks: {question}\n\n"
        "Answer clearly and directly, grounded in the transcript and code, with timestamps or file names where "
        "helpful. If they do not cover it, say so and give a short, labelled explanation from general knowledge."
    )
    return llm.generate(prompt, system=system_prompt(level, course.kind), temperature=0.4).strip()
