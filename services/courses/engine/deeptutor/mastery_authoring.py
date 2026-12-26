"""Materialize and verify an explicit Courses outline with native Mastery."""
import subprocess
from pathlib import Path

import httpx

from .guard import GuardDenied
from .mastery import MasteryRejected, _digest, _http, _id, _save
from .mastery_gateway import valid_teaching_language
from .mastery_revision import _invoke

VISUAL_TASKS = {"identification", "relationship", "table_graph", "comparison"}


def draft(adapter, binding, *, command_id, name, goal, must_cover=(), teaching_language="ru"):
    """Call the native draft endpoint once, using only authorized excerpts."""
    guard = adapter.guard
    if guard is None or guard.purpose != "authoring" or "mastery_build" not in guard.tools:
        raise GuardDenied("authoring_not_authorized")
    if (not isinstance(command_id, str) or not command_id or len(command_id) > 200
        or not isinstance(name, str) or not 1 <= len(name) <= 120
        or not isinstance(goal, str) or not 1 <= len(goal) <= 2000
        or not valid_teaching_language(teaching_language)
        or not isinstance(must_cover, (tuple, list)) or len(must_cover) > 40
        or any(not isinstance(s, str) or not s for s in must_cover)):
        raise MasteryRejected("invalid_draft")
    if len(guard.active_sources) > 16:
        raise MasteryRejected("too_many_draft_sources")
    fingerprint = _digest([name, goal, list(must_cover), teaching_language,
                           sorted(s.key for s in guard.active_sources)])
    with adapter._binding(binding) as (_key, journal, data, (api, _, server, *_)):
        adapter._check(binding, "authoring")
        records = data.setdefault("drafts", {})
        if command_id in records:
            record = records[command_id]
            if record["digest"] != fingerprint:
                raise MasteryRejected("draft_command_conflict")
            return {"status": record["status"], "draft": record.get("draft"), "audit": record.get("audit")}
        if any(r["status"] == "unknown" for r in records.values()):
            return {"status": "unknown", "draft": None}
        labels = {f"S{i:02d}": s.key for i, s in enumerate(sorted(guard.active_sources, key=lambda s: s.key), 1)}
        by_key = {s.key: s for s in guard.active_sources}
        sources = [{"id": "source_" + key, "kind": "notebook", "source_id": key,
                    "label": label, "excerpt": by_key[key].text[:8000],
                    "metadata": {"documents": [label]}} for label, key in labels.items()]
        record = records[command_id] = {"digest": fingerprint, "status": "unknown"}
        data["exposed_sources"] = sorted(set(data.get("exposed_sources", ())) | set(guard.selected))
        _save(journal, data)
        server.lesson_operation = "draft:" + command_id
        server.lesson_teaching_language = teaching_language
        server.lesson_draft_audit = None
        try:
            response = api.post("topics/draft", json={"name": name, "goal": goal,
                                "sources": sources, "must_cover": list(must_cover)}, timeout=210)
            result = response.raise_for_status().json()
            if not isinstance(result, dict) or not isinstance(result.get("modules"), list):
                return {"status": "unknown", "draft": None}
            adapter._check(binding, "draft_delivery")
            raw = getattr(server, "lesson_draft_audit", None)
            names = [m.get("name") for m in raw] if raw is not None else []
            native_names = [m.get("name") for m in result["modules"]]
            verified = (raw is not None and len(names) == len(set(names))
                        and len(native_names) == len(names) and set(native_names) == set(names))
            for module in result["modules"]:
                matches = [m for m in (raw or []) if m["name"] == module.get("name")]
                labels_used = matches[0]["materials"] if len(matches) == 1 else []
                if len(matches) != 1 or any(label not in labels for label in labels_used):
                    verified = False
                module["source_refs"] = sorted({labels[label] for label in labels_used if label in labels})
            record.update(status="ready", draft=result, audit={"exact": verified,
                          "source_keys": sorted(labels.values())})
            _save(journal, data)
        except (OSError, ValueError, RuntimeError, httpx.HTTPError):
            return {"status": "unknown", "draft": None}
        return {"status": "ready", "draft": result, "audit": record["audit"]}


def _plan(topic):
    if (not isinstance(topic, dict) or not isinstance(topic.get("title"), str)
        or not 1 <= len(topic["title"]) <= 120
        or not isinstance(topic.get("description", ""), str) or len(topic.get("description", "")) > 2000):
        raise MasteryRejected("invalid_outline")
    objectives = topic.get("objectives")
    if not isinstance(objectives, list) or not 1 <= len(objectives) <= 100:
        raise MasteryRejected("invalid_outline")
    ids = [o.get("id") for o in objectives if isinstance(o, dict)]
    if len(ids) != len(objectives) or any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise MasteryRejected("invalid_outline_refs")
    edges = {}
    modules = []
    for o in objectives:
        deps = o.get("prerequisite_ids", [])
        visuals = o.get("required_visual_tasks", [])
        sources = o.get("source_refs", [])
        if (not isinstance(o.get("title"), str) or not 2 <= len(o["title"]) <= 200
            or not isinstance(deps, list) or any(not isinstance(d, str) for d in deps)
            or not set(deps) <= set(ids)
            or not isinstance(visuals, list) or any(not isinstance(v, str) for v in visuals)
            or not set(visuals) <= VISUAL_TASKS
            or not isinstance(sources, list) or any(not isinstance(s, str) or not s for s in sources)
            or len(set(sources)) != len(sources)):
            raise MasteryRejected("invalid_outline_objective")
        edges[o["id"]] = deps
        modules.append({"name": o["title"], "objective": o.get("description") or o["title"],
                        "knowledge_points": [{"name": o["title"], "type": "procedure",
                            "client_ref": o["id"], "prerequisite_refs": deps,
                            "topic_source_refs": ["source_" + s for s in sources],
                            "required_visual_tasks": visuals}]})
    ordered = []
    def visit(node, visiting, done):
        if node in visiting:
            raise MasteryRejected("cyclic_outline")
        if node not in done:
            for dep in edges[node]:
                visit(dep, visiting | {node}, done)
            done.add(node)
            ordered.append(node)
    done = set()
    for node in ids:
        visit(node, set(), done)
    # Native next_objective walks module order. Place prerequisites first,
    # preserving input order whenever the dependency graph permits it.
    by_id = {o["id"]: (o, m) for o, m in zip(objectives, modules)}
    return [by_id[i][0] for i in ordered], [by_id[i][1] for i in ordered]


def prepare(adapter, binding, topic, *, materialize=False):
    objectives, modules = _plan(topic)
    language = topic.get("teaching_language", "ru")
    if not valid_teaching_language(language):
        raise MasteryRejected("invalid_teaching_language")
    if not materialize and (adapter.guard is None or adapter.guard.purpose != "authoring"
                            or "mastery_build" not in adapter.guard.tools):
        raise GuardDenied("authoring_not_authorized")
    allowed = {s.key: s for s in adapter.guard.active_sources} if adapter.guard else {}
    source_keys = {s for o in objectives for s in o.get("source_refs", [])}
    if not source_keys <= allowed.keys() or len(source_keys) > 16:
        raise GuardDenied("outline_source_not_authorized")
    sources = [{"id": "source_" + key, "kind": "file", "source_id": key,
                "label": "Учебная опора " + key[:12], "excerpt": ""}
               for key in sorted(source_keys)]
    with adapter._binding(binding) as (key, journal, data, (api, *_)):
        adapter._check(binding, "materialize" if materialize else "authoring")
        fingerprint = _digest(topic)
        if data.get("topic_digest") not in (None, fingerprint):
            raise MasteryRejected("binding_topic_conflict")
        data["topic_digest"] = fingerprint
        data["teaching_language"] = language
        from .mastery import _learner_context
        data["learner_context"] = _learner_context(topic)
        data["authoring_version"] = 1
        data["profile_target"] = "; ".join(dict.fromkeys(o["title"] for o in objectives))[:500]
        if not data["path_id"]:
            if data.get("creating"):
                topics = _http(api, "topics")["topics"]
                if len(topics) != 1:
                    return {"status": "unknown", "authoring": {"status": "incomplete", "missing": ["topic_receipt"]}}
                data["path_id"] = topics[0]["path_id"]
            else:
                if _http(api, "topics")["topics"]:
                    raise RuntimeError("mastery_home_not_empty")
                data["creating"] = True
                _save(journal, data)
                response = api.post("topics", json={"name": topic["title"],
                    "goal": topic.get("description") or topic["title"], "modules": [],
                    "sources": sources})
                data["path_id"] = response.raise_for_status().json()["path_id"]
            data["creating"] = False
            _save(journal, data)
        session = _id(binding, "authoring_session", "outline")
        turn = _id(binding, "authoring_turn", fingerprint)
        record = data.setdefault("authoring_build", {
            "status": "new", "session": session, "turn": turn,
        })
        if record["status"] == "new":
            base = _http(api, "topics/" + data["path_id"])["path_revision"]
            if _http(api, "topics/" + data["path_id"])["map"]["modules"]:
                raise RuntimeError("mastery_outline_not_empty")
            request = {"_mastery_path_id": data["path_id"], "_mastery_session_mode": "outline",
                       "_session_id": session, "_turn_id": turn, "modules": modules,
                       "path_name": topic["title"], "mode": "replace"}
            planned = _invoke(Path(key), {**request, "_plan_only": True}, "mastery_authoring_worker.py")
            mapping = planned.get("mapping", {})
            if (planned.get("error") or len(mapping) != len(objectives)
                or {v["client_ref"] for v in mapping.values()} != {o["id"] for o in objectives}):
                raise RuntimeError("mastery_outline_mapping_invalid")
            # The native parser supplies provisional IDs. An empty map has no
            # prior identities to preserve. Verify these IDs against the saved map.
            record["mapping"] = mapping
            data["outline_expected"] = {o["id"]: {
                "title": o["title"], "prerequisite_ids": o.get("prerequisite_ids", []),
                "source_refs": o.get("source_refs", []),
                "required_visual_tasks": o.get("required_visual_tasks", []),
            } for o in objectives}
            record["source_keys"] = {"source_" + key: key for key in source_keys}
            record.update(status="sent", base=base)
            _save(journal, data)
            try:
                response = _invoke(Path(key), request, "mastery_authoring_worker.py")
                if not response["success"]:
                    record["status"] = "rejected"
                    _save(journal, data)
            except (OSError, subprocess.SubprocessError, ValueError):
                pass
        return recover(adapter, binding, journal, data, api, initialize=True)


def _profile(adapter, binding, journal, data, api, initialize):
    topic = _http(api, "topics/" + data["path_id"])
    existing = topic.get("learner_profile")
    record = data.get("profile_init")
    if not record:
        # New builds persist the target before dispatch. Recovery may perform
        # this first deterministic initialization while holding the binding lock.
        # Older bindings without a target retain their original behavior.
        if not data.get("profile_target"):
            return True
        adapter._check(binding, "profile_initialize")
        if existing:
            data["profile_init"] = {"status": "preserved"}
            _save(journal, data)
            return True
        target = data["profile_target"]
        record = data["profile_init"] = {"status": "sent", "target": target}
        _save(journal, data)
        request = {"path": data["path_id"], "session": _id(binding, "profile_session", "course"),
                   "turn": _id(binding, "profile_turn", target), "target": target}
        try:
            _invoke(Path(str(journal.parent)), request, "mastery_profile_worker.py")
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        existing = _http(api, "topics/" + data["path_id"]).get("learner_profile")
    if record["status"] in {"confirmed", "preserved"}:
        return bool(existing)
    if existing and existing.get("target_level") == record["target"]:
        record["status"] = "confirmed"
        _save(journal, data)
        return True
    # An uncertain write is never repeated, even if the profile is still empty.
    return False


def recover(adapter, binding, journal, data, api, *, initialize=False):
    """Reconcile only. Never repeat a native build after an uncertain result."""
    record = data["authoring_build"]
    if record["status"] == "sent":
        events = _http(api, "progress/" + data["path_id"] + "/events",
                       params={"after_revision": record["base"]})["events"]
        matches = [e for e in events if e["event_type"] == "path.built"
                   and e.get("session_id") == record["session"] and e.get("turn_id") == record["turn"]]
        if len(matches) == 1:
            record["status"] = "built"
            data["native_refs"] = record["mapping"]
            data["source_keys"] = record["source_keys"]
            _save(journal, data)
    if record["status"] != "built":
        return {"status": "rejected" if record["status"] == "rejected" else "unknown",
                "authoring": {"status": "incomplete", "missing": ["build_receipt"]}}
    if not _profile(adapter, binding, journal, data, api, initialize):
        return {"status": "unknown", "authoring": {"status": "incomplete", "missing": ["profile_receipt"]}}
    try:
        result = adapter._result(binding, journal, data, api, "ready")
    except RuntimeError as exc:
        if str(exc) not in {"mastery_client_ref_mismatch", "mastery_source_ref_mismatch",
                            "mastery_outline_semantics_mismatch"}:
            raise
        return {"status": "requires_review", "authoring": {"status": "incomplete", "missing": ["map_mismatch"]}}
    result["authoring"] = {"status": "complete", "missing": []}
    return result
