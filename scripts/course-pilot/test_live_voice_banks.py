"""Offline scheduling proof, using the production bank encoding and capture order.
Only eligible, published, unassigned final_input events are modelled. Generated
and foreign-bank events never count. Real publication and extraction are checked
by the runtime window receipts, not assumed by this model.
"""
import unittest
from services.memory.engine_queue import _opaque

PERSONAL=("a","demo","learner","tutor","","main")
SCENE1=(*PERSONAL[:4],"scene1","main")
SCENE2=(*PERSONAL[:4],"scene2","main")
MENTOR=("a","demo","learner","mentor","","main")
def bank(scope): return _opaque("bank-",list(scope))

def capture(events, initial=0):
    pending={bank(PERSONAL):[f"prior-{i}" for i in range(initial)]}
    windows=[]
    for scope,kind,source in events:
        if kind not in ("final_input","inline"): continue
        b=bank(scope); q=pending.setdefault(b,[]);q.append(source)
        while len(q)>=4:
            windows.append((b,tuple(q[:4]))); del q[:4]
    return windows,pending

class BankTests(unittest.TestCase):
    def test_real_event_distribution_all_residues(self):
        events=[(PERSONAL,"final_input",x) for x in ("fact","correction","guitar","pad1","pad2","pad3")]
        events += [(PERSONAL,"final_input","promise")]
        for scope, name in ((PERSONAL,"partial"),(PERSONAL,"repeat"),(PERSONAL,"other"),
              (SCENE1,"scene1"),(SCENE2,"scene2"),(MENTOR,"mentor"),(SCENE1,"resume"),(PERSONAL,"personal")):
            events.extend([(scope,"final_input",name),(scope,"generated",name+"-agent")])
        events += [(PERSONAL,"final_input",x) for x in ("withdrawal","fact_check","pad4","pad5")]
        for residue in range(4):
            for unrelated in range(4):
                with self.subTest(residue=residue, unrelated=unrelated):
                    # Foreign events are interleaved and cannot fill the personal bank.
                    foreign=[(SCENE1,"final_input",f"foreign-{i}") for i in range(unrelated)]
                    windows,pending=capture(foreign+events,residue)
                    personal=[members for b,members in windows if b==bank(PERSONAL)]
                    self.assertTrue(any("correction" in w for w in personal))
                    self.assertTrue(any("guitar" in w for w in personal))
                    self.assertTrue(any("withdrawal" in w for w in personal))
                    correction={i for i,w in enumerate(personal) if "correction" in w or "guitar" in w}
                    withdrawal={i for i,w in enumerate(personal) if "withdrawal" in w}
                    self.assertTrue(correction.isdisjoint(withdrawal))
                    self.assertTrue(all(not x.endswith("-agent") for w in personal for x in w))
        self.assertEqual(len({bank(x) for x in (PERSONAL,SCENE1,SCENE2,MENTOR)}),4)
    def test_old_short_plan_fails(self):
        w,p=capture([(PERSONAL,"final_input",x) for x in ("fact","correction","guitar")])
        self.assertFalse(w)
        self.assertEqual(len(p[bank(PERSONAL)]),3)
    def test_cross_bank_and_generated_are_not_fill(self):
        w,_=capture([(PERSONAL,"final_input","withdrawal"),
            (PERSONAL,"generated","reply"),(SCENE1,"final_input","s1"),
            (SCENE2,"final_input","s2"),(MENTOR,"final_input","mentor")])
        self.assertFalse(w)

if __name__=="__main__": unittest.main()
