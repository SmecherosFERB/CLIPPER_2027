"""The translation models for pairs of languages: choosing, converting, falling back."""
import json
import struct

import numpy as np
import pytest

from clipper import brain, marian, translate


def test_which_model():
    assert marian.choose("en", "es") == ("en-es", "") and marian.choose("en", "ro") == ("west-romance", "ron") and marian.choose("en", "sk") == ("en-cs", "slk")
    assert marian.choose("ro", "en") == ("romance-en", "") and marian.choose("fr", "it") == ("west-romance", "ita") and marian.choose("tr", "en") == ("tr-en", "")
    assert marian.choose("en", "de") is None and marian.choose("ja", "en") is None and marian.choose("ro", "es") is None
    for a in ("en", "ro", "de", "fr", "tr", "ja"):
        for b in translate.LANGUAGES:
            assert (x := marian.choose(a, b)) is None or x[0] in marian.MODELS
    for n in marian.MODELS:
        for f in marian.FILES:
            url, sha, size = brain.EXTRA[f"opus-{n}/{f}"]
            assert url.startswith("https://huggingface.co/Helsinki-NLP/") and len(sha) == 64 and size > 500


def test_pieces_to_text():
    assert marian.text(["▁Şi", "▁ap", "oi", "."]) == "Şi apoi." and marian.text(["<0xC4>", "<0x82>", "sta", "▁e"]) == "Ăsta e" and marian.text(["▁a", "<0xC4>"]) == "a"
    assert marian.best([["▁am", "▁renuntat"], ["▁a", "▁renunţat"], ["▁am", "▁renunţat"]]) == "am renunţat"
    assert translate.tidy("And I said you are.", "Si am spus ca esti in Bucuresti.", "ro") == "Și am spus ca ești în București."
    assert translate.tidy("to tell", "a povesti", "ro") == "a povesti" and translate.tidy("yes", "si", "it") == "si"


def test_a_stray_word_does_not_break_the_sentence():
    ws = [dict(t=t, sp=sp, s=i, e=i + .5, em="") for i, (t, sp) in enumerate([("We", 0), ("can", 0), ("keep", 1), ("going.", 0), ("Yes.", 1), ("And", 0), ("then", 0), ("so", 1), ("you", 1), ("left", 1)])]
    assert [translate.said(g) for g in translate.sentences(ws)] == ["We can keep going.", "Yes.", "And then", "so you left"]


def tiny(folder, d=8, vocab=("</s>", "<unk>", "▁a", "▁b", "c", "<pad>")):
    """A model with random weights, in the format of Hugging Face."""
    rng, n, w = np.random.default_rng(1), len(vocab), {}
    line = lambda k, a, b: w.update({f"{k}.weight": rng.normal(size=(b, a)), f"{k}.bias": rng.normal(size=b)})
    w["model.shared.weight"], w["final_logits_bias"] = rng.normal(size=(n, d)), np.zeros((1, n))
    for side in ("encoder", "decoder"):
        k = f"model.{side}.layers.0"
        for at in ("self_attn", "encoder_attn")[:1 + (side == "decoder")]:
            for x in ("q_proj", "k_proj", "v_proj", "out_proj"):
                line(f"{k}.{at}.{x}", d, d)
            w |= {f"{k}.{at}_layer_norm.weight": np.ones(d), f"{k}.{at}_layer_norm.bias": np.zeros(d)}
        line(f"{k}.fc1", d, 16)
        line(f"{k}.fc2", 16, d)
        w |= {f"{k}.final_layer_norm.weight": np.ones(d), f"{k}.final_layer_norm.bias": np.zeros(d)}
    head, body = {"__metadata__": {"format": "pt"}}, b""
    for k, v in w.items():
        b = v.astype(np.float16).tobytes()
        head[k] = dict(dtype="F16", shape=list(v.shape), data_offsets=[len(body), len(body) + len(b)])
        body += b
    raw = json.dumps(head).encode()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "model.safetensors").write_bytes(struct.pack("<Q", len(raw)) + raw + body)
    (folder / "vocab.json").write_text(json.dumps({t: i for i, t in enumerate(vocab)}), "utf-8")
    (folder / "config.json").write_text(json.dumps(dict(encoder_layers=1, decoder_layers=1, encoder_attention_heads=2, activation_function="relu", vocab_size=n, d_model=d,
                                                        max_position_embeddings=32, scale_embedding=True)), "utf-8")


def test_convert(tmp_path):
    import ctranslate2
    tiny(tmp_path / "a")
    marian.convert(tmp_path / "a", tmp_path / "b")
    got = ctranslate2.Translator(str(tmp_path / "b"), device="cpu", compute_type="int8").translate_batch([["▁a", "▁b", "</s>"]], max_decoding_length=5, disable_unk=True)
    assert set(got[0].hypotheses[0]) <= {"▁a", "▁b", "c"}


@pytest.fixture
def shelf(tmp_path, monkeypatch):
    monkeypatch.setattr(brain, "MODELS", tmp_path)
    monkeypatch.setattr(translate, "tight", lambda need: False)
    translate.release()
    yield tmp_path
    translate.release()


def test_prepared_once(shelf, monkeypatch):
    asked = []

    def fetch(name, stop=None):
        asked.append(name)
        f = shelf / name
        if not f.exists():
            tiny(f.parent)
            (f.parent / "source.spm").write_bytes(b"x")
    monkeypatch.setattr(brain, "fetch", fetch)
    assert not brain.ready()["translate"]
    translate._prepare("en-es")
    assert (shelf / "opus-en-es/ready/model.bin").exists() and not (shelf / "opus-en-es/part").exists() and brain.ready()["translate"]
    n = len(asked)
    translate._prepare("en-es")
    assert asked[n:] == ["opus-en-es/source.spm"]
    (shelf / "opus-en-es/ready/model.bin").write_bytes(b"damaged")
    with pytest.raises(brain.Unavailable):
        translate._expert("en-es")
    assert not (shelf / "opus-en-es").exists()  # so that the next time it is downloaded again


def test_the_general_model_takes_over(shelf, monkeypatch):
    asked = []

    def fetch(name, stop=None):
        asked.append(name.split("/")[0])
        raise brain.Unavailable(name)
    monkeypatch.setattr(brain, "fetch", fetch)
    with pytest.raises(Exception, match="could not be downloaded"):
        translate._local(["Hello."], "en", "es")
    assert asked == ["opus-en-es", "translate"]
    asked.clear()
    monkeypatch.setattr(translate, "tight", lambda need: True)  # little memory: no conversion, the small general model
    with pytest.raises(Exception, match="could not be downloaded"):
        translate._local(["Hello."], "en", "es")
    assert asked == ["translate-small"]
