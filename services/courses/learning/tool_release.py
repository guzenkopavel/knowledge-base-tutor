"""Read-only binding to explicitly released Library descriptions."""
import hashlib
import json

from ..contracts import Failure
from . import tool_catalog as catalog


def payload(source, composition):
    return {"schema": "persea.lesson-tool.v1", "source": source, "composition": composition}


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def checksum(text):
    return hashlib.sha256(text.encode()).hexdigest()


def read(client, release):
    catalog._check(isinstance(release, dict) and set(release) == {"ref", "digest"}
                   and isinstance(release["ref"], dict) and set(release["ref"]) ==
                   {"collectionId", "objectId", "revision"} and isinstance(release["digest"], str))
    try:
        item = client.call("read", {"ref": release["ref"], "role": "example", "format": "text", "purpose": "display"})
        text = item.get("text")
        catalog._check(item.get("kind") == "text" and item.get("nextOffset") is None
                       and isinstance(text, str) and checksum(text) == release["digest"])
        value = json.loads(text)
        catalog._check(encode(value) == text)
        return value
    except (ValueError, TypeError) as exc:
        raise Failure(409, "version_conflict") from exc
