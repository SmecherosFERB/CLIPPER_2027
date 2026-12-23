"""Subtitrări animate (ASS, desenate de libass) + export SRT."""
from __future__ import annotations

import re

from . import lexicon as lx
from .models import Brand, Captions, HookTitle

# nume -> (fișier, înălțimea folosită de libass raportată la em). Împărțind la ea, „mărimea” înseamnă
# același lucru pentru orice font și coincide cu font-size din previzualizarea CSS.
FONT_INFO = {
    "Montserrat ExtraBold": ("Montserrat-800.ttf", 1.5620),
    "Poppins ExtraBold": ("Poppins-800.ttf", 1.7620),
    "Rubik ExtraBold": ("Rubik-800.ttf", 1.5320),
    "Archivo Black": ("ArchivoBlack-400.ttf", 1.3470),
    "Anton": ("Anton-400.ttf", 1.7334),
    "Bebas Neue": ("BebasNeue-400.ttf", 1.3000),
    "Oswald": ("Oswald-700.ttf", 1.7020),
    "Barlow Condensed ExtraBold": ("BarlowCondensed-800.ttf", 1.3490),
    "Baloo 2 ExtraBold": ("Baloo2-800.ttf", 1.5740),
    "Bangers": ("Bangers-400.ttf", 1.7570),
    "Inter": ("Inter-700.ttf", 1.4302),
}
FONTS = list(FONT_INFO)
_BOLD = {"Oswald", "Inter"}  # fișiere cu greutatea 700 sub numele de bază


def ass_size(font: str, em_px: float) -> float:
    return em_px * FONT_INFO.get(font, ("", 1.5))[1]


def col(hexa: str, alpha: int = 0) -> str:
    r, g, b = hexa[1:3], hexa[3:5], hexa[5:7]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def esc(t: str) -> str:
    return t.replace("\\", "\u29f5").replace("{", "(").replace("}", ")").replace("\n", " ")


def ts(t: float) -> str:
    c = int(round(max(0, t) * 100))
    return f"{c // 360000}:{c // 6000 % 60:02d}:{c // 100 % 60:02d}.{c % 100:02d}"


def shown(word: str, st: Captions, censor: bool) -> str:
    w = word
    if censor and lx.is_profane(w):
        core = re.sub(r"^\W+|\W+$", "", w)
        w = w.replace(core, core[0] + "*" * max(1, len(core) - 2) + (core[-1] if len(core) > 2 else ""))
    if not st.punctuation:
        w = re.sub(r"[.,;:…\"“”„]+$|^[\"“”„¿¡]+", "", w)
    return w.upper() if st.uppercase else w


def groups(words: list[dict], max_words: int, max_chars: int) -> list[list[dict]]:
    """Rupe la pauze, la final de propoziție și când rândul s-ar umple."""
    out: list[list[dict]] = []
    cur: list[dict] = []
    for i, w in enumerate(words):
        if cur:
            chars = sum(len(x["t"]) + 1 for x in cur) + len(w["t"])
            if (len(cur) >= max_words or chars > max_chars or w["s"] - cur[-1]["e"] > .6
                    or cur[-1]["t"][-1:] in ".?!…"):
                out.append(cur)
                cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    # un cuvânt rămas singur la final arată stângaci: îl lipim de grupul dinainte dacă încape
    for i in range(len(out) - 1, 0, -1):
        a, b = out[i - 1], out[i]
        if (len(b) == 1 and max_words >= 3 and len(a) <= max_words and len(a) > 1 and b[0]["s"] - a[-1]["e"] < .35
                and a[-1]["t"][-1:] not in ".?!…" and sum(len(x["t"]) + 1 for x in a) + len(b[0]["t"]) <= max_chars * 1.25):
            a += b
            del out[i]
    return out


def keyword(w: str) -> bool:
    c = re.sub(r"[^\w]", "", w).lower()
    return bool(lx.EMOTION.fullmatch(c) or lx.NUMBER.search(c)) or (len(c) >= 7 and c not in lx.STOP)


def build_ass(words: list[dict], dur: float, W: int, H: int, st: Captions, hook: HookTitle, title: str,
              brand: Brand, censor: bool, seams: list[tuple[float, float, float]] = ()) -> str:
    unit = min(H, W * 16 / 9) / 100  # mărimile rămân egale vizual pe orice format
    fs = st.size * unit  # mărimea em, în pixeli
    k = unit / 19.2  # 1.0 la 1080x1920
    mx = int(W * .07)
    head = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 0",
        "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
        "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Cap,{st.font},{ass_size(st.font, fs):.1f},{col(st.color)},{col(st.color)},{col(st.outline)},{col('#000000', 96)},"
        f"{-1 if st.font in _BOLD else 0},0,0,0,100,100,{st.spacing * k:.1f},0,1,{st.outline_width * k:.1f},{st.shadow * k:.1f},5,{mx},{mx},0,1",
        f"Style: Hook,{hook.font},{ass_size(hook.font, hook.size * unit):.1f},{col(hook.color)},{col(hook.color)},{col(hook.box)},{col(hook.box)},"
        f"{-1 if hook.font in _BOLD else 0},0,0,0,100,100,0,0,3,{16 * k:.1f},0,5,{mx},{mx},0,1",
        f"Style: Small,Inter,{ass_size('Inter', 1.7 * unit):.1f},{col('#FFFFFF', 20)},{col('#FFFFFF')},{col('#000000', 90)},{col('#000000', 120)},"
        f"-1,0,0,0,100,100,0,0,1,{2.5 * k:.1f},0,5,{mx},{mx},0,1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    ev: list[str] = []

    def add(layer, a, b, style, text):
        if b - a >= .01:
            ev.append(f"Dialogue: {layer},{ts(a)},{ts(b)},{style},,0,0,0,,{text}")

    if st.enabled and words:
        _caption_events(add, words, dur, W, H, st, fs, k, mx, censor, seams)
    if hook.enabled and title.strip():
        end = dur if hook.seconds == 0 else min(dur, hook.seconds)
        text = title.strip().upper() if hook.uppercase else title.strip()
        lines = balance(esc(text), max(10, int((W - 2 * mx - 40 * k) / (hook.size * unit * .64))))
        pos = f"\\pos({W // 2},{int(hook.y * H)})"
        add(5, 0, end, "Hook", "{" + pos + "\\fad(0,160)\\fscx88\\fscy88\\t(0,140,\\fscx100\\fscy100)}" + "\\N".join(lines))
    if brand.handle.strip():
        add(4, 0, dur, "Small", f"{{\\pos({W // 2},{int(.925 * H)})}}" + esc(brand.handle.strip()))
    if brand.disclosure.strip():
        add(4, 0, min(dur, 10), "Small", f"{{\\an7\\pos({int(W * .05)},{int(H * .045)})}}" + esc(brand.disclosure.strip()))
    return "\n".join(head + ev) + "\n"


def max_chars(st: Captions, W: int, H: int) -> int:
    unit = min(H, W * 16 / 9) / 100
    narrow = st.font in ("Anton", "Bebas Neue", "Oswald", "Barlow Condensed ExtraBold", "Bangers")
    per = st.size * unit * (.50 if narrow else .74) * (1 if st.uppercase else .86) + st.spacing * unit / 19.2
    return max(6, int(W * .86 / per * st.lines))


def _caption_events(add, words, dur, W, H, st, fs, k, mx, censor, seams):
    mw = 1 if st.animation == "word" else st.max_words
    gs = groups(words, mw, max_chars(st, W, H))
    acc, base = col(st.accent), col(st.color)
    for gi, g in enumerate(gs):
        a = g[0]["s"]
        y = next((v for s0, s1, v in seams if s0 <= a + .05 < s1), st.y)
        pos = f"\\pos({W // 2},{int(y * H)})"
        nxt = gs[gi + 1][0]["s"] if gi + 1 < len(gs) else dur
        b = min(nxt, g[-1]["e"] + .35, dur)
        texts = [esc(shown(w["t"], st, censor)) for w in g]
        keys = [st.keywords and keyword(w["t"]) for w in g]
        inn = "\\fscx82\\fscy82\\t(0,90,\\fscx100\\fscy100)" if st.pop else ""
        if st.animation in ("plain", "word"):
            c = [f"{{\\c{acc}}}{t}{{\\c{base}}}" if q else t for t, q in zip(texts, keys)]
            add(2, a, b, "Cap", "{" + pos + inn + "}" + " ".join(c))
            continue
        for i, w in enumerate(g):
            t0 = a if i == 0 else w["s"]
            t1 = g[i + 1]["s"] if i + 1 < len(g) else b
            lead = "{" + pos + (inn if i == 0 else "") + "}"
            row, glow = [], []
            for j, t in enumerate(texts):
                if st.animation == "highlight":
                    if j == i:
                        grow = "\\fscx108\\fscy108" if st.pop and i else ""
                        back = "\\fscx100\\fscy100" if grow else ""
                        row.append(f"{{\\c{acc}{grow}}}{t}{{\\c{base}{back}}}")
                    else:
                        row.append(f"{{\\c{acc}}}{t}{{\\c{base}}}" if keys[j] else t)
                elif st.animation == "reveal":
                    row.append(t if j <= i and not keys[j] else f"{{\\c{acc}}}{t}{{\\c{base}}}" if j <= i else f"{{\\alpha&HFF&}}{t}{{\\alpha&H00&}}")
                else:  # box: același text, invizibil, cu un contur gros doar pe cuvântul activ
                    row.append(t)
                    glow.append(f"{{\\alpha&H00&}}{t}{{\\alpha&HFF&}}" if j == i else t)
            if glow:
                add(1, t0, t1, "Cap", f"{{{pos}{inn if i == 0 else ''}\\alpha&HFF&\\shad0\\bord{fs * .2:.1f}\\3c{acc}\\c{acc}}}" + " ".join(glow))
            add(2, t0, t1, "Cap", lead + " ".join(row))


def balance(text: str, width: int) -> list[str]:
    """Rânduri de lungimi apropiate, maximum 3."""
    ws = text.split()
    n = min(3, max(1, -(-len(text) // max(1, width))))
    if n == 1:
        return [text]
    target = len(text) / n
    lines, cur = [], ""
    for w in ws:
        if cur and len(lines) < n - 1 and len(cur) + len(w) / 2 > target:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    return lines + [cur]


def build_srt(words: list[dict]) -> str:
    out = []
    for i, g in enumerate(groups(words, 9, 42), 1):
        def f(t):
            ms = int(round(t * 1000))
            return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
        out.append(f"{i}\n{f(g[0]['s'])} --> {f(g[-1]['e'])}\n{' '.join(w['t'] for w in g)}\n")
    return "\n".join(out)
