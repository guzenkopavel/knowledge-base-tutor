import os
import unittest
from unittest.mock import patch

from services.memory.profile_extraction_worker import _proposals


class ExtractorSelectionTest(unittest.TestCase):
    def test_per_snapshot_dispatch_and_no_silent_fallback(self):
        source={'id':'s','revision':1,'text':'Я играю на альте','at':'2026-12-01T00:00:00+00:00'}
        snapshot={'extractor':'memobase','bank':'bank','sources':[source]}
        fields=[{'field':'music.instrument'}]
        hints=[{'source':'s','memo':'plays viola','topic':'music','sub_topic':'instrument'}]
        env={'MEMOBASE_CONTROL_PYTHON':'/control/python','MEMOBASE_CONTROL_PYTHONPATH':'/control',
             'MEMOBASE_CONTROL_DATABASE_URL':'postgresql://control',
             'MEMOBASE_CONTROL_REDIS_URL':'redis://control','MEMOBASE_LLM_API_KEY':'control-key'}
        with patch.dict(os.environ,env,clear=True), \
             patch('services.memory.memobase_bridge.extract',return_value=hints) as extract, \
             patch('services.memory.memobase_control.normalize_hints',return_value={'s':[]}) as normalize, \
             patch('services.memory.profile_extraction_worker.extract_candidates',return_value={'native':[]}) as native:
            self.assertEqual(_proposals('engine',snapshot,fields),{'s':[]})
            self.assertEqual(extract.call_args.args[0],[{k:source[k] for k in ('id','text','at')}])
            self.assertEqual(extract.call_args.kwargs['database_url'],'postgresql://control')
            normalize.assert_called_once_with('engine','bank',[{'id':'s','text':source['text']}],fields,hints)
            native.assert_not_called()
            self.assertEqual(_proposals('engine',snapshot | {'extractor':'hindsight'},fields),{'native':[]})
            extract.side_effect=ValueError('unavailable')
            with self.assertRaises(ValueError):
                _proposals('engine',snapshot,fields)
            self.assertEqual(native.call_count,1)
            with self.assertRaises(ValueError):
                _proposals('engine',snapshot | {'extractor':'unknown'},fields)


if __name__=='__main__':
    unittest.main()
