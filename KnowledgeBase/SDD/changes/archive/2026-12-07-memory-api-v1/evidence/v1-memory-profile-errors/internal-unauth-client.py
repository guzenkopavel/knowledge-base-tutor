import json, os, urllib.request, urllib.error
base="http://127.0.0.1:"+os.environ["MEMORY_PORT"]+"/v1"
for path in ("/internal/evidence/check","/internal/evidence/check-ingest","/internal/evidence/check-origin","/internal/evidence/confirm","/internal/profile-changes"):
 request=urllib.request.Request(base+path,method="POST",headers={"Content-Type":"application/json"},data=b"{}")
 try: urllib.request.urlopen(request,timeout=10)
 except urllib.error.HTTPError as error:
  body=json.load(error)
  assert error.code==401 and body["code"]=="unauthenticated",(path,error.code,body)
 else: raise AssertionError(path)
