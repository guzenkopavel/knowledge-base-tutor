"""Read-only provenance for a fresh voice attempt after the quarantined second one."""
import hashlib
import json
from pathlib import Path

from latency_voice2 import previous_evidence as first_evidence

SECOND = {
    "seal.json": "65ebbd711c160dddb81c4b1c2a5dd8edaa7b57b831e38e2bd541766faf700aa0",
    "plan.json": "dee430ae0a241976ae50ce54b2e89c7aba131d0da375a457a6584f5be80df524",
    "A.accounting.json": "abd05cc657c600dbbb4330ebc2c2bfcb43d348589e7669384a7f9f66009ef6f4",
    "A.browser-failure.json": "a23952b4f5cea12a9d09fbf44f3cec702e6c28c181d2bbd16882e2b3da72005d",
    "A.failure.json": "ac57ce13ab91892da04dd8249cbef012a5303f054ddc5bc5461ee62ec3b3ac7b",
    "quarantine.json": "4b86720998283a563329ff55202eec3baebc9acab918edb6ac5563324e4e9d9d",
    "A.started.json": "9c923c504b1d3232400c8e9df1be618dfa610bc804c14d1ed7b37f23968c91b2",
    "arm-A.boundary.json": "1672327e3c075ad3359ab006e89305d1a26b29dce3680998e56d47ada6607733",
}


def previous_evidence(ll):
    first = first_evidence(ll)
    base = Path(ll) / "voice-memory2"
    if base.is_symlink() or not (base / "quarantine.start").is_file() or (base / "D.started.json").exists():
        raise ValueError("Second attempt not quarantined")
    actual = {}
    for name, expected in SECOND.items():
        path = base / name
        if path.is_symlink() or not expected:
            raise ValueError("Invalid previous artifact")
        actual[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual[name] != expected:
            raise ValueError("Second attempt changed")
    quarantine = json.loads((base / "quarantine.json").read_text())
    if quarantine != {"lastArm": "A", "status": "unproven"}:
        raise ValueError("Unexpected second outcome")
    return {"voice-memory1": first, "voice-memory2": actual}
