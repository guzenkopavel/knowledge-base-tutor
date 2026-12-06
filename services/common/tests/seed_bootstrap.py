"""Disposable Compose-test data only; execute on stdin within a service role."""
import hashlib
import psycopg
from services.common.register import register
from services.common.register_subject import register_subject
from services.memory.register_contact import register_contact
from services.user_profile.register_projection import register_projection
from services.user_profile.publish_dictionary import publish_dictionary

with psycopg.connect() as db:
    database = db.execute('SELECT current_database()').fetchone()[0]
    for app in (('a', 'b', 'c', 'd') if database == 'companion_memory' else
                ('a', 'b', 'c') if database == 'companion_user_profile' else ('a', 'b')):
        for suffix in (('', '-rotated') if app == 'a' else ('',)):
            token = 'bootstrap-' + app + suffix
            register(db, {'app_id': app, 'config_revision': 1,
                'config': {'max_jobs': 1 if app == 'a' else 3,
                           'memory_mode': 'read-previous' if app == 'b' else 'standard'},
                'tenants': ['studio'],
                'credential': {'sha256': hashlib.sha256(token.encode()).hexdigest(),
                               'principal': 'backend', 'permissions': ['service.diagnostics', 'session.open', 'session.read', 'event.write',
                                                                   'memory.write_explicit', 'memory.search', 'memory.context', 'context.read', 'owner.read', 'owner.manage', 'session.compact',
                                                                   'profile.dictionary', 'profile.manage', 'profile.confirm', 'profile.write', 'profile.erase', 'profile.project', 'profile.import',
                                                                   'persona.author', 'persona.publish_tenant', 'persona.read', 'persona.customize'],
                               'tenants': ['studio']}})
        if database == 'companion_memory':
            register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend',
                                  'user': 'u7', 'persona': 'mira', 'relation': 'relation-' + app,
                                  'channel': 'web', 'audience': 'private', 'speakers': [
                                      {'role': 'user', 'id': 'u7'}, {'role': 'persona', 'id': 'mira'},
                                      {'role': 'agent', 'id': 'app'}, {'role': 'tool', 'id': 'search'}]})
            if app == 'a':
                register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend',
                    'user': 'u7', 'persona': 'mira', 'relation': 'relation-' + app,
                    'channel': 'telegram', 'audience': 'private', 'speakers': [
                        {'role': 'user', 'id': 'u7'}, {'role': 'persona', 'id': 'mira'},
                        {'role': 'agent', 'id': 'app'}]})
                for persona in ('interaction-formal', 'interaction-familiar'):
                    register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend',
                        'user': 'interaction-user', 'persona': persona, 'relation': 'interaction-' + persona,
                        'channel': 'web', 'audience': 'private', 'speakers': [
                            {'role': 'user', 'id': 'interaction-user'}, {'role': 'persona', 'id': persona}]})
                register_contact(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend',
                    'user': 'u7', 'persona': 'literary', 'relation': 'relation-literary',
                    'channel': 'web', 'audience': 'private', 'speakers': [
                        {'role': 'user', 'id': 'u7'}, {'role': 'persona', 'id': 'literary'}]})
        else:
            register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7'})
            if database == 'companion_agent_profile' and app == 'a':
                register(db, {'app_id': 'a', 'config_revision': 1,
                    'config': {'max_jobs': 1, 'memory_mode': 'standard'}, 'tenants': ['studio'],
                    'credential': {'sha256': hashlib.sha256(b'bootstrap-a-other').hexdigest(),
                        'principal': 'other', 'permissions': ['persona.read', 'persona.customize'],
                        'tenants': ['studio']}})
                register_subject(db, {'app_id': 'a', 'tenant': 'studio', 'principal': 'other', 'user': 'u8'})
            if database == 'companion_user_profile':
                if app == 'a':
                    register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'interaction-user'})
                    for persona in ('interaction-formal', 'interaction-familiar'):
                        register_projection(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend',
                            'user': 'interaction-user', 'persona': persona, 'relation': 'interaction-' + persona,
                            'channel': 'web', 'audience': 'private', 'scene': None, 'branch': 'main',
                            'allow_initiative': False})
                register_projection(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u7',
                    'persona': 'mira', 'relation': 'relation-' + app, 'channel': 'web', 'audience': 'private',
                    'scene': None, 'branch': 'main', 'allow_initiative': False})
                if app == 'c':
                    register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend',
                        'user': 'interaction-candidate'})
                    register_projection(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend',
                        'user': 'interaction-candidate', 'persona': 'mira', 'relation': 'candidate-relation',
                        'channel': 'web', 'audience': 'private', 'scene': None, 'branch': 'main',
                        'allow_initiative': False})
                    register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u9'})
                    register_projection(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u9',
                        'persona': 'mira', 'relation': 'relation-c', 'channel': 'web', 'audience': 'private',
                        'scene': None, 'branch': 'main', 'allow_initiative': False})
                    register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u8'})
                    register_projection(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'u8',
                        'persona': 'mira', 'relation': 'relation-c', 'channel': 'web', 'audience': 'private',
                        'scene': None, 'branch': 'main', 'allow_initiative': True})
                    register_subject(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'standalone'})
                    register_projection(db, {'app_id': app, 'tenant': 'studio', 'principal': 'backend', 'user': 'standalone',
                        'persona': 'mira', 'relation': 'relation-c', 'channel': 'web', 'audience': 'private',
                        'scene': None, 'branch': 'main', 'allow_initiative': True})
                    fields = db.execute('SELECT fields FROM profile_dictionary_revisions WHERE app_id=%s AND is_current', (app,)).fetchone()[0]
                    fields = [f | {'accept_hypothesis': True, 'action_axis': 'length'}
                              if f['field'] == 'human.interest' else
                              f | {'accept_hypothesis': True} if f['field'] in ('human.goal', 'human.explanation')
                              else f for f in fields]
                    publish_dictionary(db, {'app_id': app, 'expected_revision': 1, 'fields': fields})
