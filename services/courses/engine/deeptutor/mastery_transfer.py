"""Private transfer bridge. Provider capsules never contain a conversation transcript.

The opaque reference in the portable state is not a capability. Import requires
the same owner, current transfer authorization and the exact sealed projection.
"""
import json
import os
import subprocess
import uuid
from copy import deepcopy
from pathlib import Path

from cryptography.exceptions import InvalidTag

from ...interaction.dispatch import seal, unseal
from .guard import GuardDenied
from .mastery import _NAMESPACES, MasteryRejected, _digest, _save
from .transfer_proof import submitted, verify

SCHEMA = "mastery-transfer.v1"


def _worker(adapter, folder, request):
    from .sandbox import command, installation, verified_source

    root = installation()
    source = verified_source(adapter.root)
    home = folder / "tutor"
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    script = Path(__file__).with_name("transfer_native_worker.py").resolve()
    argv = command([str(root / "venv/bin/python"), "-B", str(script)], home=home,
                   root=root, source=source, server_port=0, gateway_port=0, script=script)
    env = {"HOME": str(home), "DEEPTUTOR_HOME": str(home), "PYTHONPATH": str(source),
           "PYTHONDONTWRITEBYTECODE": "1", "PATH": "/usr/bin:/bin", "TMPDIR": str(home)}
    proc = subprocess.run(argv, input=json.dumps(request).encode(), capture_output=True,
                          env=env, cwd=home, timeout=30, check=False)
    if proc.returncode:
        reason = proc.stderr.decode(errors="replace").strip()
        if reason not in {"conflict_progress", "conflict_topic", "conflict_interaction"}:
            reason = "unavailable"
        raise RuntimeError("native_transfer_" + reason)
    try:
        return json.loads(proc.stdout)
    except (ValueError, UnicodeError) as exc:
        raise RuntimeError("native_transfer_invalid") from exc


def _projection(state):
    prompt = state.get("text_prompt")
    return {"schema": SCHEMA, "map": state["map"], "schedule": state["native_schedule"],
            "active_module_id": state["active_module_id"], "active_point_id": state["active_point_id"],
            "pending_question": state["pending_question"], "active_action": state["active_action"],
            "text_prompt": ({k: prompt[k] for k in ("action_id", "prompt")} if prompt else None),
            "attempts": state["attempts"]}


def _schedule_after_submission(actual, expected):
    """Only the next action and clock-derived due flags may change."""
    if (not isinstance(actual, dict) or not isinstance(expected, dict)
        or set(actual) != {"next", "reviews"} or set(expected) != {"next", "reviews"}
        or expected["next"] is not None or not isinstance(actual["next"], dict)
        or set(actual["next"]) != {"action", "point_id", "module_id"}
        or actual["next"].get("action") not in {"review", "probe", "teach", "practice", "assess", "complete"}):
        return False

    def stable(reviews):
        if not isinstance(reviews, list):
            raise TypeError
        result = {}
        for review in reviews:
            if (not isinstance(review, dict) or set(review) != {"id", "point_id", "due_at", "due"}
                or not isinstance(review["id"], str) or review["id"] in result
                or type(review["due"]) is not bool):
                raise ValueError
            result[review["id"]] = (review["point_id"], review["due_at"])
        return result

    try:
        return stable(actual["reviews"]) == stable(expected["reviews"])
    except (ValueError, TypeError):
        return False


def _capsule(adapter, ref):
    if not isinstance(ref, str) or len(ref) != 64 or any(c not in "0123456789abcdef" for c in ref):
        raise MasteryRejected("invalid_transfer_reference")
    return adapter.root / ".transfer-capsules" / ref


def _aad(adapter, ref):
    return "deeptutor-transfer-v1:" + _digest([adapter.guard.scope, ref])


def export_state(adapter, binding):
    if not adapter.guard:
        raise GuardDenied("transfer_not_authorized")
    adapter.guard.check(binding, "transfer_export")
    with adapter._binding(binding) as (_key, journal, data, (api, *_)):
        adapter._check(binding, "transfer_export")
        if (not data.get("path_id") or data.get("active") or data.get("keep_alive") or
            any(c.get("status") in {"sent", "unknown", "requires_review"}
                for c in data["commands"].values())):
            raise MasteryRejected("transfer_unresolved")
        if data.get("transfer_projection") and not data["commands"]:
            return deepcopy(data["transfer_projection"])
        state, _ = adapter._snapshot(binding, data, api)
        public = _projection(state)
        private = _worker(adapter, journal.parent, {"op": "export", "path": data["path_id"]})
        private["journal"] = {k: deepcopy(data[k]) for k in (
            "topic_digest", "teaching_language", "native_refs", "source_keys", "outline_expected",
            "authoring_version", "profile_target", "profile_init", "exposed_sources",
            "presentation_link", "client_refs", "portable_submissions") if k in data}
        private["namespace"] = data.get("id_namespace", binding)
        private["projection"] = public
        # Content-addressed within the owner's private scope, stable across retries.
        ref = _digest(["deeptutor-transfer-v1", adapter.guard.scope, private])
        path = _capsule(adapter, ref)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not path.exists():
            from ...http.auth import server

            server(adapter.guard.scope[0])  # require the configured product secret
            raw = seal(adapter.guard.scope[0], _aad(adapter, ref), private)
            tmp = path.with_name(ref + "." + uuid.uuid4().hex + ".tmp")
            with tmp.open("xb") as f:
                os.chmod(tmp, 0o600)
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        adapter._check(binding, "transfer_export")
        return {**public, "capsule_ref": ref}


def import_state(adapter, binding, topic, provider_state, *, command_id):
    if not adapter.guard:
        raise GuardDenied("transfer_not_authorized")
    adapter.guard.check(binding, "transfer_import")
    if (not isinstance(command_id, str) or not command_id or len(command_id) > 200
        or not isinstance(provider_state, dict) or provider_state.get("schema") != SCHEMA
        or not adapter.guard):
        raise MasteryRejected("invalid_transfer")
    ref = provider_state.get("capsule_ref")
    path = _capsule(adapter, ref)
    try:
        private = unseal(adapter.guard.scope[0], _aad(adapter, ref), path.read_bytes())
    except (OSError, InvalidTag, ValueError, KeyError) as exc:
        raise GuardDenied("transfer_capsule_unavailable") from exc
    public = {k: v for k, v in provider_state.items() if k != "capsule_ref"}
    original = private["projection"]
    delta = public.get("delta", [])
    if delta:
        try:
            if (not isinstance(delta, list) or len(delta) != 1
                or not verify(adapter.guard.scope, ref, delta[0])
                or submitted(original, delta[0]) != public):
                raise ValueError
        except (KeyError, TypeError, ValueError) as exc:
            raise MasteryRejected("transfer_delta_requires_review") from exc
    elif original != public:
        raise MasteryRejected("transfer_delta_requires_review")
    if private["journal"].get("topic_digest") != _digest(topic):
        raise MasteryRejected("transfer_topic_mismatch")
    with adapter._binding(binding) as (_key, journal, data, (api, *_)):
        adapter._check(binding, "transfer_import")
        fingerprint = _digest([command_id, provider_state, topic])
        old = data.get("transfer_import")
        if old and old != fingerprint:
            raise MasteryRejected("transfer_command_conflict")
        if old and data.get("transfer_receipt") is not None:
            # A replay returns the original import receipt. It never rewrites
            # the native path, which may have advanced since the import.
            return deepcopy(data["transfer_projection"])
        if data.get("path_id") and not old:
            raise MasteryRejected("transfer_target_not_empty")
        if not old:
            data["transfer_import"] = fingerprint
            data["transfer_path"] = uuid.uuid5(uuid.NAMESPACE_URL, fingerprint).hex
            _save(journal, data)
        native_path = data["transfer_path"]
        native = deepcopy(private)
        if delta:
            native["progress"]["pending_question"] = None
            native["interaction"] = None
        _worker(adapter, journal.parent, {"op": "import", "path": native_path, "capsule": native})
        data.update(private["journal"])
        if delta:
            data["portable_submissions"] = [*data.get("portable_submissions", []), *delta]
        data.update(path_id=native_path, id_namespace=private["namespace"])
        from .mastery import _learner_context

        data["learner_context"] = _learner_context(topic)
        data["imported_text_prompt"] = public.get("text_prompt")
        _NAMESPACES[binding] = private["namespace"]
        _save(journal, data)
        state, _ = adapter._snapshot(binding, data, api)
        actual = _projection(state)
        if delta:
            # Courses owns grading and review dates. Native scheduling may
            # change when the consumed card is removed.
            comparable = deepcopy(public)
            comparable.pop("delta", None)
            if not _schedule_after_submission(actual["schedule"], comparable["schedule"]):
                raise MasteryRejected("transfer_readback_mismatch")
            comparable["schedule"] = actual["schedule"]
            if actual != comparable:
                raise MasteryRejected("transfer_readback_mismatch")
        elif actual != public:
            raise MasteryRejected("transfer_readback_mismatch")
        adapter._check(binding, "transfer_import")
        data["transfer_receipt"] = deepcopy(public)
        data["transfer_projection"] = deepcopy(provider_state)
        _save(journal, data)
        return deepcopy(provider_state)
