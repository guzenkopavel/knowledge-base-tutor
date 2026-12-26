import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("latency_quality", Path(__file__).with_name("latency_quality.py"))
quality = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quality)


def test_registered_matrix_and_stimulus_bounds():
    p = quality.plan()
    assert p["cases"] == [f"A{i:02}" for i in range(1, 12)]
    assert p["engines"] == ["reference", "deeptutor"]
    assert p["modes"] == ["review", "auto"]
    assert p["matrixTurnsPerEngine"] == 26
    assert p["matrixGradedPerEngine"] == 24
    assert p["speechCorpus"] == ["02", "03", "04", "05", "06", "11", "12"]
    assert p["speechPasses"] == p["explicitPlaysPerMessage"] == 2
    assert p["maxTtsPhrasesPerVersionProfile"] == 32


def test_real_execution_requires_isolation(monkeypatch):
    for key in ("COURSES_TTS_ISOLATED", "COURSES_TTS_PILOT", "COURSES_TTS_DIRECTORY", "COURSES_DSN"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(ValueError, match="isolated"):
        quality.run_matrix("deeptutor")

@pytest.mark.parametrize("arm", ["A", "D"])
def test_unsealed_runtime_is_rejected(monkeypatch, arm):
    # A plausible socket and endpoint do not authorize an unsealed runtime.
    import socket
    import tempfile
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="quality-") as home:
        home = str(Path(home).resolve())
        monkeypatch.setenv("HOME", home)
        folder = Path(home) / ".local/share/persea-tts-pilot/ll5/quality1"
        folder.mkdir(parents=True, mode=0o700)
        folder.chmod(0o700)
        with socket.socket(socket.AF_UNIX) as control:
            control.bind(str(folder / "control.sock"))
            for key, value in dict(LATENCY_ARM=arm, COURSES_ENGINE="reference",
                COURSES_TTS_ISOLATED="1", COURSES_TTS_PILOT="synthetic",
                COURSES_MV_TEST="1", COURSES_QUALITY_APPROVED="1",
                COURSES_TTS_DIRECTORY=str(folder)).items():
                monkeypatch.setenv(key, value)
            with pytest.raises(ValueError, match="isolated"):
                quality.isolated("reference")


def test_protocol_separates_applicable_coverage():
    p = quality.protocol()
    assert len(p["matrix"]) == 64
    assert len(p["longMatrix"]) == 8
    assert len(p["pedagogyMatrix"]) == 16
    assert set(p["corpus"]) == {"02", "03", "04", "05", "06", "11", "12"}
    assert p["corpus"]["06"]["word"] == "two"
    r = quality.separate_report([])
    assert set(r["matrix"][0]["grading"]) == {"A01", "A02", "A03", "A04", "A05", "A11"}
    hotel = next(c for c in r["matrix"] if c["lesson"] == "hotel")
    assert set(hotel["grading"]) == {"A06", "A07", "A08", "A09", "A10"}
    assert "C7:A06_A07" not in r["matrix"][0]["voice"]
    assert "C7:P3_P4" in hotel["voice"]


def test_acoustic_requires_full_matching_cursor_and_word_position():
    import base64
    import numpy as np
    pcm = np.full(8000, 4000, dtype="<i2")
    data = {"complete": True, "sound": True, "origin": 1000, "expected": "Two towels.",
            "first": "towels", "segments": [{"playback": "p", "delivery": "d", "segment": 0,
            "samples": 8000, "played": 8000, "rate": 8000, "start": 2,
            "pcm": base64.b64encode(pcm.tobytes()).decode()}]}
    words = [{"word": "Two", "start": .5, "end": .75},
             {"word": "towels", "start": .75, "end": 1.0}]
    result = quality.acoustic(data, lambda *_: words, lambda part, rate, start: round(start*1000))
    assert result == {"state": "confirmed", "wordOutputMs": 3250.0, "wordPositionMs": 250.0}
    assert quality.acoustic(data, lambda *_: words[:1], lambda *_: 0)["state"] == "measurement_unknown"
    assert quality.acoustic(data, lambda *_: words, lambda *_: None)["state"] == "measurement_unknown"
    bad = dict(data, segments=[dict(data["segments"][0], played=7999)])
    assert quality.acoustic(bad, lambda *_: words)["state"] == "delivery_unknown"
    assert quality.acoustic(dict(data, sound=False), lambda *_: words)["state"] == "delivery_unknown"


def test_anonymous_samples_are_private_and_pair_only_identical_content(tmp_path):
    import base64
    import wave
    import numpy as np
    folder = tmp_path / "samples"
    folder.mkdir(mode=0o700)
    pcm = np.full(8000, 4000, dtype="<i2")
    data = {"complete": True, "sound": True, "origin": 1000, "expected": "Two towels.",
            "profile": "G", "segments": [{"playback": "p", "delivery": "d", "segment": 0,
            "samples": 8000, "played": 8000, "rate": 8000, "start": 2,
            "pcm": base64.b64encode(pcm.tobytes()).decode()}]}
    a = quality.save_sample(data, folder, "x"*32)
    b = quality.save_sample(data, folder, "x"*32)
    c = quality.save_sample(dict(data, expected="One towel."), folder, "x"*32)
    d = quality.save_sample(dict(data, profile="X"), folder, "x"*32)
    assert a["id"] != b["id"] and a["group"] == b["group"]
    assert len({a["group"], c["group"], d["group"]}) == 3
    path = folder / (a["id"] + ".wav")
    assert path.stat().st_mode & 0o077 == 0
    with wave.open(str(path)) as wav:
        assert wav.getnframes() == 8000 and wav.getframerate() == 8000
    folder.chmod(0o755)
    with pytest.raises(ValueError):
        quality.save_sample(data, folder, "x"*32)


def test_voice_and_grading_never_inferred_from_unknown_or_failed_rows():
    cell = {"version": "A", "engine": "reference", "mode": "review", "profile": "G", "lesson": "cafe"}
    base = dict(cell, kind="voice", check="C7:A04_A11", outcome="open", acoustic="measurement_unknown",
                text=True, cursor=True, meaning=True, nextStep=True, source=True)
    assert quality.voice_state(base, [base], [], cell, base["check"]) == "open"
    assert quality.voice_state(dict(base, outcome="fail", acoustic="confirmed"), [base], [], cell, base["check"]) == "open"
    assert quality.voice_state(dict(base, outcome="fail", layer="model", acoustic="confirmed"),
                               [base], [], cell, base["check"]) == "fail"
    a = dict(base, samples=[{"id": "a"+str(i), "group": "g"+str(i)} for i in range(2)])
    d = dict(base, version="D", samples=[{"id": "d"+str(i), "group": "g"+str(i)} for i in range(2)])
    votes = [{"sample": "a"+str(i), "group": "g"+str(i), "profile": "G", "reviewer": who, "independent": True,
              "meaning": True, "intelligible": True, "natural": True, "wordPositionMs": 100}
             for i in range(2) for who in ("r1", "r2")]
    assert quality.voice_state(a, [a, d], votes, cell, a["check"]) == "pass"
    assert quality.voice_state(a, [a], votes, cell, a["check"]) == "open"
    assert quality.voice_state(a, [a, d], [votes[0], votes[0], *votes[2:]], cell, a["check"]) == "open"
    votes[1]["natural"] = False
    assert quality.voice_state(a, [a, d], votes, cell, a["check"]) == "open"
    votes[0]["natural"] = False
    assert quality.voice_state(a, [a, d], votes, cell, a["check"]) == "fail"
    assert quality.separate_report([dict(base, outcome="fail", acoustic="confirmed", layer="model")])[
        "matrix"][0]["voice"]["C7:A04_A11"] == "fail"


def test_matrix_translates_actual_passing_junit_and_rejects_missing_observations():
    import xml.etree.ElementTree as ET
    root = ET.Element("testsuite")
    for mode in quality.MODES:
        for path in quality.routes():
            test = ET.SubElement(root, "testcase", name=f"test_voice_matrix[{path[0]}-{mode}]")
            ET.SubElement(test, "system-out").text = "\n".join(
                f"reference {'True' if mode == 'auto' else 'False'} {n} receipt 0.1 verdict 0.2" for n in path)
    xml = ET.tostring(root, encoding="unicode")
    rows = quality.matrix_rows(xml, "reference", "A")
    assert len(rows) == 22 and all(quality.valid_grade(r) for r in rows)
    assert not quality.valid_grade(dict(rows[0], outcome="open"))
    assert not quality.valid_grade(dict(rows[0], proof={}))
    root.remove(root[0])
    assert quality.matrix_rows(ET.tostring(root, encoding="unicode"), "reference", "A") == []
