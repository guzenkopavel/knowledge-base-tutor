"""Publish approved synthetic templates using actual Library authorization."""

from services.courses.http.auth import authorize
from services.courses.learning.library import Library
from services.courses.learning.publication import prepare, publish
from services.courses.storage import connect

from .bootstrap import bootstrap
from .fixtures import seed
from .library import client
from .programs import families, mastery_programs, programs, supports

# Explicitly approved demo editions. Registration never changes an enrollment
# or publishes a new edition. New publications opt in through publish().
DEMO_MASTERY_EDITIONS = {
    "mobile-appsec": "d5c6e10c0aacfdb3c2633bbd2332a177ec8a2b9e0dd5af78a8372a34a2292ef4",
    "mobile-appsec-flex": "f93c7afdeb8a50eff731980c6318f92cb6e1dc4f004a52b05c5466e702f28fb1",
    "physics-9": "37ee8ca690a6bb361a3d0d8b6368ff4bfd90aad89ce10f6fc7500b7042ab5b50",
    "physics-9-flex": "0a28cad480c98b4a00ce6b461599f7a7b052ba0d3a302dca2b98d483ed563536",
    "physics-intro": "69d21b9955646364534a5c53b01ce469ebc45619972b112476e410ccf1b06704",
    "science-ks3": "37ffc4e8514b0729c19efc537934da7e83cf154286f4b2029b3bb92bffdfa14f",
}


def register_demo_mastery():
    from services.courses.learning.publication import register_mastery_executor

    scope = seed()["actors"]["learner"]
    with connect() as db:
        actor = authorize(db, scope["app_id"], scope["tenant_id"], "author", 1)
        for course, edition in DEMO_MASTERY_EDITIONS.items():
            current = db.execute(
                "SELECT edition_id FROM learning_courses WHERE app_id=%s AND tenant_id=%s AND course=%s",
                (*actor.scope, course),
            ).fetchone()
            if not current or current[0] != edition:
                raise ValueError(("Unexpected demo edition", course))
        for edition in DEMO_MASTERY_EDITIONS.values():
            register_mastery_executor(db, actor, edition)
    print("Registered", len(DEMO_MASTERY_EDITIONS), "approved demo editions")


def publish_courses(env, *, mastery=False, dt3=False):
    scope = seed()["actors"]["learner"]
    with client(env, "courses", "learner") as reader:
        library = Library(reader, supports)
        if dt3:
            from . import dt3_programs

            selected = [dt3_programs.school("eng-school"),
                        *(dt3_programs.candidate(k) for k in ("physics-9-flex", "mobile-appsec-flex")),
                        *dt3_programs.programs().values()]
        else:
            selected = (mastery_programs() if mastery else programs()).values()
        for program in selected:
            preview = prepare(
                program,
                library,
                families=families(),
                capabilities={
                    "motion.v1",
                    "appsec.v1",
                    "text",
                    "ruler",
                    "table",
                    "distance-graph",
                    "graph",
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
                    mastery_executor=mastery or dt3,
                )
                print(program["course"], eid[:12], len(preview.plan), "steps")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--instance", default="demo")
    parser.add_argument("--mastery", action="store_true")
    parser.add_argument("--dt3", action="store_true")
    parser.add_argument("--register-demo-mastery", action="store_true")
    args = parser.parse_args()
    if args.register_demo_mastery:
        import os

        from .database import start

        if args.instance != "demo" or args.mastery or args.dt3:
            parser.error("Registration is restricted to the approved demo editions")
        os.environ.update(start(args.instance))
        register_demo_mastery()
    else:
        publish_courses(bootstrap(args.instance), mastery=args.mastery, dt3=args.dt3)
