"""Publish approved synthetic templates using actual Library authorization."""

from services.courses.http.auth import authorize
from services.courses.learning.library import Library
from services.courses.learning.publication import prepare, publish
from services.courses.storage import connect

from .bootstrap import bootstrap
from .fixtures import seed
from .library import client
from .programs import families, programs, supports


def publish_courses(env):
    scope = seed()["actors"]["learner"]
    with client(env, "courses", "learner") as reader:
        library = Library(reader, supports)
        for program in programs().values():
            preview = prepare(
                program,
                library,
                families=families(),
                capabilities={
                    "motion.v1",
                    "appsec.v1",
                    "text",
                    "graph",
                    "ruler",
                    "table",
                },
            )
            if not preview.ready:
                raise ValueError(
                    (
                        program["course"],
                        preview.gaps,
                        library.inspect(program["placements"]),
                    )
                )
            with connect() as db:
                actor = authorize(db, scope["app_id"], scope["tenant_id"], "author", 1)
                current = db.execute(
                    "SELECT version FROM learning_courses WHERE app_id=%s AND tenant_id=%s AND course=%s",
                    (*actor.scope, program["course"]),
                ).fetchone()
                eid = publish(
                    db,
                    actor,
                    preview,
                    expected=current[0] if current else 0,
                    fingerprint=preview.fingerprint,
                )
                print(program["course"], eid[:12], len(preview.plan), "steps")


if __name__ == "__main__":
    publish_courses(bootstrap("demo"))
