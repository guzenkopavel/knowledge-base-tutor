"""Reviewed structured projections of pinned Library resources.

The mapping is versioned with the rule. A matching text checksum and current
Library permission are required before any structured values are returned.
"""

import hashlib

from services.knowledge_library.auth import Failure as LibraryFailure

from ..contracts import Failure
from ..storage import digest
from . import tool_catalog as catalog
from .executor import gateway
from .library import request_for

REVIEWED = {
    ("learning-demo", "tool-F2", 1): (
        "be467e19f8416d35fbe0800ed96dd8233875afa45a160a3b3651be48c911e8cb",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 1, 3, 5],
            "x": [5, 2, 2, 6],
        },
    ),
    ("learning-demo", "tool-F4", 1): (
        "8ae00af4c12d55241ca3e7cfc0ce0f3237d67fd209d469816bcb6f7dc32d3593",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 2, 3, 5],
            "x": [6, 2, 2, 9],
        },
    ),
    ("learning-demo", "tool-G6", 1): (
        "bbb9178788e43e42c0e0a26a29bb6ac1e3df1e9f304f9c12dfa9ca555baff81e",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 1, 4, 6],
            "x": [1, 5, 5, 2],
        },
    ),
    ("learning-demo", "tool-G9", 1): (
        "207c0e17a7c9f1e5b4a39fcf58e4f326d6b6919abb84dc80ea9c1928f21d0d20",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 2, 3, 7],
            "x": [2, 6, 6, -4],
        },
    ),
    ("learning-demo", "F1-ruler", 1): (
        "cd6ee236e1b699c9a7115637db38378313dbb14422bf4b2bbac930ed58266f20",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 2, 4, 6],
            "x": [0, 6, 6, 2],
        },
    ),
    ("learning-demo", "F1-graph", 1): (
        "bc857e8a6b6be31f43462ed45f6dcf6fa5b9704b9e90a7818df42fffb190f9fc",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 2, 4, 6],
            "x": [0, 6, 6, 2],
        },
    ),
    ("learning-demo", "A-17", 1): (
        "e0dd0bc2178ddea02af4d86e6192922edd1f3b08657313ccac4ece9888053ca5",
        {
            "kind": "case.events",
            "timeBase": "local-clock",
            "events": [
                {
                    "id": "create",
                    "time": "09:00",
                    "label": "Анна создаёт А-17 без сети",
                },
                {"id": "exit", "time": "09:05", "label": "Анна выходит"},
                {
                    "id": "other",
                    "time": "09:10",
                    "label": "Борис открывает разрешённую офлайн-сессию",
                },
                {
                    "id": "online",
                    "time": "09:20",
                    "label": "Сеть восстановлена, Борис работает",
                },
                {
                    "id": "return",
                    "time": "10:00",
                    "label": "После выхода Бориса снова входит Анна",
                },
            ],
        },
    ),
}

# Public data for independently approved quiz placements. The checksum covers
# the complete public task text. Evaluation material is fetched separately.
ASSESSMENT_REVIEWED = {
    "pilot-g9-graph": (
        "ba94f5023f4309bfeb2c525dd1f27ce8eb5675c4e1146d7dcb0f2e4f95a3321e",
        {"kind": "motion.linear", "units": ["s", "m"],
         "t": [0, 2, 3, 7], "x": [2, 6, 6, -4]},
    ),
    "F5-graph": (
        "024142bd40017e58b0cfff96116f1130c85c0f494cc5b06a5b97dc4655ae07ba",
        {"kind": "motion.linear", "units": ["s", "m"],
         "t": [0, 1, 4, 6], "x": [2, 7, 7, 3]},
    ),
    # The pilot has a separately reviewed assessment resource, sharing F1's
    # semantic identity across representations.
    "pilot-f1-assess": REVIEWED[("learning-demo", "F1-ruler", 1)],
    "start-tablet": (
        "a926500a641340207cedf4cff5d26103d3d559250a5ba9dcce1aed598930ecb8",
        {
            "kind": "case.events",
            "timeBase": "sequence",
            "events": [
                {
                    "id": "create",
                    "time": "01",
                    "label": "Ирина создала документ без сети",
                },
                {"id": "exit", "time": "02", "label": "Ирина вышла из приложения"},
                {
                    "id": "other",
                    "time": "03",
                    "label": "Павел открыл свою смену на том же устройстве",
                },
                {
                    "id": "return",
                    "time": "04",
                    "label": "Проверить возвращение Ирины к работе",
                },
            ],
        },
    ),
    "homework": (
        "b18cc7a7fa4cd7a361159e0c393634c3d426cfe73fedf7d5d8f6b6893ae243aa",
        {
            "kind": "case.events",
            "timeBase": "sequence",
            "events": [
                {
                    "id": "create",
                    "time": "01",
                    "label": "Нина подготовила частный документ и поставила его на отправку",
                },
                {"id": "exit", "time": "02", "label": "Нина вышла"},
                {
                    "id": "other",
                    "time": "03",
                    "label": "Олег начал смену без сети и не имеет доступа к документу",
                },
                {
                    "id": "return",
                    "time": "04",
                    "label": "Работа нужна Нине при возвращении",
                },
            ],
        },
    ),
    "report": (
        "6e857a907ee60459b76168d7762d67e41cae7dea792d5c8f84531b9ce7fc7295",
        {
            "kind": "case.events",
            "timeBase": "sequence",
            "events": [
                {
                    "id": "create",
                    "time": "01",
                    "label": "Ольга подготовила личный отчёт и нажала «Отправить» без связи",
                },
                {"id": "exit", "time": "02", "label": "Ольга завершила сеанс"},
                {"id": "other", "time": "03", "label": "Максим начал смену"},
                {"id": "online", "time": "04", "label": "Появилась связь"},
                {
                    "id": "return",
                    "time": "05",
                    "label": "Отчёт нужен Ольге после возвращения, Максим не имеет доступа",
                },
            ],
        },
    ),
    "start-ruler": (
        "cd6ee236e1b699c9a7115637db38378313dbb14422bf4b2bbac930ed58266f20",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 1, 2, 3],
            "x": [1, 3, 3, 4],
        },
    ),
    "F1-graph": REVIEWED[("learning-demo", "F1-graph", 1)],
    "F3-graph": (
        "bc857e8a6b6be31f43462ed45f6dcf6fa5b9704b9e90a7818df42fffb190f9fc",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 1, 3, 5],
            "x": [1, 4, 4, 1],
        },
    ),
    "A-17": REVIEWED[("learning-demo", "A-17", 1)],
    "F2-ruler": (
        "cd6ee236e1b699c9a7115637db38378313dbb14422bf4b2bbac930ed58266f20",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 1, 3, 5],
            "x": [5, 2, 2, 6],
        },
    ),
    "F2-graph": (
        "bc857e8a6b6be31f43462ed45f6dcf6fa5b9704b9e90a7818df42fffb190f9fc",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 1, 3, 5],
            "x": [5, 2, 2, 6],
        },
    ),
    "F4-ruler": (
        "cd6ee236e1b699c9a7115637db38378313dbb14422bf4b2bbac930ed58266f20",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 2, 3, 5],
            "x": [6, 2, 2, 9],
        },
    ),
    "F4-graph": (
        "bc857e8a6b6be31f43462ed45f6dcf6fa5b9704b9e90a7818df42fffb190f9fc",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 2, 3, 5],
            "x": [6, 2, 2, 9],
        },
    ),
    "dt4-physics-intro-probe": (
        "0b43916f80bb4e1a2c733215b1e32f0b8f27d967e5b46f3ac967315189e1a625",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 2, 5, 8],
            "x": [1, 8, 8, 3],
        },
    ),
    "dt4-physics-9-probe": (
        "f8a43b3282303349d281b4c17d3cc869ff25663710dc6b0018d4401ef0c9f9a7",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 3, 5, 9],
            "x": [2, 9, 9, 4],
        },
    ),
    "dt4-physics-9-transfer": (
        "1be740c9efbbce49092474be570f8d0e95eb3b12869ae17601be54e5e1a6e991",
        {
            "kind": "motion.linear",
            "units": ["s", "m"],
            "t": [0, 2, 6, 9],
            "x": [7, 3, 3, 10],
        },
    ),
}

# Reviewed task representations. A placement's goal and criterion must also
# agree with the edition; a graph cannot be silently substituted for a ruler.
ASSESSMENT_PLANS = {
    "pilot-g9-graph": ("average", "physics.compare@1", {"mean-speed"}),
    "F5-graph": ("read", "physics.compare@1", {"stop"}),
    "start-tablet": ("retain", "appsec.timeline@1", {"retention"}),
    "homework": ("dispatch", "appsec.timeline@1", {"authorship", "justification"}),
    "report": ("privacy", "appsec.timeline@1", {"visibility"}),
    "start-ruler": ("observe", "physics.ruler@1", {"stop"}),
    "pilot-f1-assess": ("journey", "physics.ruler@1", {"stop", "distance"}),
    "F1-graph": ("read", "physics.compare@1", {"stop"}),
    "F3-graph": (
        "vector",
        "physics.compare@1",
        {"velocity", "displacement", "justification"},
    ),
    "F2-ruler": ("journey", "physics.ruler@1", {"stop", "distance"}),
    "F4-ruler": ("journey", "physics.ruler@1", {"stop", "distance"}),
    "F2-graph": ("average", "physics.compare@1", {"mean-speed"}),
    "F4-graph": ("average", "physics.compare@1", {"mean-speed"}),
    "A-17": ("privacy", "appsec.timeline@1", {"visibility"}),
}

CASE_KEYS = {
    "A-17": ("Анна", "Борис"),
    "start-tablet": ("Ирина", "Павел"),
    "homework": ("Нина", "Олег"),
    "report": ("Ольга", "Максим"),
}

ASSESSMENT_FAMILIES = {
    "pilot-g9-graph": "G9",
    "F5-graph": "F5",
    "start-ruler": "start-motion",
    "pilot-f1-assess": "F1",
    "F1-graph": "F1",
    "F2-ruler": "F2",
    "F2-graph": "F2",
    "F3-graph": "F3",
    "F4-ruler": "F4",
    "F4-graph": "F4",
    "A-17": "A-17",
    "start-tablet": "start-tablet",
    "homework": "homework",
    "report": "report",
}


def canonical_case_semantic(ref, source, semantic):
    """Keep reviewed case aliases in the same evidence family after renaming."""
    ident = ref["id"]
    name = ident.removeprefix("learning-demo:")
    if ident != "learning-demo:" + name or name not in ASSESSMENT_FAMILIES:
        return semantic
    reviewed = ASSESSMENT_REVIEWED.get(name)
    if not reviewed or reviewed[1] != source or ref["revision"] != 1:
        raise Failure(409, "source_mismatch")
    family = ASSESSMENT_FAMILIES[name]
    canonical = next(key for key, value in ASSESSMENT_FAMILIES.items() if value == family)
    return catalog._case_source(ASSESSMENT_REVIEWED[canonical][1])[1]


def family_semantic(family):
    for name, candidate in ASSESSMENT_FAMILIES.items():
        if candidate == family:
            _, source = ASSESSMENT_REVIEWED[name]
            ref = {
                "id": "learning-demo:" + name,
                "revision": 1,
                "digest": digest(source),
            }
            return catalog.validate_source(ref, source)[1]
    return None


def assessment_plan(placement, goal, criterion, template):
    r = placement["resource"]
    plan = ASSESSMENT_PLANS.get(r["objectId"])
    return bool(
        plan
        and placement["goal"] == goal == plan[0]
        and template == plan[1]
        and criterion in plan[2]
        and placement["purpose"] == "assess"
        and placement["mandatory"]
        and not placement["assists"]
    )


class AssessmentSources:
    """One approved placement, with a separately authorized evaluator read."""

    def __init__(self, actor, placement, criterion, ref, template):
        self.actor, self.placement, self.criterion = actor, placement, criterion
        self.ref, self.template = ref, template

    def __call__(self, ref, purpose):
        import json

        p = self.placement
        r = p["resource"]
        checksum, source = ASSESSMENT_REVIEWED[r["objectId"]]
        catalog._check(
            r["collectionId"] == "learning-demo"
            and r["revision"] == 1
            and p["purpose"] == "assess"
            and p["mandatory"]
            and not p["assists"]
            and self.ref
            == {
                "id": "learning-demo:" + r["objectId"],
                "revision": 1,
                "digest": digest(source),
            },
            "assessment_not_approved",
        )
        with gateway(self.actor) as lib:
            item = lib.read(p)
        catalog._check(
            item.get("kind") == "text"
            and item.get("nextOffset") is None
            and isinstance(item.get("text"), str)
            and hashlib.sha256(item["text"].encode()).hexdigest() == checksum,
            "source_mismatch",
        )
        if purpose == "teach":
            catalog._check(ref == self.ref, "source_mismatch")
            import copy

            return copy.deepcopy(source)
        catalog._check(
            purpose == "evaluate" and ref == p["id"], "assessment_not_approved"
        )
        with gateway(self.actor, evaluator=True) as evaluator:
            delivery = evaluator.client.call(
                "read", {**request_for(p), "purpose": "evaluate"}
            )
        key = json.loads(delivery["key"])
        expected = (
            {"t": source["t"], "x": source["x"]}
            if source["kind"] == "motion.linear"
            else {
                "owner": CASE_KEYS[r["objectId"]][0],
                "other": CASE_KEYS[r["objectId"]][1],
                "variantId": r["objectId"],
                "revision": 1,
            }
        )
        catalog._check(key == expected, "assessment_not_approved")
        return {
            "criterion": self.criterion,
            "source": self.ref,
            "rule": catalog.TEMPLATES[self.template].rule,
        }


def assessment_reference(placement):
    r = placement["resource"]
    catalog._check(
        r["collectionId"] == "learning-demo"
        and r["revision"] == 1
        and r["objectId"] in ASSESSMENT_REVIEWED,
        "assessment_not_approved",
    )
    return {
        "id": "learning-demo:" + r["objectId"],
        "revision": 1,
        "digest": digest(ASSESSMENT_REVIEWED[r["objectId"]][1]),
    }


def reference(resource):
    key = (resource["collectionId"], resource["objectId"], resource["revision"])
    catalog._check(key in REVIEWED, "unsupported_source")
    return {
        "id": key[0] + ":" + key[1],
        "revision": key[2],
        "digest": digest(REVIEWED[key][1]),
    }


class LibrarySources:
    """Resolve only placements supplied by the authorized edition.

    Evaluation is a separate server port with its own permission check.
    """

    def __init__(self, actor, placements, evaluate=None):
        self.actor = actor
        self.placements = tuple(placements)
        self.evaluate = evaluate

    def __call__(self, ref, purpose):
        if purpose == "evaluate":
            catalog._check(self.evaluate is not None, "assessment_not_approved")
            return self.evaluate(ref)
        catalog._check(purpose in {"teach", "publish"}, "unsupported_purpose")
        matches = []
        for placement in self.placements:
            resource = placement["resource"]
            key = (resource["collectionId"], resource["objectId"], resource["revision"])
            if key not in REVIEWED or reference(resource) != ref:
                continue
            if (
                placement["purpose"] != "teach"
                or placement["assists"]
                or placement["role"] not in {"demonstrate", "example", "practice"}
            ):
                continue
            matches.append((placement, REVIEWED[key]))
        catalog._check(matches, "source_unavailable")
        with gateway(self.actor) as lib:
            if purpose == "publish":
                # Teaching access alone cannot authorize a reusable derivative.
                try:
                    p = matches[0][0]
                    reply = lib.client.call(
                        "resolve",
                        {
                            "refs": [p["resource"]],
                            "role": p["role"],
                            "format": p["format"],
                            "purpose": "derive",
                        },
                    )["items"]
                    rights = (
                        reply[0].get("item", {}).get("access", {}).get("rights", [])
                        if reply
                        else []
                    )
                    catalog._check(
                        reply
                        and reply[0]["status"] == "available"
                        and {"derive", "store", "display"} <= set(rights),
                        "publication_denied",
                    )
                    lib.client.call("read", {**request_for(p), "purpose": "derive"})
                except LibraryFailure as exc:
                    raise Failure(403, "action_denied") from exc
            item = lib.read(matches[0][0])
        checksum, source = matches[0][1]
        catalog._check(
            item.get("kind") == "text"
            and item.get("nextOffset") is None
            and isinstance(item.get("text"), str)
            and hashlib.sha256(item["text"].encode()).hexdigest() == checksum,
            "source_mismatch",
        )
        # Return a fresh copy so a consumer cannot modify the registry.
        import copy

        return copy.deepcopy(source)

    def publication(self, release):
        from . import tool_release

        with gateway(self.actor) as lib:
            try:
                return tool_release.read(lib.client, release)
            except LibraryFailure as exc:
                raise Failure(404, "unavailable") from exc
