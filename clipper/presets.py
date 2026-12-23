"""Built-in recipes + the ones saved by the user."""
from __future__ import annotations

import json
import re
import uuid

from .config import DATA, mend
from .models import Recipe
from .safe import write_text

_FILE = DATA / "presets.json"

BUILTIN = [
    dict(id="viral", name="Viral vertical", recipe={}),
    dict(id="podcast", name="Podcast", recipe={
        "find": {"genre": "talk", "min_len": 30, "max_len": 75},
        "captions": {"animation": "box", "font": "Poppins ExtraBold", "size": 3.4, "accent": "#6C5CE7", "uppercase": False,
                     "outline_width": 4, "max_words": 5, "punctuation": True},
        "cuts": {"max_pause": 0.8}, "frame": {"punch": 0.08}}),
    dict(id="gaming", name="Gaming / stream", recipe={
        "find": {"genre": "gaming", "min_len": 15, "max_len": 45},
        "frame": {"layout": "auto", "empty": "crop"},
        "captions": {"font": "Bangers", "size": 4.8, "accent": "#3DF2A0", "animation": "highlight", "y": 0.62},
        "cuts": {"remove_silence": False}}),
    dict(id="oneword", name="One word at a time", recipe={
        "find": {"min_len": 15, "max_len": 40},
        "captions": {"animation": "word", "font": "Anton", "size": 6.6, "y": 0.6, "keywords": True, "accent": "#FF5A4E"},
        "cuts": {"max_pause": 0.35, "speed": 1.05, "remove_fillers": True}}),
    dict(id="energetic", name="High energy", recipe={
        "find": {"min_len": 15, "max_len": 40},
        "frame": {"punch": 0.18}, "look": {"auto": True, "contrast": 1.06, "saturation": 1.15, "sharpen": 0.2},
        "captions": {"animation": "highlight", "font": "Anton", "size": 5.2, "max_words": 3, "accent": "#FFD23F", "angle": -3, "emoji": True, "y": 0.64},
        "cuts": {"max_pause": 0.35, "transition": "zoom", "transition_gap": 5}, "audio": {"sfx": "whoosh", "sfx_volume": 0.25}}),
    dict(id="voices", name="Two voices", recipe={
        "find": {"genre": "talk", "min_len": 25, "max_len": 75},
        "frame": {"divider": 0.004}, "look": {"auto": True},
        "captions": {"animation": "underline", "size": 3.6, "accent": "#FFD23F", "by_speaker": True, "outline_width": 5, "max_words": 5},
        "audio": {"clean": 0.7}}),
    dict(id="card", name="Card", recipe={
        "frame": {"layout": "fit", "inset": 0.045, "radius": 0.035, "background": "gradient", "background_color": "#12303A", "background_color2": "#3A2A6B"},
        "captions": {"animation": "karaoke", "font": "Bricolage Grotesque ExtraBold", "size": 4, "uppercase": False, "max_words": 5, "accent": "#FFD23F",
                     "outline_width": 0, "y": 0.74, "entrance": "fade"},
        "hook": {"seconds": 0, "style": "plain", "color": "#FFFFFF", "size": 3.6, "y": 0.22, "entrance": "fade"}}),
    dict(id="film", name="Film", recipe={
        "find": {"genre": "story", "min_len": 30, "max_len": 90},
        "frame": {"drift": 0.08, "punch": 0}, "look": {"auto": True, "contrast": 1.04, "saturation": 0.9, "warmth": 0.25, "fade": 0.5, "grain": 0.35, "vignette": 0.3},
        "captions": {"animation": "plain", "font": "Playfair Display ExtraBold", "size": 3.6, "uppercase": False, "punctuation": True, "max_words": 6,
                     "outline_width": 1, "shadow": 3, "entrance": "fade", "color": "#FFF6E4"},
        "hook": {"enabled": False}, "cuts": {"max_pause": 0.9, "fade_in": 0.4, "fade_out": 0.6}}),
    dict(id="clean", name="Clean, no text", recipe={
        "captions": {"enabled": False}, "hook": {"enabled": False}, "cuts": {"remove_silence": False}}),
    dict(id="campaign", name="Paid campaign", recipe={
        "find": {"min_len": 20, "max_len": 45},
        "brand": {"disclosure": "#ad", "progress": True},
        "captions": {"animation": "highlight"}, "audio": {"censor": "beep"}}),
    dict(id="landscape", name="YouTube excerpt", recipe={
        "find": {"min_len": 90, "max_len": 300, "count": 4},
        "frame": {"aspect": "16:9", "layout": "center"}, "hook": {"enabled": False},
        "captions": {"size": 2.7, "y": 0.9, "animation": "plain", "uppercase": False, "max_words": 9, "punctuation": True,
                     "font": "Inter", "outline_width": 4}}),
]


def _user() -> list[dict]:
    try:
        items = json.loads(_FILE.read_text("utf-8"))
        return [u for u in items if isinstance(u, dict) and isinstance(u.get("name"), str) and u.get("id")]
    except (OSError, ValueError, TypeError):
        return []


def every() -> list[dict]:
    out = [dict(id=b["id"], name=b["name"], builtin=True, recipe=Recipe.model_validate(b["recipe"]).model_dump()) for b in BUILTIN]
    for u in _user():
        try:
            out.append(dict(id=u["id"], name=u["name"], builtin=False,
                            recipe=mend(u["recipe"]).model_dump()))
        except (ValueError, KeyError):
            continue
    return out


def save(name: str, recipe: Recipe) -> str:
    name = re.sub(r"\s+", " ", name).strip()[:50]
    if not name:
        raise ValueError("Give the recipe a name.")
    items = [u for u in _user() if u["name"].lower() != name.lower()]
    pid = uuid.uuid4().hex[:8]
    items.append(dict(id=pid, name=name, recipe=recipe.model_dump()))
    _write(items)
    return pid


def delete(pid: str) -> None:
    _write([u for u in _user() if u["id"] != pid])


def _write(items: list[dict]) -> None:
    write_text(_FILE, json.dumps(items, ensure_ascii=False, indent=1))
