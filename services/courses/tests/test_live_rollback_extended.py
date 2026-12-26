import json
import os
from pathlib import Path
import socketserver
import subprocess
import threading

import pytest

if os.getenv("ROLLBACK_STUDY_ISOLATED") != "1":
    pytest.skip("requires private rollback-study runner", allow_module_level=True)

from services.courses.tests.test_live_rollback import (
    isolated as isolated, Bridge, mode, enroll_memory, subject_for, snapshot, confirm, FLAGS)
from services.courses.tests.test_course_message_races import prepare
from services.courses.interaction import dispatch, messages
from services.courses.storage import connect
from services.courses import worker, lesson

def setup(mp):
    mp.setenv("COURSES_VOICE_SECRET","synthetic-extended-only")
    mp.setenv("COURSES_ENGINE","reference")
    mp.setenv("COURSES_ROUTES","reference")
    mp.setattr(dispatch,"Companion",Bridge)
    mp.setattr(messages,"_style",lambda *a:None)
    mp.setattr(messages,"generate",lambda *a,**kw:("Synthetic response.",None))
    students=[]
    for _ in range(2):
        c,p,token,version,body=prepare(mp,True)
        subject=subject_for(token)
        enroll_memory(subject)
        students.append((c,p,subject,version,body))
    assert students[0][2]!=students[1][2] and students[0][1]!=students[1][1]
    return students

def grant(c,p,protocol,variant):
    view=c.get(p)
    if view["current"] is None:
        assert "next" in view["allowedActions"]
        c.post(p+"/actions",{"action":"next"},view["version"])
        while worker.tick(lesson.apply): pass
        view=c.get(p)
    card=view["current"]
    assert card is not None
    if not card["shown"]:
        c.post(p+"/deliveries/"+card["deliveryId"]+"/ack",
               {"attemptId":card["attemptId"],"digest":card["digest"],"status":"shown"},view["version"])
    l=c.get(p+"/lesson")
    body={k:l[k] for k in ("generation","modeRev","scopeRev","lessonId")}
    if protocol=="course.v2": body["protocol"]=protocol
    endpoint=("calls" if protocol=="course.v1" else
              "live-call-preparations" if variant=="D" else "live-calls")
    result=c.post(p+"/lesson/"+endpoint,body,c.get(p)["version"])
    card=c.get(p)["current"]
    return dict(callId=result["callId"],ticket=result["ticket"],
                deliveryId=card["deliveryId"],contentRev=card["digest"])

@pytest.mark.parametrize("variant",["A","D"])
def test_text_two_students_memory(isolated,variant):
    mp=isolated
    students=setup(mp)
    mp.delenv("COURSES_VOICE_SECRET",raising=False)
    markers=["Synthetic amber cello","Synthetic violet flute"]
    with mode(mp,variant,students[0][0]):
        for (c,p,subject,v,body),marker in zip(students,markers):
            capabilities=c.get(p+"/lesson/live-capabilities")
            assert not capabilities["autoSpeak"] and capabilities["protocols"]==["course.v1"]
            result=c.post(p+"/lesson/messages",dict(body,text=marker),v)
            confirm(c,p,result["messageId"])
            assert dispatch.pump(result["messageId"])
        packets=[Bridge("a","demo",s[2],"tutor").context("Synthetic lookup") for s in students]
        for i,packet in enumerate(packets):
            serialized=json.dumps(packet,ensure_ascii=False)
            assert markers[i] in serialized and markers[1-i] not in serialized
            assert Bridge("a","demo",students[i][2],"tutor").valid(packet["packet_id"])
            assert not Bridge("a","demo",students[1-i][2],"tutor").valid(packet["packet_id"])
        before=[snapshot(s[2]) for s in students]
    with mode(mp,"A",students[0][0]):
        assert [snapshot(s[2]) for s in students]==before
    with mode(mp,"D",students[0][0]):
        assert [snapshot(s[2]) for s in students]==before

@pytest.mark.parametrize("variant",["A","D"])
@pytest.mark.parametrize("protocol",["course.v1","course.v2"])
def test_voice_two_students(isolated,variant,protocol):
    mp=isolated
    students=setup(mp)
    root=Path(os.environ["ROLLBACK_STUDY_ROOT"])
    bridge=root/"b"
    seen=[[],[]]
    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads=True
    lock=threading.Lock()
    with mode(mp,variant,students[0][0]):
        grants=[grant(c,p,protocol,variant) for c,p,*_ in students]
        assert grants[0]["callId"]!=grants[1]["callId"]
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    req=json.loads(self.rfile.readline(65537))
                    i=req["index"]
                    assert i in (0,1)
                    with lock:
                        if "control" in req:
                            target=req["control"]
                            assert target in ("A",variant)
                            for flag in FLAGS: mp.setenv(flag,"1" if target=="D" else "0")
                            result={}
                        elif "event" not in req: result=grants[i]
                        else:
                            ev=req["event"]
                            assert ev["callId"]==grants[i]["callId"]
                            assert ev["type"].startswith(protocol+".")
                            seen[i].append(ev["type"])
                            response=students[i][0].c.post("/internal/"+protocol.replace(".","-")+"/turn-events",
                                json=ev,headers={"authorization":"Bearer synthetic-extended-only"})
                            assert response.status_code==200, response.status_code
                            result=response.json()
                    reply={"ok":True,"body":result}
                except Exception as e:
                    reply={"ok":False,"error":type(e).__name__}
                self.wfile.write(json.dumps(reply).encode()+b"\n")
        server=Server(str(bridge),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        try:
            env={k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR") if k in os.environ}
            env.update(ROLLBACK_STUDY_ROOT=str(root),ROLLBACK_STUDY_REPO=os.environ["ROLLBACK_STUDY_REPO"],
                       ROLLBACK_STUDY_ISOLATED="1",ROLLBACK_VOICE_SOCKET=str(bridge),
                       STUDY_PROTOCOL=protocol,STUDY_VARIANT=variant,TSX_DISABLE_CACHE="1")
            subprocess.run(["node","--import","tsx",str(Path(__file__).with_name("live_rollback_two_learners.mts"))],
                           env=env,cwd=env["ROLLBACK_STUDY_REPO"],check=True,timeout=30)
            assert all(protocol+".speak" in events for events in seen)
            assert all(protocol+".playback" in events for events in seen)
            assert all(protocol+".closed" in events for events in seen)
            with connect() as db:
                counts=[db.execute("SELECT count(*) FROM call_grants WHERE subject_id=%s",(s[2],)).fetchone()[0] for s in students]
                assert counts==[1,1]
        finally:
            server.shutdown();server.server_close();bridge.unlink(missing_ok=True);thread.join(3)

@pytest.mark.parametrize("variant",["A","D"])
@pytest.mark.parametrize("protocol",["course.v1","course.v2"])
def test_admission_disconnect_revokes_real_grant(isolated,variant,protocol):
    mp=isolated
    students=setup(mp)
    root=Path(os.environ["ROLLBACK_STUDY_ROOT"])
    bridge=root/"b"
    class Server(socketserver.ThreadingUnixStreamServer):
        daemon_threads=True
    events=[]
    with mode(mp,variant,students[0][0]):
        c,p,subject,*_=students[0]
        granted=grant(c,p,protocol,variant)
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    req=json.loads(self.rfile.readline(65537))
                    if "event" not in req: result=granted
                    else:
                        event=req["event"]
                        assert event["callId"]==granted["callId"]
                        assert event["type"].startswith(protocol+".")
                        response=c.c.post("/internal/"+protocol.replace(".","-")+"/turn-events",
                            json=event,headers={"authorization":"Bearer synthetic-extended-only"})
                        assert response.status_code==200, response.status_code
                        events.append(event["type"])
                        result=response.json()
                    reply={"ok":True,"body":result}
                except Exception as e:
                    reply={"ok":False,"error":type(e).__name__}
                self.wfile.write(json.dumps(reply).encode()+b"\n")
        server=Server(str(bridge),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            env={k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR") if k in os.environ}
            env.update(ROLLBACK_STUDY_ROOT=str(root),ROLLBACK_STUDY_REPO=os.environ["ROLLBACK_STUDY_REPO"],
                ROLLBACK_VOICE_SOCKET=str(bridge),STUDY_PROTOCOL=protocol,TSX_DISABLE_CACHE="1")
            subprocess.run(["node","--import","tsx",str(Path(__file__).with_name("admission_pg.mts"))],
                env=env,cwd=env["ROLLBACK_STUDY_REPO"],check=True,timeout=20)
            assert events==[protocol+".open",protocol+".closed"]
            with connect() as db:
                row=db.execute("SELECT opened,revoked FROM call_grants WHERE call_id=%s",
                               (granted["callId"],)).fetchone()
                assert row==(True,True)
        finally:
            server.shutdown();server.server_close();bridge.unlink(missing_ok=True);thread.join(3)
