"""Return typed facts belonging to one still-authorized context packet."""
from datetime import datetime
from services.memory.events import MemoryDisabled, StaleContext
from services.memory.packets import checked_anchor, grant_fingerprint
from services.memory.policies import lock_authorized_session
from services.memory.read_records import list_records
from services.memory.scope import lock_current_identity


def read_turn_inputs(connection, identity, session_id, body):
    with connection.transaction():
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        tenant, user, persona, branch_rev = session[:4]
        scope = (identity.app_id, tenant, user, persona)
        policy = connection.execute('''SELECT read_enabled,policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''', scope).fetchone()
        if not policy[0]:
            raise MemoryDisabled()
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', scope[:3]).fetchone()[0]
        stamp = {'version':version,'policy_epoch':policy[1],'branch_rev':branch_rev}
        fingerprint = grant_fingerprint(connection, identity, scope)
        row = connection.execute('SELECT purpose,view FROM memory_context_packets WHERE packet_id=%s',
                                 (body['packet_id'],)).fetchone()
        if not row:
            raise StaleContext()
        now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
        anchor = checked_anchor(connection, identity, session_id,
            {'anchor_packet_id':body['packet_id'],'turn_id':body['turn_id'],'purpose':row[0],'view':row[1]},
            scope, stamp, fingerprint, now)
        refs = connection.execute('''SELECT block_index,record_id,record_rev,area,use_kind,reading
          FROM memory_context_packet_blocks WHERE packet_id=%s ORDER BY block_index''',
          (body['packet_id'],)).fetchall()
        records = {}
        live_ids = list({ref[1] for ref in refs if ref[5] == 'live'})
        if live_ids:
            # A packet contains at most 128 blocks. Reopen only those records;
            # unrelated profile size must not prevent validation of the packet.
            page = list_records(connection, identity, session_id, version, None, 128, only_ids=live_ids)
            if page['next_cursor']:
                raise StaleContext()
            records = {(item['record_id'],item['record_rev']): item for item in page['items']}
        historical = {}
        historical_refs = [ref for ref in refs if ref[5] == 'historical']
        if historical_refs:
            from services.memory.temporal_records import temporal_hits
            view = dict(row[1])
            for key in ('valid_at', 'known_at', 'from', 'before'):
                if key in view:
                    view[key] = datetime.fromisoformat(view[key].replace('Z', '+00:00'))
            ids = [ref[1] for ref in historical_refs]
            rows = connection.execute('''SELECT m.record_id,r.rev,m.area,r.fact,r.revised_at,m.initiative,r.version
              FROM memory_records m JOIN LATERAL (
                SELECT rev,fact,memory_knowledge_time(v.commit_transaction) AS revised_at,version FROM memory_record_revisions v
                WHERE v.record_id=m.record_id AND memory_knowledge_time(v.commit_transaction)<=%s ORDER BY v.rev DESC LIMIT 1
              ) r ON true WHERE m.record_id=ANY(%s) AND m.revoked_at IS NULL
                AND (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s)
                AND (m.area='relation' OR (m.scene_key=%s AND m.branch=%s))''',
                (anchor[2],ids) + scope + tuple(session[5:7])).fetchall()
            hits = temporal_hits(connection, identity, session_id, session,
                {'view':view,'lookup':{},'purpose':row[0],'limit':128}, scope, anchor[2], anchor[0],
                candidate_rows=rows, with_evidence=True)
            historical = {(hit['record_id'],hit['record_rev']): {'area':hit['area'],'fact':fact}
                          for hit, _, fact in hits}
        inputs = []
        for index, record_id, revision, area, use, reading in refs:
            item = (historical if reading == 'historical' else records).get((record_id,revision))
            if not item or item['area'] != area:
                raise StaleContext()
            fact = item['fact']
            inputs.append({'block_index':index,'area':area,'field':fact['field'],
                           'value':fact['value'],'qualifier':{},'use':use})
        if connection.execute('SELECT clock_timestamp()').fetchone()[0] >= anchor[1]:
            raise StaleContext()
        return {'turn_id':body['turn_id'],'packet_id':body['packet_id'],'stamp':stamp,
                'expires_at':anchor[1].isoformat(),'profile_snapshot':None,'dictionary_revision':None,'inputs':inputs}
