"""Random search for counterexamples to both claims of models/velocity.yml.

Money is constant in every case (g_M = 0). Each case draws every setting below at random, gives person 1
a push of extra spending, runs T years, and tests both claims on the same run.

  Claim A  inflation goes on: over the second half of the run it never falls below 0.1% a year, ends at 90% or
           more of its value at T/2, and output stays within 2% of normal in the last quarter.
  Claim B  inflation ends in a one-time change: over the last quarter inflation stays within 0.1% a year of
           zero, and the price level moves by less than 1%.
  B weak   inflation ends: over the last quarter it stays below 0.1% a year. Prices may fall afterwards.

A run that fits neither is called fading (inflation above 0 but still falling), falling prices, or swings.

Without arguments a menu opens. Without the menu:
  velocity_search.py --task search [--cases 600] [--years 60] [--seed 1] [--versions 0 1 2]
  velocity_search.py --task habit           version 1: how fast must people get used to thin balances for claim A to hold
  velocity_search.py --task settle          does it end in a run four times as long, and does the condition for calm hold
  velocity_search.py --task robust          run length, and the delays that are there for technical reasons
"""
import argparse
import math
import multiprocessing as mp
import os
import random
import sys
import time

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'mky'))
import mky  # noqa: E402

SPEC = yaml.safe_load(open(os.path.join(HERE, '..', 'models', 'velocity.yml')))
CHANGED = {name for case in SPEC['scenarios'].values() for name in case} - {'from', 'until', 'description'}
VERSIONS = {0: 'no response', 1: 'gradual response', 2: 'hard minimum'}

RANGES = {
    'push': (0.05, 0.3), 'T_push': (0.5, 1.5), 'slope': (0.1, 1.5), 'tau_e': (1, 6), 'tau_E': (0.05, 0.75),
    'tau_M': (0.5, 10), 'm_min': (0.05, 0.4), 'down': (0, 1),
}
# These are off, or complete, in half of the cases, because that is a case of its own and not one point in a range.
SPECIAL = {'adapt': (0, (0, 2)), 'flight': (0, (0, 5)), 'pass': (1, (0.5, 1))}


def settings(case):
    """A scenario parameter is set through its baseline, whose name ends in _base."""
    return {(k + '_base' if k in CHANGED else k): v for k, v in case.items()}


def draw(rng, version, fixed=None):
    case = {name: rng.uniform(*ends) for name, ends in RANGES.items()}
    for name, (usual, ends) in SPECIAL.items():
        off = rng.random() < 0.5
        for key in (('pass_E', 'pass_P') if name == 'pass' else (name,)):
            case[key] = usual if off else rng.uniform(*ends)
    case['version'] = version
    case.update(fixed or {})
    return case


def reversals(path, least=0.05):
    """How often a path turns round, not counting moves smaller than least (points of inflation)."""
    count, way, peak = 0, 0, path[0]
    for x in path:
        if way * (x - peak) > 0 or (way == 0 and abs(x - peak) > least):
            way, peak = way or (1 if x > peak else -1), x
        elif way and abs(x - peak) > least:
            count, way, peak = count + 1, -way, x
    return count


def one(job):
    case, years = job
    try:
        run = mky.run(SPEC, settings(case), until=years, every=years / 240)
    except mky.MkyError as problem:
        return {**case, 'error': str(problem)}
    infl, price, output = run['inflation'], run['P_level'], run['Output']
    half, last = infl[120:], infl[180:]
    out = {**case, 'i_end': infl[-1], 'i_max': max(infl), 'P_end': price[-1], 'Q_end': output[-1], 'Q_min': min(output),
           'v_end': run['velocity'][-1], 'd_min': min(run['Dep_1'] + run['Dep_2'])}
    out['A'] = min(half) > 0.1 and infl[-1] >= 0.9 * infl[120] and max(abs(q - 100) for q in output[180:]) < 2
    out['B'] = max(abs(i) for i in last) < 0.1 and max(abs(p / price[180] - 1) for p in price[180:]) < 0.01
    out['ended'] = max(last) < 0.1
    out['kind'] = ('goes on' if out['A'] else 'stops' if out['B'] else 'swings' if reversals(half) > 1
                   else 'falling prices' if infl[-1] < 0 else 'fading')
    return out


def run_all(jobs, label):
    rows, start, last = [], time.time(), time.time()
    with mp.Pool() as pool:
        for row in pool.imap(one, jobs, chunksize=1):
            rows.append(row)
            if time.time() - last > 4:
                last = time.time()
                print(f'  {label}: {len(rows)}/{len(jobs)} after {last - start:.0f}s', flush=True)
    return rows


def quartiles(rows, name):
    v = sorted(r[name] for r in rows)
    return '/'.join(f'{v[int(q * (len(v) - 1))]:.2f}' for q in (0, 0.25, 0.5, 0.75, 1))


KINDS = ['goes on', 'stops', 'fading', 'falling prices', 'swings']


def groups(rows):
    """Count what happened by the three yes-or-no features."""
    print('    full pass-through | gets used | flight |  cases ' + ''.join(f'{k:>16}' for k in KINDS))
    for full in (True, False):
        for used in (False, True):
            for fly in (False, True):
                g = [r for r in rows if (r['pass_E'] == 1) == full and (r['adapt'] > 0) == used and (r['flight'] > 0) == fly]
                if g:
                    print(f'    {str(full):>17} | {str(used):>9} | {str(fly):>6} | {len(g):6} '
                          + ''.join(f'{sum(r["kind"] == k for r in g):16}' for k in KINDS))


def rules(rows):
    """Version 1, full pass-through: two conditions worked out from the equations near rest, set against the runs."""
    full = [r for r in rows if r['pass_E'] == 1]
    for r in full:
        r['pull'] = 0.5 / (r['tau_M'] * r['tau_E'])          # how fast thin balances slow spending, per year
        r['calm'] = r['flight'] < r['tau_e'] and r['pull'] + r['slope'] > 1 / (r['tau_e'] - r['flight'])
        r['outlast'] = r['adapt'] > r['pull'] / (r['push'] * r['T_push'] / 2)
    print('  Never gets used to it. Calm: pull + slope > 1 / (tau_e - flight), with pull = 0.5 / (tau_M * tau_E)')
    for calm in (True, False):
        g = [r for r in full if r['adapt'] == 0 and r['calm'] == calm]
        print(f'    calm {calm}: {len(g)} cases, ' + ', '.join(f'{k} {sum(r["kind"] == k for r in g)}' for k in KINDS))
    print('  Gets used to it, no flight. Outlasts: adapt > pull / (push * T_push / 2)')
    for outlast in (True, False):
        g = [r for r in full if r['adapt'] > 0 and r['flight'] == 0 and r['outlast'] == outlast]
        print(f'    outlasts {outlast}: {len(g)} cases, ' + ', '.join(f'{k} {sum(r["kind"] == k for r in g)}' for k in KINDS))


def compare_features(broken, kept):
    print('      setting    broken: min/q1/median/q3/max      kept: min/q1/median/q3/max')
    for name in [*RANGES, 'adapt', 'flight', 'pass_E', 'pass_P', 'i_end', 'P_end', 'Q_end', 'v_end']:
        print(f'      {name:8} {quartiles(broken, name):>34} {quartiles(kept, name):>34}')


def search(cases, years, seed, versions):
    print('Ranges:', RANGES)
    print('Off or complete in half of the cases, otherwise drawn:', SPECIAL)
    for version in versions:
        rng = random.Random(seed * 1000 + version)
        rows = run_all([(draw(rng, version), years) for _ in range(cases)], VERSIONS[version])
        failed = [r for r in rows if 'error' in r]
        rows = [r for r in rows if 'error' not in r]
        overdrawn = sum(r['d_min'] < 0 for r in rows)
        print(f'\n== version {version}, {VERSIONS[version]}: {len(rows)} cases over {years} years, '
              f'{len(failed)} without a solution, {overdrawn} with a balance below 0')
        for r in failed[:3]:
            print('   ', r['error'])
        groups(rows)
        if version == 1:
            rules(rows)
        for claim in 'AB':
            broken, kept = [r for r in rows if not r[claim]], [r for r in rows if r[claim]]
            print(f'  Claim {claim}: broken in {len(broken)} of {len(rows)}')
            if broken and kept:
                compare_features(broken, kept)
        print(f'  B weak: broken in {sum(not r["ended"] for r in rows)} of {len(rows)}')
        neither = [r for r in rows if not r['B'] and (version == 2 or not r['A'])]
        if neither:
            again = run_all([({k: r[k] for k in r if k in SPEC['parameters']}, 3 * years) for r in neither], 'longer')
            good = [r for r in again if 'error' not in r]
            print(f'  The {len(neither)} cases that break B{'' if version == 2 else ' without showing A'}, run for {3 * years:g} years: '
                  + ', '.join(f'{k} {sum(r["kind"] == k for r in good)}' for k in KINDS) + f', no solution {len(again) - len(good)}')


def habit(cases, years, seed):
    """Version 1 with full pass-through and no flight from money: how fast must people get used to thin balances for A?"""
    rng = random.Random(seed)
    jobs = [(draw(rng, 1, {'pass_E': 1, 'pass_P': 1, 'flight': 0, 'adapt': rng.uniform(0, 12)}), years) for _ in range(cases)]
    rows = [r for r in run_all(jobs, 'getting used to it') if 'error' not in r]
    print(f'\n== version 1, full pass-through, no flight, adapt from 0 to 12 a year: {len(rows)} of {cases} cases solved')
    rules(rows)
    for lo, hi in ((0, 1), (1, 3), (3, 6), (6, 12)):
        g = [r for r in rows if lo <= r['adapt'] < hi]
        print(f'    adapt {lo} to {hi}: {len(g)} cases, ' + ', '.join(f'{k} {sum(r["kind"] == k for r in g)}' for k in KINDS))
    print(f'  Claim A: broken in {sum(not r["A"] for r in rows)}. Claim B: broken in {sum(not r["B"] for r in rows)}')


def settle(cases, years, seed):
    """Full pass-through, nobody gets used to thin balances: does inflation end if the run is four times as long?"""
    rng = random.Random(seed + 6)
    full = {'pass_E': 1, 'pass_P': 1, 'adapt': 0}
    groups_of = {
        'gradual, no flight': [draw(rng, 1, {**full, 'flight': 0}) for _ in range(cases)],
        'gradual, flight': [draw(rng, 1, {**full, 'flight': rng.uniform(0, 5)}) for _ in range(cases)],
        'gradual, no flight, prices never fall': [draw(rng, 1, {**full, 'flight': 0, 'down': 0}) for _ in range(cases)],
        'hard minimum, prices never fall': [draw(rng, 2, {**full, 'flight': 0, 'down': 0}) for _ in range(cases)],
    }
    for name, group in groups_of.items():
        for length in (years, 4 * years):
            rows = run_all([(c, length) for c in group], name)
            solved = [r for r in rows if 'error' not in r]
            print(f'\n== {name}, {length:g} years: {len(rows)} cases, {len(rows) - len(solved)} without a solution')
            if solved[0]['version'] == 1:
                rules(solved)
            else:
                print('    ' + ', '.join(f'{k} {sum(r["kind"] == k for r in solved)}' for k in KINDS))


def robust():
    print('Run length and delays. The push is 0.2 for one year; everything else as in velocity.yml.')
    print(f'{"version":>18} {"changed":>14} {"years":>6} {"inflation":>10} {"peak":>7} {"prices":>10} {"output":>7} {"velocity":>9}')
    for version, label in VERSIONS.items():
        cases = [({}, 60), ({}, 120), ({}, 240)]
        cases += [({name: SPEC['parameters'][name]['default'] * f}, 60) for name in ('tau_E', 'tau_e', 'tau_M') for f in (0.5, 2)]
        for change, years in cases:
            r = one(({'version': version, 'push': 0.2, **change}, years))
            text = ', '.join(f'{k}={v:g}' for k, v in change.items()) or '-'
            print(f'{label:>18} {text:>14} {years:6} {r["i_end"]:10.3f} {r["i_max"]:7.2f} {r["P_end"]:10.1f} {r["Q_end"]:7.2f} {r["v_end"]:9.2f}')


def menu():
    args = argparse.Namespace(task='', cases=600, years=60.0, seed=1, versions=[0, 1, 2])
    while True:
        print(f'\n1 Search all versions\n2 Search one version\n3 Getting used to thin balances'
              f'\n4 Longer runs\n5 Run length and delays\n6 Settings (cases {args.cases}, years {args.years:g}, seed {args.seed})\n0 Quit')
        pick = input('> ').strip()
        if pick == '0':
            return
        if pick == '1':
            search(args.cases, args.years, args.seed, args.versions)
        elif pick == '2':
            search(args.cases, args.years, args.seed, [int(input('Version, 0, 1 or 2: '))])
        elif pick == '3':
            habit(args.cases, args.years, args.seed)
        elif pick == '4':
            settle(args.cases, args.years, args.seed)
        elif pick == '5':
            robust()
        elif pick == '6':
            args.cases = int(input('Cases per version: '))
            args.years = float(input('Years: '))
            args.seed = int(input('Seed: '))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--task', choices=['search', 'habit', 'settle', 'robust'])
    p.add_argument('--cases', type=int, default=600)
    p.add_argument('--years', type=float, default=60)
    p.add_argument('--seed', type=int, default=1)
    p.add_argument('--versions', type=int, nargs='+', default=[0, 1, 2], choices=[0, 1, 2])
    a = p.parse_args()
    if a.task == 'search':
        search(a.cases, a.years, a.seed, a.versions)
    elif a.task == 'habit':
        habit(a.cases, a.years, a.seed)
    elif a.task == 'settle':
        settle(a.cases, a.years, a.seed)
    elif a.task == 'robust':
        robust()
    else:
        menu()
