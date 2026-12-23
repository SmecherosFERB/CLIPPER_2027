"""Căi pe disc și setările globale (chei API, calitatea transcrierii, viteză)."""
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
LIBRARY = DATA / "library"  # muzică și logo-uri încărcate de utilizator
MODELS = Path(os.environ.get("CLIPPER_MODELS", DATA / "models")).resolve()
COOKIES = DATA / "cookies.txt"
TMP = DATA / "tmp"  # încărcările trec pe aici: același disc cu datele, nu /tmp, care în Docker poate fi mic
for _d in (PROJECTS, LIBRARY, MODELS, TMP):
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


def _workers() -> int:
    """Câte randări deodată duce mașina: jumătate din fire, dar cam 2 GB de memorie pentru fiecare."""
    m = memory()
    return max(1, min(3, (os.cpu_count() or 4) // 2, m[1] // (2 * GB) if m else 3))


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
    render_workers: int = Field(default_factory=_workers, ge=1, le=8)
    vocabulary: str = Field("", max_length=600)  # nume proprii și termeni, ca transcrierea să îi scrie corect
    censor_words: str = Field("", max_length=600)  # pe lângă lista din aplicație
    cookies_browser: Literal["", "chrome", "firefox", "edge", "brave", "opera", "safari"] = ""


_FILE = DATA / "settings.json"
_lock = threading.Lock()


def salvage(model, data: dict):
    """Citește ce e valid și ia valoarea implicită pentru rest: o singură setare greșită nu oprește aplicația."""
    data = {k: v for k, v in data.items() if k in model.model_fields}
    for _ in range(len(data) + 1):
        try:
            return model.model_validate(data)
        except ValidationError as e:
            bad = {x["loc"][0] for x in e.errors() if x["loc"]}
            logging.getLogger("clipper").warning("%s: valori nepermise, folosesc cele implicite: %s", model.__name__, ", ".join(map(str, bad)))
            data = {k: v for k, v in data.items() if k not in bad} if bad else {}
    return model()


def mend(raw):
    """O rețetă din altă versiune sau stricată: păstrează tot ce mai e valid, restul ia valoarea implicită."""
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
        write_text(_FILE, s.model_dump_json(indent=2), private=True)  # conține chei API
