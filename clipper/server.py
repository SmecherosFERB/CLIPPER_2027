"""API HTTP + interfața web."""
from __future__ import annotations

import asyncio
import csv
import functools
import hashlib
import io
import ipaddress
import json
import logging
import os
import platform
import re
import secrets
import shutil
import tempfile
import time
import uuid
import zipfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, UploadFile, Form, File
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers

from . import __version__, config, download, jobs, lexicon as lx, llm, media, presets, report, store, transcribe
from .captions import FONT_INFO
from .models import Clip, Project, Recipe, Source, Word
from .render import preview as frame_preview
from .safe import FULL, explain, free_disk, need_disk, read_json, write_json

log = logging.getLogger("clipper")
VIDEO = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".ts", ".flv", ".wmv", ".mpg", ".mpeg", ".mts", ".3gp"}
MUSIC = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus"}
IMAGE = {".png", ".jpg", ".jpeg", ".webp"}

# -- evenimente live ---------------------------------------------------------

_subs: set[asyncio.Queue] = set()
_loop: asyncio.AbstractEventLoop | None = None


def summary(p: Project) -> dict:
    return dict(id=p.id, created=p.created, status=p.status, stage=p.stage, progress=p.progress, error=p.error,
                title=p.source.title or p.source.url, channel=p.source.channel, duration=p.source.duration,
                preview=p.source.preview, clips=len(p.clips), rendered=sum(c.render.status == "done" for c in p.clips),
                busy=sum(c.render.status in ("queued", "running") for c in p.clips), best=max((c.score for c in p.clips), default=0))


def _broadcast(kind: str, p: Project | None, pid: str) -> None:
    if not _loop or not _subs:
        return
    msg: dict[str, Any] = {"kind": kind, "id": pid}
    if p:
        msg["project"] = summary(p)
        msg["renders"] = {c.id: dict(c.render.model_dump(), dirty=c.dirty, rev=c.rev) for c in p.clips}
    data = json.dumps(msg)

    def push():
        for q in list(_subs):
            if q.qsize() >= 500:  # pagină adormită: păstrăm ce e mai nou
                q.get_nowait()
            q.put_nowait(data)
    try:
        _loop.call_soon_threadsafe(push)
    except RuntimeError:
        pass  # serverul se închide


@asynccontextmanager
async def lifespan(_: FastAPI):
    global _loop
    _loop = asyncio.get_running_loop()
    media.require_ffmpeg()
    shutil.rmtree(config.TMP, ignore_errors=True)  # încărcări rămase la jumătate
    before = tempfile.tempdir
    try:
        config.TMP.mkdir(exist_ok=True)
        tempfile.tempdir = str(config.TMP)
    except OSError as e:
        log.warning("folderul temporar: %s", e)
    waiting = store.load_all()
    store.on_change(_broadcast)
    jobs.resume(*waiting)
    jobs.resume_previews()
    lx.use_extra(config.load_settings().censor_words)
    yield
    tempfile.tempdir = before
    jobs.shutdown()


# -- acces -------------------------------------------------------------------

_basic = HTTPBasic(auto_error=False)
PASSWORD = os.environ.get("CLIPPER_PASSWORD", "")


def _local_name(host: str) -> bool:
    """IP, localhost sau un nume din rețeaua locală (fără punct, .local, .lan)."""
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return "." not in host or host.endswith((".local", ".lan", ".home", ".localhost"))


def guard(request: Request, cred: HTTPBasicCredentials | None = Depends(_basic)) -> None:
    # fără parolă, un domeniu străin care trimite spre 127.0.0.1 (DNS rebinding) nu primește nimic
    if not PASSWORD and not _local_name(request.url.hostname or "localhost"):
        raise HTTPException(403, "Pentru acces printr-un domeniu, pornește aplicația cu CLIPPER_PASSWORD.")
    if PASSWORD and not (cred and secrets.compare_digest(cred.password.encode(), PASSWORD.encode())):
        raise HTTPException(401, "Parolă necesară.", {"WWW-Authenticate": 'Basic realm="Clipper"'})
    # alte site-uri deschise în browser nu au voie să comande aplicația locală
    if request.method not in ("GET", "HEAD") and request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        raise HTTPException(403, "Cerere refuzată: vine de pe alt site.")


app = FastAPI(title="Clipper 2027", version=__version__, lifespan=lifespan, dependencies=[Depends(guard)])


class Fits:
    """Un fișier care nu încape e refuzat înainte să fie trimis, nu după o oră de încărcare."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] in ("POST", "PUT"):
            size = Headers(scope=scope).get("content-length", "")
            if size.isdigit() and int(size) > 2**20:
                try:  # se scrie o copie temporară, apoi la locul lui
                    need_disk(config.DATA, int(int(size) * 2.1) + 200 * 2**20, "acest fișier")
                except media.MediaError as e:
                    return await JSONResponse({"detail": str(e)}, 507, headers={"Connection": "close"})(scope, receive, send)
        await self.app(scope, receive, send)


app.add_middleware(Fits)


class Gate:
    """Parola se verifică înainte să fie citit ceva din cerere: altfel un străin ar putea umple discul cu un fișier refuzat abia la sfârșit."""

    def __init__(self, app):
        self.app = app
        self.slow = asyncio.Lock()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith(("/api", "/docs", "/redoc", "/openapi")):
            request = Request(scope)
            try:
                cred = None
                cred = await _basic(request)
                guard(request, cred)
            except HTTPException as e:
                if e.status_code == 401 and cred:
                    async with self.slow:  # parole greșite: cel mult două pe secundă, oricâte conexiuni ar fi
                        await asyncio.sleep(.5)
                return await JSONResponse({"detail": e.detail}, e.status_code, headers=dict(e.headers or {}) | {"Connection": "close"})(scope, receive, send)
        await self.app(scope, receive, send)


app.add_middleware(Gate)  # ultimul adăugat rulează primul


@app.exception_handler(media.MediaError)
async def _media_error(_, e):
    return JSONResponse({"detail": str(e)}, 400)


@app.exception_handler(OSError)
async def _disk_error(request: Request, e: OSError):
    text = explain(e)
    log.error("%s %s: %s", request.method, request.url.path, e, exc_info=None if text == FULL else e)
    return JSONResponse({"detail": text}, 507 if text == FULL else 500)


@app.exception_handler(KeyError)
async def _missing(request: Request, e: KeyError):
    if not e.args or e.args[0] not in request.path_params.values():  # nu un video sau clip șters, ci o greșeală de-a noastră
        return await _unknown(request, e)
    return JSONResponse({"detail": "Nu există (poate a fost șters)."}, 404)


@app.exception_handler(Exception)
async def _unknown(request: Request, e: Exception):
    log.error("%s %s", request.method, request.url.path, exc_info=e)
    text = explain(e)
    return JSONResponse({"detail": text}, 507 if text == FULL else 500)


@app.exception_handler(ValidationError)
async def _invalid(_, e: ValidationError):
    x = e.errors()[0]
    return JSONResponse({"detail": f"Valoare nepermisă la {'.'.join(map(str, x['loc']))}: {x['msg']}"}, 422)


# -- setări și opțiuni -------------------------------------------------------


def _public(s: config.Settings) -> dict:
    d = s.model_dump()
    d["llm_api_key"] = ""
    d["has_key"] = bool(s.llm_api_key)
    d["env_key"] = bool(os.environ.get("ANTHROPIC_API_KEY"))
    d["has_cookies"] = config.COOKIES.exists()
    return d


@functools.lru_cache(maxsize=1)
def _build() -> str:
    """Amprenta interfeței: o pagină rămasă deschisă peste o actualizare află că e veche."""
    try:
        return hashlib.sha256((config.STATIC / "index.html").read_bytes()).hexdigest()[:12]
    except OSError:
        return ""


@app.get("/api/boot")
def boot():
    s = config.load_settings()
    return dict(version=__version__, build=_build(), free=free_disk(config.DATA), settings=_public(s), defaults=Recipe().model_dump(), presets=presets.every(),
                fonts=[dict(name=n, file=f, line=k) for n, (f, k) in FONT_INFO.items()],
                library=library(), ai=llm.enabled(s), projects=[summary(p) for p in store.all_projects()])


@app.get("/api/health")
async def health():
    return dict(ok=True)


@app.get("/api/system")
def system():
    enc, _ = media.encoder_args(config.load_settings().encoder)
    return dict(encoder=enc, device=transcribe.device(), models=transcribe.model_names("ro"), models_en=transcribe.model_names("en"), data=str(config.DATA),
                versions=versions(), threads=os.cpu_count(),
                codecs=[c for c in ("h264", "hevc", "av1") if media.encoder_works("x264", c) or media.encoder_works(enc, c)])


def versions() -> dict[str, str]:
    return _versions() | {"yt-dlp": download.version()}  # se actualizează cât rulează aplicația


@functools.lru_cache(maxsize=1)
def _versions() -> dict[str, str]:
    from importlib.metadata import PackageNotFoundError, version
    out = {"Clipper": __version__, "ffmpeg": media.ffmpeg_version(), "Python": platform.python_version()}
    for name, pkg in (("yt-dlp", "yt-dlp"), ("faster-whisper", "faster-whisper"), ("CTranslate2", "ctranslate2"), ("ONNX Runtime", "onnxruntime"),
                      ("OpenCV", "opencv-python-headless"), ("NumPy", "numpy"), ("FastAPI", "fastapi")):
        try:
            out[name] = version(pkg)
        except PackageNotFoundError:
            pass
    return out


def _size(d: Path) -> int:
    total = 0
    for root, _, names in os.walk(d):
        for n in names:
            try:
                total += os.lstat(os.path.join(root, n)).st_size
            except OSError:
                pass  # șters între timp de o randare
    return total


@app.get("/api/report")
def get_report():
    return PlainTextResponse(report.text(versions(), transcribe.device()), headers={"Cache-Control": "no-store"})


@app.get("/api/storage")
def storage():
    ps = sorted(({"id": p.id, "title": p.source.title or p.source.url, "bytes": _size(store.folder(p.id))} for p in store.all_projects()), key=lambda x: -x["bytes"])
    return dict(projects=ps, models=_size(config.MODELS), library=_size(config.LIBRARY), free=free_disk(config.DATA))


class SettingsIn(BaseModel):
    values: dict[str, Any]


@app.put("/api/settings")
def put_settings(body: SettingsIn):
    cur = config.load_settings().model_dump()
    new = {k: v for k, v in body.values.items() if k in cur}
    if not new.get("llm_api_key"):
        new.pop("llm_api_key", None)  # câmp gol = păstrează cheia salvată
    if body.values.get("clear_key"):
        new["llm_api_key"] = ""
    if new.get("llm_provider") not in (None, cur["llm_provider"]) and "llm_api_key" not in new:
        new["llm_api_key"] = ""  # cheia unui furnizor nu se trimite niciodată altuia
    if new.get("llm_base_url") not in (None, cur["llm_base_url"]) and "llm_api_key" not in new:
        new["llm_api_key"] = ""
    s = config.Settings.model_validate(cur | new)
    config.save_settings(s)
    jobs.resize(s.render_workers)
    lx.use_extra(s.censor_words)
    return _public(s)


@app.post("/api/settings/test")
def test_ai():
    s = config.load_settings()
    if not llm.enabled(s):
        raise HTTPException(400, "Alege un furnizor AI și completează datele.")
    try:
        r = llm.ask(llm.COPY_SYSTEM, '<clip id="0">\nCum am economisit primii mei o mie de lei în trei luni.\n</clip>', llm.Copies, s)
    except llm.LLMError as e:
        raise HTTPException(400, str(e)) from None
    return dict(title=r.clips[0].title if r.clips else "")


@app.put("/api/cookies")
async def put_cookies(file: UploadFile = File(...)):
    raw = await file.read(3_000_000)
    if b"\t" not in raw or b"youtube" not in raw.lower() and b"# netscape" not in raw.lower():
        raise HTTPException(400, "Nu pare un fișier cookies.txt în format Netscape.")
    config.COOKIES.write_bytes(raw)
    try:
        config.COOKIES.chmod(0o600)
    except OSError:
        pass
    return dict(ok=True)


@app.delete("/api/cookies")
def del_cookies():
    config.COOKIES.unlink(missing_ok=True)
    return dict(ok=True)


@app.post("/api/recipe")
def check_recipe(raw: dict[str, Any]):
    """Rețeta ținută minte de browser, adusă la forma versiunii de acum."""
    return config.mend(raw).model_dump()


class PresetIn(BaseModel):
    name: str
    recipe: Recipe


@app.post("/api/presets")
def add_preset(body: PresetIn):
    try:
        pid = presets.save(body.name, body.recipe)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return dict(id=pid, presets=presets.every())


@app.delete("/api/presets/{pid}")
def del_preset(pid: str):
    presets.delete(pid)
    return dict(presets=presets.every())


def library() -> list[dict]:
    out = []
    for f in sorted(config.LIBRARY.glob("*.*"), key=lambda f: -f.stat().st_mtime):
        if f.suffix == ".json":
            continue
        try:
            name = json.loads(f.with_suffix(".json").read_text("utf-8"))["name"]
        except (OSError, ValueError, KeyError):
            name = f.name
        out.append(dict(id=f.stem, name=name, kind="music" if f.suffix in MUSIC else "image"))
    return out


@app.post("/api/library")
async def add_asset(file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in MUSIC | IMAGE:
        raise HTTPException(400, "Încarcă o imagine (PNG, JPG, WebP) sau o melodie (MP3, WAV, M4A, OGG, FLAC).")
    aid = uuid.uuid4().hex[:10]
    f = config.LIBRARY / f"{aid}{ext}"
    await _save(file, f, 200 * 2**20)
    write_json(f.with_suffix(".json"), {"name": Path(file.filename or aid).name[:120]})
    return dict(id=aid, library=library())


@app.get("/api/library/{aid}")
def get_asset(aid: str):
    f = _asset(aid)
    return FileResponse(f)


@app.delete("/api/library/{aid}")
def del_asset(aid: str):
    f = _asset(aid)
    f.with_suffix(".json").unlink(missing_ok=True)
    f.unlink()
    return dict(library=library())


def _asset(aid: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{10}", aid):
        raise KeyError(aid)
    f = next((x for x in config.LIBRARY.glob(f"{aid}.*") if x.suffix != ".json"), None)
    if not f:
        raise KeyError(aid)
    return f


async def _save(up: UploadFile, dst: Path, limit: int) -> None:
    n = 0
    try:
        with dst.open("wb") as o:
            while b := await up.read(4 * 2**20):
                n += len(b)
                if n > limit:
                    raise HTTPException(413, "Fișierul este prea mare.")
                await run_in_threadpool(o.write, b)
    except BaseException:
        dst.unlink(missing_ok=True)
        raise


# -- proiecte ----------------------------------------------------------------


class NewProjects(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=50)
    recipe: Recipe = Recipe()


@app.post("/api/projects")
def create(body: NewProjects):
    urls = list(dict.fromkeys(download.check_url(u) for u in body.urls if u.strip()))
    if not urls:
        raise HTTPException(400, "Pune cel puțin un link.")
    out = []
    for u in urls:
        p = Project(source=Source(kind="url", url=u, title=u), recipe=body.recipe)
        store.add(p)
        jobs.start(p.id)
        out.append(summary(p))
    return out


@app.post("/api/uploads")
async def upload(file: UploadFile = File(...), recipe: str = Form("{}")):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in VIDEO:
        raise HTTPException(400, f"Formatul „{ext or 'necunoscut'}” nu este acceptat. Folosește MP4, MOV, MKV sau WebM.")
    r = Recipe.model_validate_json(recipe)
    p = Project(source=Source(kind="file", file=f"source{ext}", title=Path(file.filename or "Video").stem[:200]), recipe=r)
    d = store.folder(p.id)
    d.mkdir(parents=True)
    try:
        await _save(file, d / f"source{ext}", 60 * 2**30)
        await run_in_threadpool(media.probe, d / f"source{ext}")
    except BaseException:
        shutil.rmtree(d, ignore_errors=True)
        raise
    store.add(p)
    jobs.start(p.id)
    return summary(p)


@app.get("/api/projects")
def projects():
    return [summary(p) for p in store.all_projects()]


@app.get("/api/projects/{pid}")
def project(pid: str):
    p = store.get(pid)
    d = store.folder(pid)
    out = p.model_dump()
    out["curve"] = read_json(d / "curve.json")
    return out


@app.delete("/api/projects/{pid}")
def remove(pid: str):
    store.get(pid)
    jobs.cancel(pid)
    jobs.cancel_preview(pid)
    store.delete(pid)
    return dict(ok=True)


class FindAgain(BaseModel):
    recipe: Recipe | None = None


@app.post("/api/projects/{pid}/start")
def start(pid: str, body: FindAgain):
    """Reia după o eroare sau caută din nou cu alte setări. Etapele deja făcute sunt refolosite."""
    p = store.get(pid)
    if p.status in ("queued", "running"):
        raise HTTPException(409, "Proiectul este deja în lucru.")
    if any(c.render.status in ("queued", "running") for c in p.clips):
        raise HTTPException(409, "Așteaptă să se termine randările sau oprește-le.")
    if body.recipe:
        with store.edit(pid) as q:
            q.recipe = body.recipe
    jobs.start(pid)
    return summary(store.get(pid))


@app.put("/api/projects/{pid}/recipe")
def set_recipe(pid: str, recipe: Recipe):
    """Schimbă aspectul tuturor clipurilor fără să caute din nou."""
    with store.edit(pid) as p:
        old = p.recipe.model_dump()
        p.recipe = recipe
        new = recipe.model_dump()
        if any(old[k] != new[k] for k in old if k not in ("find", "auto_render")):
            for c in p.clips:
                c.dirty = c.render.status in ("done", "running", "queued")
    return project(pid)


@app.post("/api/projects/{pid}/cancel")
def cancel(pid: str):
    store.get(pid)
    jobs.cancel(pid)
    with store.edit(pid) as p:
        if p.status == "queued":
            p.status = "cancelled"
        for c in p.clips:
            if c.render.status == "queued":
                c.render.status = "none"
    return dict(ok=True)


class RenderIn(BaseModel):
    ids: list[str] | None = None  # None = toate cele nerandate sau modificate


@app.post("/api/projects/{pid}/render")
def render_clips(pid: str, body: RenderIn):
    p = store.get(pid)
    ids = body.ids if body.ids is not None else [c.id for c in p.clips if c.dirty or c.render.status != "done"]
    jobs.queue_render(pid, ids)
    return dict(ids=ids)


# -- clipuri -----------------------------------------------------------------


class ClipPatch(BaseModel):
    start: float | None = Field(None, ge=0)
    end: float | None = Field(None, gt=0)
    title: str | None = Field(None, max_length=300)
    description: str | None = Field(None, max_length=5000)
    hashtags: list[str] | None = None
    words: list[Word] | None = None
    overrides: dict[str, dict[str, Any]] | None = None


def _clip(p: Project, cid: str) -> Clip:
    c = next((c for c in p.clips if c.id == cid), None)
    if not c:
        raise KeyError(cid)
    return c


def _bounds(p: Project, a: float, b: float) -> tuple[float, float]:
    a, b = round(max(0, a), 3), round(min(b, p.source.duration or b), 3)
    if b - a < 1:
        raise HTTPException(400, "Clipul trebuie să aibă cel puțin o secundă.")
    if b - a > 900:
        raise HTTPException(400, "Un clip poate avea cel mult 15 minute.")
    return a, b


@app.patch("/api/projects/{pid}/clips/{cid}")
def patch_clip(pid: str, cid: str, body: ClipPatch):
    p = store.get(pid)
    c = _clip(p, cid)
    words = body.words
    rough: list[tuple[float, float]] = []
    a, b = _bounds(p, c.start if body.start is None else body.start, c.end if body.end is None else body.end)
    if (a, b) != (c.start, c.end) and words is None:
        # textul nou doar pentru bucata adăugată: corecturile făcute de utilizator rămân
        mine = [w for w in c.words if a - .05 <= (w.s + w.e) / 2 <= b + .05]
        head, ok = jobs.clip_words(pid, a, c.start) if a < c.start - .15 else ([], True)
        rough += [] if ok else [(a, c.start)]
        tail, ok = jobs.clip_words(pid, c.end, b, wait=not rough) if b > c.end + .15 else ([], True)
        rough += [] if ok else [(c.end, b)]
        lo, hi = (mine[0].s, mine[-1].e) if mine else (b, a)
        words = [w for w in head if (w.s + w.e) / 2 < lo] + mine + [w for w in tail if (w.s + w.e) / 2 > hi]
    with store.edit(pid) as q:
        c = _clip(q, cid)
        before = (c.start, c.end, c.title, [w.model_dump() for w in c.words], c.overrides)
        c.start, c.end = a, b
        if words is not None:
            c.words = sorted((w for w in words if w.e > w.s and w.t.strip() and w.e > a and w.s < b), key=lambda w: w.s)
        if body.title is not None:
            c.title = body.title
        if body.description is not None:
            c.description = body.description
        if body.hashtags is not None:
            c.hashtags = [re.sub(r"[#\s]", "", h)[:60] for h in body.hashtags if h.strip("# ")][:30]
        if body.overrides is not None:
            trial = c.model_copy(update=dict(overrides=body.overrides))
            trial.recipe(q.recipe)  # respinge valori invalide înainte de salvare
            c.overrides = body.overrides
        after = (c.start, c.end, c.title, [w.model_dump() for w in c.words], c.overrides)
        if before != after and c.render.status != "none":
            c.dirty = True
        out = c.model_dump()
    for part in rough:
        jobs.refine_later(pid, cid, *part)
    return out


class NewClip(BaseModel):
    start: float = Field(ge=0)
    end: float


@app.post("/api/projects/{pid}/clips")
def add_clip(pid: str, body: NewClip):
    from .finder import make_tags, make_title
    p = store.get(pid)
    if p.status != "ready":
        raise HTTPException(409, "Așteaptă să se termine analiza.")
    a, b = _bounds(p, body.start, body.end)
    words, refined = jobs.clip_words(pid, a, b)
    raw = [[w.s, w.e, w.t] for w in words]
    c = Clip(start=a, end=b, words=words, refined=refined, manual=True, title=make_title(raw),
             hashtags=make_tags(raw, jobs.genre_of(p)) if raw else [])
    try:
        media.thumbnail(store.folder(pid) / p.source.file, a + min(1.5, (b - a) / 3), store.folder(pid) / f"thumb_{c.id}.jpg")
    except media.MediaError:
        pass
    with store.edit(pid) as q:
        q.clips.append(c)
    if words and not refined:
        jobs.refine_later(pid, c.id, a, b)
    return c.model_dump()


@app.delete("/api/projects/{pid}/clips/{cid}")
def del_clip(pid: str, cid: str):
    with store.edit(pid) as p:
        c = _clip(p, cid)
        if c.render.status == "running":
            raise HTTPException(409, "Clipul se randează acum. Oprește randarea întâi.")
        p.clips.remove(c)
    d = store.folder(pid)
    for f in (d / "clips" / f"{cid}.mp4", d / "clips" / f"{cid}.srt", d / f"thumb_{cid}.jpg"):
        f.unlink(missing_ok=True)
    return dict(ok=True)


@app.get("/api/projects/{pid}/clips/{cid}/plan")
def clip_plan(pid: str, cid: str):
    p = store.get(pid)
    c = _clip(p, cid)
    return frame_preview(store.folder(pid), p.source, c, c.recipe(p.recipe), jobs.genre_of(p))


# -- fișiere -----------------------------------------------------------------


@app.get("/api/projects/{pid}/source")
def source(pid: str):
    p = store.get(pid)
    return _file(store.folder(pid) / (p.source.preview or p.source.file or "-"), cache=True)


@app.get("/api/projects/{pid}/poster")
def poster(pid: str):
    return _file(store.folder(pid) / "poster.jpg", cache=True)


@app.get("/api/projects/{pid}/clips/{cid}/thumb")
def thumb(pid: str, cid: str):
    _clip(store.get(pid), cid)
    return _file(store.folder(pid) / f"thumb_{cid}.jpg")


@app.get("/api/projects/{pid}/clips/{cid}/video")
def clip_video(pid: str, cid: str, download: bool = False):
    c = _clip(store.get(pid), cid)
    p = store.get(pid)
    return _file(store.folder(pid) / "clips" / f"{cid}.mp4", file_name(p, c) + ".mp4" if download else None)


@app.get("/api/projects/{pid}/clips/{cid}/srt")
def clip_srt(pid: str, cid: str):
    c = _clip(store.get(pid), cid)
    return _file(store.folder(pid) / "clips" / f"{cid}.srt", _name(c) + ".srt")


def _file(f: Path, name: str | None = None, cache: bool = False) -> FileResponse:
    if not f.is_file():
        raise HTTPException(404, "Fișierul nu există încă.")
    return FileResponse(f, filename=name, headers={"Cache-Control": "private, max-age=3600" if cache else "no-cache"})


def _name(c: Clip) -> str:
    t = re.sub(r"[^\w\s-]", "", c.title, flags=re.U).strip()
    return (re.sub(r"\s+", "_", t)[:60] or f"clip_{c.id}")


def file_name(p: Project, c: Clip, nr: int = 0) -> str:
    """Numele fișierului după șablonul din Export."""
    def clean(t: str, most: int = 60) -> str:
        return re.sub(r"[\s_]+", "_", re.sub(r"[^\w\s-]", "", t, flags=re.U).strip())[:most].strip("_-")
    nr = nr or next((i for i, x in enumerate(p.clips, 1) if x.id == c.id), 1)
    vals = {"nr": f"{nr:02d}", "titlu": _name(c), "scor": str(c.score), "sursa": clean(p.source.title) or "video", "data": time.strftime("%Y-%m-%d", time.localtime(p.created))}
    t = re.sub(r"\{(\w+)\}", lambda m: vals.get(m[1], ""), c.recipe(p.recipe).export.name)
    return clean(t.replace("/", "_"), 120) or f"clip_{c.id}"


def caption_text(p: Project, c: Clip) -> str:
    r = c.recipe(p.recipe)
    tags = " ".join("#" + h for h in c.hashtags)
    return "\n\n".join(x for x in (r.brand.disclosure.strip(), c.title, c.description, tags) if x)


@app.get("/api/projects/{pid}/zip")
def zip_all(pid: str, ids: str = ""):
    p = store.get(pid)
    want = set(ids.split(",")) if ids else None
    clips = [c for c in p.clips if c.render.file and (want is None or c.id in want)]
    if not clips:
        raise HTTPException(400, "Niciun clip randat încă.")
    d = store.folder(pid)
    tmp = d / f"export_{uuid.uuid4().hex[:6]}.zip"
    used: set[str] = set()
    rows = io.StringIO()
    w = csv.writer(rows)
    w.writerow(["fisier", "scor", "start_s", "final_s", "titlu", "descriere", "hashtaguri", "sursa"])
    need_disk(d, sum(c.render.size or 0 for c in clips) + 50 * 2**20, "arhiva ZIP")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        for i, c in enumerate(clips, 1):
            ex = c.recipe(p.recipe).export
            base = file_name(p, c, i)
            while base in used:  # un șablon fără {nr} poate da același nume la două clipuri
                base = f"{base}_{i}"
            used.add(base)
            f = d / "clips" / c.render.file
            if not f.exists():
                continue
            z.write(f, base + ".mp4")
            srt = d / "clips" / f"{c.id}.srt"
            if ex.srt and srt.exists():
                z.write(srt, base + ".srt")
            if ex.txt:
                z.writestr(base + ".txt", caption_text(p, c))
            # formulele nu trebuie să ruleze când fișierul e deschis în Excel
            safe = ["'" + x if x[:1] in "=+-@" else x for x in (c.title, c.description)]
            w.writerow([base + ".mp4", c.score, c.start, c.end, *safe, " ".join("#" + h for h in c.hashtags), p.source.url])
        z.writestr("clipuri.csv", "\ufeff" + rows.getvalue())
    name = re.sub(r"[^\w-]+", "_", p.source.title)[:50].strip("_") or "clipuri"
    return FileResponse(tmp, filename=f"{name}.zip", background=BackgroundTask(lambda: tmp.unlink(missing_ok=True)))


@app.get("/api/events")
async def events(request: Request):
    q: asyncio.Queue = asyncio.Queue()

    async def gen():
        _subs.add(q)  # aici, ca o conexiune închisă înainte să înceapă să nu rămână în listă
        try:
            yield "retry: 1500\n\n"
            while not await request.is_disconnected():
                try:
                    yield f"data: {await asyncio.wait_for(q.get(), 15)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            _subs.discard(q)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class Web(StaticFiles):
    """După o actualizare, pagina se cere mereu din nou; fișierele cu amprentă în nume nu se schimbă niciodată."""

    def file_response(self, full_path, *a, **k):
        r = super().file_response(full_path, *a, **k)
        fixed = Path(full_path).parent.name in ("assets", "fonts")
        r.headers["Cache-Control"] = "public, max-age=31536000, immutable" if fixed else "no-cache"
        return r


app.mount("/fonts", Web(directory=config.FONTS), name="fonts")
if (config.STATIC / "index.html").exists():
    app.mount("/", Web(directory=config.STATIC, html=True), name="web")
