"""Run one Courses process against a synthetic lab instance."""

import argparse
import json
import os
import re
import runpy
import signal
from pathlib import Path

import psycopg
import uvicorn
from fastapi import Request

from . import pilot_programs as programs
from . import voice
from .database import start
from .fixtures import lab_actors, seed
from .programs import _content


def application():
    from services.courses.contracts import Failure
    from services.courses.http.app import create_app, handle

    app = create_app()
    app.state.learning = programs
    app.state.learning_actors = frozenset(
        (a["app_id"], a["tenant_id"], a["subject_id"]) for a in lab_actors().values()
    )
    if os.getenv("COURSES_LAB_REVIEW_FIXTURES") == "1":
        from services.courses.storage import connect

        with connect() as db:
            fixtures = db.execute(
                """SELECT app_id,tenant_id,subject_id FROM accounts
                WHERE subject_id LIKE 'review-%' AND grants=ARRAY['learn'] AND NOT revoked"""
            ).fetchall()
        app.state.learning_actors |= frozenset(fixtures)
    app.state.material_titles = {
        k: item.title for k, item in _content().items()
    }
    app.state.teacher_names = {
        row["subject_id"]: row["name"]
        for row in seed()["actors"].values()
        if row["role"] == "teacher"
    }

    def demo(request: Request, who: str):
        if who not in {
            "learner",
            "peer",
            "teacher",
            "alternate",
            "author",
            "qa-mobile",
            "qa-motion",
            "qa-new",
            "pilot-f6",
            "pilot-f6-recheck",
            "pilot-f9",
            "pilot-appsec",
            "pilot-intent-request",
            "pilot-intent-template",
            "pilot-intent-import",
            "pilot-intent-change",
            "pilot-intent-flex-request",
            "pilot-intent-flex-template",
            "pilot-intent-f6-manual",
            "pilot-intent-voice",
            "pilot-intent-voice-t022",
            "pilot-tools-f6",
            "pilot-tools-f6-web",
            "pilot-tools-f6-assess",
            "pilot-tools-f6-compose",
            "pilot-dt5-f6",
            "pilot-dt5-f6-next",
            "pilot-dt5-f6-assessment",
            "pilot-dt5-f6-diagnostic",
            "pilot-dt5-f6-diagnostic-next",
            "pilot-dt5-f6-card",
            "pilot-transfer-f6",
            "pilot-f6-f1",
            "pilot-f9-import-check",
            "pilot-f6-f1-recheck",
            "pilot-f6-f1-ac02",
            "pilot-f6-f1-ac03",
            "pilot-f9-ac03",
            "pilot-f9-ac03-recheck",
            "pilot-manual-f6",
            "pilot-manual-f6-transfer",
            "pilot-a17-privacy-check",
            "pilot-manual-f9",
            "pilot-manual-appsec",
            "pilot-tools-f9",
            "pilot-tools-appsec",
            "pilot-channel",
        }:
            raise Failure()
        return handle(
            request,
            {"operationId": "login"},
            {"token": (Path(os.environ["COURSES_HOME"]) / who).read_text()},
        )

    app.add_api_route("/lab/login/{who}", demo, methods=["POST"])
    app.router.routes.insert(0, app.router.routes.pop())
    return app


def mastery_editions(env):
    """Select current pilot editions without altering existing enrollments."""
    with psycopg.connect(env["COURSES_DSN"]) as db:
        rows = db.execute(
            """SELECT DISTINCT d.course,d.id,d.edition,c.edition_id=d.id FROM learning_editions d
            JOIN learning_courses c ON (c.app_id,c.tenant_id,c.course)=(d.app_id,d.tenant_id,d.course)
            WHERE d.course=ANY(%s)""",
            (["physics-intro", "physics-9", "mobile-appsec", "science-ks3",
              "physics-9-flex", "mobile-appsec-flex"],),
        ).fetchall()
    return ",".join(eid for course, eid, edition, current in rows
                    if "-dt2" in edition or "-dt3" in edition or course == "physics-intro" and current)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--instance", default="demo")
    parser.add_argument("--port", type=int, default=19550)
    workers = {"learning": "learning.executor", "meeting-review": "learning.meeting_review",
               "a1": "worker", "transfer": "transfer"}
    parser.add_argument("--worker", choices=workers)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error("Port must be between 1024 and 65535")
    env = voice.configure(
        {k: v for k, v in start(args.instance).items() if k.startswith("COURSES_")}
    )
    env.update(
        COURSES_ORIGIN=f"http://127.0.0.1:{args.port}",
        COURSES_PILOT_F1_OWNER=(
            json.dumps([lab_actors()["pilot-f6-f1"][k] for k in ("app_id", "tenant_id", "subject_id")])
            if args.instance == "demo" else ""
        ),
        COURSES_PILOT_F1_OWNERS=(
            json.dumps([[lab_actors()[key][k] for k in ("app_id", "tenant_id", "subject_id")]
                        for key in ("pilot-f6-f1-recheck", "pilot-f6-f1-ac02", "pilot-f6-f1-ac03",
                                    "pilot-manual-f6-transfer")])
            if args.instance == "demo" else "[]"
        ),
        COURSES_PILOT_F9_F4_OWNER=(
            json.dumps([lab_actors()["pilot-transfer-f6"][k] for k in ("app_id", "tenant_id", "subject_id")])
            if args.instance == "demo" else "null"
        ),
        COURSES_LAB_REVIEW_FIXTURES="1" if re.fullmatch(
            r"review-tests(?:-[a-z][a-z0-9]{0,9})?", args.instance
        ) else "0",
        COURSES_LEARNING="1",
        LEARNING_LAB_POOL="1",
        COURSES_LLM_PROVIDER="ollama",
        COURSES_ENGINE="deeptutor",
        COURSES_DEEPTUTOR_AUTHORING="1",
        COURSES_MASTERY_DIAGNOSTICS=(
            "1" if args.instance == "demo" and args.worker == "learning"
            and os.environ.get("COURSES_MASTERY_DIAGNOSTICS") == "1" else "0"
        ),
        COURSES_LESSON_TOOLS="1" if args.instance == "demo" else os.getenv("COURSES_LESSON_TOOLS", "0"),
        COURSES_ROUTES="reference,deeptutor",
        COURSES_CONTEXT_TIMEOUT="12",
        COURSES_DB_TIMEOUT="30",
        COURSES_PROFILE_TIMEOUT="12",
        LIBRARY_URL=os.environ.get("LIBRARY_URL", "http://127.0.0.1:19551"),
    )
    # Only the current published F6 edition on the demo uses the new tutor.
    # Existing enrollments retain their original executor.
    mastery_home = Path(env["COURSES_HOME"]) / "mastery"
    mastery_home.mkdir(mode=0o700, exist_ok=True)
    env.update(
        COURSES_MASTERY_HOME=str(mastery_home),
        COURSES_DEEPTUTOR_EDITIONS=mastery_editions(env),
    )
    config = Path(env["COURSES_HOME"]) / "companions/client.json"
    env["COURSES_COMPANION_CONFIG"] = str(config)
    os.environ.update(env)
    if args.worker:
        from services.common.pilot_pool import close_pools

        def stop_worker(signum, frame):
            raise SystemExit(0)

        signal.signal(signal.SIGTERM, stop_worker)
        try:
            runpy.run_module(
                "services.courses." + workers[args.worker], run_name="__main__"
            )
        finally:
            close_pools()
    else:
        uvicorn.run(application(), host="127.0.0.1", port=args.port, access_log=False)
