"""Optional local laughter evidence for completed microphone turns (YAMNet / AudioSet)."""
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import tempfile
from urllib.request import urlopen

import numpy as np
from loguru import logger

URL = 'https://huggingface.co/audiomagic/yamnet-onnx/resolve/f25b741c2f0bdc6d7e6db24b5fddda23347dbafd/yamnet.onnx'
SHA256 = 'd3835ffbbd4a1bb3e777f0ca217b5007907f5171dd5d17c4236b95b2af8f908e'

def model_path():
    return Path(os.environ.get('LAUGHTER_MODEL_PATH', '~/.cache/voice-input/yamnet-v1.onnx')).expanduser()

def prepare():
    path = model_path()
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == SHA256:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
    try:
        with urlopen(URL, timeout=60) as response:
            data = response.read(17_000_000)
        if hashlib.sha256(data).hexdigest() != SHA256:
            raise ValueError('Unexpected YAMNet checksum')
        tmp.write_bytes(data)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path

@lru_cache(maxsize=1)
def load_model():
    import onnxruntime as ort
    try:
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        return ort.InferenceSession(str(model_path()), opts, providers=['CPUExecutionProvider'])
    except Exception:
        logger.warning('Laughter model unavailable. Run npm run voice:prepare-laughter to enable acoustic evidence.')
        return None

def is_laughter(session, pcm):
    # Evaluate overlapping 0.975s windows. Ignore baby vocalisations, distress
    # and coughs even when the broad AudioSet laughter class also fires.
    wave = np.frombuffer(pcm, dtype='<i2').astype(np.float32) / 32768
    if len(wave) < 4000 or np.max(np.abs(wave)) < .012:
        return False
    # A laugh is short relative to YAMNet's 480 ms hop. Anchor to audible
    # onset and evaluate a half-hop offset so packet timing cannot hide it.
    onset = int(np.flatnonzero(np.abs(wave) >= .012)[0])
    wave = np.pad(wave[max(0, onset - 320):], (0, 7680))
    views = [session.run(['output_0'], {'waveform': np.pad(wave, (offset, 0))})[0]
             for offset in (0, 3840)]
    scores = np.concatenate(views)
    laugh = scores[:, [13, 15, 16, 17, 18]].max(axis=1)
    if scores[:, [14, 19, 20, 21, 22, 42]].max() >= .16:
        return False
    return bool(laugh.max() >= .35 and np.count_nonzero(laugh >= .22) >= 2
                or laugh.max() >= .65)

if __name__ == '__main__':
    print(prepare())
