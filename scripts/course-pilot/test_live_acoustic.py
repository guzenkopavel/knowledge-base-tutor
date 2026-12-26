"""Conservative acoustic boundary checks on synthetic PCM."""
import base64
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from latency_audio import onset, save_disputed, verify
import latency_audio as acoustic


def speech(rate=24000):
    t = np.arange(rate // 2) / rate
    return (np.sin(2 * np.pi * 170 * t) * 10000).astype("<i2")


def segment(pcm, **overrides):
    return dict(playback="p", delivery="d", segment=0, start=2., rate=24000,
                samples=len(pcm), pcm=base64.b64encode(pcm.tobytes()).decode(),
                **overrides)


def test_noise_is_not_word_onset():
    voice = speech()
    silence = np.zeros(2400, dtype="<i2")
    assert onset(np.concatenate([silence, voice]), 24000, .1) == 100
    rng = np.random.default_rng(42)
    noise = rng.integers(-10000, 10000, 4800, dtype=np.int16)
    assert onset(np.concatenate([noise, voice]), 24000, 0) is None
    click = np.zeros(4800, dtype="<i2")
    click[0] = 30000
    assert onset(np.concatenate([click, voice]), 24000, .2) is None


def test_alignment_and_exact_recognition_required(monkeypatch):
    pcm = speech()
    audio = np.zeros(8000, dtype="<f4").tobytes()
    monkeypatch.setattr("latency_audio.subprocess.check_output", lambda *a, **kw: audio)
    heard = [" guitar"]
    def transcribe(*args, **kwargs):
        return {"segments": [{"words": [{"word": heard[0], "start": .5}]}]}
    monkeypatch.setitem(sys.modules, "mlx_whisper", SimpleNamespace(transcribe=transcribe))
    data = {"origin": 50., "sound": 2050., "segments": [segment(pcm)]}
    assert verify(data, "guitar") == pytest.approx(2050. + 1000 / 24000)
    assert verify(data, "viola") is None
    heard[0] = " something else"
    assert verify(data, "guitar") is None


@pytest.mark.parametrize("field,value", [
    ("segment", 1), ("playback", ""), ("delivery", ""), ("samples", 1),
    ("start", float("nan")), ("rate", 1),
])
def test_unbound_or_invalid_audio_is_unknown(field, value):
    s = segment(speech())
    s[field] = value
    assert verify({"origin": 0, "segments": [s]}, "guitar") is None


def test_mixed_playbacks_and_overlaps_are_unknown():
    a = segment(speech())
    b = dict(a, segment=1, start=2.5, playback="other")
    assert verify({"origin": 0, "segments": [a, b]}, "guitar") is None
    b.update(playback="p", start=2.1)
    assert verify({"origin": 0, "segments": [a, b]}, "guitar") is None


def test_disputed_audio_is_private_anonymous_and_pending(tmp_path):
    import json
    import wave
    folder = tmp_path / "review"
    folder.mkdir(mode=0o700)
    data = {"origin": 50., "segments": [segment(speech())]}
    ident = save_disputed(data, "guitar", folder)
    assert ident and len(ident) == 32
    meta, audio = folder / (ident + ".json"), folder / (ident + ".wav")
    assert meta.stat().st_mode & 0o077 == audio.stat().st_mode & 0o077 == 0
    assert json.loads(meta.read_text()) == {
        "expected": "guitar", "status": "pending", "onsetMs": None, "firstSampleMs": 2050.
    }
    with wave.open(str(audio)) as wav:
        assert wav.getframerate() == 24000
    folder.chmod(0o755)
    assert save_disputed(data, "guitar", folder) is None


@pytest.mark.parametrize("origin", [True, False, float("nan"), float("inf"), "50", None])
def test_invalid_clock_origin_is_never_a_word_time(monkeypatch, origin):
    monkeypatch.setattr("latency_audio.subprocess.check_output",
                        lambda *a, **kw: pytest.fail("ASR must not run"))
    assert verify({"origin": origin, "sound": 0, "segments": [segment(speech())]}, "guitar") is None


def test_inverted_or_missing_sound_is_unknown(monkeypatch):
    pcm = speech()
    monkeypatch.setattr("latency_audio.subprocess.check_output", lambda *a, **kw: np.zeros(8000, dtype="<f4").tobytes())
    monkeypatch.setitem(sys.modules, "mlx_whisper", SimpleNamespace(
        transcribe=lambda *a, **kw: {"segments": [{"words": [{"word": "guitar", "start": .5}]}]}))
    data = {"origin": 50., "sound": 2051., "segments": [segment(pcm)]}
    assert verify(data, "guitar") is None
    data.pop("sound")
    assert verify(data, "guitar") is None
    data["sound"] = True
    assert verify(data, "guitar") is None


def test_unknown_clock_preserves_complete_disputed_pcm(tmp_path):
    import json
    import wave
    folder = tmp_path / "review"
    folder.mkdir(mode=0o700)
    pcm = speech()
    ident = save_disputed({"origin": None, "segments": [segment(pcm)]}, "guitar", folder)
    assert ident
    assert json.loads((folder / (ident + ".json")).read_text())["firstSampleMs"] is None
    with wave.open(str(folder / (ident + ".wav"))) as wav:
        assert wav.readframes(wav.getnframes()) == pcm.tobytes()
    assert save_disputed({"origin": True, "segments": [segment(pcm)]}, "guitar", folder) is None


@pytest.fixture
def turbo_fixture(tmp_path, monkeypatch):
    import hashlib
    import json
    folder = tmp_path.resolve() / "model"
    folder.mkdir(mode=0o700)
    files = {"config.json": b'{"fixture":true}', "weights.safetensors": b"fixture weights"}
    expected = {}
    for name, data in files.items():
        path = folder / name
        path.write_bytes(data)
        path.chmod(0o600)
        expected[name] = (len(data), hashlib.sha256(data).hexdigest())
    provenance = {"repo": "mlx-community/whisper-large-v3-turbo", "revision": acoustic.TURBO_REVISION,
                  "files": {name: {"bytes": size, "sha256": sha, "officialLfsSha256": sha}
                            for name, (size, sha) in expected.items()}}
    (folder / "provenance.json").write_text(json.dumps(provenance))
    (folder / "provenance.json").chmod(0o600)
    monkeypatch.setattr(acoustic, "TURBO_DIR", folder)
    monkeypatch.setattr(acoustic, "TURBO_FILES", expected)
    monkeypatch.setenv("COURSE_PILOT_ASR", "turbo")
    for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_DATASETS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY"):
        monkeypatch.setenv(key, "0")
    return folder


def test_turbo_requires_preverified_local_files(turbo_fixture, monkeypatch):
    with pytest.raises(FileNotFoundError):
        acoustic.selected_model()
    acoustic.attest_turbo()
    # The measured path only checks file signatures. It never hashes the weights.
    monkeypatch.setattr(acoustic.hashlib, "sha256", lambda *a, **k: pytest.fail("hash during turn"))
    assert acoustic.selected_model() == turbo_fixture
    assert acoustic.os.environ["HF_HUB_OFFLINE"] == "1"
    (turbo_fixture / "weights.safetensors").write_bytes(b"changed weights")
    with pytest.raises(ValueError):
        acoustic.selected_model()


def test_turbo_rejects_wrong_digest_and_symlinks(turbo_fixture):
    weights = turbo_fixture / "weights.safetensors"
    original = weights.read_bytes()
    weights.write_bytes(b"x" * len(original))
    with pytest.raises(ValueError, match="digest"):
        acoustic.attest_turbo()
    weights.unlink()
    other = turbo_fixture / "other"
    other.write_bytes(original)
    other.chmod(0o600)
    weights.symlink_to(other)
    with pytest.raises(ValueError, match="Symlink"):
        acoustic.attest_turbo()


def test_turbo_uses_same_verifier_and_never_falls_back(turbo_fixture, monkeypatch):
    acoustic.attest_turbo()
    seen = []
    def transcribe(audio, **kwargs):
        seen.append(kwargs)
        return {"segments": [{"words": [{"word": "guitar", "start": .5}]}]}
    monkeypatch.setitem(sys.modules, "mlx_whisper", SimpleNamespace(transcribe=transcribe))
    monkeypatch.setattr(acoustic.subprocess, "check_output", lambda *a, **kw: np.zeros(8000, dtype="<f4").tobytes())
    data = {"origin": 50., "sound": 2050., "segments": [segment(speech())]}
    assert verify(data, "guitar") is not None
    assert seen == [dict(path_or_hf_repo=str(turbo_fixture), word_timestamps=True, language="en", temperature=0,
                         condition_on_previous_text=False, verbose=None)]
    monkeypatch.setenv("COURSE_PILOT_ASR", "remote")
    with pytest.raises(ValueError, match="Unknown"):
        verify(data, "guitar")
    assert len(seen) == 1


def test_base_remains_default(monkeypatch):
    monkeypatch.delenv("COURSE_PILOT_ASR", raising=False)
    assert acoustic.selected_model().name == "cv-base"
