"""Independent, deterministic continuation of a transferred Mastery projection.

The provider never reads a native capsule. A submitted card is an event for the
Courses review queue, not an assessment. Only a server-verified link permits it.
"""
import fcntl
import json
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

from ..engine.deeptutor.guard import GuardDenied
from ..engine.deeptutor.mastery import MasteryRejected, _digest, _id, _save
from ..engine.deeptutor.transfer_proof import signature, submitted
from .assistance import goal_for

SCHEMA = "mastery-transfer.v1"


class PortableProvider:
    def __init__(self, root, *, guard, manifest, links=None):
        self.root = Path(root).resolve() / ".portable"
        self.guard, self.manifest, self.links = guard, manifest, links or {}

    @contextmanager
    def _open(self, binding, stage):
        if self.guard is None:
            raise GuardDenied("transfer_not_authorized")
        self.guard.check(binding, stage)
        folder = self.root / _digest(binding)
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (folder / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            path = folder / "state.json"
            saved = json.loads(path.read_text()) if path.exists() else None
            if saved and saved["guard"] != self.guard.identity():
                raise GuardDenied("lesson_generation_changed")
            yield path, saved

    def _validate(self, value):
        required = {"schema", "map", "schedule", "active_module_id", "active_point_id",
                    "pending_question", "active_action", "text_prompt", "attempts", "capsule_ref"}
        if (not isinstance(value, dict) or not required <= value.keys()
            or set(value) - required - {"delta"} or value["schema"] != SCHEMA
            or value["active_action"] is not None):
            raise MasteryRejected("invalid_portable_state")
        from .mastery import valid_map

        if not valid_map({"objectives": [
            {"id": k, "prerequisite_ids": g.get("prerequisites", []),
             "source_refs": [], "required_visual_tasks": []}
            for k, g in self.manifest["goals"].items()]}, value):
            # Course objectives may carry additional reviewed sources and visuals.
            # Exact objective validation is performed against the binding topic.
            refs = [m.get("client_ref") for m in value.get("map", [])]
            if len(refs) != len(set(refs)) or set(refs) != set(self.manifest["goals"]):
                raise MasteryRejected("portable_goal_mismatch")
        points = {p["id"] for m in value["map"] for p in m["knowledge_points"]}
        modules = {m["id"] for m in value["map"]}
        if (value["active_point_id"] not in points | {None}
            or value["active_module_id"] not in modules | {None}
            or any(not set(p.get("prerequisite_ids", [])) <= points
                   for m in value["map"] for p in m["knowledge_points"])):
            raise MasteryRejected("portable_reference_mismatch")
        return deepcopy(value)

    def import_state(self, binding, topic, provider_state, *, command_id):
        from .mastery import valid_map

        state = self._validate(provider_state)
        if not valid_map(topic, state) or not isinstance(command_id, str) or not command_id:
            raise MasteryRejected("portable_topic_mismatch")
        fingerprint = _digest([command_id, topic, state])
        with self._open(binding, "transfer_import") as (path, saved):
            if saved:
                if saved["import"] != fingerprint:
                    raise MasteryRejected("portable_import_conflict")
                return deepcopy(saved["initial"])
            self.guard.check(binding, "transfer_import")
            _save(path, {"guard": self.guard.identity(), "import": fingerprint, "initial": state, "state": state,
                         "commands": {}, "revision": 1})
            return deepcopy(state)

    def export_state(self, binding):
        with self._open(binding, "transfer_export") as (_, saved):
            if not saved:
                raise MasteryRejected("portable_binding_missing")
            self.guard.check(binding, "transfer_export")
            return self._validate(saved["state"])

    def read(self, binding):
        with self._open(binding, "path_read") as (_, saved):
            if not saved:
                return {"status": "unknown"}
            return self._result(saved["state"], saved["revision"], [])

    def read_schedule(self, binding):
        with self._open(binding, "path_read") as (_, saved):
            return deepcopy(saved["state"].get("schedule")) if saved else None

    @staticmethod
    def _result(state, revision, events):
        result = {k: deepcopy(v) for k, v in state.items() if k not in {"schema", "capsule_ref", "delta"}}
        result.update(path_revision=revision, native_schedule=result.pop("schedule"))
        return {"status": "ready", "state": result, "events": events,
                "action_id": None}

    def recover(self, binding, *, command_id=None):
        with self._open(binding, "path_read") as (_, saved):
            if not saved:
                return {"status": "unknown"}
            if command_id is None:
                return self._result(saved["state"], saved["revision"], [])
            receipt = saved["commands"].get(command_id)
            return deepcopy(receipt["result"]) if receipt else {"status": "unknown"}

    def _question_link(self, state, qid):
        """Validate the complete issued rubric against its pinned course step."""
        from .lesson_assessment import assessment_plan, review_step
        from .tool_sources import ASSESSMENT_PLANS

        link = self.links.get(qid) if isinstance(qid, str) else None
        pending = state.get("pending_question") or {}
        if (not isinstance(link, dict) or not pending or not isinstance(qid, str) or not qid
            or pending.get("question_id") != qid or link.get("native_question_id") != qid):
            return None
        try:
            goal = goal_for(self.manifest, state)
            placement = self.manifest["placements"][link["placement_id"]]
            sid, step = review_step(self.manifest, link["placement_id"])
            criteria = sorted(step["criteria"]) if step else []
            revisions = {k: self.manifest["criteria"][k]["criterion"]["revision"] for k in criteria}
            plan = ASSESSMENT_PLANS.get(placement["resource"]["objectId"])
            if (not goal or link["goal_id"] != goal or link["point_id"] != state["active_point_id"]
                or link["review_step"] != sid or not step or not criteria
                or link["variant_id"] != step["variant"]["id"]
                or link["variant_revision"] != step["variant"]["revision"]
                or link["criteria"] != criteria or link["criterion_revisions"] != revisions
                or not plan or not any(assessment_plan(placement, goal, c, plan[1]) for c in criteria)):
                return None
        except (KeyError, TypeError, ValueError):
            return None
        return link

    def turn(self, binding, *, command_id, content, mastery_answer=None, **kwargs):
        if not isinstance(command_id, str) or not command_id or len(command_id) > 200:
            raise MasteryRejected("invalid_command")
        fingerprint = _digest([content, mastery_answer, kwargs])
        with self._open(binding, "turn") as (path, saved):
            if not saved:
                raise MasteryRejected("portable_binding_missing")
            old = saved["commands"].get(command_id)
            if old:
                if old["digest"] != fingerprint:
                    raise MasteryRejected("command_conflict")
                return deepcopy(old["result"])
            state = deepcopy(saved["state"])
            if mastery_answer is not None:
                qid = mastery_answer.get("question_id")
                link = self._question_link(state, qid)
                if not link:
                    raise MasteryRejected("portable_question_unlinked")
                # The Courses worker stores and evaluates the actual work.
                # This receipt confirms submission only, never correctness.
                receipt = {"command_id": command_id,
                    "question_id": link["native_question_id"], "point_id": link["point_id"], "goal_id": link["goal_id"],
                    "criteria": list(link["criteria"])}
                signed = {"receipt": receipt, "signature": signature(
                    self.guard.scope, state["capsule_ref"], receipt)}
                try:
                    state = submitted(state, signed)
                except ValueError as exc:
                    raise MasteryRejected("portable_question_unlinked") from exc
                text = "Ответ сохранён. Результат проверки появится в разборе."
            else:
                # A generic continuation cannot establish a new task or evidence.
                # Preserve the transferred state until a supported action is supplied.
                raise MasteryRejected("portable_action_unlinked")
            self.guard.check(binding, "delivery")
            revision = saved["revision"] + 1
            event = {"event_id": _id(binding, "portable_event", command_id), "cursor": revision,
                     "type": "content", "data": {"text": text,
                     "turn_id": _id(binding, "portable_turn", command_id)}}
            result = self._result(state, revision, [event])
            saved["state"], saved["revision"] = state, revision
            saved["commands"][command_id] = {"digest": fingerprint, "result": result}
            _save(path, saved)
            return deepcopy(result)
