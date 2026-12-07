-- Existing results and handoffs are derived from their corresponding tool call.
INSERT INTO memory_source_dependencies(derived_id,basis_id,basis_rev)
SELECT target.service_id, call.service_id, call.current_rev
FROM memory_event_sources target
JOIN memory_event_revisions tr ON
  (tr.app_id,tr.tenant_id,tr.user_id,tr.persona_id,tr.principal,tr.scene_key,tr.branch,tr.source_id,tr.source_rev)
  = (target.app_id,target.tenant_id,target.user_id,target.persona_id,target.principal,target.scene_key,target.branch,target.source_id,target.current_rev)
JOIN memory_event_sources call ON call.session_id=target.session_id AND call.seq<target.seq
JOIN memory_event_revisions cr ON
  (cr.app_id,cr.tenant_id,cr.user_id,cr.persona_id,cr.principal,cr.scene_key,cr.branch,cr.source_id,cr.source_rev)
  = (call.app_id,call.tenant_id,call.user_id,call.persona_id,call.principal,call.scene_key,call.branch,call.source_id,call.current_rev)
WHERE tr.event->'data'->>'kind' IN ('tool_result','handoff')
  AND cr.event->'data'->>'kind'='tool_call'
  AND tr.event->'data'->>'call_id'=cr.event->'data'->>'call_id'
  AND tr.event->'meta'->>'turn_id'=cr.event->'meta'->>'turn_id'
ON CONFLICT DO NOTHING;
