-- USD micros only. A shared envelope may contain several private sub-budgets.
CREATE TABLE library_budgets (
    app text NOT NULL, tenant text NOT NULL, id text NOT NULL,
    parent text, version bigint NOT NULL CHECK (version>0),
    ceiling bigint NOT NULL CHECK (ceiling>=0),
    reserved bigint NOT NULL DEFAULT 0 CHECK (reserved>=0),
    spent bigint NOT NULL DEFAULT 0 CHECK (spent>=0),
    PRIMARY KEY (app,tenant,id),
    FOREIGN KEY (app,tenant) REFERENCES application_tenants,
    FOREIGN KEY (app,tenant,parent) REFERENCES library_budgets,
    CHECK (parent IS DISTINCT FROM id),
    CHECK (reserved+spent<=ceiling)
);

-- This row is both the durable work item and its transactional outbox.
CREATE TABLE library_work (
    id text PRIMARY KEY,
    app text NOT NULL, tenant text NOT NULL, principal text NOT NULL, subject text NOT NULL,
    collection text NOT NULL REFERENCES collections, budget text NOT NULL,
    fingerprint text NOT NULL, request jsonb NOT NULL, authority jsonb NOT NULL,
    state text NOT NULL CHECK (state IN
      ('accepted','deferred','running','unknown','review','confirmed','cancelled','rejected','stale')),
    reason text, generation bigint NOT NULL DEFAULT 0,
    available_at timestamptz NOT NULL DEFAULT now(),
    provider_key text NOT NULL UNIQUE, dispatch_started boolean NOT NULL DEFAULT false,
    reserved bigint NOT NULL DEFAULT 0 CHECK (reserved>=0),
    charged bigint NOT NULL DEFAULT 0 CHECK (charged>=0),
    provider_receipt text UNIQUE, candidate jsonb, result jsonb,
    FOREIGN KEY (app,tenant,budget) REFERENCES library_budgets,
    CHECK (provider_receipt IS NULL OR (dispatch_started AND reserved=0))
);
CREATE UNIQUE INDEX library_single_work ON library_work(fingerprint)
    WHERE state IN ('accepted','deferred','running','unknown','review','confirmed');
CREATE INDEX library_work_queue ON library_work(available_at,id)
    WHERE state IN ('accepted','deferred','running','unknown');
CREATE INDEX library_work_result ON library_work ((result->>'collectionId'),(result->>'objectId'));

CREATE TABLE library_requests (
    operation text PRIMARY KEY REFERENCES operations(id) DEFERRABLE INITIALLY DEFERRED,
    work text NOT NULL REFERENCES library_work, cancelled boolean NOT NULL DEFAULT false,
    cancellation text UNIQUE REFERENCES operations(id) DEFERRABLE INITIALLY DEFERRED
);
CREATE INDEX library_work_consumers ON library_requests(work) WHERE NOT cancelled;

-- Local synthetic supplier. Independent commit, survives a worker crash or a lost response.
CREATE TABLE library_synthetic_provider (
    provider_key text PRIMARY KEY, receipt text NOT NULL UNIQUE, cost bigint NOT NULL CHECK(cost>=0),
    candidate jsonb NOT NULL, visible boolean NOT NULL, created timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER immutable_supplier_receipt BEFORE DELETE ON library_synthetic_provider
    FOR EACH ROW EXECUTE FUNCTION immutable_record();
