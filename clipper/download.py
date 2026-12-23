"""Aduce video + metadate + subtitrări + graficul „most replayed” cu yt-dlp."""
from __future__ import annotations

import importlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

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
    except ValueError:  # paranteze sau port fără sens
        good = False
    if not good or re.search(r"[\s\x00-\x1f]", url):
        raise MediaError(f"„{url[:80]}” nu este un link valid.")
    return url


# -- yt-dlp la zi ------------------------------------------------------------

_busy = threading.Lock()  # ținut cât timp se descarcă sau se actualizează: fișierele yt-dlp nu se schimbă sub noi
_stale = False  # pe disc e o versiune mai nouă decât cea încărcată
_tried = 0.0  # ultima încercare: fără acces la PyPI nu așteptăm la fiecare video
_MARK = Path(sys.prefix) / ".yt-dlp"  # lângă pachete, nu în date: o imagine Docker nouă pornește cu propria versiune


def can_update() -> bool:
    """Doar în mediul nostru (Docker, start.sh, start.bat), nu în Python-ul sistemului."""
    return bool(os.environ.get("CLIPPER_AUTO_UPDATE")) and sys.prefix != sys.base_prefix


def _age() -> float:
    try:
        return time.time() - _MARK.stat().st_mtime
    except OSError:
        return 1e9


def version() -> str:
    """Versiunea care chiar descarcă acum."""
    try:
        return _ytdlp().version.__version__
    except Exception:
        return "lipsește"


def _installed() -> str:
    """Versiunea de pe disc, verificată într-un proces separat. Gol = nu pornește."""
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
            log.warning("yt-dlp nu s-a actualizat: %s", r.stderr.strip()[-300:])
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("yt-dlp nu s-a actualizat: %s", e)
        return False


def _update() -> bool:
    """Ultima versiune yt-dlp. True dacă s-a schimbat ceva. Se cheamă cu _busy ținut."""
    global _stale, _tried
    _tried = time.time()
    before = _installed()
    ok = _pip("-U", "yt-dlp[default]")
    now = _installed()
    if not now:  # actualizare întreruptă la mijloc: refacem pachetul
        _pip("--force-reinstall", "yt-dlp[default]" if ok or not before else f"yt-dlp[default]=={before}")
        now = _installed()
    if ok:
        try:
            _MARK.touch()
        except OSError:
            pass
    if now and now != before:
        log.info("yt-dlp actualizat: %s -> %s", before or "stricat", now)
        _stale = True
        return True
    return False


def keep_fresh() -> None:
    """Rulează în fundal cât e pornită aplicația: site-urile video se schimbă des, iar serverele nu se repornesc cu lunile."""
    if not can_update():
        return

    def loop():
        while True:
            if _age() > 86400 and _busy.acquire(blocking=False):
                try:
                    _update()
                except Exception:
                    log.exception("actualizarea yt-dlp")
                finally:
                    _busy.release()
            time.sleep(3600)
    threading.Thread(target=loop, daemon=True, name="yt-dlp").start()


def _ytdlp():
    global _stale
    if _stale:
        for m in [m for m in sys.modules if m.split(".")[0] in ("yt_dlp", "yt_dlp_ejs")]:
            del sys.modules[m]
        importlib.invalidate_caches()
        _stale = False
    try:
        import yt_dlp
    except ImportError:
        if not can_update():
            raise MediaError("Lipsește yt-dlp, programul care descarcă videouri. Reinstalează aplicația.") from None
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


def _network(low: str) -> bool:
    return any(x in low for x in ("timed out", "timeout", "name resolution", "getaddrinfo", "name or service", "connection reset", "connection refused",
                                  "connection aborted", "remote end closed", "network is unreachable", "incompleteread", "incomplete read", "bytes read",
                                  "ssl: unexpected_eof", "http error 500", "http error 502", "http error 503", "http error 504", "temporary failure",
                                  "unable to connect to proxy", "tunnel connection failed"))


def _outdated(low: str) -> bool:
    """Semne că site-ul s-a schimbat, iar yt-dlp nu știe încă."""
    return any(x in low for x in ("http error 403", "http error 400", "unable to extract", "nsig", "signature", "player response", "failed to parse", "please report this issue",
                                  "only images are available", "requested format is not available", "failed to extract"))


_KNOWN = (
    (("looks truncated", "incomplete youtube id"), "Linkul YouTube este incomplet. Copiază-l din nou, întreg."),
    (("confirm your age", "age-restricted", "age restricted", "inappropriate for some users"),
     "Videoul are restricție de vârstă. În Setări, alege browserul în care ești logat sau încarcă un fișier cookies.txt, apoi apasă Reia."),
    (("members-only", "members only", "join this channel"), "Videoul este doar pentru membrii canalului. Adaugă în Setări cookies de la un cont care are acces."),
    (("premieres in", "live event will begin", "will begin in", "not currently live", "is offline"), "Transmisia nu a început încă sau canalul nu este live acum. Încearcă după ce se termină."),
    (("recording is not available",), "Înregistrarea transmisiei nu este disponibilă."),
    (("your country", "geo restrict", "geo-restrict", "geo-block", "your location"), "Videoul este blocat în țara din care te conectezi."),
    (("drm protected", "drm-protected", "drm protection", "known to use drm"), "Videoul este protejat (DRM) și nu poate fi descărcat."),
    (("requires payment", "requires purchase"), "Videoul este cu plată și nu poate fi descărcat."),
    (("logged-in", "logged in", "log in", "login required", "login is required", "registered users", "account credentials"),
     "Site-ul cere să fii logat. În Setări, alege browserul în care ești logat pe acel site sau încarcă un fișier cookies.txt, apoi apasă Reia."),
    (("been removed", "been terminated", "http error 404", "http error 410"), "Videoul nu mai există la acest link."),
)


def _explain(e: Exception, url: str = "") -> str:
    m = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "")
    low = m.lower()
    if "http error 429" in low and "[youtube" not in low and "youtu" not in url.lower():
        return "Site-ul a primit prea multe cereri de la adresa ta de internet și face o pauză. Așteaptă câteva minute, apoi apasă Reia."
    if "not a bot" in low or "http error 429" in low:
        return ("YouTube cere confirmarea că nu ești robot. În Setări, alege browserul în care ești logat pe YouTube "
                "sau încarcă un fișier cookies.txt, apoi apasă Reia.")
    if "requested format is not available" in low or "only images are available" in low:
        if "[youtube]" in low:
            return ("YouTube nu a dat videoul acum: de obicei limitează pentru o vreme adresa ta de internet. Așteaptă câteva minute și apasă Reia. "
                    "Dacă se repetă, alege în Setări browserul în care ești logat pe YouTube sau încarcă un fișier cookies.txt.")
        return "La acest link nu este un video care se poate descărca."
    if "no space left" in low:
        return FULL
    for keys, text in _KNOWN:
        if any(k in low for k in keys):
            return text
    if "http error 403" in low or "403: forbidden" in low or "403 forbidden" in low:
        return ("Site-ul a refuzat descărcarea (403), chiar și cu ultima versiune de yt-dlp. Alege în Setări browserul în care "
                "ești logat sau încarcă un cookies.txt, apoi apasă Reia.")
    if "cookies" in low and ("could not" in low or "failed" in low or "unsupported" in low or "permission" in low):
        return "Nu pot citi cookies din browserul ales. Închide browserul sau încarcă în Setări un fișier cookies.txt, apoi apasă Reia."
    if _network(low):
        return "Nu pot ajunge la site: conexiunea la internet a picat sau e foarte lentă. Verifică internetul, apoi apasă Reia."
    if "private" in low:
        return "Videoul este privat. Adaugă în Setări cookies de la un cont care are acces."
    if "unsupported url" in low:
        return "Nu am găsit niciun video la acest link."
    if "unavailable" in low:
        return "Videoul nu este disponibil (șters, blocat în regiune sau cu acces restricționat)."
    return "Descărcarea a eșuat: " + m[:300]


def fetch(url: str, dest: Path, progress, cancel: threading.Event) -> dict:
    """Descarcă în dest/source.* și întoarce metadatele utile (scrise și în meta.json).
    Reîncearcă singur la probleme de rețea și cu un yt-dlp nou dacă site-ul s-a schimbat."""
    need_disk(dest, 2**30, "descărcare")
    while not _busy.acquire(timeout=.5):  # se termină actualizarea
        if cancel.is_set():
            raise Cancelled()
    try:
        if can_update() and _age() > 3 * 86400 and time.time() - _tried > 6 * 3600:
            _update()
        waits, pauses, refreshed = [3, 10, 30], [8, 25], False
        while True:
            y = _ytdlp()
            try:
                return _fetch(y, url, dest, progress, cancel)
            except (Cancelled, MediaError):
                raise
            except Exception as e:
                if cancel.is_set():
                    raise Cancelled() from None
                low = str(e).lower()
                log.warning("descărcare %s: %s: %s", url, type(e).__name__, str(e)[:400])
                known = isinstance(e, y.utils.YoutubeDLError)
                if _network(low) and waits:
                    if cancel.wait(waits.pop(0)):
                        raise Cancelled() from None
                    continue
                if (_outdated(low) or not known) and not refreshed and can_update():
                    refreshed = True
                    if _age() > 3600 and _update():
                        continue
                if "[youtube]" in low and "requested format is not available" in low and pauses:  # refuz de moment: vin doar imaginile
                    if cancel.wait(pauses.pop(0)):
                        raise Cancelled() from None
                    continue
                if isinstance(e, OSError) and not known:
                    raise MediaError(explain(e)) from None
                raise MediaError(_explain(e, url)) from None
    finally:
        _busy.release()


def _fetch(yt_dlp, url: str, dest: Path, progress, cancel: threading.Event) -> dict:
    height = load_settings().download_height

    def hook(d):
        if cancel.is_set():
            raise Cancelled()
        if d["status"] == "downloading":
            tot = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if tot:
                # fluxul video e cel mare; audio-ul vine după și nu dă progresul înapoi
                progress(min(0.99, d.get("downloaded_bytes", 0) / tot))

    opts = _base_opts() | {
        "format": "bv*+ba/b",
        # „res” e latura mică, deci un Short 1080x1920 rămâne la 1080p; H.264 și AAC se văd direct în browser
        "format_sort": [f"res:{height}", "fps", "vcodec:h264", "acodec:aac"],
        "playlist_items": "1",
        "merge_output_format": "mp4/mkv",
        "outtmpl": str(dest / "source.%(ext)s"),
        "progress_hooks": [hook],
    }
    with yt_dlp.YoutubeDL(opts) as y:
        info = y.extract_info(url, download=False)
        if not info:
            raise MediaError("Nu am găsit niciun video la acest link.")
        if info.get("entries") is not None:
            entries = [e for e in info["entries"] if e]
            if not entries:
                raise MediaError("Nu am găsit niciun video la acest link.")
            info = entries[0]
        if info.get("is_live"):
            raise MediaError("Transmisiunea este încă live. Încearcă după ce se termină.")
        size = sum(f.get("filesize") or f.get("filesize_approx") or 0 for f in info.get("requested_formats") or [info])
        if size:
            need_disk(dest, int(size * 2.1) + 2**29, "acest video")  # sunetul și imaginea se unesc într-un al doilea fișier
        meta = _meta(info)
        meta["captions_file"] = _captions(y, info, dest)
        y.process_ie_result(info, download=True)
    files = [f for f in dest.glob("source.*") if f.suffix not in (".part", ".ytdl", ".json") and ".part" not in f.name]
    files = [f for f in files if f.name.count(".") == 1] or files  # fluxuri separate rămase de la o încercare întreruptă
    if not files:
        raise MediaError("Descărcarea s-a terminat fără fișier video.")
    meta["file"] = max(files, key=lambda f: f.stat().st_size).name
    write_json(dest / "meta.json", meta)
    return meta


def _meta(i: dict) -> dict:
    """Doar ce folosim, în forma pe care o așteptăm: site-urile lasă des câmpuri goale sau de alt tip."""
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
    text = lambda x: x if isinstance(x, str) else ""
    rows = lambda k: [x for x in i.get(k) or [] if isinstance(x, dict)] if isinstance(i.get(k), list) else []
    return dict(title=text(i.get("title")), channel=text(i.get("channel")) or text(i.get("uploader")),
                duration=i["duration"] if num(i.get("duration")) else 0, language=text(i.get("language")).split("-")[0],
                heatmap=sorted([h["start_time"], h["end_time"], h["value"]] for h in rows("heatmap") if all(num(h.get(k)) for k in ("start_time", "end_time", "value"))),
                chapters=[[c["start_time"], c["end_time"] if num(c.get("end_time")) else 0, text(c.get("title"))] for c in rows("chapters") if num(c.get("start_time"))],
                tags=[x for x in i.get("tags") or [] if isinstance(x, str)][:20] if isinstance(i.get("tags"), list) else [])


def _captions(y, info: dict, dest: Path) -> str:
    """Subtitrările automate în limba originală au timp pe cuvânt: sar peste transcrierea întregului video."""
    lang = info.get("language") or ""
    auto = info.get("automatic_captions") or {}
    keys = [k for k in auto if k.endswith("-orig")] or [k for k in (lang, lang.split("-")[0]) if k and k in auto]
    for k in keys[:1]:
        fmt = next((f for f in auto[k] if f.get("ext") == "json3"), None)
        if not fmt:
            continue
        try:
            raw = y.urlopen(fmt["url"]).read()
            words = parse_json3(json.loads(raw))
        except Exception:
            return ""  # opțional: fără subtitrări, transcriem noi
        if len(words) > 20:
            write_json(dest / "captions.json", {"lang": k.split("-")[0], "words": words})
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
        # YouTube nu dă sfârșitul cuvântului: îl estimăm din lungime, limitat de cuvântul următor
        w[1] = round(max(w[0] + 0.05, min(nxt, w[0] + 0.18 + 0.065 * len(w[2]))), 3)
    return words
