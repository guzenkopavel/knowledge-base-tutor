import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import requests

from services.memory.profile_mutation_client import (MutationConflict, MutationRejected, MutationUnavailable,
    submit, lookup, owner_pages, recovery_version, source_admission_version, fence_extraction,
    extraction_proof_present)


class ProfileMutationClientTest(unittest.TestCase):
    def test_proof_presence_is_scoped_versioned_and_fails_closed(self):
        class Response:
            def __init__(self, code, value): self.status_code,self.value=code,value
            def json(self): return self.value
        with tempfile.TemporaryDirectory() as tmp:
            routes=Path(tmp)/'routes.json'; routes.write_text(json.dumps({'a':{'t':'secret'}}))
            with patch.dict(os.environ,{'MEMORY_PROFILE_ROUTES_FILE':str(routes),'USER_PROFILE_API_URL':'http://profile'}):
                valid={'app_id':'a','tenant_id':'t','user_id':'u','profile_version':4,'present':True}
                self.assertTrue(extraction_proof_present('a','t','u','proof',4,get=lambda *a,**kw:Response(200,valid)))
                self.assertFalse(extraction_proof_present('a','t','u','proof',4,get=lambda *a,**kw:Response(200,valid | {'present':False})))
                with self.assertRaises(MutationConflict):
                    extraction_proof_present('a','t','u','proof',4,get=lambda *a,**kw:Response(200,valid | {'profile_version':5}))
                for bad in (valid | {'app_id':'b'},valid | {'present':1},valid | {'profile_version':True}):
                    with self.assertRaises(MutationUnavailable):
                        extraction_proof_present('a','t','u','proof',4,get=lambda *a,**kw:Response(200,bad))
                with self.assertRaises(MutationUnavailable):
                    extraction_proof_present('a','t','u','proof',4,get=lambda *a,**kw:Response(503,{}))

    def test_extraction_fence_requires_a_strict_owner_receipt(self):
        class Response:
            def __init__(self,value): self.status_code,self.value=200,value
            def json(self): return self.value
        with tempfile.TemporaryDirectory() as tmp:
            routes=Path(tmp)/'routes.json'; routes.write_text(json.dumps({'a':{'t':'secret'}}))
            with patch.dict(os.environ,{'MEMORY_PROFILE_ROUTES_FILE':str(routes),'USER_PROFILE_API_URL':'http://profile'}):
                committed={'state':'committed','receipt':{'profile_version':4,'claim_id':'claim',
                                                         'revision':2,'state':'candidate'}}
                self.assertEqual(fence_extraction('a','t','u','key',post=lambda *a,**kw:Response(committed)),committed)
                for bad in ({'state':'fenced','receipt':committed['receipt']},
                            {'state':'committed','receipt':None},
                            {'state':'committed','receipt':committed['receipt'] | {'revision':True}}):
                    with self.assertRaises(MutationUnavailable):
                        fence_extraction('a','t','u','key',post=lambda *a,**kw:Response(bad))

    def test_recovery_version_rejects_wrong_scope_and_inconsistent_baseline(self):
        class Response:
            def __init__(self, code, value): self.status_code, self.value = code, value
            def json(self): return self.value
        with tempfile.TemporaryDirectory() as tmp:
            routes=Path(tmp)/'routes.json'; routes.write_text(json.dumps({'a':{'t':'secret'}}))
            with patch.dict(os.environ,{'MEMORY_PROFILE_ROUTES_FILE':str(routes),'USER_PROFILE_API_URL':'http://profile'}):
                valid={'app_id':'a','tenant_id':'t','user_id':'u','since':7,'profile_version':9}
                self.assertEqual(recovery_version('a','t','u',7,get=lambda *a,**kw:Response(200,valid)),9)
                for bad in (valid | {'app_id':'b'}, valid | {'since':8}, valid | {'profile_version':6}):
                    with self.assertRaises(MutationUnavailable):
                        recovery_version('a','t','u',7,get=lambda *a,**kw:Response(200,bad))
                with self.assertRaises(MutationConflict):
                    recovery_version('a','t','u',7,get=lambda *a,**kw:Response(409,{}))
                with self.assertRaises(MutationUnavailable):
                    recovery_version('a','t','u',1,get=lambda *a,**kw:Response(200,valid | {'since':True}))

    def test_source_admission_never_falls_back_to_an_older_owner(self):
        class Response:
            def __init__(self, code, value): self.status_code, self.value = code, value
            def json(self): return self.value
        with tempfile.TemporaryDirectory() as tmp:
            routes=Path(tmp)/'routes.json'; routes.write_text(json.dumps({'a':{'t':'secret'}}))
            with patch.dict(os.environ,{'MEMORY_PROFILE_ROUTES_FILE':str(routes),'USER_PROFILE_API_URL':'http://profile'}):
                calls=[]
                def unavailable(url, **kwargs):
                    calls.append((url,kwargs))
                    return Response(404,{})
                with self.assertRaises(MutationUnavailable):
                    source_admission_version('a','t','u',7,get=unavailable)
                self.assertEqual(len(calls),1)
                self.assertTrue(calls[0][0].endswith('/u/source-admission-version'))
                self.assertEqual(calls[0][1]['headers']['X-Expected-App'],'a')
                self.assertFalse(calls[0][1]['allow_redirects'])
                bad={'app_id':'a','tenant_id':'other','user_id':'u','since':7,'profile_version':8}
                with self.assertRaises(MutationUnavailable):
                    source_admission_version('a','t','u',7,get=lambda *a,**kw:Response(200,bad))

    def test_lookup_pages_are_scoped_and_bound_to_one_version(self):
        class Response:
            status_code=200
            def __init__(self, value): self.value=value
            def json(self): return self.value
        with tempfile.TemporaryDirectory() as tmp:
            routes=Path(tmp)/'routes.json'; routes.write_text(json.dumps({'a':{'t':'secret'}}))
            with patch.dict(os.environ,{'MEMORY_PROFILE_ROUTES_FILE':str(routes),'USER_PROFILE_API_URL':'http://profile'}):
                calls=[]
                def get(url, **kw):
                    calls.append(kw)
                    if len(calls)==1:
                        return Response({'profile_version':7,'items':[{'claim_id':'first','revision':1}], 'next_cursor':'p2'})
                    return Response({'profile_version':7,'items':[{'claim_id':'wanted','revision':3}], 'next_cursor':None})
                self.assertEqual(lookup('a','t','u','wanted',get=get),(7,3))
                self.assertEqual(calls[1]['params']['cursor'],'p2')
                self.assertEqual(calls[1]['headers']['X-Expected-App'],'a')
                self.assertEqual(calls[1]['headers']['X-Expected-Tenant'],'t')
                count=[0]
                def changed(url, **kw):
                    count[0]+=1
                    return Response({'profile_version':count[0], 'items':[{'claim_id':'other','revision':1}], 'next_cursor':'p2'})
                with self.assertRaises(MutationConflict):
                    lookup('a','t','u','wanted',get=changed)
                empty=Response({'profile_version':7,'items':[],'next_cursor':'p2'})
                with self.assertRaises(MutationUnavailable):
                    list(owner_pages('a','t','u',get=lambda *a,**kw:empty))
                duplicate=Response({'profile_version':7,'items':[{'claim_id':'x','revision':1},
                    {'claim_id':'x','revision':2}],'next_cursor':None})
                with self.assertRaises(MutationUnavailable):
                    list(owner_pages('a','t','u',get=lambda *a,**kw:duplicate))
                pages=iter([Response({'profile_version':7,'items':[{'claim_id':'x','revision':1}],
                                      'next_cursor':'p2'}),
                            Response({'profile_version':7,'items':[{'claim_id':'x','revision':2}],
                                      'next_cursor':None})])
                with self.assertRaises(MutationUnavailable):
                    list(owner_pages('a','t','u',get=lambda *a,**kw:next(pages)))

    def test_retry_keeps_intention_and_scope_and_rejects_ambiguous_responses(self):
        class Response:
            def __init__(self, code, value):
                self.status_code, self.value = code, value
            def json(self):
                return self.value
        with tempfile.TemporaryDirectory() as tmp:
            routes=Path(tmp)/'routes.json'
            routes.write_text(json.dumps({'a':{'t':'secret'}}))
            with patch.dict(os.environ,{'MEMORY_PROFILE_ROUTES_FILE':str(routes),'USER_PROFILE_API_URL':'http://profile'}):
                calls=[]
                def lost(url, **options):
                    calls.append((url, options))
                    raise requests.ReadTimeout()
                command={'expected_profile_version':0,'input':{}}
                with self.assertRaises(MutationUnavailable):
                    submit('a','t','u',command,'key',post=lost)
                def succeeded(url, **options):
                    calls.append((url, options))
                    return Response(201,{'profile_version':1,'claim_id':'c','revision':1,'state':'active'})
                self.assertEqual(submit('a','t','u',command,'key',post=succeeded)['claim_id'],'c')
                self.assertEqual(calls[0],calls[1])
                self.assertTrue(calls[1][0].endswith('/v1/internal/users/u/delegated-claims'))
                self.assertEqual(calls[1][1]['headers']['X-Profile-Delegation'],'durable-v1')
                self.assertEqual(calls[1][1]['headers']['X-Expected-App'],'a')
                self.assertEqual(calls[1][1]['headers']['X-Expected-Tenant'],'t')
                for code, exception in ((409,MutationConflict),(403,MutationRejected),(503,MutationUnavailable)):
                    with self.assertRaises(exception):
                        submit('a','t','u',command,'key',post=lambda *a,**kw:Response(code,{}))
                with self.assertRaises(MutationUnavailable):
                    submit('a','t','u',command,'key',post=lambda *a,**kw:Response(404,{}))
                with self.assertRaises(MutationUnavailable):
                    submit('a','t','u',command,'key',post=lambda *a,**kw:Response(201,{'claim_id':'c'}))
