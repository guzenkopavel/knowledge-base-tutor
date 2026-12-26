"""Offline-only isolated Hindsight HTTP diagnostics, without a model provider."""
import os
import secrets
import subprocess
import time
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]

CLIENT = r"""
import json, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
base='http://127.0.0.1:8888/v1/default/banks/'
def call(method, path, payload):
    req=urllib.request.Request(base+path, data=json.dumps(payload).encode(),
        headers={'Content-Type':'application/json'}, method=method)
    try:
        with urllib.request.urlopen(req,timeout=45) as r:
            body=json.load(r)
            return {'status':r.status,'results':len(body['results']) if isinstance(body,dict) and isinstance(body.get('results'),list) else None}
    except urllib.error.HTTPError as e:
        return {'status':e.code}
    except Exception as e:
        return {'error':type(e).__name__}
bank='offline-diagnostic'
out={}
out['missing']=call('POST',bank+'/memories/recall',{'query':'cello','max_tokens':1500})
out['create']=call('PUT',bank,{})
out['empty']=call('POST',bank+'/memories/recall',{'query':'cello','max_tokens':1500})
out['config']=call('PATCH',bank+'/config',{'updates':{'retain_extraction_mode':'chunks','enable_auto_consolidation':False}})
out['retain']=call('POST',bank+'/memories',{'async':False,'items':[{'document_id':'synthetic','content':'I practise cello on Thursdays.'}]})
out['populated']=call('POST',bank+'/memories/recall',{'query':'cello','max_tokens':1500})
def config():
    try:
        with urllib.request.urlopen(base+bank+'/config',timeout=45) as r:
            return json.load(r)
    except urllib.error.HTTPError:
        return None
before=config()
with ThreadPoolExecutor(max_workers=4) as pool:
    out['concurrentPut']=list(pool.map(lambda _:call('PUT',bank,{}),range(4)))
after=config()
out['configPreserved']=before is not None and before == after
out['afterPutRecall']=call('POST',bank+'/memories/recall',{'query':'cello','max_tokens':1500})
out['secondRetain']=call('POST',bank+'/memories',{'async':False,'items':[{'document_id':'synthetic-2','content':'I enjoy cello practice.'}]})
out['afterSecondRecall']=call('POST',bank+'/memories/recall',{'query':'cello','max_tokens':1500})
with ThreadPoolExecutor(max_workers=4) as pool:
    out['newConcurrentPut']=list(pool.map(lambda _:call('PUT','offline-race',{}),range(4)))
out['raceConfig']=call('PATCH','offline-race/config',{'updates':{'retain_extraction_mode':'chunks','enable_auto_consolidation':False}})
out['raceRetain']=call('POST','offline-race/memories',{'async':False,'items':[{'document_id':'race','content':'Cello practice on Thursday.'}]})
out['raceRecall']=call('POST','offline-race/memories/recall',{'query':'cello','max_tokens':1500})
print(json.dumps(out))
"""


def docker(*args, env=None, check=True):
    return subprocess.run(["docker", *args], env=env, capture_output=True, text=True, check=check)


def main():
    # No image pulls, published ports, or external network connectivity.
    owner = uuid4().hex
    prefix = "persea-hs-probe-" + owner[:12]
    network, pg, stub, hs = [prefix + suffix for suffix in ("-net", "-pg", "-stub", "-hs")]
    label = "persea.probe=" + owner
    token, password = secrets.token_hex(32), secrets.token_hex(24)
    env = dict(os.environ, PROBE_TOKEN=token, POSTGRES_PASSWORD=password)
    image = (ROOT / "compose.yaml").read_text().split("  hindsight:\n", 1)[1].split("    depends_on:", 1)[0].split("image: ")[1].splitlines()[0]
    if not image.startswith("ghcr.io/vectorize-io/hindsight-api@sha256:"):
        raise ValueError("Unpinned Hindsight image")
    try:
        docker("network", "create", "--internal", "--subnet", "10.235.253.0/28", "--label", label, network)
        docker("run", "--pull=never", "-d", "--name", pg, "--label", label, "--network", network,
               "--tmpfs", "/var/lib/postgresql/data", "-e", "POSTGRES_PASSWORD", "pgvector/pgvector:pg17",
               "postgres", "-c", "track_commit_timestamp=on", "-c", "max_prepared_transactions=32", env=env)
        for _ in range(90):
            if docker("exec", pg, "pg_isready", "-U", "postgres", check=False).returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError("PostgreSQL readiness timeout")
        docker("run", "--pull=never", "-d", "--name", stub, "--label", label, "--network", network,
               "-e", "PROBE_TOKEN", "-e", "COURSES_PROBE_CONTAINER=1", "-e", "COURSES_LATENCY_DRY=1",
               "-e", "COURSES_LATENCY_DRY_DIR=dry2", "-v",
               str(ROOT / "scripts/course-pilot/latency_fake_proxy.py") + ":/stub.py:ro",
               "--entrypoint", "/app/api/.venv/bin/python", image, "/stub.py", env=env)
        base = "http://" + stub + ":19940/v1"
        settings = {
            "HINDSIGHT_API_DATABASE_URL": "postgresql://postgres:" + password + "@" + pg + ":5432/postgres",
            "HINDSIGHT_API_LLM_PROVIDER": "openai", "HINDSIGHT_API_LLM_BASE_URL": base,
            "HINDSIGHT_API_LLM_MODEL": "offline", "HINDSIGHT_API_LLM_API_KEY": token,
            "HINDSIGHT_API_EMBEDDINGS_PROVIDER": "openai", "HINDSIGHT_API_EMBEDDINGS_OPENAI_BASE_URL": base,
            "HINDSIGHT_API_EMBEDDINGS_OPENAI_MODEL": "openai/text-embedding-3-small",
            "HINDSIGHT_API_EMBEDDINGS_OPENAI_DIMENSIONS": "1536",
            "HINDSIGHT_API_EMBEDDINGS_OPENAI_API_KEY": token, "HINDSIGHT_API_RERANKER_PROVIDER": "rrf",
            "HINDSIGHT_API_VECTOR_EXTENSION": "pgvector", "HINDSIGHT_API_VECTOR_INDEX_MIN_ROWS": "1000",
            "HINDSIGHT_API_TEXT_SEARCH_EXTENSION": "native",
            "HINDSIGHT_API_TEXT_SEARCH_EXTENSION_NATIVE_LANGUAGE": "russian",
            "HINDSIGHT_API_ENABLE_OBSERVATIONS": "true", "HINDSIGHT_API_ENABLE_AUTO_CONSOLIDATION": "false",
            "HINDSIGHT_API_WORKER_ID": "offline-diagnostic",
        }
        args = [item for key in settings for item in ("-e", key)]
        docker("run", "--pull=never", "-d", "--name", hs, "--label", label, "--network", network,
               *args, image, env=dict(os.environ, **settings))
        health = "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8888/health',timeout=2)"
        for _ in range(180):
            if docker("exec", hs, "/app/api/.venv/bin/python", "-c", health, check=False).returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError("Hindsight readiness timeout")
        result = docker("exec", hs, "/app/api/.venv/bin/python", "-c", CLIENT)
        print(result.stdout.strip())
    finally:
        for name in (hs, stub, pg):
            inspect = docker("inspect", "--format", '{{index .Config.Labels "persea.probe"}}', name, check=False)
            if inspect.returncode == 0 and inspect.stdout.strip() == owner:
                docker("rm", "-f", "-v", name, check=False)
        inspect = docker("network", "inspect", "--format", '{{index .Labels "persea.probe"}}', network, check=False)
        if inspect.returncode == 0 and inspect.stdout.strip() == owner:
            docker("network", "rm", network, check=False)


if __name__ == "__main__":
    main()
