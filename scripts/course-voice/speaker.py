"""Single-call anonymous change detection on PCM from the authorized microphone."""

import hashlib
import sys
from pathlib import Path

import numpy as np
import sherpa_onnx

DIGEST = "98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5"


class Session:
    def __init__(self, path, live=False):
        self.live = live
        if hashlib.sha256(Path(path).read_bytes()).hexdigest() != DIGEST:
            raise ValueError("Unexpected model")
        self.extractor = sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=path, num_threads=1)
        )
        self.reference = None

    def analyze(self, pcm):
        self.insufficient = True
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        # Avoid feeding endpoint padding and silence into the comparison.
        frames = samples[: len(samples) // 480 * 480].reshape(-1, 480)
        if not frames.size:
            return False
        rms = np.sqrt(np.mean(frames**2, axis=1))
        loud = np.flatnonzero(rms > max(0.002, rms.max() * 0.035))
        if len(loud) < 12:
            return False
        # Keep up to one real VAD margin (200 ms) on each side of a short
        # live fragment. Do not concatenate different endpoints, pad missing
        # audio or let the context change the existing per-piece checks.
        context = frames[max(0, loud[0] - 10) : loud[-1] + 11]
        frames = frames[max(0, loud[0] - 2) : loud[-1] + 3]

        def vector(block):
            stream = self.extractor.create_stream()
            stream.accept_waveform(24000, block.ravel())
            stream.input_finished()
            if not self.extractor.is_ready(stream):
                raise ValueError("Too little speech")
            v = np.asarray(self.extractor.compute(stream))
            norm = np.linalg.norm(v)
            if not np.isfinite(norm) or norm < 1e-8:
                raise ValueError("Unknown speaker")
            return v / norm

        v = vector(context if self.live else frames)
        self.insufficient = False
        ref = self.reference if self.reference is not None else v
        if v @ ref < 0.57:
            return False
        # Guard against a second voice completing a phrase in the same turn.
        if len(frames) >= 120:
            for part in np.array_split(frames, len(frames) // 60):
                score = vector(part) @ ref
                if score < 0.46:
                    return False
        if self.reference is None:
            self.reference = v
        return True


if __name__ == "__main__":
    session = Session(sys.argv[1], sys.argv[2:] == ["live"])
    while header := sys.stdin.buffer.read(4):
        size = int.from_bytes(header, "little")
        if not 0 < size <= 48000 * 25:
            break
        try:
            accepted = session.analyze(sys.stdin.buffer.read(size))
        except (ValueError, RuntimeError):
            status = b"3"
        else:
            status = b"1" if accepted else b"2" if session.insufficient else b"0"
        sys.stdout.buffer.write(status)
        sys.stdout.buffer.flush()
