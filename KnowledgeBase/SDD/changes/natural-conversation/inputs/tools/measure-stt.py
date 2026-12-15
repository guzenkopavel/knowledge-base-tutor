"""Direct native decoder baseline. Excludes VAD, endpoint and network latency."""
import argparse
import asyncio
import importlib.metadata
import json
import platform
import statistics
import subprocess
import time
from pathlib import Path
from voice_input.whisper_stt import load_engine

parser = argparse.ArgumentParser()
parser.add_argument("corpus", type=Path)
parser.add_argument("report", type=Path)
args = parser.parse_args()
manifest = json.loads((Path(__file__).parents[1] / "corpus.json").read_text())

async def main():
    engine = load_engine()
    rows = []
    for case in manifest["cases"]:
        path = args.corpus / (case["id"] + ".wav")
        pcm = subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(path), "-ar", "16000", "-ac", "1", "-f", "s16le", "-"], check=True, stdout=subprocess.PIPE).stdout
        for repeat in range(manifest["repetitions"]):
            start = time.perf_counter()
            result = await engine.transcribe(pcm, "WebSocket, OpenRouter, API, backend, staging, production, README, pull request")
            row = {"id": case["id"], "repeat": repeat, "decodeMs": round((time.perf_counter()-start)*1000), "text": result.get("text", ""), "language": result.get("language")}
            rows.append(row)
            print(json.dumps({"id": row["id"], "repeat": repeat, "decodeMs": row["decodeMs"]}), flush=True)
    values = sorted(r["decodeMs"] for r in rows)
    report = {"kind": "native-STT-only; no VAD, endpoint, GLM or TTS", "machine": platform.machine(), "versions": {p: importlib.metadata.version(p) for p in ("pipecat-ai", "mlx-whisper", "onnxruntime")}, "n": len(rows), "p50Ms": statistics.median(values), "p95Ms": values[int(.95*(len(values)-1))], "results": rows}
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n")
    engine.close()

asyncio.run(main())
