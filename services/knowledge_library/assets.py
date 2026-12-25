"""Opaque, immutable local objects. No client paths or public static mounts."""

import base64
import os
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from .auth import Failure


def store(asset):
    try:
        data = base64.b64decode(asset["data"], validate=True)
    except ValueError:
        raise Failure(422, "invalid_request") from None
    if not 0 < len(data) <= 8 * 1024**2 or sha256(data).hexdigest() != asset["digest"]:
        raise Failure(422, "invalid_request")
    directory = Path(os.environ["KNOWLEDGE_LIBRARY_ASSETS"])
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = uuid4().hex
    with os.fdopen(
        os.open(directory / key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
    ) as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    return {
        "kind": "file",
        "key": key,
        "size": len(data),
        "mediaType": asset["mediaType"],
        "digest": asset["digest"],
    }


def load(asset):
    try:
        data = (
            Path(os.environ["KNOWLEDGE_LIBRARY_ASSETS"]) / asset["key"]
        ).read_bytes()
    except OSError:
        raise Failure(503, "unavailable") from None
    if len(data) != asset["size"] or sha256(data).hexdigest() != asset["digest"]:
        raise Failure(503, "unavailable")
    return data
