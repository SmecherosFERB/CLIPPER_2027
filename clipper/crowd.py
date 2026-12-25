"""What the people who watched a stream did: which moments they clipped and when the chat laughed.

Twitch tells every clip made from a recording, with its views, and gives back the chat around any moment. YouTube gives the chat of a past
stream from beginning to end. All of it is public, read at a pace the sites accept, while the video downloads. Nothing here is required:
if a site does not answer, the clips are chosen without it.
"""
from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from collections import Counter
from pathlib import Path

import numpy as np

from .safe import read_json, write_json
from .signals import HOP, grid, rank01, smooth

log = logging.getLogger("clipper")
# How a chat laughs or cannot believe it, in the languages and emotes seen most
LAUGH = re.compile(r"(?<!\w)(?:l+o+l+(?:o+l+|s|z|w)*|l+u+l+w?|lmf?a+o+\w*|rofl|kekw?|kek\w*|omega\w*|\w*lul|\w*kekw?|icant|jaja\w*|(?:ha){2,}\w*|(?:he){2,}\w*|(?:ah){2,}\w*|x+d+|kkk+|mdr+|ptdr|rs(?:rs)+"
                   r"|po+g+(?:s|u|gers|gies|champ\w*)?|\w*pog|wtf+|omf?g+|holy|no way|wha+t{2,}|huh+|a?y+o{2,}|clip(?: it| that)?|w{3,}|5{3,}|^what(?=\W*$))(?!\w)|[😂🤣💀😭😹🔥]|[wｗ草]{3,}|[ㅋㅎ]{2,}|ха(?:ха)+|хд", re.I)
SAMPLES, EVERY, TOGETHER = 700, 15, 30  # at most this many looks at the chat, this far apart at least (s), asked for in groups of so many
LATE = 13.0  # s from the moment itself to the messages about it: measured on nine streams, against the clips made by their viewers
PAUSE = 3.4  # s between groups: what Twitch accepts before it answers with nothing


def _chat_rows(edges) -> list[tuple[float, str]]:
    out = []
    for x in edges or []:
        n = x.get("node") or {}
        t = n.get("contentOffsetSeconds")
        if isinstance(t, (int, float)):
            out.append((float(t), "".join(str(f.get("text") or "") for f in (n.get("message") or {}).get("fragments") or [])))
    return out


def _loud(rows: list[tuple[float, str]]) -> float:
    return sum(max(bool(LAUGH.search(t)), .5 * (t.isupper() and len(t.strip()) > 2)) for _, t in rows) / len(rows)


def look(rows: list[tuple[float, str]]) -> list[float] | None:
    """One look at the chat: when, how many messages per second, which part of them laugh or shout."""
    if len(rows) < 3:
        return None
    a, b = rows[0][0], rows[-1][0]
    return [round((a + b) / 2, 1), round(len(rows) / max(1, b - a + 1), 2), round(_loud(rows), 3)]


def _query(vid: str, what: str, which: str, fields: str) -> dict:
    return {"query": f'{{ video(id:"{vid}"){{ {what}({which}){{ edges{{ {fields} }} pageInfo{{hasNextPage}} }} }} }}'}


def twitch(ask, vid: str, duration: float, stop, save) -> None:
    """`ask` sends a query and returns the answer. `save` keeps what is known so far."""
    got: dict = dict(clips=[], chat=[])
    after = ""
    for _ in range(30):
        r = ask(_query(vid, "clips", "first:100" + (f', after:"{after}"' if after else ""), "cursor node{ title viewCount videoOffsetSeconds durationSeconds }"))
        page = ((r.get("data") or {}).get("video") or {}).get("clips") or {}
        rows = page.get("edges") or []
        for x in rows:
            n = x.get("node") or {}
            s, d = n.get("videoOffsetSeconds"), n.get("durationSeconds")
            if isinstance(s, (int, float)) and isinstance(d, (int, float)) and 0 < s <= duration:  # the offset is where the clip ends: compared by sound with the recording
                got["clips"].append([round(max(0, s - d), 1), s, int(n.get("viewCount") or 0), str(n.get("title") or "")[:120]])
        after = rows[-1].get("cursor") if rows else ""
        if stop() or not after or not (page.get("pageInfo") or {}).get("hasNextPage"):
            break
        time.sleep(.2)
    save(got)
    step = max(EVERY, duration / SAMPLES)
    left = [int(k * step) for k in range(int(duration / step))]
    left = left[::4] + left[1::4] + left[2::4] + left[3::4]  # the whole stream roughly first, then in more and more detail
    empty = 0
    while left and not stop() and empty < 6:
        part = left[:TOGETHER]
        r = ask([_query(vid, "comments", f"contentOffsetSeconds:{t}", "node{ contentOffsetSeconds message{fragments{text}} }") for t in part])
        found = [_chat_rows((((x.get("data") or {}).get("video") or {}).get("comments") or {}).get("edges")) for x in (r if isinstance(r, list) else [])]
        got["chat"] += [x for rows in found if (x := look(rows))]
        left = left[TOGETHER:] + [t for t, rows in zip(part, found) if not rows and empty < 2]  # no answer: once more at the end
        empty = 0 if any(found) else empty + 1
        save(got)
        for _ in range(round((PAUSE + 4 * empty) * 10)):
            if stop():
                break
            time.sleep(.1)


def youtube_chat(f: Path) -> list[list[float]]:
    """The looks at a chat downloaded by yt-dlp, one message on a line."""
    rows: list[tuple[float, str]] = []
    with f.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            try:
                a = json.loads(line)["replayChatItemAction"]
                t = int(a["videoOffsetTimeMsec"]) / 1000
                for x in a["actions"]:
                    m = x["addChatItemAction"]["item"]["liveChatTextMessageRenderer"]["message"]["runs"]
                    rows.append((t, " ".join(str(p.get("text") or (p.get("emoji") or {}).get("emojiId") or "") for p in m)))
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
    rows = sorted(x for x in rows if x[0] > 0)  # what was written before the start has no place
    out, k = [], 0
    while k < len(rows):
        j = k
        while j < len(rows) and rows[j][0] < rows[k][0] + EVERY:
            j += 1
        seen = rows[k:j]
        if len(seen) >= 3:
            out.append([round(rows[k][0] + EVERY / 2, 1), round(len(seen) / EVERY, 2), round(_loud(seen), 3)])
        k = j
    return out


def settle(folder: Path, patience: float = 20) -> dict:
    """What is known by now, after waiting a little for what is still coming."""
    if w := _busy.pop(folder.name, None):
        w.finish(patience)
    d = read_json(folder / "crowd.json", {})
    return d if isinstance(d, dict) else {}


_busy: dict[str, Watch] = {}


class Watch(threading.Thread):
    """Gathers it while the video downloads."""

    def __init__(self, info: dict, dest: Path, opts: dict, yt_dlp, cancelled):
        super().__init__(daemon=True)
        self.info, self.dest, self.opts, self.lib, self.cancelled = info, dest, opts, yt_dlp, cancelled
        self.end = threading.Event()
        self.kind = {"TwitchVod": "twitch", "Youtube": "youtube"}.get(str(info.get("extractor_key")), "")
        if self.kind == "youtube" and not (isinstance(info.get("subtitles"), dict) and info["subtitles"].get("live_chat")):
            self.kind = ""

    def begin(self) -> None:
        """Goes on during the analysis too; `settle` ends it when the answer is needed."""
        if old := _busy.get(self.dest.name):
            old.end.set()
        _busy[self.dest.name] = self
        self.start()

    def _over(self) -> bool:
        return self.end.is_set() or self.cancelled()

    def _save(self, got: dict) -> None:
        write_json(self.dest / "crowd.json", dict(got, site=self.kind))

    def run(self) -> None:
        try:
            if self.kind == "twitch":
                with self.lib.YoutubeDL(self.opts) as y:
                    ie = y.get_info_extractor("TwitchVod")
                    vid = re.sub(r"\D", "", str(self.info.get("id")))
                    twitch(lambda q: ie._download_base_gql(vid, q, "Asking what the viewers liked"), vid, float(self.info.get("duration") or 0), self._over, self._save)
            elif self.kind == "youtube":
                self._youtube()
        except Exception as e:
            log.info("what the viewers did is not known: %s: %s", type(e).__name__, str(e)[:200])

    def _youtube(self) -> None:
        class Enough(Exception):
            pass

        def hook(_):
            if self._over():
                raise Enough
        f = self.dest / "chat.json"
        try:
            with self.lib.YoutubeDL(self.opts | {"progress_hooks": [hook]}) as y:
                y.dl(str(f), {**self.info, **self.info["subtitles"]["live_chat"][0]}, subtitle=True)
        except Enough:
            pass
        finally:
            parts = [x for x in (f, f.with_name(f.name + ".part")) if x.exists()]
            if parts and not self.cancelled():
                self._save(dict(clips=[], chat=youtube_chat(parts[0])))
            for x in self.dest.glob("chat.json*"):
                x.unlink(missing_ok=True)

    def finish(self, patience: float) -> None:
        """Waits a little for what is missing, then goes on with what there is."""
        until = time.time() + patience
        while self.is_alive() and time.time() < until and not self.cancelled():
            self.join(.25)
        self.end.set()
        self.join(5)


def names(folder: Path, start: float, end: float, most: int = 2) -> list[str]:
    """What viewers called this moment, if they gave it a real name."""
    d = read_json(folder / "crowd.json", {})
    clips = d.get("clips") or [] if isinstance(d, dict) else []
    same = Counter(x[3] for x in clips)  # a clip without a name of its own has the name of the stream
    out: list[str] = []
    for s, e, _, title in sorted(clips, key=lambda x: -x[2]):
        t = " ".join(re.sub(r"https?://\S+|[#@]\S+", "", title).split())
        if min(e, end) - max(s, start) > .6 * min(e - s, end - start) and same[title] < 3 and 2 <= len(t.split()) <= 14 and t.lower() not in (x.lower() for x in out):
            out.append(t[:1].upper() + t[1:])
    return out[:most]


def together(a: np.ndarray | None, b: np.ndarray | None) -> np.ndarray | None:
    """What people replayed and what they did live, as one."""
    if a is None or b is None:
        return b if a is None else a
    return (rank01(a) + rank01(b)) / 2


def liked(d: dict, duration: float) -> np.ndarray | None:
    """How much the viewers liked each moment, 0..1, from the clips they made and from the chat. None if too little is known."""
    n = grid(duration)
    t = (np.arange(n) + .5) * HOP
    clips = [x for x in d.get("clips") or [] if x[1] > x[0]]
    chat = sorted(x for x in d.get("chat") or [] if 0 <= x[0] <= duration)
    made = None
    if len(clips) >= 3:
        made = np.zeros(n, np.float32)
        for s, e, views, *_ in clips:
            made[int(s / HOP):max(int(s / HOP) + 1, int(math.ceil(e / HOP)))] += 1 + 1.5 * math.log10(1 + views)
        made = smooth(made, 4)
        made = np.log1p(made) / max(1e-6, float(np.log1p(made).max()))
    said = None
    if len(chat) >= 12 and chat[-1][0] - chat[0][0] > .5 * duration:
        c = np.array(chat, np.float32)
        y = np.convolve(np.pad(c[:, 1] * (.1 + c[:, 2]), 1, mode="edge"), [.25, .5, .25], "valid")
        said = np.interp(t + LATE, c[:, 0], np.argsort(np.argsort(y, kind="stable"), kind="stable") / max(1, len(y) - 1)).astype(np.float32)
    if made is None or said is None:
        return made if said is None else said
    return .65 * made + .35 * said
