import pytest
from latency_arms import flags
from latency_block import EXPECTED, EXTRA, config, filtered, plan


def test_flags_and_slots():
    assert [flags(a)[1:] for a in "ABCD"] == [(0, 0), (1, 0), (0, 1), (1, 1)]
    with pytest.raises(ValueError):
        flags("E")
    a = plan("f2163c39-a264-43cc-a40c-498332431899")
    b = plan("164050f4-5ce7-4e65-8041-d018f125f299")
    assert len(a) == 8 and len({r["subject"] for r in a}) == 8
    assert not ({r["subject"] for r in a} & {r["subject"] for r in b})
    assert not ({r["slot"] for r in a} & {r["slot"] for r in b})


def fixture():
    policy = lambda n: dict(requests=1500, perRequest=n, microUsd=1500*n)
    return dict(total=10_000_000, profiles={k: policy(n) for k,n in
                (("G",120000),("X",15360),("F",0))},
                tutor=policy(22000), grader=policy(22000), memory=policy(22000))


def test_budget_bound_and_refusal():
    snapshot = dict(counts=EXPECTED.copy(), spent=2297753)
    old = fixture()
    cfg = config(old, snapshot)
    assert cfg["total"] == 10_000_000 and old == fixture()
    assert cfg["profiles"]["G"]["requests"] == 459
    assert cfg["profiles"]["X"]["requests"] == 463
    assert cfg["profiles"]["F"]["requests"] == 456
    assert cfg["tutor"]["requests"] == 528 and cfg["memory"]["requests"] == 3289
    assert cfg["grader"]["requests"] == 2266
    assert sum(EXTRA[k] * (old["profiles"][k] if k in "GXF" else old[k])["perRequest"]
               for k in EXTRA) == 3005440
    for invalid in (dict(snapshot, spent=2297754), dict(snapshot, counts={}),
                    dict(snapshot, counts=dict(EXPECTED, tutor=513))):
        with pytest.raises(ValueError):
            config(old, invalid)
    with pytest.raises(ValueError):
        config(dict(old, total=10000001), snapshot)


def test_trace_filter():
    assert filtered('secret') is None
    assert filtered('course_span {"trace":"not-an-id","stage":"context"}') is None
    assert filtered('voice_span {"call":"aabb","stage":"ready"}') is None
    item = filtered('voice_span {"call":"' + 'a'*32 + '","stage":"admission","offset":0,"duration":1,"text":"secret"}')
    assert "text" not in item and item["stage"] == "admission"


def test_trace_filter_all_stages_and_invalid_fields():
    import json
    from latency_block import COURSE_STAGES, VOICE_STAGES

    alias = "a" * 32
    for service, stages in COURSE_STAGES.items():
        for stage in stages:
            data = dict(service=service, stage=stage, trace=alias, ok=True, offset_us=0, duration_us=3)
            assert filtered("course_span " + json.dumps(data)) == data
    for stage in VOICE_STAGES:
        data = dict(call=alias, turn=alias, stage=stage, offset=0.5, duration=1.5, samples=3)
        assert filtered("voice_span " + json.dumps(data)) == data
    valid = dict(service="courses", stage="context", trace=alias, ok=True, offset_us=0, duration_us=3)
    for change in ({"service": "other"}, {"service": []}, {"stage": "other"}, {"stage": None},
                   {"trace": None}, {"trace": []}, {"ok": 1}, {"offset_us": float("nan")},
                   {"duration_us": float("inf")}, {"duration_us": -1}, {"size": True}, {"size": []}):
        assert filtered("course_span " + json.dumps(dict(valid, **change))) is None
    for payload in ("null", "[]", '"text"', "{", '{"stage":[]}'):
        assert filtered("course_span " + payload) is None
        assert filtered("voice_span " + payload) is None
    assert filtered("voice_span " + json.dumps(dict(call=alias, stage="other", offset=0, duration=0))) is None
    assert filtered("voice_span " + json.dumps(dict(call=alias, stage="admission", offset=0, duration=0,
                                                   turn=[]))) is None


def test_voice_early_stop_stages_are_retained():
    import json
    import re
    from latency_block import ROOT

    files = ("course-call.ts", "course-live.ts", "providers/course-speech.ts", "providers/course-pcm.ts")
    found = set()
    for name in files:
        source = (ROOT / "services/voice-api/src" / name).read_text()
        found.update(re.findall(r"(?:voiceMark|stage|mark\?|this\.mark\?)\.?\(\s*'([A-Za-z_]+)'", source))
    assert {"cancel", "vad_to_cancel", "vad_to_endpoint"} <= found
    for stage in found:
        row = dict(call="a" * 32, stage=stage, offset=12.5, duration=0)
        assert filtered("voice_span " + json.dumps(row)) == row
