"""Proiectele sunt foldere cu un project.json. Simplu de mutat, de salvat și de reparat."""
from __future__ import annotations

import logging
import re
import shutil
import threading
from contextlib import contextmanager
from pathlib import Path

from .config import PROJECTS, mend
from .models import Clip, Project, Source
from .safe import read_json, write_text

log = logging.getLogger("clipper")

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
    write_text(d / "project.json", p.model_dump_json())


def _valid(model, v):
    try:
        return model.model_validate(v)
    except ValueError:
        return None


def _repair(pid: str, data) -> Project | None:
    """Salvează ce se poate dintr-un proiect stricat sau scris de altă versiune, în loc să dispară din listă."""
    if not isinstance(data, dict):
        data = {}
    recipe = mend(data.get("recipe"))
    src = _valid(Source, data.get("source"))
    if not src:
        f = next((x for x in (PROJECTS / pid).glob("source.*") if x.suffix not in (".part", ".ytdl", ".json")), None)
        meta = read_json(PROJECTS / pid / "meta.json", {})
        if not f:
            return None
        src = Source(kind="file", file=f.name, title=str((meta or {}).get("title") or "Video recuperat"))
    clips = [c for x in data.get("clips") or [] if (c := _valid(Clip, x))] if isinstance(data.get("clips"), list) else []
    p = Project(id=pid, source=src, recipe=recipe, clips=clips)
    if isinstance(data.get("created"), (int, float)):
        p.created = data["created"]
    if clips and src.duration:
        p.status, p.stage, p.progress = "ready", "ready", 1
        p.notes = ["Datele proiectului erau deteriorate. Am recuperat ce s-a putut; verifică rețeta înainte să randezi."]
    else:
        p.status, p.error = "error", "Datele proiectului erau deteriorate, dar videoul există. Apasă Reia."
    return p


def load_all() -> tuple[list[str], list[tuple[str, list[str]]]]:
    """La pornire. Întoarce ce rula când s-a închis aplicația: analize și randări de continuat."""
    todo, renders = [], []
    with _lock:
        for f in PROJECTS.glob("*/project.json"):
            pid = f.parent.name
            if not _ID.match(pid):
                continue
            data = read_json(f)
            p = _valid(Project, data)
            if not p or p.id != pid:
                log.warning("proiectul %s are date stricate, încerc să îl recuperez", pid)
                p = _repair(pid, data)
                try:
                    shutil.copyfile(f, f.with_name("project.stricat.json"))
                    if p:
                        _write(p)
                except OSError as e:
                    log.warning("nu pot salva proiectul recuperat: %s", e)
                if not p:
                    continue
            stuck = [c.id for c in p.clips if c.render.status in ("queued", "running")]
            for c in p.clips:
                if c.id in stuck:
                    c.render.status, c.render.progress = "none", 0
            working = p.status in ("queued", "running")
            if working:
                p.status, p.error = "error", "Întrerupt la închiderea aplicației. Apasă Reia."
            if working:
                stuck = []  # analiza alege din nou clipurile și le randează ea
            if working or stuck:
                # continuăm singuri o dată; dacă tot aici se oprește, ceva din video doboară aplicația și nu intrăm în buclă
                if p.tries < 2:
                    p.tries += 1
                    if working:
                        todo.append(p.id)
                    if stuck:
                        renders.append((p.id, stuck))
                else:
                    text = "Aplicația s-a oprit de mai multe ori la acest video, cel mai probabil din lipsă de memorie. În Setări alege transcrierea Rapidă și o singură randare în paralel, apoi apasă Reia. Detalii în Setări, Diagnostic."
                    if working:
                        p.error = text
                    else:
                        p.notes = [*p.notes, text][-5:]
                try:
                    _write(p)
                except OSError as e:
                    log.warning("nu pot nota reluarea: %s", e)
            _cache[p.id] = p
            for x in (*f.parent.glob("export_*.zip"), *f.parent.glob("*.tmp"), *f.parent.glob("*.part.*"), *f.parent.glob("clips/*.part.*")):  # descărcări și scrieri întrerupte
                x.unlink(missing_ok=True)
        for d in PROJECTS.iterdir():  # resturi de la proiecte șterse sau încărcări întrerupte
            if d.is_dir() and _ID.match(d.name) and not (d / "project.json").exists():
                shutil.rmtree(d, ignore_errors=True)
    return todo, renders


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
