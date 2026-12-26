"""Read-only, one-turn style projection. Never persist raw provider responses."""

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import httpx

from ...companion_client import Companion, CompanionError, _transport
from ...storage import uid
from .preferences import style

ERRORS = (
    CompanionError,
    httpx.HTTPError,
    KeyError,
    TypeError,
    ValueError,
    AttributeError,
)
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}")


@dataclass
class Projection:
    binding: tuple
    teacher: dict = field(default_factory=dict)
    memory: dict = field(default_factory=dict)
    user: dict = field(default_factory=dict)
    versions: tuple = ()
    initiative: bool = False
    consumed: bool = False
    expires: datetime = field(
        default_factory=lambda: datetime.now(UTC) + timedelta(seconds=30)
    )

    def matches(self, actor, teacher, settings, course, session):
        if (
            self.consumed
            or self.expires <= datetime.now(UTC)
            or self.binding
            != (
                *actor.owner,
                actor.revision,
                teacher,
                settings.version,
                course,
                session,
                "direct_answer",
            )
        ):
            return False
        self.consumed = True
        return True


def _preference(values):
    if len(values) != 1:
        return {}
    value = next(iter(values)).strip().lower()
    if value in ("text", "audio", "video", "animation", "image"):
        return {"format": value}
    if value in ("compact", "balanced", "detailed"):
        return {"length": value}
    if value in ("example", "one example", "один пример"):
        return {"start": "example"}
    if value in ("one short example", "один короткий пример"):
        return {"start": "example", "length": "compact"}
    return {}


def _timeout():
    return max(0.1, min(15.0, float(os.getenv("COURSES_PROFILE_TIMEOUT", "2"))))


def _user(client, actor, teacher, purpose, result):
    cfg = client.cfg
    root = httpx.URL(cfg["profile"])
    if (
        root.scheme != "https"
        and not (
            root.scheme == "http" and root.host in ("127.0.0.1", "localhost", "::1")
        )
        or not root.host
        or root.userinfo
        or root.query
        or root.fragment
    ):
        return {}, False
    now = datetime.now(UTC).isoformat()
    relation = (
        "pair"
        + hashlib.sha256(json.dumps([actor.subject, teacher]).encode()).hexdigest()
    )
    body = {
        "read_id": uid(),
        "purpose": purpose,
        "as_of": now,
        "known_at": now,
        "mode": "live",
        "fields": ["learning.format", "human.length", "human.explanation"],
        "scope": {
            "tenant": actor.tenant,
            "user": actor.subject,
            "persona": teacher,
            "relation": relation,
            "channel": "web",
            "audience": "private",
            "scene": None,
            "branch": "main",
        },
    }
    req = _transport().build_request(
        "POST",
        str(root).rstrip("/") + "/v1/users/" + actor.subject + "/views",
        headers={
            "Authorization": "Bearer " + cfg["profile_token"],
            "X-Expected-App": actor.app,
            "X-Expected-Tenant": actor.tenant,
        },
        json=body,
        timeout=_timeout(),
    )
    req.headers.pop("cookie", None)
    response = _transport().send(req)
    response.raise_for_status()
    value = response.json()
    if value["next_cursor"] is not None or datetime.fromisoformat(
        value["expires_at"]
    ) <= datetime.now(UTC):
        return {}, False
    result.expires = min(result.expires, datetime.fromisoformat(value["expires_at"]))
    if not isinstance(value["features"], list):
        return {}, False
    if purpose == "initiative":
        # The grant authorizes this contact; may_ask values are never applied.
        return {}, True
    # A field can only affect its declared axis. on_request and may_ask
    # never grant permission to silently apply a preference.
    result_style = {}
    for axis, allowed in {
        "learning.format": ("text", "audio", "video", "animation", "image"),
        "human.length": ("compact", "detailed"),
        "human.explanation": ("example",),
    }.items():
        candidates = {
            f["value"]
            for f in value["features"]
            if f["field"] == axis
            and f["kind"] == "stated_preference"
            and f["use"] == "apply_silently"
            and f["qualifier"] == {}
            and f["value"] in allowed
        }
        result_style.update(_preference(candidates))
    return result_style, False


def prepare(
    actor,
    teacher_id,
    settings,
    *,
    course,
    session,
    purpose="direct_answer",
    base_revision=None,
    variant_id=None,
    variant_revision=None,
    teacher_only=False,
):
    """Use after authorizing the pair. Outside SQL transactions, immediately before use."""
    result = Projection(
        (
            *actor.owner,
            actor.revision,
            teacher_id,
            settings.version,
            course,
            session,
            purpose,
        )
    )
    if (
        (not settings.personalization and not teacher_only)
        or not ID.fullmatch(teacher_id)
        or not ID.fullmatch(actor.subject)
        or purpose not in ("direct_answer", "initiative")
        or purpose == "initiative"
        and settings.mode != "proactive"
    ):
        return result
    try:
        client = Companion(*actor.owner, teacher_id, session=session)
        if client.cfg.get("operator"):
            client._post("operator", "/bind", client.scope, timeout=_timeout())
        query = {
            k: v
            for k, v in {
                "base_revision": base_revision,
                "variant_id": variant_id,
                "expected_variant_revision": variant_revision,
            }.items()
            if v is not None
        }
        agent = client._post(
            "agent",
            "/v1/personas/" + teacher_id + "/resolve",
            query,
            timeout=_timeout(),
        )
        if (
            agent["persona_id"] != teacher_id
            or agent["variant_id"] != variant_id
            or base_revision is not None
            and agent["base_revision"] != base_revision
            or variant_revision is not None
            and agent["variant_revision"] != variant_revision
        ):
            return result
        result.versions = (
            agent["base_revision"],
            agent["variant_id"],
            agent["variant_revision"],
        )
        tone = agent["card"]["tone"]
        result.teacher = style(tone)
        if tone.get("reasoning") in ("examples", "questions"):
            result.teacher["start"] = (
                "example" if tone["reasoning"] == "examples" else "question"
            )
    except ERRORS:
        return result
    if teacher_only or settings.mode == "learning":
        return result
    try:
        result.user, result.initiative = _user(
            client, actor, teacher_id, purpose, result
        )
    except ERRORS:
        pass
    if purpose == "direct_answer":
        try:
            packet = client.context("learning.format", tokens=1024)
            if "learning.format" not in packet["disputed"] and client.valid(
                packet["packet_id"]
            ):
                result.memory = _preference(
                    {
                        f["value"]
                        for f in packet["facts"]
                        if f["field"] == "learning.format"
                        and not f["source"].get("profile")
                        and isinstance(f["value"], str)
                    }
                )
        except ERRORS:
            pass
    return result
