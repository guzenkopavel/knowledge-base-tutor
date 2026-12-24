"""Single-tenant-at-a-time DeepTutor adapter. No native store access."""

import hashlib
import json
import os
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from pydantic import ValidationError
from websockets.exceptions import WebSocketException

from ...catalog import validate
from ...rules import decide_followup, evaluate
from .. import Command, Result, Snapshot
from .lease import enabled, pool
from .runtime import timing
from .wire import prepare, topic, turn

CAPS = ["text", "request.v1"]


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def ok(**data):
    return Result(state="confirmed", data=data)


def reject(reason):
    return Result(state="rejected", reason=reason)


def review(reason):
    return Result(state="requires_review", reason=reason)


def unknown():
    return Result(state="unknown", reason="receipt_pending")


def index(m):
    return {a["id"]: (l, a) for l in m["lessons"] for a in l["activities"]}


def save(file, state):
    temp = file.with_suffix(".tmp")
    with temp.open("w") as out:
        json.dump(state, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(temp, file)
    fd = os.open(file.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def check_snapshot(c, m):
    try:
        snap = Snapshot.model_validate(c.payload.get("snapshot"))
    except ValidationError:
        return reject("invalid_snapshot")
    if snap.enrollmentId != c.enrollment_id or snap.edition != m["edition"]:
        return reject("scope_mismatch")
    if snap.goals != m["goals"] or snap.criteria != m["criteria"]:
        return reject("criteria_mismatch")
    key = (snap.current or {}).get("activityId") or snap.nextActivityId
    if (key and key not in index(m)) or (
        snap.current and not snap.current.get("attemptId")
    ):
        return reject("unknown_activity")
    return ok(exact=True, differences=[])


def isolation_failed(home, text):
    return any(f.is_file() for f in (home / "data/memory").rglob("*")) or (
        bool(text)
        and len(text) >= 8
        and any(
            text in f.read_text() for f in (home / "data/user/logs").glob("*.jsonl")
        )
    )


class DeepTutorAdapter:
    def __init__(self, state_dir, idle_guard=None):
        self.idle_guard = idle_guard
        self.root = Path(state_dir) / "instances"

    def execute(self, c: Command) -> Result:
        if c.action == "describe":
            return ok(
                capabilities=CAPS,
                versions=["1"],
                types=["request.v1"],
                languages=["en"],
                exact=True,
                nativeInvalidation=False,
                nativeSearch=False,
                nativeScheduler=True,
            )
        if c.action in {
            "validateEdition",
            "validateImport",
            "restore",
            "verify",
            "bindEnrollment",
        }:
            m = c.payload.get("manifest")
            if validate(m, CAPS):
                return reject("invalid_manifest")
            if c.action == "validateEdition":
                return ok()
            if c.action in {"restore", "verify", "validateImport"}:
                result = check_snapshot(c, m)
                if c.action == "validateImport" or result.state != "confirmed":
                    return result
        folder = self.root / digest([c.scope, c.enrollment_id, c.generation])
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        entry = None
        try:
            entry = pool.take(folder, c)
            result = self._apply(folder, c, entry)
            if entry.tail:
                pool.drain(entry)
                entry = None
            elif (
                enabled()
                and c.action == "prepareTask"
                and result.state == "confirmed"
                and entry.value is not None
            ):
                if self.idle_guard:
                    entry.authorized = lambda: self.idle_guard(c)
                pool.put(entry, c)
                entry = None
            return result
        except (
            httpx.HTTPError,
            WebSocketException,
            OSError,
            TimeoutError,
            RuntimeError,
            ValueError,
        ):
            return unknown()
        finally:
            if entry is not None:
                entry.close()

    def _apply(self, folder, c, entry):
        file = folder / "journal.json"
        home = folder / "tutor"
        state = json.loads(file.read_text()) if file.exists() else {"receipts": {}}
        if c.action in {"revoke", "erase"}:
            state["revoked"] = True
            save(file, state)
            if c.action == "erase":
                if home.exists():
                    shutil.rmtree(home)
                save(file, {"revoked": True, "receipts": {}})
            return ok(erased=c.action == "erase")
        if state.get("revoked"):
            return reject("revoked")
        p = dict(c.payload)
        lookup = c.action in {"readOutcome", "reconcile"}
        action = p.pop("originalAction", None) if lookup else c.action
        step = state["receipts"].get(c.step_id)
        if lookup and not step:
            return unknown()
        body = digest([action, p, c.expected_version])
        if step:
            if (
                step["op"] != c.operation_id
                or action != step["action"]
                or ((not lookup or p) and step["digest"] != body)
            ):
                return reject("key_reused")
            if step.get("result"):
                return Result.model_validate(step["result"])
            if lookup and not p:
                return unknown()
        path = state.get("path")
        if action in {"bindEnrollment", "restore"}:
            if path:
                return reject("already_bound")
        elif not path:
            return reject("unbound")
        if action == "invalidate":
            return review("native_invalidation_unsupported")
        if action == "prepareTask":
            a = p.get("activity", {})
            idx = index(path["manifest"])
            if (
                path.get("current")
                or not p.get("attemptId")
                or p["attemptId"] in path["attempts"]
            ):
                return reject("active_attempt")
            if (
                path["activityId"] not in idx
                or a.get("id") not in idx
                or idx[a["id"]][1] != a
                or idx[path["activityId"]][0] != idx[a["id"]][0]
                or a["id"] in path["excluded"]
            ):
                return reject("unexpected_activity")
        if action in {"evaluate", "skip"}:
            if not path["current"] or path["current"] != p.get("attemptId"):
                return reject("not_current")
            if action == "evaluate" and not p.get("text", "").strip():
                return reject("empty")
        if not step:
            step = {"op": c.operation_id, "action": action, "digest": body}
            state["receipts"][c.step_id] = step
            save(file, state)

        def persist():
            save(file, state)

        manifest = path["manifest"] if path else p["manifest"]
        api, port, server, _audit = entry.open(manifest, digest, c.operation_id)
        native = Native(api, port, server, step, persist, c.timeout_s)
        if path is None:
            path = native.bind(p)
            if not path:
                return review("topic_mismatch")
            current = p.get("snapshot", {}).get("current")
            if current:
                r = native.question(
                    path,
                    current["attemptId"],
                    index(path["manifest"])[current["activityId"]][1],
                )
                if r.state != "confirmed":
                    return r
            result = ok(
                bindingId=digest(path["id"]),
                activityId=path["activityId"],
                exact=True,
                differences=[],
            )
        elif action == "prepareTask":
            result = native.question(path, p["attemptId"], p["activity"])
        elif action in {"evaluate", "skip"}:
            result = native.grade(path, p, action)
            if native.tail is not None:

                def finish_turn():
                    try:
                        native.finish_tail()
                    finally:
                        if native.step.get("unsafe") or isolation_failed(
                            home, p.get("text")
                        ):
                            state["revoked"] = True
                        persist()

                entry.tail = finish_turn
        elif action in {"exportState", "readPath", "verify"}:
            if action == "verify" and (
                path.get("snapshot") != digest(p["snapshot"])
                or p["manifest"] != path["manifest"]
            ):
                return reject("import_mismatch")
            if not native.matches(path):
                return review("path_changed")
            result = ok(
                activityId=path["activityId"],
                attemptId=path["current"],
                dueAt=path["due"],
                exact=True,
                differences=[],
            )
        else:
            return reject("unknown_action")
        if isolation_failed(home, p.get("text")):
            state["revoked"] = True
            persist()
            return review("isolation_failed")
        if result.state == "confirmed":
            result = result.model_copy(update={"revision": str(path["revision"])})
            step["result"] = result.model_dump()
            state["path"] = path
            persist()
        return result


class Native:
    def __init__(self, api, port, server, step, persist, timeout):
        self.api, self.port, self.server = api, port, server
        self.step, self.persist = step, persist
        self.deadline = time.monotonic() + timeout
        self.tail = None

    def get(self, path):
        start = time.monotonic()
        result = self.api.get(path).raise_for_status().json()
        timing(path.split("/")[0], start, self.step["op"])
        return result

    def bind(self, p):
        m = p["manifest"]
        spec = topic(m)
        rows = self.get("topics")["topics"]
        if not self.step.get("posted"):
            if rows:
                return None
            self.step["posted"] = True
            self.persist()
            self.api.post("topics", json=spec).raise_for_status()
            rows = self.get("topics")["topics"]
        if len(rows) != 1 or rows[0]["name"] != spec["name"]:
            return None
        row = rows[0]
        mapping = {}
        for l, module, expected in zip(
            m["lessons"], row["map"]["modules"], spec["modules"], strict=True
        ):
            (point,) = module["knowledge_points"]
            if (
                module["name"] != l["title"]
                or point["name"] != expected["knowledge_points"][0]["name"]
            ):
                return None
            mapping[l["id"]] = {
                "id": module["id"],
                "kp": point["id"],
                "goals": l["activities"][0]["goals"],
            }
        snapshot = p.get("snapshot", {})
        activity = snapshot.get(
            "nextActivityId", m["lessons"][0]["activities"][0]["id"]
        )
        if snapshot.get("stage") == "completed":
            activity = None
        old = {
            x["attemptId"]: x["activityId"]
            for x in snapshot.get("attempts", [])
            if x.get("activityId")
        }
        excluded = [
            old[x["attemptId"]]
            for x in snapshot.get("assistance", [])
            if x.get("attemptId") in old and x.get("kind") in ("example", "hint")
        ]
        return {
            "id": row["path_id"],
            "revision": row["path_revision"],
            "mapping": mapping,
            "manifest": m,
            "activityId": activity,
            "excluded": excluded,
            "snapshot": digest(snapshot),
            "due": snapshot.get("due", {}),
            "current": None,
            "attempts": {},
        }

    def matches(self, path):
        row = self.get("topics/" + path["id"])
        if row["path_revision"] != path["revision"]:
            return False
        if path["current"]:
            qid = path["attempts"][path["current"]]["qid"]
            pending = self.get("progress/" + path["id"]).get("pending_question") or {}
            return pending.get("question_id") == qid
        return True

    def check_tool(self, event):
        # DeepTutor may emit the native quiz marker after mastery_grade.
        # The gateway still disallows model tool requests during grading.
        if event["type"] == "tool_call" and event.get("content") != "mastery_quiz":
            self.step["unsafe"] = True

    def finish_tail(self):
        stream, start = self.tail
        try:
            for e in stream:
                self.check_tool(e)
                if e["type"] == "done":
                    self.step["done"] = True
                    self.step["seq"] = e.get("seq", 0)
        except (WebSocketException, TimeoutError, OSError):
            # The native receipt was already validated through progress.
            # Never resubmit this answer on loss of the commentary stream.
            self.step["commentary_lost"] = True
        finally:
            stream.close()
            timing("ws", start, self.step["op"])

    def submit(self, path, **request):
        step = self.step
        original = {
            "type": "start_turn",
            "capability": "mastery_path",
            "workspace_mode": "mastery_path",
            "mastery_path_id": path["id"],
            "mastery_session_mode": "study",
            "language": "en",
            "memory_references": [],
            "tools": [],
            "client_submission_id": digest([step["op"], step["digest"]])[:32],
            **request,
        }
        for _ in range(2):
            if step.get("done"):
                return
            if step.get("sent"):
                if not step.get("turn"):
                    return
                req = {
                    "type": "subscribe_turn",
                    "turn_id": step["turn"],
                    "after_seq": step.get("seq", 0),
                }
            else:
                step["sent"] = True
                self.persist()
                req = original
            try:
                start = time.monotonic()
                stream = turn(
                    self.port, req, timeout=max(1, self.deadline - time.monotonic())
                )
                for e in stream:
                    if e.get("turn_id"):
                        step["turn"] = e["turn_id"]
                    if e.get("session_id"):
                        step["session"] = e["session_id"]
                    meta = e.get("metadata", {}).get("tool_metadata", {})
                    self.check_tool(e)
                    if "mastery_quiz" in meta:
                        quiz = meta["mastery_quiz"]
                        step["quiz"] = {
                            k: quiz.get(k)
                            for k in (
                                "knowledge_point_id",
                                "question_id",
                                "pending_question",
                            )
                        }
                    if e["type"] == "done":
                        step["done"] = True
                    if e["type"] in {"session", "tool_result", "done"}:
                        step["seq"] = e.get("seq", 0)
                        self.persist()
                    if e["type"] == "tool_result" and "mastery_grade" in meta:
                        timing("grade_event", start, step["op"])
                        if (
                            os.getenv("COURSES_EARLY_PROOF") == "1"
                            and enabled()
                            and "mastery_answer" in request
                            and not self.server.allow_quiz
                            and not step.get("unsafe")
                            and step.get("turn")
                            and not step.get("done")
                        ):
                            # Only a wake-up. grade() still requires a matching HTTP
                            # receipt, revision, exact answer and independence.
                            self.tail = (stream, start)
                            return
                timing("ws", start, step["op"])
                return
            except (WebSocketException, TimeoutError, OSError):
                if time.monotonic() >= self.deadline:
                    return

    def question(self, path, aid, a):
        lesson, _ = index(path["manifest"])[a["id"]]
        kp = path["mapping"][lesson["id"]]["kp"]
        prompt = a["prompt"] + " " + a["cue"]
        self.server.required = {
            "knowledge_point_id": kp,
            "question_type": "open",
            "question": prompt,
        }
        self.server.allow_quiz = True
        self.submit(path, content=prepare(kp, a))
        row = self.get("topics/" + path["id"])
        pending = self.get("progress/" + path["id"]).get("pending_question") or {}
        quiz = self.step.get("quiz")
        if not quiz or not self.step.get("session"):
            return unknown()
        if (
            self.step.get("unsafe")
            or quiz["knowledge_point_id"] != kp
            or quiz["pending_question"]["prompt"] != prompt
            or pending.get("question_id") != quiz["question_id"]
        ):
            return review("card_mismatch")
        path["attempts"][aid] = {
            "session": self.step["session"],
            "qid": quiz["question_id"],
            "kp": kp,
            "activityId": a["id"],
        }
        path.update(revision=row["path_revision"], current=aid, activityId=a["id"])
        return ok(
            card={"prompt": a["prompt"], "cue": a["cue"]},
            questionId=digest(quiz["question_id"]),
        )

    def grade(self, path, p, action):
        mapping = path["attempts"][p["attemptId"]]
        qid = mapping["qid"]
        if not self.step.get("sent") and not self.matches(path):
            return review("path_changed")
        text = p.get("text") or "Skip this question."
        body = (
            {"mastery_answer": {"question_id": qid, "text": text}}
            if action == "evaluate"
            else {"mastery_skip": {"question_id": qid}}
        )
        self.submit(path, session_id=mapping["session"], content=text, **body)
        row = self.get("topics/" + path["id"])
        progress = "progress/" + path["id"]
        attempts = [
            x for x in self.get(progress)["quiz_attempts"] if x["question_id"] == qid
        ]
        if self.step.get("unsafe"):
            return review("unexpected_tool")
        m = path["manifest"]
        lesson, a = index(m)[mapping["activityId"]]
        assisted = bool(p.get("assisted")) or a["id"] in path["excluded"]
        if action == "evaluate":
            if self.tail is not None and (
                not attempts or row["path_revision"] == path["revision"]
            ):
                self.finish_tail()
                self.tail = None
                row = self.get("topics/" + path["id"])
                attempts = [
                    x
                    for x in self.get(progress)["quiz_attempts"]
                    if x["question_id"] == qid
                ]
            if not attempts or row["path_revision"] == path["revision"]:
                return unknown()
            (record,) = attempts
            if (
                record["knowledge_point_id"] != mapping["kp"]
                or record["user_answer"].strip() != text.strip()
                or record["voided"]
            ):
                return review("attempt_mismatch")
            outcome = evaluate(a, text, assisted, m["criteria"])
            native = {
                "correct": record["is_correct"],
                "independent": record["independent"],
                "assistanceUsed": record["assistance_used"],
                "review": False,
            }
            native["mismatch"] = record["independent"] == assisted or record[
                "is_correct"
            ] != all(v == "met" for v in outcome["criteria"].values())
            if not assisted and (
                record["assistance_used"] or not record["independent"]
            ):
                return review("unexpected_assistance")
        else:
            events = self.get(progress + "/events")["events"]
            if attempts or not any(
                ev["event_type"] == "interaction.abandoned"
                and ev["payload"].get("interaction_id") == qid
                for ev in events
            ):
                return unknown()
            outcome = {"credit": [], "criteria": {}, "reason": "Пропуск без оценки."}
            native = {"review": False, "mismatch": False}
        if assisted and a["id"] not in path["excluded"]:
            path["excluded"].append(a["id"])
        activity, due = decide_followup(
            m,
            lesson,
            a,
            path["excluded"],
            outcome["credit"],
            datetime.now(UTC),
            p.get("completedLessons", ()),
        )
        path.update(revision=row["path_revision"], current=None, activityId=activity)
        path["due"].update(due)
        return ok(
            **outcome,
            native=native,
            receipt=digest([qid, row["path_revision"]]),
            dueAt=due,
            activityId=activity,
        )


def make_engine(state_dir: Path, *, idle_guard=None) -> DeepTutorAdapter:
    return DeepTutorAdapter(state_dir, idle_guard)
