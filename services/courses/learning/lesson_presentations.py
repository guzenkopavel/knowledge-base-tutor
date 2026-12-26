"""Scoped presentations for a native Mastery question.

The model selects a reviewed composition. Courses owns the source, scope,
version, delivery receipts and native-question association. No model code runs.
"""

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..storage import digest, uid
from . import (
    assistance,
    lesson_assessment,
    lesson_controls,
    mastery,
    publication,
    tool_store,
    work,
)
from . import tool_catalog as catalog
from .tool_sources import (
    ASSESSMENT_PLANS,
    REVIEWED,
    AssessmentSources,
    LibrarySources,
    assessment_plan,
    assessment_reference,
    reference,
)

CAPABILITIES = frozenset(
    {
        "manual-frames",
        "numeric-position",
        "static-plot",
        "input.interval",
        "input.event",
        "text-view",
        "input.text",
        "case.view",
    }
)
DEVICE_CAPABILITIES = CAPABILITIES | {"motion.time"}
PARTS = {
    "physics.ruler@1": ["ruler"],
    "physics.compare@1": ["position", "distance"],
    "appsec.timeline@1": ["timeline", "before"],
    "appsec.compare@1": ["timeline", "before", "after"],
}


def _supports_presentation(row, capabilities):
    template = row["context"]["template"]
    if not catalog.supports(template, capabilities):
        return False
    extra = set(row["parts"]) - set(PARTS[template])
    return not extra or bool({"static-plot", "motion.plot"} & set(capabilities))


def _row(db, sql, args):
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, args).fetchone()


def _spec(template, ref, mode="training", panels=None):
    if template == "physics.ruler@1":
        tools = [
            {"id": "clock", "tool": "time-control@1"},
            {"id": "cart", "tool": "ruler@1", "quantity": "position"},
            {"id": "span", "tool": "interval@1", "input": "two-bounds"},
            {"id": "answer", "tool": "response@1", "input": "number-and-unit"},
        ]
        links = [("clock.time", "cart.time", "model.seconds")]
    elif template == "physics.compare@1":
        tools = [
            {"id": "clock", "tool": "time-control@1"},
            {"id": "x", "tool": "plot@1", "quantity": "position"},
            {"id": "s", "tool": "plot@1", "quantity": "distance"},
            {"id": "span", "tool": "interval@1", "input": "two-bounds", "axisOf": "x"},
            {"id": "calculation", "tool": "worksheet@1", "input": "expression"},
            {"id": "defence", "tool": "response@1", "input": "speech-or-text"},
        ]
        links = [
            ("clock.time", "x.time", "model.seconds"),
            ("clock.time", "s.time", "model.seconds"),
            ("span.bounds", "x.highlight", "model.interval"),
            ("span.bounds", "s.highlight", "model.interval"),
        ]
    elif template == "appsec.timeline@1":
        tools = [
            {"id": "history", "tool": "timeline@1"},
            {"id": "before", "tool": "case-view@1", "state": "neutral"},
            {"id": "rule", "tool": "worksheet@1", "input": "row"},
            {"id": "defence", "tool": "response@1", "input": "speech-or-text"},
        ]
        links = [("history.event", "before.event", "case.eventId")]
    elif template == "appsec.compare@1":
        tools = [
            {"id": "history", "tool": "timeline@1"},
            {"id": "before", "tool": "case-view@1", "state": "with-thumbnail"},
            {"id": "after", "tool": "case-view@1", "state": "neutral"},
            {"id": "rule", "tool": "worksheet@1", "input": "row"},
            {"id": "defence", "tool": "response@1", "input": "speech-or-text"},
        ]
        links = [
            ("history.event", "before.event", "case.eventId"),
            ("history.event", "after.event", "case.eventId"),
        ]
    else:
        raise Failure(422, "invalid_composition")
    spec = {
        "id": template,
        "source": ref["id"],
        "mode": mode,
        "tools": tools,
        "links": [{"from": a, "to": b, "type": t} for a, b, t in links],
        "submission": sorted(catalog.SUBMISSIONS[template]),
    }
    panels = [] if panels is None else panels
    work.check(
        isinstance(panels, list)
        and len(panels) <= 2
        and all(isinstance(p, str) and p in {"position", "distance"} for p in panels)
        and len(set(panels)) == len(panels)
    )
    if panels:
        work.check(
            mode == "training" and template in {"physics.ruler@1", "physics.compare@1"}
        )
        existing = {t.get("quantity") for t in tools if t["tool"] == "plot@1"}
        work.check(not existing.intersection(panels))
        for quantity in panels:
            ident = "panel_" + quantity
            tools.append({"id": ident, "tool": "plot@1", "quantity": quantity})
            spec["links"].extend(
                [
                    {
                        "from": "clock.time",
                        "to": ident + ".time",
                        "type": "model.seconds",
                    },
                    {
                        "from": "span.bounds",
                        "to": ident + ".highlight",
                        "type": "model.interval",
                    },
                ]
            )
    if template == "appsec.compare@1":
        spec["requires"] = "accepted-training"
    return spec


def _scope(db, binding_id):
    from .mastery_guard import _actor

    actor, e = _actor(db, binding_id)
    b = _row(db, "SELECT * FROM learning_mastery_bindings WHERE id=%s", (binding_id,))
    work.check(
        e["stage"] != "paused"
        and not e["state"].get("meetingClosed")
        and not e["state"].get("changeBoundary")
    )
    manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
    goal = assistance.goal_for(manifest, (b["snapshot"] or {}).get("state", {}))
    work.check(goal and goal in manifest["goals"])
    return actor, e, b, manifest, goal


def _version(b, manifest, goal, command):
    return digest(
        [
            b["id"],
            b["generation"],
            b["action_version"],
            command,
            goal,
            manifest["goals"][goal]["criteria"],
            sorted(b.get("_capabilities", CAPABILITIES)),
        ]
    )[:32]


def _authorized_goal(db, actor, e, b, manifest, default, command, requested):
    """A model's goal reference can select only a freshly approved goal."""
    if requested is None or requested == default:
        return default
    work.check(isinstance(requested, str) and requested in manifest["goals"])
    job = _row(db, """SELECT payload FROM learning_mastery_commands
                      WHERE id=%s AND binding=%s AND kind='turn'""", (command, b["id"]))
    payload = (job or {}).get("payload", {})
    guidance = payload.get("assessment_guidance")
    from . import meeting_review

    if payload.get("purpose") == "diagnostic":
        work.check(requested in {g["goalId"] for g in payload.get("diagnosticGoals", [])}
                   and (not guidance or guidance == meeting_review.guidance(db, actor, e["id"])))
        return requested
    work.check(guidance and guidance == meeting_review.guidance(db, actor, e["id"])
               and requested in {g["goalId"] for g in guidance.get("eligibleGoals", [])})
    return requested


def _choices(db, actor, e, b, manifest, goal, command):
    version = _version(b, manifest, goal, command)
    options = {}
    if not b["_capabilities"]:
        return version, options
    attempt = (
        work.active(db, e, e["state"]["attempt"]) if e["state"].get("attempt") else None
    )
    # A new assessment may be selected only at a proven work boundary.
    # The current question remains training until its answer is confirmed.
    job = _row(
        db,
        "SELECT kind,payload FROM learning_mastery_commands WHERE id=%s AND binding=%s",
        (command, b["id"]),
    )
    payload = job["payload"] if job and job["kind"] == "turn" else {}
    if payload.get("purpose") == "diagnostic" and goal not in {
        g["goalId"] for g in payload.get("diagnosticGoals", [])
    }:
        return version, options
    transition = None
    if attempt and attempt["mode"] == "training":
        if (
            payload.get("purpose") == "answer"
            and payload.get("attemptId") == attempt["id"]
            and payload.get("workRevision")
            and payload["workRevision"] == attempt["work_revision"]
            and payload.get("question_id")
        ):
            transition = {"attempt": attempt["id"], "question": payload["question_id"]}
    elif not attempt and payload.get("purpose") == "diagnostic":
        transition = {"attempt": None, "question": None}
    if transition:
        for placement, p in manifest["placements"].items():
            if (
                p["goal"] != goal
                or p["purpose"] != "assess"
                or not p["mandatory"]
                or p["assists"]
            ):
                continue
            try:
                ref = assessment_reference(p)
            except Failure:
                continue
            plan = ASSESSMENT_PLANS.get(p["resource"]["objectId"])
            if (
                not plan
                or not catalog.supports(plan[1], b["_capabilities"])
                or not lesson_assessment.fresh_candidate(db, actor, p)
            ):
                continue
            for template in (plan[1],):
                for criterion in sorted(manifest["goals"][goal]["criteria"]):
                    if not assessment_plan(p, goal, criterion, template):
                        continue
                    ident = digest([version, ref, template, criterion, transition])[:32]
                    options[ident] = {
                        "id": ident,
                        "source": ref,
                        "operation": template,
                        "requestKey": digest([version, ident, "present"])[:32],
                        "criterion": criterion,
                        "actions": sorted(catalog.TEMPLATES[template].actions),
                        "consentId": None,
                        "evaluationRef": placement,
                        "attemptId": None,
                        "transition": transition,
                    }
    # An explicit diagnostic request can select only approved independent
    # work. If no such presentation is available, conversation remains open.
    if payload.get("purpose") == "diagnostic":
        return version[:32], options
    if attempt and attempt["mode"] == "assessment":
        p = manifest["placements"].get(attempt["evaluation_ref"])
        if (
            not p
            or p["purpose"] != "assess"
            or not p["mandatory"]
            or p["goal"] != goal
            or attempt["context"].get("binding") != b["id"]
            or attempt["context"].get("goal") != goal
            or attempt["assistance"]
            or attempt["work_revision"]
        ):
            return version, options
        try:
            ref = assessment_reference(p)
        except Failure:
            return version, options
        criteria = assistance.possible(db, actor, e["id"], attempt)
        plan = ASSESSMENT_PLANS.get(p["resource"]["objectId"])
        for template in (plan[1],) if plan else ():
            for criterion in sorted(criteria):
                if not catalog.supports(
                    template, b["_capabilities"]
                ) or not assessment_plan(p, goal, criterion, template):
                    continue
                ident = digest([version, ref, template, criterion, attempt["id"]])[:32]
                options[ident] = {
                    "id": ident,
                    "source": ref,
                    "operation": template,
                    "requestKey": digest([version, ident, "present"])[:32],
                    "criterion": criterion,
                    "actions": sorted(catalog.TEMPLATES[template].actions),
                    "consentId": None,
                    "evaluationRef": attempt["evaluation_ref"],
                    "attemptId": attempt["id"],
                }
        return version[:32], options
    resolver = LibrarySources(actor, manifest["placements"].values())
    checked = set()
    for p in manifest["placements"].values():
        r = p["resource"]
        key = (r["collectionId"], r["objectId"], r["revision"])
        if (
            p["goal"] != goal
            or p["purpose"] != "teach"
            or p["assists"]
            or key not in REVIEWED
        ):
            continue
        if p["role"] not in {"demonstrate", "example", "practice"}:
            continue
        ref = reference(r)
        if ref["id"] not in checked:
            resolver(ref, "teach")
            checked.add(ref["id"])
        kind = REVIEWED[key][1]["kind"]
        for template, definition in catalog.TEMPLATES.items():
            if definition.kind != kind or not catalog.supports(
                template, b["_capabilities"]
            ):
                continue
            consent = None
            if template == "appsec.compare@1":
                consent = _row(
                    db,
                    """SELECT id FROM learning_lesson_presentation_consents
                    WHERE binding=%s AND action_id=%s AND action_version=%s AND account_revision=%s
                    AND source=%s AND decision='accept'""",
                    (
                        b["id"],
                        b["public_state"].get("actionId"),
                        b["action_version"],
                        actor.revision,
                        Jsonb(ref),
                    ),
                )
                if not consent:
                    continue
            for criterion in manifest["goals"][goal]["criteria"]:
                ident = digest([version, ref, template, criterion, consent])[:32]
                options[ident] = {
                    "id": ident,
                    "source": ref,
                    "operation": template,
                    "requestKey": digest([version, ident, "present"])[:32],
                    "criterion": criterion,
                    "actions": sorted(definition.actions),
                    "consentId": consent["id"] if consent else None,
                }
    return version[:32], options


def _context(actor, e, b, command, criterion, template, consent=None, evaluation=None):
    return catalog.Context(
        owner=actor.owner,
        enrollment=e["id"],
        generation=b["generation"],
        edition=e["edition_id"],
        task=command,
        criterion=criterion,
        mode="assessment" if evaluation else "training",
        capabilities=b["_capabilities"],
        allowed_tools=frozenset(catalog.TOOLS),
        approved_template=template,
        accepted_training=bool(consent),
        evaluation_ref=evaluation,
    )


def _pack(ctx):
    return {
        "owner": list(ctx.owner),
        "enrollment": ctx.enrollment,
        "generation": ctx.generation,
        "edition": ctx.edition,
        "task": ctx.task,
        "criterion": ctx.criterion,
        "template": ctx.approved_template,
        "acceptedTraining": ctx.accepted_training,
        "mode": ctx.mode,
        "evaluationRef": ctx.evaluation_ref,
        "capabilities": sorted(ctx.capabilities),
    }


def _unpack(data):
    return catalog.Context(
        owner=tuple(data["owner"]),
        enrollment=data["enrollment"],
        generation=data["generation"],
        edition=data["edition"],
        task=data["task"],
        criterion=data["criterion"],
        mode=data.get("mode", "training"),
        capabilities=frozenset(data.get("capabilities", CAPABILITIES)),
        allowed_tools=frozenset(catalog.TOOLS),
        approved_template=data["template"],
        accepted_training=data.get("acceptedTraining", False),
        evaluation_ref=data.get("evaluationRef"),
    )


def _resolver(actor, manifest, ctx):
    if ctx.mode != "assessment":
        return LibrarySources(actor, manifest["placements"].values())
    p = manifest["placements"].get(ctx.evaluation_ref)
    work.check(
        p and assessment_plan(p, p["goal"], ctx.criterion, ctx.approved_template)
    )
    return AssessmentSources(
        actor,
        {**p, "id": ctx.evaluation_ref},
        ctx.criterion,
        assessment_reference(p),
        ctx.approved_template,
    )


def _source_title(actor, manifest, ctx, ref):
    placements = [
        p
        for key, p in manifest["placements"].items()
        if (
            key == ctx.evaluation_ref
            if ctx.mode == "assessment"
            else p["resource"]["collectionId"] + ":" + p["resource"]["objectId"]
            == ref["id"]
            and p["resource"]["revision"] == ref["revision"]
            and p["purpose"] == "teach"
        )
    ]
    work.check(placements)
    return _placement_title(actor, placements[0])


def _placement_title(actor, p):
    from .executor import gateway
    from .library import matches

    with gateway(actor) as lib:
        entries = lib.client.call(
            "resolve",
            {
                "refs": [p["resource"]],
                "role": p["role"],
                "format": p["format"],
                "purpose": p["purpose"],
            },
        )["items"]
    work.check(len(entries) == 1 and matches(entries[0], p))
    title = entries[0]["item"].get("title")
    work.check(isinstance(title, str) and title.strip())
    return title


def _option_description(actor, manifest, goal, option):
    """Describe the approved placement without disclosing assessment keys."""
    if option.get("evaluationRef"):
        key = option["evaluationRef"]
        placement = manifest["placements"][key]
        _, step = lesson_assessment.review_step(manifest, key)
        purpose = step["mode"] if step else "assessment"
    else:
        candidates = [
            (key, p) for key, p in manifest["placements"].items()
            if p["goal"] == goal and p["purpose"] == "teach"
            and p["resource"]["collectionId"] + ":" + p["resource"]["objectId"] == option["source"]["id"]
            and p["resource"]["revision"] == option["source"]["revision"]
        ]
        work.check(candidates)
        key, placement = candidates[0]
        modes = {s["mode"] for s in manifest["steps"].values() if key in s["placements"]}
        purpose = next(iter(modes)) if len(modes) == 1 else "training"
    return {"sourceTitle": _placement_title(actor, placement), "stepPurpose": purpose}


def _address(address, source):
    if address is None:
        return {}
    work.check(isinstance(address, dict))
    if source["kind"] == "motion.linear":
        if set(address) == {"time"}:
            t = address["time"]
            work.check(type(t) in (int, float) and 0 <= t <= source["t"][-1])
        elif set(address) == {"interval"}:
            v = address["interval"]
            work.check(
                isinstance(v, list)
                and len(v) == 2
                and all(type(x) in (int, float) for x in v)
                and 0 <= v[0] < v[1] <= source["t"][-1]
            )
        else:
            work.check(False)
    else:
        work.check(
            set(address) == {"event"}
            and address["event"] in {x["id"] for x in source["events"]}
        )
    return dict(address)


def _model_control(db, row, instance):
    state = lesson_controls.read(db, row, instance)
    result = {
        key: state[key]
        for key in ("revision", "open", "controller", "offerControl", "playing")
    }
    observation = _observation(db, row)
    shown = observation["shownParts"]
    if shown:
        result.update(shownAddress=row["address"], shownParts=shown)
        if state["motion"] and "motion.time" in row["context"].get("capabilities", []):
            result["deviceVersion"] = state["deviceVersion"]
    last = db.execute(
        """SELECT receipt FROM learning_lesson_presentation_observations
        WHERE presentation=%s ORDER BY sequence DESC LIMIT 1""",
        (row["id"],),
    ).fetchone()
    if last:
        receipt = last[0]
        result["lastObservation"] = {
            "kind": receipt["kind"],
            "address": receipt["address"],
            "parts": receipt["parts"],
        }
    return result


def _active_presentations(db, actor, e, b, manifest, goal, command):
    if not b["_capabilities"]:
        return []
    rows = db.execute(
        """SELECT id FROM learning_lesson_presentations WHERE binding=%s AND goal=%s
        AND (command=%s OR (action_id=%s AND action_version=%s)) ORDER BY id LIMIT 8""",
        (
            b["id"],
            goal,
            command,
            b["public_state"].get("actionId"),
            b["action_version"],
        ),
    ).fetchall()
    result = []
    for (ident,) in rows:
        row = _get(db, ident)
        if (
            row["context"].get("mode") != "training"
            or _observation(db, row)["status"] != "shown"
        ):
            continue
        if not _supports_presentation(row, b["_capabilities"]):
            continue
        try:
            if row["action_id"]:
                row, instance = _current(db, actor, e["id"], ident, b["action_version"])
            else:
                ctx = _unpack(row["context"])
                instance = tool_store.read(
                    db,
                    ctx,
                    row["instance"],
                    resolve=_resolver(actor, manifest, ctx),
                    authorize=lambda *_: True,
                )
        except Failure:
            continue
        result.append(
            {
                "id": ident,
                "revision": row["revision"],
                "template": instance["public"]["template"],
                "shownParts": _observation(db, row)["shownParts"],
                "panels": [
                    t["quantity"]
                    for t in instance["public"]["tools"]
                    if t["tool"] == "plot@1"
                ],
            }
        )
    return result


def native(binding, command, lease, operation, args):
    """Broker entry point. Scope and identity come from the live server lease."""
    from .mastery_guard import _lease

    work.check(isinstance(args, dict))
    if operation == "present" and "presentationId" in args:
        operation = "control"
    with mastery.connect() as db:
        db.execute(
            "SELECT id FROM learning_mastery_bindings WHERE id=%s FOR SHARE", (binding,)
        )
        work.check(_lease(db, binding, command, lease))
        actor, e, b, manifest, goal = _scope(db, binding)
        job = _row(
            db,
            "SELECT payload FROM learning_mastery_commands WHERE id=%s AND binding=%s",
            (command, binding),
        )
        requested = None
        if operation == "options":
            # Free descriptions do not confer authority.
            candidate = args.get("goal")
            requested = candidate if isinstance(candidate, str) and candidate in manifest["goals"] else None
        elif operation in {"present", "question", "assessment_question"}:
            requested = args.get("goal")
        elif operation in {"assessment_context", "observe", "control"}:
            candidate = _get(db, args.get("presentationId"))
            if candidate and candidate["binding"] == binding and candidate["command"] == command:
                requested = candidate["goal"]
        goal = _authorized_goal(db, actor, e, b, manifest, goal, command, requested)
        declared = (job["payload"] if job else {}).get("toolCapabilities")
        diagnostic = (job["payload"] if job else {}).get("purpose") == "diagnostic"
        work.check(
            declared is None
            or (
                isinstance(declared, list)
                and all(isinstance(c, str) for c in declared)
                and set(declared) <= DEVICE_CAPABILITIES
            )
        )
        b["_capabilities"] = frozenset(declared or ())
        if operation == "present":
            key = args.get("requestKey")
            if isinstance(key, str) and 0 < len(key) <= 128:
                db.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s,48))",
                    (binding + command + key,),
                )
                old = _row(
                    db,
                    """SELECT * FROM learning_lesson_presentations
                    WHERE binding=%s AND command=%s AND request_key=%s""",
                    (binding, command, key),
                )
                if old:
                    if (job or {}).get("payload", {}).get("purpose") == "diagnostic":
                        work.check(old["context"].get("mode") == "assessment")
                    work.check(
                        args.get("contextVersion")
                        == old["context_version"]
                        == _version(b, manifest, goal, command)
                        and old["goal"] == goal
                    )
                    if old["fingerprint"] != digest([old["context_version"], args]):
                        raise Failure(409, "key_conflict")
                    ctx = _unpack(old["context"])
                    tool_store.read(
                        db,
                        ctx,
                        old["instance"],
                        resolve=_resolver(actor, manifest, ctx),
                        authorize=lambda *_: True,
                    )
                    work.check(_lease(db, binding, command, lease))
                    return {"id": old["id"], "status": "queued"}
        if operation in {"options", "present"}:
            version, options = _choices(db, actor, e, b, manifest, goal, command)
        if operation == "control":
            work.check(
                set(args) == {"presentationId", "revision", "requestKey", "operation"}
            )
            row = _get(db, args["presentationId"])
            work.check(row and row["binding"] == binding and row["goal"] == goal)
            if diagnostic:
                work.check(row["command"] == command and row["context"].get("mode") == "assessment")
            work.check(_supports_presentation(row, b["_capabilities"]))
            if args["operation"].get("type") == "play":
                work.check("motion.time" in b["_capabilities"])
            work.check(
                type(args["revision"]) is int
                and args["requestKey"]
                == digest([row["id"], args["revision"], "control"])[:32]
            )
            if row["action_id"]:
                row, instance = _current(
                    db, actor, e["id"], row["id"], b["action_version"]
                )
            else:
                work.check(row["command"] == command)
                ctx = _unpack(row["context"])
                instance = tool_store.read(
                    db,
                    ctx,
                    row["instance"],
                    resolve=_resolver(actor, manifest, ctx),
                    authorize=lambda *_: True,
                )
            work.check(_lease(db, binding, command, lease))
            result = lesson_controls.apply(
                db,
                row,
                instance,
                args["revision"],
                args["requestKey"],
                args["operation"],
            )
            return {
                "id": row["id"],
                "status": "applied",
                "revision": result["revision"],
            }
        if operation == "options":
            work.check(
                set(args) <= {"goal", "optionId", "offset"}
                and (
                    args.get("goal") is None
                    or isinstance(args["goal"], str)
                    and len(args["goal"]) <= 1000
                )
            )
            offset = args.get("offset", 0)
            work.check(
                type(offset) is int
                and 0 <= offset <= 4096
                and (not args.get("optionId") or offset == 0)
            )
            selected = (
                options.get(args.get("optionId")) if args.get("optionId") else None
            )
            work.check(not args.get("optionId") or selected)
            values = [selected] if selected else list(options.values())
            page = values[offset : offset + 8]
            descriptions = {}
            for option in page:
                key = (option["source"]["id"], option.get("evaluationRef"))
                if key not in descriptions:
                    descriptions[key] = _option_description(actor, manifest, goal, option)
            return {
                "contextVersion": version,
                "goal": goal,
                "activePresentations": [] if diagnostic else _active_presentations(
                    db, actor, e, b, manifest, goal, command
                ),
                "options": [
                    {
                        **{
                            k: v
                            for k, v in o.items()
                            if k
                            in {"id", "requestKey", "operation", "criterion", "actions"}
                        },
                        "sourceId": o["source"]["id"],
                        **descriptions[(o["source"]["id"], o.get("evaluationRef"))],
                        "mode": "assessment" if o.get("evaluationRef") else "training",
                        "submission": sorted(catalog.SUBMISSIONS[o["operation"]]),
                        "helpAllowed": not bool(o.get("evaluationRef")),
                        "requiresConsent": o["operation"] == "appsec.compare@1",
                        "panels": (
                            ["position", "distance"]
                            if not o.get("evaluationRef")
                            and o["operation"] == "physics.ruler@1"
                            and "static-plot" in b["_capabilities"]
                            else []
                        ),
                    }
                    for o in page
                ],
                "nextOffset": offset + 8 if offset + 8 < len(values) else None,
                "status": "available" if options else "unsupported",
            }
        if operation == "observe":
            work.check(set(args) == {"presentationId"})
            row = _get(db, args["presentationId"])
            work.check(row and row["binding"] == binding)
            if diagnostic:
                work.check(row["command"] == command and row["context"].get("mode") == "assessment")
            work.check(_supports_presentation(row, b["_capabilities"]))
            if row["action_id"]:
                row, instance = _current(
                    db, actor, e["id"], row["id"], b["action_version"]
                )
            else:
                work.check(row["command"] == command)
                ctx = _unpack(row["context"])
                instance = tool_store.read(
                    db,
                    ctx,
                    row["instance"],
                    resolve=_resolver(actor, manifest, ctx),
                    authorize=lambda *_: True,
                )
            return {
                **_observation(db, row),
                "control": _model_control(db, row, instance),
                "requestKey": digest([row["id"], row["revision"], "control"])[:32],
            }
        if operation == "assessment_context":
            work.check(set(args) == {"presentationId"})
            row = _get(db, args["presentationId"])
            work.check(row and row["binding"] == binding and row["command"] == command
                       and row["goal"] == goal and row["question_id"] is None
                       and row["context"].get("mode") == "assessment"
                       and row["context_version"] == _version(b, manifest, goal, command)
                       and _supports_presentation(row, b["_capabilities"]))
            ctx = _unpack(row["context"])
            _, step = lesson_assessment.review_step(manifest, ctx.evaluation_ref)
            work.check(step and row["criterion"] in step["criteria"])
            instance = tool_store.read(db, ctx, row["instance"], resolve=_resolver(actor, manifest, ctx),
                                       authorize=lambda *_: True)
            from . import motion

            variant = step["variant"]
            units = motion.form_units(manifest["edition"], variant["id"], variant["revision"])
            fields = [{"id": k, "title": manifest["criteria"][k]["action"], "unit": units.get(k)}
                      for k in step["criteria"]]
            if step["type"] == "motion.v1":
                for field in fields:
                    if field["id"] in {"distance", "displacement", "mean-speed"}:
                        field["scope"] = {"kind": "full"}
                    elif field["id"] == "stop":
                        field["scope"] = {"kind": "stops"}
            work.check(_lease(db, binding, command, lease))
            return {"status": "authorized", "id": row["id"], "revision": row["revision"],
                    "context": {"kind": instance["public"]["data"]["kind"],
                                "data": instance["public"]["data"], "fields": fields}}
        if operation == "assessment_question":
            work.check(set(args) == {"goal"} and args["goal"] == goal)
            rows = db.execute(
                """SELECT id FROM learning_lesson_presentations
                WHERE binding=%s AND command=%s AND goal=%s AND question_id IS NULL
                AND context->>'mode'='assessment' ORDER BY id LIMIT 2""",
                (binding, command, goal),
            ).fetchall()
            if len(rows) != 1:
                return {"status": "ambiguous" if rows else "none"}
            row = _get(db, rows[0][0])
            work.check(row["context_version"] == _version(b, manifest, goal, command))
            ctx = _unpack(row["context"])
            tool_store.read(db, ctx, row["instance"], resolve=_resolver(actor, manifest, ctx),
                            authorize=lambda *_: True)
            work.check(_supports_presentation(row, b["_capabilities"]) and _lease(db, binding, command, lease))
            return {"status": "authorized", "id": row["id"], "revision": row["revision"]}
        if operation == "question":
            work.check(set(args) in ({"presentationId", "goal"}, {"presentationId", "goal", "revision"}))
            row = _get(db, args["presentationId"])
            if diagnostic:
                work.check(row and row["command"] == command
                           and row["context"].get("mode") == "assessment")
            if row and row["command"] != command:
                _current(db, actor, e["id"], row["id"], b["action_version"])
            work.check(
                row
                and row["binding"] == binding
                and (row["command"] == command or _previous_training(db, row, b))
                and row["goal"] == args["goal"] == goal
                and _supports_presentation(row, b["_capabilities"])
                and (
                    row["criterion"] in manifest["goals"][goal]["criteria"]
                    or row["context"].get("mode") == "assessment"
                    and e["state"].get("attempt")
                    and row["context"].get("attemptId") == e["state"].get("attempt")
                    and row["criterion"] in work.active(db, e, e["state"]["attempt"])["criteria"]
                )
            )
            work.check(row["context"].get("mode") != "assessment" or "revision" in args)
            if "revision" in args:
                work.check(type(args["revision"]) is int and row["revision"] == args["revision"]
                    and row["command"] == command and row["context"].get("mode") == "assessment"
                    and row["context_version"] == _version(b, manifest, goal, command)
                    and row["question_id"] is None)
                candidates = db.execute(
                    """SELECT id FROM learning_lesson_presentations WHERE binding=%s AND command=%s
                    AND goal=%s AND question_id IS NULL AND context->>'mode'='assessment' LIMIT 2""",
                    (binding, command, goal),
                ).fetchall()
                work.check(len(candidates) == 1 and candidates[0][0] == row["id"])
            ctx = _unpack(row["context"])
            tool_store.read(db, ctx, row["instance"], resolve=_resolver(actor, manifest, ctx),
                            authorize=lambda *_: True)
            work.check(_lease(db, binding, command, lease))
            return {"id": row["id"], "status": "queued"}
        work.check(
            operation == "present"
            and set(args)
            <= {
                "contextVersion",
                "requestKey",
                "optionId",
                "operation",
                "address",
                "panels",
                "goal",
            }
        )
        key = args.get("requestKey")
        work.check(
            isinstance(key, str)
            and 0 < len(key) <= 128
            and args.get("contextVersion") == version
        )
        option = options.get(args.get("optionId"))
        work.check(
            option
            and option["operation"] == args.get("operation")
            and key == option["requestKey"]
        )
        fp = digest([version, args])
        db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,48))",
            (binding + command + key,),
        )
        old = _row(
            db,
            """SELECT * FROM learning_lesson_presentations
                        WHERE binding=%s AND command=%s AND request_key=%s""",
            (binding, command, key),
        )
        if old:
            if old["fingerprint"] != fp:
                raise Failure(409, "key_conflict")
            return {"id": old["id"], "status": "queued"}
        ctx = _context(
            actor,
            e,
            b,
            command,
            option["criterion"],
            option["operation"],
            option["consentId"],
            option.get("evaluationRef"),
        )
        if ctx.mode == "assessment":
            placement = manifest["placements"][ctx.evaluation_ref]
            work.check(lesson_assessment.fresh_candidate(db, actor, placement))
        resolver = _resolver(actor, manifest, ctx)
        source = resolver(option["source"], "teach")
        address = _address(args.get("address"), source)
        work.check(ctx.mode != "assessment" or not address)
        if not address:
            address = (
                {"interval": [source["t"][0], source["t"][-1]]}
                if source["kind"] == "motion.linear"
                else {"event": source["events"][0]["id"]}
            )
        spec = _spec(
            option["operation"], option["source"], ctx.mode, args.get("panels")
        )
        # The default cursor is for display positioning. Independent assessment
        # must not compile a selection that could reveal a solution.
        if ctx.mode != "assessment" and "time" in address:
            spec["selection"] = {"time": address["time"]}
        if ctx.mode != "assessment" and "event" in address:
            spec["selection"] = {"event": address["event"]}
        instance = tool_store.create(
            db,
            ctx,
            option["source"],
            spec,
            digest([binding, command, key]),
            resolve=resolver,
            authorize=lambda c, op: _lease(db, binding, command, lease),
        )
        ident = uid()
        db.execute(
            """INSERT INTO learning_lesson_presentations
          (id,binding,command,request_key,fingerprint,context_version,goal,criterion,instance,context,address,parts)
          VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                ident,
                binding,
                command,
                key,
                fp,
                version,
                goal,
                option["criterion"],
                instance["id"],
                Jsonb(
                    {
                        **_pack(ctx),
                        "sourceTitle": _source_title(
                            actor, manifest, ctx, option["source"]
                        ),
                        "consentId": option["consentId"],
                        "attemptId": option.get("attemptId"),
                        "transition": option.get("transition"),
                    }
                ),
                Jsonb(address),
                Jsonb(
                    list(
                        dict.fromkeys(
                            [*PARTS[option["operation"]], *(args.get("panels") or [])]
                        )
                    )
                ),
            ),
        )
        work.check(_lease(db, binding, command, lease))
        return {"id": ident, "status": "queued"}


def _get(db, ident):
    work.check(isinstance(ident, str) and 0 < len(ident) <= 128)
    return _row(db, "SELECT * FROM learning_lesson_presentations WHERE id=%s", (ident,))


def _previous_training(db, row, binding):
    """Only a delivered, current training presentation can serve a later question."""
    return bool(
        row["binding"] == binding["id"]
        and row["context"].get("mode") == "training"
        and not row["question_id"]
        and row["action_id"]
        and row["action_id"] == binding["public_state"].get("actionId")
        and row["action_version"] == binding["action_version"]
        and _observation(db, row)["status"] == "shown"
    )


def transition_for_question(db, binding, command, state):
    ident = (state.get("pending_question") or {}).get("presentation_id")
    if not ident:
        return None
    row = _get(db, ident)
    work.check(row and row["binding"] == binding)
    if (
        row["context"].get("attemptId")
        and row["question_id"] == state["pending_question"]["question_id"]
    ):
        b = _row(
            db,
            "SELECT * FROM learning_mastery_bindings WHERE id=%s",
            (binding,),
        )
        e = _row(
            db, "SELECT * FROM learning_enrollments WHERE id=%s", (b["enrollment"],)
        )
        attempt = work.active(db, e, row["context"]["attemptId"])
        same_mode = attempt["mode"] == row["context"].get("mode")
        if not same_mode and attempt["mode"] == "training" and attempt["context"].get("previousMode") == "assessment":
            from . import training_consent
            from .mastery_guard import _actor

            actor, _ = _actor(db, binding)
            same_mode = training_consent.allowed(db, actor, b, attempt)
        work.check(
            e["state"].get("attempt") == attempt["id"]
            and same_mode
            and attempt["context"].get("binding") == binding
            and attempt["context"].get("goal") == row["goal"]
            and attempt["context"].get("question")
            == mastery._public_id(binding, "question", row["question_id"])
        )
        if row["context"].get("mode") == "assessment":
            work.check(attempt["evaluation_ref"] == row["context"].get("evaluationRef"))
        else:
            work.check(attempt["mode"] == "training")
        return None
    if not row["context"].get("transition"):
        return None
    return lesson_assessment.transition(db, binding, command, row, state)


def attach_attempt(db, transition, attempt):
    row = _get(db, transition["presentation"])
    work.check(
        row and row["context"].get("transition") and not row["context"].get("attemptId")
    )
    context = {**row["context"], "attemptId": attempt}
    db.execute(
        "UPDATE learning_lesson_presentations SET context=%s WHERE id=%s",
        (Jsonb(context), row["id"]),
    )


def attach_training_attempt(db, binding, question, attempt):
    rows = db.execute(
        """SELECT id,context FROM learning_lesson_presentations
        WHERE binding=%s AND question_id=%s""",
        (binding, question),
    ).fetchall()
    for ident, context in rows:
        if context.get("mode") == "training":
            db.execute(
                "UPDATE learning_lesson_presentations SET context=%s WHERE id=%s",
                (Jsonb({**context, "attemptId": attempt}), ident),
            )


def _carry_training(db, binding, state, action_id, version):
    """Keep a shown training object through dialogue at the same learning goal."""
    from .mastery_guard import _actor

    current = _row(
        db, "SELECT * FROM learning_mastery_bindings WHERE id=%s", (binding,)
    )
    old = (current["snapshot"] or {}).get("state") or {}
    if (
        old.get("pending_question")
        or old.get("active_action")
        or state.get("pending_question")
        or state.get("active_action")
    ):
        return
    rows = db.execute(
        """SELECT id FROM learning_lesson_presentations WHERE binding=%s
        AND action_id=%s AND action_version=%s AND question_id IS NULL
        AND context->>'mode'='training'""",
        (binding, current["public_state"].get("actionId"), current["action_version"]),
    ).fetchall()
    if not rows:
        return
    actor, enrollment = _actor(db, binding)
    if enrollment["state"].get("attempt"):
        return
    manifest = publication.edition(db, actor, enrollment["edition_id"])["manifest"]
    goal = assistance.goal_for(manifest, state)
    if not goal or goal != assistance.goal_for(manifest, old):
        return
    for (ident,) in rows:
        try:
            row, _ = _current(
                db, actor, enrollment["id"], ident, current["action_version"]
            )
        except Failure:
            continue
        if row["goal"] != goal or _observation(db, row)["status"] != "shown":
            continue
        _move_training(db, row, action_id, version)


def _move_training(db, row, action_id, version):
    db.execute(
        """UPDATE learning_lesson_presentation_consents SET action_id=%s,action_version=%s
        WHERE binding=%s AND action_id=%s AND action_version=%s AND id=%s""",
        (
            action_id,
            version,
            row["binding"],
            row["action_id"],
            row["action_version"],
            row["context"].get("consentId"),
        ),
    )
    db.execute(
        """UPDATE learning_lesson_presentations SET action_id=%s,action_version=%s,
        revision=revision+1 WHERE id=%s""",
        (action_id, version, row["id"]),
    )


def legacy_training_candidate(db, b):
    """Find a single orphan proven by the immediately following example request."""
    state = (b["snapshot"] or {}).get("state") or {}
    if (
        b["status"] not in {"ready", "waiting_input"}
        or not b["public_state"].get("actionId")
        or b["public_state"].get("questionId")
        or state.get("pending_question")
        or state.get("active_action")
    ):
        return None
    command = _row(
        db,
        """SELECT * FROM learning_mastery_commands WHERE binding=%s
        AND kind IN ('turn','help') ORDER BY created DESC,id DESC LIMIT 1""",
        (b["id"],),
    )
    if (
        not command
        or command["status"] != "confirmed"
        or command["payload"].get("purpose") != "example_task"
    ):
        return None
    grant = (command["payload"].get("lesson_grant") or {}).get("example") or {}
    ident = grant.get("presentationId")
    if not isinstance(ident, str):
        return None
    row = _get(db, ident)
    native_action = command["payload"].get("action_id")
    public_action = (
        mastery._public_id(b["id"], "action", native_action) if native_action else None
    )
    if (
        not row
        or not public_action
        or row["binding"] != b["id"]
        or row["context"].get("mode") != "training"
        or row["question_id"]
        or not (row["control"] or {}).get("open", True)
        or row["action_id"] != public_action
        or type(row["action_version"]) is not int
        or row["action_version"] + 1 != b["action_version"]
        or row["revision"] != grant.get("revision")
        or _observation(db, row)["status"] != "shown"
    ):
        return None
    replacement = db.execute(
        """SELECT 1 FROM learning_lesson_presentations WHERE binding=%s AND id<>%s
        AND (action_version=%s OR command=%s) LIMIT 1""",
        (b["id"], row["id"], b["action_version"], command["id"]),
    ).fetchone()
    if replacement:
        return None
    row["_grant"] = grant
    return row


def reconcile_training(db, actor, e, b):
    """Reauthorize an unambiguously linked legacy presentation on explicit recovery."""
    from .mastery_guard import visible

    row = legacy_training_candidate(db, b)
    if (
        not row
        or e["state"].get("attempt")
        or e["stage"] == "paused"
        or e["state"].get("meetingClosed")
        or e["state"].get("changeBoundary")
    ):
        return False
    work.check(visible(actor, e["id"]))
    manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
    work.check(
        assistance.goal_for(manifest, (b["snapshot"] or {}).get("state") or {})
        == row["goal"]
    )
    ctx = _unpack(row["context"])
    instance = tool_store.read(
        db,
        ctx,
        row["instance"],
        resolve=_resolver(actor, manifest, ctx),
        authorize=lambda *_: True,
    )
    work.check(
        instance["version"] == row["_grant"].get("version")
        and lesson_controls.read(db, row, instance)["open"]
    )
    if ctx.approved_template == "appsec.compare@1":
        consent = _row(
            db,
            """SELECT id FROM learning_lesson_presentation_consents
            WHERE id=%s AND binding=%s AND account_revision=%s AND decision='accept'""",
            (row["context"].get("consentId"), b["id"], actor.revision),
        )
        work.check(consent)
    _move_training(db, row, b["public_state"]["actionId"], b["action_version"])
    return True


def bind_question(
    db, binding, command, state, action_id, version, *, validate_only=False
):
    """Attach only the exact question returned by the originating native command."""
    question = state.get("pending_question") or {}
    ident = question.get("presentation_id")
    issued = db.execute(
        "SELECT id FROM learning_lesson_presentations WHERE binding=%s AND command=%s",
        (binding, command),
    ).fetchall()
    if question.get("question_id"):
        previous = _row(
            db,
            """SELECT p.*,b.snapshot FROM learning_lesson_presentations p
            JOIN learning_mastery_bindings b ON b.id=p.binding
            WHERE p.binding=%s AND p.question_id=%s""",
            (binding, question["question_id"]),
        )
        if previous:
            old_question = ((previous["snapshot"] or {}).get("state") or {}).get(
                "pending_question"
            ) or {}
            work.check(
                old_question.get("question_id") == question["question_id"]
                and action_id
                and question.get("presentation_id") in {None, previous["id"]}
            )
            if not validate_only:
                db.execute(
                    """UPDATE learning_lesson_presentation_consents SET action_id=%s,action_version=%s
                    WHERE binding=%s AND action_id=%s AND action_version=%s""",
                    (
                        action_id,
                        version,
                        binding,
                        previous["action_id"],
                        previous["action_version"],
                    ),
                )
                db.execute(
                    """UPDATE learning_lesson_presentations SET action_id=%s,action_version=%s
                              ,revision=revision+1 WHERE id=%s""",
                    (action_id, version, previous["id"]),
                )
            return
    if not ident:
        work.check(not (issued and question))
        if action_id and not question and not validate_only:
            db.execute(
                """UPDATE learning_lesson_presentations SET action_id=%s,action_version=%s
                          WHERE binding=%s AND command=%s AND action_id IS NULL
                          AND context->>'mode'='training'""",
                (action_id, version, binding, command),
            )
            if not issued and not state.get("active_action"):
                _carry_training(db, binding, state, action_id, version)
        return
    row = _get(db, ident)
    current = _row(
        db, "SELECT * FROM learning_mastery_bindings WHERE id=%s", (binding,)
    )
    if row and row["command"] != command:
        from .mastery_guard import _actor

        actor, enrollment = _actor(db, binding)
        _current(db, actor, enrollment["id"], ident, current["action_version"])
    work.check(
        row
        and row["binding"] == binding
        and (row["command"] == command or _previous_training(db, row, current))
        and action_id
        and question.get("question_id")
        and row["question_id"] is None
    )
    if row["context"].get("transition"):
        lesson_assessment.transition(db, binding, command, row, state)
    if not validate_only:
        db.execute(
            """UPDATE learning_lesson_presentations SET question_id=%s,action_id=%s,action_version=%s
                      WHERE id=%s""",
            (question["question_id"], action_id, version, ident),
        )


def meeting_boundary(db, binding, version):
    """Fence old clients while preserving the presentation, evidence and consent."""
    from . import mastery_transfer

    mastery_transfer.meeting_boundary(db, binding, version)
    db.execute(
        """UPDATE learning_lesson_presentation_consents SET action_version=%s
        WHERE binding=%s AND action_version=%s""",
        (version + 1, binding, version),
    )
    db.execute(
        """UPDATE learning_lesson_presentations SET action_version=%s,revision=revision+1
        WHERE binding=%s AND action_version=%s""",
        (version + 1, binding, version),
    )


def _observation(db, row):
    entries = db.execute(
        """SELECT receipt FROM learning_lesson_presentation_observations
                            WHERE presentation=%s ORDER BY sequence""",
        (row["id"],),
    ).fetchall()
    shown = set()
    last = None
    for (receipt,) in entries:
        last = receipt["kind"]
        if last in {"shown", "played"} and receipt["address"] == row["address"]:
            shown.update(receipt["parts"])
    return {
        "id": row["id"],
        "status": "interrupted"
        if last == "interrupted"
        else "unknown"
        if last == "unknown"
        else "shown"
        if set(row["parts"]) <= shown
        else "queued",
        "shownParts": sorted(shown),
        "nextSequence": len(entries),
    }


def shared_context(db, actor, eid, ident, revision):
    """Resolve an explicitly shared learner selection from the sole presentation cursor."""
    _e, b = mastery.binding(db, actor, eid)
    row, instance = _current(db, actor, eid, ident, b["action_version"])
    work.check(type(revision) is int and row["revision"] == revision)
    work.check(_observation(db, row)["status"] == "shown")
    control = lesson_controls.read(db, row, instance)
    selection = control["selection"]
    work.check(control["open"] and isinstance(selection, dict))
    latest = db.execute("""SELECT sequence,receipt FROM learning_lesson_presentation_observations
        WHERE presentation=%s AND jsonb_typeof(receipt->'selection')='object'
        ORDER BY sequence DESC LIMIT 1""", (ident,)).fetchone()
    work.check(latest and latest[1]["kind"] in {"shown", "played"}
               and latest[1].get("selection") == selection
               and latest[1].get("selectionRevision") == revision
               and latest[1].get("parts"))
    # A receipt for another panel does not revoke a shown selection. A later
    # interruption of the panel that showed it does revoke that evidence.
    interrupted = db.execute("""SELECT 1 FROM learning_lesson_presentation_observations
        WHERE presentation=%s AND sequence>%s
          AND receipt->>'kind' IN ('interrupted','unknown')
          AND (receipt->'parts') ?| %s LIMIT 1""",
        (ident, latest[0], latest[1]["parts"])).fetchone()
    work.check(not interrupted)
    data = instance["public"]["data"]
    result = {
        "resourceId": ident,
        "resourceVersion": instance["version"],
        "kind": data["kind"],
        "selection": selection,
        "presentationRevision": revision,
    }
    if data["kind"] == "case.events":
        event = next(
            (e for e in data["events"] if e["id"] == selection.get("event")), None
        )
        work.check(event)
        result["event"] = event
    else:
        times, positions = data["t"], data["x"]

        def value_at(t):
            for i, time in enumerate(times):
                if t == time:
                    return positions[i]
                if i and t < time:
                    return positions[i - 1] + (positions[i] - positions[i - 1]) * (
                        t - times[i - 1]
                    ) / (time - times[i - 1])
            raise Failure(409, "invalid_selection")

        if "time" in selection:
            selected = [selection["time"]]
        else:
            start, end = selection["interval"]
            selected = [start, *(t for t in times if start < t < end), end]
        result["points"] = [{"time": t, "position": value_at(t)} for t in selected]
        result.update(timeUnit="s", positionUnit="m")
    return result, {
        "presentationId": ident,
        "revision": revision,
        "version": instance["version"],
    }


def _observed_example(db, row, data):
    """Return the confirmed example separately from its latest cursor receipt."""
    last = db.execute(
        """SELECT receipt FROM learning_lesson_presentation_observations
        WHERE presentation=%s ORDER BY sequence DESC LIMIT 1""",
        (row["id"],),
    ).fetchone()
    work.check(last and last[0]["kind"] in {"shown", "played"} and last[0]["parts"])
    latest = {k: last[0][k] for k in ("kind", "address", "parts")}
    # The original address was fully confirmed by _observation. A later cursor
    # movement does not shrink the historically displayed example.
    address = _address(row["address"], data)
    if data["kind"] == "case.events":
        events = [event for event in data["events"] if event["id"] == address["event"]]
        return {**data, "events": events}, address, latest
    times, positions = data["t"], data["x"]

    def position(t):
        for i, time in enumerate(times):
            if t == time:
                return positions[i]
            if i and t < time:
                return positions[i - 1] + (positions[i] - positions[i - 1]) * (
                    t - times[i - 1]
                ) / (time - times[i - 1])
        raise Failure(409, "invalid_selection")

    if "time" in address:
        selected = [address["time"]]
    else:
        start, end = address["interval"]
        selected = [start, *(t for t in times if start < t < end), end]
    return (
        {**data, "t": selected, "x": [position(t) for t in selected]},
        address,
        latest,
    )


def example_context(db, actor, eid, ident, revision, capabilities):
    """Pin a displayed training example for an explicit request for a task."""
    from services.knowledge_library.auth import Failure as LibraryFailure

    from ..engine.deeptutor.guard import GuardDenied
    from . import mastery_guard

    e, b = mastery.binding(db, actor, eid)
    state = (b["snapshot"] or {}).get("state") or {}
    work.check(
        not e["state"].get("attempt")
        and not b["public_state"].get("questionId")
        and not state.get("pending_question")
        and not state.get("active_action")
    )
    row, instance = _current(db, actor, eid, ident, b["action_version"])
    work.check(
        type(revision) is int
        and row["revision"] == revision
        and row["context"].get("mode") == "training"
        and not row["question_id"]
        and _supports_presentation(
            row, set(capabilities or ()) & _unpack(row["context"]).capabilities
        )
        and _observation(db, row)["status"] == "shown"
        and lesson_controls.read(db, row, instance)["open"]
    )
    ref = instance["public"]["source"]
    manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
    matches = [
        p
        for p in manifest["placements"].values()
        if p["goal"] == row["goal"]
        and p["purpose"] == "teach"
        and not p["assists"]
        and p["role"] in {"demonstrate", "example", "practice"}
        and p["resource"]["collectionId"] + ":" + p["resource"]["objectId"] == ref["id"]
        and p["resource"]["revision"] == ref["revision"]
    ]
    work.check(matches)
    placement = min(matches, key=digest)
    try:
        mastery_guard._check_placements(actor, {digest(placement): placement})
    except (GuardDenied, LibraryFailure) as exc:
        raise Failure(403, "action_denied") from exc
    observation = _observation(db, row)
    data, address, latest = _observed_example(db, row, instance["public"]["data"])
    return {
        "presentationId": ident,
        "resourceId": ident,
        "resourceVersion": instance["version"],
        "kind": instance["public"]["data"]["kind"],
        "data": data,
        "address": address,
        "lastObservation": latest,
        "lastShownParts": latest["parts"],
        "template": instance["public"]["template"],
        "shownParts": observation["shownParts"],
        "panels": [
            t["quantity"] for t in instance["public"]["tools"] if t["tool"] == "plot@1"
        ],
    }, {
        "presentationId": ident,
        "revision": revision,
        "version": instance["version"],
        "sourceKey": "lesson:" + digest(placement),
        "sourcePlacement": placement,
    }


def check_example_context(db, actor, eid, grant, capabilities):
    context, current = example_context(
        db, actor, eid, grant["presentationId"], grant["revision"], capabilities
    )
    work.check(current == grant)
    return context


def check_shared_context(db, actor, eid, grant):
    context, current = shared_context(
        db, actor, eid, grant["presentationId"], grant["revision"]
    )
    work.check(current == grant)
    return context


def _current(db, actor, eid, ident, version):
    from . import mastery_transfer
    from .mastery_guard import visible

    work.check(visible(actor, eid))
    e, b = mastery.binding(db, actor, eid)
    row = _get(db, ident)
    if row and row["binding"] != b["id"] and mastery_transfer.inherited(db, b["id"], ident, version):
        origin_binding, origin_version = row["binding"], row["action_version"]
        row = {**row, "binding": b["id"], "action_version": version,
               "origin_binding": origin_binding, "origin_version": origin_version}
    question = ((b["snapshot"] or {}).get("state") or {}).get("pending_question") or {}
    work.check(
        row
        and row["binding"] == b["id"]
        and row["action_version"] == version == b["action_version"]
        and row["action_id"] == b["public_state"].get("actionId")
        and (
            not row["question_id"]
            or (
                row["question_id"] == question.get("question_id")
                and question.get("presentation_id") in {None, ident}
            )
        )
        and e["stage"] != "paused"
        and not e["state"].get("meetingClosed")
        and not e["state"].get("changeBoundary")
    )
    manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
    work.check(
        assistance.goal_for(manifest, (b["snapshot"] or {}).get("state", {}))
        == row["goal"]
    )
    ctx = _unpack(row["context"])
    resolver = _resolver(actor, manifest, ctx)
    if ctx.mode == "assessment":
        work.check(e["state"].get("attempt"))
        attempt = _row(
            db,
            "SELECT * FROM learning_attempts WHERE id=%s AND enrollment=%s AND NOT closed",
            (e["state"]["attempt"], eid),
        )
        converted = False
        if attempt and attempt["mode"] == "training" and attempt["context"].get("previousMode") == "assessment":
            from . import training_consent

            converted = training_consent.allowed(db, actor, b, attempt)
        work.check(
            attempt
            # Delivered help changes the affected criterion's evidence, not
            # the admission or visibility of the remaining work.
            and (attempt["mode"] == "assessment" or converted)
            and attempt["evaluation_ref"] == ctx.evaluation_ref
            and attempt["id"] == row["context"].get("attemptId")
            and attempt["context"].get("binding") == b["id"]
            and attempt["context"].get("goal") == row["goal"]
            and row["criterion"] in attempt["criteria"]
        )
    if ctx.approved_template == "appsec.compare@1":
        consent = _row(
            db,
            """SELECT id FROM learning_lesson_presentation_consents
            WHERE id=%s AND binding=%s AND account_revision=%s AND decision='accept'""",
            (row["context"].get("consentId"), row.get("origin_binding", b["id"]), actor.revision),
        )
        work.check(consent)
    instance = tool_store.read(
        db, ctx, row["instance"], resolve=resolver, authorize=lambda *_: True
    )
    return row, instance


def view(db, actor, eid):
    from . import mastery_transfer

    e, b = mastery.binding(db, actor, eid)
    rows = [(ident,) for ident in mastery_transfer.current_presentations(db, b)]
    result = []
    for (ident,) in rows:
        candidate = _get(db, ident)
        # Historical unbound assessment proposals have no authorized work.
        # They remain private and never become a learner presentation.
        if candidate["context"].get("mode") == "assessment" and (
            not candidate["question_id"] or not candidate["context"].get("attemptId")
        ):
            continue
        row, instance = _current(db, actor, eid, ident, b["action_version"])
        title = row["context"].get("sourceTitle")
        if not title:
            e = work.one(
                db, "SELECT edition_id FROM learning_enrollments WHERE id=%s", (eid,)
            )
            manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
            title = _source_title(
                actor, manifest, _unpack(row["context"]), instance["public"]["source"]
            )
        consent = None
        if instance["public"]["template"] == "appsec.timeline@1":
            old = db.execute(
                """SELECT decision FROM learning_lesson_presentation_consents
                WHERE binding=%s AND action_id=%s AND action_version=%s AND account_revision=%s AND source=%s""",
                (
                    row.get("origin_binding", b["id"]),
                    row["action_id"],
                    row.get("origin_version", b["action_version"]),
                    actor.revision,
                    Jsonb(instance["public"]["source"]),
                ),
            ).fetchone()
            consent = (
                {"accept": "accepted", "decline": "declined"}[old[0]]
                if old
                else "available"
            )
        result.append(
            {
                **_observation(db, row),
                "canRequestExampleTask": bool(
                    row["context"].get("mode") == "training"
                    and not row["question_id"]
                    and not e["state"].get("attempt")
                    and not b["public_state"].get("questionId")
                    and not ((b["snapshot"] or {}).get("state") or {}).get(
                        "active_action"
                    )
                    and not ((b["snapshot"] or {}).get("state") or {}).get(
                        "pending_question"
                    )
                    and lesson_controls.read(db, row, instance)["open"]
                    and _observation(db, row)["status"] == "shown"
                    and b["status"] in {"ready", "waiting_input", "rejected"}
                ),
                "version": instance["version"],
                "sourceTitle": title,
                "actionId": row["action_id"],
                "requiredParts": row["parts"],
                "address": row["address"],
                "public": instance["public"],
                "revision": row["revision"],
                "control": lesson_controls.read(db, row, instance),
                "consent": consent,
            }
        )
    return result


def consent(db, actor, eid, version, data):
    _, binding = mastery.binding(db, actor, eid, lock=True)
    row, instance = _current(db, actor, eid, data["presentationId"], version)
    work.check(
        data["generation"] == binding["generation"]
        and data["actionId"] == row["action_id"]
        and data["presentationVersion"] == instance["version"]
        and data["revision"] == row["revision"]
        and instance["public"]["template"] == "appsec.timeline@1"
    )
    db.execute(
        """INSERT INTO learning_lesson_presentation_consents
        (id,binding,action_id,action_version,account_revision,source,decision) VALUES(%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(binding,action_id,action_version,account_revision,source)
        DO UPDATE SET decision=EXCLUDED.decision""",
        (
            uid(),
            row["binding"],
            row["action_id"],
            version,
            actor.revision,
            Jsonb(instance["public"]["source"]),
            data["decision"],
        ),
    )
    return {"resourceId": row["id"], "version": version, "state": "confirmed"}


def control(db, actor, eid, version, data, key):
    _, binding = mastery.binding(db, actor, eid, lock=True)
    row, instance = _current(db, actor, eid, data["presentationId"], version)
    work.check(
        data["generation"] == binding["generation"]
        and data["actionId"] == row["action_id"]
        and data["presentationVersion"] == instance["version"]
    )
    declared = data.get("toolCapabilities") or []
    work.check(
        isinstance(declared, list)
        and all(isinstance(c, str) for c in declared)
        and len(set(declared)) == len(declared)
        and set(declared) <= DEVICE_CAPABILITIES
    )
    available = set(declared) & _unpack(row["context"]).capabilities
    action = data["control"]
    kind = action.get("type")
    if kind in {"seek", "step", "reset"}:
        work.check(available & {"manual-frames", "motion.time"})
    elif kind == "select":
        needed = (
            "input.interval"
            if instance["public"]["data"]["kind"] == "motion.linear"
            else "input.event"
        )
        work.check(needed in available)
    elif kind in {"play", "rate"} or (kind == "device" and action.get("motion")):
        work.check("motion.time" in available)
    elif kind == "take_control":
        work.check(available)
    result = lesson_controls.learner(
        db, row, instance, data["revision"], key, data["control"]
    )
    return {
        "resourceId": row["id"],
        "version": result["revision"],
        "state": "confirmed",
    }


def observe(db, actor, eid, version, data):
    _, binding = mastery.binding(db, actor, eid, lock=True)
    row, instance = _current(db, actor, eid, data["presentationId"], version)
    locked = _row(
        db,
        "SELECT * FROM learning_lesson_presentations WHERE id=%s FOR UPDATE",
        (row["id"],),
    )
    work.check(locked and locked["revision"] == row["revision"])
    row = locked
    control_state = lesson_controls.read(db, row, instance)
    work.check(
        data["generation"] == binding["generation"]
        and data["actionId"] == row["action_id"]
        and data["presentationVersion"] == instance["version"]
        and data["revision"] == row["revision"]
    )
    receipt = data["receipt"]
    work.check(
        isinstance(receipt, dict)
        and {"kind", "parts", "address"}
        <= set(receipt)
        <= {"kind", "parts", "address", "markIds", "selection"}
        and receipt["kind"] in {"shown", "played", "interrupted", "unknown"}
        and isinstance(receipt["parts"], list)
        and (receipt["parts"] or receipt.get("markIds"))
        and all(isinstance(p, str) for p in receipt["parts"])
        and len(set(receipt["parts"])) == len(receipt["parts"])
        and set(receipt["parts"]) <= set(row["parts"])
        and set(receipt["parts"]) <= set(control_state["parts"])
        and control_state["open"]
        and receipt["address"] == control_state["address"]
    )
    declared = data.get("toolCapabilities") or []
    work.check(
        isinstance(declared, list)
        and all(isinstance(c, str) for c in declared)
        and len(set(declared)) == len(declared)
        and set(declared) <= DEVICE_CAPABILITIES
    )
    available = set(declared) & _unpack(row["context"]).capabilities
    if receipt["kind"] in {"shown", "played"}:
        required = {
            "ruler": {"numeric-position"},
            "position": {"static-plot"},
            "distance": {"static-plot"},
            "timeline": {"text-view"},
            "before": {"case.view"},
            "after": {"case.view"},
        }
        work.check(all(required[part] & available for part in receipt["parts"]))
        if receipt.get("markIds"):
            work.check(
                available
                & {"numeric-position", "static-plot", "text-view", "case.view"}
            )
    marks = lesson_controls.delivered_marks(row, receipt.get("markIds", []))
    if marks:
        work.check(receipt["kind"] in {"shown", "played"})
        _uncertain_marks(db, actor, eid, row)
    _address(receipt["address"], instance["public"]["data"])
    selection = receipt.get("selection")
    if selection is not None:
        work.check(receipt["kind"] in {"shown", "played"} and receipt["parts"]
                   and control_state["controller"] == "learner"
                   and selection == control_state["selection"])
        _address(selection, instance["public"]["data"])
    seq = data["sequence"]
    work.check(type(seq) is int and seq >= 0)
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,49))", (row["id"],))
    old = db.execute(
        """SELECT fingerprint FROM learning_lesson_presentation_observations
                      WHERE presentation=%s AND sequence=%s""",
        (row["id"], seq),
    ).fetchone()
    fp = digest(receipt)
    if old:
        if old[0] != fp:
            raise Failure(409, "key_conflict")
    else:
        last = db.execute(
            "SELECT max(sequence) FROM learning_lesson_presentation_observations WHERE presentation=%s",
            (row["id"],),
        ).fetchone()[0]
        work.check(seq == (last + 1 if last is not None else 0))
        db.execute(
            """INSERT INTO learning_lesson_presentation_observations VALUES(%s,%s,%s,%s,now())""",
            (row["id"], seq, fp, Jsonb({**receipt, **({"selectionRevision": row["revision"]} if selection is not None else {})})),
        )
        if receipt["address"] == row["address"] and receipt["parts"]:
            tools = instance["public"]["tools"]
            clock = [t["id"] for t in tools if t["tool"] == "time-control@1"]
            mapping = {
                "ruler": clock + [t["id"] for t in tools if t["tool"] == "ruler@1"],
                "position": clock
                + [
                    t["id"]
                    for t in tools
                    if t["tool"] == "plot@1" and t.get("quantity") == "position"
                ],
                "distance": clock
                + [
                    t["id"]
                    for t in tools
                    if t["tool"] == "plot@1" and t.get("quantity") == "distance"
                ],
                "timeline": [t["id"] for t in tools if t["tool"] == "timeline@1"],
                "before": ["before"],
                "after": ["after"],
            }
            tools = sorted({t for p in receipt["parts"] for t in mapping[p]})
            kind = receipt["kind"] if receipt["kind"] != "played" else "shown"
            tool_store.observe(
                db,
                _unpack(row["context"]),
                row["instance"],
                str(seq),
                {"kind": kind, "tools": tools},
                resolve=_resolver(
                    actor,
                    publication.edition(db, actor, _unpack(row["context"]).edition)[
                        "manifest"
                    ],
                    _unpack(row["context"]),
                ),
                authorize=lambda *_: True,
            )
    return _observation(db, row)


def _uncertain_marks(db, actor, eid, row):
    """A teacher mark can reveal an answer. Its criterion mapping is unknown."""
    e, _ = mastery.binding(db, actor, eid)
    if not e["state"].get("attempt"):
        return
    attempt = work.active(db, e, e["state"]["attempt"])
    if (
        attempt["context"].get("binding") == row["binding"]
        and attempt["context"].get("goal") == row["goal"]
        and row["criterion"] in attempt["criteria"]
    ):
        work.uncertain_assist(db, attempt, {row["criterion"]})


def reconcile_marks(db, actor, eid, attempt):
    """A lost display receipt cannot establish independent work."""
    rows = db.execute(
        """SELECT DISTINCT p.id FROM learning_lesson_presentations p
        JOIN learning_lesson_control_commands c ON c.presentation=p.id
        WHERE p.binding=%s AND p.context->>'attemptId'=%s
        AND jsonb_array_length(COALESCE(c.result->'teacherMarks','[]'::jsonb))>0""",
        (attempt["context"].get("binding"), attempt["id"]),
    ).fetchall()
    for (ident,) in rows:
        row = _get(db, ident)
        if row["criterion"] in attempt["criteria"]:
            work.uncertain_assist(db, attempt, {row["criterion"]})


def question_deferred(db, e, b):
    """Keep dependent text private until its linked surface has been shown."""
    from . import mastery_transfer

    attempt = e["state"].get("attempt")
    question = ((b["snapshot"] or {}).get("state") or {}).get("pending_question") or {}
    if not b["public_state"].get("questionId"):
        return False
    for ident in mastery_transfer.current_presentations(db, b):
        row = _get(db, ident)
        linked = row and (attempt and row["context"].get("attemptId") == attempt
                          or row["question_id"] and row["question_id"] == question.get("question_id"))
        if linked and _observation(db, row)["status"] != "shown":
            return True
    return False


def ready(db, actor, eid, version, action, capabilities=None):
    """No submission until all required presentation parts have delivery evidence."""
    e, b = mastery.binding(db, actor, eid)
    from . import mastery_transfer

    rows = [(ident,) for ident in mastery_transfer.current_presentations(db, b)]
    if e["state"].get("attempt"):
        attempt = work.active(db, e, e["state"]["attempt"])
        if attempt["mode"] == "assessment" and not rows:
            return False
    for (ident,) in rows:
        row, _ = _current(db, actor, eid, ident, version)
        ctx = _unpack(row["context"])
        if not _supports_presentation(row, set(capabilities or ()) & ctx.capabilities):
            return False
        if _observation(db, row)["status"] != "shown":
            return False
        if ctx.mode == "assessment":
            if e["state"].get("attempt"):
                attempt = work.active(db, e, e["state"]["attempt"])
                if attempt["mode"] == "training" and attempt["context"].get("previousMode") == "assessment":
                    continue  # _current already checked the scoped training consent.
            e, _b = mastery.binding(db, actor, eid)
            manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
            if not lesson_assessment.fresh_candidate(
                db,
                actor,
                manifest["placements"][ctx.evaluation_ref],
                exclude=row["instance"],
            ):
                return False
            if not tool_store.independent(
                db,
                ctx,
                row["instance"],
                resolve=_resolver(actor, manifest, ctx),
                authorize=lambda *_: True,
            ):
                return False
    return True
