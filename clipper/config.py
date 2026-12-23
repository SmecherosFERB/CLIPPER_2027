"""Căi pe disc și setările globale (chei API, calitatea transcrierii, viteză)."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

PKG = Path(__file__).parent
ASSETS = PKG / "assets"
FONTS = ASSETS / "fonts"
STATIC = PKG / "static"
DATA = Path(os.environ.get("CLIPPER_DATA", Path.cwd() / "data")).resolve()
PROJECTS = DATA / "projects"
LIBRARY = DATA / "library"  # muzică și logo-uri încărcate de utilizator
MODELS = Path(os.environ.get("CLIPPER_MODELS", DATA / "models")).resolve()
COOKIES = DATA / "cookies.txt"
for _d in (PROJECTS, LIBRARY, MODELS):
    _d.mkdir(parents=True, exist_ok=True)


def swap(tmp: Path, dst: Path) -> None:
    """Pune fișierul nou în locul celui vechi. Pe Windows, cât timp cineva îl citește, mai încercăm câteva secunde."""
    for k in range(25):
        try:
            tmp.replace(dst)
            return
        except PermissionError:
            if k == 24:
                raise
            time.sleep(.2)


class Settings(BaseModel):
    # AI opțional: fără el, selecția se face cu algoritmul local.
    llm_provider: Literal["none", "anthropic", "openai"] = "none"
    llm_model: str = ""
    llm_api_key: str = ""
    llm_base_url: str = ""
    speech_quality: Literal["fast", "balanced", "max"] = "balanced"
    device: Literal["auto", "cpu", "cuda"] = "auto"
    download_height: int = Field(1080, ge=360, le=2160)
    encoder: Literal["auto", "x264", "nvenc", "videotoolbox", "qsv"] = "auto"
    render_workers: int = Field(max(1, min(3, (os.cpu_count() or 4) // 2)), ge=1, le=8)
    vocabulary: str = Field("", max_length=600)  # nume proprii și termeni, ca transcrierea să îi scrie corect
    censor_words: str = Field("", max_length=600)  # pe lângă lista din aplicație
    cookies_browser: Literal["", "chrome", "firefox", "edge", "brave", "opera", "safari"] = ""


_FILE = DATA / "settings.json"
_lock = threading.Lock()


def load_settings() -> Settings:
    data = {}
    if _FILE.exists():
        try:
            data = json.loads(_FILE.read_text("utf-8"))
        except ValueError:
            data = {}
    s = Settings.model_validate({k: v for k, v in data.items() if k in Settings.model_fields})
    if s.llm_provider == "none" and not data.get("llm_provider") and os.environ.get("ANTHROPIC_API_KEY"):
        s.llm_provider = "anthropic"
    return s


def save_settings(s: Settings) -> None:
    with _lock:
        tmp = _FILE.with_suffix(".tmp")
        tmp.write_text(s.model_dump_json(indent=2), "utf-8")
        try:
            tmp.chmod(0o600)  # conține chei API
        except OSError:
            pass
        swap(tmp, _FILE)
