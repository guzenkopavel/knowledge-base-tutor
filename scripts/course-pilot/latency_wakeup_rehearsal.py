"""Free rehearsal of Courses enrollment with isolated Memory and Hindsight.

Requires macOS sandbox-exec and cached Docker images. The sandbox denies
non-loopback network traffic. Hindsight runs on an internal Docker network
with a synthetic provider. No paid model controller or router starts.
"""
import argparse
import ctypes
import json
import os
from pathlib import Path
import secrets
import shutil
from contextlib import contextmanager
import socket
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

from latency_block import LL, ROOT, load_env, start_process, stop, wait_http
from latency_provision import write_private
import latency_diag as diag
import latency_native_memory as native

SANDBOX = '(version 1)(allow default)(deny network-outbound)(allow network-outbound (remote ip "localhost:*"))(allow network-outbound (remote unix))'


def ports():
    for base in range(21000,29000,20):
        sockets = []
        try:
            for port in range(base,base+10):
                sock = socket.socket()
                sockets.append(sock)
                sock.bind(("127.0.0.1",port))
            return base
        except OSError:
            pass
        finally:
            for sock in sockets:
                sock.close()
    raise RuntimeError("No free loopback port range")


def cluster(home, port, start):
    # sandbox-exec disallows ps. The fresh private data directory and
    # postmaster.pid bind pg_ctl to this rehearsal's own cluster.
    data = home/"data"
    marker = home/".provisioned"
    args = [str(native.BIN/"pg_ctl"),"-D",str(data)]
    if start:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1",port))
        if (data/"postmaster.pid").exists():
            raise ValueError("Rehearsal cluster already running")
        if marker.exists():
            old = json.loads(marker.read_text())
            if old["data"] != str(data) or old["port"] != port:
                raise ValueError("Unexpected prior cluster marker")
            marker.unlink()
        subprocess.run(args+["-l",str(home/"pg.log"),"-o",
            f"-h 127.0.0.1 -p {port} -c unix_socket_directories=", "-w","start"],
            check=True,stdout=subprocess.DEVNULL)
        from latency_block import private_json
        try:
            private_json(marker,dict(data=str(data),port=port,pid=int((data/"postmaster.pid").read_text().splitlines()[0])))
        except BaseException:
            subprocess.run(args+["-m","fast","-w","stop"],check=True,stdout=subprocess.DEVNULL)
            raise
    else:
        lines = (data/"postmaster.pid").read_text().splitlines()
        record = json.loads(marker.read_text())
        if (record["data"] != str(data) or record["port"] != port or record["pid"] != int(lines[0])
                or lines[1] != str(data) or int(lines[3]) != port):
            raise ValueError("Rehearsal cluster identity mismatch")
        subprocess.run(args+["-m","fast","-w","stop"],check=True,stdout=subprocess.DEVNULL)


def cleanup_docker(prefix, owner):
    def inspect(kind,name):
        args = ["docker",kind,"inspect","--format",
                '{{index .Config.Labels "persea.probe"}}' if kind=="container"
                else '{{index .Labels "persea.probe"}}',name]
        return subprocess.run(args,capture_output=True,text=True)
    for suffix in ("-hs","-stub","-pg"):
        name = prefix+suffix
        result = inspect("container",name)
        if result.returncode==0 and result.stdout.strip()==owner:
            subprocess.run(["docker","rm","-f","-v",name],check=True,stdout=subprocess.DEVNULL)
    result = inspect("network",prefix+"-net")
    if result.returncode==0 and result.stdout.strip()==owner:
        subprocess.run(["docker","network","rm",prefix+"-net"],check=True,stdout=subprocess.DEVNULL)


@contextmanager
def private_temp():
    directory = Path(tempfile.mkdtemp(prefix="wakeup-rehearsal-",dir=LL))
    try:
        yield directory
    finally:
        # Never delete a data directory while its PostgreSQL server is alive.
        if list(directory.glob("*/data/postmaster.pid")):
            raise RuntimeError("Rehearsal data retained because a cluster is still running")
        shutil.rmtree(directory)


def worker(flag, diagnose=False):
    from latency_rehearsal_client import configuration
    config = configuration(flag)
    if flag not in ("0","1"):
        raise ValueError("Invalid rehearsal flag")
    lib = ctypes.CDLL("/usr/lib/libsandbox.dylib")
    lib.sandbox_check.restype = ctypes.c_int
    if lib.sandbox_check(os.getpid(),b"network-outbound",0) != 1:
        raise ValueError("Outbound network sandbox required")
    os.environ.update(COURSES_LATENCY_DRY="1",COURSES_LATENCY_DRY_DIR="dry2")
    import latency_memory as memory
    owner = str(uuid4())
    prefix = "persea-wakeup-rehearsal-"+owner[:12]
    base_port = ports()
    with private_temp() as base:
        memory.BASE, memory.WORK = base, base/"memory/derived"
        os.environ["COURSES_LATENCY_NATIVE_MEMORY"] = "1"
        os.environ["COURSES_LATENCY_NATIVE_DSN_FILE"] = str(base/"native-pg/credentials.json")
        native.HOME, native.PORT = base/"native-pg", base_port+8
        diag.cluster = cluster
        processes = []
        native_started = courses_started = False
        try:
            native.prepare()
            native_started = True
            diag.provision_courses(base/"courses-pg",base_port+9)
            memory.prepare()
            # Reuse the established internal-network dry stack with unique
            # names, a fresh directory and a dynamically selected port range.
            replacements = {"persea-latency5-dry":prefix,"10.235.252.0/28":"10.236.2.0/28"}
            replacements.update({str(19939+i):str(base_port+i) for i in range(8)})
            fake = memory.WORK/"fake.py"
            fake.write_text((ROOT/"scripts/course-pilot/latency_rehearsal_provider.py").read_text())
            bridge = memory.WORK/"bridge.py"
            bridge.write_text((ROOT/"scripts/course-pilot/latency_bridge.py").read_text())
            for file in (memory.WORK/"start.sh",memory.WORK/"serve.py",memory.WORK/"hindsight_run.py",
                         memory.WORK/"proxy.py",fake,bridge):
                text = file.read_text()
                for old,new in replacements.items():
                    text = text.replace(old,new)
                if file.name=="start.sh":
                    text = text.replace(str(ROOT/"scripts/course-pilot/latency_fake_proxy.py"),str(fake))
                    text = text.replace("$COURSES_LATENCY_ROOT/scripts/course-pilot/latency_fake_proxy.py",str(fake))
                    if str(fake) not in text or "latency_fake_proxy.py:/stub.py" in text:
                        raise ValueError("Synthetic container mount mismatch")
                if file.name=="serve.py":
                    prelude = ("import os as _os\n"
                        f"assert all(_os.environ.get(k)==v for k,v in {config!r}.items())\n"
                        "assert _os.environ['MEMORY_COURSE_PARALLEL_READ']=='1'\n"
                        "assert _os.environ['COURSE_SEARCH_TIMEOUT']=='2'\n"
                        "assert _os.environ['COURSES_CONTEXT_TIMEOUT']=='15'\n"
                        "assert _os.environ['COURSES_TIMINGS']=='1'\n")
                    # Insert after the module docstring and future imports.
                    lines=text.splitlines(keepends=True)
                    import ast
                    tree=ast.parse(text)
                    pos=tree.body[0].end_lineno if isinstance(tree.body[0],ast.Expr) else 0
                    lines.insert(pos,prelude)
                    text="".join(lines)
                if file.name=="start.sh":
                    text=text.replace('export PYTHONPATH="$PWD" PYTHONDONTWRITEBYTECODE=1',
                        'export PYTHONPATH="$COURSES_LATENCY_ROOT/scripts/course-pilot/hindsight_observer:$PWD" PYTHONDONTWRITEBYTECODE=1')
                file.write_text(text)
            write_private(base/"hindsight-status","")
            write_private(base/"hindsight-flow","")
            write_private(base/"router.env","OPENROUTER_API_KEY=synthetic\nOPENROUTER_LLM_MODEL=deepseek/deepseek-v4.1-flash-1214\n")
            write_private(base/"memory/proxy",secrets.token_hex(32)) if not (base/"memory/proxy").exists() else None
            env = {k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR") if k in os.environ}
            trace_salt=secrets.token_hex(32)
            env.update(COURSE_PILOT_TRACE_SALT=trace_salt,COURSES_TIMINGS="1",COURSES_LATENCY_ROOT=str(ROOT),COURSES_TTS_DIRECTORY=str(base),
                COURSES_TTS_ISOLATED="1",COURSES_TTS_PILOT="synthetic",COURSES_LATENCY_DRY="1",
                COURSES_LATENCY_DRY_DIR="dry2",COURSES_LATENCY_NATIVE_MEMORY="1",
                COURSES_LATENCY_NATIVE_DSN_FILE=str(native.HOME/"credentials.json"),
                COURSES_PROBE_OWNER=owner,COURSES_ROUTER_ENV=str(base/"router.env"),
                **config, MEMORY_COURSE_PARALLEL_READ="1",
                COURSE_SEARCH_TIMEOUT="2", COURSES_CONTEXT_TIMEOUT="15",
                COURSES_HINDSIGHT_OBSERVE_FILE=str(base/"hindsight-status"),
                COURSES_HINDSIGHT_OBSERVE_PORT=str(base_port+2), COURSES_HINDSIGHT_OBSERVE_TRACE="1", COURSES_HINDSIGHT_OBSERVE_ERRORS="1",
                COURSES_HINDSIGHT_FLOW_FILE=str(base/"hindsight-flow"),
                PYTHONDONTWRITEBYTECODE="1")
            # The stub accepts embeddings only and never forwards a request.
            def launch(args,e=env,cwd=ROOT):
                proc = start_process(args,e,cwd,base/"spans.jsonl")
                processes.append(proc)
                return proc
            launch([sys.executable,str(fake)])
            launch([sys.executable,str(bridge)])
            mem = launch(["bash",str(memory.WORK/"start.sh")])
            wait_http(mem,base_port+3,"/health/ready",360)
            wait_http(mem,base_port+2,"/health",180)
            route = None
            if diagnose:
                # Probe only the configured synthetic embedding service inside
                # the owned, internal-network Hindsight container.
                check = """
import json,os,urllib.request,urllib.error,socket
try:
    base=os.environ['HINDSIGHT_API_EMBEDDINGS_OPENAI_BASE_URL']
    if base != os.environ['PROBE_EXPECTED_BASE']: raise ValueError('configuration')
    req=urllib.request.Request(base+'/embeddings',data=json.dumps({'input':'synthetic probe','model':'offline-dry2'}).encode(),
        headers={'Authorization':'Bearer '+os.environ['HINDSIGHT_API_EMBEDDINGS_OPENAI_API_KEY'],'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=10) as r:
        value=json.load(r)
        if r.status!=200 or len(value['data'][0]['embedding'])!=1536: raise ValueError('response')
    print('ok')
except urllib.error.HTTPError:
    print('http')
except urllib.error.URLError:
    print('connection')
except (ValueError,KeyError,IndexError):
    print('configuration_or_response')
except Exception:
    print('error')
"""
                check = "import os\nos.environ['PROBE_EXPECTED_BASE']="+repr(
                    f"http://{prefix}-stub:{base_port+1}/v1")+"\n"+check
                probe = subprocess.run(["docker","exec",prefix+"-hs","/app/api/.venv/bin/python","-c",check],
                                       capture_output=True,text=True,timeout=30)
                result=probe.stdout.strip()
                route = {"configuredAndReachable":probe.returncode==0 and result=="ok",
                         "category":result if result in ("ok","http","connection","configuration_or_response","error") else "probe_error"}
                if not route["configuredAndReachable"]:
                    print(json.dumps({"embeddingRoute":route}),flush=True)
                if not route["configuredAndReachable"]:
                    raise RuntimeError("Synthetic embedding route failed")
            diag.cluster(base/"courses-pg",base_port+9,True)
            courses_started = True
            course_env = load_env(base/"courses-pg/local.env")
            origin = f"http://127.0.0.1:{base_port+7}"
            course_env = {**env,**course_env,"COURSES_ORIGIN":origin,
                "COURSES_COMPANION_CONFIG":str(base/"memory/client.json"),
                "COURSES_ENGINE":"reference","COURSES_ROUTES":"reference",
                "PYTHONPATH":str(ROOT)}
            if any(course_env.get(key) != value for key,value in config.items()):
                raise ValueError("Courses rehearsal configuration mismatch")
            python = str(ROOT/".venv/bin/python")
            for suffix in ([],[str(base/"manifest-setup.json")]):
                if suffix:
                    continue
                subprocess.run([python,"-m","services.courses.pilot","--publish",*suffix],
                    env=course_env,cwd=ROOT,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            manifest = json.loads((ROOT/"packages/courses-contracts/manifest.a1.json").read_text())
            manifest["edition"]="2"
            from latency_block import private_json
            private_json(base/"manifest-setup.json",manifest)
            subprocess.run([python,"-m","services.courses.pilot","--publish",str(base/"manifest-setup.json")],
                env=course_env,cwd=ROOT,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            for module in ("worker","transfer","interaction.dispatch"):
                launch([python,"-m","services.courses."+module],course_env)
            api = launch([python,"-m","uvicorn","services.courses.http:create_app","--factory",
                          "--host","127.0.0.1","--port",str(base_port+7),"--no-access-log"],course_env)
            wait_http(api,base_port+7)
            # Exercise the same API driver as the paid experiment. The sandbox
            # denies external network access; only this API process substitutes
            # the provider response, and the local controller never bills.
            import socketserver
            import threading
            class Meter(socketserver.StreamRequestHandler):
                def handle(self):
                    value = json.loads(self.rfile.readline(4096))
                    if value.get("route") == "tutor":
                        self.wfile.write(b'{"approved":true}\n')
                    else:
                        self.wfile.write(b'{"approved":false}\n')
            meter = socketserver.UnixStreamServer(str(base/"control.sock"),Meter)
            threading.Thread(target=meter.serve_forever,daemon=True).start()
            shim = base/"shim"
            shim.mkdir(mode=0o700)
            (shim/"sitecustomize.py").write_text('import json\nimport httpx\nfrom services.courses.interaction import messages\ndef fake(url, **options):\n    if url != "https://openrouter.ai/api/v1/chat/completions":\n        raise RuntimeError("Unexpected provider")\n    content = json.dumps({"text":"Давайте продолжим занятие.","kind":"reply"})\n    return httpx.Response(200, json={"choices":[{"message":{"content":content}}]}, request=httpx.Request("POST",url))\nmessages._post = fake\n')
            # Restart only the Courses API with the synthetic provider shim.
            stop(api)
            course_env["PYTHONPATH"] = str(shim)+os.pathsep+str(ROOT)
            course_env["COURSES_TIMINGS"] = "1"
            course_env["COURSE_PILOT_TRACE_SALT"] = trace_salt
            api = launch([python,"-m","uvicorn","services.courses.http:create_app","--factory",
                          "--host","127.0.0.1","--port",str(base_port+7),"--no-access-log"],course_env)
            wait_http(api,base_port+7)
            import httpx
            logins = json.loads((base/"courses-pg/logins.json").read_text())
            results = []
            with httpx.Client(base_url=origin,trust_env=False,timeout=30,follow_redirects=False) as client:
                for app in ("a","b"):
                    client.cookies.clear()
                    def post(path,body,csrf=None,version=None):
                        headers={"Origin":origin,"Idempotency-Key":str(uuid4())}
                        if csrf: headers["X-CSRF-Token"]=csrf
                        if version is not None: headers["If-Match"]=f'"{version}"'
                        response=client.post(path,json=body,headers=headers)
                        if not response.is_success: raise RuntimeError("Courses HTTP "+str(response.status_code))
                        return response.json()
                    csrf=post("/v1/courses/session",{"token":logins[app+"-student"]})["csrf"]
                    enrollment=post("/v1/courses/enrollments",{"course":"english-foundations","edition":"2"},csrf)
                    path="/v1/courses/enrollments/"+enrollment["enrollmentId"]
                    def current():
                        deadline=time.monotonic()+60
                        while time.monotonic()<deadline:
                            response=client.get(path)
                            response.raise_for_status()
                            value=response.json()
                            if not value.get("pendingOperation") and value.get("state")!="provisioning":
                                return value
                            time.sleep(.1)
                        raise TimeoutError("Enrollment")
                    state=current()
                    if "start" in state["allowedActions"]:
                        post(path+"/actions",{"action":"start"},csrf,state["version"])
                    state=current()
                    response=client.get(path+"/lesson")
                    response.raise_for_status()
                    lesson=response.json()
                    if not lesson.get("lessonId"):
                        raise RuntimeError("Missing lesson")
                    results.append({"app":app,"lesson":True,"state":state.get("state")})
            from latency_rehearsal_client import exercise, observations
            from latency_block import private_json
            private_json(base/"courses-dsn.json", {"dsn":course_env["COURSES_DSN"]})
            runtime = {"origin":origin,"dsnFile":str(base/"courses-dsn.json"),
                       "traceSaltFile":str(base/"trace-salt"),"spans":str(base/"spans.jsonl"),
                       "hindsightStatus":str(base/"hindsight-status")}
            write_private(base/"trace-salt",course_env["COURSE_PILOT_TRACE_SALT"])
            trials = []
            subjects = []
            direct = {"attempted":False}
            try:
                samples = (
                    ("personal","Я играю на гитаре. Объясняй по-русски.","Как попросить помощь в поездке?"),
                    ("role","Could I get a cup of tea, please?","Could I have some water too?"),
                    ("personal","Я играю на альте. Объясняй по-русски.","Как сказать это вежливо?"),
                    ("role","Can I have a room for two nights?","Is breakfast included?"),
                )
                for kind,text,follow in (samples[:1] if diagnose else samples):
                    report = {}
                    start=Path(runtime["hindsightStatus"]).stat().st_size
                    try:
                        subject=str(uuid4())
                        def wait_worker(_):
                            memory_dsn=json.loads((native.HOME/"credentials.json").read_text())["memory"]
                            import psycopg
                            deadline=time.monotonic()+45
                            with psycopg.connect(memory_dsn,autocommit=True,options="-c default_transaction_read_only=on") as db:
                                while True:
                                    counts=dict(db.execute("""SELECT status,count(*) FROM memory_engine_jobs
                                      WHERE app_id='a' AND tenant_id='demo' AND user_id=%s GROUP BY status""",
                                      (subject,)).fetchall())
                                    if counts.get("polling",0) or counts.get("published",0):
                                        report["workerPublished"]=counts.get("published",0)
                                        report["workerStates"]=counts
                                        return
                                    if time.monotonic()>=deadline:
                                        report["workerStates"]=counts
                                        raise RuntimeError("Submit not confirmed")
                                    time.sleep(.2)
                        subjects.append(subject)
                        exercise({"subject":subject,"kind":kind,"text":text,"follow":follow},runtime,report,
                                 wait_worker if diagnose else (lambda _: None),drain_seconds=30 if diagnose else 2)
                    except Exception as exc:
                        report["errorType"]=type(exc).__name__
                    evidence=observations(runtime,report["trace"],start) if report.get("trace") else {}
                    trials.append({"kind":kind,"shown":report.get("shown",False),
                        "committed":report.get("committed",False),"memory":report.get("memory","unknown"),
                        "errorType":report.get("errorType"),"replyMs":report.get("replyMs"),
                        "semantic":evidence.get("semantic","unknown"),"hindsight":evidence.get("hindsight",{}),
                        **({"workerPublished":report.get("workerPublished",0),"workerStates":report.get("workerStates",{}),
                           "dispatchStates":report.get("dispatchStates",{}),
                           "second":{k:v for k,v in report.get("second",{}).items() if k in ("shown","committed","memory","replyMs")}}
                           if diagnose else {})})
                    if report.get("second",{}).get("trace"):
                        # A second trace is independently correlated with the same status file.
                        second=observations(runtime,report["second"]["trace"],start)
                        trials[-1].setdefault("second",{}).update(
                            {k:v for k,v in report["second"].items() if k in ("shown","committed","memory","replyMs")},
                            semantic=second["semantic"],hindsight=second["hindsight"])
                    if diagnose:
                        # Read only the bank identifier created by this subject's
                        # normal worker. Pass it via stdin, never argv or output.
                        memory_dsn=json.loads((native.HOME/"credentials.json").read_text())["memory"]
                        import psycopg
                        with psycopg.connect(memory_dsn,options="-c default_transaction_read_only=on") as db:
                            banks=[r[0] for r in db.execute("""SELECT DISTINCT bank_id FROM memory_engine_jobs
                                WHERE app_id='a' AND tenant_id='demo' AND user_id=%s
                                AND status IN ('polling','published')""",(subject,)).fetchall()]
                        if len(banks)==1:
                            code="""
import json,sys,time,urllib.request,urllib.error
bank=json.load(sys.stdin)['bank']
req=urllib.request.Request('http://127.0.0.1:8888/v1/default/banks/'+bank+'/memories/recall',
    data=json.dumps({'query':'synthetic guitar','max_tokens':1500}).encode(),
    headers={'Content-Type':'application/json'})
start=time.monotonic_ns()
try:
    with urllib.request.urlopen(req,timeout=10) as r:
        value=json.load(r)
        result={'status':r.status,'results':len(value.get('results',[]))}
except urllib.error.HTTPError as exc:
    result={'status':exc.code}
except TimeoutError:
    result={'status':'timeout'}
except urllib.error.URLError:
    result={'status':'connection'}
except Exception:
    result={'status':'error'}
result['ms']=round((time.monotonic_ns()-start)/1_000_000,1)
print(json.dumps(result))
"""
                            probe=subprocess.run(["docker","exec","-i",prefix+"-hs","/app/api/.venv/bin/python","-c",code],
                                input=json.dumps({"bank":banks[0]}),capture_output=True,text=True,timeout=20)
                            if probe.returncode==0:
                                direct={"attempted":True,**json.loads(probe.stdout)}
                            else:
                                direct={"attempted":True,"status":"probe_error"}
            finally:
                meter.shutdown()
                meter.server_close()
            statuses=[line.split()[1] for line in (base/"hindsight-status").read_text().splitlines()]
            if not statuses and not diagnose:
                raise RuntimeError("Missing Hindsight observation")
            flow=[]
            import re
            events=[]
            for line in (base/"hindsight-flow").read_text().splitlines():
                match=re.fullmatch(r"([0-9]+) (put|submit|recall) ([1-5][0-9][0-9]|timeout|connection|error) ([0-9a-f]{32})",line)
                if not match: raise RuntimeError("Invalid flow observation")
                events.append(match.groups())
            by_bank={}
            for _,op,status,tag in sorted(events,key=lambda x:int(x[0])):
                by_bank.setdefault(tag,[]).append((op,status,int(_)))
            def summarize(sequence):
                put=any(op=="put" and status.startswith("2") for op,status,_ in sequence)
                submit=any(op=="submit" and status.startswith("2") for op,status,_ in sequence)
                recall_after=any(op=="recall" and status.startswith("2") and
                    any(p=="submit" and st.startswith("2") for p,st,_ in sequence[:i])
                    for i,(op,status,_) in enumerate(sequence))
                gaps={}
                first404=next((t for op,st,t in sequence if op=="recall" and st=="404"),None)
                if first404 is not None:
                    for op in ("put","submit"):
                        after=next((t for kind,st,t in sequence if kind==op and st.startswith("2") and t>first404),None)
                        if after is not None:
                            gaps["recall404To"+op.title()+"Ms"]=round((after-first404)/1_000_000,2)
                return {"putSucceeded":put,"submitSucceeded":submit,
                        "recallAfterSubmit200":recall_after,**gaps}
            flow=[summarize(seq) for seq in by_bank.values()]
            # Correlate the normal worker's bank to the registered synthetic
            # subject in memory. Only aggregate evidence leaves the sandbox.
            import hashlib,hmac,psycopg
            memory_dsn=json.loads((native.HOME/"credentials.json").read_text())["memory"]
            with psycopg.connect(memory_dsn,options="-c default_transaction_read_only=on") as db:
                for i,subject in enumerate(subjects):
                    banks=[r[0] for r in db.execute("""SELECT DISTINCT bank_id FROM memory_engine_jobs
                      WHERE app_id='a' AND tenant_id='demo' AND user_id=%s""",(subject,)).fetchall()]
                    tags=[hmac.new(trace_salt.encode(),bank.encode(),hashlib.sha256).hexdigest()[:32] for bank in banks]
                    trials[i]["bankFlows"]=[summarize(by_bank[tag]) for tag in tags if tag in by_bank]
            print(json.dumps({"mode":"diagnose" if diagnose else "rehearse","rehearsal":results,
                              "arm":"A" if flag=="0" else "D", "configuration":config,
                              "comparisonScope":"configuration_bundle",
                              "assessmentEarlyDispatch":"not_directly_measured",
                              "flag":flag,"trials":trials,"hindsightStatuses":statuses,"bankFlows":flow,
                              "windowWait":False,"syntheticProvider":True,
                              **({"embeddingRoute":route,"directRecall":direct} if diagnose else {}),
                              "paidController":False,"externalEgress":False}))
        finally:
            for proc in reversed(processes):
                stop(proc)
            try:
                cleanup_docker(prefix,owner)
            finally:
                try:
                    if (base/"courses-pg/data/postmaster.pid").exists():
                        cluster(base/"courses-pg",base_port+9,False)
                finally:
                    if (native.HOME/"data/postmaster.pid").exists():
                        cluster(native.HOME,native.PORT,False)


def main():
    p=argparse.ArgumentParser()
    group=p.add_mutually_exclusive_group(required=True)
    group.add_argument("--rehearse",action="store_true")
    group.add_argument("--diagnose",action="store_true")
    group.add_argument("--worker",choices=("0","1"))
    args=p.parse_args()
    if args.worker:
        worker(args.worker,os.environ.get("COURSES_REHEARSAL_DIAGNOSE")=="1")
    else:
        env={k:os.environ[k] for k in ("HOME","PATH","LANG","TMPDIR") if k in os.environ}
        if args.diagnose:
            env["COURSES_REHEARSAL_DIAGNOSE"]="1"
        for flag in (("1",) if args.diagnose else ("0","1")):
            subprocess.run(["/usr/bin/sandbox-exec","-p",SANDBOX,sys.executable,__file__,"--worker",flag],
                           env=env,cwd=ROOT,check=True)


if __name__=="__main__":
    main()
