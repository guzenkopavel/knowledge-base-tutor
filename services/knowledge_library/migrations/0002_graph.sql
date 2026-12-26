-- A decision never rewrites the meaning or identity of a prior assertion.
CREATE TABLE graph_links (
    id text PRIMARY KEY,
    collection text NOT NULL, object_id text NOT NULL, revision bigint NOT NULL,
    target jsonb NOT NULL, role text NOT NULL, fragment text NOT NULL,
    applicability text NOT NULL,
    link jsonb NOT NULL,
    FOREIGN KEY (collection,object_id,revision) REFERENCES revisions,
    UNIQUE (collection,object_id,revision,fragment,target,role,applicability)
);
CREATE INDEX graph_link_targets ON graph_links (collection,target,role);
CREATE INDEX graph_link_versions ON graph_links (collection,(target->>'objectId'),(target->>'revision'));

CREATE TABLE graph_decisions (
    sequence bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    collection text NOT NULL, object_id text NOT NULL, revision bigint NOT NULL,
    fragment text NOT NULL, link_id text REFERENCES graph_links,
    purpose text NOT NULL,
    decision jsonb NOT NULL,
    app text NOT NULL, tenant text NOT NULL, principal text NOT NULL, subject text NOT NULL,
    FOREIGN KEY (collection,object_id,revision) REFERENCES revisions
);
CREATE INDEX graph_decision_ref ON graph_decisions
    (collection,object_id,revision,fragment,purpose,sequence DESC);
CREATE INDEX graph_decision_link ON graph_decisions (link_id,purpose,sequence DESC);
CREATE TRIGGER immutable_graph_decision BEFORE UPDATE OR DELETE ON graph_decisions
    FOR EACH ROW EXECUTE FUNCTION immutable_record();
CREATE TRIGGER immutable_graph_link BEFORE UPDATE OR DELETE ON graph_links
    FOR EACH ROW EXECUTE FUNCTION immutable_record();

CREATE TABLE graph_replacements (
    sequence bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    collection text NOT NULL, object_id text NOT NULL, revision bigint NOT NULL,
    action text NOT NULL CHECK (action IN ('merge','split','undo')),
    targets jsonb NOT NULL, decision jsonb NOT NULL,
    app text NOT NULL, tenant text NOT NULL, principal text NOT NULL, subject text NOT NULL,
    FOREIGN KEY (collection,object_id,revision) REFERENCES revisions
);
CREATE INDEX graph_current_replacement ON graph_replacements
    (collection,object_id,revision,sequence DESC);
CREATE TRIGGER immutable_graph_replacement BEFORE UPDATE OR DELETE ON graph_replacements
    FOR EACH ROW EXECUTE FUNCTION immutable_record();
