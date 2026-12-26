"""Independent episode source approval and historical read-only lineage."""
import hashlib
import json
from pathlib import Path
import sqlite3

CAMPAIGN = "at03-episode2"
ROUTES = dict(G=3, F=3, X=3, tutor=38, grader=6, memory=256)
TARIFF = dict(G=120000, F=0, X=15360, tutor=22000, grader=22000, memory=22000)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def valid_sha(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def selected_source(approval, ll):
    from latency_voice5 import read_file
    from latency_voice5 import selected_source as base_source
    from episode_stage import episode_hash
    if not valid_sha(approval):
        raise ValueError("explicit_source_approval_required")
    raw = read_file(Path(ll) / "matrix-audit" / (CAMPAIGN + "-source-approval.json"))
    if hashlib.sha256(raw).hexdigest() != approval:
        raise ValueError("source_approval_changed")
    pin = json.loads(raw)
    keys = {"baseApproval", "episodeTree", "stageSha", "predecessor", "reviewer", "verdict"}
    if (set(pin) != keys or pin["reviewer"] != "Astra" or pin["verdict"] != "approved"
            or not all(valid_sha(pin[k]) for k in ("baseApproval", "episodeTree", "stageSha"))
            or pin["episodeTree"] != episode_hash()):
        raise ValueError("invalid_source_approval")
    if pin["predecessor"] != previous_episode(Path(ll)):
        raise ValueError("predecessor_changed")
    return dict(base=base_source(pin["baseApproval"], ll), episode=pin)


def fifth_evidence(ll):
    from latency_voice5 import read_file
    names = ("seal.json", "plan.json", "A.browser-failure.json", "A.failure.json",
             "quarantine.json", "quarantine.start", "A.started.json", "arm-A.boundary.json")
    base = ll / "voice-memory5"
    if (base.resolve(strict=True) != base or not (base / "quarantine.start").is_file()
            or (base / "A.accounting.json").exists() or (base / "A.accounting.json").is_symlink()
            or (base / "D.started.json").exists()
            or json.loads(read_file(base / "quarantine.json")) != {"lastArm": "A", "status": "unproven"}):
        raise ValueError("previous_not_quarantined")
    evidence = {name: hashlib.sha256(read_file(base / name)).hexdigest() for name in names}
    if evidence["seal.json"] != "5406ad0ef45673ce2974afd5937085552f2ac77bf8fce8c78e7a105605941557":
        raise ValueError("previous_seal_changed")
    ledger = (base / "cost.sqlite").resolve(strict=True)
    with sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True) as db:
        row = db.execute("SELECT seq,through_id,router_micro,xai_bound FROM billing_window WHERE seq=59").fetchone()
    if row != (59, 8345, 649020, 1767930):
        raise ValueError("previous_window_changed")
    return dict(files=evidence, absent=["A.accounting.json", "D.started.json"],
                billingWindow=dict(seq=row[0], through=row[1], router=row[2], xaiBound=row[3]))


def previous_episode(ll):
    """Pin the failed first episode without changing or replaying it."""
    from latency_voice5 import read_file
    base=ll/"at03-episode1"
    pins={
        "seal.json":"9d9efc38ecf708b2aee5b0cb1e6c494d41b433ea78f51002e589c3b36925e774",
        "plan.json":"4b8c8f8493a8345e7909047140270a94627ae8de5e1869970eedcd0eb50f4d33",
        "A.started.json":"9c923c504b1d3232400c8e9df1be618dfa610bc804c14d1ed7b37f23968c91b2",
        "A.failure.json":"6d05f71338b324bc205f8224ce8ade9bc19f1b56394c860eab5d4f5d3fa61bbc",
        "A.accounting.json":"b085b5eee4416af5e2644cfe33c6cf7d5ec1b8173716704bdc348159c7d77d8c",
        "quarantine.json":"4b86720998283a563329ff55202eec3baebc9acab918edb6ac5563324e4e9d9d",
        "quarantine.start":"18bbe1ce1ebb8d763e49d7a2763ea85331d4c44eef34913c022b9a91149bf0c0",
    }
    if base.resolve(strict=True)!=base or (base/"D.started.json").exists() or (base/"D.started.json").is_symlink():
        raise ValueError("previous_episode_not_quarantined")
    for name,sha in pins.items():
        if hashlib.sha256(read_file(base/name)).hexdigest()!=sha:
            raise ValueError("previous_episode_changed")
    if json.loads(read_file(base/"quarantine.json"))!={"lastArm":"A","status":"unproven"}:
        raise ValueError("previous_episode_not_quarantined")
    frozen=ll/"matrix-audit/at03-episode1-frozen"
    raw=(frozen/"snapshot.json").read_bytes()
    if hashlib.sha256(raw).hexdigest()!="78f3651cb50cd8e40a5d764ed5e55c8e2a5c14ca61815e3908365bdea10653c6":
        raise ValueError("previous_source_changed")
    manifest=json.loads(raw)
    for name,expected in manifest["files"].items():
        path=frozen/name
        if path.parent!=frozen or path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest()!=expected:
            raise ValueError("previous_source_changed")
    review=ll/"matrix-audit/at03-episode1-terminal.json"
    shutdown=review.with_name(review.stem+".shutdown.json")
    review_raw, shutdown_raw=read_file(review), read_file(shutdown)
    if (hashlib.sha256(review_raw).hexdigest()!="7b493d20b9277a19ef3b604d0cab2a611f93e5c5906716aed85c3f74dd4c7577"
            or hashlib.sha256(shutdown_raw).hexdigest()!="f7030813d137690fae4b61232c99ab12acec90d5fba5fb4f6fdfa03f8ce73e0a"):
        raise ValueError("previous_review_changed")
    return dict(files=pins,source=manifest["episodeTree"],review=hashlib.sha256(review_raw).hexdigest(),
                shutdown=hashlib.sha256(shutdown_raw).hexdigest(),absent=["D.started.json"])


def lineage(ll):
    from latency_voice5 import lineage as earlier
    return dict(earlier(ll), **{"voice-memory5": fifth_evidence(ll), "at03-episode1": previous_episode(ll)})


def pinned_lineage():
    from latency_block import LL
    return lineage(LL)


def verify_live_sources(root, ll, approval):
    from latency_voice5 import verify_live_sources as earlier
    from episode_stage import verify_stage, stage_path
    source = selected_source(approval, ll)
    base = earlier(root, ll, source["episode"]["baseApproval"])
    if base != source["base"]:
        raise ValueError("base_source_changed")
    verify_stage(stage_path(), root, source["episode"]["stageSha"])
    return source


def scenario_contract():
    from episode_at03 import STEP_IDS, SCENARIO
    return dict(version=CAMPAIGN, steps=list(STEP_IDS), stimulusSha=digest(SCENARIO),
                profiles=["G", "X", "F", "L"], armOrder=["D", "A"], automaticRetries=0,
                correction=["viola", "guitar"], withdrawal=["guitar"])


def genesis(source, predecessor, baseline, nominal, scenario, approval):
    if (not valid_sha(approval) or set(source) != {"base", "episode"}
            or set(predecessor) != ({f"voice-memory{i}" for i in range(1, 6)} | {"at03-episode1"})
            or set(nominal) != set(ROUTES) or any(type(n) is not int or n < 0 for n in nominal.values())):
        raise ValueError("invalid_genesis")
    return digest(dict(version=CAMPAIGN, source=source, predecessor=predecessor, baseline=baseline,
                       nominal=nominal, scenario=scenario, approval=approval, armUpper=ROUTES,
                       tariffs=TARIFF, total=10_000_000))


def fresh(plan, previous_plans):
    from latency_voice5 import fresh as check
    from latency_block import LL
    old=json.loads((LL/"at03-episode1/plan.json").read_text())
    check(plan, [*previous_plans, old])


def fresh_resources(campaign, arm, run=None):
    from latency_voice5 import resource_names
    if campaign != CAMPAIGN or arm not in ("A", "D"):
        raise ValueError("wrong_resource_scope")
    prefix = "persea-latency5-" + CAMPAIGN + "-" + arm
    if ({prefix + "-pg", prefix + "-hs"} & resource_names("container", run)
            or prefix + "-net" in resource_names("network", run)):
        raise ValueError("resource_exists")
    return True


def cleanup_voice_pg(root, owner, arm, armed, drain_proven, run=None):
    from latency_voice5 import cleanup_pg, resource_names
    if arm not in ("A", "D") or type(drain_proven) is not bool:
        raise ValueError("wrong_cleanup_scope")
    if not armed or not drain_proven:
        return False
    name = "persea-latency5-" + CAMPAIGN + "-" + arm + "-pg"
    if name not in resource_names("container", run):
        raise ValueError("owned_pg_missing")
    root = Path(root)
    cleanup_pg(name, owner, armed, root / "deploy/postgres/provision.sh", drain_proven=True, run=run)
    return True
