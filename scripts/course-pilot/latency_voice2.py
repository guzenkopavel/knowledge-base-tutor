"""Read-only provenance and closed names for the second voice pilot."""
import hashlib
import json
from pathlib import Path

CAMPAIGNS=("voice-memory1","voice-memory2","voice-memory3","voice-memory4","voice-memory5")
# Anchors of the completed, quarantined first attempt.
PREVIOUS={
    "seal.json":"6155a456db98c64bff05f4724421b52a69d3ca1622a5f0238185580494979384",
    "plan.json":"7f9324e397f178d82af893b103cf3c9f1be16ba4a5d2ed77a6e0157abf998292",
    "A.accounting.json":"d3f9cef02c3cfec415abce48d45521b3d86992f55f4dcfc789b13f8ac4517583",
    "A.browser-failure.json":"e07fd15a81c4f016184d62d80bb4d22fb14993f24f476943f489d16a8dcff190",
    "A.failure.json":"6d05f71338b324bc205f8224ce8ade9bc19f1b56394c860eab5d4f5d3fa61bbc",
    "quarantine.json":"4b86720998283a563329ff55202eec3baebc9acab918edb6ac5563324e4e9d9d",
    "A.started.json":"9c923c504b1d3232400c8e9df1be618dfa610bc804c14d1ed7b37f23968c91b2",
    "arm-A.boundary.json":"3490b53921007e060350fd368cb91e222bd520a91a1b0ae8d1a6da9bd3a54dbd",
}


def campaign_name(name):
    if name not in CAMPAIGNS:
        raise ValueError("Unknown voice campaign")
    return name


def previous_evidence(ll):
    base=Path(ll)/"voice-memory1"
    if base.is_symlink() or not (base/"quarantine.start").is_file() or (base/"D.started.json").exists():
        raise ValueError("Previous attempt not quarantined")
    for name,expected in PREVIOUS.items():
        path=base/name
        if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
            raise ValueError("Previous attempt changed")
    quarantine=json.loads((base/"quarantine.json").read_text())
    accounting=json.loads((base/"A.accounting.json").read_text())
    if quarantine!={"lastArm":"A","status":"unproven"} or any(accounting["counts"].values()):
        raise ValueError("Unexpected previous outcome")
    return dict(PREVIOUS)


def arm_name(campaign,arm):
    if arm not in ("A","D"):
        raise ValueError("Unknown voice arm")
    return campaign_name(campaign)+"-"+arm


def require_fresh(plan, previous):
    """Reject any reused account or voice slot across attempts."""
    def identities(p):
        values={p["run"]}
        for row in p["slots"]:
            values.update((row["slot"],row["subject"]))
        for voice in p["voices"].values():
            values.update(voice["slots"])
        return values
    if identities(plan) & identities(previous):
        raise ValueError("Reused voice campaign identity")
