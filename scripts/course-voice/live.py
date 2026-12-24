"""Run from root with PYTHONPATH=. and the private disposable pilot environment."""

import asyncio
import json
import os
import secrets
import subprocess
import wave
from tempfile import TemporaryDirectory
from time import monotonic

from websockets.asyncio.client import connect as socket

from services.courses.http.auth import hashed
from services.courses.storage import connect, uid
from services.courses.tests.client import Client


def issue():
    token = secrets.token_urlsafe(32)
    with connect() as db:
        db.execute(
            """INSERT INTO accounts(app_id,tenant_id,subject_id,grants,login_hash)
            VALUES ('a','demo',%s,%s,%s)""",
            (uid(), ["learn"], hashed(token)),
        )
    client = Client(token)
    enrollment = client.post(
        "/enrollments", {"course": "english-foundations", "edition": "1"}
    )
    path = "/enrollments/" + enrollment["enrollmentId"]

    def view():
        import time

        deadline = monotonic() + 60
        while monotonic() < deadline:
            result = client.get(path)
            if not result["pendingOperation"]:
                return result
            time.sleep(0.2)
        raise TimeoutError()

    client.post(path + "/actions", {"action": "start"}, view()["version"])
    state = view()
    card = state["current"]
    client.post(
        path + "/deliveries/" + card["deliveryId"] + "/ack",
        {"attemptId": card["attemptId"], "digest": card["digest"], "status": "shown"},
        state["version"],
    )
    if os.environ.get("COURSE_HINT_TEST"):
        client.post(path + "/actions", {"action": "hint"}, view()["version"])
        card = view()["current"]
        assert card["assistance"] == "example"
    lesson = client.get(path + "/lesson")
    return (
        client.post(
            path + "/lesson/calls",
            {
                key: lesson[key]
                for key in ("lessonId", "scopeRev", "generation", "modeRev")
            },
            view()["version"],
        ),
        card["deliveryId"],
        view,
        client,
        path,
    )


async def synth(text, voice):
    return await asyncio.to_thread(
        subprocess.check_output,
        [
            "node",
            "--import",
            "tsx",
            "--input-type=module",
            "-e",
            (
                "import {courseLocal} from './services/voice-api/src/providers/course-local.ts';"
                "process.stdout.write(await courseLocal(process.argv[1], process.argv[2],new AbortController().signal))"
            ),
            text,
            voice,
        ],
    )


def alternate_short():
    # Synthetic reference only. No text sent to the recognizer or lesson service.
    voice = os.environ["COURSE_PROBE_VOICE"]
    rate = os.getenv("COURSE_PROBE_RATE", "")
    assert voice in {"Daniel", "Samantha", "Karen", "Moira"}
    assert rate in {"", "145", "160", "180"}
    with TemporaryDirectory() as tmp:
        path = tmp + "/phrase.wav"
        subprocess.run(
            [
                "/usr/bin/say",
                "-v",
                voice,
                *(["-r", rate] if rate else []),
                "--file-format=WAVE",
                "--data-format=LEI16@24000",
                "-o",
                path,
            ],
            input=b"Tea.",
            check=True,
        )
        with wave.open(path, "rb") as source:
            assert (
                source.getnchannels(),
                source.getsampwidth(),
                source.getframerate(),
            ) == (1, 2, 24000)
            print(
                voice,
                rate or "default",
                "PCM seconds",
                round(source.getnframes() / 24000, 3),
            )
            return source.readframes(source.getnframes())


async def main():
    correction = bool(os.environ.get("COURSE_CORRECTION_TEST"))
    short = correction or bool(os.environ.get("COURSE_TEA_TEST"))
    if short and os.getenv("COURSE_PROBE_VOICE"):
        pcm = await asyncio.to_thread(alternate_short)
    else:
        pcm = await synth("Tea." if short else "Can I have two towels please?", "en")
    second = (
        await synth("Дайте мне, пожалуйста, кофе.", "ru")
        if os.environ.get("COURSE_SPEAKER_TEST")
        else None
    )
    call, delivery, view, client, path = issue()
    async with socket(
        call["url"], origin=os.environ["COURSES_ORIGIN"], proxy=None
    ) as ws:
        await ws.send(
            json.dumps(
                {
                    "type": "course.v1.open",
                    "callId": call["callId"],
                    "ticket": call["ticket"],
                }
            )
        )
        assert json.loads(await ws.recv())["type"] == "course.v1.ready"
        if os.environ.get("COURSE_TTS_TEST"):
            await ws.send(
                json.dumps({"type": "course.v1.speak", "deliveryId": delivery})
            )
            event = json.loads(await ws.recv())
            assert event["type"] == "course.v1.audio", event["type"]
        started = monotonic()
        source = bytes(24000) + pcm + bytes(240000)
        for i in range(0, len(source), 1920):
            await ws.send(source[i : i + 1920])
            await asyncio.sleep(max(0, started + (i + 1920) / 48000 - monotonic()))
        events = []
        while True:
            event = json.loads(await asyncio.wait_for(ws.recv(), 12))
            events.append(event["type"])
            assert event["type"] != "course.v1.error", event.get("code")
            if event["type"] == "course.v1.final":
                print(
                    events.count("course.v1.start"),
                    "starts",
                    events.count("course.v1.interrupted"),
                    "interrupts",
                    event["decision"]["status"],
                    event["text"],
                )
                assert event["decision"]["status"] == "review"
                if correction:
                    assert event["text"].lower().strip(" .?!") == "t"
                    assert "operationId" not in event["decision"]
                    resolution = client.post(
                        path + "/lesson/turns/" + event["turnId"] + "/resolve",
                        {
                            "decision": "confirmAnswer",
                            "text": "Tea.",
                            "edited": True,
                            "inputRev": event["inputRev"],
                        },
                        view()["version"],
                    )
                    view()
                    receipt = client.get("/operations/" + resolution["operationId"])
                    print("Manually corrected homophone", receipt["result"]["criteria"])
                    assert receipt["result"]["criteria"] == {"polite-request": "retry"}
                    assert not receipt["result"]["credit"]
                elif short:
                    assert event["text"].lower().strip(" .?!") == "tea"
                    assert event["decision"]["intent"] == "answer"
                else:
                    assert "two towels" in event["text"].lower()
                assert events.count("course.v1.start") == 1
                if os.environ.get("COURSE_TTS_TEST"):
                    assert events.count("course.v1.interrupted") == 1
                break
        if second:
            started = monotonic()
            source = bytes(12000) + second + bytes(144000)
            for i in range(0, len(source), 1920):
                await ws.send(source[i : i + 1920])
                await asyncio.sleep(max(0, started + (i + 1920) / 48000 - monotonic()))
            while True:
                event = json.loads(await asyncio.wait_for(ws.recv(), 12))
                assert event["type"] not in ("course.v1.error", "course.v1.partial")
                if event["type"] == "course.v1.final":
                    assert not event["text"] and event["decision"]["intent"] == "ignore"
                    print("Other speaker discarded with empty transcript")
                    break
    if os.environ.get("COURSE_HINT_TEST"):
        current = view()["current"]
        assert current["deliveryId"] == delivery and current["assistance"] == "example"
        print("Hint remains recorded after interrupted TTS and disconnect")


if __name__ == "__main__":
    asyncio.run(main())
