"""Read-only aggregate diagnostics of matched mono PCM24k sets, independent of votes."""

import json
import os
from pathlib import Path
from statistics import median
from uuid import UUID

import numpy as np


def signal(raw, samples):
    if not samples or len(raw) != samples * 2:
        raise ValueError("Invalid PCM length")
    pcm = np.frombuffer(raw, dtype="<i2")
    energy = np.square(pcm.astype(float) / 32768)
    starts = np.arange(0, samples, 240)
    power = np.add.reduceat(energy, starts) / np.minimum(samples - starts, 240)
    active = np.flatnonzero(power >= 1e-4)
    if not active.size:
        raise ValueError("No frame reached -40 dBFS RMS")
    return {
        "duration_ms": samples / 24,
        "leading_ms": int(active[0]) * 10,
        "trailing_ms": max(0, samples / 24 - (int(active[-1]) + 1) * 10),
        "rail_samples": int(np.count_nonzero((pcm == -32768) | (pcm == 32767))),
    }


def compare(folder):
    groups = {}
    slots = set()
    for line in (folder / "index.jsonl").read_text().splitlines():
        row = json.loads(line)
        group = groups.setdefault((row["row"], row["pass"]), {})
        slot = str(UUID(row["slot"]))
        code = row["code"]
        if row["status"] != "ok" or code in group or slot in slots:
            raise ValueError("Failed or duplicate recording")
        slots.add(slot)
        group[code] = signal((folder / (slot + ".pcm")).read_bytes(), row["samples"])
    if not groups or any(set(g) != set("LGFX") for g in groups.values()):
        raise ValueError("Unpaired corpus")
    result = {}
    for code in "LGFX":
        rows = [g[code] for g in groups.values()]
        result[code] = {
            "count": len(rows),
            **{
                key: round(median(r[key] for r in rows), 1)
                for key in ("duration_ms", "leading_ms", "trailing_ms")
            },
            "rail_samples": sum(r["rail_samples"] for r in rows),
        }
    return result


if __name__ == "__main__":
    print(json.dumps(compare(Path(os.environ["COURSES_TTS_DIRECTORY"]) / "corpus")))
