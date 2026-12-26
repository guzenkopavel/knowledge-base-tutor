"""One native semantic grade on a private SQLite copy, using the local model.

Requires an explicit source database and an agreed model slot. Never writes the
source. The native SDK may request a retry, but the gateway permits one inference.
"""
import argparse
import json
import signal
import sqlite3
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock


@contextmanager
def cleanup_on_termination():
    """Let TemporaryDirectory and subprocess.run unwind on ordinary termination."""
    def terminate(signum, _frame):
        raise SystemExit(128 + signum)

    previous = {sig: signal.signal(sig, terminate) for sig in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def worker(root):
    from deeptutor.capabilities.mastery import tools
    from deeptutor.core.assessment import Verdict
    from deeptutor.learning import lesson_evidence
    from deeptutor.learning import semantic_assessment as semantic
    from deeptutor.learning.service import LearningService
    from deeptutor.learning.storage import LearningStore

    service = LearningService(LearningStore(Path(root)))
    tools._new_service = lambda: service
    diagnostics = []
    original_judge = semantic.judge_answers
    original_complete = lesson_evidence._complete_json

    async def inspect_complete(config, **request):
        try:
            result = await original_complete(config, **request)
        except Exception as exc:
            diagnostics.append("completion_" + type(exc).__name__)
            raise
        rows = result.get("verdicts") if isinstance(result, dict) else None
        if not isinstance(rows, list):
            diagnostics.append("verdicts_shape")
        else:
            try:
                for row in rows:
                    Verdict.model_validate({k: v for k, v in row.items() if k != "question_id"})
                diagnostics.append("verdict_shape_valid")
            except (AttributeError, TypeError, ValueError) as exc:
                diagnostics.append("verdict_shape_invalid")
                if hasattr(exc, "errors"):
                    for error in exc.errors(include_input=False, include_context=False, include_url=False):
                        field = error.get("loc", ())
                        kind = error.get("type")
                        if len(field) == 1 and field[0] in {"result", "confidence", "feedback", "reference_answer", "missing"}:
                            diagnostics.append("field_" + field[0])
                        if kind in {"string_too_long", "string_too_short", "missing", "extra_forbidden",
                                    "literal_error", "float_parsing", "float_type", "string_type", "less_than_equal",
                                    "greater_than_equal", "finite_number"}:
                            diagnostics.append("validation_" + kind)
        return result

    async def inspect_judge(config, items):
        try:
            return await original_judge(config, items)
        except Exception as exc:
            diagnostics.append("judge_" + type(exc).__name__)
            raise

    lesson_evidence._complete_json = inspect_complete
    semantic.judge_answers = inspect_judge
    db = sqlite3.connect(Path(root) / "mastery.sqlite3")
    question, path, answer = db.execute(
        "select interaction_id,path_id,user_answer from mastery_interactions "
        "where status='answered' order by created_at desc limit 1"
    ).fetchone()
    import asyncio

    async def run():
        result = await tools.MasteryGradeTool().execute(
            _mastery_path_id=path, _session_id="isolated", _turn_id="isolated",
            question_id=question, answer=answer,
        )
        grade = (result.metadata or {}).get("mastery_grade") or {}
        receipt = grade.get("result") or {}
        verdict = receipt.get("result")
        return {"success": result.success, "has_grade": bool(grade),
                "final": receipt.get("final"),
                "verdict": verdict if verdict in {"correct", "partial", "incorrect", "ungraded"} else None,
                "diagnostics": diagnostics}

    print(json.dumps(asyncio.run(run())), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--live", action="store_true", required=True)
    args = parser.parse_args()
    from scripts.learning_lab.mastery_probe import synthetic_guard
    from services.courses.engine.deeptutor.mastery_gateway import mastery_gateway

    with cleanup_on_termination(), TemporaryDirectory(prefix="persea-native-grade-") as directory:
        root = Path(directory)
        source = sqlite3.connect(args.source.resolve().as_uri() + "?mode=ro", uri=True)
        target = sqlite3.connect(root / "mastery.sqlite3")
        source.backup(target)
        source.close()
        question, answer = target.execute(
            "select interaction_id,user_answer from mastery_interactions where status='answered' "
            "order by created_at desc limit 1"
        ).fetchone()
        target.close()
        lock, requests, usage = Lock(), [], []

        def reserve(binding, request, amount):
            with lock:
                if requests or amount > 50_000:
                    return False
                requests.append(request)
                return True

        def settle(binding, request, value):
            with lock:
                usage.append(value)

        guard = replace(synthetic_guard(), reserve=reserve, settle=settle, grade_max_output_tokens=2048)
        with mastery_gateway() as (profile, server, _):
            server.lesson_guard = guard
            server.lesson_binding = "isolated-grade"
            server.lesson_operation = "isolated-grade"
            server.lesson_mode = "study"
            server.lesson_grade_submission = {"question_id": question, "question_ids": [question],
                                              "answers": {question: answer}}
            settings = root / "data/user/settings/model_catalog.json"
            settings.parent.mkdir(parents=True)
            settings.write_text(json.dumps({"version": 1, "connections": [], "services": {"llm": {
                "active_profile_id": "pilot", "active_model_id": "ds", "profiles": [profile], "fallbacks": []
            }}}))
            upstream = Path.home() / ".local/share/persea-deeptutor"
            env = {"HOME": str(root), "DEEPTUTOR_HOME": str(root), "PYTHONPATH": str(upstream / "src"),
                   "PATH": "/opt/homebrew/bin:/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}
            result = subprocess.run([str(upstream / "venv/bin/python"), "-B", __file__, "--worker", str(root)],
                                    env=env, capture_output=True, text=True, timeout=210, check=False)
            # Never print SDK stdout/stderr, which may contain private assessment data.
            try:
                report = json.loads(result.stdout.splitlines()[-1])
            except (ValueError, IndexError):
                report = {"success": False, "has_grade": False}
            print(json.dumps({"worker_exit": result.returncode, "requests_attempted": len(requests),
                              "upstream_status": getattr(server, "lesson_grade_http_status", None),
                              "grade_diagnostics": getattr(server, "lesson_grade_diagnostics", None),
                              "usage": usage, **report}), flush=True)
            if not report.get("success") or not report.get("has_grade") or len(requests) != 1:
                raise SystemExit(1)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--worker":
        worker(sys.argv[2])
    else:
        main()
