"""Offline LearningEngine v1. Each binding owns an independent SQLite journal."""

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import ValidationError

from ...catalog import validate
from ...rules import after_review, decide_followup, evaluate
from .. import Command, Result, Snapshot

CAPABILITIES = ["text", "request.v1"]


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _ok(**data):
    return Result(state="confirmed", data=data)


def _reject(reason):
    return Result(state="rejected", reason=reason)


def _index(manifest):
    return {
        a["id"]: (lesson, a)
        for lesson in manifest["lessons"]
        for a in lesson["activities"]
    }


def _new_path(manifest):
    return {
        "key": uuid4().hex,
        "revision": 0,
        "manifest": manifest,
        "activityId": manifest["lessons"][0]["activities"][0]["id"],
        "current": None,
        "due": {},
        "attempts": {},
        "excluded": [],
        "revoked": False,
    }


class ReferenceAdapter:
    def __init__(self, state_dir: Path, *, exact=True):
        self.folder = Path(state_dir) / "reference"
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.exact = exact

    def execute(self, command: Command) -> Result:
        if command.action == "describe":
            return _ok(
                capabilities=CAPABILITIES,
                exact=self.exact,
                versions=["1"],
                languages=["en"],
                types=["request.v1"],
            )
        if command.action in (
            "validateEdition",
            "validateImport",
            "bindEnrollment",
            "restore",
            "verify",
        ):
            manifest = command.payload.get("manifest")
            errors = validate(manifest, CAPABILITIES)
            if errors:
                return Result(
                    state="rejected", reason="invalid_manifest", data={"errors": errors}
                )
            if command.action == "validateEdition":
                return _ok()
            if command.action in ("validateImport", "restore", "verify"):
                check = self._check(command, manifest)
                if check.state != "confirmed" or command.action == "validateImport":
                    return check
        binding = _digest([command.scope, command.enrollment_id, command.generation])
        with (
            closing(
                sqlite3.connect(
                    self.folder / (binding + ".sqlite"),
                    timeout=min(command.timeout_s, 30),
                )
            ) as db,
            db,
        ):
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS route(id INTEGER PRIMARY KEY, body TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS receipt(step TEXT PRIMARY KEY, operation TEXT, action TEXT, digest TEXT, body TEXT)"
            )
            row = db.execute("SELECT body FROM route WHERE id=1").fetchone()
            path = json.loads(row[0]) if row else {}
            return self._apply(db, path, command)

    def _check(self, c, manifest):
        try:
            snap = Snapshot.model_validate(c.payload.get("snapshot"))
        except ValidationError:
            return _reject("invalid_snapshot")
        if snap.enrollmentId != c.enrollment_id or snap.edition != manifest["edition"]:
            return _reject("scope_mismatch")
        if snap.criteria != manifest["criteria"] or snap.goals != manifest["goals"]:
            return _reject("criteria_mismatch")
        current = snap.current
        activity = (current or {}).get("activityId") or c.payload["snapshot"].get(
            "nextActivityId"
        )
        if (activity and activity not in _index(manifest)) or (
            current and not current.get("attemptId")
        ):
            return _reject("unknown_activity")
        exact = self.exact or not current
        return _ok(exact=exact, differences=[] if exact else ["replace_current"])

    def _apply(self, db, path, c):
        action, p = c.action, c.payload
        if path.get("revoked") and action not in ("erase", "revoke"):
            return _reject("revoked")
        if action in ("exportState", "readPath"):
            if not path:
                return _reject("unbound")
            return Result(
                state="confirmed",
                revision=str(path["revision"]),
                data={
                    "activityId": path["activityId"],
                    "dueAt": path["due"],
                    "attemptId": path["current"],
                },
            )
        if action == "verify":
            if (
                not path
                or path.get("snapshot") != _digest(p["snapshot"])
                or path.get("manifest") != p["manifest"]
            ):
                return _reject("import_mismatch")
            return _ok(exact=self.exact or not p["snapshot"]["current"], differences=[])
        receipt = db.execute(
            "SELECT operation,action,digest,body FROM receipt WHERE step=?",
            (c.step_id,),
        ).fetchone()
        if action in ("readOutcome", "reconcile"):
            if (
                not receipt
                or receipt[0] != c.operation_id
                or receipt[1] != p.get("originalAction")
            ):
                return Result(state="unknown", reason="no_receipt")
            return Result.model_validate_json(receipt[3])
        digest = _digest([action, p, c.expected_version])
        if receipt:
            if receipt[0] != c.operation_id or receipt[2] != digest:
                return _reject("key_reused")
            return Result.model_validate_json(receipt[3])
        if action in ("revoke", "erase"):
            if action == "erase":
                db.execute("DELETE FROM receipt")
                path.clear()
            path["revoked"] = True
            result = _ok(erased=action == "erase")
        elif action in ("bindEnrollment", "restore"):
            if path:
                return _reject("already_bound")
            path.update(_new_path(p["manifest"]))
            if action == "restore":
                self._restore(path, p["snapshot"])
            result = _ok(
                bindingId=path["key"],
                activityId=path["activityId"],
                exact=self.exact or not p.get("snapshot", {}).get("current"),
                differences=[],
            )
        elif not path:
            return _reject("unbound")
        elif action == "prepareTask":
            result = self._prepare(path, p)
        elif action in ("evaluate", "skip"):
            result = self._grade(path, p, action)
        elif action == "invalidate":
            result = self._invalidate(path, p)
        else:
            return _reject("unknown_action")
        if result.state == "confirmed":
            path["revision"] = path.get("revision", 0) + 1
            db.execute("INSERT OR REPLACE INTO route VALUES (1,?)", (json.dumps(path),))
            result = result.model_copy(update={"revision": str(path["revision"])})
        db.execute(
            "INSERT INTO receipt VALUES (?,?,?,?,?)",
            (c.step_id, c.operation_id, action, digest, result.model_dump_json()),
        )
        return result

    def _restore(self, path, snapshot):
        path.update(snapshot=_digest(snapshot), due=snapshot["due"])
        for item in snapshot["attempts"]:
            if item.get("attemptId") and item.get("activityId"):
                path["attempts"][item["attemptId"]] = {
                    "key": uuid4().hex,
                    "activityId": item["activityId"],
                    "status": item.get("status", "imported"),
                    "due": item.get("due", {}),
                }
        if snapshot["stage"] == "completed":
            path["activityId"] = None
        elif "nextActivityId" in snapshot:
            path["activityId"] = snapshot["nextActivityId"]
        current = snapshot["current"]
        if current:
            path["activityId"] = current["activityId"]
            if self.exact:
                path["current"] = current["attemptId"]
                path["attempts"][path["current"]] = {
                    "key": uuid4().hex,
                    "activityId": path["activityId"],
                    "status": "open",
                }
        for entry in snapshot["assistance"]:
            attempt = path["attempts"].get(entry.get("attemptId"))
            if attempt and entry.get("kind") in ("hint", "example"):
                path["excluded"].append(attempt["activityId"])

    @staticmethod
    def _prepare(path, p):
        aid = p.get("attemptId")
        activity = p.get("activity", {})
        idx = _index(path["manifest"])
        if path["current"] or not aid or aid in path["attempts"]:
            return _reject("active_attempt")
        if not path["activityId"] or activity.get("id") not in idx:
            return _reject("unexpected_activity")
        lesson, task = idx[activity["id"]]
        if (
            task != activity
            or idx[path["activityId"]][0] != lesson
            or task["id"] in path["excluded"]
        ):
            return _reject("unexpected_activity")
        path.update(current=aid, activityId=task["id"])
        native = uuid4().hex
        path["attempts"][aid] = {
            "key": native,
            "status": "open",
            "activityId": task["id"],
        }
        return _ok(
            card={"prompt": task["prompt"], "cue": task["cue"]}, questionId=native
        )

    @staticmethod
    def _grade(path, p, action):
        aid = p.get("attemptId")
        if not aid or path["current"] != aid:
            return _reject("not_current")
        attempt = path["attempts"][aid]
        manifest = path["manifest"]
        lesson, task = _index(manifest)[attempt["activityId"]]
        assisted = p.get("assisted", False) or task["id"] in path["excluded"]
        if action == "evaluate":
            if not isinstance(p.get("text"), str) or not p["text"].strip():
                return _reject("empty")
            outcome = evaluate(task, p["text"], assisted, manifest["criteria"])
        else:
            outcome = {"criteria": {}, "credit": [], "reason": "Пропуск без оценки."}
        if assisted and task["id"] not in path["excluded"]:
            path["excluded"].append(task["id"])
        activity, due = decide_followup(
            manifest,
            lesson,
            task,
            path["excluded"],
            outcome["credit"],
            datetime.now(UTC),
        )
        path.update(activityId=activity, current=None)
        path["due"].update(due)
        receipt = uuid4().hex
        attempt.update(status=action, receipt=receipt, due=due)
        return _ok(**outcome, receipt=receipt, dueAt=due, activityId=path["activityId"])

    @staticmethod
    def _invalidate(path, p):
        attempt = path["attempts"].get(p.get("attemptId"))
        if (
            not attempt
            or not p.get("reason")
            or attempt["status"] in ("open", "invalidated")
        ):
            return _reject("invalid_review")
        attempt["status"] = "invalidated"
        lesson, _ = _index(path["manifest"])[attempt["activityId"]]
        path.update(current=None, activityId=after_review(lesson, path["excluded"]))
        path["due"] = {}
        for previous in path["attempts"].values():
            if previous["status"] != "invalidated":
                path["due"].update(previous.get("due", {}))
        return _ok(receipt=uuid4().hex, activityId=path["activityId"])


def make_engine(state_dir: Path) -> ReferenceAdapter:
    return ReferenceAdapter(state_dir)
