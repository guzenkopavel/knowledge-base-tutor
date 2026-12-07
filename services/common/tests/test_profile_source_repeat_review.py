import unittest
from unittest.mock import patch

from services.memory.profile_extraction_worker import _remove_same_scope_repeats, _repeat_predecessors


class RepeatReviewTest(unittest.TestCase):
    def test_predecessors_are_bound_per_fact(self):
        definitions=[{'field':name,'value_type':'string','purpose':'fact',
                      'allowed_values':[],'accept_hypothesis':True}
                     for name in ('music.instrument','music.role')]
        text='Я играю на альте в группе'
        def item(field,value):
            start=text.index(value)
            return {'field':field,'value':value,'start':start,'end':start+len(value),'kind':'stated_fact'}
        proposals={'new':[item('music.instrument','альте'),item('music.role','группе')]}
        snapshot={'scope':('app','tenant','user','persona'),'bank':'bank','window':'window',
                  'sources':[{'id':'new','revision':1,'text':text}]}
        class Connection:
            def execute(self,*args): return self
            def fetchall(self):
                return [('old',1,'Я играю на альте')]
        class Engine:
            def __init__(self): self.pairs=[]
            def independent_profile_sources(self,bank,pairs):
                self.pairs.extend(pairs)
                return {i for i,p in enumerate(pairs) if p['fact']['field']=='music.role'}
        def source(connection,app,tenant,user,source_id,revision):
            row=[None]*12; row[4]=source_id=='old'; return row
        engine=Engine()
        with patch('services.memory.profile_extraction_worker._sources_at_owner_version',
                   side_effect=lambda connection,snapshot,baseline:snapshot['sources']), \
             patch('services.memory.profile_extraction_worker._source',side_effect=source) as source_lookup, \
             patch('services.memory.profile_extraction_worker._valid_source',return_value=True):
            result=_repeat_predecessors(Connection(),snapshot,proposals,1,definitions,engine)
        self.assertEqual(result[('new',0)],[('old',1)])
        self.assertEqual(result[('new',1)],[])
        from services.memory.profile_evidence import _digest
        self.assertEqual(result[('__reviewed__',0)],[('new',1,'old',1,
            _digest({'field':'music.role','value':'группе','kind':'stated_fact'},{}))])
        self.assertEqual(source_lookup.call_count,1)
        self.assertEqual(len(engine.pairs),2)
        self.assertTrue(all(pair['earlier']=='Я играю на альте' for pair in engine.pairs))

    def test_unreviewable_prior_source_blocks_issuance_without_model_access(self):
        from services.memory.profile_mutation_client import MutationConflict
        text='Я музыкант и играю на альте'
        definition={'field':'music.instrument','value_type':'string','purpose':'fact',
                    'allowed_values':[],'accept_hypothesis':True}
        item={'field':'music.instrument','value':'альте','start':text.index('альте'),
              'end':text.index('альте')+5,'kind':'stated_fact'}
        snapshot={'scope':('app','tenant','user','persona'),'bank':'bank','window':'window',
                  'sources':[{'id':'new','revision':1,'text':text}]}
        class Connection:
            def execute(self,*args): return self
            def fetchall(self): return [('old',1,'Я играю на альте')]
            def fetchone(self): return None
        class Engine:
            def independent_profile_sources(self,*args): raise AssertionError('revoked text sent to model')
        with patch('services.memory.profile_extraction_worker._sources_at_owner_version',
                   side_effect=lambda connection,snapshot,baseline:snapshot['sources']), \
             patch('services.memory.profile_extraction_worker._source',return_value=None), \
             patch('services.memory.profile_extraction_worker._valid_source',return_value=False), \
             self.assertRaises(MutationConflict):
            _repeat_predecessors(Connection(),snapshot,{'new':[item]},1,[definition],Engine())

    def test_predeletion_review_is_scoped_to_exact_fact_and_revisions(self):
        from services.memory.profile_evidence import _digest
        from services.memory.profile_mutation_client import MutationConflict
        text='Я музыкант и играю на альте'
        definition={'field':'music.instrument','value_type':'string','purpose':'fact',
                    'allowed_values':[],'accept_hypothesis':True}
        item={'field':'music.instrument','value':'альте','start':text.index('альте'),
              'end':text.index('альте')+5,'kind':'stated_fact'}
        fact={'field':'music.instrument','value':'альте','kind':'stated_fact'}
        snapshot={'scope':('app','tenant','user','persona'),'bank':'bank','window':'window',
                  'sources':[{'id':'new','revision':2,'text':text}]}
        class Connection:
            def execute(self,query,params): self.params=params; return self
            def fetchall(self): return [('old',1,'Я играю на альте')]
            def fetchone(self):
                return (1,) if self.params==('new',2,'old',1,_digest(fact,{})) else None
        class Engine:
            def independent_profile_sources(self,*args): raise AssertionError('revoked text sent to model')
        with patch('services.memory.profile_extraction_worker._sources_at_owner_version',
                   side_effect=lambda connection,snapshot,baseline:snapshot['sources']), \
             patch('services.memory.profile_extraction_worker._source',return_value=None), \
             patch('services.memory.profile_extraction_worker._valid_source',return_value=False):
            result=_repeat_predecessors(Connection(),snapshot,{'new':[item]},1,[definition],Engine())
            self.assertEqual(result[('new',0)],[])
            with self.assertRaises(MutationConflict):
                _repeat_predecessors(Connection(),snapshot | {'sources':[snapshot['sources'][0] | {'revision':3}]},
                                     {'new':[item]},1,[definition],Engine())

    def test_review_is_scoped_to_the_fact_and_unknown_is_suppressed(self):
        definition={'field':'music.instrument','value_type':'string','purpose':'fact',
                    'allowed_values':[],'accept_hypothesis':True}
        text='Я музыкант и играю на альте'
        item={'field':'music.instrument','value':'альте','start':text.index('альте'),
              'end':text.index('альте')+5,'kind':'stated_fact'}
        snapshot={'scope':('app','tenant','user','persona'),'bank':'bank',
                  'sources':[{'id':'new','text':text}]}
        class Rows:
            def fetchall(self): return [('proof','old',1,'Я играю на альте',True)]
        class Connection:
            def execute(self, query, params):
                self.query=query
                return Rows()
        class Engine:
            def __init__(self, approved): self.approved=approved; self.seen=[]
            def independent_profile_sources(self, bank, pairs):
                self.seen.extend(pairs)
                return self.approved
        old=[None]*12; old[4]=True
        with patch('services.memory.profile_extraction_worker.extraction_proof_present',return_value=True), \
             patch('services.memory.profile_extraction_worker._source',return_value=old), \
             patch('services.memory.profile_extraction_worker._valid_source',return_value=True):
            engine=Engine(set())
            self.assertEqual(_remove_same_scope_repeats(Connection(),snapshot,{'new':[item]},
                                                         [definition],1,engine),{})
            self.assertEqual(engine.seen,[{'earlier':'Я играю на альте','later':text,
                'fact':{'field':'music.instrument','value':'альте','kind':'stated_fact'}}])
            engine=Engine({0})
            self.assertEqual(_remove_same_scope_repeats(Connection(),snapshot,{'new':[item]},
                [definition],1,engine),{'new':[item]})

    def test_unavailable_or_revoked_old_source_is_not_exposed_to_model(self):
        definition={'field':'music.instrument','value_type':'string','purpose':'fact',
                    'allowed_values':[],'accept_hypothesis':True}
        text='Я играю на альте'
        item={'field':'music.instrument','value':'альте','start':11,'end':16,'kind':'stated_fact'}
        snapshot={'scope':('app','tenant','user','persona'),'bank':'bank',
                  'sources':[{'id':'new','text':text}]}
        class Connection:
            def execute(self, *args): return self
            def fetchall(self): return [('proof','old',1,'secret',True)]
        class Engine:
            def independent_profile_sources(self, *args): raise AssertionError('revoked text sent to model')
        with patch('services.memory.profile_extraction_worker.extraction_proof_present',return_value=True), \
             patch('services.memory.profile_extraction_worker._source',return_value=None), \
             patch('services.memory.profile_extraction_worker._valid_source',return_value=False):
            self.assertEqual(_remove_same_scope_repeats(Connection(),snapshot,{'new':[item]},
                                                       [definition],1,Engine()),{'new':[item]})

    def test_exact_repeat_is_suppressed_without_sending_revoked_text(self):
        definition={'field':'music.instrument','value_type':'string','purpose':'fact',
                    'allowed_values':[],'accept_hypothesis':True}
        text='Я играю на альте'
        item={'field':'music.instrument','value':'альте','start':11,'end':16,'kind':'stated_fact'}
        snapshot={'scope':('app','tenant','user','persona'),'bank':'bank',
                  'sources':[{'id':'new','text':text}]}
        class Connection:
            def execute(self, *args): return self
            def fetchall(self): return [('proof','old',1,text,True)]
        class Engine:
            def independent_profile_sources(self, *args): raise AssertionError('revoked text sent to model')
        with patch('services.memory.profile_extraction_worker.extraction_proof_present',return_value=True), \
             patch('services.memory.profile_extraction_worker._source',side_effect=AssertionError('unexpected lookup')):
            self.assertEqual(_remove_same_scope_repeats(Connection(),snapshot,{'new':[item]},
                                                       [definition],1,Engine()),{})


if __name__ == '__main__':
    unittest.main()
