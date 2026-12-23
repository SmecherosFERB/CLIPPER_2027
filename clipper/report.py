"""Jurnalul pe disc și raportul de diagnostic: ce s-a întâmplat, fără chei și parole."""
from __future__ import annotations

import faulthandler
import logging
import os
import platform
import re
import shutil
import threading
import time
from logging.handlers import RotatingFileHandler

from . import config
from .safe import free_disk, memory

log = logging.getLogger("clipper")
LOG = config.DATA / "clipper.log"
CRASH = config.DATA / "crash.log"
last_crash = ""  # urma lăsată de pornirea dinainte, dacă programul a căzut de tot
_crash_file = None


def begin() -> None:
    """Din clipa asta, tot ce se întâmplă rămâne și pe disc, inclusiv căderile de care Python nu mai apucă să se plângă."""
    global last_crash, _crash_file
    logging.raiseExceptions = False  # discul plin nu trebuie să umple ecranul cu erori despre jurnal
    try:
        h = RotatingFileHandler(LOG, maxBytes=2**20, backupCount=2, encoding="utf-8", delay=True)
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logging.getLogger().addHandler(h)
    except OSError as e:
        log.warning("nu pot scrie jurnalul: %s", e)
    try:
        last_crash = CRASH.read_text("utf-8", "replace").strip()[:6000] if CRASH.exists() else ""
        _crash_file = CRASH.open("w", encoding="utf-8")
        faulthandler.enable(_crash_file)
    except OSError:
        faulthandler.enable()
    if last_crash:
        log.error("la rularea dinainte programul a căzut:\n%s", last_crash)
    threading.excepthook = lambda a: log.error("fir de lucru oprit: %s", a.thread and a.thread.name, exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


def _tail(n: int = 400) -> str:
    out: list[str] = []
    for f in (LOG.with_name(LOG.name + ".1"), LOG):
        try:
            out += f.read_text("utf-8", "replace").splitlines()
        except OSError:
            pass
    return "\n".join(out[-n:])


def _cpu() -> str:
    try:
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as f:
            info = dict(re.split(r"\s*:\s*", x.strip(), maxsplit=1) for x in f.read(20000).split("\n\n")[0].splitlines() if ":" in x)
        have = set(info.get("flags", info.get("Features", "")).split())
        return f"{info.get('model name', platform.machine())} ({', '.join(x for x in ('sse4_2', 'avx', 'avx2', 'avx512f', 'asimd') if x in have) or 'fără AVX'})"
    except (OSError, ValueError):
        return platform.processor() or platform.machine()


def text(versions: dict[str, str], device: str) -> str:
    from . import store
    s = config.load_settings().model_dump()
    s["llm_api_key"] = "salvată" if s["llm_api_key"] else ""
    s["llm_base_url"] = re.sub(r"//[^/@]*@", "//", s["llm_base_url"])
    m = memory()
    gb = 2**30
    lines = [f"Clipper, raport din {time.strftime('%Y-%m-%d %H:%M:%S')}", "",
             *(f"{k}: {v}" for k, v in versions.items()), "",
             f"Sistem: {platform.platform()}", f"Procesor: {_cpu()}, {os.cpu_count()} fire",
             f"Memorie: {m[0] / gb:.1f} GB liberi din {m[1] / gb:.1f}" if m else "Memorie: necunoscută",
             f"Disc: {free_disk(config.DATA) / gb:.1f} GB liberi în {config.DATA}, {free_disk(config.MODELS) / gb:.1f} în {config.MODELS}",
             f"Transcriere pe: {device}", f"deno: {shutil.which('deno') or 'lipsește'}", "", "Setări:", *(f"  {k}: {v}" for k, v in s.items() if v != ""), "", "Proiecte:"]
    for p in store.all_projects():
        done = sum(c.render.status == "done" for c in p.clips)
        lines.append(f"  {p.id} {p.status}/{p.stage} {p.source.duration:.0f}s {p.source.width}x{p.source.height}, {done} din {len(p.clips)} clipuri randate {p.error}".rstrip())
        lines += [f"    clip {c.id}: {c.render.error}" for c in p.clips if c.render.error]
    if last_crash:
        lines += ["", "Ultima cădere a programului:", last_crash]
    return "\n".join([*lines, "", "Jurnal:", _tail()])
