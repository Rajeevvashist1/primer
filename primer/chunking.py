"""Split a transcript into timestamped segments of roughly ten minutes."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .youtube import Snippet


@dataclass(frozen=True)
class Segment:
    index: int
    start: float
    end: float
    text: str  # contains [mm:ss] markers about once a minute


def fmt_time(seconds: float) -> str:
    total = int(seconds)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def segment_transcript(
    snippets: Iterable[Snippet],
    target_seconds: float = 600,
    max_chars: int = 9000,
    marker_every: float = 60,
) -> list[Segment]:
    segments: list[Segment] = []
    parts: list[str] = []
    seg_start: float | None = None
    last_marker: float | None = None
    chars = 0
    last_end = 0.0

    def flush() -> None:
        nonlocal parts, seg_start, last_marker, chars
        if parts and seg_start is not None:
            segments.append(Segment(len(segments), seg_start, last_end, " ".join(parts)))
        parts, seg_start, last_marker, chars = [], None, None, 0

    for sn in snippets:
        text = " ".join(sn.text.split())
        if not text:
            continue
        if seg_start is not None and (
            sn.start - seg_start >= target_seconds or chars + len(text) > max_chars
        ):
            flush()
        if seg_start is None:
            seg_start = sn.start
        if last_marker is None or sn.start - last_marker >= marker_every:
            parts.append(f"[{fmt_time(sn.start)}]")
            chars += 8
            last_marker = sn.start
        parts.append(text)
        chars += len(text) + 1
        last_end = sn.start + sn.duration
    flush()
    return segments
