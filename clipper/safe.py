"""Protecții comune: disc plin, memorie puțină, procese blocate, fișiere stricate. Orice problemă ajunge la om ca o propoziție clară."""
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

FULL = "Discul este plin. Șterge videouri vechi din Setări, Spațiu pe disc, apoi încearcă din nou."
MEMORY = ("Sistemul a oprit procesul, cel mai probabil fiindcă nu mai era memorie liberă. În Setări, Performanță, "
          "pune o singură randare în paralel, apoi încearcă din nou.")


def explain(e: BaseException) -> str:
    """O eroare neprevăzută, pe înțelesul tuturor."""
    if isinstance(e, MemoryError) or "allocate memory" in str(e).lower() or "bad_alloc" in str(e):
        return MEMORY
    if isinstance(e, OSError):
        if e.errno in (errno.ENOSPC, errno.EDQUOT):
            return FULL
        if e.errno == errno.EROFS or isinstance(e, PermissionError):
            return f"Aplicația nu are voie să scrie în {e.filename or 'folderul de date'}. Verifică permisiunile folderului."
        if isinstance(e, FileNotFoundError):
            return f"Lipsește un fișier de care e nevoie: {Path(e.filename).name if e.filename else 'necunoscut'}. Apasă Reia sau adaugă din nou videoul."
        if e.errno == errno.EIO:
            return "Discul a dat o eroare la citire sau scriere. Verifică starea lui."
    return f"Eroare neașteptată: {type(e).__name__}: {str(e)[:200]}. Raportul complet e în Setări, Diagnostic."


def explain_exit(code: int, err: str) -> str:
    """De ce s-a oprit ffmpeg."""
    low = err.lower()
    if "no space left" in low or "disk quota" in low:
        return FULL
    if code in (-9, 137, 0xC0000017, 0xC000012D) or "cannot allocate memory" in low:  # cele cu C sunt codurile Windows
        return MEMORY
    if code in (-11, 139, -4, 132, -7, 135) or code >= 0xC0000000:
        what = f"cod {code:#x}" if code >= 0xC0000000 else f"semnal {code % 128 if code > 0 else -code}"
        return f"ffmpeg s-a blocat ({what}). Încearcă din nou; dacă se repetă, trimite raportul din Setări, Diagnostic."
    return err


# -- resurse -----------------------------------------------------------------


def free_disk(path: Path) -> int:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return 1 << 60  # nu putem afla: nu blocăm degeaba


def need_disk(path: Path, size: int, what: str) -> None:
    from .media import MediaError
    left = free_disk(path)
    if left < size:
        raise MediaError(f"Nu e loc pe disc pentru {what}: e nevoie de cam {_gb(size)}, iar liberi sunt {_gb(left)}. "
                         "Șterge videouri vechi din Setări, Spațiu pe disc.")


def _gb(n: int) -> str:
    return f"{n / GB:.1f} GB".replace(".", ",") if n >= GB else f"{max(0, n) // 2**20} MB"


def _number(f: str) -> int | None:
    try:
        return int(Path(f).read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def memory() -> tuple[int, int] | None:
    """(liberă, totală) în octeți, ținând cont și de limita containerului. None dacă sistemul nu spune."""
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
            try:  # memoria ocupată de fișiere citite se eliberează singură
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
    """Sunt mai puțin de `need` GB liberi?"""
    m = memory()
    return bool(m) and m[0] < need * GB


def give_back() -> None:
    """Memoria eliberată de Python se întoarce la sistem, ca să o poată folosi ffmpeg."""
    gc.collect()
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass  # nu suntem pe Linux cu glibc


_held = None


def only_one(folder: Path, wait: float = 0) -> bool:
    """Lacăt pe folderul de date: două aplicații pe el și-ar strica una alteia lucrul. Îl eliberează sistemul, oricum s-ar închide programul."""
    global _held
    try:
        f = open(folder / ".lacat", "a+b")  # noqa: SIM115 - rămâne deschis cât trăiește programul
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
                break  # discul (de rețea) nu știe de lacăte: mergem fără
            if time.time() >= end:
                f.close()
                return False
            time.sleep(.5)
        else:
            break
    _held = f
    return True


# -- fișiere -----------------------------------------------------------------


def write_text(path: Path, text: str, private: bool = False) -> None:
    """Scrie totul sau nimic, chiar dacă se ia curentul la mijloc."""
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
    """Conținutul sau `default` dacă fișierul lipsește ori e stricat."""
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return default


# -- procese -----------------------------------------------------------------


class Watch:
    """Păzește procese ffmpeg: le oprește la cerere, chiar dacă suntem blocați citind din ele, sau dacă nu mai dau semne de viață."""

    def __init__(self, *procs, cancel: threading.Event | None = None, idle: float = 180):
        self.procs, self.cancel, self.limit = list(procs), cancel, idle
        self.why, self.ticks = "", 0
        self._end = threading.Event()

    def beat(self) -> None:
        self.ticks = 0

    def patience(self, idle: float) -> None:
        self.limit, self.ticks = idle, 0

    def _run(self) -> None:
        # numărăm bătăi, nu ceasul: un laptop care a dormit nu înseamnă un proces blocat
        while not self._end.wait(.5):
            self.ticks += 1
            if self.cancel is not None and self.cancel.is_set():
                self.why = "cancel"
            elif self.ticks * .5 > self.limit:
                self.why = "stall"
                log.warning("proces blocat, îl opresc: %s", " ".join(map(str, self.procs[0].args))[:400])
            if self.why:
                for p in self.procs:
                    if p.poll() is None:
                        p.kill()
                return

    def __enter__(self) -> "Watch":
        for p in self.procs:  # fără memorie, sistemul să oprească o randare, care se reia, nu toată aplicația
            try:
                Path(f"/proc/{p.pid}/oom_score_adj").write_text("900")
            except OSError:
                pass
        self._th = threading.Thread(target=self._run, daemon=True, name="paza")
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
            raise MediaError("ffmpeg nu a mai înaintat și l-am oprit. Fișierul poate fi deteriorat în zona aceasta.") from None
