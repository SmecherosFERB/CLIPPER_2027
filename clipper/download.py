"""Fetches the video + metadata + captions + the "most replayed" graph with yt-dlp."""
from __future__ import annotations

import importlib
import io
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

from . import crowd
from .config import COOKIES, load_settings
from .media import Cancelled, MediaError
from .safe import FULL, explain, need_disk, write_json

log = logging.getLogger("clipper")


def check_url(url: str) -> str:
    url = url.strip()
    if "://" not in url and re.match(r"^[\w-]+(\.[\w-]+)+/", url):
        url = "https://" + url
    try:
        u = urlparse(url)
        good = u.scheme in ("http", "https") and re.fullmatch(r"[^\s/]{1,253}", u.hostname or "") and (u.port or 1) and len(url) < 4000
    except ValueError:  # brackets or a port that make no sense
        good = False
    if not good or re.search(r"[\s\x00-\x1f]", url):
        raise MediaError(f"\"{url[:80]}\" is not a valid link.")
    return url


# -- keeping yt-dlp up to date ------------------------------------------------

_busy = threading.Lock()  # held while downloading or updating: the yt-dlp files do not change under us
_count = threading.Lock()  # guards the number below
_users = 0  # downloads and listings running now; the first one takes _busy, the last one gives it back
_stale = False  # a newer version than the loaded one is on disk
_tried = 0.0  # last attempt: without access to PyPI we do not wait on every video
_MARK = Path(sys.prefix) / ".yt-dlp"  # next to the packages, not in the data: a new Docker image starts with its own version


@contextmanager
def _using(stopped):
    """yt-dlp stays as it is on disk while this block runs. Several can run at once."""
    global _users
    while True:
        with _count:
            if _users or _busy.acquire(blocking=False):
                _users += 1
                break
        if stopped():
            raise Cancelled()
        time.sleep(.3)
    try:
        yield
    finally:
        with _count:
            _users -= 1
            if not _users:
                _busy.release()


def _update_alone() -> bool:
    """Updates from inside a download, unless something else is using yt-dlp right now. Whoever comes meanwhile waits."""
    with _count:
        return _users == 1 and _update()


def can_update() -> bool:
    """Only in our own environment (Docker, start.sh, start.bat), not in the system Python."""
    return bool(os.environ.get("CLIPPER_AUTO_UPDATE")) and sys.prefix != sys.base_prefix


def _age() -> float:
    try:
        return time.time() - _MARK.stat().st_mtime
    except OSError:
        return 1e9


def version() -> str:
    """The version that is actually downloading now."""
    try:
        return _ytdlp().version.__version__
    except Exception:
        return "missing"


def _installed() -> str:
    """The version on disk, checked in a separate process. Empty = does not start."""
    try:
        r = subprocess.run([sys.executable, "-c", "import yt_dlp; print(yt_dlp.version.__version__)"], capture_output=True, text=True, timeout=60)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _pip(*args: str) -> bool:
    try:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check", "--no-input", *args],
                           timeout=240, capture_output=True, text=True)
        if r.returncode:
            log.warning("yt-dlp was not updated: %s", r.stderr.strip()[-300:])
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("yt-dlp was not updated: %s", e)
        return False


def _update() -> bool:
    """Latest yt-dlp. True if anything changed. Called with _busy held."""
    global _stale, _tried
    _tried = time.time()
    before = _installed()
    ok = _pip("-U", "yt-dlp[default]")
    now = _installed()
    if not now:  # update interrupted halfway: rebuild the package
        _pip("--force-reinstall", "yt-dlp[default]" if ok or not before else f"yt-dlp[default]=={before}")
        now = _installed()
    if ok:
        try:
            _MARK.touch()
        except OSError:
            pass
    if now and now != before:
        log.info("yt-dlp updated: %s -> %s", before or "broken", now)
        _stale = True
        return True
    return False


def keep_fresh() -> None:
    """Runs in the background while the app is up: video sites change often, and servers go months without a restart."""
    if not can_update():
        return

    def loop():
        while True:
            if _age() > 86400 and _busy.acquire(blocking=False):
                try:
                    _update()
                except Exception:
                    log.exception("updating yt-dlp")
                finally:
                    _busy.release()
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True, name="yt-dlp").start()


def _ytdlp():
    global _stale
    if _stale and _users < 2:  # not under another download
        for m in [m for m in sys.modules if m.split(".")[0] in ("yt_dlp", "yt_dlp_ejs")]:
            del sys.modules[m]
        importlib.invalidate_caches()
        _stale = False
    try:
        import yt_dlp
    except ImportError:
        if not can_update():
            raise MediaError("yt-dlp, the program that downloads videos, is missing. Reinstall the app.") from None
        _update()
        importlib.invalidate_caches()
        import yt_dlp
    return yt_dlp


def _base_opts() -> dict:
    s = load_settings()
    o: dict = {"quiet": True, "no_warnings": True, "noprogress": True, "noplaylist": True,
               "retries": 5, "fragment_retries": 10, "concurrent_fragment_downloads": 8, "socket_timeout": 30}
    runtimes = {}
    try:
        import deno
        runtimes["deno"] = {"path": deno.find_deno_bin()}
    except Exception:
        pass
    for rt in ("deno", "node", "bun"):
        if rt not in runtimes and shutil.which(rt):
            runtimes[rt] = {}
    if runtimes:
        o["js_runtimes"] = runtimes
    if COOKIES.exists():
        o["cookiefile"] = str(COOKIES)
    elif s.cookies_browser:
        o["cookiesfrombrowser"] = (s.cookies_browser,)
    return o


def _apart(opts: dict) -> dict:
    """The same options for a second yt-dlp at the same time: it reads the cookies, but does not write them back."""
    o = {k: v for k, v in opts.items() if k not in ("progress_hooks", "outtmpl", "format", "format_sort", "merge_output_format")}
    if "cookiefile" in o:
        o["cookiefile"] = io.StringIO(COOKIES.read_text("utf-8", "replace"))
    return o


def _network(low: str) -> bool:
    return any(x in low for x in ("timed out", "timeout", "name resolution", "getaddrinfo", "name or service", "connection reset", "connection refused",
                                  "connection aborted", "remote end closed", "network is unreachable", "incompleteread", "incomplete read", "bytes read",
                                  "ssl: unexpected_eof", "http error 500", "http error 502", "http error 503", "http error 504", "temporary failure",
                                  "unable to connect to proxy", "tunnel connection failed"))


def _outdated(low: str) -> bool:
    """Signs that the site has changed and yt-dlp does not know it yet."""
    return any(x in low for x in ("http error 403", "http error 400", "unable to extract", "nsig", "signature", "player response", "failed to parse", "please report this issue",
                                  "only images are available", "requested format is not available", "failed to extract"))


_KNOWN = (
    (("looks truncated", "incomplete youtube id"), "The YouTube link is incomplete. Copy it again, in full."),
    (("confirm your age", "age-restricted", "age restricted", "inappropriate for some users"),
     "The video is age-restricted. In Settings, choose the browser you are signed in with or upload a cookies.txt file, then press Resume."),
    (("members-only", "members only", "join this channel"), "The video is for channel members only. In Settings, add cookies from an account that has access."),
    (("premieres in", "live event will begin", "will begin in", "not currently live", "is offline"), "The stream has not started yet or the channel is not live right now. Try again after it ends."),
    (("recording is not available",), "The recording of this stream is not available."),
    (("your country", "geo restrict", "geo-restrict", "geo-block", "your location"), "The video is blocked in the country you are connecting from."),
    (("drm protected", "drm-protected", "drm protection", "known to use drm"), "The video is protected (DRM) and cannot be downloaded."),
    (("requires payment", "requires purchase"), "The video is paid and cannot be downloaded."),
    (("logged-in", "logged in", "log in", "login required", "login is required", "registered users", "account credentials"),
     "The site requires you to sign in. In Settings, choose the browser you are signed in with on that site or upload a cookies.txt file, then press Resume."),
    (("been removed", "been terminated", "http error 404", "http error 410"), "There is no longer a video at this link."),
)


def _explain(e: Exception, url: str = "") -> str:
    m = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "")
    low = m.lower()
    if "http error 429" in low and "[youtube" not in low and "youtu" not in url.lower():
        return "The site received too many requests from your internet address and is taking a break. Wait a few minutes, then press Resume."
    if "not a bot" in low or "http error 429" in low:
        return ("YouTube wants confirmation that you are not a robot. In Settings, choose the browser you are signed in to YouTube with "
                "or upload a cookies.txt file, then press Resume.")
    if "requested format is not available" in low or "only images are available" in low:
        if "[youtube]" in low:
            return ("YouTube did not hand over the video this time: it is usually limiting your internet address for a while. Wait a few minutes and press Resume. "
                    "If it keeps happening, in Settings choose the browser you are signed in to YouTube with or upload a cookies.txt file.")
        return "There is no downloadable video at this link."
    if "no space left" in low:
        return FULL
    for keys, text in _KNOWN:
        if any(k in low for k in keys):
            return text
    if "http error 403" in low or "403: forbidden" in low or "403 forbidden" in low:
        return ("The site refused the download (403), even with the latest yt-dlp. In Settings, choose the browser you are "
                "signed in with or upload a cookies.txt, then press Resume.")
    if "cookies" in low and ("could not" in low or "failed" in low or "unsupported" in low or "permission" in low):
        return "Cannot read cookies from the chosen browser. Close the browser or upload a cookies.txt file in Settings, then press Resume."
    if _network(low):
        return "Cannot reach the site: the internet connection is down or very slow. Check it, then press Resume."
    if "private" in low:
        return "The video is private. In Settings, add cookies from an account that has access."
    if "unsupported url" in low:
        return "No video was found at this link."
    if "unavailable" in low:
        return "The video is not available (deleted, blocked in your region or restricted)."
    return "The download failed: " + m[:300]


def fetch(url: str, dest: Path, progress, cancel: threading.Event) -> dict:
    """Downloads into dest/source.* and returns the useful metadata (also written to meta.json)."""
    need_disk(dest, 2**30, "the download")
    return _patiently(lambda y: _fetch(y, url, dest, progress, cancel), url, cancel)


def _patiently(work, url: str, cancel: threading.Event):
    """Retries on its own after network trouble, and with a new yt-dlp if the site has changed."""
    with _using(cancel.is_set):
        if can_update() and _age() > 3 * 86400 and time.time() - _tried > 6 * 3600:
            _update_alone()
        waits, pauses, refreshed = [3, 10, 30], [8, 25], False
        while True:
            y = _ytdlp()
            try:
                return work(y)
            except (Cancelled, MediaError):
                raise
            except Exception as e:
                if cancel.is_set():
                    raise Cancelled() from None
                low = str(e).lower()
                log.warning("download %s: %s: %s", url, type(e).__name__, str(e)[:400])
                known = isinstance(e, y.utils.YoutubeDLError)
                if _network(low) and waits:
                    if cancel.wait(waits.pop(0)):
                        raise Cancelled() from None
                    continue
                if (_outdated(low) or not known) and not refreshed and can_update():
                    refreshed = True
                    if _age() > 3600 and _update_alone():
                        continue
                if "[youtube]" in low and "requested format is not available" in low and pauses:  # momentary refusal: only the images come through
                    if cancel.wait(pauses.pop(0)):
                        raise Cancelled() from None
                    continue
                if isinstance(e, OSError) and not known:
                    raise MediaError(explain(e)) from None
                raise MediaError(_explain(e, url)) from None


def listing(url: str, most: int = 0, empty: bool = False) -> dict:
    """The videos of a channel or playlist, in its order, without opening each one."""
    most = most or (500 if "list=" in url else 60)  # new videos may come at the end of a playlist, but at the start of a channel
    waits = [2, 6]
    with _using(lambda: False), tempfile.TemporaryDirectory() as tmp:
        y = _ytdlp()
        opts = _base_opts() | {"noplaylist": False, "extract_flat": "in_playlist", "playlist_items": f"1-{most}", "lazy_playlist": True}
        if "cookiefile" in opts:  # yt-dlp writes the cookies back when it is done: not into the file a download is using
            opts["cookiefile"] = shutil.copy(opts["cookiefile"], tmp)
        while True:
            try:
                with y.YoutubeDL(opts) as d:
                    info = d.extract_info(url, download=False) or {}
                    rows = list(info.get("entries") or [])
                break
            except Exception as e:
                log.warning("listing %s: %s: %s", url, type(e).__name__, str(e)[:400])
                if _network(str(e).lower()) and waits:
                    time.sleep(waits.pop(0))
                    continue
                low = str(e).lower()
                if any(k in low for k in ("does not exist", "http error 404", "http error 400", "not found")):
                    raise MediaError("There is no channel or playlist at this link, or it is private.") from None
                raise MediaError(_explain(e, url).replace("then press Resume", "then try again").replace("press Resume", "try again")) from None
    videos = [v for x in rows if isinstance(x, dict) and (v := _entry(x))]
    title = re.sub(r" - Clips Top (\w+)$", lambda m: ": top clips" + {"24H": " today", "7D": " this week", "30D": " this month"}.get(m[1], ""), str(info.get("title") or ""))
    title = re.sub(r" - (Videos|Shorts|Live|All Videos.*)$", "", title) or str(info.get("channel") or "") or url
    if not videos and not empty:
        raise MediaError("No videos were found at this link.")
    return dict(title=title[:200], url=url, videos=videos)


def _entry(x: dict) -> dict | None:
    url, title = x.get("url"), x.get("title")
    if not isinstance(url, str) or not url.startswith("http") or x.get("_type") == "playlist" or title in ("[Private video]", "[Deleted video]"):
        return None
    url = url.split("#__youtubedl_smuggle")[0]
    long = x.get("duration")
    long = float(long) if isinstance(long, (int, float)) and math.isfinite(long) else 0
    state = x.get("live_status")
    live = state in ("is_live", "is_upcoming") or (x.get("ie_key") == "Youtube" and not long and state != "was_live" and "/shorts/" not in url)
    pics = [t["url"] for t in x.get("thumbnails") or [] if isinstance(t, dict) and str(t.get("url")).startswith("https://")]
    return dict(id=str(x.get("id") or url).split("#__youtubedl_smuggle")[0], url=url, title=str(title or "Untitled")[:300], duration=long, live=live, picture=pics[0] if pics else "", views=v if isinstance(v := x.get("view_count"), int) else 0)


def _best(height: int) -> dict:
    return {
        "format": "bv*+ba/b/ba",
        # "res" is the short side, so a 1080x1920 Short stays at 1080p; browsers play H.264 and AAC directly
        # "lang": the original sound, not one of the dubbed ones
        "format_sort": [f"res:{height}", "fps", "vcodec:h264", "lang", "acodec:aac"],
        "merge_output_format": "mp4/mkv", "playlist_items": "1"}


LONG = 75 * 60  # s; a recording longer than this comes as a small copy first
SMALL = 360


def _in_parts(info: dict) -> bool:
    """Is it better to take only the chosen moments in full quality? Where the site hands out any piece of the video quickly."""
    return (not load_settings().whole_streams and info.get("extractor_key") == "TwitchVod" and (info.get("duration") or 0) > LONG
            and (info.get("height") or 0) > SMALL and any(0 < (f.get("height") or 0) <= SMALL for f in info.get("formats") or []))


def fetch_part(url: str, dest: Path, start: float, end: float, cancel: threading.Event) -> Path:
    """A piece of the video in full quality."""
    need_disk(dest, int((end - start) * 2.5e6), "the chosen moment")
    name = f"part_{int(start * 10)}_{int(end * 10)}"

    def work(yt_dlp) -> Path:
        def hook(_):
            if cancel.is_set():
                raise Cancelled()
        for f in dest.glob(name + ".*"):
            f.unlink(missing_ok=True)
        opts = _base_opts() | _best(load_settings().download_height) | {
            "outtmpl": str(dest / f"{name}.%(ext)s"), "progress_hooks": [hook], "download_ranges": yt_dlp.utils.download_range_func(None, [(start, end)])}
        with yt_dlp.YoutubeDL(opts) as y:
            y.extract_info(url, download=True)
        files = [f for f in dest.glob(name + ".*") if f.suffix not in (".part", ".ytdl")]
        if not files:
            raise MediaError("The site did not send this part of the video.")
        return max(files, key=lambda f: f.stat().st_size)
    return _patiently(work, url, cancel)


def _fetch(yt_dlp, url: str, dest: Path, progress, cancel: threading.Event) -> dict:
    height = load_settings().download_height

    def hook(d):
        if cancel.is_set():
            raise Cancelled()
        if d["status"] == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if tot:
                # the video stream is the big one; audio comes after it and must not move progress back
                progress(min(0.99, d.get("downloaded_bytes", 0) / tot))

    opts = _base_opts() | _best(height) | {
        "outtmpl": str(dest / "source.%(ext)s"),
        "progress_hooks": [hook],
    }
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=False)
        if not info:
            raise MediaError("No video was found at this link.")
        if info.get("entries") is not None:
            entries = [e for e in info["entries"] if e]
            if not entries:
                raise MediaError("No video was found at this link.")
            info = entries[0]
        if info.get("is_live"):
            raise MediaError("The stream is still live. Try again after it ends.")
        full, light, taker = info, _in_parts(info), y
        if light:
            taker = yt_dlp.YoutubeDL(opts | _best(SMALL))
            info = taker.extract_info(url, download=False)
        size = sum(f.get("filesize") or f.get("filesize_approx") or 0 for f in info.get("requested_formats") or [info])
        if size:
            need_disk(dest, int(size * 2.1) + 2**29, "this video")  # audio and video are merged into a second file
        fans = crowd.Watch(info, dest, _apart(opts), yt_dlp, cancel.is_set)
        fans.begin()
        meta = _meta(info)
        meta["full"] = [full["width"], full["height"], full.get("fps") or 30] if light else []
        meta["captions_file"] = _captions(y, info, dest)
        if all(f.get("vcodec") == "none" for f in info.get("requested_formats") or [info]) and isinstance(info.get("thumbnail"), str):
            try:  # only sound: the cover becomes the picture
                (dest / "cover.art").write_bytes(y.urlopen(info["thumbnail"]).read(20 * 2**20))
            except Exception as e:
                log.info("no cover for this recording: %s", e)
        try:
            taker.process_ie_result(info, download=True)
        except BaseException:
            fans.end.set()
            raise
    files = [f for f in dest.glob("source.*") if f.suffix not in (".part", ".ytdl", ".json") and ".part" not in f.name]
    files = [f for f in files if f.name.count(".") == 1] or files  # separate streams left over from an interrupted attempt
    if not files:
        raise MediaError("The download finished without a video file.")
    meta["file"] = max(files, key=lambda f: f.stat().st_size).name
    write_json(dest / "meta.json", meta)
    return meta


def _meta(i: dict) -> dict:
    """Only what we use, in the shape we expect: sites often leave fields empty or of another type."""
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
    text = lambda x: x if isinstance(x, str) else ""
    rows = lambda k: [x for x in i.get(k) or [] if isinstance(x, dict)] if isinstance(i.get(k), list) else []
    return dict(live=bool(i.get("was_live")) or i.get("live_status") == "was_live" or str(i.get("extractor_key")).startswith(("Twitch", "Kick")), title=text(i.get("title")), channel=text(i.get("channel")) or text(i.get("uploader")),
                duration=i["duration"] if num(i.get("duration")) else 0, language=_spoken(i),
                heatmap=sorted([h["start_time"], h["end_time"], h["value"]] for h in rows("heatmap") if all(num(h.get(k)) for k in ("start_time", "end_time", "value"))),
                chapters=[[c["start_time"], c["end_time"] if num(c.get("end_time")) else 0, text(c.get("title"))] for c in rows("chapters") if num(c.get("start_time"))],
                tags=[x for x in i.get("tags") or [] if isinstance(x, str)][:20] if isinstance(i.get("tags"), list) else [])


def _spoken(info: dict) -> str:
    """The language of the original sound, or "" if the site does not say."""
    rows = [f for f in info.get("formats") or [] if isinstance(f, dict) and isinstance(f.get("language"), str) and f.get("acodec") != "none"]
    best = max(rows, key=lambda f: f.get("language_preference") or -1, default=None)
    if best and ((best.get("language_preference") or -1) > 0 or len({f["language"] for f in rows}) == 1):
        return best["language"].split("-")[0]
    return "" if rows else str(info.get("language") or "").split("-")[0]


def _captions(y, info: dict, dest: Path) -> str:
    """Automatic captions in the original language are timed per word: they replace transcribing the whole video.
    A video dubbed by YouTube has "original" captions for every dubbed voice too (ar-orig, de-orig, en-orig...)."""
    lang = _spoken(info)
    auto = info.get("automatic_captions") or {}
    keys = [k for k in auto if k.endswith("-orig")]
    if lang:
        keys = [k for k in keys if k.split("-")[0] == lang] or ([] if keys else [k for k in (info.get("language"), lang) if k in auto])
    elif len(keys) > 1:
        return ""  # nothing says which voice is the real one: we listen to it ourselves
    for k in keys[:1]:
        fmt = next((f for f in auto[k] if f.get("ext") == "json3"), None)
        if not fmt:
            continue
        try:
            raw = y.urlopen(fmt["url"]).read()
            words = parse_json3(json.loads(raw))
        except Exception:
            return ""  # optional: without captions we transcribe ourselves
        if len(words) > 20:
            write_json(dest / "captions.json", {"lang": k.split("-")[0], "words": words, "sure": bool(lang)})
            return "captions.json"
    return ""


def parse_json3(d: dict) -> list[list]:
    words: list[list] = []
    for ev in d.get("events", []):
        base = ev.get("tStartMs", 0)
        for seg in ev.get("segs") or []:
            t = (seg.get("utf8") or "").replace(">>", "").strip()
            if not t or re.fullmatch(r"[\[(].*[\])]", t):  # [Music], (applause)
                continue
            s = (base + seg.get("tOffsetMs", 0)) / 1000
            parts = t.split()
            for j, p in enumerate(parts):
                words.append([round(s + j * 0.25, 3), 0.0, p])
    words.sort(key=lambda w: w[0])
    for i, w in enumerate(words):
        nxt = words[i + 1][0] if i + 1 < len(words) else w[0] + 0.6
        # YouTube gives no word end: estimate it from the length, limited by the next word
        w[1] = round(max(w[0] + 0.05, min(nxt, w[0] + 0.18 + 0.065 * len(w[2]))), 3)
    return words
