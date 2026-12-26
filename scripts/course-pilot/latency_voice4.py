"""Verified immutable lineage of the diagnostic voice attempts."""
import hashlib
import json
from pathlib import Path

from latency_voice3 import previous_evidence as earlier_evidence

THIRD = {
    "seal.json": "61e500d4794743d0213752099750e48dd2a6baa38aeac3e3d77defb46fcbe4b4",
    "plan.json": "317a9149b7ce4538ffaaa1c394d3a148d115a250f80c276a727c2f44f9a692c6",
    "A.accounting.json": "03e5bbc72beb81533531ca57072d2f5806cf844c19e24f84591ee057955e96dd",
    "A.browser-failure.json": "a49d6c2a24dc13a663cfbef7d866763aaee27b691c5f55e66ce419876dd0d421",
    "A.failure.json": "64c30d6e2d20e176f95f716641150b2b5c9016f5aa18962e9c7e881a3f8478a8",
    "quarantine.json": "4b86720998283a563329ff55202eec3baebc9acab918edb6ac5563324e4e9d9d",
    "A.started.json": "9c923c504b1d3232400c8e9df1be618dfa610bc804c14d1ed7b37f23968c91b2",
    "arm-A.boundary.json": "d0b07ffc4a2ae852adbf7cbe363a55963395f06f223f365d2ed726d3d2d5ccf0",
    "instrumentation-source.tar.gz": "3e96ec8fa3114a4d2de5722df34bec4dc3a357031247d0942878b7ed49dfce97",
}


def previous_evidence(ll):
    earlier = earlier_evidence(ll)
    base = Path(ll) / "voice-memory3"
    if base.is_symlink() or not (base / "quarantine.start").is_file() or (base / "D.started.json").exists():
        raise ValueError("Third attempt not quarantined")
    actual = {}
    for name, expected in THIRD.items():
        path = base / name
        if path.is_symlink():
            raise ValueError("Unsafe previous artifact")
        with path.open("rb") as stream:
            actual[name] = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual[name] != expected:
            raise ValueError("Third attempt changed")
    if json.loads((base / "quarantine.json").read_text()) != {"lastArm":"A","status":"unproven"}:
        raise ValueError("Unexpected third outcome")
    return dict(earlier, **{"voice-memory3":actual})


def require_all_fresh(plan, ll):
    from latency_voice2 import require_fresh
    for name in ("voice-memory1", "voice-memory2", "voice-memory3"):
        require_fresh(plan, json.loads((Path(ll) / name / "plan.json").read_text()))


def scenario_contract():
    """The versioned evidence requirements for this diagnostic attempt."""
    from latency_voice_check import STAGES
    return {
        "version": "voice-memory4",
        "factChecks": ["correction", "guitar", "withdrawal", "fact_check"],
        "factPolicy": "full-sentence-present-v1",
        "windows": ["correction", "withdrawal"],
        "windowSources": [["correction", "guitar"], ["withdrawal"]],
        "stages": list(STAGES),
        "onUnproven": "collect-independent-then-quarantine",
    }
