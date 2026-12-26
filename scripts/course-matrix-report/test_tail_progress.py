"""Synthetic-only tests. No campaign, ledger, service or network access."""
import json
from uuid import uuid4

import pytest

import tail_progress as m
import matrix_tail as tail
from latency_matrix import actions, decode_action

RUN = '00000000-0000-4000-8000-000000000001'


def write(path, value):
    path.write_text(json.dumps(value, sort_keys=True))
    path.chmod(0o600)


def raw_for(action):
    v = action['metadata']
    raw = dict(version='base' if v['version'] == 'A' else 'candidate', engine=v['engine'],
               mode=v['mode'], kind=v['kind'], run=v['run'], scenario=v['scenario'],
               outcome='lost', binding=dict(profile=v['profile'], slot=v['slot']),
               marks=dict(submit=10, reply=20, speak=30, sound=40), gaps=[251, 300],
               acoustic='unknown', trace=dict(message='a' * 32))
    for k in ('start', 'phase'):
        if v.get(k):
            raw[k] = v[k]
    return raw


@pytest.fixture(scope='module')
def all_actions():
    return list(actions(RUN))


@pytest.fixture
def case(tmp_path, monkeypatch, all_actions):
    base = tmp_path.resolve() / 'matrix3'
    base.mkdir(mode=0o700)
    dest = base / 'results'
    dest.mkdir(mode=0o700)
    by = {a['slot']: a for a in all_actions}
    order = list(by)
    identity = dict(consumed=order[:3])
    candidate = dict(reviewSha='a' * 64, d3Tree='b' * 64, parityTree='c' * 64, sourcesSha='d' * 64)
    plan = dict(run=RUN)
    upper = dict.fromkeys(('G', 'X', 'F', 'tutor', 'grader', 'memory'), 0)
    blocks = [dict(index=0, slots=order[3:4], upper=upper), dict(index=1, slots=order[4:], upper=upper)]
    opening = dict(counts=dict.fromkeys(m.ROUTES, 0), spent=0, through=0, last=0)
    t = dict(sha='e' * 64, id=str(uuid4()), parent=identity, candidate=candidate, blocks=blocks,
             opening=opening, billingRun='unused')
    manifest = dict(schema=3)
    for name, value in (('matrix-manifest.json', manifest), ('plan.json', t), ('source-review.json', {'sources': {}}),
                        ('pilot-base.json', {}), ('tariff-evidence.json', {}), ('runtime-manifest.json', {})):
        write(base / name, value)
    parent = (identity, plan, by, order, {}, {'limits': {}}, {}, {})
    historic = [decode_action(by[s], json.dumps(raw_for(by[s])), 'unknown') for s in order[:3]]
    def loader(*_):
        return parent, historic
    class Provision:
        def __init__(self, *_): pass
        def verify_manifest(self, *_): pass
        def verify(self, *_): pass
    def seal(t, i, *_, **kw):
        result = dict(schema=3, campaign='matrix3', id=t['id'], planSha=t['sha'], block=i,
                      candidate=t['candidate'], parentSha=m.digest(t['parent']),
                      slotsSha=m.digest(t['blocks'][i]['slots']), upper=t['blocks'][i]['upper'])
        if t.get('generation') == 'r1':
            result.update(generation='r1', failedParentSha=m.digest(t['failedParent']))
        return result
    monkeypatch.setattr(m, 'TailProvision', Provision)
    monkeypatch.setattr(m, 'review_binding', lambda *a, **k: candidate)
    monkeypatch.setattr(m, 'validate_tail', lambda *a: None)
    monkeypatch.setattr(m, 'runtime_binding', lambda *a: None)
    monkeypatch.setattr(m, 'seal_at_boundary', seal)
    write(base / 'approval-0.json', seal(t, 0))
    write(base / 'block-0.start', tail.block_claim(t, seal(t, 0)))
    slot = order[3]
    write(dest / (slot + '.start'), dict(planSha=t['sha'], approvalSha=m.digest(seal(t, 0)),
                                        slot=slot, subject=by[slot]['subject']))
    return base, loader, t, by, slot, seal


def add_receipt(case):
    base, _, t, by, slot, seal = case
    dest = base / 'results'
    raw = raw_for(by[slot])
    write(dest / (slot + '.json'), dict(slot=slot, stdout=json.dumps(raw), semanticState='unavailable',
          bindingVerified=True, hindsight=dict(state='unknown', counts={}, classes={}), load=None))
    decoded = decode_action(by[slot], json.dumps(raw), 'unavailable')
    write(dest / (slot + '.classification.json'), dict(safety='clear',
          evidence=m.old.expected_classification(decoded), browserOutcome='lost'))
    write(dest / (slot + '.accounting.json'), {'status':'unknown'})
    write(dest / (slot + '.receipt.json'), dict(schema=3, planSha=t['sha'], approvalSha=m.digest(seal(t, 0)),
          slot=slot, subject=by[slot]['subject'], arm=by[slot]['metadata']['version'],
          dispatchDelta=dict.fromkeys(m.ROUTES, 0), afterAction=dict(counts={}, spent=0, through=0, last=0),
          resultSha=m.sha(dest / (slot + '.json')),
          accountingSha=m.sha(dest / (slot + '.accounting.json')),
          classificationSha=m.sha(dest / (slot + '.classification.json'))))
    with (base / 'spans.jsonl').open('w') as f:
        f.write(json.dumps(dict(service='courses', stage='semantic_unavailable', trace='a'*32)) + '\n')
    (base / 'spans.jsonl').chmod(0o600)


def test_partial_then_receipted_preserves_denominator_and_redaction(case):
    base, loader, _, _, slot, _ = case
    d = m.collect(base, m.digest(dict(schema=3)), parent_loader=loader)
    assert d[5][0]['observedStatus'] == 'started_without_result'
    add_receipt(case)
    d = m.collect(base, m.digest(dict(schema=3)), parent_loader=loader)
    assert d[5][0]['semanticState'] == 'unavailable' and d[5][0]['outcome'] == 'unknown'
    result = m.summarize(d)
    assert result['planned'] == len(result['raw']) == 2016
    assert result['tailStarted'] == 1 and result['activeBlock'] == 0
    assert result['acceptance'] == 'incomplete'
    assert result['raw'][3]['gaps'] == [251, 300]
    text = json.dumps(result)
    assert slot not in text and 'a' * 32 not in text and by_run(d) not in text
    assert all(r['source'] == 'matrix2' for r in result['raw'][:3])


def by_run(data):
    return data[1]['run']


def test_rejects_tamper_and_orphan(case):
    base, loader, _, _, slot, _ = case
    add_receipt(case)
    p = base / 'results' / (slot + '.classification.json')
    write(p, dict(safety='clear', evidence='feedback_measured', browserOutcome='lost'))
    with pytest.raises(ValueError):
        m.collect(base, m.digest(dict(schema=3)), parent_loader=loader)
    p.unlink()
    with pytest.raises((ValueError, OSError)):
        m.collect(base, m.digest(dict(schema=3)), parent_loader=loader)


@pytest.mark.parametrize('change', ['missing', 'extra', 'bool', 'counts', 'through', 'spent', 'pre', 'hash'])
def test_active_receipt_requires_valid_post_drain_accounting(case, change):
    base, loader, _, _, slot, _ = case
    add_receipt(case)
    dest = base / 'results'
    rp = dest / (slot + '.receipt.json')
    ap = dest / (slot + '.accounting.json')
    receipt = json.loads(rp.read_text())
    if change == 'missing':
        del receipt['afterAction']
    elif change == 'extra':
        receipt['extra'] = 1
    elif change == 'bool':
        receipt['afterAction']['spent'] = False
    elif change == 'counts':
        receipt['afterAction']['counts'] = {'memory': 1}
    elif change == 'through':
        receipt['afterAction']['through'] = 1
    elif change == 'spent':
        receipt['afterAction']['spent'] = m.TOTAL + 1
    elif change == 'pre':
        write(ap, dict(counts={'memory': 1}, spent=0, through=0, last=0))
        receipt['accountingSha'] = m.sha(ap)
    else:
        receipt['accountingSha'] = '0' * 64
    write(rp, receipt)
    with pytest.raises(ValueError):
        m.collect(base, m.digest(dict(schema=3)), parent_loader=loader)


def test_rejects_wrong_registration_and_future_start(case):
    base, loader, _, by, _, _ = case
    with pytest.raises(ValueError):
        m.collect(base, '0' * 64, parent_loader=loader)
    slot = list(by)[4]
    write(base / 'results' / (slot + '.start'), {})
    with pytest.raises(ValueError):
        m.collect(base, m.digest(dict(schema=3)), parent_loader=loader)


def test_baseline_projection_must_match_pin(monkeypatch):
    full = dict(counts={'G': 1}, routeSpent={'G': 2}, spent=2, through=3, last=3, run='private')
    pin = {k: full[k] for k in ('counts', 'spent', 'through', 'last')}
    monkeypatch.setattr(m, 'W82_SHA', m.digest(pin))
    assert m.baseline_from_opening(full) == pin
    with pytest.raises(ValueError):
        m.baseline_from_opening(dict(full, spent=3))


def test_generation_is_bound_to_directory_and_failed_parent(case, monkeypatch):
    import matrix_provision
    base, loader, t, by, slot, seal = case
    t.update(generation='r1', failedParent={'synthetic': True})
    write(base / 'plan.json', t)
    with pytest.raises(ValueError):
        m.collect(base, m.digest(dict(schema=3)), parent_loader=loader)
    new = base.with_name('matrix3-r1')
    base.rename(new)
    monkeypatch.setattr(matrix_provision, 'load_failed_tail_parent', lambda _: t['failedParent'], raising=False)
    write(new / 'approval-0.json', seal(t, 0))
    write(new / 'block-0.start', tail.block_claim(t, seal(t, 0)))
    write(new / 'results' / (slot + '.start'), dict(planSha=t['sha'], approvalSha=m.digest(seal(t, 0)),
                                                    slot=slot, subject=by[slot]['subject']))
    result = m.summarize(m.collect(new, m.digest(dict(schema=3)), parent_loader=loader))
    assert result['generation'] == 'r1' and result['raw'][3]['source'] == 'matrix3-r1'
    monkeypatch.setattr(matrix_provision, 'load_failed_tail_parent', lambda _: {'synthetic': False})
    with pytest.raises(ValueError):
        m.collect(new, m.digest(dict(schema=3)), parent_loader=loader)
