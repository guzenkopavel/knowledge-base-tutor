import unittest
import os
from contextlib import nullcontext

from services.memory.profile_text_search import matching_indices


class Connection:
    def __init__(self, matches=()):
        self.matches = matches

    def transaction(self):
        return nullcontext()

    def execute(self, sql, params):
        self.params = params
        return self

    def fetchall(self):
        return [(index,) for index in self.matches]


class ProfileTextSearchTest(unittest.TestCase):
    def test_literal_fallback_does_not_override_websearch_operators(self):
        db = Connection((1,))
        self.assertEqual(matching_indices(db, 'альт -скрипка',
                                         ['альт -скрипка', 'альт']), {1})
        self.assertEqual(matching_indices(db, '"альт скрипка"',
                                         ['"альт скрипка"', 'альт скрипка']), {1})

    def test_plain_identifiers_keep_substring_fallback(self):
        db = Connection()
        self.assertEqual(matching_indices(db, 'abc-123', ['value abc-123']), {0})

    def test_recognizes_explicit_websearch_constraints(self):
        from services.memory.lexical_query import has_websearch_constraints
        for query in ('альт -скрипка', '"альт скрипка"', 'альт OR скрипка'):
            self.assertTrue(has_websearch_constraints(query))
        for query in ('abc-123', 'альт и скрипка', None):
            self.assertFalse(has_websearch_constraints(query))


@unittest.skipUnless(os.environ.get('TEST_PG_PORT'), 'requires disposable PostgreSQL')
class ProfileTextSearchPostgresTest(unittest.TestCase):
    def test_exclusion_and_identifier_against_postgres(self):
        import psycopg
        port = os.environ['TEST_PG_PORT']
        with psycopg.connect(f'postgresql://companion_memory:test-memory@127.0.0.1:{port}/companion_memory') as db:
            self.assertEqual(matching_indices(db, 'альт -скрипка',
                ['альт -скрипка', 'альт', 'скрипка']), {1})
            self.assertEqual(matching_indices(db, 'abc-123', ['value abc-123']), {0})


if __name__ == '__main__':
    unittest.main()
