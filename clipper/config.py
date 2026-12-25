"""Paths on disk and global settings (API keys, transcription quality, speed)."""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from .safe import GB, memory, read_json, write_text

PKG = Path(__file__).parent
ASSETS = PKG / "assets"
FONTS = ASSETS / "fonts"
STATIC = PKG / "static"
DATA = Path(os.environ.get("CLIPPER_DATA", Path.cwd() / "data")).resolve()
PROJECTS = DATA / "projects"
LIBRARY = DATA / "library"  # music and logos uploaded by the user
MODELS = Path(os.environ.get("CLIPPER_MODELS", DATA / "models")).resolve()
COOKIES = DATA / "cookies.txt"
TMP = DATA / "tmp"  # uploads pass through here: same disk as the data, not /tmp, which can be small in Docker
for _d in (PROJECTS, LIBRARY, MODELS, TMP):
    _d.mkdir(parents=True, exist_ok=True)


def swap(tmp: Path, dst: Path) -> None:
    """Puts the new file in place of the old one. On Windows, while someone is reading it, keep trying for a few seconds."""
    for k in range(25):
        try:
            tmp.replace(dst)
            return
        except PermissionError:
            if k == 24:
                raise
            time.sleep(.2)


def _workers() -> int:
    """How many renders the machine can run at once: half the threads, but about 2 GB of memory for each."""
    m = memory()
    return max(1, min(3, (os.cpu_count() or 4) // 2, m[1] // (2 * GB) if m else 3))


class Settings(BaseModel):
    # AI is optional: without it the local algorithm does the selection.
    llm_provider: Literal["none", "anthropic", "openai"] = "none"
    llm_model: str = ""
    llm_api_key: str = ""
    llm_base_url: str = ""
    speech_quality: Literal["fast", "balanced", "max"] = "balanced"
    device: Literal["auto", "cpu", "cuda"] = "auto"
    download_height: int = Field(1080, ge=360, le=2160)
    whole_streams: bool = False  # download very long streams entirely in full quality, not only the chosen moments
    encoder: Literal["auto", "x264", "nvenc", "videotoolbox", "qsv"] = "auto"
    render_workers: int = Field(default_factory=_workers, ge=1, le=8)
    vocabulary: str = Field("", max_length=600)  # proper names and terms, so the transcription spells them correctly
    censor_words: str = Field("", max_length=600)  # on top of the built-in list
    out_folder: str = Field("", max_length=500)  # finished clips are copied here
    webhook: str = Field("", max_length=1000)  # a message goes here when clips are ready
    keep_days: int = Field(0, ge=0, le=3650)  # videos nobody touched for this long are deleted; 0 = never
    cookies_browser: Literal["", "chrome", "firefox", "edge", "brave", "opera", "safari"] = ""


_FILE = DATA / "settings.json"
_lock = threading.Lock()


def salvage(model, data: dict):
    """Reads what is valid and uses the default for the rest: a single bad setting does not stop the app."""
    data = {k: v for k, v in data.items() if k in model.model_fields}
    for _ in range(len(data) + 1):
        try:
            return model.model_validate(data)
        except ValidationError as e:
            bad = {x["loc"][0] for x in e.errors() if x["loc"]}
            logging.getLogger("clipper").warning("%s: values not allowed, using the defaults: %s", model.__name__, ", ".join(map(str, bad)))
            data = {k: v for k, v in data.items() if k not in bad} if bad else {}
    return model()


def mend(raw):
    """A recipe from another version or a damaged one: keeps everything still valid, the rest gets the default."""
    from .models import Recipe
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for name, f in Recipe.model_fields.items():
        v = raw.get(name)
        if isinstance(f.annotation, type) and issubclass(f.annotation, BaseModel):
            out[name] = salvage(f.annotation, v) if isinstance(v, dict) else f.annotation()
        elif v is not None:
            out[name] = v
    return salvage(Recipe, out)


def load_settings() -> Settings:
    data = read_json(_FILE, {})
    if not isinstance(data, dict):
        data = {}
    s = salvage(Settings, data)
    if s.llm_provider == "none" and not data.get("llm_provider") and os.environ.get("ANTHROPIC_API_KEY"):
        s.llm_provider = "anthropic"
    return s


def save_settings(s: Settings) -> None:
    with _lock:
        write_text(_FILE, s.model_dump_json(indent=2), private=True)  # contains API keys
