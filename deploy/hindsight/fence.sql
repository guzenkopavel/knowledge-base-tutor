-- For the dedicated, pinned Hindsight PostgreSQL database, schema public.
-- Installation must be one transaction before starting Memory's engine worker.
-- Tombstones must be kept with the Hindsight database across backup/restore.
CREATE TABLE IF NOT EXISTS public.companion_retired_banks (
    bank_id text PRIMARY KEY,
    retired_at timestamptz
);
CREATE TABLE IF NOT EXISTS public.companion_retired_documents (
    bank_id text NOT NULL,
    document_id text NOT NULL,
    retired_at timestamptz,
    PRIMARY KEY (bank_id, document_id)
);

CREATE OR REPLACE FUNCTION public.companion_guard_document_operation()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE document text; retired timestamptz;
BEGIN
    -- Memory's shared banks submit only single-document async retain. Snapshot
    -- banks can contain batches and are protected by the separate bank fence.
    IF NEW.bank_id NOT LIKE 'bank-%' OR NEW.operation_type NOT IN ('batch_retain','retain') THEN
        RETURN NEW;
    END IF;
    document := NEW.result_metadata::jsonb ->> 'document_id';
    IF document IS NULL OR document = '' THEN
        RAISE EXCEPTION 'shared-bank retain must identify a document' USING ERRCODE = '55000';
    END IF;
    INSERT INTO public.companion_retired_documents (bank_id, document_id, retired_at)
    VALUES (NEW.bank_id, document, NULL)
    ON CONFLICT (bank_id, document_id) DO UPDATE SET document_id = EXCLUDED.document_id
    RETURNING retired_at INTO retired;
    IF retired IS NOT NULL THEN
        RAISE EXCEPTION 'retired Hindsight document' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$$;

-- Hindsight cancellation is cooperative: it marks a running operation
-- cancelled before its in-flight document/batch necessarily stops writing.
-- Memory cannot use that status as a cleanup receipt. Refuse cancellation in
-- its managed banks; previously cancelled operations remain conservatively
-- active until the operator has stopped the engine and reconciled them.
CREATE OR REPLACE FUNCTION public.companion_guard_cancel()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.bank_id LIKE 'bank-%' OR NEW.bank_id LIKE 'snap-%') THEN
        RAISE EXCEPTION 'cancellation is unsafe for managed Hindsight banks' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$$;

-- A legacy cancelled operation may still be writing. Keep its row (and
-- any active operation row) so retirement can continue to observe it.
CREATE OR REPLACE FUNCTION public.companion_guard_operation_delete()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (OLD.bank_id LIKE 'bank-%' OR OLD.bank_id LIKE 'snap-%')
       AND (OLD.status IS NULL OR OLD.status NOT IN ('completed','failed')) THEN
        RAISE EXCEPTION 'cannot delete an unfinished managed operation' USING ERRCODE = '55000';
    END IF;
    RETURN OLD;
END
$$;

-- Retrying a legacy cancelled operation does not prove its previous worker
-- has stopped. Only a deliberate offline reconciliation to failed may clear it.
CREATE OR REPLACE FUNCTION public.companion_guard_cancel_requeue()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.bank_id LIKE 'bank-%' OR NEW.bank_id LIKE 'snap-%') THEN
        RAISE EXCEPTION 'cancelled managed operation requires offline reconciliation' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$$;

CREATE OR REPLACE FUNCTION public.companion_retire_document(target_bank text, target_document text)
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF target_bank IS NULL OR target_bank NOT LIKE 'bank-%' OR target_document IS NULL OR target_document = '' THEN
        RAISE EXCEPTION 'shared bank and document required' USING ERRCODE = '22023';
    END IF;
    IF (SELECT count(*) FROM pg_catalog.pg_trigger t
        JOIN pg_catalog.pg_class c ON c.oid = t.tgrelid
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname='public' AND c.relname='async_operations' AND NOT t.tgisinternal
          AND t.tgenabled IN ('O','A')
          AND t.tgfoid='public.companion_guard_document_operation()'::regprocedure
          AND ((t.tgtype=7 AND t.tgname='companion_guard_document_insert')
            OR (t.tgtype=19 AND t.tgname='companion_guard_document_requeue'))) <> 2 THEN
        RAISE EXCEPTION 'Hindsight document fence is not installed' USING ERRCODE = '55000';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t
        JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname='async_operations' AND NOT t.tgisinternal
          AND t.tgenabled IN ('O','A') AND t.tgtype=19
          AND t.tgname='companion_guard_cancel'
          AND t.tgfoid='public.companion_guard_cancel()'::regprocedure) THEN
        RAISE EXCEPTION 'Hindsight cancellation guard is not installed' USING ERRCODE = '55000';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t
        JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname='async_operations' AND NOT t.tgisinternal
          AND t.tgenabled IN ('O','A') AND t.tgtype=19
          AND t.tgname='companion_guard_cancel_requeue'
          AND t.tgfoid='public.companion_guard_cancel_requeue()'::regprocedure) THEN
        RAISE EXCEPTION 'Hindsight cancelled retry guard is not installed' USING ERRCODE = '55000';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t
        JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname='async_operations' AND NOT t.tgisinternal
          AND t.tgenabled IN ('O','A') AND t.tgtype=11
          AND t.tgname='companion_guard_operation_delete'
          AND t.tgfoid='public.companion_guard_operation_delete()'::regprocedure) THEN
        RAISE EXCEPTION 'Hindsight operation deletion guard is not installed' USING ERRCODE = '55000';
    END IF;
    INSERT INTO public.companion_retired_documents (bank_id, document_id, retired_at)
    VALUES (target_bank, target_document, clock_timestamp())
    ON CONFLICT (bank_id,document_id) DO UPDATE
      SET retired_at = COALESCE(public.companion_retired_documents.retired_at, EXCLUDED.retired_at);
END
$$;

CREATE OR REPLACE FUNCTION public.companion_guard_bank_insert()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE retired timestamptz;
BEGIN
    -- A row write, rather than a lock followed by a snapshot read, both
    -- serializes admission with retirement and makes a stale REPEATABLE READ
    -- snapshot fail with serialization_failure instead of missing the fence.
    INSERT INTO public.companion_retired_banks (bank_id, retired_at)
    VALUES (NEW.bank_id, NULL)
    ON CONFLICT (bank_id) DO UPDATE SET bank_id = EXCLUDED.bank_id
    RETURNING retired_at INTO retired;
    IF retired IS NOT NULL THEN
        RAISE EXCEPTION 'retired Hindsight bank' USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END
$$;

CREATE OR REPLACE FUNCTION public.companion_retire_bank(target text)
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF target IS NULL OR target = '' THEN
        RAISE EXCEPTION 'bank id required' USING ERRCODE = '22023';
    END IF;
    -- A partial installation or a disabled trigger must not be mistaken for
    -- a durable fence. Installation itself is performed transactionally.
    IF (SELECT count(*) FROM pg_catalog.pg_trigger t
        JOIN pg_catalog.pg_class c ON c.oid = t.tgrelid
        JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND NOT t.tgisinternal
          AND t.tgenabled IN ('O', 'A')
          AND t.tgfoid = 'public.companion_guard_bank_insert()'::regprocedure
          AND ((t.tgtype = 7 AND (c.relname, t.tgname) IN (('banks', 'companion_guard_bank'),
                ('mental_models', 'companion_guard_model'), ('async_operations', 'companion_guard_operation')))
            OR (t.tgtype = 19 AND c.relname = 'async_operations' AND t.tgname = 'companion_guard_requeue'))) <> 4 THEN
        RAISE EXCEPTION 'Hindsight bank fence is not installed' USING ERRCODE = '55000';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t
        JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname='async_operations' AND NOT t.tgisinternal
          AND t.tgenabled IN ('O','A') AND t.tgtype=19
          AND t.tgname='companion_guard_cancel'
          AND t.tgfoid='public.companion_guard_cancel()'::regprocedure) THEN
        RAISE EXCEPTION 'Hindsight cancellation guard is not installed' USING ERRCODE = '55000';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t
        JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname='async_operations' AND NOT t.tgisinternal
          AND t.tgenabled IN ('O','A') AND t.tgtype=19
          AND t.tgname='companion_guard_cancel_requeue'
          AND t.tgfoid='public.companion_guard_cancel_requeue()'::regprocedure) THEN
        RAISE EXCEPTION 'Hindsight cancelled retry guard is not installed' USING ERRCODE = '55000';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_trigger t
        JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname='async_operations' AND NOT t.tgisinternal
          AND t.tgenabled IN ('O','A') AND t.tgtype=11
          AND t.tgname='companion_guard_operation_delete'
          AND t.tgfoid='public.companion_guard_operation_delete()'::regprocedure) THEN
        RAISE EXCEPTION 'Hindsight operation deletion guard is not installed' USING ERRCODE = '55000';
    END IF;
    INSERT INTO public.companion_retired_banks (bank_id, retired_at)
    VALUES (target, clock_timestamp())
    ON CONFLICT (bank_id) DO UPDATE
      SET retired_at = COALESCE(public.companion_retired_banks.retired_at, EXCLUDED.retired_at);
END
$$;

DROP TRIGGER IF EXISTS companion_guard_bank ON public.banks;
CREATE TRIGGER companion_guard_bank BEFORE INSERT ON public.banks
FOR EACH ROW EXECUTE FUNCTION public.companion_guard_bank_insert();
DROP TRIGGER IF EXISTS companion_guard_model ON public.mental_models;
CREATE TRIGGER companion_guard_model BEFORE INSERT ON public.mental_models
FOR EACH ROW EXECUTE FUNCTION public.companion_guard_bank_insert();
DROP TRIGGER IF EXISTS companion_guard_operation ON public.async_operations;
CREATE TRIGGER companion_guard_operation BEFORE INSERT ON public.async_operations
FOR EACH ROW EXECUTE FUNCTION public.companion_guard_bank_insert();
DROP TRIGGER IF EXISTS companion_guard_requeue ON public.async_operations;
CREATE TRIGGER companion_guard_requeue BEFORE UPDATE OF status ON public.async_operations
FOR EACH ROW WHEN (OLD.status IN ('completed','failed','cancelled')
  AND (NEW.status IS NULL OR NEW.status NOT IN ('completed','failed','cancelled')))
EXECUTE FUNCTION public.companion_guard_bank_insert();
DROP TRIGGER IF EXISTS companion_guard_document_insert ON public.async_operations;
CREATE TRIGGER companion_guard_document_insert BEFORE INSERT ON public.async_operations
FOR EACH ROW EXECUTE FUNCTION public.companion_guard_document_operation();
DROP TRIGGER IF EXISTS companion_guard_document_requeue ON public.async_operations;
CREATE TRIGGER companion_guard_document_requeue BEFORE UPDATE OF status ON public.async_operations
FOR EACH ROW WHEN (OLD.status IN ('completed','failed','cancelled')
  AND (NEW.status IS NULL OR NEW.status NOT IN ('completed','failed','cancelled')))
EXECUTE FUNCTION public.companion_guard_document_operation();

DROP TRIGGER IF EXISTS companion_guard_cancel ON public.async_operations;
CREATE TRIGGER companion_guard_cancel BEFORE UPDATE OF status ON public.async_operations
FOR EACH ROW WHEN (NEW.status='cancelled' AND
  (OLD.status IS NULL OR OLD.status NOT IN ('completed','failed','cancelled')))
EXECUTE FUNCTION public.companion_guard_cancel();

DROP TRIGGER IF EXISTS companion_guard_operation_delete ON public.async_operations;
CREATE TRIGGER companion_guard_operation_delete BEFORE DELETE ON public.async_operations
FOR EACH ROW EXECUTE FUNCTION public.companion_guard_operation_delete();

DROP TRIGGER IF EXISTS companion_guard_cancel_requeue ON public.async_operations;
CREATE TRIGGER companion_guard_cancel_requeue BEFORE UPDATE OF status ON public.async_operations
FOR EACH ROW WHEN (OLD.status='cancelled' AND
  (NEW.status IS NULL OR NEW.status NOT IN ('cancelled','failed')))
EXECUTE FUNCTION public.companion_guard_cancel_requeue();
