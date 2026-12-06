"""Helpers for tests that deliberately synthesize completed retain jobs."""
from services.memory.engine_queue import source_state


def pin_retain(connection, job):
    with connection.transaction():
        state, _, epoch, authority = source_state(connection, job, with_authority=True)
        if state != 'eligible':
            raise AssertionError('fixture source is not eligible')
        connection.execute('''UPDATE memory_engine_jobs SET policy_epoch=%s,
          scope_grant_generation=%s,speaker_grant_generation=%s WHERE job_id=%s''',
          (epoch,*authority,job))


def pin_published(connection, *, rebuilt=False):
    jobs = connection.execute('''SELECT job_id FROM memory_engine_jobs WHERE status='published'
      AND (%s OR scope_grant_generation IS NULL OR speaker_grant_generation IS NULL)''',(rebuilt,)).fetchall()
    for (job,) in jobs:
        with connection.transaction():
            state, _, epoch, authority = source_state(connection, job, with_authority=True)
            if state == 'eligible':
                connection.execute('''UPDATE memory_engine_jobs SET policy_epoch=%s,
                  scope_grant_generation=%s,speaker_grant_generation=%s WHERE job_id=%s''',
                  (epoch,*authority,job))
