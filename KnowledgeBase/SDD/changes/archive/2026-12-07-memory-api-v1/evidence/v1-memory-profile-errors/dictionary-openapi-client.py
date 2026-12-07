import json,os,urllib.request,urllib.error
base='http://127.0.0.1:'+os.environ['USER_PROFILE_PORT']+'/v1/dictionary'
def read(url):
 req=urllib.request.Request(url,headers={'Authorization':'Bearer bootstrap-a'})
 try:
  with urllib.request.urlopen(req,timeout=15) as r:return r.status,json.load(r)
 except urllib.error.HTTPError as e:return e.code,json.load(e)
status,current=read(base);assert status==200 and current['dictionary_revision']>=1,(status,current)
status,same=read(base+'?revision='+str(current['dictionary_revision']));assert status==200 and same==current,(status,same)
status,missing=read(base+'?revision=2147483647');assert status==404 and missing['code']=='not_found',(status,missing)
print('Dictionary current, exact revision, unknown revision: OK')
