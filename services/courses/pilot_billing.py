"""One-use preflight for synthetic multi-voice trials. Never send learner data."""

import json
import os
import socket
import uuid
from decimal import Decimal
from pathlib import Path


def metered(body, route, *, slot=None):
    if os.getenv("COURSES_TTS_ISOLATED") != "1":
        return body
    if (
        os.getenv("COURSES_TTS_PILOT") != "synthetic"
        or body.get("model") != "deepseek/deepseek-v4.1-flash-1214"
        or route not in ("grader", "tutor", "memory")
    ):
        raise ValueError("Unpriced pilot route")
    # One completion, at most 1,048,576 input and 4096 output tokens.
    # At $0.02/$0.10 per million, $0.022 covers the whole context.
    priced = dict(body)
    for field in (
        "plugins",
        "web_search_options",
        "models",
        "transforms",
        "max_completion_tokens",
        "provider",
    ):
        priced.pop(field, None)
    priced.update(
        n=1,
        max_tokens=min(4096, int(body.get("max_tokens") or 4096)),
        provider={
            "only": ["primalabs/mxfp4", "relace/prime"],
            "max_price": {"prompt": 0.02, "completion": 0.10},
            "allow_fallbacks": False,
        },
    )
    preflight(priced, route, slot=slot)
    return priced


def preflight(priced, route, *, slot=None):
    request = {
        "route": route,
        "slot": slot or str(uuid.uuid4()),
        "bytes": len(json.dumps(priced, ensure_ascii=False).encode()),
    }
    _control(request)


def memory_receipt(slot, cost):
    if type(cost) not in (int, float):
        return
    nano = Decimal(str(cost)) * 1_000_000_000
    if not nano.is_finite() or nano < 0 or nano != nano.to_integral_value():
        return
    _control({"route": "memory", "slot": slot, "memoryNano": int(nano)})


def _control(request):
    path = Path(os.environ["COURSES_TTS_DIRECTORY"]) / "control.sock"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(2)
        client.connect(str(path))
        client.sendall((json.dumps(request) + "\n").encode())
        with client.makefile("rb") as reply:
            if json.loads(reply.readline(128)) != {"approved": True}:
                raise ValueError("Pilot limit")
