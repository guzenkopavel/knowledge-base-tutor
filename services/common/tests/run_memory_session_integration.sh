#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
container="companion-session-test-$$"
trap 'docker rm -f "$container" >/dev/null 2>&1 || true' EXIT HUP INT TERM
: "${PYTHON:=python3}" "${TEST_IMAGE:=pgvector/pgvector:pg17}"
docker run -d --name "$container" -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=test-admin \
    -e MEMORY_DB_PASSWORD=test-memory -e USER_PROFILE_DB_PASSWORD=test-user \
    -e AGENT_PROFILE_DB_PASSWORD=test-agent -e HINDSIGHT_DB_PASSWORD=test-hindsight \
    -p 127.0.0.1::5432 -v "$root/deploy/postgres/provision.sh:/tmp/provision.sh:ro" \
    -v "$root/deploy/postgres/provision-memobase-control.sh:/tmp/provision-memobase-control.sh:ro" "$TEST_IMAGE" \
    -c track_commit_timestamp=on -c "max_prepared_transactions=${TEST_MAX_PREPARED_TRANSACTIONS:-0}" >/dev/null
attempt=0
until docker exec "$container" pg_isready -h 127.0.0.1 -U postgres >/dev/null 2>&1; do
    attempt=$((attempt + 1)); [ "$attempt" -lt 30 ] || exit 1; sleep 1
done
docker exec "$container" sh /tmp/provision.sh >/dev/null
port=$(docker port "$container" 5432/tcp | sed 's/.*://')
cd "$root"
if [ "$#" -gt 0 ]; then
    TEST_PG_PORT="$port" TEST_PG_CONTAINER="$container" "$PYTHON" -m unittest "$@" -v
    exit $?
fi
TEST_PG_PORT="$port" TEST_PG_CONTAINER="$container" "$PYTHON" -m unittest services.common.tests.test_memory_session_integration \
    services.common.tests.test_memory_events_integration services.common.tests.test_memory_records_integration \
    services.common.tests.test_recall_anchor_expiry_integration \
    services.common.tests.test_occurrence_attempts_integration services.common.tests.test_occurrence_time \
    services.common.tests.test_occurrence_dispatch services.common.tests.test_occurrence_identity \
    services.common.tests.test_occurrence_models \
    services.common.tests.test_memory_rewind_integration services.common.tests.test_memory_temporal_integration \
    services.common.tests.test_time_walkthrough_integration \
    services.common.tests.test_memory_engine_quota_integration services.common.tests.test_engine_source_authority_integration \
    services.common.tests.test_engine_outbox_lock_integration \
    services.common.tests.test_hindsight_submission services.common.tests.test_release_image_lock \
    services.common.tests.test_engine_malformed_operation services.common.tests.test_window_unknown_receipt \
    services.common.tests.test_gateway_models services.common.tests.test_gateway_transit_integration \
    services.common.tests.test_gateway_route \
    services.common.tests.test_gateway_sse_integration services.common.tests.test_gateway_profile_sse_integration \
    services.common.tests.test_gateway_stream_parser \
    services.common.tests.test_gateway_capture_integration \
    services.common.tests.test_hindsight_race_wait \
    services.common.tests.test_memory_profile_notices_integration \
    services.common.tests.test_profile_notice_delivery_integration \
    services.common.tests.test_profile_source_notices_integration \
    services.common.tests.test_profile_notice_worker \
    services.common.tests.test_profile_memory_evidence_client \
    services.common.tests.test_profile_memory_http_integration \
    services.common.tests.test_profile_confirmation_authority_integration \
    services.common.tests.test_profile_confirmation_journal_integration \
    services.common.tests.test_profile_projection_client \
    services.common.tests.test_profile_change_semantic_cursor services.common.tests.test_profile_vector_search \
    services.common.tests.test_profile_text_search \
    services.common.tests.test_profile_recovery_version_integration \
    services.common.tests.test_memory_profile_context_integration \
    services.common.tests.test_memory_profile_remember_integration \
    services.common.tests.test_profile_mutation_client \
    services.common.tests.test_profile_source_baseline \
    services.common.tests.test_profile_baseline_isolation_integration \
    services.common.tests.test_profile_extraction \
    services.common.tests.test_profile_extractor_selection \
    services.common.tests.test_memobase_bridge \
    services.common.tests.test_memobase_provision_integration \
    services.common.tests.test_profile_extraction_windows_integration \
    services.common.tests.test_profile_extraction_worker_integration services.common.tests.test_profile_toggle_race_integration \
    services.common.tests.test_profile_erasure_before_extraction_integration \
    services.common.tests.test_profile_capture_erasure_integration \
    services.common.tests.test_profile_subject_serialization_integration \
    services.common.tests.test_profile_dictionary_client \
    services.common.tests.test_memory_profile_evidence_integration \
    services.common.tests.test_memory_embeddings \
    services.common.tests.test_memory_contact_integration services.common.tests.test_memory_context \
    services.common.tests.test_memory_event_conditions_integration services.common.tests.test_memory_commit_clock_integration \
    services.common.tests.test_profile_dictionary_integration \
    services.common.tests.test_profile_access_integration services.common.tests.test_profile_claims_integration \
    services.common.tests.test_profile_cutover_audit_integration \
    services.common.tests.test_profile_projection_integration services.common.tests.test_profile_import_integration -v
