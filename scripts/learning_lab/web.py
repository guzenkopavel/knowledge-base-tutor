"""Run one Courses process against a synthetic lab instance."""

import argparse
import os
import runpy
from pathlib import Path

import uvicorn
from fastapi import Request

from . import programs, voice
from .database import start
from .fixtures import lab_actors, seed


def application():
    from services.courses.contracts import Failure
    from services.courses.http.app import create_app, handle

    app = create_app()
    app.state.learning = programs
    app.state.learning_actors = frozenset(
        (a["app_id"], a["tenant_id"], a["subject_id"]) for a in lab_actors().values()
    )
    app.state.material_titles = {
        k: item.title for k, item in programs._content().items()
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--instance", default="demo")
    workers = {"learning": "learning.executor", "a1": "worker", "transfer": "transfer"}
    parser.add_argument("--worker", choices=workers)
    args = parser.parse_args()
    env = voice.configure(
        {k: v for k, v in start(args.instance).items() if k.startswith("COURSES_")}
    )
    env.update(
        COURSES_LEARNING="1",
        LEARNING_LAB_POOL="1",
        COURSES_LLM_PROVIDER="ollama",
        COURSES_ENGINE="deeptutor",
        COURSES_ROUTES="reference,deeptutor",
        COURSES_CONTEXT_TIMEOUT="12",
        COURSES_DB_TIMEOUT="30",
        COURSES_PROFILE_TIMEOUT="12",
        LIBRARY_URL="http://127.0.0.1:19551",
    )
    config = Path(env["COURSES_HOME"]) / "companions/client.json"
    env["COURSES_COMPANION_CONFIG"] = str(config)
    os.environ.update(env)
    if args.worker:
        runpy.run_module(
            "services.courses." + workers[args.worker], run_name="__main__"
        )
    else:
        uvicorn.run(application(), host="127.0.0.1", port=19550, access_log=False)
