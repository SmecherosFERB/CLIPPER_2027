"""Aduce video + metadate + subtitrări + graficul „most replayed” cu yt-dlp."""
from __future__ import annotations

import json
import re
import shutil
import threading
from pathlib import Path
from urllib.parse import urlparse

from .config import COOKIES, load_settings
from .media import Cancelled, MediaError


def check_url(url: str) -> str:
    url = url.strip()
    if "://" not in url and re.match(r"^[\w-]+(\.[\w-]+)+/", url):
        url = "https://" + url
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise MediaError(f"„{url[:80]}” nu este un link valid.")
    return url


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


def _explain(e: Exception) -> str:
    m = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).replace("ERROR: ", "")
    low = m.lower()
    if "not a bot" in low or "http error 429" in low:
        return ("YouTube cere confirmarea că nu ești robot. În Setări, alege browserul în care ești logat pe YouTube "
                "sau încarcă un fișier cookies.txt, apoi apasă Reia.")
    if "403" in low:
        return ("Site-ul a refuzat descărcarea (403). Repornește aplicația, ca să ia ultima versiune de yt-dlp, "
                "sau alege în Setări browserul în care ești logat, apoi apasă Reia.")
    if "private" in low:
        return "Videoul este privat. Adaugă în Setări cookies de la un cont care are acces."
    if "unsupported url" in low:
        return "Nu am găsit niciun video la acest link."
    if "unavailable" in low:
        return "Videoul nu este disponibil (șters, blocat în regiune sau cu acces restricționat)."
    return "Descărcarea a eșuat: " + m[:300]


def fetch(url: str, dest: Path, progress, cancel: threading.Event) -> dict:
    """Descarcă în dest/source.* și întoarce metadatele utile (scrise și în meta.json)."""
    import yt_dlp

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
    try:
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(url, download=False)
            if info.get("entries") is not None:
                entries = [e for e in info["entries"] if e]
                if not entries:
                    raise MediaError("Nu am găsit niciun video la acest link.")
                info = entries[0]
            if info.get("is_live"):
                raise MediaError("Transmisiunea este încă live. Încearcă după ce se termină.")
            meta = _meta(info)
            (dest / "meta.json").write_text(json.dumps(meta), "utf-8")
            meta["captions_file"] = _captions(y, info, dest)
            y.process_ie_result(info, download=True)
    except (Cancelled, MediaError):
        raise
    except yt_dlp.utils.DownloadError as e:
        if cancel.is_set():
            raise Cancelled() from None
        raise MediaError(_explain(e)) from None
    files = [f for f in dest.glob("source.*") if f.suffix not in (".part", ".ytdl", ".json")]
    if not files:
        raise MediaError("Descărcarea s-a terminat fără fișier video.")
    meta["file"] = max(files, key=lambda f: f.stat().st_size).name
    (dest / "meta.json").write_text(json.dumps(meta), "utf-8")
    return meta


def _meta(i: dict) -> dict:
    return dict(title=i.get("title") or "", channel=i.get("channel") or i.get("uploader") or "",
                duration=i.get("duration") or 0, language=(i.get("language") or "").split("-")[0],
                heatmap=[[h["start_time"], h["end_time"], h["value"]] for h in i.get("heatmap") or []],
                chapters=[[c["start_time"], c.get("end_time") or 0, c.get("title") or ""] for c in i.get("chapters") or []],
                tags=(i.get("tags") or [])[:20])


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
            (dest / "captions.json").write_text(json.dumps({"lang": k.split("-")[0], "words": words}), "utf-8")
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
