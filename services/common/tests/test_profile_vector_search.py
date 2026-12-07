import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from services.memory.embeddings import Embeddings
from services.memory.profile_vector_search import context_priority, matching_indices, owner_matching_indices


class Response:
    def __init__(self, value): self.value=json.dumps(value).encode()
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self, limit): return self.value[:limit]


class ProfileVectorSearchTest(unittest.TestCase):
    def test_batch_validates_indices_and_vectors(self):
        service=Embeddings('http://test','key')
        with patch('urllib.request.OpenerDirector.open',return_value=Response({'data':[
                {'index':1,'embedding':[0,1]},{'index':0,'embedding':[1,0]}]})) as request:
            self.assertEqual(service.embed_many(['a','b'],'m',2),[[1,0],[0,1]])
            self.assertEqual(json.loads(request.call_args.args[0].data),
                             {'model':'m','input':['a','b'],'dimensions':2})
        for data in ([{'index':0,'embedding':[1,0]},{'index':0,'embedding':[0,1]}],
                     [{'index':0,'embedding':[1,0]},{'index':1,'embedding':[0,0]}],
                     [{'index':0,'embedding':[1,0]}]):
            with patch('urllib.request.OpenerDirector.open',return_value=Response({'data':data})):
                with self.assertRaises(ValueError): service.embed_many(['a','b'],'m',2)

    def test_opt_in_threshold_and_provider_failure(self):
        config={'embeddings':{'enabled':True,'profile_enabled':True,'model_revision':'m',
                              'dimensions':2,'min_similarity':0.8}}
        env={'MEMORY_EMBEDDINGS_URL':'http://test','MEMORY_EMBEDDINGS_KEY':'key'}
        with patch.dict('os.environ',env), patch.object(Embeddings,'embed_many',
                return_value=[[1,0],[0.9,0.1],[0,1]]) as embed:
            self.assertEqual(matching_indices(config,'question',['first','second']),{0})
            embed.assert_called_once_with(['question','first','second'],'m',2)
            config['embeddings']['profile_enabled']=False
            self.assertEqual(matching_indices(config,'question',['first']),set())
            self.assertEqual(embed.call_count,1)
            config['embeddings']['profile_enabled']=True
            config['embeddings']['min_similarity']=float('nan')
            self.assertEqual(matching_indices(config,'question',['first']),set())
        config['embeddings']['min_similarity']=0.8
        with patch.dict('os.environ',env), patch.object(Embeddings,'embed_many',side_effect=OSError):
            self.assertEqual(matching_indices(config,'question',['first']),set())

    def test_context_ranks_optional_matches_for_anchored_queries(self):
        from services.memory.context import _profile_blocks
        def feature(name,use):
            return {'view_id':name,'revision':1,'field':'human.interest','value':name,'qualifier':{},
                    'use':use,'revised_at':'2026-01-01T00:00:00+00:00'}
        profile=SimpleNamespace(features=(feature('first','on_request'),feature('required','apply_silently'),
                                          feature('last','on_request')))
        with patch('services.memory.profile_vector_search.matching_indices',return_value={1}) as match:
            priority=context_priority({}, {'query':'music'},profile)
            self.assertEqual(priority,('last',))
            self.assertNotIn('required',str(match.call_args))
            self.assertEqual(context_priority({}, {'query':'music','anchor_packet_id':'p'},profile),('last',))
            self.assertEqual(context_priority({}, {'query':'music','view':{'mode':'known'}},profile),('last',))
            self.assertEqual(match.call_count,3)
        mandatory,optional=_profile_blocks(profile,'u',priority)
        self.assertEqual([b['evidence'][0]['ref']['id'] for b in mandatory],['required'])
        self.assertEqual([b['evidence'][0]['ref']['id'] for b in optional],['last','first'])

    def test_owner_requires_separate_grant_and_pages_batches(self):
        config={'embeddings':{'enabled':True,'profile_enabled':True}}
        with patch('services.memory.profile_vector_search.matching_indices',return_value={0}) as match:
            self.assertEqual(owner_matching_indices(config,'query',['hidden']),set())
            match.assert_not_called()
            config['embeddings']['owner_profile_enabled']=True
            self.assertEqual(owner_matching_indices(config,'query',['x']*257),{0,128,256})
            self.assertEqual([len(call.args[2]) for call in match.call_args_list],[128,128,1])
            self.assertTrue(all(call.args[0]['embeddings']['profile_enabled'] for call in match.call_args_list))


if __name__=='__main__': unittest.main()
