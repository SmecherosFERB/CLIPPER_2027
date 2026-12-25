"""HTTP API + web interface."""
from __future__ import annotations

import asyncio
import csv
import functools
import hashlib
import io
import ipaddress
import json
import logging
import mimetypes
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
from typing import Any, Literal
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers

from . import (
    __version__,
    brain,
    bumper,
    channels,
    config,
    crowd,
    deliver,
    download,
    effects,
    fonts,
    inserts,
    jobs,
    llm,
    look,
    media,
    parts,
    presets,
    report,
    store,
    transcribe,
    transcript,
    translate,
)
from . import lexicon as lx
from .annotate import EMOJI
from .edl import edl
from .models import Clip, Insert, Note, Project, Recipe, Scene, Source, Word
from .render import preview as frame_preview
from .render import timeline
from .safe import FULL, explain, free_disk, need_disk, read_json, write_json

log = logging.getLogger("clipper")
# Windows takes these from its registry, which may lack them or have them wrong (a .js that is "text/plain" leaves the page blank)
for _ext, _kind in {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".webp": "image/webp", ".png": "image/png", ".jpg": "image/jpeg", ".json": "application/json",
                    ".ttf": "font/ttf", ".otf": "font/otf", ".woff2": "font/woff2", ".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4"}.items():
    mimetypes.add_type(_kind, _ext)

VIDEO = inserts.VIDEO
MUSIC = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".opus"}
IMAGE = {".png", ".jpg", ".jpeg", ".webp"}
LUT = {".cube"}

# -- live events ---------------------------------------------------------------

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
            if q.qsize() >= 500:  # sleeping page: keep the newest
                q.get_nowait()
            q.put_nowait(data)
    try:
        _loop.call_soon_threadsafe(push)
    except RuntimeError:
        pass  # the server is shutting down


@asynccontextmanager
async def lifespan(_: FastAPI):
    global _loop
    _loop = asyncio.get_running_loop()
    media.require_ffmpeg()
    shutil.rmtree(config.TMP, ignore_errors=True)  # uploads left halfway
    before = tempfile.tempdir
    try:
        config.TMP.mkdir(exist_ok=True)
        tempfile.tempdir = str(config.TMP)
    except OSError as e:
        log.warning("temporary folder: %s", e)
    waiting = store.load_all()
    store.on_change(_broadcast)
    store.on_change(deliver.heard)
    jobs.resume(*waiting)
    jobs.resume_previews()
    channels.watch()
    lx.use_extra(config.load_settings().censor_words)
    yield
    tempfile.tempdir = before
    channels.rest()
    jobs.shutdown()


# -- access --------------------------------------------------------------------

_basic = HTTPBasic(auto_error=False)
PASSWORD = os.environ.get("CLIPPER_PASSWORD", "")


def _local_name(host: str) -> bool:
    """An IP, localhost or a local network name (no dot, .local, .lan)."""
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return "." not in host or host.endswith((".local", ".lan", ".home", ".localhost"))


def guard(request: Request, cred: HTTPBasicCredentials | None = Depends(_basic)) -> None:
    # without a password, a foreign domain pointing to 127.0.0.1 (DNS rebinding) gets nothing
    if not PASSWORD and not _local_name(request.url.hostname or "localhost"):
        raise HTTPException(403, "To use the app through a domain, start it with CLIPPER_PASSWORD.")
    if PASSWORD and not (cred and secrets.compare_digest(cred.password.encode(), PASSWORD.encode())):
        raise HTTPException(401, "Password required.", {"WWW-Authenticate": 'Basic realm="Clipper"'})
    # other sites open in the browser may not control the local app
    if request.method not in ("GET", "HEAD") and request.headers.get("sec-fetch-site") in ("cross-site", "same-site"):
        raise HTTPException(403, "Request refused: it comes from another site.")


app = FastAPI(title="Clipper 2027", version=__version__, lifespan=lifespan, dependencies=[Depends(guard)])


class Fits:
    """A file that does not fit is refused before it is sent, not after an hour of uploading."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] in ("POST", "PUT"):
            size = Headers(scope=scope).get("content-length", "")
            if size.isdigit() and int(size) > 2**20:
                try:  # a temporary copy is written first, then moved into place
                    need_disk(config.DATA, int(int(size) * 2.1) + 200 * 2**20, "this file")
                except media.MediaError as e:
                    return await JSONResponse({"detail": str(e)}, 507, headers={"Connection": "close"})(scope, receive, send)
        await self.app(scope, receive, send)


app.add_middleware(Fits)


class Gate:
    """The password is checked before anything is read from the request: otherwise a stranger could fill the disk with a file refused only at the end."""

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
                    async with self.slow:  # wrong passwords: two per second at most, however many connections there are
                        await asyncio.sleep(.5)
                return await JSONResponse({"detail": e.detail}, e.status_code, headers=dict(e.headers or {}) | {"Connection": "close"})(scope, receive, send)
        await self.app(scope, receive, send)


app.add_middleware(Gate)  # the last one added runs first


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
    if not e.args or e.args[0] not in request.path_params.values():  # not a deleted video or clip, but a mistake of ours
        return await _unknown(request, e)
    return JSONResponse({"detail": "Not found (it may have been deleted)."}, 404)


@app.exception_handler(Exception)
async def _unknown(request: Request, e: Exception):
    log.error("%s %s", request.method, request.url.path, exc_info=e)
    text = explain(e)
    return JSONResponse({"detail": text}, 507 if text == FULL else 500)


@app.exception_handler(ValidationError)
async def _invalid(_, e: ValidationError):
    x = e.errors()[0]
    return JSONResponse({"detail": f"Value not allowed at {'.'.join(map(str, x['loc']))}: {x['msg']}"}, 422)


# -- settings and options --------------------------------------------------------


def _public(s: config.Settings) -> dict:
    d = s.model_dump()
    d["llm_api_key"] = ""
    d["has_key"] = bool(s.llm_api_key)
    d["env_key"] = bool(os.environ.get("ANTHROPIC_API_KEY"))
    d["has_cookies"] = config.COOKIES.exists()
    return d


@functools.lru_cache(maxsize=1)
def _build() -> str:
    """Fingerprint of the interface: a page left open across an update learns that it is old."""
    try:
        return hashlib.sha256((config.STATIC / "index.html").read_bytes()).hexdigest()[:12]
    except OSError:
        return ""


@app.get("/api/boot")
def boot():
    s = config.load_settings()
    return dict(version=__version__, build=_build(), free=free_disk(config.DATA), settings=_public(s), defaults=Recipe().model_dump(), presets=presets.every(), languages=translate.LANGUAGES,
                fonts=list(fonts.every().values()),
                library=library(), ai=llm.enabled(s), projects=[summary(p) for p in store.all_projects()])


@app.get("/api/health")
async def health():
    return dict(ok=True)


@app.get("/api/system")
def system():
    enc, _ = media.encoder_args(config.load_settings().encoder)
    return dict(encoder=enc, device=transcribe.device(), models=transcribe.model_names("ro"), models_en=transcribe.model_names("en"), data=str(config.DATA),
                versions=versions(), threads=os.cpu_count(), local=brain.ready(), local_busy=brain._getting.is_set(),
                codecs=[c for c in ("h264", "hevc", "av1") if media.encoder_works("x264", c) or media.encoder_works(enc, c)])


@app.post("/api/models")
def get_models():
    """Downloads the small models now, for example before going offline."""
    return dict(started=brain.fetch_all())


def versions() -> dict[str, str]:
    return _versions() | {"yt-dlp": download.version()}  # updated while the app is running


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
                pass  # deleted meanwhile by a render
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
        new.pop("llm_api_key", None)  # empty field = keep the saved key
    if body.values.get("clear_key"):
        new["llm_api_key"] = ""
    if new.get("llm_provider") not in (None, cur["llm_provider"]) and "llm_api_key" not in new:
        new["llm_api_key"] = ""  # one provider's key is never sent to another
    if new.get("llm_base_url") not in (None, cur["llm_base_url"]) and "llm_api_key" not in new:
        new["llm_api_key"] = ""
    for k, check in (("out_folder", deliver.check_folder), ("webhook", deliver.check_address)):
        if k in new:
            new[k] = str(new[k] or "").strip()
            if new[k] and new[k] != cur[k]:
                check(new[k])
    s = config.Settings.model_validate(cur | new)
    config.save_settings(s)
    jobs.resize(s.render_workers)
    lx.use_extra(s.censor_words)
    return _public(s)


class Message(BaseModel):
    url: str = Field(max_length=1000)


@app.post("/api/settings/message")
def test_message(body: Message):
    deliver.send(body.url.strip(), "Clipper can reach you here", "You get a message like this one when clips are ready.", event="test")
    return dict(ok=True)


@app.post("/api/settings/test")
def test_ai():
    s = config.load_settings()
    if not llm.enabled(s):
        raise HTTPException(400, "Choose an AI provider and fill in the details.")
    try:
        r = llm.ask(llm.COPY_SYSTEM, '<clip id="0">\nHow I saved my first thousand dollars in three months.\n</clip>', llm.Copies, s)
    except llm.LLMError as e:
        raise HTTPException(400, str(e)) from None
    return dict(title=r.clips[0].title if r.clips else "")


@app.put("/api/cookies")
async def put_cookies(file: UploadFile = File(...)):
    raw = await file.read(3_000_000)
    if b"\t" not in raw or (b"youtube" not in raw.lower() and b"# netscape" not in raw.lower()):
        raise HTTPException(400, "This does not look like a cookies.txt file in Netscape format.")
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
    """The recipe remembered by the browser, converted to the current version."""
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
        out.append(dict(id=f.stem, name=name, kind="music" if f.suffix in MUSIC else "lut" if f.suffix in LUT else "video" if f.suffix in VIDEO else "image"))
    return out


@app.post("/api/library")
async def add_asset(file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in MUSIC | IMAGE | LUT | VIDEO:
        raise HTTPException(400, "Upload an image (PNG, JPG, WebP), a song (MP3, WAV, M4A, OGG, FLAC), a video (MP4, MOV, WebM) or a LUT (CUBE).")
    aid = uuid.uuid4().hex[:10]
    f = config.LIBRARY / f"{aid}{ext}"
    await _save(file, f, (10 if ext in LUT else 200) * 2**20)
    if ext in LUT:
        try:
            await run_in_threadpool(look.read_cube, f)
        except look.BadLut as e:
            f.unlink(missing_ok=True)
            raise HTTPException(400, str(e)) from None
    if ext in VIDEO:
        try:
            if (await run_in_threadpool(media.probe, f))["duration"] > 601:
                raise media.MediaError("A video in the library can be at most 10 minutes long.")
        except media.MediaError as e:
            f.unlink(missing_ok=True)
            raise HTTPException(400, str(e)) from None
    write_json(f.with_suffix(".json"), {"name": Path(file.filename or aid).name[:120]})
    return dict(id=aid, library=library())


@app.get("/api/library/{aid}")
def get_asset(aid: str):
    f = _asset(aid)
    return FileResponse(f)


@app.get("/api/library/{aid}/view")
def view_asset(aid: str):
    """The same thing, in a form every browser shows."""
    return FileResponse(bumper.viewable(_asset(aid)), headers={"Cache-Control": "private, max-age=3600"})


@app.delete("/api/library/{aid}")
def del_asset(aid: str):
    f = _asset(aid)
    f.with_suffix(".json").unlink(missing_ok=True)
    f.unlink()
    bumper.forget(aid)
    return dict(library=library())


@app.post("/api/fonts")
async def add_font(file: UploadFile = File(...)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in (".ttf", ".otf"):
        raise HTTPException(400, "Upload a TTF or OTF font. WOFF files are for websites; the same font usually exists as TTF.")
    tmp = config.TMP / f"font_{uuid.uuid4().hex}{ext}"
    await _save(file, tmp, 30 * 2**20)
    try:
        name = await run_in_threadpool(fonts.add, tmp, ext)
    except fonts.BadFont as e:
        raise HTTPException(400, str(e)) from None
    finally:
        tmp.unlink(missing_ok=True)
    return dict(name=name, fonts=list(fonts.every().values()))


@app.get("/api/fonts/{name}")
def get_font(name: str):
    return _file(_my_font(name), cache=True)


@app.delete("/api/fonts/{name}")
def del_font(name: str):
    _my_font(name).unlink()
    return dict(fonts=list(fonts.every().values()))


def _my_font(name: str) -> Path:
    f = fonts.MINE / name
    if not re.fullmatch(r"my-[a-f0-9]{8}\.(ttf|otf)", name) or not f.is_file():
        raise KeyError(name)
    return f


@app.get("/api/sfx/{kind}")
def hear_effect(kind: str):
    if kind not in ("whoosh", "pop", "click", "ding"):
        raise KeyError(kind)
    f = effects.track(kind, [.25], 1.2, .6, config.TMP / f"sfx_{uuid.uuid4().hex}.wav")
    return Response(f.read_bytes(), media_type="audio/wav", background=BackgroundTask(f.unlink, missing_ok=True))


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
                    raise HTTPException(413, "The file is too large.")
                await run_in_threadpool(o.write, b)
    except BaseException:
        dst.unlink(missing_ok=True)
        raise


# -- projects --------------------------------------------------------------------


class NewProjects(BaseModel):
    urls: list[str] = Field(min_length=1, max_length=50)
    recipe: Recipe = Recipe()
    titles: dict[str, str] = {}  # known already when the videos are chosen from a channel


@app.post("/api/projects")
def create(body: NewProjects):
    urls = list(dict.fromkeys(download.check_url(u) for u in body.urls if u.strip()))
    if not urls:
        raise HTTPException(400, "Add at least one link.")
    return [summary(channels.begin(u, body.titles.get(u, "")[:300], body.recipe)) for u in urls]


# -- channels and playlists ------------------------------------------------------


class Links(BaseModel):
    urls: list[str] = Field(max_length=50)


@app.post("/api/links")
def sort_links(body: Links):
    """Which links are videos and which are channels or playlists to choose from."""
    urls = list(dict.fromkeys(download.check_url(u) for u in body.urls if u.strip()))
    lists = [x for u in urls if (x := channels.page(u))]
    return dict(videos=[u for u in urls if not channels.page(u)], lists=list(dict.fromkeys(lists)))


class Link(BaseModel):
    url: str


class Shelf(Link):
    shelf: bool = False  # chosen from those of a channel already shown


@app.post("/api/listing")
def listing(body: Shelf):
    url = download.check_url(body.url)
    where = channels.page(url) or url
    try:
        got = download.listing(where, empty=body.shelf)
    except media.MediaError as e:
        if not (body.shelf and channels.shelves(where)):
            raise
        log.info("nothing to show at %s: %s", where, e)  # a channel without shorts: its other shelves can still be opened
        got = dict(title="", url=where, videos=[])
    have = {p.source.url: p.id for p in store.all_projects()}
    for v in got["videos"]:
        v["project"] = have.get(v["url"], "")
    return got | dict(shelves=channels.shelves(where), follow=next((f.id for f in channels.every() if f.url == got["url"]), ""))


class NewFollow(BaseModel):
    url: str
    recipe: Recipe = Recipe()
    every: int = Field(6, ge=1, le=168)
    most: int = Field(2, ge=1, le=10)
    min_minutes: float = Field(3, ge=0, le=600)
    words: str = Field("", max_length=300)


class FollowEdit(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=200)
    recipe: Recipe | None = None
    every: int | None = Field(None, ge=1, le=168)
    most: int | None = Field(None, ge=1, le=10)
    min_minutes: float | None = Field(None, ge=0, le=600)
    words: str | None = Field(None, max_length=300)
    paused: bool | None = None


def _follow(f: channels.Follow) -> dict:
    return f.model_dump(exclude={"seen"})


@app.get("/api/follows")
def follows():
    return [_follow(f) for f in channels.every()]


@app.post("/api/follows")
def follow(body: NewFollow):
    return _follow(channels.add(body.url, body.recipe, every=body.every, most=body.most, min_minutes=body.min_minutes, words=body.words))


@app.patch("/api/follows/{fid}")
def edit_follow(fid: str, body: FollowEdit):
    return _follow(channels.edit(fid, **{k: getattr(body, k) for k in body.model_fields_set if getattr(body, k) is not None}))


@app.delete("/api/follows/{fid}")
def unfollow(fid: str):
    channels.remove(fid)
    return follows()


@app.post("/api/follows/{fid}/check")
def check_follow(fid: str):
    n = channels.check(fid)
    return dict(new=n, follow=_follow(channels.get(fid)))


# -- one project -----------------------------------------------------------------


@app.post("/api/uploads")
async def upload(file: UploadFile = File(...), recipe: str = Form("{}")):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in VIDEO | MUSIC:
        raise HTTPException(400, f"The format \"{ext or 'unknown'}\" is not supported. Use MP4, MOV, MKV or WebM, or a sound file such as MP3.")
    r = Recipe.model_validate_json(recipe)
    p = Project(source=Source(kind="file", file=f"source{ext}", title=Path(file.filename or "Video").stem[:200]), recipe=r)
    d = store.folder(p.id)
    d.mkdir(parents=True)
    try:
        await _save(file, d / f"source{ext}", 60 * 2**30)
        await run_in_threadpool(media.probe, d / f"source{ext}", True)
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
    for x, c in zip(out["clips"], p.clips):
        x["post"] = _post(p, c)
    return out


def _post(p: Project, c: Clip) -> dict:
    """The title and the description to copy, in the language of the subtitles."""
    c = deliver.published(p, c)
    return dict(title=c.title, description=c.description)


@app.delete("/api/projects/{pid}")
def remove(pid: str):
    store.get(pid)
    jobs.cancel(pid)
    jobs.cancel_preview(pid)
    store.delete(pid)
    return dict(ok=True)


class Rename(BaseModel):
    title: str = Field(max_length=200)


@app.patch("/api/projects/{pid}")
def rename(pid: str, body: Rename):
    title = " ".join(body.title.split())
    if not title:
        raise HTTPException(400, "Give the video a name.")
    store.get(pid)
    with store.edit(pid) as p:
        p.source.title = title
    return summary(store.get(pid))


class FindAgain(BaseModel):
    recipe: Recipe | None = None


@app.post("/api/projects/{pid}/start")
def start(pid: str, body: FindAgain):
    """Resumes after an error or searches again with other settings. Finished stages are reused."""
    p = store.get(pid)
    if p.status in ("queued", "running"):
        raise HTTPException(409, "The project is already being processed.")
    if any(c.render.status in ("queued", "running") for c in p.clips):
        raise HTTPException(409, "Wait for the renders to finish or stop them.")
    if body.recipe:
        with store.edit(pid) as q:
            q.recipe = body.recipe
    jobs.start(pid)
    return summary(store.get(pid))


@app.put("/api/projects/{pid}/recipe")
def set_recipe(pid: str, recipe: Recipe):
    """Changes the look of all clips without searching again."""
    with store.edit(pid) as p:
        old = p.recipe.model_dump()
        p.recipe = recipe
        new = recipe.model_dump()
        for x in (old["export"], new["export"]):  # nothing of these is inside the video
            for k in ("footer", "name", "srt", "txt"):
                x.pop(k)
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
    ids: list[str] | None = None  # None = everything not rendered or changed


@app.post("/api/projects/{pid}/render")
def render_clips(pid: str, body: RenderIn):
    p = store.get(pid)
    ids = body.ids if body.ids is not None else [c.id for c in p.clips if c.dirty or c.render.status != "done"]
    jobs.queue_render(pid, ids)
    return dict(ids=ids)


class JoinIn(BaseModel):
    ids: list[str] = Field(min_length=2, max_length=100)


@app.post("/api/projects/{pid}/join")
def join_clips(pid: str, body: JoinIn):
    """The rendered clips one after another, in the given order, as a single video."""
    p = store.get(pid)
    d = store.folder(pid)
    clips = [_clip(p, x) for x in body.ids]
    files = [d / "clips" / c.render.file for c in clips]
    if any(not c.render.file or not f.is_file() for c, f in zip(clips, files)):
        raise HTTPException(409, "Render all the selected clips first.")
    info = [media.probe(f) for f in files]
    if len({(i["width"], i["height"], i["vcodec"], round(i["fps"], 2)) for i in info}) > 1:
        raise HTTPException(409, "The selected clips do not have the same format. Render them again with the same picture settings, then join them.")
    need_disk(d, sum(2 * f.stat().st_size for f in files), "the joined video")
    ex = p.recipe.export
    _, enc = media.encoder_args(config.load_settings().encoder, {"hevc": "hevc", "av1": "av1"}.get(info[0]["vcodec"], "h264"), ex.quality)
    bumper.join(files, d / "joined.mp4", info[0]["fps"], enc, ex.audio_kbps)
    return dict(url=f"/api/projects/{pid}/joined?v={int(time.time())}", duration=round(sum(i["duration"] for i in info), 1))


@app.get("/api/projects/{pid}/joined")
def joined(pid: str):
    p = store.get(pid)
    return _file(store.folder(pid) / "joined.mp4", Path(_source_name(p)).stem + "_joined.mp4")


# -- clips -----------------------------------------------------------------------


class ClipPatch(BaseModel):
    start: float | None = Field(None, ge=0)
    end: float | None = Field(None, gt=0)
    title: str | None = Field(None, max_length=300)
    description: str | None = Field(None, max_length=5000)
    hashtags: list[str] | None = None
    words: list[Word] | None = None
    lines: dict[str, str] | None = Field(None, max_length=2000)
    inserts: list[Insert] | None = Field(None, max_length=60)
    notes: list[Note] | None = Field(None, max_length=60)
    scenes: list[Scene] | None = Field(None, max_length=60)
    overrides: dict[str, dict[str, Any]] | None = None


def _clip(p: Project, cid: str) -> Clip:
    c = next((c for c in p.clips if c.id == cid), None)
    if not c:
        raise KeyError(cid)
    return c


def _bounds(p: Project, a: float, b: float) -> tuple[float, float]:
    a, b = round(max(0, a), 3), round(min(b, p.source.duration or b), 3)
    if b - a < 1:
        raise HTTPException(400, "A clip must be at least one second long.")
    if b - a > 900:
        raise HTTPException(400, "A clip can be at most 15 minutes long.")
    return a, b


@app.patch("/api/projects/{pid}/clips/{cid}")
def patch_clip(pid: str, cid: str, body: ClipPatch):
    p = store.get(pid)
    c = _clip(p, cid)
    words = body.words
    rough: list[tuple[float, float]] = []
    a, b = _bounds(p, c.start if body.start is None else body.start, c.end if body.end is None else body.end)
    if (a, b) != (c.start, c.end) and words is None:
        # new text only for the added part: corrections made by the user stay
        mine = [w for w in c.words if a - .05 <= (w.s + w.e) / 2 <= b + .05]
        head, ok = jobs.clip_words(pid, a, c.start) if a < c.start - .15 else ([], True)
        rough += [] if ok else [(a, c.start)]
        tail, ok = jobs.clip_words(pid, c.end, b, wait=not rough) if b > c.end + .15 else ([], True)
        rough += [] if ok else [(c.end, b)]
        lo, hi = (mine[0].s, mine[-1].e) if mine else (b, a)
        words = [w for w in head if (w.s + w.e) / 2 < lo] + mine + [w for w in tail if (w.s + w.e) / 2 > hi]
    with store.edit(pid) as q:
        c = _clip(q, cid)
        before = (c.start, c.end, c.title, [w.model_dump() for w in c.words], c.lines, c.inserts, c.notes, c.scenes, c.overrides)
        c.start, c.end = a, b
        if words is not None:
            c.words = sorted((w for w in words if w.e > w.s and w.t.strip() and w.e > a and w.s < b), key=lambda w: w.s)
        if body.title is not None:
            c.title = body.title
        if body.description is not None:
            c.description = body.description
        if body.hashtags is not None:
            c.hashtags = [re.sub(r"[#\s]", "", h)[:60] for h in body.hashtags if h.strip("# ")][:30]
        if body.lines is not None:  # an emptied line goes back to the automatic translation
            c.lines = {k[:600]: " ".join(v.split())[:600] for k, v in body.lines.items() if v.strip()}
        if body.inserts is not None:
            c.inserts = sorted((x for x in body.inserts if x.e > x.s), key=lambda x: x.s)
        if body.notes is not None:
            c.notes = sorted((x for x in body.notes if x.e > x.s), key=lambda x: x.s)
        if body.scenes is not None:
            c.scenes = sorted((x for x in body.scenes if x.e > x.s), key=lambda x: x.s)
        if body.overrides is not None:
            trial = c.model_copy(update=dict(overrides=body.overrides))
            trial.recipe(q.recipe)  # reject invalid values before saving
            c.overrides = body.overrides
            jobs.forgive(cid)
        after = (c.start, c.end, c.title, [w.model_dump() for w in c.words], c.lines, c.inserts, c.notes, c.scenes, c.overrides)
        if before != after and c.render.status != "none":
            c.dirty = True
        out = c.model_dump() | dict(post=_post(q, c))
    for part in rough:
        jobs.refine_later(pid, cid, *part)
    return out


@app.post("/api/projects/{pid}/clips/{cid}/share")
def share_look(pid: str, cid: str):
    """The look of this clip becomes the look of the project. Clips with their own settings keep them."""
    with store.edit(pid) as p:
        c = _clip(p, cid)
        new = c.recipe(p.recipe).model_copy(update=dict(find=p.recipe.find, auto_render=p.recipe.auto_render))
        changed = new.model_dump() != p.recipe.model_dump()
        p.recipe, c.overrides = new, {}
        for x in p.clips:
            if changed and x is not c and x.render.status in ("done", "running", "queued"):
                x.dirty = True
    return project(pid)


def _said(pid: str):
    store.get(pid)
    ws = transcript.words(store.folder(pid))
    if not ws:
        raise HTTPException(404, "This video has no transcript: nobody speaks in it, or the analysis is not finished.")
    return ws


@app.get("/api/projects/{pid}/transcript")
def read_transcript(pid: str, form: Literal["", "txt", "srt"] = ""):
    ws = _said(pid)
    if not form:
        return dict(rows=transcript.rows(ws))
    name = quote(Path(_source_name(store.get(pid))).stem)
    return Response(getattr(transcript, {"txt": "text", "srt": "srt"}[form])(ws), media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}.{form}"})


@app.get("/api/projects/{pid}/similar")
def similar(pid: str, q: str = Query(min_length=2, max_length=200)):
    """The sentences closest in meaning, as positions in the transcript."""
    _said(pid)
    try:
        return dict(found=transcript.similar(store.folder(pid), q))
    except brain.Unavailable:
        raise HTTPException(400, "Search by meaning needs a model that could not be downloaded. Exact words still work.") from None
    finally:
        jobs.cool()  # the model leaves the memory when nobody searches any more


class NewClip(BaseModel):
    start: float = Field(ge=0)
    end: float


@app.post("/api/projects/{pid}/clips")
def add_clip(pid: str, body: NewClip):
    from .finder import make_tags, make_title
    p = store.get(pid)
    if p.status != "ready":
        raise HTTPException(409, "Wait for the analysis to finish.")
    a, b = _bounds(p, body.start, body.end)
    words, refined = jobs.clip_words(pid, a, b)
    raw = [[w.s, w.e, w.t] for w in words]
    c = Clip(start=a, end=b, words=words, refined=refined, manual=True, title=make_title(raw),
             hashtags=make_tags(raw, jobs.genre_of(p)) if raw else [])
    jobs.thumb(store.folder(pid), p.source, c)
    with store.edit(pid) as q:
        q.clips.append(c)
    if words and not refined:
        jobs.refine_later(pid, c.id, a, b)
    return c.model_dump() | dict(post=_post(p, c))


@app.post("/api/projects/{pid}/clips/{cid}/copy")
def copy_clip(pid: str, cid: str):
    """A second version of a clip, to try something else without losing the first."""
    with store.edit(pid) as p:
        i = p.clips.index(c := _clip(p, cid))
        new = Clip(**c.model_dump(exclude={"id", "render", "dirty", "rev"}))
        p.clips.insert(i + 1, new)
    d = store.folder(pid)
    try:
        shutil.copyfile(d / f"thumb_{cid}.jpg", d / f"thumb_{new.id}.jpg")
    except OSError:
        pass  # the card shows the poster instead
    if new.words and not new.refined:
        jobs.refine_later(pid, new.id, new.start, new.end)
    return new.model_dump() | dict(post=_post(p, new))


@app.delete("/api/projects/{pid}/clips/{cid}")
def del_clip(pid: str, cid: str):
    with store.edit(pid) as p:
        c = _clip(p, cid)
        if c.render.status == "running":
            raise HTTPException(409, "The clip is being rendered. Stop the render first.")
        p.clips.remove(c)
    d = store.folder(pid)
    jobs.drop_files(d, cid)
    parts.prune(d, [(c.start, c.end) for c in store.get(pid).clips])
    return dict(ok=True)


@app.get("/api/projects/{pid}/clips/{cid}/titles")
def clip_titles(pid: str, cid: str):
    """Other titles for the clip: what viewers of the stream called it, then from what is said in it."""
    from .finder import make_titles
    p = store.get(pid)
    c = _clip(p, cid)
    raw = [[w.s, w.e, w.t] for w in c.words if not w.cut]
    try:
        ours = make_titles(raw, embed=brain.meaning if brain.ready()["meaning"] else None, most=5)
        named = crowd.names(store.folder(pid), c.start, c.end) or ([p.source.title.strip()] if "/clip" in p.source.url else [])
        return [t for t in dict.fromkeys(named + ours) if t != c.title.strip()][:5]
    finally:
        jobs.cool()  # the model leaves the memory when it is no longer needed


@app.get("/api/projects/{pid}/clips/{cid}/plan")
def clip_plan(pid: str, cid: str, again: bool = False):
    p = store.get(pid)
    c = _clip(p, cid)
    if jobs.wants_marks(c.recipe(p.recipe)) and any(w.sp < 0 for w in c.words):
        jobs.mark_later(pid, cid)
    out = frame_preview(store.folder(pid), p.source, c, c.recipe(p.recipe), jobs.genre_of(p))
    if out["translation"] and out["translation"]["left"]:
        busy, error = jobs.translate_later(pid, cid, again)
        out["translation"] |= dict(busy=busy, error=error, arriving=round(max(brain.arriving.values(), default=0), 3))
    return out


# -- files --------------------------------------------------------------------


def _source_name(p: Project) -> str:
    name = re.sub(r"[^\w-]+", "_", p.source.title, flags=re.U).strip("_")[:80] or "video"
    return name + Path(p.source.file).suffix


@app.get("/api/projects/{pid}/source")
def source(pid: str, download: bool = False):
    p = store.get(pid)
    if download:
        return _file(store.folder(pid) / (p.source.file or "-"), _source_name(p))
    return _file(store.folder(pid) / (p.source.preview or p.source.file or "-"), cache=True)


@app.get("/api/projects/{pid}/poster")
def poster(pid: str):
    return _file(store.folder(pid) / "poster.jpg", cache=True)


@app.get("/api/projects/{pid}/clips/{cid}/thumb")
def thumb(pid: str, cid: str):
    _clip(store.get(pid), cid)
    return _file(store.folder(pid) / f"thumb_{cid}.jpg")


@app.get("/api/projects/{pid}/clips/{cid}/video")
def clip_video(pid: str, cid: str, download: bool = False, aspect: str = ""):
    p = store.get(pid)
    c = _clip(p, cid)
    if aspect and aspect not in c.render.also:
        raise HTTPException(404, "This format has not been rendered.")
    tail = "_" + aspect.replace(":", "x") if aspect else ""
    return _file(store.folder(pid) / "clips" / f"{cid}{tail}.mp4", deliver.file_name(p, c) + tail + ".mp4" if download else None)


@app.get("/api/projects/{pid}/clips/{cid}/cover")
def clip_cover(pid: str, cid: str):
    p = store.get(pid)
    c = _clip(p, cid)
    return _file(store.folder(pid) / "clips" / f"{cid}.jpg", deliver.file_name(p, c) + ".jpg")


@app.get("/api/projects/{pid}/clips/{cid}/srt")
def clip_srt(pid: str, cid: str):
    c = _clip(store.get(pid), cid)
    return _file(store.folder(pid) / "clips" / f"{cid}.srt", deliver.clip_name(c) + ".srt")


@app.get("/api/projects/{pid}/clips/{cid}/edl")
def clip_edl(pid: str, cid: str):
    p = store.get(pid)
    c = _clip(p, cid)
    text = edl(c.title, _source_name(p), timeline(store.folder(pid), p.source, c, c.recipe(p.recipe)).keep, c.start, c.recipe(p.recipe).cuts.speed, p.source.fps, p.source.has_audio)
    return Response(text, media_type="text/plain; charset=utf-8", headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(deliver.clip_name(c))}.edl"})


def _file(f: Path, name: str | None = None, cache: bool = False) -> FileResponse:
    if not f.is_file():
        raise HTTPException(404, "The file does not exist yet.")
    return FileResponse(f, filename=name, headers={"Cache-Control": "private, max-age=3600" if cache else "no-cache"})


@app.get("/api/projects/{pid}/zip")
def zip_all(pid: str, ids: str = ""):
    p = store.get(pid)
    want = set(ids.split(",")) if ids else None
    clips = [c for c in p.clips if c.render.file and (want is None or c.id in want)]
    if not clips:
        raise HTTPException(400, "No clip has been rendered yet.")
    d = store.folder(pid)
    tmp = d / f"export_{uuid.uuid4().hex[:6]}.zip"
    used: set[str] = set()
    rows = io.StringIO()
    w = csv.writer(rows)
    w.writerow(["file", "score", "start_s", "end_s", "title", "description", "hashtags", "source"])
    need_disk(d, sum((c.render.size or 0) * (1 + len(c.render.also)) for c in clips) + 50 * 2**20, "the ZIP archive")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        for i, c in enumerate(clips, 1):
            ex = c.recipe(p.recipe).export
            base = deliver.file_name(p, c, i)
            while base in used:  # a template without {nr} can give two clips the same name
                base = f"{base}_{i}"
            used.add(base)
            f = d / "clips" / c.render.file
            if not f.exists():
                continue
            z.write(f, base + ".mp4")
            for a in c.render.also:
                tail = "_" + a.replace(":", "x")
                if (x := d / "clips" / f"{c.id}{tail}.mp4").exists():
                    z.write(x, base + tail + ".mp4")
            if ex.cover and (x := d / "clips" / f"{c.id}.jpg").exists():
                z.write(x, base + ".jpg")
            srt = d / "clips" / f"{c.id}.srt"
            if ex.srt and srt.exists():
                z.write(srt, base + ".srt")
            if ex.txt:
                z.writestr(base + ".txt", deliver.caption_text(p, c))
            # formulas must not run when the file is opened in Excel
            safe = ["'" + x if x.startswith(("=", "+", "-", "@")) else x for x in _post(p, c).values()]
            w.writerow([base + ".mp4", c.score, c.start, c.end, *safe, " ".join("#" + h for h in c.hashtags), p.source.url])
        z.writestr("clips.csv", "\ufeff" + rows.getvalue())
    name = re.sub(r"[^\w-]+", "_", p.source.title)[:50].strip("_") or "clips"
    return FileResponse(tmp, filename=f"{name}.zip", background=BackgroundTask(lambda: tmp.unlink(missing_ok=True)))


@app.get("/api/events")
async def events(request: Request):
    q: asyncio.Queue = asyncio.Queue()

    async def gen():
        _subs.add(q)  # here, so that a connection closed before it starts does not stay in the list
        try:
            yield "retry: 1500\n\n"
            while not await request.is_disconnected():
                try:
                    yield f"data: {await asyncio.wait_for(q.get(), 15)}\n\n"
                except TimeoutError:
                    yield ": ping\n\n"
        finally:
            _subs.discard(q)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class Web(StaticFiles):
    """After an update the page is always requested again; files with a fingerprint in the name never change."""

    def file_response(self, full_path, *a, **k):
        r = super().file_response(full_path, *a, **k)
        fixed = Path(full_path).parent.name in ("assets", "fonts", "emoji")
        r.headers["Cache-Control"] = "public, max-age=31536000, immutable" if fixed else "no-cache"
        return r


app.mount("/fonts", Web(directory=config.FONTS), name="fonts")
app.mount("/emoji", Web(directory=EMOJI), name="emoji")
if (config.STATIC / "index.html").exists():
    app.mount("/", Web(directory=config.STATIC, html=True), name="web")
