import json
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest

import matrix_runner as runner
from latency_matrix import actions


@pytest.fixture
def tail(tmp_path, monkeypatch):
    ll = tmp_path.resolve()
    directory = ll / 'matrix3-r1'
    directory.mkdir(mode=0o700)
    (directory / 'results').mkdir(mode=0o700)
    action = next(actions(str(uuid4())))
    plan, approval = 'a' * 64, 'b' * 64
    marker = directory / 'block-0.start'
    marker.write_text(json.dumps({'planSha': plan}))
    marker.chmod(0o600)
    monkeypatch.setattr(runner, 'LL', ll)
    monkeypatch.setattr('latency_matrix_guard.tail_stage_scope', lambda *a, **kw: [action])
    calls = []
    def slot_scope(path, slot, subject, arm, origin, dsn, *, claim):
        calls.append((path, slot, subject, arm, origin, dsn, claim))
        return action
    monkeypatch.setattr('latency_matrix_guard.tail_slot_scope', slot_scope)
    monkeypatch.setattr('matrix_correlation.observation_offset', lambda *_: 0)
    monkeypatch.setattr(runner, 'ledger', lambda *_: {'spent': 0})
    monkeypatch.setattr(runner.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=1))
    env = dict(COURSES_DIALOGUE_CAMPAIGN='matrix3', COURSES_MATRIX3_APPROVED='1',
               COURSES_MATRIX3_GENERATION='r1',
               COURSES_MATRIX_BLOCK='0', COURSES_MATRIX_STAGE='0',
               COURSES_MATRIX_APPROVAL_SHA=approval, COURSES_DSN='synthetic-dsn',
               COURSES_TURN_DISPATCH_REUSE='0')
    return directory, action, env, plan, approval, calls


def run_tail(tail, **overrides):
    directory, action, env, plan, approval, _ = tail
    kwargs = dict(preflight=lambda *_: None, setup=lambda *_: None,
                  plan_sha=plan, approval_sha=approval)
    kwargs.update(overrides)
    return runner.execute_tail_action(directory, action, env, **kwargs)


def test_tail_private_records_and_origin_under_022(tail):
    directory, action, _, _, _, calls = tail
    old = os.umask(0o022)
    try:
        assert run_tail(tail) is None
    finally:
        os.umask(old)
    slot = action['slot']
    for suffix in ('.start', '.json', '.accounting.json'):
        path = directory / 'results' / (slot + suffix)
        assert path.stat().st_mode & 0o777 == 0o600
    assert calls[0][4] == 'http://127.0.0.1:' + ('19750' if action['metadata']['version'] == 'A' else '19950')
    assert calls[0][5:] == ('synthetic-dsn', (0, 0, 'b' * 64))
    with pytest.raises(ValueError, match='already exists'):
        run_tail(tail)
    assert len(calls) == 1


def test_tail_rejects_unsafe_or_mismatched_inputs_before_start(tail, monkeypatch):
    directory, action, env, _, _, calls = tail
    results = directory / 'results'
    for key, value in (('COURSES_MATRIX_APPROVED', '0'), ('COURSES_MATRIX3_APPROVED', '0'),
                       ('COURSES_MATRIX3_GENERATION', 'r2'),
                       ('COURSES_MATRIX_APPROVAL_SHA', 'c' * 64), ('COURSES_DSN', '')):
        before = env.get(key)
        env[key] = value
        with pytest.raises(ValueError):
            run_tail(tail)
        if before is None:
            del env[key]
        else:
            env[key] = before
    with pytest.raises(ValueError, match='plan mismatch'):
        run_tail(tail, plan_sha='c' * 64)
    monkeypatch.setattr('latency_matrix_guard.tail_stage_scope', lambda *a, **kw: [])
    with pytest.raises(ValueError, match='Unregistered'):
        run_tail(tail)
    monkeypatch.setattr('latency_matrix_guard.tail_stage_scope', lambda *a, **kw: [action])
    results.chmod(0o755)
    with pytest.raises(ValueError, match='Unsafe'):
        run_tail(tail)
    assert not list(results.iterdir()) and not calls


def test_tail_does_not_overwrite_existing_results(tail):
    directory, action, _, _, _, _ = tail
    result = directory / 'results' / (action['slot'] + '.json')
    result.write_text('existing')
    with pytest.raises(ValueError, match='already exists'):
        run_tail(tail)
    assert result.read_text() == 'existing'


def test_reuse_propagation_is_candidate_only():
    rows = list(actions(str(uuid4())))
    for arm, flag in (('A', '0'), ('D', '1')):
        action = next(a for a in rows if a['metadata']['version'] == arm)
        env = dict(COURSES_DIALOGUE_CAMPAIGN='matrix3', COURSES_MATRIX3_APPROVED='1',
                   COURSES_MATRIX3_GENERATION='r1',
                   COURSES_TURN_DISPATCH_REUSE=flag)
        assert runner.action_environment(action, env)['COURSES_TURN_DISPATCH_REUSE'] == flag
        with pytest.raises(ValueError, match='reuse scope'):
            runner.action_environment(action, dict(env, COURSES_TURN_DISPATCH_REUSE=str(1-int(flag))))
        with pytest.raises(ValueError, match='requires Matrix3'):
            runner.action_environment(action, dict(COURSES_TURN_DISPATCH_REUSE='1'))


def test_generation_cannot_reopen_historical_directory(tail):
    directory, action, env, plan, approval, _ = tail
    env.pop('COURSES_MATRIX3_GENERATION')
    with pytest.raises(ValueError, match='generation'):
        run_tail(tail)
    env['COURSES_MATRIX3_GENERATION'] = 'r1'
    historical = directory.with_name('matrix3')
    historical.mkdir(mode=0o700)
    with pytest.raises(ValueError, match='Unsafe'):
        runner.execute_tail_action(historical, action, env, preflight=lambda *_: None,
            setup=lambda *_: None, plan_sha=plan, approval_sha=approval)
