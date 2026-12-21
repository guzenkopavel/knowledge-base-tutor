"""Every declared Python-facade operation has a matching HTTP route."""
import ast
from pathlib import Path
import re
import unittest

import yaml

from services.common.tests.change_paths import memory_api_change


ROOT = Path(__file__).resolve().parents[3]
METHODS = {'get', 'put', 'post', 'delete', 'patch'}


def normalize(path):
    return re.sub(r'\{[^}]+\}', '{}', path.removeprefix('/v1'))


class PublicRouteSurfaceTest(unittest.TestCase):
    def test_contract_operations_have_facade_routes(self):
        change = memory_api_change(ROOT)
        for facade, schemas in (
            ('services/memory/http.py', ('openapi.yaml', 'memory-profile.openapi.yaml',
                                         ROOT / 'services/memory/address-preference.openapi.yaml',
                                         ROOT / 'services/memory/personal-address-preference.openapi.yaml',
                                         ROOT / 'services/memory/personal-contact.openapi.yaml',
                                         ROOT / 'services/memory/plan-followup.openapi.yaml',
                                         ROOT / 'services/memory/plan-outcome.openapi.yaml',
                                         ROOT / 'services/memory/story-memory.openapi.yaml',
                                         ROOT / 'services/memory/event-revocations.openapi.yaml')),
            ('services/user_profile/http.py', ('user-profile.openapi.yaml',
                                               ROOT / 'services/user_profile/personal-projection.openapi.yaml')),
        ):
            with self.subTest(facade=facade):
                tree = ast.parse((ROOT / facade).read_text(encoding='utf-8'))
                routes = set()
                for node in ast.walk(tree):
                    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    for decorator in node.decorator_list:
                        if (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)
                                and decorator.func.attr in METHODS and decorator.args
                                and isinstance(decorator.args[0], ast.Constant)
                                and isinstance(decorator.args[0].value, str)):
                            routes.add((decorator.func.attr, normalize(decorator.args[0].value)))
                expected = set()
                for schema in schemas:
                    doc = yaml.safe_load((change / schema).read_text(encoding='utf-8'))
                    expected.update((method, normalize(path)) for path, operations in doc['paths'].items()
                                    for method in operations if method in METHODS)
                self.assertTrue(expected, 'contract contains no operations')
                self.assertEqual(expected - routes, set())
