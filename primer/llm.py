"""LLM access. The rest of the app only depends on the small `LLM` protocol."""
from __future__ import annotations

import json
import re
import time
from typing import Callable, Optional, Protocol

from .errors import LLMError

RETRY_CODES = {429, 500, 502, 503, 504}


class LLM(Protocol):
    def generate(
        self,
        prompt: str,
        *,
        system: Optional[str] = None,
        json_output: bool = False,
        temperature: float = 0.4,
    ) -> str: ...


def parse_json(text: str):
    """Parse JSON from a model reply, tolerating code fences and stray prose."""
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.IGNORECASE)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    for opener, closer in (("[", "]"), ("{", "}")):
        start, end = cleaned.find(opener), cleaned.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                continue
    raise LLMError("The model returned a reply that could not be read. Please try again.")


class GeminiLLM:
    """Gemini client. `models` is a name or an ordered list; later models are fallbacks when one is
    unavailable (404) or out of quota (429), so a single exhausted free-tier model does not stop the app."""

    def __init__(
        self,
        api_key: str,
        models,
        on_wait: Optional[Callable[[int, int], None]] = None,
        max_retries: int = 4,
        on_models_dead: Optional[Callable[[], list[str]]] = None,
    ) -> None:
        from google import genai

        self._client = genai.Client(api_key=api_key)
        self._models = [models] if isinstance(models, str) else list(models)
        if not self._models:
            raise LLMError("No model configured. Set PRIMER_MODEL in .env (run 'python -m primer doctor --fix').")
        self._dead: set[str] = set()
        self._on_wait = on_wait
        self._max_retries = max_retries
        self._on_models_dead = on_models_dead  # finds new working models when every configured one is gone
        self._repaired = False

    def generate(
        self,
        prompt: str,
        *,
        system: Optional[str] = None,
        json_output: bool = False,
        temperature: float = 0.4,
    ) -> str:
        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=system,
            temperature=temperature,
            response_mime_type="application/json" if json_output else None,
        )
        last: Optional[LLMError] = None
        for attempt in range(self._max_retries + 1):
            for model in self._models:
                if model in self._dead:
                    continue
                try:
                    return self._call_once(model, prompt, config)
                except LLMError as exc:
                    last = exc
                    if exc.code == 404:
                        self._dead.add(model)
                        continue
                    if exc.code in RETRY_CODES:
                        continue
                    raise
            if last is None or all(m in self._dead for m in self._models):
                if self._on_models_dead and not self._repaired:
                    self._repaired = True  # try the automatic repair only once per session
                    fresh = self._on_models_dead()
                    if fresh:
                        self._models, self._dead = list(fresh), set()
                        return self.generate(prompt, system=system, json_output=json_output, temperature=temperature)
                raise last or LLMError("No usable model. Run 'python -m primer doctor --fix'.")
            if attempt < self._max_retries:
                wait = min(2 ** (attempt + 1) * 2, 60)
                if self._on_wait:
                    self._on_wait(wait, last.code)
                time.sleep(wait)
        raise last or LLMError("The model is busy. Please try again in a few minutes.")

    def _call_once(self, model: str, prompt: str, config) -> str:
        from google.genai import errors

        try:
            response = self._client.models.generate_content(model=model, contents=prompt, config=config)
        except errors.APIError as exc:
            code = getattr(exc, "code", 0) or 0
            raise LLMError(_friendly(code, exc, model), code=code) from exc
        text = response.text
        if not text:
            raise LLMError("The model returned an empty reply (it may have been blocked). Please try again.")
        return text


def _friendly(code: int, exc: Exception, model: str) -> str:
    detail = " ".join(str(getattr(exc, "message", None) or exc).split())[:300]
    if code in (400, 403):
        return f"The API rejected the request ({code}). Check GEMINI_API_KEY in .env. Details: {detail}"
    if code == 404:
        return (
            f"Model '{model}' cannot be used with this key. Run 'python -m primer doctor --fix' "
            f"to find and select a working model. Details: {detail}"
        )
    if code == 429:
        return f"Rate limit or quota reached for '{model}'. Wait a few minutes (or until tomorrow) and try again. Details: {detail}"
    return f"The AI service returned an error ({code}): {detail}"


def _version(name: str) -> float:
    match = re.search(r"(\d+(?:\.\d+)?)", name)
    return float(match.group(1)) if match else 0.0


def rank_models(working: list[str]) -> list[str]:
    """Best first: stable before preview, full models before 'lite', newer before older."""
    return sorted(working, key=lambda m: ("preview" in m or "exp" in m, "lite" in m, -_version(m)))


def candidate_models(models: list[str], configured: str, limit: int = 10) -> list[str]:
    """Which models doctor should test, most promising first (configured model, then 'latest' aliases)."""
    skip = ("image", "tts", "live", "audio", "embedding", "native", "robotics", "computer-use")
    pool = [m for m in models if "flash" in m.lower() and not any(x in m.lower() for x in skip)]
    latest = [m for m in pool if "latest" in m]
    stable = sorted(
        (m for m in pool if m not in latest and "preview" not in m and "exp" not in m),
        key=_version,
        reverse=True,
    )
    rest = [m for m in pool if m not in latest and m not in stable]
    ordered: list[str] = []
    for name in [configured, *latest, *stable, *rest]:
        if name and name not in ordered:
            ordered.append(name)
    return ordered[:limit]


def _probe(api_key: str, name: str) -> None:
    GeminiLLM(api_key, [name], max_retries=0).generate("Reply with the single word: OK", temperature=0)


def find_working_models(
    api_key: str, configured: str = "", limit: int = 3, probe: Optional[Callable[[str], None]] = None
) -> list[str]:
    """Models this key can really use, best first. Google lists models that new keys are not allowed to call,
    so each candidate gets one tiny test request. A model that is only out of quota (429) still counts, last."""
    check = probe or (lambda name: _probe(api_key, name))
    working: list[str] = []
    limited: list[str] = []
    for name in candidate_models(list_models(api_key), configured):
        try:
            check(name)
            working.append(name)
        except LLMError as exc:
            if exc.code == 429:
                limited.append(name)
        if len(working) >= limit:
            break
    return (rank_models(working) + rank_models(limited))[:limit]


def make_model_repair(settings, note: Optional[Callable[[str], None]] = None) -> Callable[[], list[str]]:
    """Callback for GeminiLLM: find working models, remember them in the settings file, and return them."""
    from .config import set_env_value

    def repair() -> list[str]:
        if note:
            note("The saved AI model is no longer available. Finding one that works with your key...")
        try:
            models = find_working_models(settings.api_key, settings.models[0] if settings.models else "")
        except Exception:
            return []
        if models:
            set_env_value(settings.env_path, "PRIMER_MODEL", ",".join(models))
        return models

    return repair


def list_models(api_key: str) -> list[str]:
    """Names of models that can generate text, e.g. 'gemini-2.5-flash'."""
    from google import genai

    client = genai.Client(api_key=api_key)
    names = []
    for m in client.models.list():
        actions = m.supported_actions or []
        if "generateContent" in actions and m.name:
            names.append(m.name.removeprefix("models/"))
    return sorted(names)
