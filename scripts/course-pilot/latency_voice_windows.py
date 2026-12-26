"""Read-only evidence of real Hindsight windows for the voice learner."""
import hashlib
import hmac
import json
import os
import re
import sys
import time

from services.courses.storage import digest
from latency_dialogues import profile_values
from latency_window_evidence import (wait_window, _Bound, _manifests, _proofs, _owner_claim,
                                     window_current, memory_read_probe)


def source(db, subject, enrollment, teacher, message):
    row = db.execute("""SELECT remote_receipt,agent_id,scene_id,state FROM memory_dispatch
      WHERE app_id='a' AND tenant_id='demo' AND subject_id=%s AND eid=%s AND source_id=%s""",
      (subject,enrollment,digest([message,"user"]))).fetchone()
    if (not row or row[1:] != (teacher,None,"committed") or not isinstance(row[0],dict)
        or not isinstance(row[0].get("id"),str) or not row[0]["id"]
        or type(row[0].get("rev")) is not int or row[0]["rev"]<1):
        raise ValueError("Unconfirmed personal source")
    return dict(source_id=row[0]["id"],source_rev=row[0]["rev"],persona=teacher,scene="",branch="main")


def current_windows(memory,profile,subject,src,value,*,app="a",tenant="demo"):
    """Resolve actual window IDs only after checking current owner proof again."""
    deadline=time.monotonic()+10
    m,p=_Bound(memory,deadline),_Bound(profile,deadline)
    scope=(app,tenant,subject)
    with memory.transaction():
        manifests=_manifests(m,scope,src["persona"],src["scene"],src["branch"],
                             src["source_id"],src["source_rev"])
        found=[]
        for window,status,extraction in manifests:
            if status!="summarized" or extraction!="done" or not window_current(m,window): continue
            proofs=_proofs(m,window,scope,src["source_id"],src["source_rev"],"music.instrument")
            with profile.transaction():
                valid=any(_owner_claim(p,scope,proof,receipt,"music.instrument",value) for proof,receipt in proofs)
            if valid and window_current(m,window): found.append(str(window))
    if not found: raise ValueError("Current window not proven")
    return found


def confirm(data, courses, memory, profile, wait=wait_window, resolve=current_windows, values=profile_values):
    kind=data["kind"]
    expected={"correction":("альт","гитар"),"withdrawal":("гитар",)}.get(kind)
    items=data["sources"]
    previous=data.get("previousSources",[])
    previous_windows=data.get("previousWindows",[])
    if not expected or len(items)!=len(expected) or tuple(s["value"] for s in items)!=expected:
        raise ValueError("Unexpected window request")
    if kind=="correction" and (previous or previous_windows):
        raise ValueError("Unexpected previous window")
    if kind=="withdrawal" and (len(previous)!=2 or not previous_windows
          or not all(isinstance(x,str) and re.fullmatch(r"[0-9a-f]{64}",x) for x in previous_windows)):
        raise ValueError("Missing prior correction proof")
    all_sources=[source(courses,data["subject"],data["enrollment"],data["teacher"],mid)
                 for mid in [*previous,*(item["message"] for item in items)]]
    # Revisions must be positive, but cannot make the same source a new observation.
    if len({s["source_id"] for s in all_sources})!=len(all_sources):
        raise ValueError("Duplicate source identity")
    sources=all_sources[len(previous):]
    windows=set()
    for src,value in zip(sources,expected):
        result=wait(memory,profile,app="a",tenant="demo",subject=data["subject"],value=value,**src)
        if result!={"confirmedWindows":1,"profileClaims":1}: raise ValueError("Missing profile proof")
        windows.update(resolve(memory,profile,data["subject"],src,value))
    active={v for v,state in values(profile,data["subject"]) if state=="active"}
    obsolete=("скрип",) if kind=="correction" else ("скрип","альт")
    if any(any(x in v for x in obsolete) for v in active):
        raise ValueError("Stale active profile")
    required=("альт","гитар") if kind=="correction" else ("гитар",)
    if not all(any(x in v for v in active) for x in required):
        raise ValueError("Missing current profile")
    salt=os.environ.get("COURSE_PILOT_TRACE_SALT","")
    if len(salt)<32: raise ValueError("Missing trace salt")
    def sign(value):
        return hmac.new(salt.encode(),json.dumps(value,sort_keys=True,separators=(",",":")).encode(),
                        hashlib.sha256).hexdigest()
    window_ids=sorted({sign(["window",w]) for w in windows})
    if kind=="withdrawal" and set(window_ids)&set(previous_windows):
        raise ValueError("Withdrawal reused correction window")
    proof=sign([data["subject"],kind,sources,window_ids])
    return {"confirmedSources":len(sources),"windowIds":window_ids,"proof":proof}


def main():
    import psycopg
    data=json.load(sys.stdin)
    opts=dict(autocommit=True,connect_timeout=5,options="-c default_transaction_read_only=on")
    with psycopg.connect(os.environ["COURSES_DSN"],**opts) as c, \
         psycopg.connect(os.environ["COURSE_DIALOGUE_MEMORY_DSN"],**opts) as m, \
         psycopg.connect(os.environ["COURSE_DIALOGUE_PROFILE_DSN"],**opts) as p:
        print(json.dumps(confirm(data,c,memory_read_probe(m),p)))


if __name__=="__main__": main()
