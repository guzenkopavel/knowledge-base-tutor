"""Candidate guard for the separately sealed browser voice-memory pilot."""
import hashlib
import json
from uuid import UUID, uuid5

from latency_voice_check import plan as voice_plan


def allocation(run):
    seed = UUID(run)
    slots, voices = [], {}
    for arm in "AD":
        namespace = uuid5(seed, "voice/" + arm)
        v = voice_plan(str(namespace))
        slots.append(dict(run=run, arm=arm, slot=str(uuid5(namespace, "account")),
                          subject=v["subject"], phase="voice_memory"))
        voices[arm] = v
    return dict(run=run, slots=slots, voices=voices)


def voice_binding(env, folder):
    from latency_dialogues import private_dir, private_text, private_json
    private_dir(folder / "credentials")
    text = private_text(folder / "plan.json")
    seal = private_json(folder / "seal.json")
    if hashlib.sha256(text.encode()).hexdigest() != seal.get("config", {}).get("plan.json"):
        raise ValueError("unsealed voice plan")
    pilot = private_text(folder / "pilot.json")
    from latency_voice2 import CAMPAIGNS, arm_name
    arm=env.get("LATENCY_ARM")
    campaign=next((c for c in CAMPAIGNS if arm in ("A","D") and folder.name==arm_name(c,arm)),None)
    if campaign is None: raise ValueError("Invalid voice folder")
    parent = folder.parent / campaign / "seal.json"
    if (hashlib.sha256(pilot.encode()).hexdigest()!=seal.get("pilotSha")
            or hashlib.sha256(private_text(parent).encode()).hexdigest()!=seal.get("parentSeal")):
        raise ValueError("unsealed runtime policy")
    plan = json.loads(text)
    if plan.get("campaign","voice-memory1")!=campaign: raise ValueError("Wrong voice campaign")
    expected = allocation(plan["run"])
    if any(plan.get(k) != v for k, v in expected.items()):
        raise ValueError("changed voice allocation")
    arm = env.get("LATENCY_ARM")
    if arm not in ("A", "D"): raise ValueError("invalid arm")
    row = next(r for r in expected["slots"] if r["arm"] == arm)
    voice = expected["voices"][arm]
    if env.get("PILOT_NEW_SUBJECT") != row["subject"] or env.get("COURSE_DIALOGUE_SUBJECT") != row["subject"]:
        raise ValueError("subject mismatch")
    if json.loads(env.get("PILOT_DIALOGUE_SLOTS", "null")) != voice["slots"]:
        raise ValueError("slot mismatch")
    caps = json.loads(env.get("COURSES_DIALOGUE_VOICE_CAPS", "null"))
    if not isinstance(caps, dict) or set(caps) != set("GXF"):
        raise ValueError("invalid voice caps")
    for cap in caps.values():
        if (not isinstance(cap, dict) or set(cap) != {"requests", "microUsd"}
                or type(cap["requests"]) is not int or not 1 <= cap["requests"] <= 3
                or type(cap["microUsd"]) is not int or not 0 <= cap["microUsd"] <= 10_000_000):
            raise ValueError("invalid voice cap")
    # The launcher must bind caps to its signed financial policy as well.
    if caps != plan.get("voiceCaps", {}).get(arm):
        raise ValueError("unsealed voice caps")
    path = folder / "credentials" / (row["subject"] + ".token")
    if env.get("COURSE_DIALOGUE_LOGIN_FILE") != str(path):
        raise ValueError("login mismatch")
    token = private_text(path).strip()
    if not token or any(c.isspace() for c in token): raise ValueError("invalid login")
    return token
