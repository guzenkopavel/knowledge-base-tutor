"""Operator-only T012 adapter. Importing this module performs no I/O."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import secrets
import re
import subprocess
from uuid import UUID

import voice_memory_runner as protocol

ROUTES = ("G","X","F","tutor","grader","memory")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def continuation_state(base, approval, plan_sha, snapshot):
    """Verify a separately reviewed A result before admitting D."""
    ready=base/"D.ready.json"
    if not approval or not secrets.compare_digest(sha(ready),approval):
        raise ValueError("Explicit fresh D approval required")
    if (base/"quarantine.start").exists() or (base/"D.approved.start").exists() or (base/"D.started.json").exists():
        raise ValueError("Continuation consumed or quarantined")
    r=json.loads(ready.read_text())
    if (not (base/"run.start").exists() or r["planSha"]!=plan_sha
        or r["sealSha"]!=sha(base/"seal.json")
        or r["resultSha"]!=sha(base/"A.result.json")
        or r["accountingSha"]!=sha(base/"A.accounting.json")
        or r["snapshot"]!=snapshot):
        raise ValueError("A evidence or ledger changed")
    return r["snapshot"],json.loads((base/"A.accounting.json").read_text())["counts"]


def nominal_snapshot(path, snapshot):
    """Read the ledger's per-route nominal usage at the recorded boundary.

    PilotLedger checks route spend at nominal reserve values, independently
    of the reconciled global billing window.
    """
    import sqlite3
    from urllib.parse import quote
    path=Path(path).resolve(strict=True)
    last=snapshot["last"]
    if type(last) is not int or last < 0:
        raise ValueError("Invalid billing boundary")
    with sqlite3.connect("file:"+quote(str(path))+"?mode=ro",uri=True) as db:
        rows=list(db.execute("""SELECT route,count(*),sum(coalesce(actual,reserve))
            FROM dispatch WHERE state!='unsent' AND rowid<=? GROUP BY route""",(last,)))
    counts={r:n for r,n,_ in rows}
    if counts!=snapshot["counts"] or set(counts)-set(ROUTES):
        raise ValueError("Nominal history differs from billing snapshot")
    amounts={r:int(n) for r,_,n in rows}
    if any(n<0 for n in amounts.values()):
        raise ValueError("Invalid nominal history")
    return {r:amounts.get(r,0) for r in ROUTES}


def policy(old, snapshot, upper, nominal=None):
    """Build cumulative limits for the existing shared pilot ledger."""
    if old["total"] != 10_000_000 or set(snapshot["counts"]) != set(ROUTES) or set(upper) != set(ROUTES):
        raise ValueError("Invalid billing policy")
    if any(type(x) is not int or x < 0 for x in [snapshot["spent"], *snapshot["counts"].values(), *upper.values()]):
        raise ValueError("Invalid billing counts")
    if nominal is None:
        from latency_block import OLD
        nominal=nominal_snapshot(OLD/"cost.sqlite",snapshot)
    if set(nominal)!=set(ROUTES) or any(type(n) is not int or n<0 for n in nominal.values()):
        raise ValueError("Invalid nominal billing history")
    cfg=json.loads(json.dumps(old))
    tariffs={}
    for route in ROUTES:
        p=cfg["profiles"][route] if route in "GXF" else cfg[route]
        tariff=p["perRequest"]
        if type(tariff) is not int or tariff < 0 or (route in ("memory","tutor","grader") and tariff != 22000):
            raise ValueError("Unexpected tariff")
        tariffs[route]=tariff
        p["requests"]=snapshot["counts"][route]+upper[route]
        p["microUsd"]=nominal[route]+upper[route]*tariff
    if (tariffs["G"]!=120000 or tariffs["X"]!=15360 or tariffs["F"]!=0
        or cfg["profiles"]["X"]["tariff"]!="dec24-xai-15"
        or 15*cfg["profiles"]["X"]["maxBytes"]>tariffs["X"]):
        raise ValueError("Unverified voice tariff bound")
    # The registered count cap covers both arms. Money is admitted one arm at a time.
    if snapshot["spent"]>=cfg["total"]: raise ValueError("Budget exhausted")
    cfg["requests"]=sum(snapshot["counts"].values())+sum(upper.values())
    return cfg,tariffs


def admit_arm(snapshot, cfg, tariffs, arm_upper, used):
    if set(arm_upper)!=set(ROUTES) or set(used)-set(ROUTES):
        raise ValueError("Invalid arm accounting")
    for route,n in arm_upper.items():
        policy=cfg["profiles"][route] if route in "GXF" else cfg[route]
        if snapshot["counts"][route]+n>policy["requests"] or used.get(route,0)+n>2*n:
            raise ValueError("Route allowance exhausted")
    bound=sum(arm_upper[r]*tariffs[r] for r in ROUTES)
    if snapshot["spent"]+bound>cfg["total"]: raise ValueError("Next arm exceeds remaining budget")
    return bound


def absent(result):
    if result.returncode==0: return False
    error=(result.stderr or "").lower()
    if any(s in error for s in ("no such container","no such network","no such object","not found")): return True
    raise ValueError("Docker inspection failed")


def cleanup_owned(owner, arm, run=subprocess.run, *, campaign="voice-memory1"):
    UUID(owner)
    if arm not in ("A","D"): raise ValueError("Invalid resource arm")
    from latency_voice2 import arm_name
    prefix="persea-latency5-"+arm_name(campaign,arm)
    for kind,name in (("container",prefix+"-hs"),("container",prefix+"-pg"),("network",prefix+"-net")):
        fmt='{{index .Config.Labels "persea.diag"}}' if kind=="container" else '{{index .Labels "persea.diag"}}'
        result=run(["docker",kind,"inspect","--format",fmt,name],capture_output=True,text=True)
        if absent(result): continue
        if result.stdout.strip()!=owner: raise ValueError("Foreign pilot resource")
        if kind=="container":
            stopped=run(["docker","stop",name],capture_output=True,text=True)
            if stopped.returncode: raise ValueError("Owned container did not stop")
            state=run(["docker","container","inspect","--format","{{.State.Running}}",name],capture_output=True,text=True)
            if state.returncode or state.stdout.strip()!="false": raise ValueError("Container still running")
        # Preserve the owned network for the next arm and the audit trail.


def check_resource_ownership(owner, arm, run=subprocess.run, *, campaign="voice-memory1"):
    UUID(owner)
    info=run(["docker","info","--format","{{.ID}}"],capture_output=True,text=True)
    if info.returncode or not info.stdout.strip(): raise ValueError("Docker unavailable")
    if arm not in ("A","D"): raise ValueError("Invalid resource arm")
    from latency_voice2 import arm_name
    prefix="persea-latency5-"+arm_name(campaign,arm)
    for kind,name in (("container",prefix+"-hs"),("container",prefix+"-pg"),("network",prefix+"-net")):
        fmt='{{index .Config.Labels "persea.diag"}}' if kind=="container" else '{{index .Labels "persea.diag"}}'
        result=run(["docker",kind,"inspect","--format",fmt,name],capture_output=True,text=True)
        if not absent(result) and result.stdout.strip()!=owner: raise ValueError("Foreign pilot resource")


def voice_routes(slots):
    """The browser claims from the same six-slot group for each voice."""
    if len(slots)!=24 or len(set(slots))!=24:
        raise ValueError("Invalid voice slots")
    return {slot:("G","X","F","L")[i//6] for i,slot in enumerate(slots)}


def delta(rows, billing_run, upper, voices):
    counts=Counter(r[4] for r in rows)
    if (set(counts)-set(ROUTES) or any(counts[r]>upper[r] for r in counts)
        or any(r[1]!=billing_run or r[5] in ("reserved","dispatched") for r in rows)):
        raise ValueError("Unexpected or pending dispatch")
    speech_keys=set()
    for _,_,slot,ordinal,route,_,_ in rows:
        if route in "GXF" and (voices.get(slot)!=route or type(ordinal) is not int or not 0 <= ordinal < 3 or (slot,ordinal) in speech_keys):
            raise ValueError("Unbound speech dispatch")
        if route in "GXF": speech_keys.add((slot,ordinal))
    return dict(counts)


def browser_environment(base, row, trusted, dsn, credentials, secret, salt, caps, slots, *, campaign="voice-memory1"):
    arm=row["arm"]
    if arm not in ("A","D") or str(UUID(row["subject"]))!=row["subject"]:
        raise ValueError("Invalid browser identity")
    prefix="197" if arm=="A" else "199"
    env={k:trusted[k] for k in ("HOME","PATH","LANG","TMPDIR","CHROME_CHANNEL") if k in trusted}
    env.update(COURSES_TTS_DIRECTORY=str(base),COURSES_DSN=dsn,COURSES_ORIGIN=f"http://127.0.0.1:{prefix}50",
        COURSES_TTS_ISOLATED="1",COURSES_TTS_PILOT="synthetic",COURSES_MV_TEST="1",COURSES_CONTEXT_TIMEOUT="15",
        COURSES_ENGINE="deeptutor",COURSES_ROUTES="deeptutor",COURSES_VOICE_MEMORY_APPROVED="1",
        COURSES_VOICE_MEMORY_MODE="1",COURSES_DIALOGUE_MODE="1",
        LATENCY_ARM=arm,LIVE_VERSION="base" if arm=="A" else "candidate",
        COURSES_COMPANION_CONFIG=str(base/"memory"/("client-A.json" if arm=="A" else "client.json")),
        COURSE_DIALOGUE_MEMORY_DSN=credentials["memory"],COURSE_DIALOGUE_PROFILE_DSN=credentials["user-profile"],
        COURSE_DIALOGUE_SUBJECT=row["subject"],PILOT_NEW_SUBJECT=row["subject"],
        COURSE_DIALOGUE_LOGIN_FILE=str(base/"credentials"/(row["subject"]+".token")),
        PILOT_DIALOGUE_SLOTS=json.dumps(slots),COURSES_DIALOGUE_VOICE_CAPS=json.dumps(caps),
        PYTHONPATH=str(trusted["ROOT"]),COURSES_VOICE_SECRET=secret,COURSE_PILOT_TRACE_SALT=salt,
        HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",PYTHONDONTWRITEBYTECODE="1")
    from latency_voice2 import campaign_name
    env["COURSES_VOICE_CAMPAIGN"]=campaign_name(campaign)
    env["COURSES_DIALOGUE_CAMPAIGN"]=campaign+"-"+arm
    env.update(protocol_switches(arm))
    return env


def verify_browser(raw, validate):
    if not isinstance(raw,str) or len(raw)>100_000: raise ValueError("Invalid browser output")
    obj=json.loads(raw)
    if not validate(obj): raise ValueError("Browser evidence unproven")
    # Never persist raw messages, credentials or audio.
    return {"status":"complete","stages":len(obj["stages"]),"windows":obj["windows"],
            "partialVerified":True,"teacherSwitchVerified":True}


def read_progress(base,arm):
    path=base/("progress-"+arm+".jsonl")
    if not path.exists(): return []
    st=path.lstat()
    if path.is_symlink() or st.st_uid!=os.getuid() or st.st_mode & 0o077:
        raise ValueError("Unsafe progress")
    if st.st_size>32_768: raise ValueError("Oversized progress")
    out=[]
    for line in path.read_text().splitlines():
        row=json.loads(line)
        if (not isinstance(row,dict) or set(row)!={"kind","name","proof"}
            or row["kind"] not in ("stage","window")
            or row["name"] not in ("partial","repeat","other","scene1","scene2","mentor","resume","personal","correction","withdrawal")
            or (row["kind"]=="stage" and row["proof"] is not None)
            or (row["kind"]=="window" and not (isinstance(row["proof"],str) and re.fullmatch(r"[0-9a-f]{64}",row["proof"])))):
            raise ValueError("Invalid progress")
        out.append(row)
    from latency_voice_check import STAGES
    expected=[("window","correction"),*(("stage",s) for s in STAGES),("window","withdrawal")]
    if [(r["kind"],r["name"]) for r in out]!=expected[:len(out)] or len(out)>len(expected):
        raise ValueError("Out-of-order progress")
    return out


# The browser writes a start before each action and a finish even on a
# diagnostic failure. A torn final line is not accepted as evidence.
METRIC_STEPS = [
    ("fact","personal"),("correction","personal"),("guitar","personal"),
    *[("padding_before","personal")]*3,("correction_window","window"),
    ("promise","personal"),("scene1","role"),("grade_cafe_1","assessment"),
    ("partial","personal"),("repeat","personal"),("other","personal"),("scene2","role"),("mentor","mentor"),
    ("resume","role"),("personal","personal"),("withdrawal","personal"),
    ("fact_check","personal"),*[("padding_after","personal")]*2,("withdrawal_window","window"),
]
METRIC_FIELDS = {"firstPcmMs","soundObservedMs","cursorSamples","queuedSamples","sampleRate",
                 "frames","ended","stoppedPartial","asr","expectedCommitments",
                 "observedCommitments","journal","provenance","lesson","activeExercise","graded","semantic"}
AUDIO_STAGES = {"partial","repeat","other","scene1","scene2","mentor","resume","personal"}


def read_metrics(base, arm, *, complete=False):
    if arm not in ("A","D"): raise ValueError("Invalid metrics arm")
    path=base/("metrics-"+arm+".jsonl")
    try: st=path.lstat()
    except FileNotFoundError:
        if complete: raise ValueError("Missing metrics")
        return []
    import stat
    if not stat.S_ISREG(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode & 0o077 or st.st_size>65536:
        raise ValueError("Unsafe metrics")
    text=path.read_text()
    if text and not text.endswith("\n"): raise ValueError("Truncated metrics")
    lines=text.splitlines()
    if len(lines)>2*len(METRIC_STEPS): raise ValueError("Excess metrics")
    out=[]
    limits={"firstPcmMs":7200000,"soundObservedMs":7200000,"cursorSamples":600000000,
            "queuedSamples":600000000,"sampleRate":96000,"frames":100000,
            "expectedCommitments":3,"observedCommitments":3}
    booleans={"ended","stoppedPartial","asr","journal","provenance","activeExercise","graded"}
    for i,line in enumerate(lines):
        row=json.loads(line)
        name,scope=METRIC_STEPS[i//2]
        if not isinstance(row,dict) or (row.get("name"),row.get("scope"))!=(name,scope):
            raise ValueError("Unexpected metric step")
        if i%2==0:
            if set(row)!={"event","name","scope"} or row["event"]!="start":
                raise ValueError("Invalid metric start")
            continue
        if (set(row)!={"event","name","scope","status","elapsedMs"}|METRIC_FIELDS
            or row["event"]!="finish" or row["status"] not in ("complete","unproven")
            or type(row["elapsedMs"]) is not int or not 0<=row["elapsedMs"]<=7200000):
            raise ValueError("Invalid metric finish")
        for key,maximum in limits.items():
            v=row[key]
            if v is not None and (type(v) is not int or not 0<=v<=maximum):
                raise ValueError("Invalid numeric metric")
        if any(row[k] is not None and type(row[k]) is not bool for k in booleans):
            raise ValueError("Invalid boolean metric")
        if row["lesson"] not in (None,"cafe","hotel"): raise ValueError("Invalid lesson metric")
        if row["semantic"] not in (None,"confirmed","contradicted","unproven"): raise ValueError("Invalid semantic metric")
        if row["sampleRate"] is not None and row["sampleRate"]<8000:
            raise ValueError("Invalid sample rate")
        if row["status"]=="complete":
            if name in ("correction","guitar","withdrawal","fact_check") and row["semantic"]!="confirmed":
                raise ValueError("Unproven semantic metric")
            if scope not in ("window","assessment") and (row["journal"] is not True or row["provenance"] is not True):
                raise ValueError("Unproven journal metric")
            if scope=="assessment" and (row["graded"] is not True or row["lesson"]!="cafe" or row["activeExercise"] is not False):
                raise ValueError("Unproven grade metric")
            if scope not in ("window","assessment") and row["lesson"] not in ("cafe","hotel"):
                raise ValueError("Missing lesson metric")
            expected={"promise":0,"partial":1,"repeat":1,"other":2,"personal":2,
                      "withdrawal":2,"fact_check":2,"padding_after":2}.get(name)
            if row["expectedCommitments"]!=expected or (expected is not None and row["observedCommitments"]!=expected):
                raise ValueError("Unproven commitment metric")
            if name in AUDIO_STAGES:
                if (row["firstPcmMs"] is None or row["soundObservedMs"] is None or
                    not row["cursorSamples"] or row["sampleRate"] is None or not row["frames"] or
                    row["queuedSamples"] is None):
                    raise ValueError("Unproven audio metric")
                if name=="partial":
                    if row["stoppedPartial"] is not True or row["asr"] is not True or row["queuedSamples"]<=0:
                        raise ValueError("Unproven partial metric")
                elif row["ended"] is not True or row["queuedSamples"]!=0:
                    raise ValueError("Unproven complete audio")
        out.append(row)
    if complete and (len(lines)!=2*len(METRIC_STEPS) or any(r["status"]!="complete" for r in out)):
        raise ValueError("Incomplete metrics")
    return out


def partial_progress(base, arm):
    try: return read_progress(base,arm)
    except (OSError,ValueError,TypeError): return []


def partial_metrics(base, arm):
    try: return dict(status="read",steps=read_metrics(base,arm))
    except (OSError,ValueError,TypeError): return dict(status="invalid",steps=[])


BROWSER_STAGES=frozenset(("guard","browser_launch","navigation","login","course_select","lesson_prepare",
    "enrollment","settings","teaching","assessment","window","voice","evidence","finish"))


class BrowserStageError(ValueError):
    def __init__(self,stage,kind):
        super().__init__("Browser episode unproven")
        self.stage,self.kind=stage,kind


def browser_failure(stderr):
    # Ignore every other line, including browser errors that may contain input.
    matches=re.findall(rb"(?m)^VOICE_STAGE ([a-z_]+) (timeout|error|unknown)$",stderr[-4096:])
    if len(matches)==1:
        stage,kind=(part.decode("ascii") for part in matches[0])
        if stage in BROWSER_STAGES: return BrowserStageError(stage,kind)
    return BrowserStageError("unknown","unknown")


def run_browser(root,env):
    import signal
    proc=subprocess.Popen(["node","--import","tsx","apps/courses-web/tests/latency-memory-voice.ts"],
        cwd=root,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
    try:
        stdout,stderr=proc.communicate(timeout=7200)
        if proc.returncode: raise browser_failure(stderr)
        if len(stdout)>100_000: raise BrowserStageError("finish","error")
        return stdout.decode()
    except BaseException:
        try: os.killpg(proc.pid,signal.SIGTERM)
        except ProcessLookupError: pass
        try: proc.wait(timeout=10)
        except subprocess.TimeoutExpired: pass
        try: os.killpg(proc.pid,signal.SIGKILL)
        except ProcessLookupError: pass
        proc.wait()
        raise


class Ops:
    """Concrete lifecycle for the existing one-shot protocol. Only the operator calls it."""
    def __init__(self, base, plan, router, root, trusted, approval, phase, continuation=None):
        self.base,self.plan,self.router,self.root=Path(base),plan,Path(router),Path(root)
        self.trusted=dict(trusted,ROOT=str(root))
        self.approval=approval
        if phase not in ("A","D"): raise ValueError("Invalid phase")
        self.phase,self.continuation=phase,continuation
        self.expected_snapshot=plan["baseline"]
        self.processes=[];self.clusters=[];self.drained=True;self.current=None
        self.secret=None;self.credentials=None;self.last=plan["baseline"]["last"]
        self.cfg=None;self.used={};self.last_arm=None;self.boundary=plan["baseline"]["last"]

    def operator_lock(self):
        from latency_runner import operator_lock
        return operator_lock()

    def snapshot(self):
        from latency_block import ledger
        return ledger()

    def _private_json(self,path,obj):
        from latency_block import private_json
        private_json(path,obj)

    def verify_approval(self,plan):
        from latency_block import LL, OLD
        from latency_dialogue_run import require_reconciled
        from latency_diag import validate_billing_run
        protocol.verify(plan)
        from latency_block import ROOT
        from latency_voice2 import campaign_name, previous_evidence, require_fresh
        campaign=campaign_name(plan.get("campaign","voice-memory1"))
        if campaign=="voice-memory2":
            if plan.get("predecessor")!=previous_evidence(LL) or plan.get("nominal")!=nominal_snapshot(OLD/"cost.sqlite",plan["baseline"]):
                raise ValueError("New campaign provenance changed")
            require_fresh(plan,json.loads((LL/"voice-memory1/plan.json").read_text()))
        if campaign=="voice-memory3":
            from latency_voice3 import previous_evidence as third_evidence
            if plan.get("predecessor")!=third_evidence(LL) or plan.get("nominal")!=nominal_snapshot(OLD/"cost.sqlite",plan["baseline"]):
                raise ValueError("Third campaign provenance changed")
            for previous in ("voice-memory1","voice-memory2"):
                require_fresh(plan,json.loads((LL/previous/"plan.json").read_text()))
        if campaign=="voice-memory4":
            from latency_voice4 import previous_evidence as fourth_evidence, require_all_fresh
            if plan.get("predecessor")!=fourth_evidence(LL) or plan.get("nominal")!=nominal_snapshot(OLD/"cost.sqlite",plan["baseline"]):
                raise ValueError("Fourth campaign provenance changed")
            require_all_fresh(plan,LL)
        if campaign=="voice-memory5":
            from latency_voice5 import verify_live_sources, lineage, fresh
            if plan.get("source")!=verify_live_sources(ROOT,LL,plan.get("sourceApproval")):
                raise ValueError("Fifth source changed")
            if plan.get("predecessor")!=lineage(LL) or plan.get("nominal")!=nominal_snapshot(OLD/"cost.sqlite",plan["baseline"]):
                raise ValueError("Fifth provenance changed")
            fresh(plan,[json.loads((LL/("voice-memory"+str(i))/"plan.json").read_text()) for i in range(1,5)])
        if self.root != ROOT or self.base != LL/campaign or self.base.resolve(strict=True)!=self.base:
            raise ValueError("Wrong campaign")
        for p in (self.base,):
            st=p.stat()
            if p.is_symlink() or st.st_uid!=os.getuid() or st.st_mode & 0o777 != 0o700:
                raise ValueError("Unsafe campaign directory")
        if not secrets.compare_digest(sha(self.base/"seal.json"),self.approval):
            raise ValueError("Explicit seal approval required")
        if (self.base/"cost.sqlite").resolve(strict=True)!=(OLD/"cost.sqlite").resolve(strict=True):
            raise ValueError("Wrong shared ledger")
        if json.loads((self.base/"plan.json").read_text())!=plan:
            raise ValueError("Plan changed")
        if (self.base/"quarantine.start").exists():
            raise ValueError("Campaign quarantined")
        if self.phase=="A":
            if self.continuation is not None or list(self.base.glob("*.start")):
                raise ValueError("Campaign already consumed")
        else:
            self.expected_snapshot,self.used=continuation_state(
                self.base,self.continuation,plan["sha"],self.snapshot())
        if self.router.stat().st_uid!=os.getuid() or self.router.stat().st_mode & 0o077:
            raise ValueError("Unsafe operator configuration")
        old=json.loads((OLD/"pilot.json").read_text())
        validate_billing_run(old["run"],OLD/"cost.sqlite")
        cfg,tariffs=policy(old,plan["baseline"],plan["upper"])
        if tariffs != plan["tariffs"] or cfg != json.loads((self.base/"pilot.json").read_text()):
            raise ValueError("Policy changed")
        self.cfg=cfg
        self.opening_sha=sha(OLD/"start-usage")
        if json.loads((self.base/"seal.json").read_text())!=fingerprint(self.base,OLD):
            raise ValueError("Sealed source or configuration changed")
        require_reconciled(self.base/"cost.sqlite",self.expected_snapshot["last"])
        self.boundary=self.expected_snapshot["last"]

    def assert_stopped(self):
        if self.processes or self.clusters: raise ValueError("Owned stack still running")

    def assert_background_terminal(self):
        if not self.drained: raise ValueError("Background drain unproven")

    def authorize_caps(self,upper,tariffs,total):
        if upper!=self.plan["upper"] or tariffs!=self.plan["tariffs"] or total!=10_000_000 or self.cfg is None:
            raise ValueError("Unapproved limits")
        if self.snapshot()!=self.expected_snapshot: raise ValueError("Ledger changed")
        admit_arm(self.snapshot(),self.cfg,tariffs,self.plan["armUpper"],self.used)
        return self.cfg

    def claim_run(self,sha_value,cfg):
        from latency_dialogue_run import claim
        if sha_value!=self.plan["sha"] or cfg!=self.cfg: raise ValueError("Wrong registration")
        if self.phase=="A": claim(self.base/"run.start")
        else: claim(self.base/"D.approved.start")

    def claim_arm(self,arm,slot):
        from latency_dialogue_run import claim
        if arm!=self.phase or not any(r["arm"]==arm and r["slot"]==slot for r in self.plan["slots"]):
            raise ValueError("Wrong arm")
        claim(self.base/(slot+".start"))
        self.last_arm=arm
        self._private_json(self.base/(arm+".started.json"),dict(status="started",arm=arm))

    def _launch(self,args,env,cwd):
        from latency_block import start_process
        proc=start_process(args,env,cwd,self.base/"spans.jsonl")
        self.processes.append(proc)
        return proc

    def assert_arm_directory(self):
        p=self.arm_dir
        for path in (p,p/"memory",p/"credentials",p/"review"):
            st=path.lstat()
            if path.is_symlink() or st.st_uid!=os.getuid() or st.st_mode & 0o777 != 0o700:
                raise ValueError("Unsafe arm directory")
        if (p/"cost.sqlite").resolve(strict=True)!=(self.base/"cost.sqlite").resolve(strict=True):
            raise ValueError("Wrong arm ledger")
        venv=p/"memory/venv"
        expected=Path.home()/".local/share/persea-tts-pilot/memory/venv"
        if venv.exists() or venv.is_symlink():
            if not venv.is_symlink() or venv.resolve(strict=True)!=expected.resolve(strict=True):
                raise ValueError("Wrong evidence interpreter")
        if sha(p/"plan.json")!=sha(self.base/"plan.json"):
            raise ValueError("Wrong arm registration")
        if (sha(p/"manifest-setup.json")!=sha(self.base/"manifest-setup.json") or
            json.loads((self.base/"manifest-setup.json").read_text()) !=
            json.loads((self.root/"packages/courses-contracts/manifest.a1.json").read_text())):
            raise ValueError("Wrong arm manifest")
        for name in ("web-on","web-off"):
            target=self.base/name
            if not (p/name).is_symlink() or (p/name).resolve(strict=True)!=target or not (target/"index.html").is_file():
                raise ValueError("Wrong arm web build")

    def start(self,arm,cfg):
        from latency_block import LL, ROOT, wait_http
        import latency_diag as d
        import latency_native_memory as native
        self.assert_stopped()
        if cfg!=self.cfg or arm!=self.phase: raise ValueError("Unapproved stack")
        row=next(r for r in self.plan["slots"] if r["arm"]==arm)
        check_resource_ownership(self.plan["run"],arm,campaign=self.base.name)
        admit_arm(self.snapshot(),self.cfg,self.plan["tariffs"],self.plan["armUpper"],self.used)
        boundary=self.snapshot()["last"]
        self.boundary=boundary
        self._private_json(self.base/("arm-"+arm+".boundary.json"),
            dict(arm=arm,after=boundary,run=self.cfg["run"],planSha=self.plan["sha"]))
        # Allocate the existing ledger's cumulative caps only after the previous
        # arm has settled. No dispatch is possible before this private seal.
        self.arm_dir=self.base.parent/(self.base.name+"-"+arm)
        self.assert_arm_directory()
        from latency_block import OLD
        old=json.loads((OLD/"pilot.json").read_text())
        arm_cfg,_=policy(old,self.snapshot(),self.plan["armUpper"])
        if (self.arm_dir/"pilot.json").exists() or (self.arm_dir/"seal.json").exists():
            raise ValueError("Arm already registered")
        self._private_json(self.arm_dir/"pilot.json",arm_cfg)
        self._private_json(self.arm_dir/"seal.json",{
            "config":{"plan.json":sha(self.arm_dir/"plan.json")},
            "parentSeal":sha(self.base/"seal.json"),"pilotSha":sha(self.arm_dir/"pilot.json")})
        self.current=row;self.last_arm=arm;self.drained=False;self.dsn=None;self.secret=secrets.token_hex(32)
        self.credentials=json.loads((self.arm_dir/"native-pg/credentials.json").read_text())
        env={k:self.trusted[k] for k in ("HOME","PATH","LANG","TMPDIR","USER") if k in self.trusted}
        env.update(COURSES_LATENCY_ROOT=str(ROOT),COURSES_TTS_DIRECTORY=str(self.arm_dir),
            COURSES_ROUTER_ENV=str(self.router),COURSES_LATENCY_DIAG="1",COURSES_TTS_COMPARE="1",
            COURSES_DIALOGUE_MODE="1",COURSES_DIALOGUE_CAMPAIGN=self.base.name+"-"+arm,COURSES_VOICE_MEMORY_MODE="1",
            COURSES_LATENCY_NATIVE_MEMORY="1",COURSES_DIAG_OWNER=self.plan["run"],
            COURSES_LATENCY_NATIVE_DSN_FILE=str(self.arm_dir/"native-pg/credentials.json"),
            COURSES_LATENCY_MEMORY_PARALLEL="1",COURSE_SEARCH_TIMEOUT="2",COURSES_CONTEXT_TIMEOUT="15",
            COURSES_HINDSIGHT_OBSERVE_FILE=str(self.arm_dir/"hindsight-status"),PYTHONDONTWRITEBYTECODE="1",
            COURSES_DEEPTUTOR_ROOT=str(deep_root()),
            **protocol_switches(arm))
        self.native_previous=(native.HOME,native.PORT)
        native.HOME,native.PORT=self.arm_dir/"native-pg",20449
        for home,port in ((self.arm_dir/"native-pg",20449),
                          (self.arm_dir/("native-"+arm),19749 if arm=="A" else 19949)):
            d.cluster(home,port,True);self.clusters.append((home,port))
        if self.base.name=="voice-memory5":
            from latency_voice5 import fresh_resources
            self._volume_armed=fresh_resources(self.base.name,arm)
        memory=self._launch([str(ROOT/".venv/bin/python"),str(ROOT/"scripts/course-pilot/latency_memory.py"),
                             "--start","--allow-paid"],env,ROOT)
        wait_http(memory,19942,"/health/ready",360);wait_http(memory,19941,"/health",180)
        # The existing launcher writes the companion configuration before readiness.
        import time
        deadline=time.monotonic()+60
        while not (self.arm_dir/"memory/client.json").exists():
            if memory.poll() is not None or time.monotonic()>deadline: raise TimeoutError("Memory config")
            time.sleep(.2)
        client=json.loads((self.arm_dir/"memory/client.json").read_text())
        client["a"]["memory"]="http://127.0.0.1:19742"
        client_a=self.arm_dir/"memory/client-A.json"
        if client_a.exists():
            if json.loads(client_a.read_text())!=client: raise ValueError("Companion binding changed")
        else: self._private_json(client_a,client)
        native_home=self.arm_dir/"native-pg"
        password=(self.arm_dir/"memory/password").read_text().strip()
        aenv={k:env[k] for k in ("HOME","PATH","LANG","TMPDIR","PYTHONDONTWRITEBYTECODE","COURSES_HINDSIGHT_OBSERVE_FILE") if k in env}
        control=LL/"baseline-parity"
        aenv.update(COMPANION_SERVICE="memory",DATABASE_URL=self.credentials["memory"],
            HINDSIGHT_API_URL="http://127.0.0.1:19941",MEMORY_COURSE_PARALLEL_READ="0",
            **{k:v for k,v in protocol_switches(arm).items() if k.startswith("MEMORY_")},
            PYTHONPATH=str(ROOT/"scripts/course-pilot/hindsight_observer")+os.pathsep+str(control),
            MEMORY_PROFILE_ROUTES_FILE=str(self.arm_dir/"memory/profile.json"),
            PROFILE_MEMORY_ROUTES_FILE=str(self.arm_dir/"memory/memory.json"),
            USER_PROFILE_API_URL="http://127.0.0.1:19943",MEMORY_API_URL="http://127.0.0.1:19742",
            COURSES_TIMINGS="1",COURSE_VOICE_TIMINGS="1",COURSE_PILOT_TRACE_SALT=(self.arm_dir/"trace-salt").read_text(),
            MEMORY_READ_POOL_SIZE="8",MEMORY_COURSE_POOL_SIZE="4",PROFILE_CREDENTIAL_POOL_SIZE="4",
            PROFILE_REUSE_VIEW_GATE="1",COURSE_PROFILE_KEEPALIVE="1",COURSES_CONTEXT_TIMEOUT="15",
            COURSE_SEARCH_TIMEOUT="2",HINDSIGHT_FENCE_DATABASE_URL=
            f"postgresql://companion_hindsight:h{password}@127.0.0.1:19939/companion_hindsight")
        baseline=self._launch([str(self.arm_dir/"memory/venv/bin/python"),"-m","uvicorn",
            "services.common.python_app:create_app","--factory","--host","127.0.0.1","--no-access-log","--port","19742"],
            aenv,control)
        wait_http(baseline,19742)
        stack_env=dict(env,COURSES_TTS_SUBJECTS=json.dumps([["a","demo",row["subject"]]]),
                       COURSES_COMPARE_SLOT=row["slot"],COURSES_VOICE_SECRET=self.secret)
        stack=self._launch(["bash",str(ROOT/"scripts/course-pilot/latency-stack.sh"),"--allow-paid",arm],stack_env,ROOT)
        wait_http(stack,19750 if arm=="A" else 19950)

    def register_account(self,row):
        from latency_block import load_env
        from latency_diag_client import run
        if row!=self.current: raise ValueError("Wrong subject")
        arm=row["arm"];port=19750 if arm=="A" else 19950
        home=self.arm_dir/("native-A" if arm=="A" else "native-D")
        self.dsn=load_env(home/"local.env")["COURSES_DSN"]
        run(self.arm_dir,f"http://127.0.0.1:{port}",self.dsn,row["subject"],arm,row["slot"])

    def browser(self,arm,row,slots,caps):
        if row!=self.current or arm!=row["arm"]: raise ValueError("Wrong browser owner")
        salt=(self.arm_dir/"trace-salt").read_text()
        env=browser_environment(self.arm_dir,row,self.trusted,self.dsn,self.credentials,self.secret,salt,caps,slots,campaign=self.base.name)
        try:
            raw=run_browser(self.root,env)
            evidence=verify_browser(raw,self._validator())
            progress=read_progress(self.arm_dir,arm)
            metrics=read_metrics(self.arm_dir,arm,complete=True)
            self.last_metrics=metrics
            if len(progress)!=10 or [r["proof"] for r in progress if r["kind"]=="window"]!=json.loads(raw)["windowProofs"]:
                raise ValueError("Incomplete browser journal")
            self._private_json(self.base/(arm+".browser.json"),dict(status="complete",evidence=evidence,
                               progress=read_progress(self.arm_dir,arm),metrics=metrics))
            return raw
        except BaseException as exc:
            try:
                self._private_json(self.base/(arm+".browser-failure.json"),dict(status="unproven",
                    errorType=type(exc).__name__,
                    stage=exc.stage if isinstance(exc,BrowserStageError) else None,
                    failureClass=exc.kind if isinstance(exc,BrowserStageError) else None,
                    progress=partial_progress(self.arm_dir,arm),
                    metrics=partial_metrics(self.arm_dir,arm)))
            except Exception:
                # Keep the original failure even if the diagnostic journal is unwritable.
                exc.add_note("Browser failure diagnostics could not be saved")

            raise

    @staticmethod
    def _validator():
        from latency_voice_check import validate_result
        return validate_result

    def verify_browser(self,raw):
        from latency_voice_check import validate_result
        return dict(verify_browser(raw,validate_result),steps=self.last_metrics)

    def wait_course_drain(self,subject):
        from latency_block import wait_drain
        return wait_drain(self.dsn,subject)

    def wait_background(self,subject):
        from latency_window_evidence import wait_background
        result=wait_background(self.credentials["memory"],subject)
        self.drained=True
        return result

    def drain_all(self):
        if self.current is None or self.drained: return
        if not self.dsn: raise ValueError("No Courses drain binding")
        self.wait_course_drain(self.current["subject"])
        # Cleanup may precede the first window. This does not certify success.
        from latency_window_evidence import wait_quiescent
        wait_quiescent(self.credentials["memory"], self.current["subject"])
        self.drained=True

    def stop(self):
        from latency_block import stop
        import latency_diag as d
        failures=[]
        for proc in reversed(self.processes):
            try: stop(proc)
            except Exception as e: failures.append(type(e).__name__)
        if not failures: self.processes.clear()
        for home,port in reversed(self.clusters):
            try: d.cluster(home,port,False)
            except Exception as e: failures.append(type(e).__name__)
        if not failures: self.clusters.clear()
        if self.last_arm:
            cleanup_owned(self.plan["run"],self.last_arm,campaign=self.base.name)
        if self.base.name=="voice-memory5" and getattr(self,"_volume_armed",False) and not failures:
            from latency_voice5 import cleanup_voice_pg
            if cleanup_voice_pg(self.root,self.plan["run"],self.last_arm,self._volume_armed,self.drained):
                self._volume_armed=False
        if hasattr(self,"native_previous"):
            import latency_native_memory as native
            native.HOME,native.PORT=self.native_previous
            del self.native_previous
        if failures: raise RuntimeError("Owned resource cleanup unproven")
        self.current=None

    def reconcile(self):
        from latency_block import OLD
        from latency_dialogue_run import reconcile
        reconcile(self.root,OLD,self.router,self.opening_sha)

    def assert_reconciled_and_within_caps(self,cfg):
        from latency_compare import ledger_rows
        from latency_dialogue_run import billing_check,require_reconciled
        if cfg!=self.cfg: raise ValueError("Policy changed")
        rows=ledger_rows(self.boundary)
        voices=voice_routes(self.plan["voices"][self.phase]["slots"])
        phase_counts=delta(rows,cfg["run"],self.plan["armUpper"],voices)
        counts={r:self.used.get(r,0)+phase_counts.get(r,0) for r in ROUTES}
        if any(counts[r]>self.plan["upper"][r] for r in ROUTES):
            raise ValueError("Arm accounting exceeds registration")
        snap=billing_check(self.base/"cost.sqlite",self.plan["baseline"]["last"],cfg["run"],cfg["total"])
        require_reconciled(self.base/"cost.sqlite",max((r[0] for r in rows),default=self.boundary))
        if snap["spent"]>cfg["total"]: raise ValueError("Budget exceeded")
        self.used=counts
        self._private_json(self.base/((self.last_arm or "unknown")+".accounting.json"),
                           dict(counts=counts,spent=snap["spent"],through=snap["through"],last=snap["last"]))
        return counts

    def finish_arm(self,plan_sha,result):
        if plan_sha!=self.plan["sha"] or result["arm"]!=self.phase:
            raise ValueError("Incomplete arm")
        self._private_json(self.base/(self.phase+".result.json"),result)
        if self.phase=="A":
            # Operator must review this new digest before a separate D invocation.
            self._private_json(self.base/"D.ready.json",dict(planSha=plan_sha,sealSha=self.approval,
                resultSha=sha(self.base/"A.result.json"),accountingSha=sha(self.base/"A.accounting.json"),
                snapshot=self.snapshot()))

    def quarantine(self,plan_sha):
        from latency_dialogue_run import claim
        if plan_sha!=self.plan["sha"]: raise ValueError("Wrong quarantine")
        claim(self.base/"quarantine.start")
        self._private_json(self.base/"quarantine.json",dict(status="unproven",lastArm=self.last_arm))
        if self.last_arm:
            self._private_json(self.base/(self.last_arm+".failure.json"),
                dict(status="unproven",progress=partial_progress(self.arm_dir,self.last_arm) if hasattr(self,"arm_dir") else [],
                     metrics=partial_metrics(self.arm_dir,self.last_arm) if hasattr(self,"arm_dir") else None))


def protocol_switches(arm):
    from latency_dialogue_run import switches
    return dict(switches(arm),COURSES_CONFIRMED_PREDECESSOR_DISPATCH="1" if arm=="D" else "0")


def verify_speech(root,cfg):
    root=Path(root)
    speech=(root/"services/voice-api/src/providers/course-speech.ts").read_text()
    pilot=(root/"services/voice-api/src/providers/course-pilot.ts").read_text()
    router=(root/"services/voice-api/src/providers/openrouter.ts").read_text()
    required=("google/gemini-3.8-flash-lite-tts","grok-voice-tts","fish-audio/s3-pro:free",
              "'Sulafat'","'carina'")
    if not all(x in speech for x in required) or "only: ['fish-audio']" not in router:
        raise ValueError("Voice route changed")
    voice=re.search(r"fishVoice: z\.literal\('([a-z0-9]+)'\)",pilot)
    if (not voice or cfg.get("fishVoice")!=voice[1] or cfg.get("googleRoute") != "google-vertex/global"):
        raise ValueError("Unverified voice configuration")


def deep_root():
    return Path.home()/".local/share/persea-deeptutor"


def verify_voice_python():
    """Check the same interpreter used by the browser's evidence subprocess."""
    from latency_block import ROOT, LL
    python=ROOT/".venv/bin/python"
    deps=LL/"pydeps"
    if not python.is_file() or not deps.is_dir() or deps.is_symlink():
        raise ValueError("Evidence interpreter missing")
    code=("import requests,psycopg,pydantic,latency_voice_evidence,latency_mentor_evidence,"
          "services.memory.profile_projection_client,services.user_profile.claims,"
          "services.user_profile.projection,services.user_profile.projection_models;"
          "import importlib.metadata as m,json;"
          "print(json.dumps({n:m.version(n) for n in ('requests','psycopg','pydantic','urllib3')},sort_keys=True))")
    env={k:os.environ[k] for k in ("HOME","PATH","TMPDIR","LANG") if k in os.environ}
    env.update(PYTHONPATH=os.pathsep.join(map(str,(ROOT,deps,ROOT/"scripts/course-pilot"))),
               PYTHONDONTWRITEBYTECODE="1",HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1")
    result=subprocess.run([str(python),"-B","-c",code],env=env,capture_output=True,text=True,timeout=30)
    if result.returncode:
        raise ValueError("Evidence interpreter dependencies unavailable")
    versions=json.loads(result.stdout)
    digest=hashlib.sha256()
    for path in sorted(deps.rglob("*")):
        if path.is_symlink(): raise ValueError("Unexpected evidence dependency link")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix!=".pyc":
            digest.update(str(path.relative_to(deps)).encode()+b"\0")
            digest.update(bytes.fromhex(sha(path)))
    return dict(versions=versions,executableSha=sha(python.resolve(strict=True)),depsSha=digest.hexdigest())


def fingerprint(base,old):
    import latency_diag as d
    previous=d.BASE
    try:
        d.BASE=base
        result=d.fingerprint()
    finally:
        d.BASE=previous
    from latency_block import ROOT, LL
    engine=("services/courses/engine/deeptutor","services/courses/engine/routes.py")
    control=LL/"baseline-parity"
    current=d.tree_hash(ROOT,engine)
    if current!=d.tree_hash(control,engine):
        raise ValueError("LearningEngine implementations differ")
    cfg=json.loads((base/"pilot.json").read_text())
    verify_speech(ROOT,cfg)
    verify_speech(control,cfg)
    for name in ("services/voice-api/src/providers/course-speech.ts",
                 "services/voice-api/src/providers/course-pilot.ts",
                 "services/voice-api/src/providers/pilot-ledger.ts"):
        # A loads voice code from baseline-parity; D loads ROOT. Both use the root measurement harness.
        if not (ROOT/name).is_file(): raise ValueError("Missing voice implementation")
    result["learningEngine"]=current
    result["deepTutorSource"]=d.tree_hash(deep_root(),("src","pyproject.toml","uv.lock"))
    result["evidencePython"]=verify_voice_python()
    result["opening"]=sha(old/"start-usage")
    result["protocol"]=sha(base/"plan.json")
    return result
