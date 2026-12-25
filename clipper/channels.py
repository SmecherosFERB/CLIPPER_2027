"""Channels and playlists: choosing videos from one, and following it so that new videos are cut on their own."""
from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from urllib.parse import parse_qs, urlparse

from pydantic import BaseModel, Field

from . import download, jobs, store
from .config import DATA, mend, salvage
from .media import MediaError
from .models import Project, Recipe, Source
from .safe import explain, read_json, write_json

log = logging.getLogger("clipper")
_FILE = DATA / "follows.json"
_lock = threading.RLock()
_wake = threading.Event()
SEEN = 3000  # videos remembered for one channel


RANGES = {"24hr": "Top clips today", "7d": "Top clips this week", "30d": "Top clips this month", "all": "Top clips of all time"}


def shelves(where: str) -> list[dict]:
    """What else the same channel has, for an address made by `page`: streams and shorts next to videos, or the clips made by viewers."""
    if m := re.fullmatch(r"(https://www\.youtube\.com/(?!playlist).+)/(videos|streams|shorts)", where):
        return [dict(name=n, url=f"{m[1]}/{t}") for t, n in (("videos", "Videos"), ("streams", "Past streams"), ("shorts", "Shorts"))]
    if m := re.fullmatch(r"https://www\.twitch\.tv/([^/]+)/(?:videos|clips\?.*)", where):
        return [dict(name="Past streams", url=f"https://www.twitch.tv/{m[1]}/videos"), *(dict(name=n, url=f"https://www.twitch.tv/{m[1]}/clips?filter=clips&range={k}") for k, n in RANGES.items())]
    return []


def page(url: str) -> str:
    """The address that lists the videos, if the link leads to a channel or a playlist; empty for a single video."""
    u = urlparse(url)
    host = re.sub(r"^(www|m|music)\.", "", (u.hostname or "").lower())
    parts = [p for p in u.path.split("/") if p]
    first = parts[0] if parts else ""
    if host == "youtube.com":
        if first == "playlist" and (k := parse_qs(u.query).get("list")):
            return f"https://www.youtube.com/playlist?list={k[0]}"
        n = 1 if first.startswith("@") else 2 if first in ("channel", "c", "user") else 0
        if n and len(parts) >= n:
            tab = parts[n] if len(parts) > n and parts[n] in ("videos", "streams", "shorts") else "videos"
            return f"https://www.youtube.com/{'/'.join(parts[:n])}/{tab}"
    elif host == "twitch.tv":
        if (len(parts) == 2 and parts[1] == "clips") or (len(parts) == 1 and parse_qs(u.query).get("filter") == ["clips"]):
            when = (parse_qs(u.query).get("range") or [""])[0]
            return f"https://www.twitch.tv/{first}/clips?filter=clips&range={when if when in RANGES else '7d'}"
        if first not in ("", "videos", "directory", "clip", "collections") and (len(parts) == 1 or parts[1] in ("videos", "about", "schedule")):
            return f"https://www.twitch.tv/{first}/videos"
    elif host == "vimeo.com":
        if (first in ("channels", "showcase", "album") and len(parts) == 2) or (first.startswith("user") and len(parts) <= 2):
            return url
    elif first and u.scheme in ("http", "https") and (parts[-1].lower().endswith((".rss", ".xml")) or parts[-1].lower() in ("rss", "feed") or host.startswith(("feeds.", "feed.", "rss."))):
        return url  # a podcast
    elif host == "tiktok.com" and first.startswith("@") and len(parts) == 1:
        return url
    return ""


class Follow(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    url: str = ""
    title: str = ""
    created: float = Field(default_factory=time.time)
    recipe: Recipe = Recipe()
    every: int = Field(6, ge=1, le=168)  # hours between checks
    most: int = Field(2, ge=1, le=10)  # new videos taken at one check
    min_minutes: float = Field(3, ge=0, le=600)
    words: str = Field("", max_length=300)  # only titles with one of these; empty = all
    paused: bool = False
    seen: list[str] = []
    checked: float = 0
    error: str = ""
    made: int = 0  # videos taken so far


def _load() -> list[Follow]:
    items = read_json(_FILE, [])
    out = []
    for x in items if isinstance(items, list) else []:
        if isinstance(x, dict) and isinstance(x.get("url"), str) and isinstance(x.get("id"), str):
            f = salvage(Follow, {k: v for k, v in x.items() if k != "recipe"})
            f.id, f.url, f.recipe = x["id"], x["url"], mend(x.get("recipe"))
            out.append(f)
    return out


def _save(items: list[Follow]) -> None:
    write_json(_FILE, [f.model_dump() for f in items])


def every() -> list[Follow]:
    with _lock:
        return _load()


def get(fid: str) -> Follow:
    return next((f for f in every() if f.id == fid), None) or _missing(fid)


def _missing(fid: str):
    raise KeyError(fid)


def edit(fid: str, **v) -> Follow:
    with _lock:
        items = _load()
        k = next((i for i, f in enumerate(items) if f.id == fid), None)
        if k is None:
            raise KeyError(fid)
        items[k] = Follow.model_validate(items[k].model_dump() | v)
        _save(items)
        return items[k]


def remove(fid: str) -> None:
    with _lock:
        _save([f for f in _load() if f.id != fid])


def add(url: str, recipe: Recipe, **v) -> Follow:
    """From now on; what is already on the channel counts as seen."""
    where = page(download.check_url(url)) or url
    if any(f.url == where for f in every()):
        raise MediaError("You already follow this channel. See Settings, Channels.")
    got = download.listing(where, empty=bool(shelves(where)))
    f = Follow(url=where, title=got["title"], recipe=recipe, checked=time.time(), **v)
    f.seen = [x["id"] for x in _top(where, got["videos"], f.most) if not x["live"]][:SEEN]
    with _lock:
        _save([*_load(), f])
    return f


def _top(url: str, videos: list[dict], most: int) -> list[dict]:
    """Of the clips made by viewers, only those at the top: further down are hundreds that nobody watched, in another order every time.
    One that is left out is not forgotten, because it may still climb."""
    if "/clips?" not in url or not videos:
        return videos
    best = max(v.get("views", 0) for v in videos)
    return [v for v in videos if v.get("views", 0) >= best / 4][:max(10, 2 * most)]


def wanted(f: Follow, videos: list[dict]) -> tuple[list[dict], list[str]]:
    """(the videos to cut now, the ids that will not be looked at again). A stream that is still live is left for later."""
    seen, words = set(f.seen), [w.strip().casefold() for w in f.words.split(",") if w.strip()]
    take, done = [], []
    for v in videos:
        if v["id"] in seen or v["live"]:
            continue
        if (v["duration"] and v["duration"] < f.min_minutes * 60) or (words and not any(w in v["title"].casefold() for w in words)):
            done.append(v["id"])
        elif len(take) < f.most:
            take.append(v)
            done.append(v["id"])
    return take, done


_checking = threading.Lock()


def check(fid: str) -> int:
    """Looks for new videos and starts on them. Returns how many."""
    with _checking:  # the button and the timer at the same moment must not take a video twice
        f = get(fid)
        try:
            got = download.listing(f.url, empty="/clips?" in f.url)  # nobody made a clip today: not an error
        except MediaError as e:
            edit(fid, checked=time.time(), error=str(e))
            raise
        take, done = wanted(f, _top(f.url, got["videos"], f.most))
        have = {p.source.url for p in store.all_projects()}
        take = [v for v in take if v["url"] not in have]
        # written before starting: after a power cut a video may be missed, never cut twice
        edit(fid, checked=time.time(), error="", seen=[*done, *f.seen][:SEEN], made=f.made + len(take))
        for v in take:
            begin(v["url"], v["title"], f.recipe)
        if take:
            log.info("%s: %s new", f.title, len(take))
        return len(take)


def begin(url: str, title: str, recipe: Recipe) -> Project:
    p = Project(source=Source(kind="url", url=url, title=title or url), recipe=recipe)
    store.add(p)
    jobs.start(p.id)
    return p


def due(now: float) -> list[str]:
    """After an error, try again within the hour."""
    return [f.id for f in every() if not f.paused and now - f.checked >= (min(1, f.every) if f.error else f.every) * 3600]


def watch() -> None:
    """Runs in the background while the app is up."""
    _wake.clear()

    def loop():
        tidied = 0.0
        while not _wake.wait(60):
            if time.time() - tidied > 3600:
                tidied = time.time()
                try:
                    jobs.tidy(tidied)
                except Exception:
                    log.exception("deleting old videos")
            for fid in due(time.time()):
                if _wake.is_set():
                    return
                try:
                    check(fid)
                except (MediaError, KeyError):
                    pass  # noted next to the channel, or deleted meanwhile
                except Exception as e:
                    log.exception("checking a channel")
                    try:
                        edit(fid, checked=time.time(), error=explain(e))
                    except (KeyError, OSError):
                        pass
    threading.Thread(target=loop, daemon=True, name="channels").start()


def rest() -> None:
    _wake.set()
