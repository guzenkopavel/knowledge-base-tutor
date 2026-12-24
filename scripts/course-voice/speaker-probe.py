"""Synthetic voices, isolated from any user microphone."""

import subprocess

from speaker import Session


def pcm(text, voice):
    cmd = (
        "import {courseLocal} from './services/voice-api/src/providers/course-local.ts';"
        "process.stdout.write(await courseLocal(process.argv[1],process.argv[2],new AbortController().signal))"
    )
    return subprocess.check_output(
        ["node", "--import", "tsx", "--input-type=module", "-e", cmd, text, voice]
    )


s = Session(".venv/cv-speaker/voice.onnx")
a = pcm("Can I have two towels, please?", "en")
b = pcm("Can I have tea, please?", "en")
c = pcm("Дайте мне, пожалуйста, кофе.", "ru")
print(
    "primary / same / other / both",
    s.analyze(a),
    s.analyze(b),
    s.analyze(c),
    s.analyze(a + c),
)
assert s.analyze(a) and s.analyze(b)
assert not s.analyze(c) and not s.analyze(a + c)
assert not s.analyze(bytes(48000))

# Exercise the live VAD margin with two true speaker changes and silence.
# No synthetic padding is added by the verifier.
live = Session(".venv/cv-speaker/voice.onnx", live=True)
assert live.analyze(a)
assert live.analyze(b)
assert not live.analyze(c)
assert not live.analyze(a + c)
assert not live.analyze(bytes(48000))
print("live voice: same accepted, other / overlap / silence denied")
