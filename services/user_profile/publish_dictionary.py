"""Publish an immutable, application-specific profile dictionary revision."""
import argparse
import json
import math
import os
from pathlib import Path

from psycopg.types.json import Jsonb
from services.common.register import _id


def publish_dictionary(connection, manifest):
    if not isinstance(manifest, dict) or set(manifest) != {'app_id', 'expected_revision', 'fields'}:
        raise ValueError('invalid dictionary manifest')
    app = _id(manifest['app_id'], 'app_id')
    expected, fields = manifest['expected_revision'], manifest['fields']
    if type(expected) is not int or expected < 1 or not isinstance(fields, list) or len(fields) > 200:
        raise ValueError('invalid dictionary revision or fields')
    seen = set()
    for field in fields:
        if not isinstance(field, dict) or set(field) != {'field', 'value_type', 'allowed_values', 'purpose',
                                                       'action_axis', 'accept_hypothesis'}:
            raise ValueError('invalid dictionary field')
        name = _id(field['field'], 'field')
        if name in seen:
            raise ValueError('duplicate dictionary field')
        seen.add(name)
        if field['value_type'] not in ('string', 'number', 'boolean') or field['purpose'] not in ('fact', 'preference', 'observation'):
            raise ValueError('invalid dictionary type or purpose')
        if field['action_axis'] is not None:
            _id(field['action_axis'], 'action_axis')
        if type(field['accept_hypothesis']) is not bool or not isinstance(field['allowed_values'], list) or len(field['allowed_values']) > 100:
            raise ValueError('invalid dictionary options')
        for value in field['allowed_values']:
            valid = (isinstance(value, str) and len(value) <= 4096) if field['value_type'] == 'string' else (
                type(value) in (int, float) and math.isfinite(value) if field['value_type'] == 'number' else type(value) is bool)
            if not valid:
                raise ValueError('dictionary value does not match type')
    with connection.transaction():
        from services.user_profile.request_gate import guard_operator
        guard_operator(connection, app)
        row = connection.execute('SELECT app_id FROM applications WHERE app_id=%s FOR UPDATE', (app,)).fetchone()
        if not row:
            raise ValueError('unknown application')
        current = connection.execute('SELECT revision,fields FROM profile_dictionary_revisions WHERE app_id=%s AND is_current FOR UPDATE', (app,)).fetchone()
        if not current or current[0] != expected:
            raise ValueError('dictionary revision conflict')
        if current[1] == fields:
            return current[0]
        revision = connection.execute('SELECT COALESCE(MAX(revision),0)+1 FROM profile_dictionary_revisions WHERE app_id=%s', (app,)).fetchone()[0]
        connection.execute('UPDATE profile_dictionary_revisions SET is_current=false WHERE app_id=%s AND is_current', (app,))
        connection.execute('INSERT INTO profile_dictionary_revisions(app_id,revision,fields,is_current) VALUES (%s,%s,%s,true)',
                           (app, revision, Jsonb(fields)))
        return revision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', type=Path)
    args = parser.parse_args()
    from services.user_profile.operator_authority import operator_connection
    manifest = json.loads(args.file.read_text(encoding='utf-8'))
    app = _id(manifest.get('app_id') if isinstance(manifest,dict) else None, 'app_id')
    with operator_connection(app) as db:
        revision = publish_dictionary(db, manifest)
    print('published dictionary revision', revision)


if __name__ == '__main__':
    main()
