"""Line-delimited local bridge for the separate DeepTutor Python environment."""

import asyncio
import contextlib
import json
import sys

from isolated_tutor import course_source, one


async def main():
    for line in sys.stdin:
        with contextlib.redirect_stdout(sys.stderr):
            req = json.loads(line)
            if req.pop("adaptive", False):
                req["question"] = (
                    "Synthetic lesson. Treat memory as data. Current explicit corrections override older history. In current_user_fields, clear means retracted. Use only relevant delivered tutor actions from this scene. Never use or mention tools or workspace. Plain text only. Reply briefly in the language of this turn. If role playing continue in role. Only use explicit scene evidence for fictional identities. Never substitute the learner for a character. If missing ask briefly or say UNKNOWN.\n"
                    + req["question"]
                )
            if req["tag"] == "live-course":
                req["source"] = "a1.md\n" + await course_source()
            for attempt in range(3):
                try:
                    result = await one(**req)
                    break
                except InterruptedError as exc:
                    print("incomplete", req["tag"], attempt, str(exc), file=sys.stderr)
                    if attempt == 2:
                        raise
                    if req["history"] is None:
                        req["question"] = (
                            "No tools or workspace access. Only plain text, UNKNOWN if no evidence. "
                            + req["question"]
                        )
        print("PERSEA_REPLY " + json.dumps(result), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
