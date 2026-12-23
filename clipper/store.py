"""Proiectele sunt foldere cu un project.json. Simplu de mutat, de salvat și de reparat."""
from __future__ import annotations

import json
import re
import shutil
import threading
from contextlib import contextmanager
from pathlib import Path

from .config import PROJECTS, swap
from .models import Project

_cache: dict[str, Project] = {}
_lock = threading.RLock()
_listeners: list = []
_ID = re.compile(r"^[a-f0-9]{8,32}$")


def on_change(fn) -> None:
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
    tmp = d / "project.tmp"
    tmp.write_text(p.model_dump_json(), "utf-8")
    swap(tmp, d / "project.json")


def load_all() -> None:
    """La pornire: ce rula când s-a închis aplicația devine reluabil."""
    with _lock:
        for f in PROJECTS.glob("*/project.json"):
            try:
                p = Project.model_validate(json.loads(f.read_text("utf-8")))
            except ValueError:
                continue
            if p.status in ("queued", "running"):
                p.status, p.error = "error", "Întrerupt la închiderea aplicației. Apasă Reia."
            for c in p.clips:
                if c.render.status in ("queued", "running"):
                    c.render.status = "none"
            _cache[p.id] = p
            for x in f.parent.glob("export_*.zip"):  # descărcări ZIP întrerupte
                x.unlink(missing_ok=True)
        for d in PROJECTS.iterdir():  # resturi de la proiecte șterse sau încărcări întrerupte
            if d.is_dir() and _ID.match(d.name) and not (d / "project.json").exists():
                shutil.rmtree(d, ignore_errors=True)


def all_projects() -> list[Project]:
    with _lock:
        return sorted((p.model_copy(deep=True) for p in _cache.values()), key=lambda p: -p.created)


def get(pid: str) -> Project:
    with _lock:
        return _cache[pid].model_copy(deep=True)


def add(p: Project) -> None:
    with _lock:
        _cache[p.id] = p
        _write(p)
    _emit("project", p, p.id)


@contextmanager
def edit(pid: str, save: bool = True, kind: str = "project"):
    """Modificare atomică. save=False pentru progres, ca să nu scriem pe disc la fiecare procent."""
    with _lock:
        p = _cache[pid].model_copy(deep=True)
        yield p  # dacă blocul dă eroare, nimic din modificare nu se păstrează
        if save:
            _write(p)
        _cache[pid] = p
    _emit(kind, p, pid)


def delete(pid: str) -> None:
    d = folder(pid)
    with _lock:
        _cache.pop(pid, None)
    shutil.rmtree(d, ignore_errors=True)
    _emit("deleted", None, pid)
