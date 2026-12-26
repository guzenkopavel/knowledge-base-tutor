"""Bind every T013 invocation to its sealed action and owned runtime."""
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import latency_quality_run as protocol


def private_file(path):
    try:
        st = path.lstat()
    except OSError as exc:
        raise ValueError("Missing isolated campaign file") from exc
    if not path.is_file() or path.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise ValueError("Unsafe campaign file")
    return path.read_bytes()


def quality_base(env=None):
    env = os.environ if env is None else env
    flag = env.get("COURSES_QUALITY_TAIL")
    if flag not in (None, "1"):
        raise ValueError("Invalid quality campaign selector")
    return Path.home()/".local/share/persea-tts-pilot/ll5"/("quality2" if flag == "1" else "quality1")


def verify_plan(plan, sources, env=None):
    env = os.environ if env is None else env
    quality_base(env)
    if env.get("COURSES_QUALITY_TAIL") == "1":
        from quality_parent import verified_parent
        parent = verified_parent(Path.home()/".local/share/persea-tts-pilot/ll5", run=plan["run"])
        protocol.verify(plan, sources, parent=parent)
    else:
        protocol.verify(plan, sources)


def verify_live_env(engine, env=None, base=None):
    env = os.environ if env is None else env
    expected_base = quality_base(env)
    base = expected_base if base is None else Path(base)
    if base.name in ("quality1", "quality2") and base.name != expected_base.name:
        raise ValueError("Wrong quality campaign")
    try:
        st = base.lstat()
    except OSError as exc:
        raise ValueError("Missing isolated quality directory") from exc
    if base.is_symlink() or base.resolve(strict=True) != base or st.st_uid != os.getuid() or st.st_mode & 0o777 != 0o700:
        raise ValueError("Unsafe quality directory")
    if (env.get("COURSES_TTS_DIRECTORY") != str(base) or env.get("COURSES_QUALITY_APPROVED") != "1"
        or env.get("COURSES_TTS_ISOLATED") != "1" or env.get("COURSES_TTS_PILOT") != "synthetic"
        or env.get("COURSES_MV_TEST") != "1" or engine not in protocol.ENGINES
        or env.get("COURSES_ENGINE") != engine):
        raise ValueError("Unapproved isolated quality runtime")
    plan_bytes = private_file(base/"plan.json")
    seal = json.loads(private_file(base/"seal.json"))
    if seal["files"]["plan.json"] != hashlib.sha256(plan_bytes).hexdigest():
        raise ValueError("Changed quality plan")
    plan = json.loads(plan_bytes)
    verify_plan(plan, seal["sources"], env)
    slot = env.get("PILOT_QUALITY_ACTION")
    actions = [a for a in plan["actions"] if a["slot"] == slot]
    if len(actions) != 1:
        raise ValueError("Unknown quality action")
    action = actions[0]
    meta = action["metadata"]
    blocks = [b for b in plan["blocks"] if action["index"] in b["actions"]]
    if len(blocks) != 1 or blocks[0]["group"] != [meta["version"], engine] or meta["engine"] != engine:
        raise ValueError("Wrong quality group")
    if env.get("COURSES_QUALITY_SAMPLES", "0") != ("1" if plan["retainSamples"] else "0"):
        raise ValueError("Changed sample consent")
    block = blocks[0]
    private_file(base/("block-"+block["sha"]+".start"))
    private_file(base/("action-"+slot+".start"))
    arm = meta["version"]
    prefix = "197" if arm == "A" else "199"
    dsn = env.get("COURSES_DSN", "")
    db = urlsplit(dsn)
    if (db.scheme != "postgresql" or db.hostname != "127.0.0.1" or db.port != int(prefix+"49")
        or db.path != "/companion_courses" or db.username != "companion_courses" or not db.password
        or db.query or db.fragment):
        raise ValueError("Wrong Courses database")
    from latency_block import load_env
    if dsn != load_env(base/("native-"+arm)/"local.env")["COURSES_DSN"]:
        raise ValueError("Wrong Courses identity")
    config = base/"memory"/("client-A.json" if arm == "A" else "client.json")
    if env.get("COURSES_COMPANION_CONFIG") != str(config) or config.resolve(strict=True) != config:
        raise ValueError("Wrong companion configuration")
    companion = json.loads(private_file(config))["a"]
    if (companion.get("tenant") != "demo" or companion.get("memory") != "http://127.0.0.1:" +
        ("19742" if arm == "A" else "19942") or companion.get("agent") != "http://127.0.0.1:19944"
        or companion.get("operator") != "http://127.0.0.1:19945"):
        raise ValueError("Wrong companion endpoints")
    expected = dict(LATENCY_ARM=arm, LIVE_VERSION="base" if arm == "A" else "candidate",
                    COURSES_ORIGIN="http://127.0.0.1:"+prefix+"50",
                    COURSES_QUALITY_ENGINE=engine)
    if meta["action"] != "matrix":
        browser = protocol.browser_env(action, {}, {})
        expected.update({k:v for k,v in browser.items() if k.startswith(("PILOT_", "COURSES_"))})
    else:
        expected["COURSES_QUALITY_MODEL_CAPS"] = json.dumps({r:action["upper"][r] for r in ("tutor","grader")})
    if base.name == "quality2":
        expected["COURSES_DIALOGUE_CAMPAIGN"] = base.name+"-"+arm
    for k, v in expected.items():
        if env.get(k) != v:
            raise ValueError("Changed quality scope")
    if any(k.startswith(("PILOT_SLOT_", "PILOT_QUALITY_")) and k not in expected and k != "PILOT_QUALITY_ACTION"
           for k in env):
        raise ValueError("Unexpected quality scope")
    return action
