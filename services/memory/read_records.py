"""Owner-visible current records, filtered against current source authority."""
from services.memory.policies import lock_authorized_session
from services.memory.scope import lock_current_identity
from services.memory.sessions import new_id


class RecordCursorStale(Exception):
    pass


class MinimumVersionUnavailable(Exception):
    pass


def list_records(connection, identity, session_id, min_version, cursor, limit, only_ids=None):
    with connection.transaction():
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        tenant, user, persona, branch_rev, _, scene, branch = session[:7]
        scope = (identity.app_id, tenant, user, persona)
        policy_epoch = connection.execute('''SELECT policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''', scope).fetchone()[0]
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', scope[:3]).fetchone()[0]
        now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
        from services.memory.packets import grant_fingerprint
        fingerprint = grant_fingerprint(connection, identity, scope)
        if min_version is not None and version < min_version:
            raise MinimumVersionUnavailable()
        after = ''
        prior_expiry = None
        if cursor:
            prior = connection.execute('''SELECT version,policy_epoch,branch_rev,after_record_id,expires_at,
              credential_digest,config_revision,grant_fingerprint FROM memory_record_cursors
              WHERE cursor_id=%s AND app_id=%s AND tenant_id=%s AND principal=%s AND session_id=%s
                AND expires_at>%s''',
              (cursor, identity.app_id, tenant, identity.principal, session_id, now)).fetchone()
            if (not prior or tuple(prior[:3]) != (version, policy_epoch, branch_rev)
                    or prior[5] != identity.credential_digest or prior[6] != identity.config_revision
                    or bytes(prior[7]) != fingerprint):
                raise RecordCursorStale()
            after = prior[3]
            prior_expiry = prior[4]
        rows = connection.execute('''SELECT m.record_id,m.current_rev,m.area,r.fact,r.actor,r.source_status,
               m.initiative,memory_knowledge_time(r.commit_transaction)
          FROM memory_records m JOIN memory_record_revisions r ON (r.record_id,r.rev)=(m.record_id,m.current_rev)
          WHERE (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s) AND m.revoked_at IS NULL
            AND (m.area='relation' OR (m.area='scene' AND m.scene_key=%s AND m.branch=%s))
            AND m.record_id>%s AND (%s::text[] IS NULL OR m.record_id=ANY(%s::text[]))
            AND (NOT (r.fact ? 'effective_at') OR (r.fact->>'effective_at')::timestamptz<=%s)
            AND (NOT (r.fact ? 'effective_until') OR (r.fact->>'effective_until')::timestamptz>%s)
            AND NOT EXISTS (SELECT 1 FROM memory_record_basis b
              JOIN memory_event_sources s ON s.service_id=b.source_id
              JOIN memory_sessions original ON original.session_id=s.session_id
              WHERE b.record_id=m.record_id AND b.record_rev=m.current_rev AND (
                s.revoked_at IS NOT NULL OR s.current_rev<>b.source_rev OR EXISTS (
                  SELECT 1 FROM memory_source_redactions d WHERE d.source_id=s.service_id
                    AND (d.area='relation' OR (d.area='scene' AND d.scene_key=%s AND d.branch=%s))) OR NOT EXISTS (
                  SELECT 1 FROM memory_scope_grants g WHERE
                   (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal)
                    = (original.app_id,original.tenant_id,original.user_id,original.persona_id,
                       original.channel,original.audience,original.scene_key,original.branch,%s))))
            AND NOT EXISTS (SELECT 1 FROM memory_record_conditions c JOIN memory_event_sources s ON s.service_id=c.source_id
              JOIN memory_sessions original ON original.session_id=s.session_id
              WHERE c.record_id=m.record_id AND c.record_rev=m.current_rev AND (
                s.revoked_at IS NOT NULL OR s.current_rev<>c.source_rev OR EXISTS (
                  SELECT 1 FROM memory_source_redactions d WHERE d.source_id=s.service_id
                    AND (d.area='relation' OR (d.area='scene' AND d.scene_key=%s AND d.branch=%s))) OR NOT EXISTS (
                  SELECT 1 FROM memory_scope_grants g WHERE
                   (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal)
                    = (original.app_id,original.tenant_id,original.user_id,original.persona_id,
                       original.channel,original.audience,original.scene_key,original.branch,%s))))
          ORDER BY m.record_id LIMIT %s''', scope + (scene, branch, after, only_ids, only_ids, now, now, scene, branch, identity.principal,
                                                     scene, branch, identity.principal, limit + 1)).fetchall()
        items = []
        for row in rows[:limit]:
            evidence = connection.execute('''SELECT s.service_id,b.source_rev,r.event,memory_knowledge_time(r.commit_transaction),s.source_kind
              FROM memory_record_basis b JOIN memory_event_sources s ON s.service_id=b.source_id
              JOIN memory_event_revisions r ON
                (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
                = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,b.source_rev)
              JOIN memory_sessions original ON original.session_id=s.session_id
              JOIN memory_scope_grants g ON
                (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal)
                = (original.app_id,original.tenant_id,original.user_id,original.persona_id,original.channel,
                   original.audience,original.scene_key,original.branch,%s)
              WHERE b.record_id=%s AND b.record_rev=%s FOR SHARE OF s,g''',
              (identity.principal, row[0], row[1])).fetchall()
            expected = connection.execute('SELECT count(*) FROM memory_record_basis WHERE record_id=%s AND record_rev=%s',
                                          (row[0], row[1])).fetchone()[0]
            if len(evidence) != expected:
                continue
            sources = []
            for source_id, rev, content, recorded_at, kind in evidence:
                if kind == 'inline':
                    meta, text = content['inline'], content['inline']['text']
                else:
                    meta = content['meta']
                    data = content['data']
                    text = data.get('text') if data['kind'] == 'message' and data['stage'] == 'final_input' else None
                item = {'ref': {'authority': 'service', 'id': source_id, 'rev': rev},
                        'speaker': meta['speaker'], 'origin': meta['origin'], 'at': meta['at'],
                        'modality': meta['modality'], 'recorded_at': recorded_at.isoformat(),
                        'citation': 'quote' if text else 'value_only'}
                if text:
                    item['excerpt'] = text
                if 'source_zone' in meta:
                    item['source_zone'] = meta['source_zone']
                sources.append(item)
            items.append({'record_id': row[0], 'record_rev': row[1], 'area': row[2], 'fact': row[3],
                          'basis': sources, 'actor': row[4], 'source_status': row[5], 'initiative': row[6],
                          'revised_at': row[7].isoformat()})
        next_cursor = None
        # A record can enter or leave the active set without a version change.
        # Bind every page to the earliest such boundary, including records not
        # present on this page, and never prolong an earlier cursor's expiry.
        boundary = connection.execute('''SELECT min(t.at) FROM memory_records m
          JOIN memory_record_revisions r ON (r.record_id,r.rev)=(m.record_id,m.current_rev)
          CROSS JOIN LATERAL (VALUES ((r.fact->>'effective_at')::timestamptz),
                                    ((r.fact->>'effective_until')::timestamptz)) AS t(at)
          WHERE (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s)
            AND m.revoked_at IS NULL AND (m.area='relation' OR (m.area='scene' AND m.scene_key=%s AND m.branch=%s))
            AND NOT EXISTS (SELECT 1 FROM memory_record_basis b
              JOIN memory_event_sources s ON s.service_id=b.source_id
              JOIN memory_sessions original ON original.session_id=s.session_id
              WHERE b.record_id=m.record_id AND b.record_rev=m.current_rev AND (
                s.revoked_at IS NOT NULL OR s.current_rev<>b.source_rev OR EXISTS (
                  SELECT 1 FROM memory_source_redactions d WHERE d.source_id=s.service_id
                    AND (d.area='relation' OR (d.area='scene' AND d.scene_key=%s AND d.branch=%s))) OR NOT EXISTS (
                  SELECT 1 FROM memory_scope_grants g WHERE
                   (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal)
                    = (original.app_id,original.tenant_id,original.user_id,original.persona_id,
                       original.channel,original.audience,original.scene_key,original.branch,%s))))
            AND NOT EXISTS (SELECT 1 FROM memory_record_conditions c JOIN memory_event_sources s ON s.service_id=c.source_id
              JOIN memory_sessions original ON original.session_id=s.session_id
              WHERE c.record_id=m.record_id AND c.record_rev=m.current_rev AND (
                s.revoked_at IS NOT NULL OR s.current_rev<>c.source_rev OR EXISTS (
                  SELECT 1 FROM memory_source_redactions d WHERE d.source_id=s.service_id
                    AND (d.area='relation' OR (d.area='scene' AND d.scene_key=%s AND d.branch=%s))) OR NOT EXISTS (
                  SELECT 1 FROM memory_scope_grants g WHERE
                   (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal)
                    = (original.app_id,original.tenant_id,original.user_id,original.persona_id,
                       original.channel,original.audience,original.scene_key,original.branch,%s))))
            AND t.at>%s''', scope + (scene,branch,scene,branch,identity.principal,
                                      scene,branch,identity.principal,now)).fetchone()[0]
        deadline = min(value for value in (boundary,prior_expiry) if value is not None) if boundary or prior_expiry else None
        if deadline and connection.execute('SELECT clock_timestamp() >= %s',(deadline,)).fetchone()[0]:
            raise RecordCursorStale()
        if len(rows) > limit:
            next_cursor = new_id('cur')
            connection.execute('''INSERT INTO memory_record_cursors
              (cursor_id,app_id,tenant_id,principal,session_id,version,policy_epoch,branch_rev,after_record_id,expires_at,
               credential_digest,config_revision,grant_fingerprint)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,least(clock_timestamp()+interval '1 hour',coalesce(%s::timestamptz,'infinity'::timestamptz)),%s,%s,%s)''',
              (next_cursor, identity.app_id, tenant, identity.principal, session_id, version, policy_epoch, branch_rev,
               rows[limit-1][0],deadline,identity.credential_digest,identity.config_revision,fingerprint))
        return {'stamp': {'version': version, 'policy_epoch': policy_epoch, 'branch_rev': branch_rev},
                'items': items, 'next_cursor': next_cursor}
