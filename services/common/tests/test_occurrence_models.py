"""Contract-level validation for dispatcher actions."""
import unittest

from pydantic import TypeAdapter, ValidationError

from services.memory.occurrence_models import OccurrenceAction


class OccurrenceModelsTest(unittest.TestCase):
    def test_supported_actions_and_invalid_commands(self):
        adapter = TypeAdapter(OccurrenceAction)
        for value in ({'action':'poll'}, {'action':'poll','limit':32},
                      {'action':'claim','occurrence_id':'o1','record_rev':1,'attempt_id':'a1'},
                      {'action':'ack','occurrence_id':'o1','attempt_id':'a1','outcome':'unknown'},
                      {'action':'ack','occurrence_id':'o1','attempt_id':'a1','outcome':'delivered','channel_receipt':'r1'}):
            adapter.validate_python(value)
        for value in ({'action':'poll','limit':0}, {'action':'poll','limit':True},
                      {'action':'poll','limit':33}, {'action':'poll','tenant':'other'},
                      {'action':'claim','occurrence_id':'o1','record_rev':0,'attempt_id':'a1'},
                      {'action':'ack','occurrence_id':'o1','attempt_id':'a1','outcome':'delivered'},
                      {'action':'ack','occurrence_id':'o1','attempt_id':'a1','outcome':'unknown','channel_receipt':None},
                      {'action':'ack','occurrence_id':'o1','attempt_id':'a1','outcome':'sent'}):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                adapter.validate_python(value)


if __name__ == '__main__':
    unittest.main()
