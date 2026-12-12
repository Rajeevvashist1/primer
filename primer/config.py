"""Settings and file locations.

On Windows, .env (the API key) and data/ (saved courses) always live in %APPDATA%\\Primer, outside the
project folder, so updating or deleting the project never loses them and a key can never be committed.
On other systems they stay in the project folder. Override either with the PRIMER_HOME environment variable.
"""
from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from .errors import ConfigError

APP_NAME = "Primer"
DEFAULT_MODEL = "gemini-2.5-flash"


def source_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def app_home() -> Path:
    override = os.environ.get("PRIMER_HOME")
    if override:
        return Path(override)
    if getattr(sys, "frozen", False) or sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / APP_NAME
    return source_dir()


def migrate_legacy_files(home: Path, legacy: Path) -> None:
    """Copy (never move) an older .env and data/ from the project folder into the new home, once."""
    if home.resolve() == legacy.resolve():
        return
    if (legacy / ".env").is_file() and not (home / ".env").exists():
        shutil.copy2(legacy / ".env", home / ".env")
    if (legacy / "data").is_dir() and not (home / "data").exists():
        shutil.copytree(legacy / "data", home / "data")


@dataclass(frozen=True)
class Settings:
    api_key: str
    model: str
    home: Path

    @property
    def models(self) -> list[str]:
        """PRIMER_MODEL may hold several comma-separated names: the first is preferred, the rest are fallbacks."""
        return [m.strip() for m in self.model.split(",") if m.strip()]

    @property
    def env_path(self) -> Path:
        return self.home / ".env"

    @property
    def data_dir(self) -> Path:
        return self.home / "data"


def load_settings(require_key: bool = True) -> Settings:
    home = app_home()
    home.mkdir(parents=True, exist_ok=True)
    if not os.environ.get("PRIMER_HOME"):
        try:
            migrate_legacy_files(home, source_dir())
        except OSError:
            pass  # a failed copy must never stop the app from starting
    load_dotenv(home / ".env", override=True)
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    model = os.environ.get("PRIMER_MODEL", "").strip() or DEFAULT_MODEL
    if require_key and not key:
        raise ConfigError(
            "No API key found. Open Primer, click \"API key\" at the top, and paste your free key "
            "(get one at https://aistudio.google.com/apikey)."
        )
    return Settings(api_key=key, model=model, home=home)


def set_env_value(path: Path, key: str, value: str) -> None:
    """Set KEY=value in a .env file, replacing an existing line or appending one."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    out, done = [], False
    for line in lines:
        if line.strip().startswith(f"{key}="):
            out.append(f"{key}={value}")
            done = True
        else:
            out.append(line)
    if not done:
        out.append(f"{key}={value}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
