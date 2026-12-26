"""Flag synthetic calibration samples for human review, with no transcript output."""

import json
import os
import re
import subprocess
from collections import Counter
from pathlib import Path

import mlx_whisper
import numpy as np


def words(text):
    return re.findall(r"\w+", text.casefold().replace("ё", "е"))


def long_onset(audio, result, expected):
    # Whisper often anchors the first token to zero even with leading silence.
    # Keep acoustic evidence separate from the alignment of the second word.
    frames = audio[:len(audio) // 160 * 160].reshape(-1, 160)
    rms = np.sqrt(np.mean(frames ** 2, axis=1))
    def start(db):
        active = rms >= 10 ** (db / 20)
        hits = np.flatnonzero(active[:-2] & active[1:-1] & active[2:])
        return int(hits[0]) * 10 if hits.size else None

    tokens = [w for seg in result["segments"] for w in seg["words"]]
    if len(tokens) < 2 or [words(w["word"]) for w in tokens[:2]] != [[x] for x in expected[:2]]:
        return None
    return {
        "onsets_ms": [start(db) for db in (-50, -45, -40)],
        "second_word_ms": round(float(tokens[1]["start"]) * 1000),
    }


def screen(folder, source):
    texts = dict(re.findall(r"^\| (\d\d) \| ([^|]+?) \|", source.read_text(), re.MULTILINE))
    rows = [
        json.loads(line) for line in (folder / "index.jsonl").read_text().splitlines()
    ]
    if (
        Counter((r["row"], r["code"], r["pass"]) for r in rows if r["status"] == "ok")
        != Counter((n, c, t) for n in texts for c in "LGFX" for t in (1, 2))
        or len(texts) != 12
        or len(rows) != 96
    ):
        raise ValueError("Complete matched corpus required")
    flags = []
    for row in rows:
        key = row["row"]
        path = folder / (row["slot"] + ".pcm")
        samples = subprocess.check_output(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-f",
                "s16le",
                "-ar",
                "24000",
                "-ac",
                "1",
                "-i",
                str(path),
                "-ar",
                "16000",
                "-f",
                "f32le",
                "-",
            ]
        )
        audio = np.frombuffer(samples, dtype=np.float32).copy()
        long_row = key in {"11", "12"}
        result = mlx_whisper.transcribe(
            audio,
            word_timestamps=long_row,
            path_or_hf_repo=".venv/cv-base",
            language="ru" if key in {"02", "04", "05", "09", "11"} else "en",
            temperature=0,
            condition_on_previous_text=False,
            verbose=None,
        )
        heard = words(result["text"])
        expected = words(texts[key])
        flags.append(
            {
                "profile": row["code"],
                "row": key,
                "take": row["pass"],
                "exact": expected == heard,
                "first": heard[:1] == expected[:1],
                "last": heard[-1:] == expected[-1:],
                "two_towels": "two towels" in " ".join(heard),
                "two_towel": bool(re.search(r"\btwo towel\b", " ".join(heard))),
            }
        )
        if long_row:
            flags[-1]["alignment"] = long_onset(audio, result, expected)
    return flags


if __name__ == "__main__":
    source = Path(
        "KnowledgeBase/SDD/changes/persea-courses-multi-provider-tts/inputs/acceptance.md"
    )
    print(
        json.dumps(screen(Path(os.environ["COURSES_TTS_DIRECTORY"]) / "corpus", source))
    )
