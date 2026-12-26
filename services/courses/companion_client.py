"""Server-only client. Courses owns the scope and the durable logical operation."""

import hashlib
import json
import os
from functools import lru_cache
from pathlib import Path

import httpx

from services.common import course_timing
from services.common.course_units import unit_tag


@lru_cache(maxsize=1)
def _transport():
    # Pool connections only. Requests always carry their own scope and headers.
    return httpx.Client(
        trust_env=False,
        follow_redirects=False,
        limits=httpx.Limits(max_keepalive_connections=16, keepalive_expiry=20),
    )


class CompanionError(Exception):
    def __init__(self, status=503):
        self.retryable = status >= 500 or status in (408, 429)
        self.status = status
        super().__init__(f"companion unavailable ({status})")


def _id(*parts):
    return (
        "c"
        + hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()
    )


def _settings(app):
    cfg = Path(
        os.environ.get(
            "COURSES_COMPANION_CONFIG",
            Path.home() / ".local/share/persea-mv-memory/client.json",
        )
    )
    try:
        return json.loads(cfg.read_text())[app]
    except (OSError, KeyError, ValueError, TypeError):
        raise CompanionError() from None


class Companion:
    @staticmethod
    def enabled(app_id):
        try:
            return bool(_settings(app_id).get("memory"))
        except CompanionError:
            return False

    def __init__(
        self, app_id, tenant, subject, agent_id="tutor", scene=None, session="default"
    ):
        self.cfg = _settings(app_id)
        if (
            tenant != self.cfg["tenant"]
            or agent_id not in self.cfg["agents"]
            or not subject
        ):
            raise CompanionError(403)
        self.scope = {
            "user": subject,
            "persona": agent_id,
            "channel": "web",
            "audience": "private",
        }
        if scene is not None:
            self.scope["scene"] = scene
        self.key = _id(app_id, tenant, subject, agent_id, scene, session)
        self.opened = None

    def _post(self, name, path, body, key=None, timeout=15):
        headers = {"Authorization": "Bearer " + self.cfg[name + "_token"]}
        if name == "memory" and path.endswith("/course-context") and course_timing.code():
            headers[course_timing.HEADER] = course_timing.code()
        if key:
            headers["Idempotency-Key"] = key
        if name == "agent":
            headers.update(
                {
                    "X-Companion-User": self.scope["user"],
                    "X-Companion-Tenant": self.cfg["tenant"],
                }
            )
        try:
            client = _transport()
            request = client.build_request(
                "POST",
                self.cfg[name] + path,
                json=body,
                headers=headers,
                timeout=timeout,
            )
            request.headers.pop("cookie", None)
            with course_timing.span("companion_" + name):
                r = client.send(request)
            if not r.is_success:
                raise CompanionError(r.status_code)
            return r.json()
        except (httpx.HTTPError, ValueError):
            raise CompanionError() from None

    def _open(self):
        if self.opened is None:
            self._post("operator", "/bind", self.scope)
            self.opened = self._post(
                "memory",
                "/v1/sessions",
                {"select": self.scope, "client_session": self.key},
                self.key,
            )
        return self.opened

    def _call(self, path, body, key=None, timeout=15):
        sid = self._open()["session_id"]
        return self._post(
            "memory", "/v1/sessions/" + sid + "/" + path, body, key, timeout
        )

    def style(self):
        self._post("operator", "/bind", self.scope)
        card = self._post(
            "agent", "/v1/personas/" + self.scope["persona"] + "/resolve", {}
        )["card"]
        return {
            k: v
            for k, v in card["tone"].items()
            if k in ("warmth", "length")
            and v in ("warm", "neutral", "balanced", "compact", "reserved")
        }

    def context(self, query, tokens=1024, *, recheck=None):
        return self._call(
            "course-context",
            {
                "query": query,
                "tokens": tokens,
                **({"recheck": recheck} if recheck else {}),
            },
            timeout=float(os.getenv("COURSES_CONTEXT_TIMEOUT", "1.2")),
        )

    def check_reference(self):
        # Memory's opaque row ID is not a bearer token or a write reference.
        # Bind it to this exact contact and store only inside the sealed message.
        return {"id": self._open()["session_id"], "scope": self.key}

    def validate_reference(self, reference, packet_id):
        if reference.get("scope") != self.key:
            return False
        try:
            self._post(
                "memory",
                "/v1/sessions/" + reference["id"] + "/turn-inputs",
                {"packet_id": packet_id, "turn_id": "course"},
            )
            return True
        except CompanionError as error:
            if error.status != 409:
                raise
            return False

    def valid(self, packet_id):
        try:
            self._call("turn-inputs", {"packet_id": packet_id, "turn_id": "course"})
            return True
        except CompanionError:
            return False

    def write(
        self,
        source_id,
        turn_id,
        role,
        text,
        at,
        *,
        modality="text",
        confirmed="shown",
        complete=True,
        unit_id=None,
        end=True,
    ):
        if role not in ("agent", "user") or (
            role == "user" and (not complete or unit_id is not None)
        ):
            raise CompanionError(422)
        s = self._open()

        def send(who, suffix, data):
            sid = _id(self.key, source_id, suffix)
            event_id = sid
            if suffix == "message" and who == "agent":
                if not complete:
                    event_id = "fragment." + sid
                elif unit_id:
                    event_id = "unit." + unit_tag(unit_id) + "." + sid[:48]
            meta = {
                "event_id": event_id,
                "source_id": sid,
                "source_rev": 1,
                "turn_id": _id(turn_id),
                "speaker": self.scope["user" if who == "user" else "persona"],
                "role": who,
                "origin": "conversation",
                "at": at,
                "modality": modality,
            }
            return self._call(
                "events",
                {
                    "write_ref": s["write_ref"],
                    "policy_epoch": s["stamp"]["policy_epoch"],
                    "branch_rev": s["stamp"]["branch_rev"],
                    "event": {"meta": meta, "data": data},
                },
                sid,
            )

        result = send(
            role,
            "message",
            {
                "kind": "message",
                "text": text,
                "stage": "generated" if role == "agent" else "final_input",
            },
        )
        if role == "agent":
            send(
                role,
                "delivery",
                {
                    "kind": "delivery",
                    "target": result["source"],
                    "confirmed": confirmed,
                    "prefix_chars": len(text),
                },
            )
        if end:
            send("agent", "end", {"kind": "turn_end"})
        return result

    def revoke(self, source_id):
        ids = [
            _id(self.key, source_id, suffix)
            for suffix in ("message", "delivery", "end")
        ]
        return self._call(
            "event-revocations",
            {"source_ids": ids},
            _id(self.key, source_id, "revoke"),
        )
