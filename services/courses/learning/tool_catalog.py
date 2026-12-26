"""Versioned, declarative lesson tools. Only server-owned rules execute here.

The caller supplies a trusted task context and a Library resolver. Model
proposals contain component names, links and data references only.
"""

import re
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from math import isfinite

from ..contracts import Failure
from ..storage import digest
from . import motion


def _check(value, reason="invalid_composition"):
    if not value:
        raise Failure(422, reason)


@dataclass(frozen=True)
class Port:
    type: str
    owner: str


@dataclass(frozen=True)
class Tool:
    inputs: dict
    outputs: dict
    actions: frozenset
    capability: str
    alternative: str | None = None


def port(type_, owner="system"):
    return Port(type_, owner)


# Ports describe semantic values, including their units and writer. Work
# inputs are never link destinations and have no linkable outputs.
TOOLS = {
    "time-control@1": Tool(
        {},
        {"time": port("model.seconds", "learner")},
        frozenset({"seek", "step", "play"}),
        "motion.time",
        "manual-frames",
    ),
    "ruler@1": Tool(
        {"time": port("model.seconds")},
        {},
        frozenset({"read-position"}),
        "motion.ruler",
        "numeric-position",
    ),
    "plot@1": Tool(
        {"time": port("model.seconds"), "highlight": port("model.interval")},
        {},
        frozenset({"read-graph", "show-interval"}),
        "motion.plot",
        "static-plot",
    ),
    "interval@1": Tool(
        {},
        {"bounds": port("model.interval", "learner")},
        frozenset({"select-interval"}),
        "input.interval",
    ),
    "timeline@1": Tool(
        {},
        {"event": port("case.eventId", "learner")},
        frozenset({"select-event"}),
        "input.event",
    ),
    "case-view@1": Tool(
        {"event": port("case.eventId")},
        {},
        frozenset({"compare-view"}),
        "case.view",
        "text-view",
    ),
    "worksheet@1": Tool(
        {"input": port("work.text", "learner")},
        {
            "row": port("work.row", "learner"),
            "expression": port("work.expression", "learner"),
        },
        frozenset({"write-work"}),
        "input.text",
    ),
    "response@1": Tool(
        {"input": port("work.text", "learner")},
        {
            "statement": port("work.statement", "learner"),
            "valueWithUnit": port("work.valueWithUnit", "learner"),
        },
        frozenset({"write-work"}),
        "input.text",
    ),
}


@dataclass(frozen=True)
class Template:
    kind: str
    actions: frozenset
    required_links: frozenset
    mode: str
    rule: str


# Links use local component names. A template is a reviewed semantic
# contract. Other names can be used for additional compatible components.
TEMPLATES = {
    "appsec.timeline@1": Template(
        "case.events",
        frozenset({"select-event", "compare-view", "write-work"}),
        frozenset({("history.event", "before.event", "case.eventId")}),
        "training",
        "case.hand-off@1",
    ),
    "appsec.compare@1": Template(
        "case.events",
        frozenset({"select-event", "compare-view", "write-work"}),
        frozenset(
            {
                ("history.event", "before.event", "case.eventId"),
                ("history.event", "after.event", "case.eventId"),
            }
        ),
        "training",
        "case.hand-off@1",
    ),
    "physics.ruler@1": Template(
        "motion.linear",
        frozenset({"seek", "read-position", "select-interval", "write-work"}),
        frozenset({("clock.time", "cart.time", "model.seconds")}),
        "training",
        "motion.linear@1",
    ),
    "physics.compare@1": Template(
        "motion.linear",
        frozenset({"seek", "read-graph", "select-interval", "write-work"}),
        frozenset(
            {
                ("clock.time", "x.time", "model.seconds"),
                ("clock.time", "s.time", "model.seconds"),
                ("span.bounds", "x.highlight", "model.interval"),
                ("span.bounds", "s.highlight", "model.interval"),
            }
        ),
        "training",
        "motion.linear@1",
    ),
}

COMPONENTS = {
    "appsec.timeline@1": {
        "history": "timeline@1",
        "before": "case-view@1",
        "rule": "worksheet@1",
        "defence": "response@1",
    },
    "appsec.compare@1": {
        "history": "timeline@1",
        "before": "case-view@1",
        "after": "case-view@1",
        "rule": "worksheet@1",
        "defence": "response@1",
    },
    "physics.ruler@1": {
        "clock": "time-control@1",
        "cart": "ruler@1",
        "span": "interval@1",
        "answer": "response@1",
    },
    "physics.compare@1": {
        "clock": "time-control@1",
        "x": "plot@1",
        "s": "plot@1",
        "span": "interval@1",
        "calculation": "worksheet@1",
        "defence": "response@1",
    },
}
SUBMISSIONS = {
    "appsec.timeline@1": {"rule.row", "defence.statement"},
    "appsec.compare@1": {"rule.row", "defence.statement"},
    "physics.ruler@1": {"span.bounds", "answer.valueWithUnit"},
    "physics.compare@1": {"span.bounds", "calculation.expression", "defence.statement"},
}


@dataclass(frozen=True)
class Context:
    """Trusted server policy, never deserialized from a model proposal."""

    owner: tuple
    enrollment: str
    generation: int
    edition: str
    task: str
    criterion: str
    mode: str
    capabilities: frozenset
    allowed_tools: frozenset
    accepted_training: bool = False
    approved_template: str | None = None
    max_tools: int = 12
    max_links: int = 16
    max_bytes: int = 64_000
    budget: int = 0
    private_source: bool = False
    evaluation_ref: str | None = None
    publisher: bool = False


def _split(endpoint):
    _check(isinstance(endpoint, str) and endpoint.count(".") == 1, "invalid_link")
    return endpoint.split(".")


def _available(tool, capabilities, action=None):
    if tool.capability in capabilities:
        return action is None or action in tool.actions
    if tool.alternative and tool.alternative in capabilities:
        # Manual frames have no automatic playback.
        return action != "play" and (action is None or action in tool.actions)
    return False


def _actions(tool, capabilities):
    return sorted(
        action for action in tool.actions if _available(tool, capabilities, action)
    )


def project_capabilities(public, capabilities):
    """Device capabilities can change without changing the pinned composition."""
    return {
        **public,
        "capabilities": {
            t["id"]: _actions(TOOLS[t["tool"]], capabilities) for t in public["tools"]
        },
    }


def all_capabilities():
    return frozenset(
        c for t in TOOLS.values() for c in (t.capability, t.alternative) if c
    )


def supports(template, capabilities):
    definition = TEMPLATES[template]
    tools = [TOOLS[name] for name in COMPONENTS[template].values()]
    return all(
        _available(tool, capabilities) for tool in tools
    ) and definition.actions <= {
        action for tool in tools for action in _actions(tool, capabilities)
    }


def _motion_source(source):
    _check(
        set(source) == {"kind", "units", "t", "x"} and source["units"] == ["s", "m"],
        "invalid_source",
    )
    t, x = source["t"], source["x"]
    _check(
        isinstance(t, list)
        and isinstance(x, list)
        and 2 <= len(t) <= 100
        and len(t) == len(x)
        and all(
            type(v) in (int, float) and abs(v) <= 10**12 and isfinite(v)
            for v in [*t, *x]
        )
        and t[0] == 0
        and all(a < b for a, b in pairwise(t)),
        "invalid_source",
    )
    values = motion.model(source)

    # Translation of the coordinate origin or visual labels does not make
    # previously presented movement a fresh task.
    def deltas(values):
        return [str(Fraction(str(b)) - Fraction(str(a))) for a, b in pairwise(values)]

    semantic = ["motion.linear@1", deltas(t), deltas(x)]
    return values, digest(semantic)


def _case_source(source):
    if source.get("timeBase") == "sequence":
        _check(
            set(source) == {"kind", "timeBase", "events"}
            and isinstance(source["events"], list)
            and 2 <= len(source["events"]) <= 100,
            "invalid_source",
        )
        events = source["events"]
        _check(
            all(
                isinstance(e, dict)
                and set(e) == {"id", "time", "label"}
                and isinstance(e["id"], str)
                and e["id"] in {"create", "exit", "other", "online", "return"}
                and e["time"] == f"{i:02d}"
                and isinstance(e["label"], str)
                and 0 < len(e["label"]) <= 500
                and e["label"].isprintable()
                and "<" not in e["label"]
                for i, e in enumerate(events, 1)
            ),
            "invalid_source",
        )
        _check(
            [e["id"] for e in events]
            in (
                ["create", "exit", "other", "return"],
                ["create", "exit", "other", "online", "return"],
            ),
            "incomplete_sequence",
        )
        return {"eventIds": [e["id"] for e in events]}, digest(
            ["case.sequence@1", events]
        )
    _check(
        set(source) == {"kind", "timeBase", "events"}
        and source["timeBase"] == "local-clock"
        and isinstance(source["events"], list)
        and 2 <= len(source["events"]) <= 100,
        "invalid_source",
    )
    events = source["events"]
    _check(
        all(
            isinstance(e, dict)
            and set(e) == {"id", "time", "label"}
            and isinstance(e["id"], str)
            and e["id"]
            and isinstance(e["label"], str)
            and 0 < len(e["label"]) <= 500
            and e["label"].isprintable()
            and "<" not in e["label"]
            and isinstance(e["time"], str)
            and len(e["time"]) == 5
            and re.fullmatch(r"[0-9]{2}:[0-9]{2}", e["time"])
            and int(e["time"][:2]) < 24
            and int(e["time"][3:]) < 60
            for e in events
        ),
        "invalid_source",
    )
    _check(
        len({e["id"] for e in events}) == len(events)
        and all(a["time"] < b["time"] for a, b in pairwise(events)),
        "invalid_source",
    )
    # The reviewed hand-off rule requires the full causal sequence.
    _check(
        [e["id"] for e in events] == ["create", "exit", "other", "online", "return"],
        "incomplete_sequence",
    )
    return {"eventIds": [e["id"] for e in events]}, digest(
        ["case.hand-off@1", [e["id"] for e in events]]
    )


def _json_value(value):
    if isinstance(value, Fraction):
        return {"numerator": value.numerator, "denominator": value.denominator}
    if isinstance(value, (tuple, list)):
        return [_json_value(v) for v in value]
    if isinstance(value, dict):
        return {k: _json_value(v) for k, v in value.items()}
    return value


def validate_source(ref, source):
    _check(
        isinstance(ref, dict)
        and set(ref) == {"id", "revision", "digest"}
        and isinstance(ref["id"], str)
        and ref["id"]
        and type(ref["revision"]) is int
        and ref["revision"] > 0
        and ref["digest"] == digest(source),
        "source_mismatch",
    )
    _check(
        isinstance(source, dict)
        and isinstance(source.get("kind"), str)
        and source["kind"] in {"case.events", "motion.linear"},
        "invalid_source",
    )
    if source["kind"] == "motion.linear":
        return _motion_source(source)
    from .tool_sources import canonical_case_semantic

    public, semantic = _case_source(source)
    return public, canonical_case_semantic(ref, source, semantic)


def _tools(spec, template, context):
    items, links = spec["tools"], spec["links"]
    _check(
        isinstance(items, list)
        and 0 < len(items) <= context.max_tools
        and isinstance(links, list)
        and len(links) <= context.max_links,
        "composition_limit",
    )
    tools, actions = {}, set()
    for item in items:
        _check(
            isinstance(item, dict)
            and set(item) <= {"id", "tool", "state", "input", "quantity", "axisOf"}
            and isinstance(item.get("id"), str)
            and re.fullmatch(r"[a-z][a-z0-9_]{0,31}", item["id"])
            and item["id"] not in tools
            and isinstance(item.get("tool"), str)
            and item["tool"] in TOOLS,
            "unknown_tool",
        )
        tool = TOOLS[item["tool"]]
        _check(item["tool"] in context.allowed_tools, "tool_denied")
        _check(_available(tool, context.capabilities), "input_unavailable")
        kind = item["tool"]
        domain = (
            {
                "time-control@1",
                "ruler@1",
                "plot@1",
                "interval@1",
                "worksheet@1",
                "response@1",
            }
            if template.kind == "motion.linear"
            else {"timeline@1", "case-view@1", "worksheet@1", "response@1"}
        )
        _check(kind in domain, "source_mismatch")
        allowed = {
            "case-view@1": {"state": {"with-thumbnail", "neutral"}},
            "worksheet@1": {"input": {"row", "expression"}},
            "response@1": {"input": {"speech-or-text", "number-and-unit"}},
            "plot@1": {"quantity": {"position", "distance"}},
            "ruler@1": {"quantity": {"position"}},
            "interval@1": {"input": {"two-bounds"}},
        }.get(kind, {})
        for field in set(item) - {"id", "tool", "axisOf"}:
            _check(
                field in allowed
                and isinstance(item[field], str)
                and item[field] in allowed[field],
                "invalid_parameter",
            )
        if kind == "case-view@1":
            _check(
                item.get("state") in {"with-thumbnail", "neutral"}, "invalid_parameter"
            )
            if item["state"] == "with-thumbnail":
                _check(
                    context.mode == "training" and context.accepted_training,
                    "help_denied",
                )
        if kind in {"plot@1", "ruler@1"}:
            _check("quantity" in item, "invalid_parameter")
        if kind in {"worksheet@1", "response@1", "interval@1"}:
            _check("input" in item, "invalid_parameter")
        if "axisOf" in item:
            _check(
                kind == "interval@1" and isinstance(item["axisOf"], str),
                "invalid_parameter",
            )
        tools[item["id"]] = (item, tool)
        actions.update(_actions(tool, context.capabilities))
    _check(template.actions <= actions, "missing_action")
    writers, edges, declared = set(), {k: set() for k in tools}, set()
    for link in links:
        _check(
            isinstance(link, dict) and set(link) == {"from", "to", "type"},
            "invalid_link",
        )
        a, out = _split(link["from"])
        b, inp = _split(link["to"])
        _check(
            a in tools
            and b in tools
            and out in tools[a][1].outputs
            and inp in tools[b][1].inputs,
            "invalid_link",
        )
        src, dst = tools[a][1].outputs[out], tools[b][1].inputs[inp]
        _check(
            src.type == dst.type == link["type"]
            and dst.owner == "system"
            and link["to"] not in writers,
            "incompatible_link",
        )
        writers.add(link["to"])
        edges[a].add(b)
        declared.add((link["from"], link["to"], link["type"]))
    _check(template.required_links <= declared, "missing_link")
    for ident, (item, tool) in tools.items():
        if "axisOf" in item:
            target = item["axisOf"]
            _check(
                target in tools and tools[target][0]["tool"] == "plot@1", "invalid_axis"
            )
        for name, p in tool.inputs.items():
            if p.owner == "system":
                _check(ident + "." + name in writers, "missing_link")
    visiting, done = set(), set()

    def visit(node):
        _check(node not in visiting, "cycle")
        if node in done:
            return
        visiting.add(node)
        for child in edges[node]:
            visit(child)
        visiting.remove(node)
        done.add(node)

    for node in tools:
        visit(node)
    submission = spec["submission"]
    _check(
        isinstance(submission, list)
        and all(isinstance(s, str) for s in submission)
        and len(submission) == len(set(submission))
        and submission,
        "invalid_submission",
    )
    for endpoint in submission:
        ident, name = _split(endpoint)
        _check(ident in tools and name in tools[ident][1].outputs, "invalid_submission")
        output = tools[ident][1].outputs[name]
        _check(
            output.owner == "learner"
            and output.type.startswith("work.")
            or output.owner == "learner"
            and output.type == "model.interval",
            "invalid_submission",
        )
    return tools


def compile(source_ref, source, spec, context, *, seen=()):
    """Compile an approved declarative proposal into separate public/private data."""
    _check(
        isinstance(spec, dict)
        and {"id", "source", "mode", "tools", "links", "submission"}
        <= set(spec)
        <= {
            "id",
            "source",
            "mode",
            "tools",
            "links",
            "submission",
            "selection",
            "requires",
        },
        "invalid_composition",
    )
    _check(
        len(str(spec).encode()) + len(str(source).encode()) <= context.max_bytes,
        "composition_limit",
    )
    values, semantic = validate_source(source_ref, source)
    _check(isinstance(spec["id"], str), "template_mismatch")
    template = TEMPLATES.get(spec["id"])
    _check(
        template
        and spec["source"] == source_ref["id"]
        and isinstance(spec["mode"], str)
        and spec["mode"] in {"training", "assessment"}
        and spec["mode"] == context.mode,
        "template_mismatch",
    )
    _check(template.kind == source["kind"], "source_mismatch")
    if context.mode == "assessment":
        _check(
            context.approved_template == spec["id"] and context.evaluation_ref,
            "assessment_not_approved",
        )
        _check(not spec.get("selection"), "help_denied")
        _check(semantic not in seen, "fresh_task_required")
    elif spec["id"] == "appsec.compare@1":
        _check(
            spec.get("requires") == "accepted-training" and context.accepted_training,
            "training_consent_required",
        )
    if "requires" in spec:
        _check(
            spec["id"] == "appsec.compare@1"
            and spec["requires"] == "accepted-training"
            and context.mode == "training",
            "invalid_parameter",
        )
    tools = _tools(spec, template, context)
    core = COMPONENTS[spec["id"]]
    _check(
        all(k in tools and tools[k][0]["tool"] == v for k, v in core.items()),
        "missing_component",
    )
    _check(set(spec["submission"]) == SUBMISSIONS[spec["id"]], "invalid_submission")
    if spec["id"] == "appsec.timeline@1":
        _check(
            tools["before"][0]["state"] == "neutral"
            and tools["rule"][0]["input"] == "row"
            and tools["defence"][0]["input"] == "speech-or-text",
            "invalid_parameter",
        )
    elif spec["id"] == "appsec.compare@1":
        _check(
            tools["before"][0]["state"]
            == ("with-thumbnail" if context.mode == "training" else "neutral")
            and tools["after"][0]["state"] == "neutral"
            and tools["rule"][0]["input"] == "row"
            and tools["defence"][0]["input"] == "speech-or-text",
            "invalid_parameter",
        )
    elif spec["id"] == "physics.compare@1":
        _check(
            tools["x"][0]["quantity"] == "position"
            and tools["s"][0]["quantity"] == "distance"
            and tools["span"][0].get("axisOf") == "x"
            and tools["calculation"][0]["input"] == "expression"
            and tools["defence"][0]["input"] == "speech-or-text",
            "invalid_parameter",
        )
    else:
        _check(
            tools["cart"][0]["quantity"] == "position"
            and tools["answer"][0]["input"] == "number-and-unit",
            "invalid_parameter",
        )
    if context.mode == "assessment":
        _check(set(tools) == set(core), "help_denied")
    selection = spec.get("selection")
    if selection is not None:
        _check(isinstance(selection, dict), "invalid_selection")
        if source["kind"] == "case.events":
            _check(
                set(selection) == {"event"}
                and selection["event"] in values["eventIds"],
                "invalid_selection",
            )
        else:
            _check(
                set(selection) == {"time"}
                and type(selection["time"]) in (int, float)
                and 0 <= selection["time"] <= source["t"][-1]
                and isfinite(selection["time"]),
                "invalid_selection",
            )
    # No answer, derived slope, model code, private work or evaluation key
    # enters the open projection. Labels come from the authorized source.
    public_source = (
        {
            "kind": "motion.linear",
            "units": source["units"],
            "t": source["t"],
            "x": source["x"],
        }
        if source["kind"] == "motion.linear"
        else {
            "kind": "case.events",
            "timeBase": source["timeBase"],
            "events": source["events"],
        }
    )
    public = {
        "template": spec["id"],
        "source": source_ref,
        "mode": context.mode,
        "data": public_source,
        "tools": spec["tools"],
        "links": spec["links"],
        "submission": spec["submission"],
        "capabilities": {
            key: _actions(tool, context.capabilities)
            for key, (_, tool) in tools.items()
        },
    }
    if selection is not None:
        public["selection"] = selection
    private = {
        "rule": template.rule,
        "criterion": context.criterion,
        "values": _json_value(values),
        "semantic": semantic,
        "allowedSubmission": spec["submission"],
        "evaluationRef": context.evaluation_ref
        if context.mode == "assessment"
        else None,
    }
    return {
        "public": public,
        "private": private,
        "semantic": semantic,
        "digest": digest(
            [
                context.owner,
                context.enrollment,
                context.generation,
                context.edition,
                context.task,
                context.criterion,
                source_ref,
                spec,
            ]
        ),
    }


def compile_public(source_ref, source, spec, context):
    """The same clean, reviewed composition is required at both release boundaries."""
    _check(
        isinstance(spec, dict)
        and not context.private_source
        and context.mode == "training"
        and "selection" not in spec,
        "publication_denied",
    )
    result = compile(source_ref, source, spec, context)
    _check(
        {t["id"] for t in spec["tools"]} == set(COMPONENTS[spec["id"]]),
        "publication_denied",
    )
    return result


def search(action, data_kind, context):
    """Search by action and data, including supported alternatives."""
    return [
        name
        for name, tool in TOOLS.items()
        if name in context.allowed_tools
        and _available(tool, context.capabilities, action)
        and (
            data_kind == "motion.linear"
            and name.split("@")[0]
            in {"time-control", "ruler", "plot", "interval", "worksheet", "response"}
            or data_kind == "case.events"
            and name.split("@")[0] in {"timeline", "case-view", "worksheet", "response"}
        )
    ]


def request_option(action, data_kind, context):
    """Return an actionable gap without starting a paid or unreviewed process."""
    _check(isinstance(action, str) and isinstance(data_kind, str), "invalid_request")
    options = search(action, data_kind, context)
    if options:
        return {"status": "available", "tools": options, "paid": False}
    alternatives = (
        search("seek", "motion.linear", context) if data_kind == "motion.linear" else []
    )
    reason = (
        "budget_exhausted"
        if action == "additional-video" and context.budget <= 0
        else "unsupported_action"
    )
    return {
        "status": "unavailable",
        "reason": reason,
        "alternatives": alternatives,
        "paid": False,
    }


def candidate(template, raw):
    """Validate a bounded motion proposal. No executable or answer text is accepted."""
    _check(
        isinstance(template, str)
        and template in {"physics.ruler@1", "physics.compare@1"}
        and isinstance(raw, dict)
        and set(raw) == {"kind", "id", "units", "t", "x"}
        and raw["kind"] == "motion.candidate",
        "invalid_candidate",
    )
    _check(
        raw["units"] == ["s", "m"]
        and isinstance(raw["id"], str)
        and isinstance(raw["t"], list)
        and isinstance(raw["x"], list)
        and len(raw["t"]) == len(raw["x"]) == 4
        and all(type(n) is int for n in [*raw["t"], *raw["x"]]),
        "invalid_candidate",
    )
    t, x = raw["t"], raw["x"]
    _check(
        t[0] == 0
        and all(0 <= n <= 7 for n in t)
        and all(a < b for a, b in pairwise(t))
        and all(-4 <= n <= 6 for n in x)
        and x[0] < x[1] == x[2]
        and x[3] < x[2],
        "invalid_candidate",
    )
    if template == "physics.ruler@1":
        _check(all(n >= 0 for n in x), "invalid_candidate")
    else:
        _check(len({b - a for a, b in pairwise(t)}) > 1, "invalid_candidate")
    source = {"kind": "motion.linear", "units": ["s", "m"], "t": t, "x": x}
    return {
        "id": "variant-" + digest([template, source])[:32],
        "revision": 1,
        "digest": digest(source),
    }, source


def lesson_descriptor(public, resource_id, version):
    """Project a validated motion composition onto the existing lesson-space port."""
    data = public["data"]
    _check(data["kind"] == "motion.linear", "unsupported_action")
    _motion_source(data)
    tools = {t["id"]: t for t in public["tools"]}
    graphs = any(t["tool"] == "plot@1" for t in tools.values())
    return {
        "id": resource_id,
        "version": version,
        "kind": "graph" if graphs else "ruler",
        "points": [
            {"time": t, "position": x}
            for t, x in zip(data["t"], data["x"], strict=True)
        ],
        "views": ["coordinate", "distance"] if graphs else ["coordinate"],
    }
