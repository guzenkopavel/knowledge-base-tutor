"""Private native revision transport. Public consent and editing are not exposed here."""
import json
import subprocess
import time
from pathlib import Path

from . import sandbox
from .guard import GuardDenied
from .mastery import _digest, _http, _id, _save


def _invoke(folder, request, worker="mastery_revision_worker.py"):
    root = sandbox.installation()
    home = folder / "tutor"
    source = sandbox.verified_source(folder.parent)
    env = {"HOME": str(home), "DEEPTUTOR_HOME": str(home), "PYTHONPATH": str(source),
           "PYTHONDONTWRITEBYTECODE": "1", "PATH": "/opt/homebrew/bin:/usr/bin:/bin"}
    script = Path(__file__).with_name(worker)
    argv = sandbox.command([str(root / "venv/bin/python"), "-B", str(script)],
                           home=home, root=root, source=source, server_port=None,
                           gateway_port=None, script=script)
    result = subprocess.run(
        argv,
        input=json.dumps(request, ensure_ascii=False), capture_output=True, text=True,
        cwd=home, env=env, timeout=40, check=True,
    )
    return json.loads(result.stdout)


def _require_revision(adapter):
    if (adapter.guard is None or adapter.guard.purpose != "authoring"
        or "mastery_revise" not in adapter.guard.tools):
        raise GuardDenied("revision_not_authorized")


def _authorize(adapter, binding):
    _require_revision(adapter)
    adapter._check(binding, "revision")


def _public(binding, data, value, modules=()):
    identities = {data["path_id"]: _id(binding, "path", data["path_id"])}
    for module in modules:
        identities[module["id"]] = _id(binding, "module", module["id"])
        for point in module.get("knowledge_points", []):
            identities[point["id"]] = _id(binding, "point", point["id"])
    identities.update(data.get("source_keys", {}))

    def convert(item):
        if isinstance(item, str):
            return identities.get(item, item)
        if isinstance(item, list):
            return [convert(x) for x in item]
        if isinstance(item, dict):
            return {identities.get(k, k): convert(v) for k, v in item.items()}
        return item
    return convert(value)


def _graph_valid(modules):
    positions = {}
    for i, module in enumerate(modules):
        for j, point in enumerate(module.get("knowledge_points", [])):
            if point["id"] in positions:
                return False
            positions[point["id"]] = (i, j)
    return all(dep in positions and positions[dep] < positions[point["id"]]
               for module in modules for point in module.get("knowledge_points", [])
               for dep in point.get("prerequisite_ids", []))


def _replacements(before, after, edits):
    """Verify native rewrite correspondence, including retained IDs and relations."""
    old_modules = {m["id"]: m for m in before}
    new_modules = {m["id"]: m for m in after}
    if old_modules.keys() != new_modules.keys():
        raise ValueError("revision_module_mismatch")
    specs = {e["module_id"]: e for e in edits}
    replacements = {}
    old_ids = {p["id"] for m in before for p in m["knowledge_points"]}
    for mid, module in old_modules.items():
        spec = specs.get(mid, {})
        rewrite = {r["knowledge_point_id"]: r for r in spec.get("rewrite", [])}
        removed = set(spec.get("remove", []))
        original = [p for p in module["knowledge_points"] if p["id"] not in removed]
        proposed = new_modules[mid]["knowledge_points"]
        additions = spec.get("add", [])
        if len(proposed) != len(original) + len(additions):
            raise ValueError("revision_point_mismatch")
        for old, new in zip(original, proposed):
            change = rewrite.get(old["id"])
            if change:
                if (new["id"] in old_ids or new["name"] != change["name"]
                    or new.get("type") != change.get("type", old.get("type"))):
                    raise ValueError("revision_point_mismatch")
                replacements[old["id"]] = new["id"]
            elif old["id"] != new["id"] or old["name"] != new["name"]:
                raise ValueError("revision_point_mismatch")
        for new, addition in zip(proposed[len(original):], additions):
            if new["id"] in old_ids or new["name"] != addition["name"] or new.get("type") != addition.get("type", "concept"):
                raise ValueError("revision_point_mismatch")
    for mid, module in old_modules.items():
        removed = set(specs.get(mid, {}).get("remove", []))
        original = [p for p in module["knowledge_points"] if p["id"] not in removed]
        for old, new in zip(original, new_modules[mid]["knowledge_points"]):
            changes = {r["knowledge_point_id"]: r for r in specs.get(mid, {}).get("rewrite", [])}
            change = changes.get(old["id"], {})
            expected = [replacements.get(p, p) for p in change.get("prerequisite_ids", old.get("prerequisite_ids", []))]
            if (new.get("prerequisite_ids", []) != expected
                or new.get("topic_source_ids", []) != change.get("topic_source_ids", old.get("topic_source_ids", []))
                or new.get("required_visual_tasks", []) != change.get("required_visual_tasks", old.get("required_visual_tasks", []))):
                raise ValueError("revision_relation_mismatch")
        additions = specs.get(mid, {}).get("add", [])
        for new, addition in zip(new_modules[mid]["knowledge_points"][len(original):], additions):
            if (new.get("prerequisite_ids", []) != [replacements.get(p, p) for p in addition.get("prerequisite_ids", [])]
                or new.get("topic_source_ids", []) != addition.get("topic_source_ids", [])
                or new.get("required_visual_tasks", []) != addition.get("required_visual_tasks", [])):
                raise ValueError("revision_relation_mismatch")
    return replacements


def _receipt(binding, data, record, event):
    payload = event.get("payload") or {}
    if record["action"] == "preview":
        native_id = event["id"]
        record["native_preview_id"] = native_id
        modules = payload.get("modules", [])
        if not modules or not _graph_valid(modules):
            record["status"] = "rejected"
            return {"status": "rejected", "receipt": None}
        try:
            replacements = _replacements(record["base_modules"], modules, record.get("edits", []))
        except (KeyError, TypeError, ValueError):
            record["status"] = "rejected"
            return {"status": "rejected", "receipt": None}
        record["replacements"] = replacements
        record["proposed_modules"] = modules
        changes = [c for c in payload.get("changes", []) if c.get("path", "").startswith("/modules")]
        public_modules = record["base_modules"] + modules
        receipt = {"preview_id": _id(binding, "preview", native_id),
                   "base_revision": record["base_revision"],
                   "changes_digest": _digest([payload.get("changes"), payload.get("effects"),
                                               payload.get("before_digest"), payload.get("after_digest")]),
                   "changes": _public(binding, data, changes, public_modules),
                   "effects": _public(binding, data, payload.get("effects", {}), public_modules),
                   "before_module_order": _public(binding, data, payload.get("before_module_order", []), public_modules),
                   "proposed_module_order": _public(binding, data, payload.get("proposed_module_order", []), public_modules),
                   "point_replacements": {_id(binding, "point", old): _id(binding, "point", new)
                                          for old, new in replacements.items()},
                   "expires_at": min(record["created_at"], event.get("created_at") or record["created_at"]) + 3600}
    else:
        receipt = {"preview_id": _id(binding, "preview", payload["preview_id"]),
                   "applied_revision": event["revision"]}
    record["receipt"] = receipt
    record["status"] = "confirmed"
    return {"status": "confirmed", "receipt": receipt}


def _reconcile(adapter, binding, journal, data, api, record):
    if record.get("status") == "confirmed":
        return _verified_result(adapter, binding, journal, data, api, record)
    if record.get("status") == "rejected":
        return {"status": "rejected", "receipt": None}
    events = _http(api, "progress/" + data["path_id"] + "/events",
                   params={"after_revision": max(0, record["base_revision"] - 1)})["events"]
    matches = []
    for event in events:
        if event.get("session_id") != record["session_id"]:
            continue
        payload = event.get("payload") or {}
        if record["action"] == "preview":
            if (event["event_type"] == "path.modules_previewed"
                and event["revision"] == record["base_revision"]
                and payload.get("request_id") == record["request_id"]):
                matches.append(event)
        elif (event["event_type"] == "path.modules_revision_committed"
              and payload.get("preview_id") == record["native_preview_id"]
              and event.get("turn_id") == record["request_id"]
              and event["revision"] == record["base_revision"] + 1):
            matches.append(event)
    if len(matches) == 1:
        result = _receipt(binding, data, record, matches[0])
        _save(journal, data)
        return _verified_result(adapter, binding, journal, data, api, record) if result["status"] == "confirmed" else result
    return {"status": "unknown", "receipt": None}


def _verified_result(adapter, binding, journal, data, api, record):
    receipt = record["receipt"]
    if record["action"] == "preview":
        return {"status": "confirmed", "receipt": receipt}
    progress = _http(api, "progress/" + data["path_id"])
    topic = _http(api, "topics/" + data["path_id"])
    if progress["book_id"] != data["path_id"] or topic["path_id"] != data["path_id"]:
        raise GuardDenied("revision_path_mismatch")
    revision = topic["path_revision"]
    preview = next(r for r in data["revisions"].values()
                   if r.get("native_preview_id") == record["native_preview_id"] and r["action"] == "preview")
    matches = progress.get("modules") == preview["proposed_modules"]
    if matches and revision == receipt["applied_revision"] and not record.get("map_verified"):
        # Preserve prior correspondence for retained points. Newly added points
        # have no Courses client reference until Courses explicitly maps them.
        previous = data.get("native_refs", {})
        if previous:
            updated = {}
            origins = {new: old for old, new in preview.get("replacements", {}).items()}
            for module in preview["proposed_modules"]:
                for point in module.get("knowledge_points", []):
                    old = previous.get(origins.get(point["id"], point["id"]), {})
                    updated[point["id"]] = {"module_id": module["id"],
                                           "client_ref": old.get("client_ref")}
            data.setdefault("revision_origin_expected", data.get("outline_expected"))
            data.pop("outline_expected", None)
            data["native_refs"] = updated
        record["map_verified"] = True
        _save(journal, data)
    result = {**receipt, "current_revision": revision,
              "current_matches": matches and revision == receipt["applied_revision"]}
    if result["current_matches"]:
        result["state"] = adapter._snapshot(binding, data, api)[0]
    return {"status": "confirmed", "receipt": result}


def recover_revision(adapter, binding, command_id, *, session_ref):
    _require_revision(adapter)
    with adapter._binding(binding) as (_, journal, data, (api, *_)):
        _authorize(adapter, binding)
        record = data.get("revisions", {}).get(command_id)
        if not record:
            return {"status": "unknown", "receipt": None}
        if record["session_id"] != _session(binding, session_ref):
            raise ValueError("revision_session_mismatch")
        return _reconcile(adapter, binding, journal, data, api, record)


def _session(binding, session_ref):
    if not isinstance(session_ref, str) or not session_ref or len(session_ref) > 500:
        raise ValueError("invalid_revision_session")
    return _id(binding, "revision_session", session_ref)


def _module_edits(binding, native_modules, modules, source_keys, guard):
    if not isinstance(modules, list) or not 1 <= len(modules) <= len(native_modules):
        raise ValueError("invalid_modules")
    available = {_id(binding, "module", m["id"]): m for m in native_modules}
    all_points = {_id(binding, "point", p["id"]): p["id"]
                  for m in native_modules for p in m["knowledge_points"]}
    sources = {key: native for native, key in source_keys.items()}
    permitted = {s.key for s in guard.active_sources}
    used = set()
    result = []
    for edit in modules:
        if not isinstance(edit, dict) or not set(edit) <= {"module_id", "rewrite", "add", "remove"}:
            raise ValueError("invalid_module_edit")
        public_id = edit.get("module_id")
        if public_id not in available or public_id in used:
            raise ValueError("invalid_module_edit")
        used.add(public_id)
        module = available[public_id]
        points = {_id(binding, "point", p["id"]): p["id"] for p in module["knowledge_points"]}
        converted = {"module_id": module["id"]}
        touched = set()
        for kind in ("rewrite", "add", "remove"):
            items = edit.get(kind, [])
            if not isinstance(items, list) or len(items) > 100:
                raise ValueError("invalid_module_edit")
            values = []
            for item in items:
                if kind == "remove":
                    if not isinstance(item, str) or item not in points or item in touched:
                        raise ValueError("invalid_point_edit")
                    touched.add(item)
                    values.append(points[item])
                    continue
                fields = {"name", "type", "prerequisite_ids", "source_refs", "required_visual_tasks"} | (
                    {"knowledge_point_id"} if kind == "rewrite" else set())
                if (not isinstance(item, dict) or not set(item) <= fields
                    or not isinstance(item.get("name"), str) or not 2 <= len(item["name"]) <= 200
                    or item.get("type", "concept") not in {"memory", "concept", "procedure", "design"}):
                    raise ValueError("invalid_point_edit")
                value = dict(item)
                for field, lookup in (("prerequisite_ids", all_points), ("source_refs", sources)):
                    if field in value:
                        refs = value.pop(field)
                        if (not isinstance(refs, list) or any(not isinstance(x, str) or x not in lookup for x in refs)
                            or len(set(refs)) != len(refs) or field == "source_refs" and not set(refs) <= permitted):
                            raise ValueError("invalid_point_relations")
                        value["topic_source_ids" if field == "source_refs" else field] = [lookup[x] for x in refs]
                if "required_visual_tasks" in value:
                    from .mastery_authoring import VISUAL_TASKS
                    visual = value["required_visual_tasks"]
                    if (not isinstance(visual, list) or any(not isinstance(x, str) or x not in VISUAL_TASKS for x in visual)
                        or len(set(visual)) != len(visual)):
                        raise ValueError("invalid_visual_tasks")
                if kind == "rewrite":
                    point = value.get("knowledge_point_id")
                    if point not in points or point in touched:
                        raise ValueError("invalid_point_edit")
                    touched.add(point)
                    value["knowledge_point_id"] = points[point]
                values.append(value)
            if values:
                converted[kind] = values
        if len(converted) == 1:
            raise ValueError("empty_module_edit")
        result.append(converted)
    return result


def revise(adapter, binding, *, session_ref, command_id, action, module_order=None,
           modules=None, preview_id=None, base_revision=None):
    """Preview a bounded outline edit or commit only its previously reviewed receipt."""
    _require_revision(adapter)
    if (not isinstance(command_id, str) or not command_id or len(command_id) > 200
        or action not in ("preview", "commit")
        or base_revision is not None and (type(base_revision) is not int or base_revision < 0)):
        raise ValueError("invalid_revision_command")
    if action == "preview" and (not module_order and not modules or preview_id is not None):
        raise ValueError("invalid_preview")
    if action == "commit" and (not preview_id or module_order is not None or modules is not None):
        raise ValueError("invalid_commit")
    fingerprint = _digest([action, module_order, modules, preview_id, base_revision])
    session_id = _session(binding, session_ref)
    with adapter._binding(binding) as (key, journal, data, (api, *_)):
        _authorize(adapter, binding)
        records = data.setdefault("revisions", {})
        if command_id in records:
            record = records[command_id]
            if record["session_id"] != session_id:
                raise ValueError("revision_session_mismatch")
            if record["digest"] != fingerprint:
                raise ValueError("revision_command_conflict")
            return _reconcile(adapter, binding, journal, data, api, record)
        # An unresolved mutation prevents issuing another mutation.
        if any(r["status"] == "sent" for r in records.values()):
            return {"status": "unknown", "receipt": None}
        state, topic = adapter._snapshot(binding, data, api)
        if base_revision is not None and base_revision != state["path_revision"]:
            raise ValueError("stale_revision")
        request_id = _id(binding, "revision_request", command_id)
        request = {"_mastery_path_id": data["path_id"], "_mastery_session_mode": "outline",
                   "_session_id": session_id, "_turn_id": request_id,
                   "_revision_request_id": request_id, "action": action}
        record = {"digest": fingerprint, "action": action, "status": "sent",
                  "base_revision": state["path_revision"], "session_id": session_id,
                  "request_id": request_id, "created_at": time.time()}
        if action == "preview":
            record["base_modules"] = _http(api, "progress/" + data["path_id"])["modules"]
            ids = {_id(binding, "module", m["id"]): m["id"] for m in topic["map"]["modules"]}
            if module_order is not None:
                if (not isinstance(module_order, list) or len(module_order) != len(ids)
                    or set(module_order) != set(ids)):
                    raise ValueError("invalid_module_order")
                ordered = {m["id"]: m for m in topic["map"]["modules"]}
                if not _graph_valid([ordered[ids[x]] for x in module_order]):
                    raise ValueError("prerequisite_order")
                request["module_order"] = [ids[x] for x in module_order]
            if modules is not None:
                request["modules"] = _module_edits(binding, topic["map"]["modules"], modules,
                                                   data.get("source_keys", {}), adapter.guard)
                record["edits"] = request["modules"]
        else:
            previews = [r for r in records.values() if r.get("status") == "confirmed"
                        and r.get("action") == "preview" and r["receipt"]["preview_id"] == preview_id]
            if len(previews) != 1:
                raise ValueError("unknown_preview")
            preview = previews[0]
            if preview["session_id"] != session_id:
                raise ValueError("revision_session_mismatch")
            if any(r["action"] == "commit" and r.get("native_preview_id") == preview["native_preview_id"]
                   and r["status"] == "confirmed" for r in records.values()):
                raise ValueError("preview_already_committed")
            if preview["base_revision"] != state["path_revision"]:
                raise ValueError("stale_preview")
            if time.time() > preview["receipt"]["expires_at"]:
                raise ValueError("expired_preview")
            record["native_preview_id"] = preview["native_preview_id"]
            request["preview_id"] = record["native_preview_id"]
        records[command_id] = record
        _save(journal, data)
        try:
            response = _invoke(Path(key), request)
        except (OSError, subprocess.SubprocessError, ValueError):
            return {"status": "unknown", "receipt": None}
        if not response["success"]:
            record["status"] = "rejected"
            _save(journal, data)
            return {"status": "rejected", "receipt": None}
        # Reconcile against the provider event even when the tool returned a receipt.
        return _reconcile(adapter, binding, journal, data, api, record)
