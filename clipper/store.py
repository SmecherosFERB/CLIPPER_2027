"""Projects are folders with a project.json. Easy to move, back up and repair."""
from __future__ import annotations

import logging
import re
import shutil
import threading
from contextlib import contextmanager
from pathlib import Path

from .config import PROJECTS, mend
from .models import Clip, Project, Source, keep_detecting
from .safe import read_json, write_text

log = logging.getLogger("clipper")

HOT = 24  # projects kept whole in memory; the rest are read from disk when someone opens them
_cache: dict[str, Project] = {}  # whole, the least recently used first
_brief: dict[str, Project] = {}  # every project, without the words of its clips: enough for lists
_unsaved: set[str] = set()  # changed only in memory (progress, or a full disk)
_lock = threading.RLock()
_listeners: list = []
_ID = re.compile(r"^[a-f0-9]{8,32}$")


def on_change(fn) -> None:
    if fn not in _listeners:
        _listeners.append(fn)


def _emit(kind: str, p: Project | None, pid: str) -> None:
    for fn in _listeners:
        fn(kind, p, pid)


def folder(pid: str) -> Path:
    if not _ID.match(pid):
        raise KeyError(pid)
    return PROJECTS / pid


def _write(p: Project) -> None:
    d = folder(p.id)
    d.mkdir(parents=True, exist_ok=True)
    write_text(d / "project.json", p.model_dump_json())


def _keep(p: Project) -> None:
    """Remembers the project. The idle ones nobody used for a while leave the memory; what they hold is on disk."""
    _cache.pop(p.id, None)
    _cache[p.id] = p
    _brief[p.id] = p.model_copy(update=dict(clips=[c.model_copy(update=dict(words=[])) for c in p.clips]))
    for pid in [*_cache][:-HOT]:
        if pid not in _unsaved and not working(_cache[pid]):
            del _cache[pid]


def working(p: Project) -> bool:
    return p.status in ("queued", "running") or any(c.render.status in ("queued", "running") for c in p.clips)


def _whole(pid: str) -> Project:
    if pid in _cache:
        _cache[pid] = _cache.pop(pid)  # used now
        return _cache[pid]
    brief = _brief[pid]
    data = read_json(folder(pid) / "project.json")
    p = _valid(Project, data)
    if not p or p.id != pid:
        log.warning("project %s was damaged on disk while the app was running", pid)
        p = _repair(pid, data) or brief.model_copy(deep=True)
    _keep(p)
    return p


def _valid(model, v):
    try:
        return model.model_validate(v)
    except ValueError:
        return None


def _repair(pid: str, data) -> Project | None:
    """Saves what it can from a project that is damaged or written by another version, instead of dropping it from the list."""
    if not isinstance(data, dict):
        data = {}
    recipe = mend(keep_detecting(data).get("recipe"))
    src = _valid(Source, data.get("source"))
    if not src:
        f = next((x for x in (PROJECTS / pid).glob("source.*") if x.suffix not in (".part", ".ytdl", ".json")), None)
        meta = read_json(PROJECTS / pid / "meta.json", {})
        if not f:
            return None
        src = Source(kind="file", file=f.name, title=str((meta or {}).get("title") or "Recovered video"))
    clips = [c for x in data.get("clips") or [] if (c := _valid(Clip, x))] if isinstance(data.get("clips"), list) else []
    p = Project(id=pid, source=src, recipe=recipe, clips=clips)
    if isinstance(data.get("created"), (int, float)):
        p.created = data["created"]
    if clips and src.duration:
        p.status, p.stage, p.progress = "ready", "ready", 1
        p.notes = ["The project data was damaged. Everything possible was recovered; check the recipe before rendering."]
    else:
        p.status, p.error = "error", "The project data was damaged, but the video exists. Press Resume."
    return p


def load_all() -> tuple[list[str], list[tuple[str, list[str]]]]:
    """At startup. Returns what was running when the app closed: analyses and renders to continue."""
    todo, renders = [], []
    with _lock:
        for f in PROJECTS.glob("*/project.json"):
            pid = f.parent.name
            if not _ID.match(pid):
                continue
            data = read_json(f)
            p = _valid(Project, data)
            if not p or p.id != pid:
                log.warning("project %s has damaged data, trying to recover it", pid)
                p = _repair(pid, data)
                try:
                    shutil.copyfile(f, f.with_name("project.damaged.json"))
                    if p:
                        _write(p)
                except OSError as e:
                    log.warning("cannot save the recovered project: %s", e)
                if not p:
                    continue
            stuck = [c.id for c in p.clips if c.render.status in ("queued", "running")]
            for c in p.clips:
                if c.id in stuck:
                    c.render.status, c.render.progress = "none", 0
            working = p.status in ("queued", "running")
            if working:
                p.status, p.error = "error", "Interrupted when the app closed. Press Resume."
            if working:
                stuck = []  # the analysis picks the clips again and renders them itself
            if working or stuck:
                # continue on our own once; if it stops here again, something in the video brings the app down and we avoid a loop
                if p.tries < 2:
                    p.tries += 1
                    if working:
                        todo.append(p.id)
                    if stuck:
                        renders.append((p.id, stuck))
                else:
                    text = "The app stopped several times on this video, most likely from lack of memory. In Settings choose Fast transcription and a single parallel render, then press Resume. Details in Settings, Diagnostics."
                    if working:
                        p.error = text
                    else:
                        p.notes = [*p.notes, text][-5:]
                try:
                    _write(p)
                except OSError as e:
                    log.warning("cannot record the resume: %s", e)
            _keep(p)
            for x in (*f.parent.glob("export_*.zip"), *f.parent.glob("*.tmp"), *f.parent.glob("*.part.*"), *f.parent.glob("clips/*.part.*")):  # interrupted downloads and writes
                x.unlink(missing_ok=True)
        for d in PROJECTS.iterdir():  # leftovers from deleted projects or interrupted uploads
            if d.is_dir() and _ID.match(d.name) and not (d / "project.json").exists():
                shutil.rmtree(d, ignore_errors=True)
    return todo, renders


def all_projects() -> list[Project]:
    """For lists: without the words of the clips, and only to be read. `get` gives a whole project."""
    with _lock:
        return sorted(_brief.values(), key=lambda p: -p.created)


def get(pid: str) -> Project:
    with _lock:
        return _whole(pid).model_copy(deep=True)


def add(p: Project) -> None:
    with _lock:
        _write(p)
        _keep(p)
    _emit("project", p, p.id)


@contextmanager
def edit(pid: str, save: bool = True, kind: str = "project"):
    """Atomic change. save=False for progress, so we do not write to disk at every percent."""
    with _lock:
        p = _whole(pid).model_copy(deep=True)
        yield p  # if the block fails, nothing of the change is kept
        if save:
            _write(p)
            _unsaved.discard(pid)
        else:
            _unsaved.add(pid)
        _keep(p)
    _emit(kind, p, pid)


def delete(pid: str) -> None:
    d = folder(pid)
    with _lock:
        _cache.pop(pid, None)
        _brief.pop(pid, None)
        _unsaved.discard(pid)
    shutil.rmtree(d, ignore_errors=True)
    _emit("deleted", None, pid)
