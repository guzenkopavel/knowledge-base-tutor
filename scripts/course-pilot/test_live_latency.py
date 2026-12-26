from collections import Counter
import pytest
from latency_pairs import schedule, matched, c4

plan = list(schedule("f2163c39-a264-43cc-a40c-498332431899"))
group = [s for s in plan if s["kind"] == "personal" and s["profile"] == "G"]


def test_coverage():
    assert len(plan) == len({s["slot"] for s in plan}) == 2016
    assert set(Counter(s["pair"] for s in plan).values()) == {2}
    for a, b in zip(plan[::2], plan[1::2]):
        assert a["pair"] == b["pair"] and a["version"] != b["version"]
        assert all(a[k] == b[k] for k in a if k not in ("version", "slot"))
    counts = Counter((s["version"], s["profile"], s["series"], s["mode"], s["case"], s["lesson"])
                     for s in plan if s["kind"] == "feedback")
    assert len(counts) == 192 and set(counts.values()) == {6}
    assert set(Counter((s["version"], s["start"], s["lesson"]) for s in group).values()) == {9}
    assert Counter(s["action"] for s in plan if "action" in s) == {"button": 48, "speech": 240}


def good():
    return [dict(s, outcome="ok", semanticMatch=True, semanticAvailable=True, memory="ready",
                 fullCursor=True, marks=dict(submit=10, reply=30, sound=50, content=50+s["run"], end=120))
            for s in group]


def test_pairs():
    rows = good()
    report = c4(matched(group, rows))
    assert report["A"]["time"] == dict(n=36, p50=58.5, p95=75)
    assert report["difference"]["p95"] == 0 and report["sufficient"]
    assert not c4(matched(group, rows[1:]))["sufficient"]
    with pytest.raises(ValueError):
        matched(group, rows + rows[:1])
    rows[0]["pair"] = rows[2]["pair"]
    with pytest.raises(ValueError):
        matched(group, rows)


@pytest.mark.parametrize("fault", ["missing", "negative", "cursor", "semantic"])
def test_unproved(fault):
    rows = good()
    first = rows[0]
    if fault == "missing":
        del first["marks"]["content"]
    elif fault == "negative":
        first["marks"]["content"] = 3
    elif fault == "cursor":
        first["fullCursor"] = False
    else:
        first["semanticAvailable"] = False
    report = c4(matched(group, rows))
    assert not report["sufficient"] and report["pairs"] == 35


def test_cancelled():
    rows = good()
    for row in rows[:14:2]:
        row["outcome"] = "cancelled"
    report = c4(matched(group, rows))
    assert not report["sufficient"] and report["pairs"] == 29


def test_semantic_states_and_completeness():
    rows = good()
    a = [r for r in rows if r["version"] == "A"]
    d = [r for r in rows if r["version"] == "D"]
    a[0].update(semanticState="empty", semanticAvailable=False)
    d[0].update(semanticState="unavailable", semanticAvailable=False)
    a[1].update(outcome="wrong", semanticMatch=False)
    d[1].update(outcome="not_started")
    report = c4(matched(group, rows))
    assert report["A"]["semantic"]["empty"] == 1
    assert report["D"]["semantic"]["unavailable"] == 1
    assert report["A"]["outcomes"]["wrong"] == 1
    assert report["D"]["outcomes"]["not_started"] == 1
    assert report["A"]["audible"] == 36
    assert report["A"]["timingValid"] == 35
    assert not report["sufficient"]


def test_summary_keeps_missing_and_separates_series():
    from latency_pairs import summarize
    rows = summarize(plan, [])
    assert rows["feedback/G/review/1"]["A"]["outcomes"] == {"not_started": 36}
    assert rows["feedback/G/review/2"]["D"]["outcomes"] == {"not_started": 36}
    assert rows["feedback/G/review/total"]["A"]["planned"] == 72
    assert rows["interrupt/G/early/speech"]["A"]["planned"] == 10
    assert rows["interrupt/G/early/button"]["D"]["planned"] == 2
    assert not rows["personal/G"]["sufficient"]


def test_summary_refuses_invalid_result():
    from latency_pairs import summarize
    row = dict(group[0], outcome="mystery")
    with pytest.raises(ValueError):
        summarize(plan, [row])
    row["outcome"] = "ok"
    with pytest.raises(ValueError):
        summarize(plan, [row, row])


def test_audio_onset_rejects_impulses_and_prior_noise():
    import numpy as np
    from latency_audio import onset
    rate = 24000
    pcm = np.zeros(rate, dtype=np.int16)
    pcm[100] = 30000
    assert onset(pcm, rate, 0) is None
    pcm.fill(0)
    pcm[rate//2:rate//2+1200] = 5000
    # A constant level is DC, not voiced speech.
    assert onset(pcm, rate, .50) is None
    voice = (10000 * np.sin(2 * np.pi * 170 * np.arange(1200) / rate)).astype(np.int16)
    pcm[rate//2:rate//2+1200] = voice
    assert onset(pcm, rate, .50) == 500
    pcm[rate//10:rate//10+1200] = voice
    assert onset(pcm, rate, .50) is None
