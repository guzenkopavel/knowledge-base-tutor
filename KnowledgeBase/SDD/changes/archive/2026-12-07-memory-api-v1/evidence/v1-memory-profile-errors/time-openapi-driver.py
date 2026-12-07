"""Validate every Memory response seen by the HTTP time walkthrough."""
from collections import Counter
from pathlib import Path
import os, re, sys, unittest
from urllib.parse import urlsplit
import requests, yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry
from referencing.jsonschema import DRAFT202012
root=Path(os.environ['CONTRACT_ROOT']); sys.path.insert(0,str(root))
file=root/'KnowledgeBase/SDD/changes/memory-api-v1/openapi.yaml'
doc=yaml.safe_load(file.read_text()); uri=file.as_uri()
registry=Registry().with_resource(uri,DRAFT202012.create_resource(doc)); routes=[]
for path,methods in doc['paths'].items():
    pattern=re.compile('^'+re.sub(r'\{\w+\}',r'[^/]+',path)+'$')
    for method,op in methods.items():
        if method.lower() in ('get','post','put','patch','delete'):
            routes.append((method.upper(),pattern,path,op))
counts=Counter(); original=requests.sessions.Session.request

def checked(self,method,url,*args,**kwargs):
    response=original(self,method,url,*args,**kwargs)
    path=urlsplit(url).path.removeprefix('/v1')
    found=[(p,op) for m,pattern,p,op in routes if m==method.upper() and pattern.fullmatch(path)]
    if len(found)!=1: raise AssertionError(f'route {method} {path}: {len(found)} matches')
    route,op=found[0]; status=str(response.status_code); spec=op['responses'].get(status)
    if spec is None: raise AssertionError(f'{op["operationId"]}: undocumented status {status}')
    pointer=uri+'#/paths/'+route.replace('/','~1')+'/'+method.lower()+'/responses/'+status
    if '$ref' in spec:
        pointer=uri+spec['$ref']; spec=registry.resolver(uri).lookup(spec['$ref']).contents
    if spec.get('content',{}).get('application/json'):
        try:
            Draft202012Validator({'$ref':pointer+'/content/application~1json/schema'},registry=registry,
                                  format_checker=FormatChecker()).validate(response.json())
        except Exception as exc: raise AssertionError(f'{op["operationId"]} HTTP {status}: {exc}') from exc
    counts[(op['operationId'],status)]+=1
    return response
requests.sessions.Session.request=checked
try:
    suite=unittest.defaultTestLoader.loadTestsFromName('services.common.tests.test_time_walkthrough_integration')
    result=unittest.TextTestRunner(verbosity=2).run(suite)
finally:
    for (operation,status),count in sorted(counts.items()): print(f'OPENAPI_TIME {operation} {status} {count}',flush=True)
sys.exit(not result.wasSuccessful())
