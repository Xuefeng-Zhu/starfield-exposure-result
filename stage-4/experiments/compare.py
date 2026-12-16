"""Compare two local Stage 4 services on identical fresh simulator quarters."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import mean
import sys
import time


def _arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kit', required=True, type=Path)
    parser.add_argument('--reference-url', required=True)
    parser.add_argument('--alternative-url', required=True)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--out', required=True, type=Path, help='New evidence directory')
    parser.add_argument('--trial', action='append', required=True, metavar='WORKLOAD:PROFILE:SEED',
                        help='Supply standard or maximum, a simulator profile, and an integer seed')
    args = parser.parse_args()
    trials = []
    for trial in args.trial:
        parts = trial.split(':')
        if len(parts) != 3 or parts[0] not in ('standard', 'maximum') or not parts[2].isdecimal():
            parser.error(f'invalid trial {trial!r}')
        workload, profile, seed = parts
        trials.append((workload, profile, int(seed)))
    if len({seed for _, _, seed in trials}) != len(trials):
        parser.error('use a unique seed for every trial in the comparison')
    args.trials = trials
    return args


def _play(world, quarter, url):
    import httpx

    class MeasuredHttp(world.Http):
        def __init__(self, endpoint):
            super().__init__(endpoint)
            self.timing = defaultdict(lambda: {'count': 0, 'worst_seconds': 0})
            self.misses = []

        def _measure(self, method, path, limit, **kwargs):
            started = time.perf_counter()
            timed_out = False
            try:
                response = self.client.request(method, path, timeout=limit, **kwargs)
            except httpx.TimeoutException:
                timed_out = True
            finally:
                duration = time.perf_counter() - started
                self.calls += 1
                self.slowest = max(self.slowest, duration)
                timing = self.timing[f'{method} {path}']
                timing['count'] += 1
                timing['worst_seconds'] = max(timing['worst_seconds'], duration)
                if timed_out or duration > limit:
                    self.misses.append({'method': method, 'path': path, 'seconds': duration,
                                        'limit_seconds': limit, 'timed_out': timed_out})
            if timed_out or duration > limit:
                raise world.WorldError(f'{method} {path} exceeded its {limit:g}s deadline')
            return response

        def _timed(self, method, path, **kwargs):
            limit = 10 if method == 'POST' and path in ('/_test/reset', '/_test/import') else 1
            return self._measure(method, path, limit, **kwargs)

        def reset(self, body):
            response = self._timed('POST', '/_test/reset', json=body)
            if response.status_code != 204:
                raise world.WorldError(f'reset returned {response.status_code}')

    service = MeasuredHttp(url)
    played = None
    audit_passed = False
    error = None
    try:
        played = world.World(quarter, service, 4)
        played.play()
        world.audit(played)
        audit_passed = True
    except Exception as exc:
        error = f'{type(exc).__name__}: {exc}'
    finally:
        service.close()

    return {'valid': audit_passed and not service.misses, 'audit_passed': audit_passed,
            'days': played.result.days if played else 0,
            'loss': played.result.loss if played else None,
            'error': error, 'calls': service.calls, 'worst_seconds': service.slowest,
            'deadline_misses': service.misses, 'timing_by_path': dict(service.timing)}


def main():
    args = _arguments()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(args.kit / 'challenges' / 'exposure' / 'test'))
    import held
    import world_4 as world

    bad_profiles = {profile for _, profile, _ in args.trials} - set(world.PROFILES)
    if bad_profiles:
        raise SystemExit(f'Unknown simulator profiles: {sorted(bad_profiles)}')

    args.out.mkdir(parents=True)
    urls = {'reference': args.reference_url, 'alternative': args.alternative_url}
    pairs = []
    with ((args.out / 'pairs.jsonl').open('x') as raw,
          (args.out / 'outcomes.jsonl').open('x') as completed):
        for index, (workload, profile, seed) in enumerate(args.trials):
            sizing = world.largest(profile) if workload == 'maximum' else {}
            order = ('reference', 'alternative') if index % 2 == 0 else ('alternative', 'reference')
            pair = {'workload': workload, 'profile': profile, 'seed': seed,
                    'order': order, 'outcomes': {}}
            for mode in order:
                quarter = world.make_quarter(seed, profile=profile, **sizing)
                outcome = _play(world, quarter, urls[mode])
                pair['outcomes'][mode] = outcome
                record = {'workload': workload, 'profile': profile, 'seed': seed,
                          'mode': mode, 'outcome': outcome}
                completed.write(f'{json.dumps(record)}\n')
                completed.flush()
            baseline, alternative = (pair['outcomes'][mode] for mode in urls)
            pair['loss_delta'] = alternative['loss'] - baseline['loss'] if (
                baseline['valid'] and alternative['valid']) else None
            pair['alternative_score'] = held.quarter_score(alternative['loss'], baseline['loss']) if (
                pair['loss_delta'] is not None) else None
            raw.write(f'{json.dumps(pair)}\n')
            raw.flush()
            pairs.append(pair)
            print(f'{workload}:{profile}:{seed}, loss difference {pair["loss_delta"]}', flush=True)

    deltas = [pair['loss_delta'] for pair in pairs if pair['loss_delta'] is not None]
    summary = {'revision': args.revision, 'command': [sys.executable, *sys.argv], 'pairs': len(pairs),
               'workloads': sorted({pair['workload'] for pair in pairs}),
               'profiles': sorted({pair['profile'] for pair in pairs}), 'valid_pairs': len(deltas),
               'invalid_pairs': len(pairs) - len(deltas), 'policy_metrics': {}}
    for mode in urls:
        outcomes = [pair['outcomes'][mode] for pair in pairs]
        summary['policy_metrics'][mode] = {
            'invalid_quarters': sum(not row['valid'] for row in outcomes),
            'worst_seconds': max(row['worst_seconds'] for row in outcomes),
            'deadline_misses': sum(len(row['deadline_misses']) for row in outcomes),
            'requests': sum(row['calls'] for row in outcomes),
            'mean_paired_loss': mean([pair['outcomes'][mode]['loss'] for pair in pairs
                                     if pair['loss_delta'] is not None]) if deltas else None,
        }
    summary['mean_loss_delta'] = mean(deltas) if deltas else None
    summary['alternative_improved'] = len(deltas) == len(pairs) and summary['mean_loss_delta'] < 0
    (args.out / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    return 0 if summary['alternative_improved'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
