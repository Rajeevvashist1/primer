"""YouTube helpers: URL parsing, title lookup and transcript download."""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Optional

from .errors import TranscriptError

_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
PREFERRED_LANGUAGES = ("en", "en-US", "en-GB", "en-IN")


@dataclass(frozen=True)
class Snippet:
    text: str
    start: float
    duration: float


def extract_video_id(url_or_id: str) -> str:
    value = url_or_id.strip()
    if _ID.match(value):
        return value
    parsed = urllib.parse.urlparse(value if "://" in value else "https://" + value)
    host = (parsed.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    parts = [p for p in parsed.path.split("/") if p]
    candidate = None
    if host == "youtu.be" and parts:
        candidate = parts[0]
    elif host in ("youtube.com", "music.youtube.com", "youtube-nocookie.com"):
        if parts and parts[0] == "watch":
            candidate = urllib.parse.parse_qs(parsed.query).get("v", [None])[0]
        elif len(parts) >= 2 and parts[0] in ("embed", "shorts", "live", "v"):
            candidate = parts[1]
    if candidate and _ID.match(candidate):
        return candidate
    raise TranscriptError(f"Could not find a YouTube video ID in: {url_or_id}")


def fetch_title(video_id: str) -> str:
    """Best-effort title via YouTube's public oEmbed endpoint."""
    url = "https://www.youtube.com/oembed?format=json&url=" + urllib.parse.quote(
        f"https://www.youtube.com/watch?v={video_id}", safe=""
    )
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return json.load(resp).get("title") or video_id
    except Exception:
        return video_id


def parse_json3(raw: str) -> list[Snippet]:
    """Parse YouTube's json3 caption format into snippets (empty list if the text is unusable)."""
    try:
        events = json.loads(raw).get("events", [])
    except (ValueError, AttributeError):
        return []
    snippets: list[Snippet] = []
    for event in events if isinstance(events, list) else []:
        if not isinstance(event, dict) or "tStartMs" not in event:
            continue
        text = "".join(str(seg.get("utf8", "")) for seg in event.get("segs") or [] if isinstance(seg, dict))
        text = " ".join(text.split())
        if text:
            snippets.append(
                Snippet(text=text, start=float(event["tStartMs"]) / 1000, duration=float(event.get("dDurationMs", 0)) / 1000)
            )
    return snippets


def pick_caption(info: dict) -> Optional[tuple[str, str]]:
    """Choose (json3 url, language) from yt-dlp's video info: English first, manual before automatic."""
    manual, auto = info.get("subtitles") or {}, info.get("automatic_captions") or {}

    def json3_url(tracks) -> Optional[str]:
        for track in tracks or []:
            if isinstance(track, dict) and track.get("ext") == "json3" and track.get("url"):
                return track["url"]
        return None

    for pool in (manual, auto):
        for lang in PREFERRED_LANGUAGES:
            if json3_url(pool.get(lang)):
                return json3_url(pool[lang]), lang
    for pool in (manual, auto):
        for lang, tracks in pool.items():
            if json3_url(tracks):
                return json3_url(tracks), lang
    return None


def _fetch_with_transcript_api(video_id: str) -> tuple[list[Snippet], str]:
    """First choice: the youtube-transcript-api library."""
    from youtube_transcript_api import (
        IpBlocked,
        NoTranscriptFound,
        RequestBlocked,
        TranscriptsDisabled,
        VideoUnavailable,
        YouTubeTranscriptApi,
        YouTubeTranscriptApiException,
    )

    api = YouTubeTranscriptApi()
    try:
        try:
            fetched = api.fetch(video_id, languages=PREFERRED_LANGUAGES)
        except NoTranscriptFound:
            # No English track: take the first available one, translated to English if possible.
            transcript = next(iter(api.list(video_id)))
            if transcript.is_translatable:
                transcript = transcript.translate("en")
            fetched = transcript.fetch()
    except TranscriptsDisabled as exc:
        raise TranscriptError("This video has captions turned off, so there is no transcript to learn from.") from exc
    except VideoUnavailable as exc:
        raise UnavailableVideo("This video is unavailable (private, removed or region-locked).") from exc
    except (RequestBlocked, IpBlocked) as exc:
        raise TranscriptError(BLOCKED_MESSAGE) from exc
    except (StopIteration, NoTranscriptFound) as exc:
        raise TranscriptError("No transcript is available for this video.") from exc
    except YouTubeTranscriptApiException as exc:
        raise TranscriptError(f"Could not download the transcript: {exc}") from exc
    except Exception as exc:  # network trouble and similar
        raise TranscriptError(f"Could not reach YouTube ({type(exc).__name__}). Check your internet connection.") from exc

    snippets = [Snippet(text=s.text, start=float(s.start), duration=float(s.duration)) for s in fetched]
    return snippets, getattr(fetched, "language_code", "en")


def _fetch_with_ytdlp(video_id: str) -> tuple[list[Snippet], str]:
    """Second choice: yt-dlp reads the caption track a different way, so it often works when the first fails."""
    try:
        import yt_dlp
    except ImportError as exc:
        raise TranscriptError("The backup transcript reader (yt-dlp) is not installed.") from exc
    options = {"skip_download": True, "quiet": True, "no_warnings": True, "noplaylist": True}
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
            picked = pick_caption(info or {})
            if picked is None:
                raise TranscriptError("No captions were found for this video.")
            url, language = picked
            raw = ydl.urlopen(url).read().decode("utf-8", errors="replace")
    except TranscriptError:
        raise
    except Exception as exc:  # yt-dlp raises many kinds of errors; all mean "this method failed"
        raise TranscriptError(f"The backup transcript reader failed: {str(exc)[:200]}") from exc
    snippets = parse_json3(raw)
    if not snippets:
        raise TranscriptError("The caption file was empty.")
    return snippets, language


BLOCKED_MESSAGE = (
    "YouTube is blocking transcript requests from this network right now. Wait an hour and try again, "
    "or switch networks (for example a mobile hotspot). Videos you opened before still work."
)


class UnavailableVideo(TranscriptError):
    """The video itself cannot be read, so trying another method is pointless."""


def fetch_transcript(video_id: str) -> tuple[list[Snippet], str]:
    """Return (snippets, language_code). Tries the main method, then a backup. Raises TranscriptError."""
    try:
        return _fetch_with_transcript_api(video_id)
    except UnavailableVideo:
        raise
    except TranscriptError as first:
        try:
            return _fetch_with_ytdlp(video_id)
        except TranscriptError:
            raise first from None


def diagnose(video_id: str) -> list[tuple[str, bool, str]]:
    """Try each method separately and report (method, worked, detail). Used by 'primer check-video'."""
    report = []
    for name, method in (("youtube-transcript-api", _fetch_with_transcript_api), ("yt-dlp", _fetch_with_ytdlp)):
        try:
            snippets, language = method(video_id)
            report.append((name, True, f"{len(snippets)} caption lines, language {language}"))
        except Exception as exc:
            report.append((name, False, str(exc)))
    return report
