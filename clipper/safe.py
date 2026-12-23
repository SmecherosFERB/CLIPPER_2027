"""Shared safeguards: full disk, low memory, stuck processes, damaged files. Every problem reaches the user as a clear sentence."""
from __future__ import annotations

import errno
import gc
import json
import logging
import os
import shutil
import threading
import time
from pathlib import Path

log = logging.getLogger("clipper")
GB = 2**30

FULL = "The disk is full. Delete old videos in Settings, Storage, then try again."
MEMORY = ("The system stopped the process, most likely because it ran out of free memory. In Settings, Performance, "
          "allow a single parallel render, then try again.")


def explain(e: BaseException) -> str:
    """An unexpected error, in plain words."""
    if isinstance(e, MemoryError) or "allocate memory" in str(e).lower() or "bad_alloc" in str(e):
        return MEMORY
    if isinstance(e, OSError):
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            return FULL
        if e.errno == errno.EROFS or isinstance(e, PermissionError):
            return f"The app is not allowed to write to {e.filename or 'the data folder'}. Check the folder permissions."
        if isinstance(e, FileNotFoundError):
            return f"A required file is missing: {Path(e.filename).name if e.filename else 'unknown'}. Press Resume or add the video again."
        if e.errno == errno.EIO:
            return "The disk reported an error while reading or writing. Check its health."
    return f"Unexpected error: {type(e).__name__}: {str(e)[:200]}. The full report is in Settings, Diagnostics."


def explain_exit(code: int, err: str) -> str:
    """Why ffmpeg stopped."""
    low = err.lower()
    if "no space left" in low or "disk quota" in low:
        return FULL
    if code in (-9, 137, 0xC0000017, 0xC000012D) or "cannot allocate memory" in low:  # the ones starting with C are Windows codes
        return MEMORY
    if code in (-11, 139, -4, 132, -7, 135) or code >= 0xC0000000:
        what = f"code {code:#x}" if code >= 0xC0000000 else f"signal {code % 128 if code > 0 else -code}"
        return f"ffmpeg crashed ({what}). Try again; if it keeps happening, send the report from Settings, Diagnostics."
    return err


# -- resources ----------------------------------------------------------------


def free_disk(path: Path) -> int:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return 1 << 60  # we cannot tell: do not block for nothing


def need_disk(path: Path, size: int, what: str) -> None:
    from .media import MediaError
    left = free_disk(path)
    if left < size:
        raise MediaError(f"Not enough disk space for {what}: about {_gb(size)} is needed and {_gb(left)} is free. "
                         "Delete old videos in Settings, Storage.")


def _gb(n: int) -> str:
    return f"{n / GB:.1f} GB".replace(".", ",") if n >= GB else f"{max(0, n) // 2**20} MB"


def _number(f: str) -> int | None:
    try:
        return int(Path(f).read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def memory() -> tuple[int, int] | None:
    """(free, total) in bytes, also taking the container limit into account. None if the system does not say."""
    free = total = None
    try:
        info = dict(x.split(":", 1) for x in Path("/proc/meminfo").read_text().splitlines())
        free, total = (int(info[k].split()[0]) * 1024 for k in ("MemAvailable", "MemTotal"))
    except (OSError, ValueError, KeyError):
        if os.name == "nt":
            free, total = _windows_memory()
    if free is None:
        return None
    for limit, used, stat in (("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory.stat"),
                              ("/sys/fs/cgroup/memory/memory.limit_in_bytes", "/sys/fs/cgroup/memory/memory.usage_in_bytes", "/sys/fs/cgroup/memory/memory.stat")):
        top, now = _number(limit), _number(used)
        if top and now is not None and top < total:
            try:  # memory used by cached files is released on its own
                cache = sum(int(x.split()[1]) for x in Path(stat).read_text().splitlines() if x.split()[0] in ("inactive_file", "total_inactive_file"))
            except (OSError, ValueError, IndexError):
                cache = 0
            total, free = top, min(free, max(0, top - now + cache))
    return free, total


def _windows_memory() -> tuple[int | None, int | None]:
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(k, ctypes.c_ulonglong) for k in ("total", "free", "tp", "ap", "tv", "av", "ax")]
    s = Status()
    s.length = ctypes.sizeof(s)
    try:
        return (s.free, s.total) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)) else (None, None)
    except (AttributeError, OSError):
        return None, None


def tight(need: float) -> bool:
    """Is less than `need` GB free?"""
    m = memory()
    return bool(m) and m[0] < need * GB


def give_back() -> None:
    """Memory freed by Python goes back to the system, so ffmpeg can use it."""
    gc.collect()
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass  # not on Linux with glibc


_held = None


def only_one(folder: Path, wait: float = 0) -> bool:
    """Lock on the data folder: two apps on it would ruin each other's work. The system releases it however the program ends."""
    global _held
    try:
        f = open(folder / ".lock", "a+b")  # noqa: SIM115 - stays open as long as the program lives
    except OSError:
        return True
    end = time.time() + wait
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                break  # the (network) disk does not support locks: carry on without
            if time.time() >= end:
                f.close()
                return False
            time.sleep(.5)
        else:
            break
    _held = f
    return True


# -- files --------------------------------------------------------------------


def write_text(path: Path, text: str, private: bool = False) -> None:
    """Writes everything or nothing, even if the power goes out halfway."""
    from .config import swap
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if private:
            try:
                tmp.chmod(0o600)
            except OSError:
                pass
        swap(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def write_json(path: Path, value) -> None:
    write_text(path, json.dumps(value))


def read_json(path: Path, default=None):
    """The content, or `default` if the file is missing or damaged."""
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return default


# -- processes ----------------------------------------------------------------


class Watch:
    """Watches ffmpeg processes: stops them on request, even while we are blocked reading from them, or when they show no signs of life."""

    def __init__(self, *procs, cancel: threading.Event | None = None, idle: float = 180):
        self.procs, self.cancel, self.limit = list(procs), cancel, idle
        self.why, self.ticks = "", 0
        self._end = threading.Event()

    def beat(self) -> None:
        self.ticks = 0

    def patience(self, idle: float) -> None:
        self.limit, self.ticks = idle, 0

    def _run(self) -> None:
        # count beats, not the clock: a laptop that was asleep does not mean a stuck process
        while not self._end.wait(.5):
            self.ticks += 1
            if self.cancel is not None and self.cancel.is_set():
                self.why = "cancel"
            elif self.ticks * .5 > self.limit:
                self.why = "stall"
                log.warning("stuck process, stopping it: %s", " ".join(map(str, self.procs[0].args))[:400])
            if self.why:
                for p in self.procs:
                    if p.poll() is None:
                        p.kill()
                return

    def __enter__(self) -> "Watch":
        for p in self.procs:  # out of memory, let the system stop a render, which is retried, not the whole app
            try:
                Path(f"/proc/{p.pid}/oom_score_adj").write_text("900")
            except OSError:
                pass
        self._th = threading.Thread(target=self._run, daemon=True, name="watch")
        self._th.start()
        return self

    def __exit__(self, kind, exc, tb) -> None:
        from .media import Cancelled, MediaError
        self._end.set()
        self._th.join()
        if kind is not None and not issubclass(kind, Exception):
            return
        if self.why == "cancel":
            raise Cancelled() from None
        if self.why == "stall" and not isinstance(exc, Cancelled):
            raise MediaError("ffmpeg stopped making progress and was ended. The file may be damaged in this area.") from None
