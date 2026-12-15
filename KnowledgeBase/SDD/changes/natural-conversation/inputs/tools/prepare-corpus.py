"""Prepare reproducible synthetic PCM fixtures on macOS, never play them."""
import argparse
import array
import hashlib
import json
import random
import subprocess
import tempfile
import wave
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("output", type=Path)
args = parser.parse_args()
manifest = json.loads((Path(__file__).parents[1] / "corpus.json").read_text())
args.output.mkdir(parents=True, exist_ok=True)
rate = manifest["sampleRate"]
records = []
for case in manifest["cases"]:
    audio = bytearray(b"\0" * (rate // 5 * 2))
    spans = []
    for text in case["parts"]:
        voice = "Samantha" if case["language"] == "en" or text == "Uh-huh." else "Milena"
        with tempfile.TemporaryDirectory() as tmp:
            aiff, wav = Path(tmp) / "speech.aiff", Path(tmp) / "speech.wav"
            subprocess.run(["say", "-v", voice, "-r", "175", "-o", str(aiff), text], check=True)
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(aiff), "-ar", str(rate), "-ac", "1", str(wav)], check=True)
            with wave.open(str(wav)) as source:
                pcm = source.readframes(source.getnframes())
        start = len(audio) // 2
        audio.extend(pcm)
        spans.append({"startSample": start, "endSample": len(audio) // 2, "text": text, "voice": voice})
        audio.extend(b"\0" * (rate * case["pauseMs"] // 1000 * 2))
    if case["kind"] == "noise":
        rng = random.Random(case["id"])
        audio.extend(array.array("h", [rng.randint(-1200, 1200) for _ in range(rate // 3)]).tobytes())
    audio.extend(b"\0" * (rate // 5 * 2))
    target = args.output / (case["id"] + ".wav")
    with wave.open(str(target), "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        out.writeframes(audio)
    records.append({"id": case["id"], "file": target.name, "sha256": hashlib.sha256(target.read_bytes()).hexdigest(), "samples": len(audio) // 2, "spans": spans})
    print(case["id"], flush=True)
(args.output / "recordings.json").write_text(json.dumps(records, ensure_ascii=False, indent=2) + "\n")
