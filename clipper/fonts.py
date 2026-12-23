"""Text fonts: the ones that come with the app and the ones uploaded by the user."""
from __future__ import annotations

import functools
import shutil
import struct
from pathlib import Path

from .config import DATA
from .config import FONTS as BUNDLED

MINE = DATA / "fonts"  # uploaded fonts + copies of the bundled ones: libass reads a single folder

# name -> (file, the height libass uses relative to the em). Dividing by it makes "size" mean
# the same thing for every font and match font-size in the CSS preview.
BUILTIN = {
    "Montserrat ExtraBold": "Montserrat-800.ttf", "Poppins ExtraBold": "Poppins-800.ttf", "Rubik ExtraBold": "Rubik-800.ttf",
    "Bricolage Grotesque ExtraBold": "BricolageGrotesque-800.ttf", "Unbounded ExtraBold": "Unbounded-800.ttf", "Space Grotesk": "SpaceGrotesk-700.ttf",
    "Inter": "Inter-700.ttf", "Archivo Black": "ArchivoBlack-400.ttf", "Anton": "Anton-400.ttf", "Bebas Neue": "BebasNeue-400.ttf",
    "Oswald": "Oswald-700.ttf", "Barlow Condensed ExtraBold": "BarlowCondensed-800.ttf", "Baloo 2 ExtraBold": "Baloo2-800.ttf",
    "Bangers": "Bangers-400.ttf", "Playfair Display ExtraBold": "PlayfairDisplay-800.ttf", "Caveat": "Caveat-700.ttf",
}
BOLD = {"Oswald", "Inter", "Space Grotesk", "Caveat"}  # files with weight 700 under the base name


class BadFont(ValueError):
    pass


@functools.lru_cache(maxsize=256)
def read(path: Path, _stamp: float = 0) -> dict:
    """The name and proportions from a TTF/OTF file: only what we need, without a font library."""
    b = path.read_bytes()
    try:
        if b[:4] not in (b"\0\1\0\0", b"OTTO", b"true"):
            raise BadFont("This is not a TTF or OTF font.")
        tab = {}
        for k in range(struct.unpack(">H", b[4:6])[0]):
            tag, _, off, size = struct.unpack(">4sIII", b[12 + 16 * k:28 + 16 * k])
            tab[tag.decode("latin-1")] = off, size
            if off + size > len(b):
                raise BadFont("The font file is incomplete.")
        em = struct.unpack(">H", b[tab["head"][0] + 18:tab["head"][0] + 20])[0]
        o = tab["hhea"][0]
        up, down = struct.unpack(">hh", b[o + 4:o + 8])
        if "OS/2" in tab:  # as libass does
            o = tab["OS/2"][0]
            win = struct.unpack(">HH", b[o + 74:o + 78])
            if sum(win):
                up, down = win[0], -win[1]
        o = tab["name"][0]
        n, texts = struct.unpack(">HH", b[o + 2:o + 6])
        names: dict[int, str] = {}
        for k in range(n):
            plat, _, lang, nid, size, off = struct.unpack(">6H", b[o + 6 + 12 * k:o + 18 + 12 * k])
            raw = b[o + texts + off:o + texts + off + size]
            text = raw.decode("utf-16-be" if plat in (0, 3) else "latin-1", "ignore").replace("\0", "").strip()
            if text and (nid not in names or (plat == 3 and lang == 0x409)):
                names[nid] = text
        measure = _widths(b, tab) / em
        name = names.get(4) or names.get(1)
        if not name or not em or up - down <= 0:
            raise BadFont("The font does not say its name.")
        return dict(name=name[:80].replace(",", " "), line=round((up - down) / em, 4), wide=round(measure, 3))
    except BadFont:
        raise
    except (KeyError, struct.error, IndexError, ZeroDivisionError) as e:
        raise BadFont("The font file is damaged.") from e


def _widths(b: bytes, tab: dict) -> float:
    """The average width of a capital letter, to know how much text fits on a line."""
    o = tab["cmap"][0]
    glyphs = {}
    for k in range(struct.unpack(">H", b[o + 2:o + 4])[0]):
        plat, _, off = struct.unpack(">HHI", b[o + 4 + 8 * k:o + 12 + 8 * k])
        s = o + off
        if struct.unpack(">H", b[s:s + 2])[0] != 4 or plat not in (0, 3):
            continue
        seg = struct.unpack(">H", b[s + 6:s + 8])[0] // 2
        ends, starts = (struct.unpack(f">{seg}H", b[s + x:s + x + 2 * seg]) for x in (14, 16 + 2 * seg))
        delta, rng = (struct.unpack(f">{seg}H", b[s + x:s + x + 2 * seg]) for x in (16 + 4 * seg, 16 + 6 * seg))
        for ch in b"ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            i = next((i for i in range(seg) if ends[i] >= ch), None)
            if i is None or starts[i] > ch:
                continue
            if rng[i]:
                p = s + 16 + 6 * seg + 2 * i + rng[i] + 2 * (ch - starts[i])
                glyphs[ch] = (struct.unpack(">H", b[p:p + 2])[0] + delta[i]) % 65536
            else:
                glyphs[ch] = (ch + delta[i]) % 65536
        break
    many = struct.unpack(">H", b[tab["hhea"][0] + 34:tab["hhea"][0] + 36])[0]
    m = tab["hmtx"][0]
    got = [struct.unpack(">H", b[m + 4 * min(g, many - 1):m + 4 * min(g, many - 1) + 2])[0] for g in glyphs.values() if g]
    return sum(got) / len(got) if got else .62 * struct.unpack(">H", b[tab["head"][0] + 18:tab["head"][0] + 20])[0]


@functools.lru_cache(maxsize=1)
def builtin() -> dict[str, dict]:
    return {n: dict(name=n, file=f, **{k: v for k, v in read(BUNDLED / f).items() if k != "name"}, mine=False) for n, f in BUILTIN.items()}


def mine() -> dict[str, dict]:
    out = {}
    for f in sorted(MINE.glob("my-*")):
        try:
            x = read(f, f.stat().st_mtime)
            out.setdefault(x["name"], x | dict(file=f.name, mine=True))
        except (BadFont, OSError):
            continue
    return out


def every() -> dict[str, dict]:
    return mine() | builtin()


def info(name: str) -> dict:
    return builtin().get(name) or mine().get(name) or builtin()["Montserrat ExtraBold"]


def add(tmp: Path, ext: str) -> str:
    """Takes over an uploaded file. Returns the name of the font."""
    import uuid
    x = read(tmp, tmp.stat().st_mtime)
    if x["name"] in builtin():
        raise BadFont(f"{x['name']} already comes with the app.")
    MINE.mkdir(parents=True, exist_ok=True)
    if old := mine().get(x["name"]):
        (MINE / old["file"]).unlink(missing_ok=True)
    shutil.move(tmp, MINE / f"my-{uuid.uuid4().hex[:8]}{ext}")
    return x["name"]


def folder(names: set[str]) -> Path:
    """The folder where libass finds all these fonts."""
    if not names - builtin().keys():
        return BUNDLED
    for f in BUNDLED.glob("*.ttf"):
        if not (MINE / f.name).exists():
            shutil.copy(f, MINE / f.name)
    return MINE


def path(name: str) -> Path:
    x = info(name)
    return (MINE if x["mine"] else BUNDLED) / x["file"]
