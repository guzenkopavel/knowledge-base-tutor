"""Immutable assistant events must not keep the indexing worker busy."""
from unittest.mock import Mock, patch

from services.common.tests.test_memory_revocations_integration import DSN, MemoryEventFixture
from services.memory.embedding_worker import run_once
from services.memory.engine_queue import register_outbox


class EmbeddingIdleTest(MemoryEventFixture):
    def test_only_unsupported_revisions_stop_retrying(self):
        import psycopg
        reply = self.append('reply', data={'kind': 'message', 'stage': 'generated', 'text': 'Hello'})['source']
        self.append('seen', data={'kind': 'delivery', 'confirmed': 'shown', 'prefix_chars': 3, 'target': reply})
        self.append('input')
        provider = Mock()
        provider.embed.return_value = [1., 0., 0.]
        with psycopg.connect(DSN, autocommit=True) as db, db.transaction(force_rollback=True):
            db.execute("""UPDATE applications SET config=config ||
                '{"embeddings":{"enabled":true,"model_revision":"m","dimensions":3}}'::jsonb,
                config_revision=config_revision+1 WHERE app_id=%s""", (self.token,))
            while register_outbox(db):
                pass
            db.execute("UPDATE memory_embedding_tasks SET next_attempt='infinity'")
            db.execute("""INSERT INTO memory_embedding_tasks(job_id,model_revision,dimensions)
                          SELECT job_id,'m',3 FROM memory_engine_jobs WHERE app_id=%s""", (self.token,))
            with patch('services.memory.embedding_worker.schedule', return_value=0):
                for _ in range(3):
                    self.assertTrue(run_once(db, provider))
                self.assertFalse(run_once(db, provider))
            provider.embed.assert_called_once_with('input1', 'm', 3)
            rows = db.execute("""SELECT t.status, isfinite(t.next_attempt) FROM memory_embedding_tasks t
                JOIN memory_engine_jobs USING(job_id) WHERE app_id=%s""",
                (self.token,)).fetchall()
            self.assertCountEqual(rows, [('retired', False), ('retired', False), ('done', True)])
