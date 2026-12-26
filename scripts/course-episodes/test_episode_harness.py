"""Offline exercise of the rendered protocol, with all service I/O replaced."""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import MagicMock, patch

import episode_stage as stage


def smoke(tmp, pilot):
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(pilot), str(stage.ROOT / "scripts/course-episodes"), str(stage.ROOT)]
    import latency_block as block
    import latency_diag as diag
    import latency_diag_client as client
    import latency_dialogue_run as dialogue
    import latency_native_memory as native
    import latency_voice_ops as ops
    import latency_voice_prepare as prepare
    import voice_memory_runner as protocol
    import episode_source as source
    import episode_operator as operator
    import latency_dialogues
    import psycopg
    from contextlib import ExitStack, nullcontext
    from services.courses.http import auth

    ll, old, deep = tmp / "ll5", tmp / "old", tmp / "deep"
    for path in (ll, old, deep / "venv/bin", deep / "src"):
        path.mkdir(parents=True, mode=0o700)
    (deep / "venv/bin/python").touch()
    routes = dict(G=0, X=0, F=0, tutor=0, grader=0, memory=0)
    snapshot = dict(counts=routes, spent=0, through=0, last=0)
    tariffs = dict(G=120000, X=15360, F=0, tutor=22000, grader=22000, memory=22000)
    cfg = dict(total=10_000_000, run="00000000-0000-0000-0000-000000000001",
               profiles={r: dict(perRequest=tariffs[r]) for r in "GXF"},
               **{r: dict(perRequest=tariffs[r]) for r in ("tutor", "grader", "memory")})
    cfg["profiles"]["X"].update(tariff="dec24-xai-15", maxBytes=1024)
    (old / "pilot.json").write_text(json.dumps(cfg))
    (old / "cost.sqlite").touch()
    (old / "start-usage").write_text("synthetic")
    router = tmp / "fake-router"
    router.write_text("synthetic")
    router.chmod(0o600)
    history = {}
    for i in range(1, 6):
        folder = ll / ("voice-memory" + str(i))
        folder.mkdir(mode=0o700)
        plan = protocol.register(f"00000000-0000-0000-0000-{i + 10:012d}", tariffs, snapshot)
        (folder / "plan.json").write_text(json.dumps(plan))
        history[folder.name] = {}
    previous = ll / "at03-episode1"
    previous.mkdir(mode=0o700)
    prior_plan = protocol.register("00000000-0000-0000-0000-000000000099", tariffs, snapshot)
    (previous / "plan.json").write_text(json.dumps(prior_plan))
    history["at03-episode1"] = {}
    stage_root = pilot.parents[1]
    source_pin = dict(base={}, episode=dict(stageSha=stage.preview()))
    source_approval = "a" * 64
    def native_prepare():
        native.HOME.mkdir(mode=0o700)
        (native.HOME / "credentials.json").write_text("{}")
    def provision(path, port):
        path.mkdir(mode=0o700)
        (path / "local.env").write_text("synthetic")
    def build(args, **kwargs):
        assert args[1] == "build" and args[2] == "--outDir"
        dest = Path(args[3])
        dest.mkdir(mode=0o700)
        (dest / "index.html").write_text("synthetic")
        return subprocess.CompletedProcess(args, 0)
    def fingerprint(base, old):
        return dict(plan=ops.sha(base / "plan.json"))
    db = MagicMock()
    db.__enter__.return_value = db
    patches = (patch.object(block, "LL", ll), patch.object(block, "OLD", old),
          patch.object(client, "LL", ll),
          patch.object(block, "ledger", return_value=snapshot),
          patch.object(source, "selected_source", return_value=source_pin),
          patch.object(source, "verify_live_sources", return_value=source_pin),
          patch.object(source, "lineage", return_value=history),
          patch.object(source, "pinned_lineage", return_value=history),
          patch.object(operator, "LL", ll), patch.object(operator, "stage_path", return_value=stage_root),
          patch.object(latency_dialogues, "guard"),
          patch("latency_runner.operator_lock", side_effect=nullcontext),
          patch.object(diag, "validate_billing_run"),
          patch.object(diag, "provision_courses", side_effect=provision),
          patch.object(diag, "cluster"), patch.object(native, "prepare", side_effect=native_prepare),
          patch.object(dialogue, "require_reconciled"),
          patch.object(prepare, "deep_root", return_value=deep),
          patch.object(prepare, "fingerprint", side_effect=fingerprint),
          patch.object(ops, "fingerprint", side_effect=fingerprint),
          patch.object(ops, "nominal_snapshot", return_value=routes),
          patch.object(subprocess, "run", side_effect=build),
          patch("socket.socket.connect", side_effect=AssertionError("network disabled")),
          patch("httpx.Client", side_effect=AssertionError("HTTP disabled")),
          patch.object(psycopg, "connect", return_value=db),
          patch.object(auth, "hashed", return_value="synthetic-hash"))
    with ExitStack() as stack:
        for item in patches:
            stack.enter_context(item)
        base = prepare.prepare(campaign=source.CAMPAIGN, source_approval=source_approval)
        plan = json.loads((base / "plan.json").read_text())
        assert plan["armUpper"] == source.ROUTES
        assert plan["upper"] == {k: 2 * n for k, n in source.ROUTES.items()}
        seal = prepare.seal(campaign=source.CAMPAIGN)
        for arm in "DA":
            continuation = ops.sha(base / "D.ready.json") if arm == "A" else None
            instance = ops.Ops(base, plan, router, block.ROOT, {}, seal, arm, continuation)
            instance.verify_approval(plan)
            instance.authorize_caps(plan["upper"], plan["tariffs"], plan["total"])
            instance.claim_run(plan["sha"], instance.cfg)
            row = next(r for r in plan["slots"] if r["arm"] == arm)
            instance.claim_arm(arm, row["slot"])
            folder = ll / (source.CAMPAIGN + "-" + arm)
            block.private_json(folder / "pilot.json", dict(synthetic=True))
            block.private_json(folder / "seal.json", {
                "parentSeal": seal, "pilotSha": ops.sha(folder / "pilot.json"),
                "config": {"plan.json": ops.sha(folder / "plan.json")}})
            block.private_json(folder / "episode-context.json", dict(
                subject=row["subject"], slots=plan["voices"][arm]["slots"], arm=arm,
                planSha=plan["sha"], sealSha=seal))
            runtime_env = dict(COURSE_EPISODE_ID=source.CAMPAIGN, LATENCY_ARM=arm,
                COURSES_EPISODE_HARNESS=str(stage_root), COURSE_EPISODE_SEAL=seal,
                COURSES_TTS_DIRECTORY=str(folder), COURSES_DIALOGUE_CAMPAIGN=source.CAMPAIGN + "-" + arm,
                COURSE_EPISODE_DIR=str(folder), COURSE_EPISODE_CONTEXT=str(folder / "episode-context.json"))
            with patch.dict(os.environ, runtime_env):
                assert operator.browser_guard()["subject"] == row["subject"]
                with patch.dict(os.environ, {"COURSE_EPISODE_SEAL": "0" * 64}):
                    try:
                        operator.runtime_guard()
                    except ValueError:
                        pass
                    else:
                        raise AssertionError("unapproved runtime accepted")
            origin = "http://127.0.0.1:" + ("19750" if arm == "A" else "19950")
            with patch.object(client, "load_env", return_value={"COURSES_DSN": "synthetic"}):
                assert client.run(folder, origin, "synthetic", row["subject"], arm, row["slot"]) == []
                try:
                    client.run(folder, origin, "synthetic", row["subject"], arm, row["slot"])
                except FileExistsError:
                    pass
                else:
                    raise AssertionError("account replay accepted")
            if arm == "D":
                block.private_json(base / "D.accounting.json",
                                   dict(counts=routes, spent=0, through=0, last=0))
                instance.finish_arm(plan["sha"], dict(arm="D", evidence=dict(status="unproven")))
                try:
                    operator.arm_state(base, "D", None, plan, snapshot, seal)
                except ValueError:
                    pass
                else:
                    raise AssertionError("D replay accepted")
                try:
                    operator.arm_state(base, "A", "0" * 64, plan, snapshot, seal)
                except ValueError:
                    pass
                else:
                    raise AssertionError("unreviewed A accepted")
                try:
                    operator.arm_state(base, "A", continuation, plan, dict(snapshot, spent=1), seal)
                except ValueError:
                    pass
                else:
                    raise AssertionError("changed ledger accepted")
        assert db.execute.call_count == 2


def test_rendered_prepare_seal_verify_and_accounts(tmp_path):
    pilot_root = tmp_path / "stage"
    stage.build_stage(pilot_root, stage.ROOT, stage.preview())
    env = {"HOME": os.environ["HOME"], "PATH": os.environ["PATH"], "PYTHONDONTWRITEBYTECODE": "1"}
    subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--smoke",
                    str(tmp_path), str(pilot_root / "scripts/course-pilot")], env=env,
                   cwd=stage.ROOT, check=True, timeout=60)


if __name__ == "__main__" and sys.argv[1:2] == ["--smoke"]:
    smoke(Path(sys.argv[2]), Path(sys.argv[3]))
