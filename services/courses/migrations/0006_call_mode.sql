-- A lease issued to a stale tab cannot inherit a later automatic setting.
ALTER TABLE call_grants ADD COLUMN mode_rev bigint;
