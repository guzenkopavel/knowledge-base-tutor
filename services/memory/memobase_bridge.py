"""Run the control extractor in a short-lived, silent upstream process.

Memobase initializes its database and logs configuration at import time. It
must use a dedicated disposable database, never a service owner's database.
No upstream output or exception is forwarded to callers or service logs.
"""
import asyncio
import json
import os
import subprocess
import sys


def _check_control_database():
    """Refuse upstream initialization unless its DB principal is isolated."""
    import psycopg2
    with psycopg2.connect(os.environ['DATABASE_URL'],connect_timeout=5) as connection:
        with connection.cursor() as cursor:
            cursor.execute('''SELECT current_database(),current_user,
              r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls,
              EXISTS (SELECT FROM pg_auth_members m WHERE m.member=r.oid),
              EXISTS (SELECT FROM pg_database d WHERE d.datname IN
                ('companion_memory','companion_user_profile','companion_agent_profile','companion_hindsight')
                AND has_database_privilege(current_user,d.oid,'CONNECT'))
              FROM pg_roles r WHERE r.rolname=current_user''')
            row=cursor.fetchone()
    if row != ('companion_memobase_control','companion_memobase_control',False,False,False):
        raise ValueError('control database isolation check failed')


def extract(sources, *, python, pythonpath, database_url, redis_url, llm_options, timeout=180):
    if not all(isinstance(x,str) and x for x in (python,pythonpath,database_url,redis_url)):
        raise ValueError('control extractor is not configured')
    if not isinstance(llm_options,dict) or any(key not in {
            'MEMOBASE_LLM_API_KEY','MEMOBASE_LLM_BASE_URL','MEMOBASE_BEST_LLM_MODEL',
            'MEMOBASE_SUMMARY_LLM_MODEL','MEMOBASE_LLM_STYLE'} or not isinstance(value,str)
            for key,value in llm_options.items()):
        raise ValueError('invalid control extractor configuration')
    env={'PATH':os.defpath,'PYTHONPATH':pythonpath,'DATABASE_URL':database_url,
         'REDIS_URL':redis_url,'PYTHONNOUSERSITE':'1',**llm_options}
    if os.environ.get('TIKTOKEN_CACHE_DIR'):
        env['TIKTOKEN_CACHE_DIR']=os.environ['TIKTOKEN_CACHE_DIR']
    try:
        result=subprocess.run([python,'-m','services.memory.memobase_bridge','--child'],
            input=json.dumps(sources,ensure_ascii=False),text=True,stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,env=env,timeout=timeout,check=False)
        if result.returncode or len(result.stdout)>2500000:
            raise ValueError('control extractor unavailable')
        output=json.loads(result.stdout)
        if not isinstance(output,list):
            raise ValueError('invalid control extractor response')
        return output
    except (OSError,subprocess.TimeoutExpired,ValueError):
        raise ValueError('control extractor unavailable') from None


def _child():
    # Preserve a private response descriptor, then discard all upstream logs
    # including import-time configuration and exceptions before importing it.
    response=os.fdopen(os.dup(1),'w',encoding='utf-8')
    with open(os.devnull,'w') as sink:
        os.dup2(sink.fileno(),1)
        os.dup2(sink.fileno(),2)
    try:
        sources=json.load(sys.stdin)
        _check_control_database()
        from services.memory.memobase_control import extract_hints
        result=asyncio.run(extract_hints(sources))
        json.dump(result,response,ensure_ascii=False,separators=(',',':'))
        response.flush()
    except Exception:
        return 1
    finally:
        response.close()
    return 0


if __name__=='__main__':
    sys.exit(_child() if sys.argv[1:]==['--child'] else 2)
