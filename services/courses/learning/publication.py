"""Resolve and compile outside SQL. Commit a checked, immutable course edition."""

import json
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from typing import Protocol

from jsonschema import Draft202012Validator
from psycopg.types.json import Jsonb

from ..contracts import CONTRACTS, Failure
from ..http.auth import authorize, require
from ..storage import digest, uid
from .curriculum import validate_bindings
from .methods import MethodConflict, Support, compile_methods
from .work import check, one

SCHEMA = Draft202012Validator(
    json.loads((CONTRACTS / "manifest.v2.schema.json").read_text())
)


class Preparation(Protocol):
    def review(self, manifest: dict) -> dict[str, Support]: ...
    def request(self, placement: dict, *, key: str) -> dict: ...


@dataclass(frozen=True)
class Preview:
    fingerprint: str
    manifest: dict
    plan: dict
    gaps: tuple[str, ...]
    optional: tuple[str, ...]
    minutes: int

    @property
    def ready(self):
        return not self.gaps and bool(self.plan)

    def report(self, version):
        m = self.manifest
        return {
            "digest": self.fingerprint,
            "publishable": self.ready,
            "version": version,
            "title": m["title"],
            "summary": [
                f"{m['profile']['id']} · {self.minutes} мин",
                *[g["title"] for g in m["goals"].values()],
                *[f"Дополнительно — {p}" for p in self.optional],
            ],
            "items": [
                {
                    "id": key,
                    "title": s["lesson"],
                    "minutes": s["minutes"],
                    "description": ", ".join(
                        m["placements"][pid]["resource"]["objectId"]
                        for pid in s["placements"]
                        if pid in m["placements"]
                    ),
                    "requiredCapabilities": [s["type"]],
                }
                for key, s in m["steps"].items()
            ],
            "gaps": list(self.gaps),
            "actions": [],
        }


def prepare(
    manifest,
    port: Preparation,
    *,
    families,
    capabilities,
    revoked=frozenset(),
    seen=frozenset(),
):
    error = next(SCHEMA.iter_errors(manifest), None)
    if error:
        raise Failure(422, "invalid_input", fields=[".".join(map(str, error.path))])
    gaps = []
    requirements = TopologicalSorter()
    for name, goal in manifest["goals"].items():
        for dep in goal["prerequisites"] + goal["recommended"]:
            if dep not in manifest["goals"]:
                gaps.append(f"{name} — неизвестная цель {dep}")
        requirements.add(name, *goal["prerequisites"])
    try:
        requirements.prepare()
    except CycleError as exc:
        gaps.append("Цикл предпосылок — " + " → ".join(exc.args[1]))
    try:
        validate_bindings(manifest)
    except (KeyError, ValueError):
        gaps.append("Требования не соответствуют выбранной редакции профиля")
    for pid, p in manifest["placements"].items():
        if (
            p["goal"] not in manifest["goals"]
            or not set(p["assists"]) <= manifest["criteria"].keys()
        ):
            gaps.append(f"{pid} — неизвестная цель или критерий")
    needed = set(manifest["requiredCapabilities"]) | {
        s["type"] for s in manifest["steps"].values()
    }
    gaps.extend(f"Нет поддержки {item}" for item in sorted(needed - set(capabilities)))
    resources = {} if gaps else port.review(manifest)
    optional = tuple(
        pid
        for pid, p in manifest["placements"].items()
        if not p["mandatory"] and (pid not in resources or not resources[pid].available)
    )
    compiled = {}
    if not gaps:
        try:
            plan = compile_methods(
                manifest,
                resources=resources,
                families=families,
                revoked=revoked,
                seen=seen,
            )
        except MethodConflict as exc:
            gaps.append(str(exc))
        else:
            for key, step in plan.items():
                compiled[key] = {
                    "placements": list(step.placements),
                    "family": step.family,
                    "exposures": sorted(step.exposures),
                    "method": step.method.ref.wire(),
                }
    minutes = sum(s["minutes"] for s in manifest["steps"].values())
    fingerprint = digest([manifest, compiled])
    return Preview(fingerprint, manifest, compiled, tuple(gaps), optional, minutes)


def save_preview(db, actor, preview, version):
    require(authorize(db, *actor.owner, actor.revision), "publish")
    draft = uid()
    db.execute(
        "INSERT INTO learning_previews(id,app_id,tenant_id,subject_id,digest,report,manifest) VALUES(%s,%s,%s,%s,%s,%s,%s)",
        (
            draft,
            *actor.owner,
            preview.fingerprint,
            Jsonb(preview.report(version)),
            Jsonb(preview.manifest),
        ),
    )
    return draft


def register_mastery_executor(db, actor, edition):
    """Explicit publisher registration for a static DeepTutor edition."""
    require(authorize(db, *actor.owner, actor.revision), "publish")
    one(db, "SELECT id FROM learning_editions WHERE app_id=%s AND tenant_id=%s AND id=%s",
        (*actor.scope, edition))
    db.execute("""INSERT INTO learning_edition_executors(app_id,tenant_id,edition,executor)
        VALUES(%s,%s,%s,'deeptutor') ON CONFLICT DO NOTHING""", (*actor.scope, edition))


def publish(db, actor, preview, *, expected, fingerprint, content_digest=None, mastery_executor=False):
    from . import release

    release.require("publish")
    require(authorize(db, *actor.owner, actor.revision), "publish")
    if not preview.ready:
        raise Failure(422, "invalid_input", fields=list(preview.gaps))
    manifest = preview.manifest
    check(fingerprint == preview.fingerprint == digest([manifest, preview.plan]))
    course = manifest["course"]
    params = (*actor.scope, course)
    db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,3))", (digest(params),)
    )
    current = db.execute(
        """SELECT edition_id,version FROM learning_courses
        WHERE app_id=%s AND tenant_id=%s AND course=%s FOR UPDATE""",
        params,
    ).fetchone()
    effective = digest([fingerprint, content_digest]) if content_digest else fingerprint
    eid = digest([course, manifest["edition"], effective])
    if current and current[0] == eid:
        if mastery_executor:
            register_mastery_executor(db, actor, eid)
        return eid
    check((current[1] if current else 0) == expected)
    created = db.execute(
        """INSERT INTO learning_editions(app_id,tenant_id,id,course,edition,digest,manifest,compiled)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (
            *actor.scope,
            eid,
            course,
            manifest["edition"],
            effective,
            Jsonb(manifest),
            Jsonb(preview.plan),
        ),
    )
    check(created.rowcount == 1)
    for pid, p in manifest["placements"].items():
        for kind in ("knowledge", "resource"):
            db.execute(
                "INSERT INTO learning_placements VALUES(%s,%s,%s,%s,%s,%s,%s)",
                (*actor.scope, eid, pid, kind, Jsonb(p[kind]), p["purpose"]),
            )
    db.execute(
        """INSERT INTO learning_courses VALUES(%s,%s,%s,%s,%s)
        ON CONFLICT(app_id,tenant_id,course) DO UPDATE SET version=excluded.version,edition_id=excluded.edition_id""",
        (*params, eid, expected + 1),
    )
    if mastery_executor:
        register_mastery_executor(db, actor, eid)
    return eid


def edition(db, actor, eid):
    require(authorize(db, *actor.owner, actor.revision), "learn")
    if eid.startswith("personal-"):
        return one(
            db,
            """SELECT id,manifest,compiled,digest,manifest->>'course' AS course
            FROM learning_previews WHERE app_id=%s AND tenant_id=%s AND subject_id=%s AND id=%s
              AND compiled IS NOT NULL AND (report->>'publishable')::boolean""",
            (*actor.owner, eid),
        )
    result = one(
        db,
        "SELECT * FROM learning_editions WHERE app_id=%s AND tenant_id=%s AND id=%s",
        (*actor.scope, eid),
    )
    from . import pilot_access

    if not pilot_access.allowed(actor, result["manifest"]["course"]):
        raise Failure()
    return result
