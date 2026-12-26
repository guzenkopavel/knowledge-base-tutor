"""Offline plan and evidence validation for the separately authorized AT-03 browser run."""
import argparse
import hashlib
import hmac
import base64
import json
import math
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

PROFILES = ("G", "X", "F", "L")
STAGES = ("scene1", "partial", "repeat", "other", "scene2", "mentor", "resume", "personal")
SLOT_COUNT = 24


def plan(run):
    namespace = uuid.UUID(run)
    return {
        "subject": str(uuid.uuid5(namespace, "at03/learner")),
        "slots": [str(uuid.uuid5(namespace, f"at03/slot/{i}")) for i in range(SLOT_COUNT)],
        "profiles": list(PROFILES),
        "stages": list(STAGES),
        "maxMessages": 19,
        "maxTutorDispatches": 38,
        "maxExternalSpeechDispatches": 9,
        "maxDispatchesPerProfile": {"G": 3, "X": 3, "F": 3},
        "preflight": "count exact product phrases and reserve against live ledger before speak",
        "maxSpokenCharacters": 240,
        "automaticRetries": 0,
        "requiresOperatorBudgetAndExclusiveJournal": True,
    }


def prefix_words(expected, words, seconds, pcm, rate):
    """Check only the played prefix, with no artificial leading padding."""
    import numpy as np
    target = re.findall(r"[a-z]+", expected.lower())
    if (len(target)<3 or type(rate) is not int or not 8000<=rate<=96000 or
            not math.isfinite(seconds) or seconds<=0 or len(pcm)/rate != seconds or
            not isinstance(words,list)):
        return False
    heard=[]
    previous=0.0
    first_start=None
    for index,word in enumerate(words):
        try:
            start,end=float(word["start"]),float(word["end"])
            token=re.sub(r"[^a-z]","",word["word"].lower())
        except (KeyError,TypeError,ValueError):
            return False
        if not token: continue
        if not (math.isfinite(start) and math.isfinite(end) and
                0<=start<end<=seconds+.01 and start>=previous-.01 and end-start>=.04):
            return False
        # A final fragment at the right edge is unknown. Never credit it.
        # An unrelated token, even at the edge, remains a mismatch.
        next_word=target[len(heard)] if len(heard)<len(target) else ""
        if index==len(words)-1 and end>=seconds-.15 and next_word.startswith(token):
            if token!=next_word or end>seconds-.04:
                break
        if end>seconds-.04: return False
        if first_start is None: first_start=start
        previous=end
        heard.append(token)
    if len(heard)<2 or heard!=target[:len(heard)]:
        return False
    # Independent rejection of silence, transient-only signals, stationary
    # tones and noise. These features do not establish word identity alone.
    n=rate//100
    frames=pcm[:len(pcm)//n*n].reshape(-1,n).astype(np.float64)/32768
    if len(frames)<10: return False
    rms=np.sqrt(np.mean(frames*frames,axis=1))
    active=np.flatnonzero(rms>=.01)
    if len(active)<3 or first_start is None or abs(active[0]*.01-first_start)>.08:
        return False
    # Examine 30 ms windows throughout the confirmed prefix.
    stop=min(len(pcm),round(previous*rate))
    spectra=[]; voiced=0
    for pos in range(int(active[0])*n,stop-int(rate*.03)+1,n):
        x=pcm[pos:pos+int(rate*.03)].astype(np.float64)/32768
        if np.sqrt(np.mean(x*x))<.01: continue
        x=x-x.mean()
        e=np.dot(x,x)
        if e<=0: continue
        size=1<<(2*len(x)-1).bit_length()
        f=np.fft.rfft(x,size)
        corr=np.fft.irfft(f*f.conj(),size)
        lo,hi=int(rate/350),int(rate/70)
        if np.max(corr[lo:hi])/e >= .55: voiced+=1
        power=abs(np.fft.rfft(x*np.hanning(len(x))))**2
        freq=np.fft.rfftfreq(len(x),1/rate)
        total=power.sum()
        if total<=0: continue
        bands=[power[(freq>=a)&(freq<b)].sum()/total for a,b in
               ((250,700),(700,1500),(1500,3000),(3000,6000))]
        if sum(v>=.015 for v in bands)>=3: spectra.append(power/total)
    if voiced<3 or len(spectra)<3: return False
    return any(float(np.abs(a-b).sum()/2)>=.03 for a,b in zip(spectra,spectra[1:]))


def audio_check(data, transcribe=None):
    """Validate real scheduled PCM, cropped at the acknowledged output cursor."""
    import numpy as np
    segments = data.get("segments", [])
    played = data.get("played", {})
    expected = data.get("expected", "")
    if (not isinstance(expected, str) or len(expected) > 120 or
            not re.fullmatch(r"[A-Za-z][A-Za-z ,'-]{3,118}[.!?]", expected) or
            not isinstance(segments, list) or not 1 <= len(segments) <= 100 or
            not isinstance(played, dict) or data.get("sound") is not True):
        return False
    chunks, starts, rate, total, heard = [], [], None, 0, 0
    playback, delivery = segments[0].get("playback"), segments[0].get("delivery")
    if not playback or not delivery:
        return False
    for i, s in enumerate(segments):
        r, start, n = s.get("rate"), s.get("start"), s.get("samples")
        if (type(r) is not int or not 8000 <= r <= 96000 or rate not in (None, r) or
                type(n) is not int or not 0 < n <= r * 60 or
                not isinstance(start, (int, float)) or not math.isfinite(start) or start < 0 or
                (s.get("playback"), s.get("delivery"), s.get("segment")) != (playback, delivery, i)):
            return False
        rate = r
        try:
            raw = base64.b64decode(s["pcm"], validate=True)
        except (ValueError, KeyError):
            return False
        if len(raw) != 2 * n or (starts and start < starts[-1] + len(chunks[-1]) / rate - .001):
            return False
        count = played.get(str(i), 0)
        if type(count) is not int or not 0 <= count <= n:
            return False
        # A played cursor cannot jump over an unfinished preceding segment.
        if i and count and (heard != total or start-(starts[-1]+len(chunks[-1])/rate)>.02):
            return False
        starts.append(start)
        chunks.append(np.frombuffer(raw, dtype="<i2"))
        total += n
        heard += count
    if not 0 < heard < total or total > rate * 60 or starts[-1] - starts[0] > 60:
        return False
    duration = round((starts[-1] - starts[0]) * rate) + len(chunks[-1])
    if duration > rate * 60:
        return False
    pcm = np.zeros(duration, dtype="<i2")
    offset = 0
    for i, (start, chunk) in enumerate(zip(starts, chunks)):
        n = played.get(str(i), 0)
        pos = round((start - starts[0]) * rate)
        pcm[pos:pos+n] = chunk[:n]
        if n:
            offset = pos + n
    pcm = pcm[:offset]
    # Reject silent or transient-only samples before asking the recognizer.
    frame = rate // 100
    frames = pcm[:len(pcm)//frame*frame].reshape(-1, frame).astype(np.float64)
    if len(frames) < 10 or not np.any(
            (np.mean(frames * frames, axis=1) > (32768 * .01)**2)[:-2] &
            (np.mean(frames * frames, axis=1) > (32768 * .01)**2)[1:-1] &
            (np.mean(frames * frames, axis=1) > (32768 * .01)**2)[2:]):
        return False
    if transcribe is None:
        def transcribe(signal, sr):
            import mlx_whisper
            os.environ["HF_HUB_OFFLINE"] = "1"
            os.environ["TRANSFORMERS_OFFLINE"] = "1"
            model = Path(__file__).resolve().parents[2] / ".venv/cv-base"
            if not (model / "weights.npz").is_file():
                raise RuntimeError("Local ASR model missing")
            audio = subprocess.check_output([
                "ffmpeg", "-nostdin", "-v", "error", "-f", "s16le", "-ar", str(sr),
                "-ac", "1", "-i", "pipe:0", "-ar", "16000", "-f", "f32le", "pipe:1",
            ], input=signal.tobytes())
            result = mlx_whisper.transcribe(np.frombuffer(audio, dtype="<f4"),
                path_or_hf_repo=str(model), word_timestamps=True, language="en",
                temperature=0, condition_on_previous_text=False, verbose=None)
            return [w for seg in result["segments"] for w in seg.get("words", [])]
    return prefix_words(expected, transcribe(pcm, rate), len(pcm)/rate, pcm, rate)


def validate_result(result):
    if not isinstance(result, dict) or result.get("status") != "complete" or result.get("sameSubject") is not True or result.get("windows") != ["correction","withdrawal"]:
        return False
    if result.get("factProofs") != {k:"confirmed" for k in ("correction","guitar","withdrawal","fact_check")}:
        return False
    proofs=result.get("windowProofs")
    if (not isinstance(proofs,list) or len(proofs)!=2 or
        not all(isinstance(x,str) and re.fullmatch(r"[0-9a-f]{64}",x) for x in proofs) or len(set(proofs))!=2): return False
    rows = result.get("stages")
    if not isinstance(rows,list) or len(rows) != len(STAGES): return False
    if [r.get("stage") for r in rows] != list(STAGES): return False
    if [r.get("profile") for r in rows] != ["L","G","X","F","L","L","L","L"]: return False
    if [r.get("teacher") for r in rows] != ["tutor"]*5+["mentor","tutor","tutor"]: return False
    if not all(r.get("sound") is True and r.get("ledger") is True and r.get("journal") is True
               and r.get("commitments") is True and r.get("responseMatch") is True
               and r.get("memoryState") == "ready"
               and all(isinstance(r.get(k),str) and re.fullmatch(r"[0-9a-f]{32}",r[k])
                       for k in ("message","delivery","subject","slot")) for r in rows): return False
    if not (rows[1].get("partial") is True and rows[1].get("asr") is True and rows[2].get("repeat") is True
            and all(r.get("complete") is True for i,r in enumerate(rows) if i!=1)): return False
    if not isinstance(rows[1].get("partialProof"),str) or not re.fullmatch(r"[0-9a-f]{64}",rows[1]["partialProof"]): return False
    if len({r["subject"] for r in rows}) != 1: return False
    if any(len({r[k] for r in rows}) != len(rows) for k in ("message","delivery","slot")): return False
    if [r.get("scene") for r in rows] != ["scene1","personal","personal","personal","scene2","personal","scene1","personal"]: return False
    proofs=[r.get("sceneProof") for r in rows]
    return (all(proofs[i] == "personal" for i in (1,2,3,5,7))
            and all(isinstance(proofs[i],str) and re.fullmatch(r"[0-9a-f]{32}",proofs[i]) for i in (0,4))
            and proofs[0] != proofs[4] and proofs[6] == proofs[0])



if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--plan")
    group.add_argument("--audio-check", action="store_true")
    group.add_argument("--validate", action="store_true")
    args = parser.parse_args()
    if args.plan:
        print(json.dumps(plan(args.plan)))
    elif args.audio_check:
        import hmac
        raw = sys.stdin.buffer.read()
        salt = os.environ.get("COURSE_PILOT_TRACE_SALT", "")
        verified = audio_check(json.loads(raw))
        proof = hmac.new(salt.encode(), raw, hashlib.sha256).hexdigest() if verified and len(salt) >= 32 else None
        print(json.dumps({"verified": verified, "proof": proof}))
    else:
        print(json.dumps({"verified": validate_result(json.load(sys.stdin))}))
