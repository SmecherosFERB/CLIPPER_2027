"""The app's schema: the recipe (everything configurable), the clips and the project."""
from __future__ import annotations

import re
import time
import uuid
from typing import Annotated, Any, Literal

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


Genre = Literal["auto", "talk", "tutorial", "comedy", "gaming", "sport", "story", "stream"]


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
    language: str = Field("en", pattern=r"^(detect|[a-z]{2,3})$")  # the spoken language; "detect" = found by listening
    use_llm: bool = True
    weights: Weights = Weights()

    @field_validator("language", mode="before")
    @classmethod
    def _language(cls, v):
        return "en" if v == "auto" else v  # the default before 1.4.1, not a choice

    @model_validator(mode="after")
    def _range(self):
        if self.max_len < self.min_len + 2:
            object.__setattr__(self, "max_len", self.min_len + 2)
        return self


Unit = Annotated[float, Field(ge=0, le=1)]


class Frame(Part):
    aspect: Literal["9:16", "4:5", "1:1", "16:9"] = "9:16"
    layout: Literal["auto", "follow", "split", "stack", "fit", "center", "manual"] = "auto"
    empty: Literal["blur", "crop"] = "blur"  # what to do when there is no face in the frame
    focus_x: float = Field(0.5, ge=0, le=1)
    focus_y: float = Field(0.5, ge=0, le=1)
    zoom: float = Field(1.0, ge=1, le=3)
    punch: float = Field(0.0, ge=0, le=0.4)  # alternate zoom between sentences
    punch_style: Literal["cut", "smooth"] = "cut"
    drift: float = Field(0.0, ge=0, le=0.3)  # slow push in, as if the camera moved closer
    background: Literal["blur", "color", "gradient", "image"] = "blur"
    background_color: str = Field("#101418", pattern=r"^#[0-9a-fA-F]{6}$")
    background_color2: str = Field("#3A2A6B", pattern=r"^#[0-9a-fA-F]{6}$")  # the other end of the gradient
    background_image: str = ""  # id from the library
    inset: float = Field(0, ge=0, le=0.15)  # "Whole picture" layout: margin at the sides, for a card look
    radius: float = Field(0, ge=0, le=0.1)  # rounded corners of the card
    divider: float = Field(0, ge=0, le=0.02)  # line between the two panels
    divider_color: str = Field("#FFFFFF", pattern=r"^#[0-9a-fA-F]{6}$")
    cam_share: float = Field(0.36, ge=0.2, le=0.6)  # how much the camera takes in the gaming layout
    cam_place: Literal["top", "bottom"] = "top"
    screen: Literal["fill", "whole"] = "fill"  # next to the camera: the part where something happens, or all of the screen
    cam_box: tuple[Unit, Unit, Unit, Unit] | None = None  # the camera's rectangle in the video (x, y, w, h), if marked by hand
    height: Literal[720, 1080] = 1080  # short side of the clip
    trim_bars: bool = True  # crop black bars that are part of the source
    fps: Literal[0, 24, 30, 60] = 0  # 0 = same as source (60 at most)

    @field_validator("cam_box")
    @classmethod
    def _box(cls, v):
        """Kept inside the frame; a click without a drag is no rectangle."""
        if v is None:
            return None
        x, y, w, h = v
        w, h = min(w, 1 - x), min(h, 1 - y)
        return (x, y, w, h) if w >= .03 and h >= .03 else None


class Look(Part):
    """Color correction applies to the picture only, not to the text or the logo."""
    brightness: float = Field(0, ge=-.3, le=.3)
    contrast: float = Field(1, ge=.5, le=1.6)
    saturation: float = Field(1, ge=0, le=2)
    warmth: float = Field(0, ge=-1, le=1)
    sharpen: float = Field(0, ge=0, le=1)
    auto: bool = False  # measures the footage and corrects exposure, contrast and white balance
    tint: float = Field(0, ge=-1, le=1)  # green .. magenta
    fade: float = Field(0, ge=0, le=1)  # lifted blacks, like film
    vignette: float = Field(0, ge=0, le=1)
    grain: float = Field(0, ge=0, le=1)
    lut: str = ""  # id of a .cube file from the library
    lut_strength: float = Field(1, ge=0, le=1)


class Captions(Part):
    enabled: bool = True
    animation: Literal["highlight", "box", "word", "reveal", "plain", "karaoke", "glow", "underline"] = "highlight"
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
    pop: bool = True  # motion: the entrance, and the active word grows
    entrance: Literal["pop", "fade", "rise", "drop", "blur"] = "pop"
    align: Literal["left", "center", "right"] = "center"
    angle: float = Field(0, ge=-12, le=12)  # degrees
    dim: float = Field(0, ge=0, le=0.9)  # how faded the words not being said are
    plate: bool = False  # panel behind the text
    plate_color: str = Field("#000000", pattern=r"^#[0-9a-fA-F]{6}$")
    plate_opacity: float = Field(0.55, ge=0.1, le=1)
    emoji: bool = False
    emoji_size: float = Field(1.8, ge=0.8, le=4)  # compared to the text
    emoji_pos: Literal["above", "below"] = "above"
    by_speaker: bool = False  # each person has their own text color
    color2: str = Field("#7FE7FF", pattern=r"^#[0-9a-fA-F]{6}$")
    color3: str = Field("#FFB3D1", pattern=r"^#[0-9a-fA-F]{6}$")
    keywords: bool = False  # permanently colors the important words
    punctuation: bool = False
    translate: str = Field("", max_length=5)  # language code; "" = as spoken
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
    smart: bool = True  # moves away from the asked height if it would cover a face or the subtitles
    style: Literal["box", "outline", "plain"] = "box"
    entrance: Literal["none", "pop", "fade", "slide"] = "pop"


class End(Part):
    """A call to action over the last seconds: "Follow for part 2"."""
    enabled: bool = False
    text: str = Field("Follow for more", max_length=120)
    seconds: float = Field(2.5, ge=0.5, le=15)
    font: str = "Montserrat ExtraBold"
    size: float = Field(3.0, ge=1.2, le=8)
    color: str = Field("#FFFFFF", pattern=r"^#[0-9a-fA-F]{6}$")
    box: str = Field("#E5484D", pattern=r"^#[0-9a-fA-F]{6}$")
    y: float = Field(0.5, ge=0.03, le=0.95)
    style: Literal["box", "outline", "plain"] = "box"
    entrance: Literal["none", "pop", "fade", "slide"] = "slide"


class Cuts(Part):
    remove_silence: bool = True
    max_pause: float = Field(0.6, ge=0.15, le=3)
    remove_fillers: bool = False
    breath: float = Field(0.12, ge=0.02, le=0.4)  # how much air to leave around words when cutting a pause
    speed: float = Field(1.0, ge=0.5, le=2)
    transition: Literal["none", "flash", "zoom", "shake", "blur", "dip"] = "none"  # effect where a new idea or shot starts
    transition_gap: float = Field(4, ge=1, le=30)  # at least this many seconds between two effects
    fade_in: float = Field(0, ge=0, le=2)
    fade_out: float = Field(0, ge=0, le=2)  # fade out at the end, picture and sound


class Audio(Part):
    normalize: bool = True
    loudness: int = Field(-14, ge=-24, le=-9)  # LUFS
    clean: float = Field(0, ge=0, le=1)  # reduces background noise
    cleaner: Literal["studio", "light"] = "studio"  # studio = neural model, also removes echo and hum
    clarity: float = Field(0, ge=0, le=1)  # clearer, steadier voice
    music: str = ""  # id from the library
    music_volume: float = Field(0.15, ge=0, le=1)
    music_start: float = Field(0, ge=0, le=600)  # skip the intro of the song
    duck: bool = True
    sfx: Literal["none", "whoosh", "pop", "click", "ding"] = "none"  # sound at every transition
    sfx_volume: float = Field(0.35, ge=0.05, le=1)
    censor: Literal["off", "mute", "beep"] = "off"


class Brand(Part):
    logo: str = ""
    logo_size: float = Field(0.16, ge=0.04, le=0.6)
    logo_pos: Literal["tl", "tr", "bl", "br", "free"] = "tr"
    logo_x: float = Field(0.5, ge=0, le=1)  # center of the logo, when the position is free
    logo_y: float = Field(0.5, ge=0, le=1)
    logo_opacity: float = Field(0.9, ge=0.1, le=1)
    intro: str = ""  # your own videos, from the library: before and after every clip
    outro: str = ""
    handle: str = Field("", max_length=60)
    handle_y: float = Field(0.925, ge=0.03, le=0.97)
    progress: bool = False
    progress_color: str = Field("#FFD23F", pattern=r"^#[0-9a-fA-F]{6}$")
    progress_pos: Literal["top", "bottom"] = "bottom"
    progress_height: float = Field(0.6, ge=0.2, le=3)  # % of the height
    wave: bool = False  # bars that move with the voice
    wave_color: str = Field("#FFFFFF", pattern=r"^#[0-9a-fA-F]{6}$")
    wave_y: float = Field(0.59, ge=0.05, le=0.95)
    wave_width: float = Field(0.6, ge=0.2, le=1)
    wave_height: float = Field(0.08, ge=0.02, le=0.4)
    disclosure: str = Field("", max_length=60)  # e.g. "#ad", shown for the first 10 s


class Export(Part):
    codec: Literal["h264", "hevc", "av1"] = "h264"
    quality: Literal["small", "balanced", "high"] = "balanced"
    audio_kbps: Literal[128, 160, 192, 256] = 160
    name: str = Field("{nr}_{title}", max_length=80)  # file names: {nr} {title} {score} {source} {date}
    footer: str = Field("", max_length=500)  # at the end of every description; may name the {channel}, the {video} and the {link}
    srt: bool = True  # in the ZIP archive
    txt: bool = True
    cover: bool = True  # the best frame with the title, as a picture
    also: list[Literal["9:16", "4:5", "1:1", "16:9"]] = Field([], max_length=3)  # the same clip in other formats too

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
    end: End = End()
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
    sp: int = -1  # who says it: 0 = the voice heard most, -1 = not known yet
    em: str = Field("", max_length=16)  # the emoji that illustrates it
    hi: bool = False  # you want it colored for as long as it is on the screen

    def __eq__(self, other) -> bool:
        """The same word, whether or not we found out who says it."""
        return isinstance(other, Word) and (self.s, self.e, self.t, self.cut) == (other.s, other.e, other.t, other.cut)

    __hash__ = None


class Render(BaseModel):
    status: Literal["none", "queued", "running", "done", "error"] = "none"
    progress: float = 0
    error: str = ""
    file: str = ""
    size: int = 0
    duration: float = 0
    took: float = 0
    at: float = 0
    cover: bool = False  # there is a cover picture
    also: list[str] = []  # the other formats rendered


class Insert(BaseModel):
    """A picture or a video from the library over a part of the clip."""
    asset: str = Field(pattern=r"^[a-f0-9]{10}$")
    s: float = Field(ge=0)  # seconds in the source, like the words
    e: float = Field(ge=0)
    style: Literal["full", "top", "card"] = "full"
    y: float = Field(.3, ge=0, le=1)  # card: its middle
    size: float = Field(.84, ge=.2, le=1)  # card: share of the width
    move: bool = True  # pictures come slowly closer
    skip: float = Field(0, ge=0, le=600)  # videos: where to start from


class Note(Part):
    """A line of your own over a part of the clip."""
    text: str = Field("", max_length=200)
    s: float = Field(ge=0)  # seconds in the source, like the words
    e: float = Field(ge=0)
    font: str = "Montserrat ExtraBold"
    size: float = Field(3.0, ge=1.2, le=8)
    color: str = Field("#111111", pattern=r"^#[0-9a-fA-F]{6}$")
    box: str = Field("#FFD23F", pattern=r"^#[0-9a-fA-F]{6}$")
    x: float = Field(.5, ge=0, le=1)  # its middle
    y: float = Field(.32, ge=.03, le=.95)
    style: Literal["box", "outline", "plain"] = "box"
    entrance: Literal["none", "pop", "fade", "slide"] = "pop"


class Scene(Part):
    """How a part of the clip is framed, when the automatic choice is not the one you want."""
    s: float = Field(ge=0)  # seconds in the source, like the words
    e: float = Field(ge=0)
    layout: Literal["left", "right", "split", "fit", "manual"] = "fit"  # left, right = follow that person
    x: float = Field(.5, ge=0, le=1)  # manual: the middle of what is seen
    y: float = Field(.5, ge=0, le=1)
    zoom: float = Field(1.0, ge=1, le=3)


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
    lines: dict[str, str] = {}  # translations corrected by hand: "language:original" -> text
    inserts: list[Insert] = []
    notes: list[Note] = []
    scenes: list[Scene] = []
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
    recording: bool = False  # came without a picture; we made one
    hdr: bool = False
    box: list[float] = [0, 0, 1, 1]  # the actual picture, without the black bars of the source
    language: str = ""
    light: bool = False  # the file is a small copy of a very long video; the clips come in full quality, as in parts.py
    shift: float = Field(0, exclude=True)  # where the file begins in the whole video (only for a part, never saved)
    heatmap: bool = False
    live: bool = False  # a recorded live stream
    crowd: Literal["", "clips", "chat"] = ""  # what is known from the viewers of a stream: the clips they made, or only what they wrote
    transcript: Literal["", "captions", "whisper", "none"] = ""


def fill(text: str, src: Source) -> str:
    """{channel}, {video} and {link} in a text; a line that names something unknown is left out: a file from the disk has no channel."""
    known = dict(channel=src.channel.strip(), video=src.title.strip(), link=src.url)
    rows = [t for t in text.split("\n") if all(known[k] for k in re.findall(r"\{(channel|video|link)\}", t))]
    return "\n".join(re.sub(r"\{(channel|video|link)\}", lambda m: known[m[1]], t) for t in rows)


def credited(r: Recipe, src: Source) -> Recipe:
    """The recipe with the texts on the video filled in."""
    if "{" not in r.brand.handle + r.end.text:
        return r
    return r.model_copy(update=dict(brand=r.brand.model_copy(update=dict(handle=fill(r.brand.handle, src))), end=r.end.model_copy(update=dict(text=fill(r.end.text, src)))))


def keep_detecting(data):
    """A video added before 1.4.1 may be in any language, so a new search in it still finds the language by listening."""
    r = data.get("recipe") if isinstance(data, dict) else None
    f = r.get("find") if isinstance(r, dict) else None
    if isinstance(f, dict) and f.get("language") == "auto":
        return data | {"recipe": r | {"find": f | {"language": "detect"}}}
    return data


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

    @model_validator(mode="before")
    @classmethod
    def _older(cls, data):
        return keep_detecting(data)
