import subprocess
import unittest
from unittest.mock import patch

from services.memory.memobase_bridge import extract


class MemobaseBridgeTest(unittest.TestCase):
    def test_isolated_environment_and_sanitized_failures(self):
        options=dict(python='/control/python',pythonpath='/control:/service',
                     database_url='postgresql://isolated',redis_url='redis://isolated',
                     llm_options={'MEMOBASE_LLM_API_KEY':'control-key'})
        with patch('services.memory.memobase_bridge.subprocess.run') as run:
            run.return_value=subprocess.CompletedProcess([],0,'[]')
            with patch.dict('os.environ',{'PRIVATE_SERVICE_SECRET':'must-not-pass'}):
                self.assertEqual(extract([{'id':'x'}],**options),[])
            env=run.call_args.kwargs['env']
            self.assertNotIn('PRIVATE_SERVICE_SECRET',env)
            self.assertEqual(env['DATABASE_URL'],options['database_url'])
            self.assertEqual(env['MEMOBASE_LLM_API_KEY'],'control-key')
            self.assertEqual(run.call_args.kwargs['stderr'],subprocess.DEVNULL)
            for returncode,output in ((1,'secret'),(0,'invalid'),(0,'{}')):
                run.return_value=subprocess.CompletedProcess([],returncode,output)
                with self.assertRaisesRegex(ValueError,'^control extractor unavailable$'):
                    extract([],**options)
            run.side_effect=subprocess.TimeoutExpired('private-command',1)
            with self.assertRaisesRegex(ValueError,'^control extractor unavailable$'):
                extract([],**options)
        with self.assertRaises(ValueError):
            extract([],**(options | {'llm_options':{'PYTHONSTARTUP':'untrusted'}}))


if __name__=='__main__':
    unittest.main()
