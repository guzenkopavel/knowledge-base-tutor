"""Executable interaction examples for the acceptance client."""
from pathlib import Path
import unittest

import yaml

from services.common.tests.profile_rule_client import resolve


class ProfileRuleClientTest(unittest.TestCase):
    def test_agreed_interaction_cases(self):
        root = Path(__file__).resolve().parents[3]
        document = yaml.safe_load((root / 'KnowledgeBase/discovery/profile-interaction-cases.yaml').read_text())
        rules = document['rules']
        self.assertEqual(len({rule['id'] for rule in rules}), len(rules))
        self.assertTrue(all(rule['do'] in document['actions'] for rule in rules))
        self.assertEqual(len(document['cases']), 23)
        for case in document['cases']:
            with self.subTest(case=case['id']):
                self.assertEqual(resolve(rules, case['visible']), case['expect'])

    def test_conflict_is_omitted_and_more_specific_rule_can_resolve_it(self):
        rules = [
            {'when': {'turn.task': 'compare'}, 'axis': 'opening', 'do': 'example', 'rank': 40},
            {'when': {'turn.task': 'compare'}, 'axis': 'opening', 'do': 'risk', 'rank': 40},
            {'when': {'turn.task': 'compare', 'turn.detail': True}, 'axis': 'opening',
             'do': 'risk', 'rank': 40},
        ]
        self.assertEqual(resolve(rules, {'turn.task': 'compare'}), {})
        self.assertEqual(resolve(rules, {'turn.task': 'compare', 'turn.detail': True}), {'opening': 'risk'})
        self.assertEqual(resolve(rules, {'turn.task': 'compare', 'turn.detail': 1}), {})


if __name__ == '__main__':
    unittest.main()
