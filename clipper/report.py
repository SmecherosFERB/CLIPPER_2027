"""The log on disk and the diagnostics report: what happened, without keys and passwords."""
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
last_crash = ""  # the trace left by the previous run, if the program crashed completely
_crash_file = None


def begin() -> None:
    """From this moment everything that happens also stays on disk, including crashes Python never gets to report."""
    global last_crash, _crash_file
    logging.raiseExceptions = False  # a full disk must not flood the screen with log errors
    try:
        h = RotatingFileHandler(LOG, maxBytes=2**20, backupCount=2, encoding="utf-8", delay=True)
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logging.getLogger().addHandler(h)
    except OSError as e:
        log.warning("cannot write the log: %s", e)
    try:
        last_crash = CRASH.read_text("utf-8", "replace").strip()[:6000] if CRASH.exists() else ""
        _crash_file = CRASH.open("w", encoding="utf-8")
        faulthandler.enable(_crash_file)
    except OSError:
        faulthandler.enable()
    if last_crash:
        log.error("the program crashed during the previous run:\n%s", last_crash)
    threading.excepthook = lambda a: log.error("worker thread stopped: %s", a.thread and a.thread.name, exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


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
        return f"{info.get('model name', platform.machine())} ({', '.join(x for x in ('sse4_2', 'avx', 'avx2', 'avx512f', 'asimd') if x in have) or 'no AVX'})"
    except (OSError, ValueError):
        return platform.processor() or platform.machine()


def text(versions: dict[str, str], device: str) -> str:
    from . import brain, store
    s = config.load_settings().model_dump()
    s["llm_api_key"] = "saved" if s["llm_api_key"] else ""
    s["llm_base_url"] = re.sub(r"//[^/@]*@", "//", s["llm_base_url"])
    s["webhook"] = "saved" if s["webhook"] else ""  # the address itself lets anyone write there
    m = memory()
    gb = 2**30
    lines = [f"Clipper, report from {time.strftime('%Y-%m-%d %H:%M:%S')}", "",
             *(f"{k}: {v}" for k, v in versions.items()), "",
             f"System: {platform.platform()}", f"Processor: {_cpu()}, {os.cpu_count()} threads",
             f"Memory: {m[0] / gb:.1f} GB free of {m[1] / gb:.1f}" if m else "Memory: unknown",
             f"Disk: {free_disk(config.DATA) / gb:.1f} GB free in {config.DATA}, {free_disk(config.MODELS) / gb:.1f} in {config.MODELS}",
             f"Transcribing on: {device}", f"Local models: {', '.join(k for k, v in brain.ready().items() if v) or 'none yet'}", f"deno: {shutil.which('deno') or 'missing'}", "", "Settings:", *(f"  {k}: {v}" for k, v in s.items() if v != ""), "", "Projects:"]
    for p in store.all_projects():
        done = sum(c.render.status == "done" for c in p.clips)
        lines.append(f"  {p.id} {p.status}/{p.stage} {p.source.duration:.0f}s {p.source.width}x{p.source.height}, {done} of {len(p.clips)} clips rendered {p.error}".rstrip())
        lines += [f"    clip {c.id}: {c.render.error}" for c in p.clips if c.render.error]
    if last_crash:
        lines += ["", "Last program crash:", last_crash]
    return "\n".join([*lines, "", "Log:", _tail()])
