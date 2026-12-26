"""Read-only Matrix3 progress. No ledger, services, execution or artifact writes.

The parent has three consumed slots. D2 and D3 never share a comparison
cohort. Only sealed, correlated receipts contribute measurements.
"""
import argparse
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
import ordered_report as old
from latency_report import report, valid_chat_start
from matrix_lifecycle import private_file, sha
from matrix_provision import TailProvision, directory, read
from matrix_tail import (PARENT_REG, W82_SHA, parent_binding, review_binding,
                         runtime_binding, seal_at_boundary, block_claim, verify_slot,
                         verify_snapshot, validate_tail)
from matrix_provision import load_tail_completed
from coordinator import GlobalStop, digest
from coordinator import ROUTES, hold, sum_upper
from matrix_tail import TOTAL, TARIFFS
from latency_matrix import decode_action
from live_metrics import finite


def require(ok):
    if not ok:
        raise ValueError('inconsistent progress evidence')


def baseline_from_opening(opening):
    """Recover only the independently pinned historical snapshot projection."""
    require(isinstance(opening, dict) and len(opening) == 6)
    baseline = {k: opening[k] for k in ('counts', 'spent', 'through', 'last')}
    require(digest(baseline) == W82_SHA)
    return baseline


def parent_data(base, opening):
    """Validate the pinned parent and its three exact consumed files."""
    plan, reg, observed, blocks = old.collect(base, PARENT_REG)
    require(blocks['started'] == 1 and blocks['reconciled'] == 0)
    approval = read(base / 'approval-0.json')
    order = [s for b in plan['blocks'] for st in b['stages'] for s in st['slots']]
    evidence = {}
    for slot in order[:3]:
        for suffix in ('.start', '.json', '.accounting.json', '.classification.json'):
            p = base / 'results' / (slot + suffix)
            evidence[p.name] = sha(private_file(p))
    baseline = baseline_from_opening(opening)
    parent, by, order = parent_binding(plan, reg, approval, evidence, baseline)
    require([r['slot'] for r in observed] == order[:3])
    pilot = read(base / 'pilot-base.json')
    tariffs = read(base / 'tariff-evidence.json')
    require(digest(pilot) == reg['baseSha'] and sha(private_file(base / 'tariff-evidence.json')) == reg['evidenceSha'])
    return (parent, plan, by, order, baseline, reg, pilot, tariffs), observed


def collect(base, registration_sha, parent_loader=parent_data):
    base = Path(base).absolute()
    require(base.resolve(strict=True) == base and base.name in ('matrix3', 'matrix3-r1'))
    directory(base)
    manifest = read(base / 'matrix-manifest.json')
    require(digest(manifest) == registration_sha and manifest.get('schema') == 3)
    tail = read(base / 'plan.json')
    require(tail.get('generation') == ('r1' if base.name == 'matrix3-r1' else None))
    if base.name == 'matrix3-r1':
        from matrix_provision import load_failed_tail_parent
        require(tail.get('failedParent') == load_failed_tail_parent(base.parent))
    parent, historic = parent_loader(base.parent / 'matrix2', tail['opening'])
    identity, plan, by, order, baseline, reg, pilot, tariffs = parent
    review = read(base / 'source-review.json')
    candidate = review_binding(review, tail['candidate']['reviewSha'], actual_tree=tail['candidate']['d3Tree'],
                              actual_parity=tail['candidate']['parityTree'], actual_sources=review['sources'])
    provision = TailProvision(parent, candidate, pilot, reg['limits'])
    provision.verify_manifest(tail, manifest)
    validate_tail(tail, identity, candidate, plan, by, order)
    require(read(base / 'pilot-base.json') == pilot)
    require(read(base / 'tariff-evidence.json') == tariffs)
    blocks = tail['blocks']
    all_slots = [s for b in blocks for s in b['slots']]
    require(len(all_slots) == len(set(all_slots)) == 2013 and all_slots == order[3:])
    results = base / 'results'
    runtime_path = base / 'runtime-manifest.json'
    if not runtime_path.exists():
        require(not list(base.glob('block-*')) and not list(base.glob('approval-*.json'))
                and not results.exists() and not results.is_symlink())
        return tail, plan, by, order, historic, [], [], None
    runtime = read(runtime_path)
    runtime_binding(tail, runtime)
    directory(results)
    suffixes = ('.start', '.json', '.accounting.json', '.classification.json', '.receipt.json')
    allowed = {s + ext for s in all_slots for ext in suffixes}
    require(all(p.name in allowed and p.is_file() and not p.is_symlink() for p in results.iterdir()))
    block_files = {f'block-{i}.{suffix}' for i in range(len(blocks))
                   for suffix in ('start', 'done', 'stop.json')}
    require(all(p.name in block_files and p.is_file() and not p.is_symlink() for p in base.glob('block-*')))
    states = semantic_index(base / 'spans.jsonl')
    completed, rows, active = [], [], None
    previous = tail['opening']
    for index, block in enumerate(blocks):
        start, done = base / f'block-{index}.start', base / f'block-{index}.done'
        approval = base / f'approval-{index}.json'
        if active is not None or not start.exists():
            require(not done.exists() and not (base / f'block-{index}.stop.json').exists()
                    and not any((results / (s + ext)).exists() for s in block['slots'] for ext in suffixes))
            if active is not None:
                require(not approval.exists())
            elif approval.exists():
                expected = seal_at_boundary(tail, index, baseline, previous, reg['limits'], pilot,
                                            completed[-1] if completed else None, runtime=runtime)
                require(read(approval) == expected)
            continue
        require(approval.exists())
        seal = read(approval)
        expected = seal_at_boundary(tail, index, baseline, previous, reg['limits'], pilot,
                                    completed[-1] if completed else None, runtime=runtime)
        require(seal == expected and read(start) == block_claim(tail, seal))
        claim = read(start)
        seen_gap = False
        totals = dict.fromkeys(ROUTES, 0)
        prior_accounting = previous
        for slot in block['slots']:
            path = lambda ext: results / (slot + ext)
            if not path('.start').exists():
                require(not any(path(ext).exists() for ext in suffixes[1:]))
                seen_gap = True
                continue
            require(not seen_gap)
            action = by[slot]
            meta = action['metadata']
            started = read(path('.start'))
            verify_slot(tail, seal, digest(seal), claim, by, index,
                        _stage(block, by, slot), meta['version'], slot, action['subject'], started)
            row = dict(meta, outcome='unknown', marks={}, semanticState='unknown',
                       observedStatus='started_without_result')
            if path('.receipt.json').exists():
                env = old.checked_envelope(read(path('.json')), slot, 2)
                raw = json.loads(env['stdout']) if isinstance(env['stdout'], str) else None
                require(raw is None or isinstance(raw, dict))
                trace = (raw or {}).get('trace') or {}
                require(isinstance(trace, dict) and env['semanticState'] == states.get(trace.get('message'), 'unknown'))
                bound = isinstance(raw, dict) and raw.get('binding') == dict(profile=meta['profile'], slot=slot)
                require(raw is None or env['bindingVerified'] == bound)
                decoded = decode_action(action, env['stdout'], env['semanticState'])
                require(not decoded.get('decodeReason') and decoded.get('browserOutcome') in
                        ('ok', 'cancelled', 'timeout', 'lost', 'text'))
                classification = read(path('.classification.json'))
                require(classification == dict(safety='clear', evidence=old.expected_classification(decoded),
                                               browserOutcome=decoded.get('browserOutcome')))
                if decoded.get('browserOutcome') in ('ok', 'cancelled'):
                    require(bound and env['bindingVerified'])
                receipt = read(path('.receipt.json'))
                require(set(receipt) == {'schema','planSha','approvalSha','slot','subject','arm','dispatchDelta','afterAction',
                                         'resultSha','accountingSha','classificationSha'}
                        and receipt['schema'] == 3 and receipt['planSha'] == tail['sha']
                        and receipt['approvalSha'] == digest(seal) and receipt['slot'] == slot
                        and receipt['subject'] == action['subject'] and receipt['arm'] == meta['version']
                        and receipt['resultSha'] == sha(private_file(path('.json')))
                        and receipt['accountingSha'] == sha(private_file(path('.accounting.json')))
                        and receipt['classificationSha'] == sha(private_file(path('.classification.json'))))
                delta, bound_counts = receipt['dispatchDelta'], sum_upper([slot], by, revision=2)
                require(isinstance(delta, dict) and set(delta) == set(ROUTES)
                        and all(type(delta[k]) is int and 0 <= delta[k] <= bound_counts[k] for k in ROUTES)
                        and not any(delta[k] for k in ('G','X','F') if k != meta['profile'])
                        and (meta['profile'] == 'L' or decoded.get('browserOutcome') not in ('ok','cancelled')
                             or delta[meta['profile']] >= 1))
                for k in ROUTES:
                    totals[k] += delta[k]
                post = receipt['afterAction']
                expected = {k: previous['counts'][k] + totals[k] for k in ROUTES}
                require(isinstance(post, dict) and set(post) == {'counts','spent','through','last'}
                        and isinstance(post['counts'], dict)
                        and all(type(n) is int and n >= 0 for n in post['counts'].values())
                        and post['counts'] == {k:n for k,n in expected.items() if n}
                        and all(type(post[k]) is int and post[k] >= 0 for k in ('spent','through','last'))
                        and post['spent'] <= TOTAL and post['last'] >= prior_accounting['last']
                        and post['through'] >= prior_accounting['through'] and post['through'] <= post['last']
                        and post['spent'] <= prior_accounting['spent'] + hold(bound_counts, TARIFFS))
                accounting = read(path('.accounting.json'))
                if accounting != {'status':'unknown'}:
                    require(isinstance(accounting, dict) and set(accounting) == {'counts','spent','through','last'}
                            and isinstance(accounting['counts'], dict) and set(accounting['counts']) <= set(ROUTES)
                            and all(not n or k in accounting['counts'] for k,n in prior_accounting['counts'].items())
                            and all(type(n) is int and prior_accounting['counts'].get(k,0) <= n <= post['counts'].get(k,0)
                                    for k,n in accounting['counts'].items())
                            and all(type(accounting[k]) is int and accounting[k] >= 0 for k in ('spent','through','last'))
                            and accounting['spent'] <= TOTAL
                            and prior_accounting['last'] <= accounting['last'] <= post['last']
                            and prior_accounting['through'] <= accounting['through'] <= post['through']
                            and accounting['through'] <= accounting['last'])
                prior_accounting = post
                row = dict(decoded, observedStatus='classified')
            rows.append(row)
        if done.exists():
            # This validates the complete stop, accounting and receipt chain.
            completed = load_tail_completed(base, tail, provision, runtime, index + 1)
            previous = completed[-1]['snapshot']
        else:
            active = index
    return tail, plan, by, order, historic, rows, completed, active


def semantic_index(path):
    """Ignore only an incomplete final append, never a malformed complete line."""
    if not path.exists():
        return {}
    private_file(path)
    found = {}
    with path.open('rb') as f:
        for line in f:
            if not line.endswith(b'\n'):
                break
            e = json.loads(line)
            require(isinstance(e, dict))
            if e.get('service') == 'courses' and e.get('stage') in old.SEMANTIC:
                alias = e.get('trace')
                require(isinstance(alias, str) and old.ALIAS.fullmatch(alias))
                found.setdefault(alias, set()).add(old.SEMANTIC[e['stage']])
    return {k: next(iter(v)) if len(v) == 1 else 'unknown' for k,v in found.items()}


def _stage(block, by, slot):
    from matrix_tail import stages_for
    return next(i for i, stage in enumerate(stages_for(block, by)) if slot in stage['slots'])


def eligible_c4(r):
    """The same content, cursor, semantic and clock gate as the ordered snapshot."""
    m = r.get('marks', {})
    return (r.get('outcome') == 'ok' and r.get('fullCursor') is True
            and r.get('semanticMatch') is True and r.get('memory') == 'ready'
            and r.get('semanticState') in ('ready', 'empty') and r.get('acoustic') == 'verified'
            and valid_chat_start(r) and all(finite(m.get(k)) for k in ('submit','reply','sound','content','end'))
            and m['submit'] <= m['reply'] <= m['sound'] <= m['content'] < m['end'])


def summarize(data):
    tail, plan, by, order, historic, rows, completed, active = data
    historical_slots = set(order[:3])
    indexed = {r['slot']: r for r in historic + rows}
    require(len(indexed) == len(historic) + len(rows))
    generation = 'matrix3-r1' if tail.get('generation') == 'r1' else 'matrix3'
    pairs, raw = {}, []
    for number, slot in enumerate(order, 1):
        m = by[slot]['metadata']
        pair = pairs.setdefault(m['pair'], len(pairs) + 1)
        r = indexed.get(slot, {})
        origin = 'matrix2' if slot in historical_slots else generation
        version = ('D2' if origin == 'matrix2' else 'D3') if m['version'] == 'D' else 'A'
        raw.append(dict(number=number, pairNumber=pair, source=origin, version=version,
            profile=m['profile'], kind=m['kind'], mode=m['mode'], series=m.get('series'),
            phase=m.get('phase'), action=m.get('action'), start=m.get('start'), lesson=m['lesson'],
            outcome=r.get('outcome', 'not_started'), status=r.get('observedStatus', 'not_started'),
            browserOutcome=r.get('browserOutcome'), semantic=r.get('semanticState', 'unknown'),
            memory=r.get('memory'), acoustic=r.get('acoustic'), fullCursor=r.get('fullCursor'),
            semanticMatch=r.get('semanticMatch'), c4Eligible=m['kind'] in ('role','personal') and eligible_c4(r),
            marks={k:v for k,v in r.get('marks', {}).items() if finite(v)},
            gaps=[v for v in r['gaps'] if finite(v)] if isinstance(r.get('gaps'), list) else None))
    cohorts = {}
    for source, samples in (('matrix2', historic), (generation, rows)):
        result = report(plan['run'], [old.checked_observation(r) for r in samples])
        # pathEvidence.timelines contains private slot IDs. Keep only aggregates.
        cohorts[source] = dict(planned=result['planned'], received=result['received'],
            groups=result['groups'], checks=result['checks'], C6=result['C6'],
            pathGroups=result['pathEvidence']['groups'], crossVoicePairedMs=result['crossVoicePairedMs'],
            acousticUnknownPauses=old.unknown_pauses(samples))
    paired = []
    grouped = {}
    for r in raw:
        grouped.setdefault(r['pairNumber'], {})[r['version']] = r
    keys = (('submit','reply'), ('reply','speak'), ('speak','browserPCM'), ('submit','sound'), ('submit','content'))
    for n, arms in grouped.items():
        a, d = arms.get('A'), arms.get('D3')
        if not a or not d or a['source'] != d['source']:
            continue
        def duration(r, x, y):
            m = r['marks']
            return m[y]-m[x] if finite(m.get(x)) and finite(m.get(y)) and m[y] >= m[x] else None
        diff = {}
        for x,y in keys:
            av,dv = duration(a,x,y),duration(d,x,y)
            diff[x+'To'+y[0].upper()+y[1:]] = round(dv-av,3) if av is not None and dv is not None else None
        paired.append(dict(pairNumber=n, profile=a['profile'], kind=a['kind'],
                           observedBoth=a['status'] == d['status'] == 'classified',
                           c4Eligible=a['c4Eligible'] and d['c4Eligible'],
                           candidateMinusControlDiagnosticMs=diff))
    windows = []
    previous = tail['opening']
    for c in completed:
        snap = c['snapshot']
        verify_snapshot(snap, tail, baseline_from_opening(tail['opening']), previous, tail['blocks'][c['index']]['upper'])
        windows.append(dict(block=c['index'], fromThrough=previous['through'], toThrough=snap['through'],
                            accountedBoundDeltaMicroUsd=snap['spent']-previous['spent']))
        previous = snap
    return dict(schema=3, generation=tail.get('generation'), planned=2016, historicalStarts=3, tailPlanned=2013,
                tailStarted=len(rows), closedBlocks=len(completed), plannedBlocks=len(tail['blocks']),
                activeBlock=active, outsideEvidence=2016-len(historic)-len(rows),
                cohorts=cohorts, raw=raw, pairedD3=paired, closedWindows=windows,
                acceptance='incomplete', limitations=[
                    'Matrix2 D2 and Matrix3 D3 are separate cohorts; no cross-cohort pairing.',
                    'Only receipted results contribute timings. Unknown and unstarted slots remain in the denominator.',
                    'C3 is descriptive. Listener and independent acceptance are not inferred.',
                    'Closed snapshot deltas are shared accounting bounds, not provider charges.',
                    'Source and runtime identities are bound by the seal; this report does not rehash builds.'])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--matrix', type=Path, required=True)
    p.add_argument('--registration-sha', required=True)
    args = p.parse_args()
    try:
        require(isinstance(args.registration_sha, str) and len(args.registration_sha) == 64 and
                all(c in '0123456789abcdef' for c in args.registration_sha))
        print(json.dumps(summarize(collect(args.matrix, args.registration_sha)), sort_keys=True, allow_nan=False))
    except (ValueError, TypeError, KeyError, OSError, StopIteration, OverflowError, GlobalStop):
        print('Invalid or incomplete Matrix3 evidence', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
