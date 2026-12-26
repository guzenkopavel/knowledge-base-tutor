import base64
import copy
import uuid

import numpy as np
from latency_voice_check import audio_check, plan, prefix_words, validate_result


def test_plan_unique_and_bounded():
    run = str(uuid.uuid4())
    p = plan(run)
    assert p == plan(run)
    assert len(set(p["slots"] + [p["subject"]])) == 25
    assert p["maxDispatchesPerProfile"] == {"G": 3, "X": 3, "F": 3}
    assert p["maxExternalSpeechDispatches"] == 9
    assert p["automaticRetries"] == 0


def speech_like(rate, seconds):
    # Deterministic multiband, varying harmonic signal for verifier unit tests.
    t=np.arange(round(rate*seconds))/rate
    phase=2*np.pi*(130*t+25*t*t)
    signal=sum(np.sin(k*phase+0.2*k)/(k**.5) for k in range(2,36))
    return np.clip(1800*(.6+.4*np.sin(2*np.pi*5*t))*signal,-32768,32767).astype("<i2")


def test_prefix_requires_complete_aligned_words():
    pcm=speech_like(8000,.5)
    words=[dict(word="It",start=0,end=.15),dict(word="is",start=.15,end=.35)]
    assert prefix_words("It is sunny today.",words,.5,pcm,8000)
    for bad in (words[:1], [dict(words[0],word="Noise"),words[1]],
                [dict(words[0],start=-.1),words[1]], [words[0],dict(words[1],end=.49)],
                [words[0],dict(words[1],start=.05)], [dict(words[0],start=.5),words[1]]):
        assert not prefix_words("It is sunny today.",bad,.5,pcm,8000)
    tail=[*words,dict(word="sun",start=.36,end=.48)]
    assert prefix_words("It is sunny today.",tail,.5,pcm,8000)
    assert not prefix_words("It is sunny today.",[*words,dict(word="wrong",start=.36,end=.48)],.5,pcm,8000)
    t=np.arange(4000)/8000
    noise=np.random.default_rng(4).integers(-5000,5000,4000,dtype=np.int16)
    tone=(5000*np.sin(2*np.pi*220*t)).astype("<i2")
    for bad in (np.zeros(4000,dtype="<i2"),noise,tone):
        assert not prefix_words("It is sunny today.",words,.5,bad,8000)
    shifted=np.concatenate((noise[:800],pcm[:3200]))
    assert not prefix_words("It is sunny today.",[dict(words[0],start=.1,end=.25),
        dict(words[1],start=.25,end=.45)],.5,shifted,8000)


def sample():
    rate=8000
    raw=speech_like(rate,1)
    return {"expected":"It is sunny today.","sound":True,"played":{"0":4000},
            "segments":[{"playback":"p","delivery":"d","segment":0,"rate":rate,
                         "start":1,"samples":len(raw),"pcm":base64.b64encode(raw.tobytes()).decode()}]}


def test_audio_is_cropped_to_actual_cursor():
    seen=[]
    def asr(pcm,rate):
        seen.append((len(pcm),rate))
        return [dict(word="It",start=0,end=.15),dict(word="is",start=.15,end=.35)]
    assert audio_check(sample(),asr)
    assert seen==[(4000,8000)]


def test_no_synthetic_or_complete_or_silent_audio_as_partial_proof():
    d = sample()
    for change in ({"sound": False}, {"played": {"0": 0}}, {"played": {"0": 8000}},
                   {"played": {"0": 8001}}):
        assert not audio_check(dict(d, **change), lambda *_: [])
    silent = copy.deepcopy(d)
    silent["segments"][0]["pcm"] = base64.b64encode(bytes(16000)).decode()
    assert not audio_check(silent, lambda *_: (_ for _ in ()).throw(AssertionError()))
    bad = copy.deepcopy(d)
    bad["segments"][0]["pcm"] = "invalid!"
    assert not audio_check(bad, lambda *_: [])


def test_cursor_cannot_skip_a_segment_or_change_playback():
    d = sample()
    second = dict(d["segments"][0], segment=1, start=2)
    d["segments"].append(second)
    d["played"]["1"] = 1
    assert not audio_check(d, lambda *_: [])
    d["played"]["0"] = 8000
    d["segments"][1]["playback"] = "other"
    assert not audio_check(d, lambda *_: [])
    d["segments"][1]["playback"] = "p"
    d["segments"][1]["start"] = 2.1
    d["played"]["1"] = 100
    assert not audio_check(d, lambda *_: (_ for _ in ()).throw(AssertionError()))


def result():
    from latency_voice_check import STAGES
    stages=[]
    for i,(stage,profile) in enumerate(zip(STAGES,("L","G","X","F","L","L","L","L"))):
        scene="scene1" if i in (0,6) else "scene2" if i==4 else "personal"
        proof="a"*32 if scene=="scene1" else "b"*32 if scene=="scene2" else "personal"
        row=dict(stage=stage,profile=profile,scene=scene,sceneProof=proof,teacher="mentor" if i==5 else "tutor",
            subject="c"*32,message=f"{i:032x}",delivery=f"{i+10:032x}",slot=f"{i+20:032x}",
            memoryState="ready",responseMatch=True,sound=True,ledger=True,journal=True,commitments=True,complete=i!=1)
        if i==1: row.update(partial=True,asr=True,partialProof="d"*64)
        if i==2: row.update(repeat=True)
        stages.append(row)
    return dict(status="complete",sameSubject=True,windows=["correction","withdrawal"],
                factProofs={k:"confirmed" for k in ("correction","guitar","withdrawal","fact_check")},
                windowProofs=["a"*64,"b"*64],stages=stages)


def test_result_requires_distinct_real_scenes_slots_subject_and_playback():
    good = result()
    assert validate_result(good)
    for index, key, value in ((1, "asr", False), (2, "repeat", False), (3, "ledger", False),
                              (4, "sceneProof", good["stages"][0]["sceneProof"]),
                              (4, "subject", "b" * 32), (4, "slot", good["stages"][0]["slot"]),
                              (3, "responseMatch", False), (2, "complete", False)):
        bad = copy.deepcopy(good)
        bad["stages"][index][key] = value
        assert not validate_result(bad)
