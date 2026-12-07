"""Disposable synthetic attribution check against Hindsight and the pilot model."""
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import tempfile
import time

from services.common.tests.hindsight_real_race import free_port

ROOT=Path(__file__).resolve().parents[3]
PROJECT='companion-attribution-'+str(os.getpid())


def main():
    env=os.environ.copy()
    source=Path(env.get('JOURIO_ENV_FILE','/Users/pavel/Desktop/projects/jourio/backend/.env.local'))
    if not env.get('OPENROUTER_API_KEY') and source.is_file():
        for line in source.read_text().splitlines():
            if line.startswith('OPENROUTER_API_KEY='):
                env['OPENROUTER_API_KEY']=line.split('=',1)[1].strip().strip('"').strip("'")
                break
    if not env.get('OPENROUTER_API_KEY'):
        raise RuntimeError('test model credential is unavailable')
    token,port=secrets.token_urlsafe(24),free_port()
    env.update(POSTGRES_PASSWORD='test-admin',MEMORY_DB_PASSWORD='test-memory',
        USER_PROFILE_DB_PASSWORD='test-user',AGENT_PROFILE_DB_PASSWORD='test-agent',
        PAYLOAD_SECRET='disposable-testing-secret-32-bytes-or-longer',HINDSIGHT_DB_PASSWORD='test-hindsight',
        MEMORY_PORT=str(free_port()),HINDSIGHT_DATABASE_URL='postgresql://companion_hindsight:test-hindsight@postgres:5432/companion_hindsight',
        HINDSIGHT_LLM_BASE_URL=f'http://host.docker.internal:{port}/retain/v1',
        HINDSIGHT_LLM_MODEL='google/gemini-3.5-flash',HINDSIGHT_LLM_API_KEY=token,
        HINDSIGHT_EMBEDDINGS_BASE_URL=f'http://host.docker.internal:{port}/retain/v1',
        HINDSIGHT_EMBEDDINGS_MODEL='minilm',HINDSIGHT_EMBEDDINGS_DIMENSIONS='384',
        HINDSIGHT_EMBEDDINGS_API_KEY=token,PILOT_GATEWAY_TOKEN=token,HINDSIGHT_RACE_MAX_CALLS='12')
    compose=['docker','compose','--project-directory',str(ROOT),'-f',str(ROOT/'compose.yaml'),'-p',PROJECT]
    relay=None
    with tempfile.TemporaryDirectory(prefix='companion-attribution-') as tmp:
        try:
            with open(Path(tmp)/'relay.log','w') as log:
                relay=subprocess.Popen(['uv','run','--offline','--script',str(ROOT/'services/common/tests/hindsight_gate.py'),
                    '--port',str(port),'--control',tmp,'--gateway',
                    str(ROOT/'KnowledgeBase/discovery/experiments/memory-services/pilot_gateway.py')],
                    env=env,stdout=log,stderr=log,start_new_session=True)
                for _ in range(120):
                    if relay.poll() is not None:
                        raise RuntimeError('test model relay did not start')
                    try:
                        with socket.create_connection(('127.0.0.1',port),timeout=.3): break
                    except OSError: time.sleep(1)
                else: raise RuntimeError('test model relay did not start')
                subprocess.run([*compose,'up','-d','--build','--wait','--wait-timeout','180','memory','hindsight'],
                    env=env,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                code='''import json,time\nfrom services.memory.hindsight import Hindsight\nh=Hindsight("http://hindsight:8888",timeout=(5,180))\nh._request("PUT","/attribution-test",{})\nsources=[{"id":"self","text":"Возможно, мне нравится играть на альте"},{"id":"other","text":"Сергей играет на альте"},{"id":"future","text":"Я буду играть на альте"}]\nproposals=[{"source":s["id"],"field":"music.instrument","value":"альте","kind":"hypothesis"} for s in sources]\nt=time.monotonic()\nresult=h.verify_profile_hypotheses("attribution-test",sources,proposals)\nprint(json.dumps({"approved_indices":sorted(result),"elapsed_seconds":round(time.monotonic()-t,2)}))\n'''
                subprocess.run([*compose,'exec','-T','memory','python','-c',code],env=env,check=True,timeout=240)
                log.flush()
                for line in (Path(tmp)/'relay.log').read_text().splitlines():
                    try: item=json.loads(line)
                    except ValueError: continue
                    if item.get('event')=='response':
                        print(json.dumps({'model_usage':item.get('usage')}))
        finally:
            subprocess.run([*compose,'down','--volumes','--remove-orphans'],env=env,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            if relay:
                try: os.killpg(relay.pid,signal.SIGTERM)
                except ProcessLookupError: pass
                try: relay.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    try: os.killpg(relay.pid,signal.SIGKILL)
                    except ProcessLookupError: pass
                    relay.wait()


if __name__=='__main__':
    main()
