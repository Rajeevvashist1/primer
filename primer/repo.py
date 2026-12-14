"""GitHub repository ingestion: download the zip, keep useful text files, pick the key ones."""
from __future__ import annotations

import io
import json
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Union

from .errors import LLMError, RepoError
from .llm import LLM, parse_json

TEXT_EXT = {
    ".py", ".ipynb", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".rs", ".c", ".cc", ".cpp", ".h", ".hpp",
    ".cs", ".rb", ".php", ".kt", ".swift", ".sh", ".ps1", ".sql", ".html", ".css", ".md", ".txt", ".rst",
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".env.example",
}
SPECIAL_NAMES = {"dockerfile", "makefile", "requirements.txt", "procfile"}
SKIP_DIRS = {
    "node_modules", "dist", "build", "venv", "env", "__pycache__", "site-packages", "vendor", "target",
    "coverage", "assets", "static", "public", "images", "img", "fonts", "data", "datasets", "migrations",
}
SKIP_NAMES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "pipfile.lock", "uv.lock"}
MAX_ZIP_BYTES = 600_000_000
MAX_FILE_BYTES = 100_000
MAX_FILES = 400
MAX_TOTAL_CHARS = 3_000_000

REPO_SYSTEM = (
    "You are a senior engineer analysing a GitHub repository that accompanies a tutorial video, "
    "so that a teacher can explain it to a learner. Return JSON only."
)


@dataclass(frozen=True)
class RepoRef:
    owner: str
    repo: str
    branch: str = ""
    subdir: str = ""

    @property
    def key(self) -> str:
        text = f"{self.owner}/{self.repo}"
        if self.branch:
            text += f"@{self.branch}"
        if self.subdir:
            text += f":{self.subdir}"
        return text

    @property
    def folder(self) -> str:
        return folder_for_key(self.key)


def folder_for_key(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "__", key)


def parse_repo_url(value: str) -> RepoRef:
    text = value.strip()
    if re.fullmatch(r"[\w.-]+/[\w.-]+", text):
        owner, repo = text.split("/")
        return RepoRef(owner, repo.removesuffix(".git"))
    parsed = urllib.parse.urlparse(text if "://" in text else "https://" + text)
    host = (parsed.hostname or "").lower().removeprefix("www.")
    parts = [p for p in parsed.path.split("/") if p]
    if host != "github.com" or len(parts) < 2:
        raise RepoError(f"Not a GitHub repository link: {value}")
    branch = subdir = ""
    if len(parts) >= 4 and parts[2] == "tree":
        branch, subdir = parts[3], "/".join(parts[4:])
    return RepoRef(parts[0], parts[1].removesuffix(".git"), branch, subdir)


def download_zip(ref: RepoRef) -> Path:
    """Stream the repository archive to a temporary file (large repos are mostly images/PDFs)."""
    target = f"refs/heads/{urllib.parse.quote(ref.branch)}" if ref.branch else "HEAD"
    url = f"https://github.com/{ref.owner}/{ref.repo}/archive/{target}.zip"
    request = urllib.request.Request(url, headers={"User-Agent": "Primer"})
    handle, name = tempfile.mkstemp(suffix=".zip", prefix="primer_")
    path = Path(name)
    try:
        with os.fdopen(handle, "wb") as out, urllib.request.urlopen(request, timeout=90) as response:
            size = 0
            while chunk := response.read(1 << 20):
                size += len(chunk)
                if size > MAX_ZIP_BYTES:
                    raise RepoError(
                        "This repository is over 600 MB. Link a sub-folder instead (.../tree/main/folder) "
                        "or clone it and pass the local folder path."
                    )
                out.write(chunk)
    except urllib.error.HTTPError as exc:
        path.unlink(missing_ok=True)
        if exc.code == 404:
            raise RepoError(
                f"Repository or branch not found: {ref.key}. Private repositories are not supported yet "
                "(clone it and pass the local folder path)."
            ) from exc
        raise RepoError(f"GitHub returned an error ({exc.code}) for {ref.key}.") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        path.unlink(missing_ok=True)
        raise RepoError("Could not reach GitHub. Check your internet connection.") from exc
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def _notebook_to_text(raw: str) -> str:
    try:
        cells = json.loads(raw).get("cells", [])
    except (json.JSONDecodeError, AttributeError):
        return ""
    out = []
    for cell in cells:
        source = cell.get("source", "")
        source = "".join(source) if isinstance(source, list) else str(source)
        if cell.get("cell_type") == "markdown":
            out.append("# %% [markdown]\n" + "\n".join("# " + line for line in source.splitlines()))
        elif cell.get("cell_type") == "code":
            out.append("# %%\n" + source)
    return "\n\n".join(out)


def _suffix(name: str) -> str:
    lower = name.lower()
    return "." + lower.rsplit(".", 1)[-1] if "." in lower else ""


def _wanted(folders: list[str], name: str, size: int) -> bool:
    lower = name.lower()
    if any(f in SKIP_DIRS or f.startswith(".") for f in folders) or lower in SKIP_NAMES:
        return False
    if _suffix(name) not in TEXT_EXT and lower not in SPECIAL_NAMES and not lower.startswith("readme"):
        return False
    return size <= MAX_FILE_BYTES


def _read_text(name: str, raw: bytes) -> str:
    if b"\x00" in raw[:2000]:
        return ""
    text = raw.decode("utf-8", errors="ignore")
    return _notebook_to_text(text) if _suffix(name) == ".ipynb" else text


def _limit(found: list[tuple[str, str]]) -> dict[str, str]:
    found.sort(key=lambda item: (item[0].count("/"), item[0]))
    files: dict[str, str] = {}
    total = 0
    for rel, text in found[:MAX_FILES]:
        if total + len(text) > MAX_TOTAL_CHARS:
            break
        files[rel] = text
        total += len(text)
    if not files:
        raise RepoError("No readable source files were found in this repository.")
    return files


def collect_files(source: Union[bytes, str, Path], subdir: str = "") -> dict[str, str]:
    """Readable text files keyed by repo-relative path; junk, binaries and huge files are skipped."""
    subdir = subdir.strip("/")
    try:
        archive = zipfile.ZipFile(io.BytesIO(source) if isinstance(source, bytes) else source)
    except zipfile.BadZipFile as exc:
        raise RepoError("GitHub did not return a valid archive.") from exc
    found: list[tuple[str, str]] = []
    with archive:
        for info in archive.infolist():
            parts = info.filename.split("/")[1:]  # drop the "<repo>-<branch>/" root folder
            if info.is_dir() or not parts or not parts[-1]:
                continue
            rel = "/".join(parts)
            if subdir and not rel.startswith(subdir + "/"):
                continue
            if not _wanted(parts[:-1], parts[-1], info.file_size):
                continue
            text = _read_text(parts[-1], archive.read(info))
            if text.strip():
                found.append((rel, text))
    return _limit(found)


def is_local_folder(value: str) -> bool:
    return Path(value).expanduser().is_dir()


def local_key(value: str) -> str:
    return "local:" + Path(value).expanduser().resolve().name


def collect_local(folder: str) -> dict[str, str]:
    """Same filtering as collect_files, for a repository already cloned or downloaded on this PC."""
    root = Path(folder).expanduser().resolve()
    found: list[tuple[str, str]] = []
    for current, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        rel_dir = Path(current).relative_to(root)
        for name in names:
            path = Path(current) / name
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if not _wanted(list(rel_dir.parts), name, size):
                continue
            text = _read_text(name, path.read_bytes())
            if text.strip():
                found.append(((rel_dir / name).as_posix(), text))
    return _limit(found)


def summarize_repo(llm: LLM, files: Mapping[str, str], max_key: int = 25) -> dict:
    """One LLM call: overview of the project plus the files a learner must read, most important first."""
    readme = next((c for p, c in files.items() if p.lower().rsplit("/", 1)[-1].startswith("readme")), "")
    tree = "\n".join(f"{path} ({len(text)} chars)" for path, text in files.items())[:20_000]
    prompt = (
        f"README (excerpt):\n{readme[:6000] or '(none)'}\n\nFILES:\n{tree}\n\n"
        'Return JSON: {"overview": "<3-5 sentences: what the project does and how it is organised>", '
        f'"key_files": [{{"path": "<exact path from the list>", "role": "<one sentence>"}}]}} '
        f"with at most {max_key} files: the ones a learner must read to understand the project, most important first."
    )
    raw: object = {}
    try:
        raw = parse_json(llm.generate(prompt, system=REPO_SYSTEM, json_output=True, temperature=0.2))
    except LLMError as exc:
        if exc.code:  # a real API problem, not just unreadable JSON
            raise
    data = raw if isinstance(raw, dict) else {}
    key_files: list[dict] = []
    for item in data.get("key_files", []) if isinstance(data.get("key_files"), list) else []:
        path = str(item.get("path", "")) if isinstance(item, dict) else ""
        if path in files and all(k["path"] != path for k in key_files):
            key_files.append({"path": path, "role": str(item.get("role", "")).strip()[:200]})
    if not key_files:  # fallback: README plus the shallowest code files
        key_files = [{"path": p, "role": ""} for p in list(files)[:10]]
    return {"overview": str(data.get("overview", "")).strip(), "key_files": key_files[:max_key]}


# ----- understanding the code: kinds, symbols, and matching what the speaker mentions -----
CODE_EXT = {
    ".py", ".ipynb", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".rs", ".c", ".cc", ".cpp", ".h", ".hpp",
    ".cs", ".rb", ".php", ".kt", ".swift", ".sh", ".ps1", ".sql", ".html", ".css",
}
CONFIG_EXT = {".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".env.example"}
CONFIG_NAMES = {"dockerfile", "makefile", "requirements.txt", "procfile"}
DOC_EXT = {".md", ".txt", ".rst"}
GENERIC_STEMS = {"main", "app", "index", "utils", "util", "config", "test", "tests", "init", "setup", "readme", "models", "model"}
COMMON_SYMBOLS = {
    "init", "main", "self", "test", "data", "name", "path", "list", "dict", "type", "class", "value", "result",
    "return", "print", "run", "get", "set", "load", "save", "read", "write", "start", "stop", "build", "make",
    "create", "update", "delete", "item", "items", "index", "input", "output", "args", "kwargs", "config",
}
SPOKEN_EXT = "py|js|ts|tsx|jsx|java|go|rs|md|json|yaml|yml|sql|sh|html|css|txt|toml|ipynb|env"


def file_kind(path: str) -> str:
    """'code', 'config' or 'doc'. A documentation file is never taught as code."""
    name = path.rsplit("/", 1)[-1].lower()
    ext = _suffix(name)
    if ext in CODE_EXT:
        return "code"
    if ext in CONFIG_EXT or name in CONFIG_NAMES:
        return "config"
    return "doc"


_SYMBOL_PATTERNS = {
    "py": [r"^\s*(?:async\s+)?def\s+(\w+)", r"^\s*class\s+(\w+)"],
    "js": [
        r"\bfunction\s*\*?\s*(\w+)",
        r"\bclass\s+(\w+)",
        r"\b(?:const|let|var)\s+(\w+)\s*=\s*(?:async\s*)?(?:\(|function|\w+\s*=>)",
    ],
    "other": [r"\b(?:def|fn|func|function)\s+(\w+)", r"\bclass\s+(\w+)"],
}


def extract_symbols(path: str, text: str) -> list[str]:
    """Function and class names defined in a code file (empty for documents and configuration)."""
    if file_kind(path) != "code":
        return []
    ext = _suffix(path.rsplit("/", 1)[-1])
    family = "py" if ext in {".py", ".ipynb"} else "js" if ext in {".js", ".jsx", ".ts", ".tsx"} else "other"
    names: list[str] = []
    for pattern in _SYMBOL_PATTERNS[family]:
        for match in re.finditer(pattern, text, flags=re.MULTILINE):
            name = match.group(1)
            if len(name) >= 4 and name.lower() not in COMMON_SYMBOLS and name not in names and not name.startswith("__"):
                names.append(name)
    return names


def normalize_speech(text: str) -> str:
    """Make spoken file names comparable: 'ingest dot py' -> 'ingest.py', 'my underscore file' -> 'my_file'."""
    lowered = text.lower()
    lowered = re.sub(r"\b([\w-]+)\s+dot\s+(" + SPOKEN_EXT + r")\b", r"\1.\2", lowered)
    return re.sub(r"\s+underscore\s+", "_", lowered)


def _words(name: str) -> str:
    """'getUserData' / 'get_user_data' -> 'get user data'."""
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name).replace("_", " ")
    return " ".join(spaced.lower().split())


def match_mentions(files: Mapping[str, str], transcript: str, limit: int = 6) -> list[dict]:
    """Which repository files does the speaker talk about? Returns [{path, score, symbols}], best first.

    A file scores for its name being said (with extension), a distinctive stem being said, and for every
    function or class name of that file that the speaker says (as written or as spoken words).
    """
    text = normalize_speech(transcript)
    tokens = set(re.findall(r"[a-z0-9_.]+", text))
    results = []
    for path, content in files.items():
        kind = file_kind(path)
        if kind == "doc":
            continue
        base = path.rsplit("/", 1)[-1].lower()
        stem = base.rsplit(".", 1)[0]
        score = 0.0
        if base in tokens or f" {base} " in f" {text} ":
            score += 4
        if len(stem) >= 6 and stem not in GENERIC_STEMS and re.search(r"\b" + re.escape(stem) + r"\b", text):
            score += 2
        hit: list[str] = []
        for name in extract_symbols(path, content):
            lower = name.lower()
            phrase = _words(name)
            if lower in tokens:
                score += 2
                hit.append(name)
            elif " " in phrase and len(phrase) >= 8 and phrase in text:
                score += 1
                hit.append(name)
        if score >= 2:
            results.append({"path": path, "score": score, "symbols": hit[:12]})
    results.sort(key=lambda r: (-r["score"], r["path"]))
    return results[:limit]


def _block(lines: list[str], index: int, is_python: bool, max_lines: int = 70) -> tuple[int, int]:
    """Line range (start, end) of the definition that starts at lines[index]."""
    start = index
    while start > 0 and lines[start - 1].lstrip().startswith(("@", "#")) and index - start < 3:
        start -= 1
    if is_python:
        indent = len(lines[index]) - len(lines[index].lstrip())
        end = index + 1
        while end < len(lines) and end - index < max_lines:
            line = lines[end]
            if line.strip() and len(line) - len(line.lstrip()) <= indent:
                break
            end += 1
        return start, end
    depth, end, opened = 0, index, False
    while end < len(lines) and end - index < max_lines:
        depth += lines[end].count("{") - lines[end].count("}")
        opened = opened or "{" in lines[end]
        end += 1
        if opened and depth <= 0:
            break
    return start, end


def excerpt(path: str, text: str, symbols: Iterable[str] = (), max_chars: int = 9000) -> str:
    """A small file in full; a big file reduced to the functions the speaker mentions (else its beginning)."""
    if len(text) <= max_chars:
        return text
    lines = text.splitlines()
    is_python = _suffix(path.rsplit("/", 1)[-1]) in {".py", ".ipynb"}
    ranges: list[tuple[int, int]] = []
    for name in symbols:
        pattern = re.compile(r"\b(?:def|class|function|fn|func|const|let|var)\s+\*?\s*" + re.escape(name) + r"\b")
        for i, line in enumerate(lines):
            if pattern.search(line):
                ranges.append(_block(lines, i, is_python))
                break
    if not ranges:
        return text[:max_chars] + "\n... [file truncated]"
    ranges.sort()
    merged: list[list[int]] = []
    for start, end in ranges:
        if merged and start <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    parts, used = [], 0
    for start, end in merged:
        block = "\n".join(lines[start:end])
        if used and used + len(block) > max_chars:
            break
        parts.append(f"# --- lines {start + 1}-{end} of {path} ---\n{block}")
        used += len(block)
    return "\n...\n".join(parts)
