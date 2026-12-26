-- Consumer-scoped streams. Only versions previously resolved to this subscriber are tracked.
CREATE TABLE subscriptions (
    id text PRIMARY KEY, app text NOT NULL, tenant text NOT NULL,
    principal text NOT NULL, subject text NOT NULL, cursor bigint NOT NULL DEFAULT 0,
    FOREIGN KEY(app,tenant) REFERENCES application_tenants
);
CREATE TABLE watches (
    subscription text REFERENCES subscriptions,
    collection text, object_id text, revision bigint,
    PRIMARY KEY(subscription,collection,object_id,revision),
    FOREIGN KEY(collection,object_id,revision) REFERENCES revisions
);
CREATE INDEX watch_ref ON watches(collection,object_id,revision);
CREATE TABLE library_events (
    subscription text REFERENCES subscriptions, sequence bigint NOT NULL,
    event_id uuid NOT NULL DEFAULT gen_random_uuid(), kind text NOT NULL,
    collection text NOT NULL, object_id text NOT NULL, revision bigint NOT NULL,
    PRIMARY KEY(subscription,sequence), UNIQUE(event_id)
);
CREATE FUNCTION emit_library_event() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE target record; n bigint; event_kind text; consumer text; org text; person text;
BEGIN
    IF TG_TABLE_NAME='grants' THEN
        consumer:=NEW.app; org:=NEW.tenant; person:=NEW.subject;
        event_kind:='resource.revoked';
    ELSIF TG_TABLE_NAME='licenses' THEN
        event_kind:='resource.revoked';
    ELSIF TG_TABLE_NAME='revisions' THEN
        event_kind:='revision.changed';
    ELSE
        event_kind:='review.changed';
    END IF;
    FOR target IN SELECT w.* FROM watches w JOIN subscriptions s ON w.subscription=s.id
        WHERE w.collection=NEW.collection
          AND (NEW.object_id='' OR w.object_id=NEW.object_id)
          AND (NEW.revision=0 OR w.revision=NEW.revision OR event_kind='revision.changed')
          AND (consumer IS NULL OR (consumer=s.app AND org=s.tenant AND (person='' OR person=s.subject)))
        ORDER BY w.subscription,w.object_id,w.revision
    LOOP
        UPDATE subscriptions SET cursor=cursor+1 WHERE id=target.subscription RETURNING cursor INTO n;
        INSERT INTO library_events(subscription,sequence,kind,collection,object_id,revision)
            VALUES(target.subscription,n,event_kind,target.collection,target.object_id,target.revision);
    END LOOP;
    RETURN NEW;
END $$;
CREATE TRIGGER acl_event AFTER INSERT OR UPDATE ON grants FOR EACH ROW EXECUTE FUNCTION emit_library_event();
CREATE TRIGGER license_event AFTER UPDATE ON licenses FOR EACH ROW EXECUTE FUNCTION emit_library_event();
CREATE TRIGGER revision_event AFTER INSERT ON revisions FOR EACH ROW EXECUTE FUNCTION emit_library_event();
CREATE TRIGGER decision_event AFTER INSERT ON graph_decisions FOR EACH ROW EXECUTE FUNCTION emit_library_event();
CREATE TRIGGER replacement_event AFTER INSERT ON graph_replacements FOR EACH ROW EXECUTE FUNCTION emit_library_event();
