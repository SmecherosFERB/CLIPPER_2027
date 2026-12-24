"""The transcript of a whole video: sentences, files, search by meaning."""
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from clipper import brain, store, transcript
from clipper.models import Project, Source
from clipper.server import app

SAID = ["I lost all my money that year.", "Yes.", "Then we moved to a smaller house near the river.", "The dog loved it there, every single day."]


@pytest.fixture
def video():
    p = Project(source=Source(kind="file", file="source.mp4", title="Ion și Ana", duration=60), status="ready")
    store.add(p)
    words, t = [], 1.0
    for x in SAID:
        for w in x.split():
            words.append([round(t, 2), round(t + .3, 2), w])
            t += .35
        t += 3
    (store.folder(p.id) / "words.json").write_text(json.dumps(dict(lang="en", kind="whisper", words=words)), "utf-8")
    yield p.id
    store.delete(p.id)


def test_reading_and_files(video):
    with TestClient(app) as c:
        url = f"/api/projects/{video}/transcript"
        assert [r[2] for r in c.get(url).json()["rows"]] == SAID
        txt, srt = c.get(url + "?form=txt"), c.get(url + "?form=srt")
        assert txt.text.startswith("[0:00:01] I lost all my money that year.\n\n[0:00:") and "Ion" in txt.headers["content-disposition"] and srt.text.startswith("1\n00:00:01,000 --> ")
        assert c.get(url + "?form=doc").status_code == 422 and c.get("/api/projects/aaaaaaaaaa/transcript").status_code == 404
        (store.folder(video) / "words.json").write_text("{", "utf-8")
        assert c.get(url).status_code == 404


def test_search_by_meaning(video, monkeypatch):
    asked = []

    def meaning(texts, *a):
        asked.append(texts)
        v = np.zeros((len(texts), 384), np.float32)
        for i, t in enumerate(texts):
            v[i, 0 if "money" in t or t == "broke" else 1 if "house" in t else 2] = 1
        return v
    monkeypatch.setattr(brain, "meaning", meaning)
    with TestClient(app) as c:
        url = f"/api/projects/{video}/similar?q="
        assert c.get(url + "broke").json()["found"] == [0]
        assert asked[0][1] == "Yes." and len(asked) == 2  # a sentence too far from the next stays alone
        c.get(url + "broke")
        assert len(asked) == 3  # only the question; the video is remembered
        (store.folder(video) / "cache" / "meaning.npy").write_bytes(b"damaged")
        assert c.get(url + "broke").json()["found"] == [0]
        assert c.get(url + "x").status_code == 422

        def none(*a):
            raise brain.Unavailable("no network")
        monkeypatch.setattr(brain, "meaning", none)
        assert "Exact words still work" in c.get(url + "broke").json()["detail"]


def test_short_sentences_are_read_with_the_next():
    said = [(0, 1, "Did you?"), (1.2, 2, "I did."), (2.1, 5, "And it was the best decision of my whole life so far."), (20, 21, "Bye.")]
    p = transcript._passages(said)
    assert p[0].startswith("Did you? I did. And it") and p[3] == "Bye." and p[2] == said[2][2]
