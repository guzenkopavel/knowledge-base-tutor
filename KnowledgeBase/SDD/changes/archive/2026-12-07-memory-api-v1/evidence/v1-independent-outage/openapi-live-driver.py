import json,sys,re,runpy,os
from pathlib import Path
from urllib.parse import urlsplit
from collections import Counter
from jsonschema import Draft202012Validator,FormatChecker
from referencing import Registry
from referencing.jsonschema import DRAFT202012
import yaml
root=Path(os.environ['CONTRACT_ROOT']); base=root/'KnowledgeBase/SDD/changes/memory-api-v1'
files={'MEMORY_PORT':['openapi.yaml','memory-profile.openapi.yaml'],'USER_PROFILE_PORT':['user-profile.openapi.yaml'],'AGENT_PROFILE_PORT':['agent-profile.openapi.yaml']}
registry=Registry(); routes=[]
for env,names in files.items():
 for name in names:
  file=base/name; doc=yaml.safe_load(file.read_text()); uri=file.as_uri(); registry=registry.with_resource(uri,DRAFT202012.create_resource(doc))
  for path,methods in doc['paths'].items():
   if path.startswith('/internal/'): continue
   pattern=re.sub(r'\{\w+\}',r'[^/]+',path)
   for method,op in methods.items():
    if method.lower() in ('get','post','put','patch','delete'):routes.append((os.environ[env],re.compile('^'+pattern+'$'),method.upper(),uri,path,op))
orig=json.load; counts=Counter()
def checked(fp,*args,**kwargs):
 value=orig(fp,*args,**kwargs)
 if not hasattr(fp,'geturl'):return value
 url=urlsplit(fp.geturl()); port=str(url.port); path=url.path
 method=getattr(fp,'_contract_method',None)
 if method is None: raise RuntimeError('request method not attached')
 matches=[x for x in routes if x[0]==port and x[2]==method and x[1].fullmatch(path.removeprefix('/v1'))]
 if len(matches)!=1:raise AssertionError(f'route match {method} {path}: {len(matches)}')
 _,_,_,uri,route,op=matches[0]; status=str(fp.status); spec=op['responses'].get(status)
 if spec is None:raise AssertionError(f'{op["operationId"]}: undocumented status {status}')
 resolver=registry.resolver(uri)
 if '$ref' in spec:
  resolved=resolver.lookup(spec['$ref']); spec=resolved.contents; response_uri=uri+spec_ref if False else uri+op['responses'][status]['$ref']
 else:response_uri=uri+'#/paths/'+route.replace('/','~1')+'/'+method.lower()+'/responses/'+status
 media=spec.get('content',{}).get('application/json')
 if media:
  schema_ref=response_uri+'/content/application~1json/schema'
  try:Draft202012Validator({'$ref':schema_ref},registry=registry,format_checker=FormatChecker()).validate(value)
  except Exception as exc:raise AssertionError(f'{op["operationId"]} HTTP {status}: {exc}') from exc
 counts[(op['operationId'],status)]+=1
 return value
json.load=checked
import urllib.request,urllib.error
oldopen=urllib.request.urlopen
def instrument(req,*args,**kwargs):
 try:resp=oldopen(req,*args,**kwargs)
 except urllib.error.HTTPError as e:
  e._contract_method=req.get_method(); raise
 resp._contract_method=req.get_method();return resp
urllib.request.urlopen=instrument
script=sys.argv[1];sys.argv=sys.argv[1:]
try:runpy.run_path(script,run_name='__main__')
finally:
 for (op,status),count in sorted(counts.items()):print(f'OPENAPI_LIVE {op} {status} {count}',flush=True)
