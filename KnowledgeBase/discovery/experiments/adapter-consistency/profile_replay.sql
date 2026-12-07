-- Run with psql on a disposable database. No persisted tables or model calls.
-- Compare three designs against one erased and subsequently re-enabled profile.
-- memory_dependency is stable for a source revision across renewals of its proof.
-- capture_generation is a proposed private binding made at original capture.
WITH
profiles(tenant, subject, profile_version, capture_generation) AS (
    VALUES ('t1','lina',6,2), ('t2','lina',6,2)
),
erased_dependencies(tenant, subject, memory_dependency) AS (
    VALUES ('t1','lina','known-before')
),
cases(name, tenant, basis, expected_version, dependency, capture_generation,
      expected_cas, expected_with_ledger, expected_with_generation) AS (
    VALUES
    ('queued_before_erasure',       't1','memory',4,'known-before', 1, false,false,false),
    ('seen_source_new_extraction',  't1','memory',6,'known-before', 1, true, false,false),
    ('unseen_old_source_backfill',  't1','memory',6,'first-offered',1, true, true, false),
    ('fresh_source_same_content',   't1','memory',6,'new-source',   2, true, true, true),
    ('source_capture_unverified',   't1','memory',6,'unverified',NULL, true, true, false),
    ('new_owner_setting',           't1','setting',6,NULL,        NULL, true, true, true),
    ('other_tenant_same_local_ids', 't2','memory',6,'known-before', 2, true, true, true)
),
eligibility AS (
    SELECT c.*, p.capture_generation AS active_generation,
           c.expected_version=p.profile_version AS cas_ok,
           NOT EXISTS (
               SELECT 1 FROM erased_dependencies d
               WHERE d.tenant=p.tenant AND d.subject=p.subject
                 AND d.memory_dependency=c.dependency
           ) AS absent_from_erased_ledger
    FROM cases c JOIN profiles p ON p.tenant=c.tenant AND p.subject='lina'
),
decisions AS (
    SELECT *, cas_ok AND absent_from_erased_ledger AS ledger_ok,
           cas_ok AND absent_from_erased_ledger AND (
               basis='setting' OR COALESCE(capture_generation=active_generation, false)
           ) AS generation_ok
    FROM eligibility
)
SELECT name, cas_ok, ledger_ok, generation_ok,
       (cas_ok=expected_cas AND ledger_ok=expected_with_ledger
        AND generation_ok=expected_with_generation) AS passed
FROM decisions ORDER BY name;
