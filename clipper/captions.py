"""Animated subtitles (ASS, drawn by libass) + SRT export."""
from __future__ import annotations

import itertools
import re

import numpy as np

from . import annotate, fonts
from . import lexicon as lx
from .models import Brand, Captions, End, HookTitle, Note


def ass_size(font: str, em_px: float) -> float:
    return em_px * fonts.info(font)["line"]


def _face(font: str) -> tuple[str, int]:
    """The name as libass finds it + whether bold must be asked for."""
    n = fonts.info(font)["name"]
    return n, -1 if n in fonts.BOLD else 0


def col(hexa: str, alpha: int = 0) -> str:
    r, g, b = hexa[1:3], hexa[3:5], hexa[5:7]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def for_sd(ass: str) -> str:
    """The same subtitles with colors that look right after an old ffmpeg converts them with the wrong matrix."""
    to_709 = np.array([[.2126, .7152, .0722], [-.1146, -.3854, .5], [.5, -.4542, -.0458]])
    to_601 = np.array([[.299, .587, .114], [-.168736, -.331264, .5], [.5, -.418688, -.081312]])
    m = np.linalg.inv(to_601) @ to_709

    def swap(x: re.Match) -> str:
        rgb = m @ [int(x[2][k:k + 2], 16) for k in (4, 2, 0)]
        r, g, b = (int(v) for v in np.clip(np.rint(rgb), 0, 255))
        return f"{x[1]}{b:02X}{g:02X}{r:02X}"
    return re.sub(r"(&H[0-9A-F]{2})([0-9A-F]{6})\b", swap, ass)


_RTL = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")
RTL_FONT = "Rubik ExtraBold"  # the only one of ours with Arabic and Hebrew letters


def rtl(text: str) -> bool:
    """Is it written from right to left (Arabic, Hebrew, Persian, Urdu)? Same rule in preview.tsx."""
    return bool(_RTL.search(text))


def suited(x, text: str):
    """The style with a font that has the letters of the text. Letters taken from another font have other heights and break the box behind them."""
    if not rtl(text) or x.font not in fonts.BUILTIN:
        return x
    return x.model_copy(update=dict(font=RTL_FONT) | (dict(spacing=0) if hasattr(x, "spacing") else {}))  # joined letters cannot be spaced


def _turned(text: str) -> str:
    """Every line starts with an invisible mark that says it runs from right to left, also when its first word is a Latin one."""
    return "{\\fe-1}\u200f" + text.replace("\\N", "\\N\u200f") if rtl(text) else text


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
        w = re.sub(r"[.,;:…\"“”„،؛]+$|^[\"“”„¿¡]+", "", w)
    return w.upper() if st.uppercase else w


def groups(words: list[dict], max_words: int, max_chars: int, by_speaker: bool = False) -> list[list[dict]]:
    """Breaks at pauses, at the end of a sentence, when the line would fill up and, if asked, when someone else speaks."""
    out: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        if cur:
            chars = sum(len(x["t"]) + 1 for x in cur) + len(w["t"])
            if (len(cur) >= max_words or chars > max_chars or w["s"] - cur[-1]["e"] > .6
                    or cur[-1]["t"][-1:] in ".?!…" or (by_speaker and w.get("sp", 0) != cur[-1].get("sp", 0))):
                out.append(cur)
                cur = []
        cur.append(w)
    if cur:
        out.append(cur)
    # a single word left at the end looks clumsy: join it to the previous group if it fits
    for i in range(len(out) - 1, 0, -1):
        a, b = out[i - 1], out[i]
        if (len(b) == 1 and max_words >= 3 and len(a) <= max_words and len(a) > 1 and b[0]["s"] - a[-1]["e"] < .35
                and not (by_speaker and a[-1].get("sp", 0) != b[0].get("sp", 0))
                and a[-1]["t"][-1:] not in ".?!…" and sum(len(x["t"]) + 1 for x in a) + len(b[0]["t"]) <= max_chars * 1.25):
            a += b
            del out[i]
    return out


def keyword(w: str) -> bool:
    c = re.sub(r"[^\w]", "", w).lower()
    return bool(lx.EMOTION.fullmatch(c) or lx.NUMBER.search(c)) or (len(c) >= 7 and c not in lx.STOP)


def build_ass(words: list[dict], dur: float, W: int, H: int, st: Captions, hook: HookTitle, title: str,
              brand: Brand, censor: bool, seams: list[tuple[float, float, float]] = (), end: End | None = None, notes: list[dict] = (), title_y: float | None = None) -> str:
    st, hook = suited(st, " ".join(w["t"] for w in words)), suited(hook, title)
    unit = min(H, W * 16 / 9) / 100  # sizes stay visually equal in any format
    fs = st.size * unit  # em size, in pixels
    k = unit / 19.2  # 1.0 at 1080x1920
    mx = int(W * .07)
    face, bold = _face(st.font)
    cap = f"{face},{ass_size(st.font, fs):.1f}"
    head = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}", "WrapStyle: 0",
        "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
        "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Cap,{cap},{col(st.color)},{col(st.color)},{col(st.outline)},{col('#000000', 96)},"
        f"{bold},0,0,0,100,100,{st.spacing * k:.1f},0,1,{st.outline_width * k:.1f},{st.shadow * k:.1f},5,{mx},{mx},0,1",
        # BorderStyle 4 = one panel behind all the lines; the text itself is drawn by the layers above
        f"Style: Plate,{cap},{col(st.color, 255)},{col(st.color, 255)},{col(st.outline, 255)},{col(st.plate_color, round(255 * (1 - st.plate_opacity)))},"
        f"{bold},0,0,0,100,100,{st.spacing * k:.1f},0,4,0,{fs * .32:.1f},5,{mx},{mx},0,1",
        # BorderStyle 3 = a rectangle behind the text; here only the spoken word shows its own
        f"Style: Box,{cap},{col(st.accent)},{col(st.accent)},{col(st.accent)},{col(st.accent)},"
        f"{bold},0,0,0,100,100,{st.spacing * k:.1f},0,3,1,0,5,{mx},{mx},0,1",
        f"Style: Small,Inter,{ass_size('Inter', 1.7 * unit):.1f},{col('#FFFFFF', 20)},{col('#FFFFFF')},{col('#000000', 90)},{col('#000000', 120)},"
        f"-1,0,0,0,100,100,0,0,1,{2.5 * k:.1f},0,5,{mx},{mx},0,1"]
    ev: list[str] = []

    def add(layer, a, b, style, text):
        if b - a >= .01:
            ev.append(f"Dialogue: {layer},{ts(a)},{ts(b)},{style},,0,0,0,,{text}")

    if st.enabled and words:
        _caption_events(add, words, dur, W, H, st, fs, k, mx, censor, seams)
    if hook.enabled and title.strip():
        head.append(_title_style("Hook", hook, unit, k, mx))
        _title(add, "Hook", hook, title, 0, dur if hook.seconds == 0 else min(dur, hook.seconds), W, H, unit, k, mx, hook.uppercase, at=title_y)
    if end and end.enabled and end.text.strip():
        end = suited(end, end.text)
        head.append(_title_style("End", end, unit, k, mx))
        a = max(0, dur - end.seconds)
        gs = split(words, st, W, H) if st.enabled else []
        near = [level(g[0]["s"], st, seams) for g, b in zip(gs, ends(gs, dur)) if b > a]
        _title(add, "End", end, end.text, a, dur, W, H, unit, k, mx, at=end_height(end, st, near, W, H))
    for i, x in enumerate(notes):
        t = suited(x["note"], x["note"].text)
        head.append(_title_style(f"Note{i}", t, unit, k, mx))
        _title(add, f"Note{i}", t, t.text, x["a"], x["b"], W, H, unit, k, mx, cx=t.x)
    if brand.handle.strip():
        add(4, 0, dur, "Small", f"{{\\pos({W // 2},{int(brand.handle_y * H)})}}" + esc(brand.handle.strip()))
    if brand.disclosure.strip():
        add(4, 0, min(dur, 10), "Small", f"{{\\an7\\pos({int(W * .05)},{int(H * .045)})}}" + esc(brand.disclosure.strip()))
    return "\n".join([*head, "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text", *ev]) + "\n"


def _title_style(name: str, t: HookTitle | End | Note, unit: float, k: float, mx: int) -> str:
    face, bold = _face(t.font)
    em = t.size * unit
    kind = {"box": f"3,{16 * k:.1f},0", "outline": f"1,{em * .11:.1f},0", "plain": f"1,0,{em * .06:.1f}"}[t.style]
    edge = col(t.box) if t.style != "plain" else col("#000000", 110)
    return (f"Style: {name},{face},{ass_size(t.font, em):.1f},{col(t.color)},{col(t.color)},{edge},{edge},"
            f"{bold},0,0,0,100,100,0,0,{kind},5,{mx},{mx},0,1")


def rows_of(t: HookTitle | End | Note, text: str, W: int, unit: float) -> list[str]:
    t = suited(t, text)
    room = W * .86 - (32 * unit / 19.2 if t.style == "box" else 0)
    return balance(text, t.font, room / (t.size * unit))


def end_height(end: End, st: Captions, levels: list[float], W: int, H: int) -> float:
    """Where the closing text goes: where it was asked to, or just above the subtitles if it would cover them. Same rule in preview.tsx."""
    unit, y = min(H, W * 16 / 9) / 100, end.y
    need = (st.lines * st.size * .62 + len(rows_of(end, end.text, W, unit)) * end.size * .75 + 1.4) * unit / H
    for at in levels:
        if abs(y - at) < need:
            y = at - need if at - need > .06 else at + need
    return y


def title_height(t: HookTitle, text: str, st: Captions, heads: list, levels: list[float], W: int, H: int) -> float:
    """Where the title goes: where it was asked to, or the nearest place where it covers neither a face nor the subtitles.
    heads = the faces at a few moments while the title is shown; levels = the heights of the subtitles then."""
    if not t.smart or not text.strip() or not heads:
        return t.y
    t, unit = suited(t, text), min(H, W * 16 / 9) / 100
    rows, em = rows_of(t, text.upper() if t.uppercase else text, W, unit), t.size * unit
    high = (len(rows) * em * fonts.info(t.font)["line"] + 32 * unit / 19.2) / H / 2
    wide = (max(fonts.width(t.font, x) for x in rows) * em + 32 * unit / 19.2) / W / 2
    need = high + (min(2, st.lines) * st.size * .62 + .6) * unit / H

    def cost(y: float) -> float:
        hidden = sum(max(0, min(y + high, d) - max(y - high, b)) / (d - b) * max(0, min(.5 + wide, c) - max(.5 - wide, a)) / (c - a)
                     for faces in heads for a, b, c, d in faces) / len(heads)
        crossed = max((max(0, need - abs(y - v)) / need for v in levels), default=0)
        return abs(y - t.y) + 3 * hidden + 2 * crossed
    low, top = max(.07 + high, 0), .8 - high  # where no app puts its buttons
    return t.y if cost(t.y) < .12 else min((t.y, *(round(low + k * .01, 3) for k in range(int((top - low) * 100) + 1))), key=cost)


def _title(add, style: str, t: HookTitle | End | Note, text: str, a: float, b: float, W, H, unit, k, mx, upper=False, at: float | None = None, cx: float = .5) -> None:
    text = text.strip().upper() if upper else text.strip()
    lines = [esc(x) for x in rows_of(t, text, W, unit)]
    x, y = int(cx * W), int((t.y if at is None else at) * H)
    pos = f"\\pos({x},{y})"
    go = {"none": pos, "fade": pos + "\\fad(220,160)", "pop": pos + "\\fad(0,160)\\fscx88\\fscy88\\t(0,140,\\fscx100\\fscy100)",
          "slide": f"\\move({x - W},{y},{x},{y},0,260)\\fad(0,160)"}[t.entrance]
    add(5, a, b, style, "{\\q2" + go + "}" + _turned("\\N".join(lines)))


def max_chars(st: Captions, W: int, H: int) -> int:
    unit = min(H, W * 16 / 9) / 100
    per = st.size * unit * max(.45, fonts.info(st.font)["wide"]) * (1 if st.uppercase else .86) + st.spacing * unit / 19.2
    return max(6, int(W * .86 / per * st.lines))


def split(words: list[dict], st: Captions, W: int, H: int) -> list[list[dict]]:
    """The words shown together, as this style asks."""
    return groups(words, 1 if st.animation == "word" else st.max_words, max_chars(st, W, H), st.by_speaker)


def layout(texts: list[str], st: Captions, W: int, H: int) -> tuple[list[int], float]:
    """Where the rows begin, and how much smaller the letters must be (1 = as asked) so that the longest word still fits.
    Decided here once, so that the preview and the render never break the text in different places and rows do not jump when a word grows."""
    unit = min(H, W * 16 / 9) / 100
    fs, gap, room = st.size * unit, st.spacing * unit / 19.2, W * .86
    size = [fonts.width(st.font, t) * fs + len(t) * gap for t in texts]
    space = fonts.width(st.font, " ") * fs + gap
    grows = .08 * max(size, default=0) if st.pop and st.animation in ("highlight", "underline") else 0

    def longest(cuts) -> float:
        return max(sum(size[a:b]) + space * (b - a - 1) for a, b in itertools.pairwise((0, *cuts, len(size)))) + grows
    cuts, need = (), longest(())
    while need > room and len(cuts) < min(len(size) - 1, 4) and (len(cuts) + 1 < st.lines or need * .86 > room):  # slightly smaller letters rather than one row too many
        cuts, need = min(((c, longest(c)) for c in itertools.combinations(range(1, len(size)), len(cuts) + 1)), key=lambda x: x[1])
    return list(cuts), min(1.0, room / need) if need else 1.0


def ends(gs: list[list[dict]], dur: float) -> list[float]:
    """When each group leaves the screen."""
    return [min(gs[i + 1][0]["s"] if i + 1 < len(gs) else dur, g[-1]["e"] + .35, dur) for i, g in enumerate(gs)]


def level(a: float, st: Captions, seams) -> float:
    return next((v for s0, s1, v in seams if s0 <= a + .05 < s1), st.y)


def stickers(gs: list[list[dict]], dur: float, W: int, H: int, st: Captions, seams=(), end: End | None = None, censor: bool = False) -> list[dict]:
    """The emoji: when, which and where. x, y = center and size = width, all as a share of the frame width or height.
    They make room for the closing text."""
    if not (st.enabled and st.emoji):
        return []
    unit = min(H, W * 16 / 9) / 100
    fs, size = st.size * unit, st.size * unit * st.emoji_size
    if end and end.enabled and end.text.strip():
        dur = max(0, dur - end.seconds)
    out: list[dict] = []
    for g, b in zip(gs, ends(gs, dur)):
        w = next((w for w in g if w.get("em") in annotate.catalog()), None)
        if not w:
            continue
        rows = 1 + len(layout([shown(x["t"], st, censor) for x in g], st, W, H)[0])
        far = rows * fs * 1.2 / 2 + size * .56
        y = level(g[0]["s"], st, seams) * H + (far if st.emoji_pos == "below" else -far)
        x = {"center": W / 2, "left": W * .07 + size / 2, "right": W * .93 - size / 2}[st.align]
        a = w["s"]
        if a > dur - .3:
            continue
        if out and a < out[-1]["b"]:
            out[-1]["b"] = round(a, 3)
        out.append(dict(a=round(a, 3), b=round(min(dur, max(b, a + .9)), 3), em=w["em"], file=annotate.catalog()[w["em"]][0],
                        x=round(x / W, 4), y=round(min(H - size / 2, max(size / 2, y)) / H, 4), size=round(size / W, 4)))
    return out


def ink(st: Captions, sp: int) -> str:
    """The text color of a speaker."""
    return (st.color, st.color2, st.color3)[max(0, sp) % 3] if st.by_speaker else st.color


def _caption_events(add, words, dur, W, H, st, fs, k, mx, censor, seams):
    whole = fs
    gs = split(words, st, W, H)
    acc = col(st.accent)
    x, an = {"left": (mx, 4), "center": (W // 2, 5), "right": (W - mx, 6)}[st.align]
    dim = f"\\alpha&H{round(255 * st.dim):02X}&"
    grow = "\\fscx108\\fscy108" if st.pop else ""
    back = "\\fscx100\\fscy100" if grow else ""
    for g, b in zip(gs, ends(gs, dur)):
        a, y = g[0]["s"], int(level(g[0]["s"], st, seams) * H)
        base = col(ink(st, g[0].get("sp", 0)))
        texts = [esc(shown(w["t"], st, censor)) for w in g]
        cuts, fit = layout(texts, st, W, H)
        fs = whole * fit

        def lay(parts, cuts=tuple(cuts)):
            return _turned("".join(("" if not i else "\\N" if i in cuts else " ") + x for i, x in enumerate(parts)))
        fixed = f"\\an{an}\\q2" + (f"\\fs{ass_size(st.font, fs):.1f}" if fit < 1 else "") + (f"\\frz{-st.angle:.1f}" if st.angle else "")
        pos = f"{fixed}\\pos({x},{y})"
        first = pos
        if st.pop:
            step = int(fs * .7)
            first = {"pop": pos + "\\fscx82\\fscy82\\t(0,90,\\fscx100\\fscy100)", "fade": pos + "\\fad(130,0)",
                     "rise": f"{fixed}\\move({x},{y + step},{x},{y},0,130)\\fad(90,0)", "drop": f"{fixed}\\move({x},{y - step},{x},{y},0,130)\\fad(90,0)",
                     "blur": pos + f"\\blur{fs * .15:.1f}\\t(0,160,\\blur0)\\fad(90,0)"}[st.entrance]
        ink_ = f"\\c{base}" if st.by_speaker else ""
        keys = [w.get("hi") or (st.keywords and st.animation != "box" and keyword(w["t"])) for w in g]
        if st.plate:
            add(0, a, b, "Plate", "{" + first + "}" + lay(texts))
        if st.animation in ("plain", "word"):
            c = [f"{{\\c{acc}}}{t}{{\\c{base}}}" if q else t for t, q in zip(texts, keys)]
            add(2, a, b, "Cap", "{" + first + ink_ + "}" + lay(c))
            continue
        if st.animation == "karaoke":  # the color flows through the words as they are said
            row, t = [], a
            for w, x_ in zip(g, texts):
                wait, long = max(0, w["s"] - t), max(.01, w["e"] - max(t, w["s"]))
                row.append((f"{{\\k{round(wait * 100)}}}" if wait >= .01 else "") + (f"{{\\2c{acc}\\kf{round(long * 100)}}}{x_}{{\\2c{base}}}" if w.get("hi") else f"{{\\kf{round(long * 100)}}}{x_}"))
                t = max(t, w["s"]) + long
            add(2, a, b, "Cap", f"{{{first}\\1c{acc}\\2c{base}}}" + lay(row))
            continue
        for i, w in enumerate(g):
            t0 = a if i == 0 else w["s"]
            t1 = g[i + 1]["s"] if i + 1 < len(g) else b
            lead = first if i == 0 else pos
            row, under = [], []
            for j, t in enumerate(texts):
                here = j == i
                if st.animation == "reveal":
                    row.append(t if j <= i and not keys[j] else f"{{\\c{acc}}}{t}{{\\c{base}}}" if j <= i else f"{{\\alpha&HFF&}}{t}{{\\alpha&H00&}}")
                    continue
                if here and st.animation in ("highlight", "underline"):
                    line = "\\u1" if st.animation == "underline" else ""
                    big = grow if i else ""
                    word = f"{{\\c{acc}{big}{line}}}{t}{{\\c{base}{back if big else ''}{'\\u0' if line else ''}}}"
                else:
                    word = f"{{\\c{acc}}}{t}{{\\c{base}}}" if keys[j] and not (here and st.animation == "box") else t
                row.append(word if here or not st.dim else f"{{{dim}}}{word}{{\\alpha&H00&}}")
                if st.animation in ("box", "glow"):  # the same text, invisible, with a thick outline only on the active word
                    under.append(f"{{\\alpha&H00&}}{t}{{\\alpha&HFF&}}" if here else t)
            if under and st.animation == "glow":
                add(1, t0, t1, "Cap", f"{{{lead}\\alpha&HFF&\\shad0\\bord{fs * .1:.1f}\\blur{fs * .14:.1f}\\3c{acc}\\c{acc}}}" + lay(under))
            elif under:  # rectangles from wide and low to narrow and tall: together, one with round corners
                for q in range(6):
                    turn = np.pi / 2 * q / 5
                    add(1, t0, t1, "Box", f"{{{lead}\\alpha&HFF&\\xbord{fs * (.06 + .1 * np.cos(turn)):.1f}\\ybord{fs * .1 * np.sin(turn):.1f}}}" + lay(under))
            add(2, t0, t1, "Cap", "{" + lead + ink_ + "}" + lay(row))


def balance(text: str, font: str, room: float) -> list[str]:
    """As few rows as fit, of similar length: the same rule as `text-wrap: balance` in the browser. `room` is in units of the letter size."""
    ws = text.split()
    size, space = [fonts.width(font, w) for w in ws], fonts.width(font, " ")

    def fill(most: float) -> list[list[int]]:
        rows, used = [], 0.0
        for k, w in enumerate(size):
            if rows and used + space + w <= most:
                rows[-1].append(k)
                used += space + w
            else:
                rows.append([k])
                used = w
        return rows
    best = fill(room)
    for most in sorted({round(sum(size[a:b]) + space * (b - a - 1) + 1e-4, 5) for a in range(len(ws)) for b in range(a + 1, len(ws) + 1)}):
        if most <= room and most >= max(size) and len(rows := fill(most)) == len(best):
            best = rows
            break
    return [" ".join(ws[k] for k in r) for r in best]


def build_srt(words: list[dict]) -> str:
    out = []
    for i, g in enumerate(groups(words, 9, 42), 1):
        def f(t):
            ms = int(round(t * 1000))
            return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
        out.append(f"{i}\n{f(g[0]['s'])} --> {f(g[-1]['e'])}\n{' '.join(w['t'] for w in g)}\n")
    return "\n".join(out)
