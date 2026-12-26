import contextlib
import time
import unittest
from unittest.mock import patch

import latency_window_evidence as m

class Fake:
    def __enter__(self): return self
    def __exit__(self,*args): pass
    def transaction(self): return contextlib.nullcontext()
    def execute(self,*args): return self
    def fetchone(self): return self.row

class Tests(unittest.TestCase):
    def test_cleanup_cannot_certify_window(self):
        db=Fake(); db.row=(0,)*13
        with patch.object(m.psycopg,"connect",return_value=db), patch.object(m,"_settings",return_value=4), \
             patch.object(m,"_Bound",return_value=db), patch.object(m,"_pause",side_effect=lambda _:time.sleep(.003)):
            self.assertEqual(m.wait_quiescent("","subject",timeout=.1)["confirmedWindows"],0)
            with self.assertRaises(TimeoutError): m.wait_background("","subject",timeout=.02)

    def test_pending_or_conflict_never_quiescent(self):
        for index,exception in ((0,TimeoutError),(12,ValueError)):
            db=Fake(); row=[0]*13;row[index]=1;db.row=tuple(row)
            with patch.object(m.psycopg,"connect",return_value=db), patch.object(m,"_settings",return_value=4), \
                 patch.object(m,"_Bound",return_value=db), patch.object(m,"_pause",side_effect=lambda _:time.sleep(.003)):
                with self.assertRaises(exception): m.wait_quiescent("","subject",timeout=.02)

if __name__=="__main__": unittest.main()
