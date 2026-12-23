"""The app's schema: the recipe (everything configurable), the clips and the project."""
from __future__ import annotations

import re
import time
import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Color = Field(pattern=r"^#[0-9a-fA-F]{6}$")


class Part(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_assignment=True)


class Weights(Part):
    """How much each signal counts. 1 = normal, 0 = ignored, 2 = double."""
    hook: float = Field(1.0, ge=0, le=2)
    flow: float = Field(1.0, ge=0, le=2)
    value: float = Field(1.0, ge=0, le=2)
    energy: float = Field(1.0, ge=0, le=2)
    audience: float = Field(1.0, ge=0, le=2)


Genre = Literal["auto", "talk", "tutorial", "comedy", "gaming", "sport", "story"]


class Find(Part):
    count_mode: Literal["auto", "fixed"] = "auto"
    count: int = Field(8, ge=1, le=50)
    min_len: float = Field(20, ge=3, le=600)
    max_len: float = Field(60, ge=5, le=900)
    genre: Genre = "auto"
    query: str = Field("", max_length=500)
    avoid: str = Field("", max_length=500)  # topics or words to avoid
    skip_start: float = Field(0, ge=0, le=1800)  # intro and outro, to skip on every video
    skip_end: float = Field(0, ge=0, le=1800)
    prefer: Literal["short", "auto", "long"] = "auto"  # which end of the length range to lean towards
    range_start: float = Field(0, ge=0)
    range_end: float = Field(0, ge=0)  # 0 = to the end
    min_score: int = Field(0, ge=0, le=99)
    spread: float = Field(0.5, ge=0, le=1)  # 0 = only the best, 1 = as varied as possible
    language: str = Field("auto", pattern=r"^(auto|[a-z]{2,3})$")
    use_llm: bool = True
    weights: Weights = Weights()

    @model_validator(mode="after")
    def _range(self):
        if self.max_len < self.min_len + 2:
            object.__setattr__(self, "max_len", self.min_len + 2)
        return self


class Frame(Part):
    aspect: Literal["9:16", "4:5", "1:1", "16:9"] = "9:16"
    layout: Literal["auto", "follow", "split", "stack", "fit", "center", "manual"] = "auto"
    empty: Literal["blur", "crop"] = "blur"  # what to do when there is no face in the frame
    focus_x: float = Field(0.5, ge=0, le=1)
    focus_y: float = Field(0.5, ge=0, le=1)
    zoom: float = Field(1.0, ge=1, le=3)
    punch: float = Field(0.0, ge=0, le=0.4)  # alternate zoom between sentences
    background: Literal["blur", "color"] = "blur"
    background_color: str = Field("#101418", pattern=r"^#[0-9a-fA-F]{6}$")
    cam_share: float = Field(0.36, ge=0.2, le=0.6)  # how much the camera takes in the gaming layout
    height: Literal[720, 1080] = 1080  # short side of the clip
    trim_bars: bool = True  # crop black bars that are part of the source
    fps: Literal[0, 24, 30, 60] = 0  # 0 = same as source (60 at most)


class Look(Part):
    """Color correction applies to the picture only, not to the text or the logo."""
    brightness: float = Field(0, ge=-.3, le=.3)
    contrast: float = Field(1, ge=.5, le=1.6)
    saturation: float = Field(1, ge=0, le=2)
    warmth: float = Field(0, ge=-1, le=1)
    sharpen: float = Field(0, ge=0, le=1)


class Captions(Part):
    enabled: bool = True
    animation: Literal["highlight", "box", "word", "reveal", "plain"] = "highlight"
    font: str = "Montserrat ExtraBold"
    size: float = Field(3.9, ge=1.5, le=10)  # letter size, % of the height of a 9:16 frame
    color: str = Field("#FFFFFF", pattern=r"^#[0-9a-fA-F]{6}$")
    accent: str = Field("#FFD23F", pattern=r"^#[0-9a-fA-F]{6}$")
    outline: str = Field("#000000", pattern=r"^#[0-9a-fA-F]{6}$")
    outline_width: float = Field(6, ge=0, le=20)
    shadow: float = Field(2, ge=0, le=12)
    y: float = Field(0.70, ge=0.05, le=0.95)
    max_words: int = Field(4, ge=1, le=12)
    lines: Literal[1, 2] = 2
    spacing: float = Field(0, ge=-3, le=12)  # px at 1080x1920
    uppercase: bool = True
    pop: bool = True
    keywords: bool = False  # permanently colors the important words
    punctuation: bool = False
    smart: bool = True  # when the screen is split in two, the text sits on the line between panels


class HookTitle(Part):
    enabled: bool = True
    seconds: float = Field(4.0, ge=0, le=600)  # 0 = whole clip
    uppercase: bool = False
    font: str = "Montserrat ExtraBold"
    size: float = Field(2.6, ge=1.2, le=7)
    color: str = Field("#111111", pattern=r"^#[0-9a-fA-F]{6}$")
    box: str = Field("#FFFFFF", pattern=r"^#[0-9a-fA-F]{6}$")
    y: float = Field(0.16, ge=0.03, le=0.95)


class Cuts(Part):
    remove_silence: bool = True
    max_pause: float = Field(0.6, ge=0.15, le=3)
    remove_fillers: bool = False
    breath: float = Field(0.12, ge=0.02, le=0.4)  # how much air to leave around words when cutting a pause
    speed: float = Field(1.0, ge=0.5, le=2)
    fade_out: float = Field(0, ge=0, le=2)  # fade out at the end, picture and sound


class Audio(Part):
    normalize: bool = True
    loudness: int = Field(-14, ge=-24, le=-9)  # LUFS
    clean: float = Field(0, ge=0, le=1)  # reduces background noise
    clarity: float = Field(0, ge=0, le=1)  # clearer, steadier voice
    music: str = ""  # id from the library
    music_volume: float = Field(0.15, ge=0, le=1)
    duck: bool = True
    censor: Literal["off", "mute", "beep"] = "off"


class Brand(Part):
    logo: str = ""
    logo_size: float = Field(0.16, ge=0.04, le=0.6)
    logo_pos: Literal["tl", "tr", "bl", "br"] = "tr"
    logo_opacity: float = Field(0.9, ge=0.1, le=1)
    handle: str = Field("", max_length=60)
    progress: bool = False
    progress_color: str = Field("#FFD23F", pattern=r"^#[0-9a-fA-F]{6}$")
    disclosure: str = Field("", max_length=60)  # e.g. "#ad", shown for the first 10 s


class Export(Part):
    codec: Literal["h264", "hevc", "av1"] = "h264"
    quality: Literal["small", "balanced", "high"] = "balanced"
    audio_kbps: Literal[128, 160, 192, 256] = 160
    name: str = Field("{nr}_{title}", max_length=80)  # file names: {nr} {title} {score} {source} {date}
    srt: bool = True  # in the ZIP archive
    txt: bool = True

    @field_validator("name")
    @classmethod
    def _old_names(cls, v: str) -> str:
        """Recipes saved before version 1.2 used Romanian placeholders."""
        old = {"titlu": "title", "scor": "score", "sursa": "source", "data": "date"}
        return re.sub(r"\{(\w+)\}", lambda m: "{" + old.get(m[1], m[1]) + "}", v)


class Recipe(Part):
    find: Find = Find()
    frame: Frame = Frame()
    look: Look = Look()
    captions: Captions = Captions()
    hook: HookTitle = HookTitle()
    cuts: Cuts = Cuts()
    audio: Audio = Audio()
    brand: Brand = Brand()
    export: Export = Export()
    auto_render: bool = True


class Word(BaseModel):
    s: float
    e: float
    t: str
    cut: bool = False  # cut from the clip (editing by text)


class Render(BaseModel):
    status: Literal["none", "queued", "running", "done", "error"] = "none"
    progress: float = 0
    error: str = ""
    file: str = ""
    size: int = 0
    duration: float = 0
    took: float = 0
    at: float = 0


class Clip(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    start: float
    end: float
    score: int = 0
    parts: dict[str, int] = {}
    reasons: list[str] = []
    title: str = ""
    description: str = ""
    hashtags: list[str] = []
    words: list[Word] = []
    refined: bool = False  # transcribed again with the good model
    manual: bool = False
    ai: bool = False
    overrides: dict[str, dict[str, Any]] = {}  # recipe sections, for this clip only
    dirty: bool = False  # changed since the last render
    rev: int = 0  # goes up when the app changes the text itself, so an open editor asks for it again
    render: Render = Render()

    @field_validator("end")
    @classmethod
    def _order(cls, v, info):
        if "start" in info.data and v <= info.data["start"]:
            raise ValueError("The end must come after the start.")
        return v

    def recipe(self, base: Recipe) -> Recipe:
        d = base.model_dump()
        for section, vals in self.overrides.items():
            if section in d and isinstance(d[section], dict):
                d[section].update(vals)
        return Recipe.model_validate(d)


class Source(BaseModel):
    kind: Literal["url", "file"]
    url: str = ""
    file: str = ""  # name of the file in the project folder
    preview: str = ""  # browser-playable copy, if the source is not
    title: str = ""
    channel: str = ""
    duration: float = 0
    width: int = 0
    height: int = 0
    fps: float = 0
    has_audio: bool = True
    hdr: bool = False
    box: list[float] = [0, 0, 1, 1]  # the actual picture, without the black bars of the source
    language: str = ""
    heatmap: bool = False
    transcript: Literal["", "captions", "whisper", "none"] = ""


class Project(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    created: float = Field(default_factory=time.time)
    status: Literal["queued", "running", "ready", "error", "cancelled"] = "queued"
    stage: str = "queued"
    progress: float = 0
    error: str = ""
    notes: list[str] = []  # useful warnings (e.g. the AI did not answer)
    source: Source
    recipe: Recipe = Recipe()
    clips: list[Clip] = []
    tries: int = 0  # how many times it was resumed on its own after a sudden stop
