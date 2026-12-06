\set ON_ERROR_STOP on
BEGIN;
INSERT INTO applications VALUES
    ('app-a', 1, '{"memory": true}'),
    ('app-b', 1, '{"memory": false}');
INSERT INTO application_tenants VALUES ('app-a', 'studio'), ('app-b', 'studio');
INSERT INTO credentials VALUES
    (decode(repeat('aa', 32), 'hex'), 'app-a', 'backend', ARRAY['session.open'], NULL),
    (decode(repeat('bb', 32), 'hex'), 'app-b', 'backend', ARRAY['session.open'], NULL);
INSERT INTO credential_tenants VALUES
    (decode(repeat('aa', 32), 'hex'), 'app-a', 'studio'),
    (decode(repeat('bb', 32), 'hex'), 'app-b', 'studio');

DO $$
BEGIN
    IF (SELECT count(*) FROM application_tenants WHERE tenant_id = 'studio') <> 2 THEN
        RAISE EXCEPTION 'tenant collision';
    END IF;
    BEGIN
        INSERT INTO credential_tenants VALUES
            (decode(repeat('aa', 32), 'hex'), 'app-b', 'studio');
        RAISE EXCEPTION 'cross-application credential binding accepted';
    EXCEPTION WHEN foreign_key_violation THEN
        NULL;
    END;
END $$;
ROLLBACK;
