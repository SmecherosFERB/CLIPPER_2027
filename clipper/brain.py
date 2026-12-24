"""Small open models that run on the processor: meaning of sentences, who is speaking, studio voice.

Each file is downloaded once, from a fixed revision, and checked against its fingerprint. None of them is
mandatory: when one is missing (no internet, no disk) the caller falls back to the simpler method.
"""
from __future__ import annotations

import functools
import hashlib
import logging
import threading
import time
from pathlib import Path

import numpy as np

from . import marian
from .config import MODELS, swap
from .media import Cancelled
from .safe import need_disk, tight

log = logging.getLogger("clipper")
_HF = "https://huggingface.co"
FILES = {  # name: (address, sha256, size)
    "yamnet.onnx": (f"{_HF}/zeropointnine/yamnet-onnx/resolve/ac2ca3bd45d12ec1f19f1144205ea529b4e9dedf/yamnet.onnx",
                    "1510041dce24a2e9e84ec546807ac408ae496da6d1ed41bc3ccba649623f8e19", 16093603),
    "meaning.onnx": (f"{_HF}/Xenova/paraphrase-multilingual-MiniLM-L12-v2/resolve/2c4055b12046f11709e9df2c122e59ffbdc2f900/onnx/model_quantized.onnx",
                     "66fc00f5f29afcaff34092e1bdd20008ca3918265a82fb9695a551e510cc4ebc", 118_308_126),
    "meaning.json": (f"{_HF}/Xenova/paraphrase-multilingual-MiniLM-L12-v2/resolve/2c4055b12046f11709e9df2c122e59ffbdc2f900/tokenizer.json",
                     "b60b6b43406a48bf3638526314f3d232d97058bc93472ff2de930d43686fa441", 17_082_913),
    "speaker.onnx": (f"{_HF}/Wespeaker/wespeaker-voxceleb-campplus-LM/resolve/c5e01c6fcffcce160861e7e79782828320192b5c/voxceleb_CAM++_LM.onnx",
                     "1068e4ac3a76bb9c769e6816ef30bf89363f6e966f1d938210cb8ed4038f8e93", 29_292_449),
    "studio.onnx": (f"{_HF}/soniqo/DeepFilterNet3-ONNX/resolve/63d8ba442ba900143c468b798e94a04009b2f0c9/deepfilter.onnx",
                    "e1157049059434ae0d5857e32c812abea227b975e946b2eb64d001abbce156d3", 8_608_859),
    "studio.bin": (f"{_HF}/soniqo/DeepFilterNet3-ONNX/resolve/63d8ba442ba900143c468b798e94a04009b2f0c9/deepfilter-auxiliary.bin",
                   "47e84480f823ab95bee69d9f8a2344074e3d8e7dbb4370d44785b91698a4dca1", 126_976),
}
_L, _S = (f"{_HF}/jncraton/m2m100_{n}/resolve/{rev}" for n, rev in (
    ("1.2B-ct2-int8", "e50078df6be13a88592b70ea42f4d74c2082e448"), ("418M-ct2-int8", "7c1b2620a4e58dacecbd8bf89cfd6da7eb9eb7b0")))
EXTRA = {  # large and rarely needed: only on request
    **{f"{d}/{f}": (f"{u}/{f}", sha, size) for d, u in (("translate", _L), ("translate-small", _S)) for f, sha, size in (
        ("config.json", "4244772990e30069563e3ddfb4ad6dc95bdfd2ac3de667ea8858c9b0a8433fa8", 189),
        ("sentencepiece.bpe.model", "d8f7c76ed2a5e0822be39f0a4f95a55eb19c78f4593ce609e2edbc2aea4d380a", 2_423_393),
        ("shared_vocabulary.json", "7eb5d0ff184c6095c7c10f9911c0aea492250abd12854f9c3d787c64b1c6397e", 2_796_509))},
    "translate/model.bin": (f"{_L}/model.bin", "c97df052a558895317312470e1ff7cb8eae5416f7ae16214a2983c6853dd3ce5", 1_249_655_149),
    "translate-small/model.bin": (f"{_S}/model.bin", "d6703dd9f920ff896e45c3d97b490761bed5944937b90bbe6a7245f5652542d4", 490_667_713),
    **{f"opus-{n}/{f}": (f"{_HF}/Helsinki-NLP/{repo}/resolve/{rev}/{f}", *x) for n, (repo, rev, files) in marian.MODELS.items() for f, x in zip(marian.FILES, files)},
}
arriving: dict[str, float] = {}  # name -> how much of it was downloaded, 0-1
_busy = threading.Lock()  # one download at a time
_run = threading.Lock()  # one model at a time: they all use every core
_failed: dict[str, float] = {}


class Unavailable(Exception):
    """The model cannot be used now."""


def fetch(name: str, stop=None) -> Path:
    """The file on disk, downloaded if it is missing. After a failure we wait ten minutes before asking the internet again."""
    f = MODELS / name
    if f.exists():
        return f
    with _busy:
        if f.exists():
            return f
        if time.time() - _failed.get(name, -1e9) < 600:
            raise Unavailable(name)
        import httpx
        url, sha, size = (FILES | EXTRA)[name]
        tmp = f.with_name(f.name + ".part")
        try:
            f.parent.mkdir(exist_ok=True)
            need_disk(MODELS, size + 50 * 2**20, "the models")
            h = hashlib.sha256()
            with httpx.stream("GET", url, follow_redirects=True, timeout=60) as r, tmp.open("wb") as o:
                r.raise_for_status()
                for b in r.iter_bytes():
                    o.write(b)
                    h.update(b)
                    arriving[name] = o.tell() / size
                    if stop and stop():
                        raise Cancelled()
            if sha and h.hexdigest() != sha:
                raise Unavailable(f"{name} arrived damaged")
            swap(tmp, f)
        except Cancelled:
            tmp.unlink(missing_ok=True)
            raise
        except Exception as e:
            _failed[name] = time.time()
            tmp.unlink(missing_ok=True)
            if isinstance(e, Unavailable):
                raise
            raise Unavailable(f"{name}: {e}") from e
        finally:
            arriving.pop(name, None)
    return f


def retry() -> None:
    """Someone asked again: do not wait for the ten minutes to pass."""
    _failed.clear()


def turn():
    """One heavy model at a time."""
    return _run


def session(name: str, threads: int = 4):
    """Opens a model. A file damaged on disk is downloaded again, once."""
    import os

    import onnxruntime as ort
    so = ort.SessionOptions()
    so.intra_op_num_threads = min(threads, os.cpu_count() or threads)
    so.log_severity_level = 3
    for again in (True, False):
        f = fetch(name)
        try:
            return ort.InferenceSession(str(f), so, providers=["CPUExecutionProvider"])
        except Exception as e:
            f.unlink(missing_ok=True)
            if not again:
                raise Unavailable(f"{name}: {e}") from e
    raise AssertionError


def ready() -> dict[str, bool]:
    """Which abilities have their files on disk (for diagnostics)."""
    return dict(translate=any(True for d in ("translate", "translate-small", "opus-*/ready") for _ in MODELS.glob(f"{d}/model.bin")), meaning=all((MODELS / f).exists() for f in ("meaning.onnx", "meaning.json")), speakers=(MODELS / "speaker.onnx").exists(),
                studio=all((MODELS / f).exists() for f in ("studio.onnx", "studio.bin")))


_getting = threading.Event()


def fetch_all() -> bool:
    """Downloads everything that is missing, in the background. False = it was already running."""
    if _getting.is_set():
        return False
    _getting.set()
    _failed.clear()  # asked for by hand: try again now

    def go():
        try:
            for n in FILES:
                try:
                    fetch(n)
                except Unavailable as e:
                    log.warning("the model could not be downloaded: %s", e)
        finally:
            _getting.clear()
    threading.Thread(target=go, daemon=True, name="models").start()
    return True


def release() -> None:
    """Gives the memory back when the analysis is over."""
    for f in (_meaning, _speaker, _studio):
        f.cache_clear()
    from . import translate
    translate.release()


# -- meaning ------------------------------------------------------------------


@functools.lru_cache(maxsize=1)
def _meaning():
    from tokenizers import Tokenizer
    if tight(1):
        raise Unavailable("not enough free memory for the meaning model")
    s = session("meaning.onnx")
    try:
        t = Tokenizer.from_file(str(fetch("meaning.json")))
    except Exception as e:
        (MODELS / "meaning.json").unlink(missing_ok=True)
        raise Unavailable(f"meaning.json: {e}") from e
    t.enable_truncation(128)
    t.enable_padding(pad_id=1, pad_token="<pad>")
    return t, s


def meaning(texts: list[str], progress=None, stop=None) -> np.ndarray:
    """One unit vector per text; close vectors mean the same thing, in any of about 50 languages."""
    out = np.zeros((len(texts), 384), np.float32)
    if not texts:
        return out
    tok, sess = _meaning()
    order = sorted(range(len(texts)), key=lambda i: len(texts[i]))  # similar lengths together: less padding
    for k in range(0, len(order), 32):
        if stop and stop():
            from .media import Cancelled
            raise Cancelled()
        idx = order[k:k + 32]
        enc = tok.encode_batch([texts[i] or " " for i in idx])
        ids = np.array([e.ids for e in enc], np.int64)
        mask = np.array([e.attention_mask for e in enc], np.int64)
        with _run:
            h = sess.run(None, dict(input_ids=ids, attention_mask=mask, token_type_ids=np.zeros_like(ids)))[0]
        m = mask[..., None].astype(np.float32)
        out[idx] = (h * m).sum(1) / np.maximum(m.sum(1), 1)
        if progress:
            progress(min(1, (k + 32) / len(order)))
    return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)


# -- speakers -----------------------------------------------------------------


@functools.lru_cache(maxsize=1)
def _speaker():
    return session("speaker.onnx")


@functools.lru_cache(maxsize=1)
def _mel() -> np.ndarray:
    """The 80 triangular filters the speaker model was trained with (Kaldi, 16 kHz, 20-8000 Hz)."""
    def mel(f):
        return 1127 * np.log(1 + np.asarray(f) / 700)
    edges = np.linspace(mel(20), mel(8000), 82)
    m = mel(np.arange(257) * 16000 / 512)[None]
    lo, mid, hi = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    w = np.maximum(0, np.minimum((m - lo) / (mid - lo), (hi - m) / (hi - mid)))
    w[:, 256] = 0
    return w.astype(np.float32)


def fbank(x: np.ndarray) -> np.ndarray:
    """Kaldi log-mel features. x = 16 kHz samples, -1..1."""
    n = 1 + (len(x) - 400) // 160
    if n < 1:
        return np.zeros((0, 80), np.float32)
    f = np.lib.stride_tricks.sliding_window_view(x * 32768, 400)[::160][:n].astype(np.float32)
    f = f - f.mean(1, keepdims=True)
    f = np.concatenate([f[:, :1] * .03, f[:, 1:] - .97 * f[:, :-1]], 1)
    win = (.5 - .5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** .85
    p = np.abs(np.fft.rfft(f * win, 512)) ** 2
    return np.log(np.maximum(p @ _mel().T, 1.2e-7)).astype(np.float32)


def voices(chunks: list[np.ndarray]) -> np.ndarray:
    """One unit vector per piece of speech; the same person gives close vectors."""
    sess = _speaker()
    out = []
    for x in chunks:
        f = fbank(x)
        if len(f) < 20:
            out.append(np.zeros(512, np.float32))
            continue
        with _run:
            v = sess.run(None, dict(feats=(f - f.mean(0))[None]))[0][0]
        out.append(v / max(1e-9, float(np.linalg.norm(v))))
    return np.array(out, np.float32).reshape(-1, 512)


def cluster(v: np.ndarray, same: float = .42, most: int = 6) -> np.ndarray:
    """Groups the pieces by voice (average linkage). Returns one label per piece, the most frequent voice being 0."""
    n = len(v)
    if n < 2:
        return np.zeros(n, int)
    sim = v @ v.T
    np.fill_diagonal(sim, -9)
    size = np.ones(n)
    label = np.arange(n)
    alive = n
    while alive > 1:
        k = int(sim.argmax())
        a, b = divmod(k, n)
        if sim[a, b] < same and alive <= most * 6:
            break
        row = (sim[a] * size[a] + sim[b] * size[b]) / (size[a] + size[b])
        row[sim[a] < -5] = -9
        sim[a], sim[:, a] = row, row
        sim[a, a] = -9
        sim[b], sim[:, b] = -9, -9
        size[a] += size[b]
        label[label == b] = a
        alive -= 1
    names, count = np.unique(label, return_counts=True)
    names = names[np.argsort(-count)]
    count = np.sort(count)[::-1]
    main = [x for x, c in zip(names, count) if c >= max(2, .08 * n)][:most] or [names[0]]  # a cough is not a speaker
    mid = np.array([v[label == x].mean(0) for x in main])
    mid /= np.maximum(np.linalg.norm(mid, axis=1, keepdims=True), 1e-9)
    out = np.empty(n, int)
    for i in range(n):
        out[i] = main.index(label[i]) if label[i] in main else int((mid @ v[i]).argmax())
    return out


# -- studio voice -------------------------------------------------------------

_HOP, _FFT, _BINS = 480, 960, 96


@functools.lru_cache(maxsize=1)
def _studio():
    s = session("studio.onnx")
    aux = np.fromfile(fetch("studio.bin"), "<f4")
    if len(aux) != 481 * 32 * 2 + 960:
        (MODELS / "studio.bin").unlink(missing_ok=True)
        raise Unavailable("studio.bin is damaged")
    return s, aux[:481 * 32].reshape(481, 32), aux[481 * 32:481 * 64].reshape(32, 481), aux[-960:]


def _denoise(x: np.ndarray) -> np.ndarray:
    sess, erb, inv, win = _studio()
    n = len(x)
    y = np.concatenate([np.zeros(_HOP, np.float32), x, np.zeros(_FFT + _HOP - n % _HOP, np.float32)])
    fr = np.lib.stride_tricks.sliding_window_view(y, _FFT)[::_HOP]
    X = np.fft.rfft(fr * win, axis=1).astype(np.complex64)
    Z = X / _FFT
    e = 10 * np.log10(np.abs(Z) ** 2 @ erb + 1e-10)
    z = Z[:, :_BINS]
    mag = np.abs(z)
    mean, unit = np.linspace(-60, -90, 32, dtype=np.float32), np.linspace(1e-3, 1e-4, _BINS, dtype=np.float32)
    fe, fs = np.empty_like(e), np.empty_like(z)
    for t in range(len(e)):  # running averages, exactly as in training
        mean = e[t] * .01 + mean * .99
        unit = mag[t] * .01 + unit * .99
        fe[t] = (e[t] - mean) / 40
        fs[t] = z[t] / np.sqrt(unit)
    with _run:
        m, c = sess.run(["erb_mask", "df_coefs"], dict(feat_erb=fe[None, None].astype(np.float32),
                                                       feat_spec=np.stack([fs.real, fs.imag])[None].astype(np.float32)))
    out = X * (m[0, 0] @ inv)
    c = c[0, ..., 0] + 1j * c[0, ..., 1]  # order, frames, bins
    pad = np.pad(X[:, :_BINS], ((2, 2), (0, 0)))
    out[:, :_BINS] = sum(pad[k:k + len(X)] * c[k] for k in range(5))
    fr = np.fft.irfft(out, _FFT, axis=1).astype(np.float32) * win
    y = np.zeros(len(fr) * _HOP + _HOP, np.float32)
    y[:-_HOP] += fr[:, :_HOP].ravel()
    y[_HOP:] += fr[:, _HOP:].ravel()
    return y[_HOP:_HOP + n]


def studio(x: np.ndarray, amount: float = 1.0, stop=None) -> np.ndarray:
    """Removes noise, hum and room from a voice recorded at 48 kHz. `amount` 0..1 = how much of the noise goes."""
    out = np.empty_like(x)
    step, warm = 60 * 48000, 2 * 48000
    for a in range(0, len(x), step):
        if stop and stop():
            from .media import Cancelled
            raise Cancelled()
        s = max(0, a - warm)  # the model needs a moment to learn the noise
        y = _denoise(x[s:a + step].astype(np.float32))
        out[a:a + step] = y[a - s:]
    keep = 10 ** (-(6 + 40 * amount) / 20) if amount < 1 else 0
    return out * (1 - keep) + x * keep
