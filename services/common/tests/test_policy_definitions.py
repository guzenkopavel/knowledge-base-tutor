import unittest

from services.memory.policy_definitions import resolve_policy


class PolicyDefinitionsTest(unittest.TestCase):
    def test_named_policies_fail_closed_on_invalid_configuration(self):
        reminders={'create':True,'dispatch':True,'channels':['web'],
                   'quiet_hours':{'zone':'UTC','start':'22:00','end':'08:00'}}
        def config(definition):
            return {'memory_mode':'standard','allowed_memory_policies':['standard','named'],
                    'memory_policies':{'named':definition}}
        valid={'mode':'standard','reminders':reminders}
        self.assertEqual(resolve_policy(config(valid),'named')['reminders'],reminders)
        self.assertIsNone(resolve_policy(config(valid),'standard')['reminders'])
        for definition in ({'mode':'unknown','reminders':reminders},
                {'mode':'standard','reminders':reminders | {'channels':[{}]}},
                {'mode':'standard','reminders':reminders | {'channels':['web','web']}},
                {'mode':'standard','reminders':reminders | {'dispatch':1}},
                {'mode':'standard','reminders':reminders | {'quiet_hours':{'zone':'invalid/zone','start':'22:00','end':'08:00'}}},
                {'mode':'standard','reminders':reminders | {'quiet_hours':{'zone':'UTC','start':'08:00','end':'08:00'}}}):
            with self.subTest(definition=definition), self.assertRaises(ValueError):
                resolve_policy(config(definition),'named')
        with self.assertRaises(ValueError):
            resolve_policy(config(valid),'not-allowed')


if __name__=='__main__':
    unittest.main()
