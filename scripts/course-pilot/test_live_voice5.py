"""Offline tests for the separately reviewed AT-03 source and budget gates."""
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest

import latency_voice5 as voice5
import latency_campaign
import latency_block
import voice_memory_runner


def private_json(path, data):
    raw=json.dumps(data).encode()
    path.write_bytes(raw)
    path.chmod(0o600)
    return hashlib.sha256(raw).hexdigest()


def source_pin():
    return dict(tree="a"*64,manifest="b"*64,parity="c"*64,parityManifest="d"*64,
        review=dict(reviewer="Astra",verdict="approved",tree="a"*64,
                    checks={k:(v or "e"*64) for k,v in voice5.REVIEW_FILES.items()}))


def test_review_requires_explicit_immutable_approval(tmp_path):
    ll=tmp_path.resolve()
    audit=ll/"matrix-audit"; audit.mkdir(mode=0o700)
    path=audit/"voice5-source-approval.json"
    pin=source_pin(); approval=private_json(path,pin)
    assert voice5.selected_source(approval,ll)==pin
    with pytest.raises(ValueError): voice5.selected_source(None,ll)
    path.write_text(path.read_text()+" ")
    with pytest.raises(ValueError): voice5.selected_source(approval,ll)
    pin["review"]["verdict"]="unreviewed"
    approval=private_json(path,pin)
    with pytest.raises(ValueError): voice5.selected_source(approval,ll)


@pytest.mark.parametrize("change",["old","tree","test","scope","probe"])
def test_review_rejects_wrong_provenance(tmp_path,change):
    ll=tmp_path.resolve(); audit=ll/"matrix-audit"; audit.mkdir(mode=0o700)
    pin=source_pin()
    if change=="old": pin["tree"]=voice5.D1_TREE
    if change=="tree": pin["review"]["tree"]="0"*64
    if change=="test": pin["review"]["checks"]["services/voice-api/tests/course-live-order.test.ts"]="0"*64
    if change=="scope": pin["review"]["checks"]["../escape"]="0"*64
    if change=="probe": pin["review"]["checks"]["scripts/course-pilot/latency_window_evidence.py"]="invalid"
    sha=private_json(audit/"voice5-source-approval.json",pin)
    with pytest.raises(ValueError): voice5.selected_source(sha,ll)


def test_review_paths_cannot_escape_or_follow_links(tmp_path):
    root=tmp_path.resolve()
    rel="services/voice-api/src/course-live.ts"
    path=root/rel; path.parent.mkdir(parents=True); path.write_text("fixture")
    assert voice5.reviewed_file(root,rel)==b"fixture"
    for bad in ("../outside","/etc/passwd","services/voice-api/src/../src/course-live.ts"):
        with pytest.raises(ValueError): voice5.reviewed_file(root,bad)
    path.unlink(); target=root/"other"; target.write_text("fixture"); path.symlink_to(target)
    with pytest.raises(ValueError): voice5.reviewed_file(root,rel)
    with pytest.raises(ValueError): voice5.checked_tree_paths(root,("services",))
    with pytest.raises(ValueError): voice5.checked_tree_paths(root,("../outside",))


def test_registration_is_pure_and_genesis_bound(tmp_path,monkeypatch):
    ll=tmp_path.resolve(); audit=ll/"matrix-audit"; audit.mkdir(mode=0o700)
    pin=source_pin(); approval=private_json(audit/"voice5-source-approval.json",pin)
    monkeypatch.setattr(latency_block,"LL",ll)
    plan=voice_memory_runner.register(str(uuid4()),voice5.TARIFF,dict(last=1),
        campaign="voice-memory5",nominal={r:0 for r in voice5.ARM},
        predecessor=voice5.pinned_lineage(),source=pin,source_approval=approval)
    voice_memory_runner.verify(plan)
    assert plan["armUpper"]==voice5.ARM
    assert plan["upper"]=={r:2*n for r,n in voice5.ARM.items()}
    assert plan["genesis"]==voice5.genesis(pin,voice5.pinned_lineage(),dict(last=1),
        {r:0 for r in voice5.ARM},voice5.scenario_contract(),approval)
    forged=dict(plan,genesis="0"*64); forged.pop("sha"); forged["sha"]=voice_memory_runner.digest(forged)
    with pytest.raises(ValueError): voice_memory_runner.verify(forged)


def test_fresh_identity_and_admission():
    one=voice_memory_runner.allocation(str(uuid4()))
    two=voice_memory_runner.allocation(str(uuid4()))
    voice5.fresh(two,[one])
    two["voices"]["D"]["slots"][0]=one["slots"][0]["subject"]
    with pytest.raises(ValueError,match="Reused"): voice5.fresh(two,[one])
    old=dict(total=voice5.LIMIT,profiles={r:dict(perRequest=voice5.TARIFF[r]) for r in "GXF"},
             **{r:dict(perRequest=voice5.TARIFF[r]) for r in ("tutor","grader","memory")})
    old["profiles"]["X"].update(tariff="dec24-xai-15",maxBytes=1024)
    from latency_voice_ops import policy
    snap=dict(last=1,spent=2_411_998,counts={r:10 for r in voice5.ARM})
    nominal={r:10*voice5.TARIFF[r] for r in voice5.ARM}
    cfg,_=policy(old,snap,{r:2*n for r,n in voice5.ARM.items()},nominal)
    assert voice5.admission(snap,cfg,"A",{})==4_190_080
    with pytest.raises(ValueError,match="exceeds"):
        voice5.admission(dict(snap,spent=5_809_921),cfg,"D",{})


@pytest.mark.parametrize("flag",["COURSES_MATRIX_APPROVED","COURSES_QUALITY_APPROVED",
                                  "COURSES_TTS_COMPARE_RESUME","COURSES_TTS_BUNDLE","COURSES_LATENCY_DRY"])
def test_voice_campaign_rejects_mixed_modes(flag):
    env=dict(COURSES_DIALOGUE_CAMPAIGN="voice-memory5-A",COURSES_DIALOGUE_MODE="1",
             COURSES_VOICE_MEMORY_MODE="1")
    assert latency_campaign.campaign(env)=="voice-memory5-A"
    with pytest.raises(ValueError): latency_campaign.campaign(dict(env,**{flag:"1"}))
    for key in ("COURSES_DIALOGUE_MODE","COURSES_VOICE_MEMORY_MODE"):
        with pytest.raises(ValueError): latency_campaign.campaign(dict(env,**{key:"0"}))


def test_cleanup_requires_fresh_owner_and_proven_drain(tmp_path):
    root=tmp_path.resolve()
    provision=root/"deploy/postgres/provision.sh"; provision.parent.mkdir(parents=True); provision.touch()
    pg="persea-latency5-voice-memory5-A-pg"
    with patch.object(voice5,"resource_names",return_value={pg}) as names, \
         patch.object(voice5,"cleanup_pg") as cleanup:
        assert not voice5.cleanup_voice_pg(root,str(uuid4()),"A",True,False)
        names.assert_not_called(); cleanup.assert_not_called()
        assert voice5.cleanup_voice_pg(root,"owner","A",True,True)
        assert cleanup.call_args.args[:4]==(pg,"owner",True,provision)
        assert cleanup.call_args.kwargs["drain_proven"] is True
    with patch.object(voice5,"resource_names",return_value={pg}):
        with pytest.raises(ValueError,match="Existing"): voice5.fresh_resources("voice-memory5","A")


def test_shared_pg_cleanup_verifies_labels_and_volume(tmp_path):
    root=tmp_path.resolve(); provision=root/"deploy/postgres/provision.sh"
    provision.parent.mkdir(parents=True); provision.touch()
    owner=str(uuid4()); pg="persea-latency5-voice-memory5-A-pg"; cid="a"*64; vid="b"*64
    data="/var/lib/postgresql/data"; init="/docker-entrypoint-initdb.d/01-provision.sh"
    container=dict(id=cid,name="/"+pg,created="2026-01-01T00:00:01Z",labels={"persea.diag":owner},
        image="pgvector/pgvector:pg17",declared={data:{}},binds=[str(provision)+":"+init+":ro"],
        hostMounts=None,volumesFrom=None,mounts=[
            dict(Type="volume",Name=vid,Destination=data,RW=True,Driver="local"),
            dict(Type="bind",Source=str(provision),Destination=init,RW=False)])
    volume=dict(name=vid,created="2026-01-01T00:00:01Z",driver="local",scope="local",
                labels={"com.docker.volume.anonymous":""})
    calls=[]
    def run(args,**kwargs):
        calls.append(args)
        if args[1:3]==["container","inspect"]: return SimpleNamespace(returncode=0,stdout=json.dumps(container))
        if args[1:3]==["volume","inspect"]:
            if any(c[1:3]==["container","rm"] for c in calls):
                return SimpleNamespace(returncode=1,stdout="",stderr="Error: no such volume: "+vid)
            return SimpleNamespace(returncode=0,stdout=json.dumps(volume))
        if args[1:3]==["container","rm"]: return SimpleNamespace(returncode=0,stdout="")
        raise AssertionError("Unexpected operation")
    helper=voice5.shared_cleanup_module(latency_block.ROOT)
    helper.cleanup_pg(pg,owner,True,provision,run)
    assert any(c[1:3]==["container","rm"] and "--volumes" in c for c in calls)
    calls.clear(); container["labels"]={"persea.diag":"foreign"}
    with pytest.raises(Exception): helper.cleanup_pg(pg,owner,True,provision,run)
    assert not any(c[1:3]==["container","rm"] for c in calls)


def test_control_inventory_detects_drift_without_supplements(tmp_path,monkeypatch):
    import hashlib
    from latency_diag import tree_hash
    root=tmp_path.resolve()/"baseline-parity"; root.mkdir(mode=0o700)
    ll=tmp_path.resolve(); audit=ll/"matrix-audit"; audit.mkdir(mode=0o700)
    monkeypatch.setattr(voice5,"FOLDERS",("sample.py",))
    (root/"sample.py").write_text("pass\n")
    dist=root/"apps/courses-web/dist"; (dist/"assets").mkdir(parents=True)
    (dist/"index.html").write_text("test"); (dist/"assets/app.js").write_text("test")
    tree=tree_hash(root,voice5.FOLDERS)
    web=tree_hash(root,("apps/courses-web/dist/index.html","apps/courses-web/dist/assets"))
    manifest=dict(format=1,folders=list(voice5.FOLDERS),treeHash=tree,web=web,
                  files={"sample.py":hashlib.sha256(b"pass\n").hexdigest()})
    sha=private_json(audit/"voice5-parity-manifest.json",manifest)
    pin=dict(parity=tree,parityManifest=sha)
    assert voice5.verify_control(root,ll,pin)==tree
    (root/"sample.py").write_text("changed")
    with pytest.raises(ValueError): voice5.verify_control(root,ll,pin)


def test_voice5_hermetic_prepare_seal_and_verify_both_arms(tmp_path,monkeypatch):
    """Exercise real lifecycle validation with every external effect replaced."""
    import contextlib
    import latency_diag
    import latency_dialogue_run
    import latency_native_memory
    import latency_runner
    import latency_voice_ops as ops
    import latency_voice_prepare as prep

    root=tmp_path.resolve()/"root"; root.mkdir(mode=0o700)
    ll=tmp_path.resolve()/"ll"; ll.mkdir(mode=0o700)
    old=tmp_path.resolve()/"old"; old.mkdir(mode=0o700)
    audit=ll/"matrix-audit"; audit.mkdir(mode=0o700)
    pin=source_pin(); approval=private_json(audit/"voice5-source-approval.json",pin)
    for i in range(1,5):
        b=ll/f"voice-memory{i}"; b.mkdir(mode=0o700)
        private_json(b/"plan.json",voice_memory_runner.allocation(str(uuid4())))
    manifest=root/"packages/courses-contracts/manifest.a1.json"
    manifest.parent.mkdir(parents=True); manifest.write_text("{}")
    deep=tmp_path.resolve()/"deep"; (deep/"venv/bin").mkdir(parents=True)
    (deep/"venv/bin/python").touch(); (deep/"src").mkdir()
    old_config=dict(run=str(uuid4()),total=voice5.LIMIT,
        profiles={r:dict(perRequest=voice5.TARIFF[r]) for r in "GXF"},
        **{r:dict(perRequest=voice5.TARIFF[r]) for r in ("tutor","grader","memory")})
    old_config["profiles"]["X"].update(tariff="dec24-xai-15",maxBytes=1024)
    private_json(old/"pilot.json",old_config)
    (old/"cost.sqlite").touch(); (old/"start-usage").write_text("fixture")
    router=tmp_path.resolve()/"router"; router.write_text("fixture"); router.chmod(0o600)
    snap=dict(last=1,through=1,spent=2_411_998,counts={r:10 for r in voice5.ARM})
    nominal={r:10*voice5.TARIFF[r] for r in voice5.ARM}
    monkeypatch.setattr(latency_block,"LL",ll)
    monkeypatch.setattr(latency_block,"OLD",old)
    monkeypatch.setattr(latency_block,"ROOT",root)
    monkeypatch.setattr(latency_block,"ledger",lambda:dict(snap))
    monkeypatch.setattr(latency_runner,"operator_lock",contextlib.nullcontext)
    monkeypatch.setattr(latency_dialogue_run,"require_reconciled",lambda *a:None)
    monkeypatch.setattr(latency_diag,"validate_billing_run",lambda *a:None)
    monkeypatch.setattr(latency_diag,"provision_courses",lambda *a:None)
    monkeypatch.setattr(latency_diag,"cluster",lambda *a:None)
    monkeypatch.setattr(latency_native_memory,"prepare",lambda:None)
    monkeypatch.setattr(ops,"nominal_snapshot",lambda *a:dict(nominal))
    monkeypatch.setattr(ops,"fingerprint",lambda *a:dict(source="fixture"))
    monkeypatch.setattr(prep,"fingerprint",lambda *a:dict(source="fixture"))
    monkeypatch.setattr(prep,"deep_root",lambda:deep)
    monkeypatch.setattr(voice5,"verify_live_sources",lambda r,l,a:voice5.selected_source(a,l))
    monkeypatch.setattr(voice5,"lineage",lambda l:voice5.pinned_lineage())
    builds=[]
    def build(args,**kwargs):
        assert args[0]==str(root/"node_modules/.bin/vite") and args[1:3]==["build","--outDir"]
        out=__import__("pathlib").Path(args[3]); out.mkdir(); (out/"index.html").write_text("fixture")
        builds.append(kwargs["env"]["VITE_COURSES_LIVE_PREPARE"])
    monkeypatch.setattr(prep,"subprocess",SimpleNamespace(run=build,DEVNULL=-3))

    base=prep.prepare(campaign="voice-memory5",source_approval=approval)
    assert builds==["1","0"]
    seal=prep.seal(campaign="voice-memory5")
    plan=json.loads((base/"plan.json").read_text())
    assert seal==ops.sha(base/"seal.json")
    a=ops.Ops(base,plan,router,root,{},seal,"A")
    a.verify_approval(plan)
    with pytest.raises((ValueError,FileNotFoundError)):
        ops.Ops(base,plan,router,root,{},seal,"D").verify_approval(plan)
    # Synthetic successful A evidence, no browser, process or ledger writer.
    (base/"run.start").touch()
    private_json(base/"A.result.json",dict(status="complete"))
    private_json(base/"A.accounting.json",dict(counts={r:0 for r in voice5.ARM}))
    ready=dict(planSha=plan["sha"],sealSha=seal,resultSha=ops.sha(base/"A.result.json"),
               accountingSha=ops.sha(base/"A.accounting.json"),snapshot=snap)
    d_approval=private_json(base/"D.ready.json",ready)
    with pytest.raises(ValueError,match="consumed"):
        ops.Ops(base,plan,router,root,{},seal,"A").verify_approval(plan)
    d=ops.Ops(base,plan,router,root,{},seal,"D",d_approval)
    d.verify_approval(plan)
    (base/"quarantine.start").touch()
    with pytest.raises(ValueError):
        ops.Ops(base,plan,router,root,{},seal,"D",d_approval).verify_approval(plan)
