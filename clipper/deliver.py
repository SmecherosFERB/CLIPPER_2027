"""What happens to finished clips without anyone at the screen: copied into a folder, announced with a message."""
from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

from . import store, translate
from .config import load_settings, swap
from .media import MediaError
from .models import Clip, Project, fill
from .safe import explain, need_disk, read_json, write_json, write_text

log = logging.getLogger("clipper")
_work = ThreadPoolExecutor(1, "deliver")
_lock = threading.Lock()
_was: dict[str, tuple[str, dict[str, str]]] = {}  # project -> its state and the state of its renders, at the last change
_made: dict[str, list[str]] = {}  # project -> clips finished since the last message

# -- names ---------------------------------------------------------------------


def published(p: Project, c: Clip) -> Clip:
    return translate.posted(store.folder(p.id), c, c.recipe(p.recipe), p.source.language)


def clip_name(c: Clip) -> str:
    t = re.sub(r"[^\w\s-]", "", c.title, flags=re.U).strip()
    return re.sub(r"\s+", "_", t)[:60] or f"clip_{c.id}"


def _clean(t: str, most: int = 60) -> str:
    return re.sub(r"[\s_]+", "_", re.sub(r"[^\w\s-]", "", t, flags=re.U).strip())[:most].strip("_-")


def file_name(p: Project, c: Clip, nr: int = 0) -> str:
    """The file name, from the template in Export."""
    c = published(p, c)
    nr = nr or next((i for i, x in enumerate(p.clips, 1) if x.id == c.id), 1)
    vals = {"nr": f"{nr:02d}", "title": clip_name(c), "score": str(c.score), "source": _clean(p.source.title) or "video", "date": time.strftime("%Y-%m-%d", time.localtime(p.created))}
    t = re.sub(r"\{(\w+)\}", lambda m: vals.get(m[1], ""), c.recipe(p.recipe).export.name)
    return _clean(t.replace("/", "_"), 120) or f"clip_{c.id}"


def caption_text(p: Project, c: Clip) -> str:
    r, c = c.recipe(p.recipe), published(p, c)
    tags = " ".join("#" + h for h in c.hashtags)
    return "\n\n".join(x for x in (r.brand.disclosure.strip(), c.title, c.description, fill(r.export.footer, p.source).strip(), tags) if x)


# -- the folder ------------------------------------------------------------------


def check_folder(path: str) -> None:
    f = Path(path).expanduser()
    if not f.is_absolute():
        raise MediaError("Write the full path of the folder, for example /clips or D:\\Clips.")
    if not f.is_dir():
        raise MediaError(f"The folder {f} does not exist. In Docker, add it under \"volumes\" in the compose file first.")
    try:
        probe = f / f".clipper-{os.getpid()}"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError:
        raise MediaError(f"Clipper is not allowed to write in {f}. Check the permissions of the folder.") from None


def copy(pid: str, cid: str) -> list[str]:
    """Puts a finished clip into the folder from Settings; the files left there by an older render of it go away."""
    root = load_settings().out_folder
    p = store.get(pid)
    c = next((x for x in p.clips if x.id == cid), None)
    if not root or not c or not c.render.file:
        return []
    check_folder(root)
    d, ex = store.folder(pid), c.recipe(p.recipe).export
    note = d / "delivered.json"
    before: dict[str, list[str]] = read_json(note, {}) or {}
    to = Path(root).expanduser() / (_clean(p.source.title, 80) or "video")
    base, mine = file_name(p, c), set(before.get(cid, []))
    if any(str(to / f"{base}.mp4") in v for k, v in before.items() if k != cid):  # a template without {nr} can give two clips the same name
        base = f"{base}_{cid}"
    elif (to / f"{base}.mp4").exists() and str(to / f"{base}.mp4") not in mine:  # another video with the same title
        base = f"{base}_{pid[:4]}"
    files = [(d / "clips" / c.render.file, ".mp4"), *((d / "clips" / f"{cid}_{a.replace(':', 'x')}.mp4", f"_{a.replace(':', 'x')}.mp4") for a in c.render.also)]
    files += [(d / "clips" / f"{cid}.jpg", ".jpg")] * ex.cover + [(d / "clips" / f"{cid}.srt", ".srt")] * ex.srt
    files = [(f, to / (base + tail)) for f, tail in files if f.is_file()]
    need_disk(Path(root).expanduser(), sum(f.stat().st_size for f, _ in files) + 2**20, "the copies of the clips")
    to.mkdir(exist_ok=True)
    out = []
    for f, dst in files:
        part = dst.with_name(f".{dst.name}.part")
        try:
            shutil.copyfile(f, part)
            swap(part, dst)
        finally:
            part.unlink(missing_ok=True)
        out.append(str(dst))
    if ex.txt:
        write_text(to / f"{base}.txt", caption_text(p, c))
        out.append(str(to / f"{base}.txt"))
    for old in mine - set(out):
        Path(old).unlink(missing_ok=True)
    write_json(note, before | {cid: out})
    return out


# -- the message -----------------------------------------------------------------


def check_address(url: str) -> None:
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise MediaError("The address for messages must start with https:// or http://.")
    if u.hostname == "api.telegram.org" and not (u.path.endswith("/sendMessage") and dict(parse_qsl(u.query)).get("chat_id")):
        raise MediaError("The Telegram address looks like this: https://api.telegram.org/bot<token>/sendMessage?chat_id=<number>")


def request(url: str, title: str, text: str, more: dict) -> dict:
    """What to send, in the form each service expects."""
    u = urlparse(url)
    host = u.hostname or ""
    full = f"{title}\n{text}".strip()
    if host in ("discord.com", "discordapp.com") or host.endswith(".discord.com"):
        return dict(url=url, json=dict(content=full[:1900], allowed_mentions=dict(parse=[])))
    if host == "api.telegram.org":
        return dict(url=u._replace(query="").geturl(), json=dict(parse_qsl(u.query)) | dict(text=full[:4000]))
    if "ntfy" in host:
        return dict(url=url, content=full[:3900].encode(), headers={"Tags": "clapper"})
    return dict(url=url, json=dict(text=full[:3900], title=title, **more))  # Slack, Mattermost, n8n, Home Assistant and your own scripts


def send(url: str, title: str, text: str = "", **more) -> None:
    import httpx
    check_address(url)
    why = "The service did not answer"
    for wait in (0, 3, 15):
        time.sleep(wait)
        try:
            r = httpx.post(**request(url, title, text, more), timeout=20)
        except httpx.HTTPError as e:
            why = f"The message could not be sent: no connection ({type(e).__name__})."
            continue
        if r.status_code < 300:
            return
        why = f"The message was refused with error {r.status_code}. Check the address."
        if r.status_code < 500 and r.status_code != 429:
            break
    raise MediaError(why)


def _length(s: float) -> str:
    return f"{int(s) // 60}:{int(s) % 60:02d}"


def announce(pid: str, made: list[str], kind: str) -> None:
    url = load_settings().webhook
    if not url:
        return
    p = store.get(pid)
    name = p.source.title or p.source.url
    if kind == "error":
        return send(url, f"Stopped by an error: {name}", p.error, event="error", video=name)
    clips = [published(p, c) for c in p.clips if kind == "found" or c.id in made]
    n = "1 clip" if len(clips) == 1 else f"{len(clips)} clips"
    title = f"{n} ready: {name}" if kind == "ready" else f"{n} found, waiting for your choice: {name}" if clips else f"No clips found: {name}"
    rows = [dict(title=c.title, score=c.score, duration=round(c.render.duration or c.end - c.start, 1), description=c.description, hashtags=c.hashtags) for c in clips]
    lines = [f"{i}. {c['title']} ({c['score']}, {_length(c['duration'])})" for i, c in enumerate(rows, 1)]
    send(url, title, "\n".join(lines), event=kind, video=name, clips=rows)


# -- when ------------------------------------------------------------------------


def heard(kind: str, p: Project | None, pid: str) -> None:
    """Called at every change of a project; must be quick."""
    if not p:
        with _lock:
            _was.pop(pid, None)
            _made.pop(pid, None)
        return
    now = p.status, {c.id: c.render.status for c in p.clips}
    with _lock:
        was = _was.get(pid)
        _was[pid] = now
        if not was or was == now:
            return
        done = [k for k, v in now[1].items() if v == "done" and was[1].get(k) in ("queued", "running")]
        _made.setdefault(pid, []).extend(done)
        what, made = "", []
        if now[0] == "error" and was[0] in ("queued", "running"):
            what = "error"
        elif now[0] == "ready" and was[0] == "running" and not (p.recipe.auto_render and p.clips):
            what = "found"
        elif now[0] == "ready" and not any(v in ("queued", "running") for v in now[1].values()) and _made[pid]:
            what, made = "ready", _made.pop(pid)
    for cid in done:
        _work.submit(_safely, pid, lambda cid=cid: copy(pid, cid), "The clips could not be copied to your folder")
    if what:
        _work.submit(_safely, pid, lambda: announce(pid, made, what), "The message about this video was not sent")


def _safely(pid: str, do, what: str) -> None:
    try:
        do()
    except KeyError:
        pass  # deleted meanwhile
    except Exception as e:
        log.warning("%s: %s: %s", pid, what, type(e).__name__ if not isinstance(e, MediaError) else e)  # other errors may contain the address, which is a secret
        note = f"{what}. {e if isinstance(e, MediaError) else explain(e)}"
        try:
            with store.edit(pid) as p:
                p.notes = [*(x for x in p.notes if not x.startswith(what)), note][-5:]
        except (KeyError, OSError):
            pass
