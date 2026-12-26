import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

import latency_rehearsal_client as client


def test_configuration_bundles_are_explicit_and_complete():
    keys={"MEMORY_ENGINE_WAKEUP","MEMORY_COURSE_COLD_BANK_WAIT","COURSES_ASSESSMENT_EARLY_DISPATCH"}
    assert client.configuration("0")==dict.fromkeys(keys,"0")
    assert client.configuration("1")==dict.fromkeys(keys,"1")
    with pytest.raises(ValueError):
        client.configuration("true")


def test_registered_slots_are_balanced_and_unique():
    run="53efdf19-a8f3-4603-8ca8-158627465c23"
    rows=client.schedule(run)
    assert rows==client.schedule(run)
    assert len({r["subject"] for r in rows})==len({r["slot"] for r in rows})==8
    assert {(k,f):sum(r["kind"]==k and r["wakeup"]==f for r in rows)
            for k in ("personal","role") for f in (0,1)}=={
                ("personal",0):2,("personal",1):2,("role",0):2,("role",1):2}


def test_observation_requires_matching_trace_and_distinguishes_errors(tmp_path):
    spans=tmp_path/"spans"
    status=tmp_path/"status"
    spans.write_text(json.dumps({"trace":"a"*32,"stage":"semantic_unavailable"})+"\n")
    status.write_text("1 404 "+"a"*32+"\n2 timeout "+"a"*32+"\n3 200 "+"b"*32+"\n")
    r=client.observations({"spans":str(spans),"hindsightStatus":str(status)},"a"*32,0)
    assert r["semantic"]=="unavailable" and r["hindsight"]=={"404":1,"timeout":1}
    status.write_text("4 arbitrary secret\n")
    with pytest.raises(ValueError):
        client.observations({"spans":str(spans),"hindsightStatus":str(status)},"a"*32,0)


def test_observer_flow_is_payload_free_and_bank_correlated(tmp_path):
    pytest.importorskip("requests",reason="Install requests for Hindsight observer integration tests")
    status=tmp_path/"status"
    flow=tmp_path/"flow"
    status.touch(mode=0o600)
    flow.touch(mode=0o600)
    source=Path(__file__).resolve().parent/"hindsight_observer/sitecustomize.py"
    env={k:os.environ[k] for k in ("PATH","HOME") if k in os.environ}
    env.update(PYTHONPATH=os.pathsep.join(filter(None,sys.path)),
               COURSES_HINDSIGHT_OBSERVE_FILE=str(status),COURSES_HINDSIGHT_OBSERVE_PORT="22003",
               COURSES_HINDSIGHT_OBSERVE_TRACE="1",COURSES_HINDSIGHT_OBSERVE_ERRORS="1",
               COURSES_HINDSIGHT_FLOW_FILE=str(flow),COURSE_PILOT_TRACE_SALT="x"*32)
    code="""
import requests,runpy
from types import SimpleNamespace
requests.sessions.Session.send=lambda *a,**kw:SimpleNamespace(status_code=200)
runpy.run_path(SOURCE)
s=requests.Session()
for method,suffix in [('PUT',''),('POST','/memories'),('POST','/memories/recall')]:
    s.send(SimpleNamespace(method=method,url='http://127.0.0.1:22003/v1/default/banks/private-bank'+suffix))
""".replace("SOURCE",repr(str(source)))
    subprocess.run([sys.executable,"-c",code],env=env,check=True,capture_output=True,text=True)
    lines=[x.split() for x in flow.read_text().splitlines()]
    assert [x[1:3] for x in lines]==[["put","200"],["submit","200"],["recall","200"]]
    assert len({x[3] for x in lines})==1
    assert "private-bank" not in flow.read_text()+status.read_text()


def test_observer_preserves_request_exceptions(tmp_path):
    pytest.importorskip("requests",reason="Install requests for Hindsight observer integration tests")
    source=Path(__file__).resolve().parent/"hindsight_observer/sitecustomize.py"
    status=tmp_path/"status"
    status.touch(mode=0o600)
    env={k:os.environ[k] for k in ("PATH","HOME") if k in os.environ}
    env.update(PYTHONPATH=os.pathsep.join(filter(None,sys.path)),
               COURSES_HINDSIGHT_OBSERVE_FILE=str(status),COURSES_HINDSIGHT_OBSERVE_PORT="22003",
               COURSES_HINDSIGHT_OBSERVE_TRACE="1",COURSES_HINDSIGHT_OBSERVE_ERRORS="1")
    code="""
import requests,runpy
from types import SimpleNamespace
current=None
def original(self,request,**kwargs):
    assert kwargs=={'timeout':7}
    raise current
requests.sessions.Session.send=original
runpy.run_path(SOURCE)
request=SimpleNamespace(method='POST',url='http://127.0.0.1:22003/v1/default/banks/private/memories/recall')
for current in (requests.Timeout('x'),requests.ConnectionError('x'),OSError('x')):
    try:
        requests.Session().send(request,timeout=7)
    except BaseException as got:
        assert got is current
    else:
        raise AssertionError('exception lost')
""".replace("SOURCE",repr(str(source)))
    subprocess.run([sys.executable,"-c",code],env=env,check=True,capture_output=True,text=True)
    assert [x.split()[1] for x in status.read_text().splitlines()]==["timeout","connection","error"]


def test_exercise_keeps_distinct_turn_traces(tmp_path,monkeypatch):
    import hashlib
    import hmac
    salt=tmp_path/"salt"
    salt.write_text("s"*32)
    dsn=tmp_path/"dsn"
    dsn.write_text(json.dumps({"dsn":"synthetic"}))
    keys=[]
    class Response:
        is_success=True
        def __init__(self,value): self.value=value
        def json(self): return self.value
    class Client:
        def __init__(self,**kwargs): pass
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def request(self,method,path,json=None,headers=None):
            if path.endswith("/session"): return Response({"csrf":"csrf"})
            if path.endswith("/enrollments"): return Response({"enrollmentId":"e"})
            if path.endswith("/lesson/settings"): return Response({"scopeRev":"r"})
            if path.endswith("/lesson/messages"):
                keys.append(headers["Idempotency-Key"])
                return Response({"memoryState":"ready","text":"response","messageId":str(len(keys)),
                                 "contentRev":1,"digest":"digest"})
            if path.endswith("/shown"): return Response({"status":"shown"})
            if path.endswith("/lesson"): return Response({"scopeRev":"r"})
            return Response({"enrollmentId":"e","version":1,"allowedActions":[],"state":"in_lesson"})
    class DB:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def execute(self,*args): return self
        def fetchall(self): return [("a","committed"),("b","committed")]
    monkeypatch.setattr(client.httpx,"Client",Client)
    monkeypatch.setattr(client.httpx,"HTTPTransport",lambda **kw:None)
    monkeypatch.setattr(client.psycopg,"connect",lambda *a,**kw:DB())
    report={}
    client.exercise({"subject":"synthetic","kind":"personal"},
                    {"dsnFile":str(dsn),"traceSaltFile":str(salt),"origin":"http://127.0.0.1:1"},
                    report,between=lambda _:None)
    expected=[hmac.new(("s"*32).encode(),key.encode(),hashlib.sha256).hexdigest()[:32] for key in keys]
    assert len(expected)==2 and expected[0]!=expected[1]
    assert [report["trace"],report["second"]["trace"]]==expected
    assert report["committed"] and report["second"]["committed"]
