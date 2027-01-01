# /// script
# dependencies = ["numpy", "scipy", "pyyaml", "matplotlib"]
# ///
"""
Weighs the feedback loops of a model and compares the measures. Run without arguments for a menu.

    loops.py weigh                      every measure for the three demos, and what pairs of loops do together
    loops.py plot                       a picture for each: with and without each loop, their shares, and what they do to growth
    loops.py robust --cases 50          how often the ranking stays the same when every setting moves by up to a quarter
    loops.py doubt                      how much the answers depend on the link cut, the result chosen, the length of the run
                                        and the value a cut link is held at, and whether a stronger loop does what is predicted

Each takes --models: names from models/ or paths of model.yml files. Pictures go to out/loops.
"""
import argparse
import math
import random
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import yaml

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'mky'))
import mky

DEMOS, OUT = ('doom_loop', 'debt_boom', 'housing'), HERE / 'out' / 'loops'
COLOURS = ('#c0392b', '#1f5fa8', '#2e8b57', '#b8860b', '#7d3c98', '#d35400', '#16a085', '#7f8c8d')


def load(name):
    kept = (HERE.parent / d / f'{name}.yml' for d in ('models', 'models/unit'))
    return yaml.safe_load(next((p for p in kept if p.exists()), Path(name)).read_text(encoding='utf-8'))


def table(head, rows):
    widths = [max(len(str(r[i])) for r in [head, *rows]) for i in range(len(head))]
    for r in [head, ['-' * w for w in widths], *rows]:
        print('  '.join(str(c).ljust(w) for c, w in zip(r, widths)).rstrip())


def mean(x):
    x = np.array(x, float)
    return float(x[np.isfinite(x)].mean()) if np.isfinite(x).any() else math.nan


def size(v):
    return 'runs away' if v == math.inf else f'{v:.4g}'


def percent(v):
    return 'runs away' if v < -20 else f'{v:.0%}'


def share(without, full):
    return percent(1 - without / full)


# ── The measures side by side ───────────────────────────────────────────────

def weigh(models=DEMOS):
    for name in models:
        o = mky.weigh(load(name))
        print(f"\n{name}: {o['result']} is {o['value']:.4g}. {len(o['every'])} loops in all. "
              + (f"Swings of {o['period']:.1f} years that grow by {o['growth']:.2%} a year" if o['swings'] else f"No swings; a change grows by {o['growth']:.2%} a year")
              + (f". On trend: {', '.join(f'{n} {v:.1%}' for n, v in o['trend'].items() if n in o['run'] and n in mky.Model(load(name)).states)}" if o['trend'] else '') + '\n')
        lead = Counter()
        for a, b, k in o['lead']:
            lead[k] += b - a
        whole = o['t'][-1] - o['t'][0]
        table(['loop', 'link cut', 'loops cut with it', 'without it', 'takes', '10% stronger: result', 'mean share', 'alone', 'leads', 'growth', 'length of a swing'],
              [[f"{k + 1} {x['title']}", ' -> '.join(x['link']), len(x['also']), size(x['without']), percent(x['takes']), f"{x['nudge']:+.1%}", f"{mean(x['share']):.0%}", f"{mean(x['own_share']):.0%}",
                f'{lead[k] / whole:.0%}', f"{100 * x['faster']:+.2f} points", '-' if x['longer'] is None else f"{x['longer']:+.2f} years"] for k, x in enumerate(o['loops'])])
        for k, x in enumerate(o['loops']):
            print(f"  {k + 1} also cuts: {'; '.join(' '.join(y) for y in x['also']) or 'nothing'}")
        named = {i for x in o['loops'] for i, y in enumerate(o['every']) if y == x['loop'] or y in x['also']}
        others = sorted((-mean(o['shares'][i]), ' '.join(y)) for i, y in enumerate(o['every']) if i not in named)
        print('  shares of loops that are not drawn: ' + ', '.join(f'{y} {-v:.0%}' for v, y in others[:3]))
        print('  leads: ' + ', '.join(f'{k + 1} from {a:.1f} to {b:.1f}' for a, b, k in o['lead']) + '\n')
        table(['pair', 'neither', 'only the first', 'only the second', 'both', 'beyond the two alone'],
              [[f"{p['loops'][0] + 1} and {p['loops'][1] + 1}", *(size(p[k]) for k in ('neither', 'first', 'second', 'both')),
                f"{p['extra']:+.4g}" if math.isfinite(p['extra']) else '-'] for p in o['pairs']])
    return 0


# ── Pictures ────────────────────────────────────────────────────────────────

def plot(models=DEMOS):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.size': 11, 'axes.spines.top': False, 'axes.spines.right': False})
    OUT.mkdir(parents=True, exist_ok=True)
    for name in models:
        spec = load(name)
        o = mky.weigh(spec)
        t, n, m = np.array(o['t']), o['result'].split()[-1], mky.Model(spec)
        what = mky.called(m, n)
        fig, (a, b, c) = plt.subplots(3, 1, figsize=(11, 12.5), sharex=True, height_ratios=(1.15, 1.15, 1))
        a.plot(t, o['run'][n], color='black', lw=2.6, label='as it is')
        for k, x in enumerate(o['loops']):
            if x['cut_run']:
                a.plot(t, x['cut_run'][n], color=COLOURS[k], lw=1.7, ls='--', label=f"without loop {k + 1}: {x['title']}")
        own = o['run'][n]
        far = max(own) - min(own)
        a.set_ylim(min(own) - 0.9 * far, max(own) + 0.9 * far)
        a.set_title(f'Cut it: {what} with each loop cut in turn', loc='left', fontweight='bold')
        a.legend(frameon=False, fontsize=9.5, loc='best')
        shares = [np.nan_to_num(x['share']) for x in o['loops']]
        b.stackplot(t, *shares, np.clip(1 - sum(shares), 0, 1), colors=[*COLOURS[:len(shares)], '#e4e4e4'], alpha=0.85,
                    labels=[f"loop {k + 1}: {x['title']}" for k, x in enumerate(o['loops'])] + ['loops that are not drawn'])
        for start, end, k in o['lead']:
            b.plot([start, end], [1.045, 1.045], color=COLOURS[k], lw=7, solid_capstyle='butt', clip_on=False)
        b.set_ylim(0, 1)
        b.set_yticks([0, .25, .5, .75, 1], ['0%', '25%', '50%', '75%', '100%'])
        b.set_title('Follow it: share of all movement in the model (bar on top: which drawn loop leads)', loc='left', fontweight='bold', pad=18)
        b.legend(frameon=True, framealpha=0.85, fontsize=9.5, loc='upper right')
        for k, x in enumerate(o['loops']):
            c.plot(t, 10 * x['mode'].real, color=COLOURS[k], lw=2, label=f"loop {k + 1}: {x['title']}")
        c.axhline(0, color='grey', lw=0.8)
        c.set_ylabel('percentage points a year')
        c.set_title(f"Growth and swings: what a loop 10% stronger adds to the growth of {'the swings' if o['swings'] else 'a change'}", loc='left', fontweight='bold')
        if o['swings']:
            c.text(0.01, 0.03, 'Length of a swing, ' + f"{o['period']:.1f} years, with a loop 10% stronger:  " + ',  '.join(f"loop {k + 1} {x['longer']:+.2f}" for k, x in enumerate(o['loops'])),
                   transform=c.transAxes, fontsize=9.5)
            low, high = c.get_ylim()
            c.set_ylim(low - 0.18 * (high - low), high)
        c.set_xlabel('year')
        c.set_xlim(t[0], t[-1])
        fig.suptitle(spec['name'], x=0.01, ha='left', fontsize=15)
        fig.tight_layout()
        path = OUT / f'{Path(name).stem}-strength.png'
        fig.savefig(path, dpi=110)
        plt.close(fig)
        print(f'![{name}]({path})')
        drawn = {**spec, 'canvas': {**(spec.get('canvas') or {}), 'loop_strength': True}}
        (OUT / f'{Path(name).stem}-canvas.png').write_bytes(mky.render(mky.build(drawn)))
        print(f"![{name}, canvas]({OUT / f'{Path(name).stem}-canvas.png'})", flush=True)
    return 0


# ── Does the ranking survive ────────────────────────────────────────────────

def ranges(spec, move):
    """Every setting up to a share either way, inside its own range, as qa.py does for stress."""
    m, out = mky.Model(spec), {}
    for n, p in m.params.items():
        if n in spec['parameters'] and p['value'] and 'series' not in p and n not in m.selectors and n not in m.bases:
            low, high = p['range'] or (-math.inf, math.inf)
            a, b = sorted(((1 - move) * p['value'], (1 + move) * p['value']))
            a, b = max(a, min(low, p['value'])), min(b, max(high, p['value']))
            if a < b:
                out[n] = (a, b)
    return out


def orders(o):
    """The loops in order by each measure: from the one that drives most to the one that holds back most."""
    ks = range(len(o['loops']))
    by = lambda f: tuple(sorted(ks, key=lambda k: -f(o['loops'][k])))
    out = {'cut': by(lambda x: x['takes']), 'nudge': by(lambda x: x['nudge']), 'follow': by(lambda x: mean(x['share'])), 'growth': by(lambda x: x['faster'])}
    if o['swings']:
        out['length of a swing'] = by(lambda x: abs(x['longer']))
    return out


def case(name, settings, until=None):
    try:
        o = mky.Weigher(load(name)).weigh(settings, until, pairs=False)
    except mky.MkyError as e:
        return {'error': str(e)}
    return {'orders': orders(o), 'swings': o['swings'], 'growth': o['growth'], 'signs': tuple(x['takes'] > 0 for x in o['loops']), 'nudges': tuple(x['nudge'] > 0 for x in o['loops']),
            'takes': [x['takes'] for x in o['loops']], 'value': o['value']}


def robust(models=DEMOS, cases=50, move=0.25, seed=1, until=None):
    begin = said = time.time()
    with ProcessPoolExecutor() as pool:
        jobs, own = {}, {}
        for name in models:
            spec, draw = load(name), random.Random(seed)
            ends = ranges(spec, move)
            own[name] = pool.submit(case, name, {}, until)
            for _ in range(cases):
                jobs[pool.submit(case, name, {n: draw.uniform(*e) for n, e in ends.items()}, until)] = name
        got, done = {name: [] for name in models}, 0
        for f in as_completed(jobs):
            got[jobs[f]].append(f.result())
            done += 1
            if time.time() - said > 5:
                said = time.time()
                print(f'  {done}/{len(jobs)} cases, {said - begin:.0f} s', flush=True)
        own = {name: f.result() for name, f in own.items()}
    rows, notes = [], []
    for name in models:
        ran = [r for r in got[name] if 'error' not in r]
        notes.append(f"{name}: {len(ran)} of {cases} cases have a solution; " + (f"{sum(r['swings'] for r in ran)} of them swing; " if own[name]['swings'] or any(r['swings'] for r in ran) else '')
                     + 'each loop drives rather than holds back in ' + ', '.join(f"{sum(r['signs'][k] for r in ran)} by the cut and {sum(r['nudges'][k] for r in ran)} by the nudge" for k in range(len(own[name]['signs'])))
                     + '; middle half of what a cut takes: ' + ', '.join(f"{k + 1}: {percent(np.percentile(v, 25, method='lower'))} to {percent(np.percentile(v, 75, method='higher'))}" for k, v in enumerate(zip(*(r['takes'] for r in ran)))))
        for key, order in own[name]['orders'].items():
            same = [r['orders'][key] for r in ran if key in r['orders']]
            others = Counter(x for x in same if x != order).most_common(1)
            text = lambda x: ' > '.join(str(k + 1) for k in x)
            rows.append([name, key, text(order), f'{sum(x == order for x in same)}/{len(same)}', f'{sum(x[0] == order[0] for x in same)}/{len(same)}', f'{text(others[0][0])} ({others[0][1]})' if others else '-'])
    print()
    table(['model', 'measure', 'order', 'same order', 'same first', 'most common other'], rows)
    print('\n' + '\n'.join(notes) + f'\n{time.time() - begin:.0f} s')
    return 0


# ── What the answers hang on ────────────────────────────────────────────────

def swing_of(run, n, trend=0.0):
    """How long a swing takes and how fast swings grow, from the peaks and troughs of a run."""
    t, x = np.array(run['t']), np.array(run[n]) * np.exp(-trend * (np.array(run['t']) - run['t'][0]))
    ends = [i for i in range(1, len(x) - 1) if (x[i] - x[i - 1]) * (x[i + 1] - x[i]) < 0]
    if len(ends) < 4:
        return None
    at = []
    for i in ends:                                      # the top of the curve through three points
        p = np.polyfit(t[i - 1:i + 2] - t[i], x[i - 1:i + 2], 2)
        at.append((t[i] - p[1] / (2 * p[0]), np.polyval(p, -p[1] / (2 * p[0]))))
    when, height = np.array(at).T
    gap = abs(np.diff(height))
    return 2 * float(np.mean(np.diff(when))), float(np.polyfit((when[1:] + when[:-1]) / 2, np.log(gap), 1)[0])


def doubt(models=DEMOS):
    for name in models:
        w = mky.Weigher(load(name))
        o = w.weigh(pairs=False)
        run, trend, n = o['run'], o['trend'], o['result'].split()[-1]

        def cut(link, trend=trend, until=None, **more):
            try:
                return w.held([link], run, trend, None, until, **more)
            except mky.MkyError:
                return None
        far = lambda r, v: math.inf if r is None else max(r[v]) - min(r[v])
        print(f'\n{name}: what a cut takes, by the link that is cut')
        for k, x in enumerate(o['loops']):
            took = {link: share(far(cut(link), n), o['value']) for link in mky.links_of(x['loop'])}
            print(f'  {k + 1}  ' + ', '.join(f"{a}->{b}{'*' * ((a, b) == x['link'])} {v}" for (a, b), v in took.items()))
        print('by the result it is judged by')
        for v in dict.fromkeys([n, *w.r.names, *(q for p in w.m.plots for q, *_ in (*p['left'], *p['right']))]):
            print(f'  {v:6}' + ', '.join(f"{k + 1}: {share(far(x['cut_run'], v), far(run, v))}" for k, x in enumerate(o['loops'])))
        print('by the length of the run')
        for part in (0.25, 0.5, 0.75, 1):
            end = o['t'][0] + part * (o['t'][-1] - o['t'][0])
            full = far(w.r.run(None, end), n)
            print(f'  {end:<6g}' + ', '.join(f"{k + 1}: {share(far(cut(x['link'], until=end), n), full)}" for k, x in enumerate(o['loops'])))
        t = np.array(o['t'])
        middle = {v: float(np.mean(np.array(run[v]) * np.exp(-trend.get(v, 0) * (t - t[0])))) for v in w.body}
        print('if a cut link is held at its average over the run, not at its opening value\n        ' + ', '.join(f"{k + 1}: {share(far(cut(x['link'], level=middle), n), o['value'])}" for k, x in enumerate(o['loops'])))
        print('what a loop 10% stronger adds to the result, by the link that is made stronger')
        for k, x in enumerate(o['loops']):
            print(f'  {k + 1}  ' + ', '.join(f"{a}->{b}{'*' * ((a, b) == x['link'])} {far(cut((a, b), keep=1.1), n) / o['value'] - 1:+.1%}" for a, b in mky.links_of(x['loop'])))
        print('the same around its average, not its opening value\n        ' + ', '.join(f"{k + 1}: {far(cut(x['link'], keep=1.1, level=middle), n) / o['value'] - 1:+.1%}" for k, x in enumerate(o['loops'])))
        if trend:
            print('if a cut link stays at its opening value, not on its trend\n        ' + ', '.join(f"{k + 1}: {share(far(cut(x['link'], {}), n), o['value'])}" for k, x in enumerate(o['loops'])))
        if o['swings']:
            own = swing_of(run, n)
            print(f"what the run itself does with a loop 10% stronger: swings of {own[0]:.2f} years that grow by {own[1]:.2%} a year as it is (predicted {o['period']:.2f} and {o['growth']:.2%})")
            for k, x in enumerate(o['loops']):
                got = swing_of(cut(x['link'], keep=1.1), n)
                print(f"  {k + 1}  length {got[0] - own[0]:+.2f} years, predicted {x['longer']:+.2f}; growth {100 * (got[1] - own[1]):+.2f} points, predicted {100 * x['faster']:+.2f}")
    return 0


# ── Menu and commands ───────────────────────────────────────────────────────

def line(text, default=''):
    return input(f'{text}{f" [{default}]" if default else ""}: ').strip() or default


def interactive():
    while True:
        print('\nLoop strength\n  1  Weigh the loops by every measure\n  2  Pictures\n  3  How often the ranking survives other settings\n  4  What the answers hang on\n  q  Quit')
        pick = input('> ').strip().lower()
        if pick in ('q', ''):
            return 0
        if pick not in ('1', '2', '3', '4'):
            print('Pick a number from the list.')
            continue
        models = line('Models, as names of demos or paths', ' '.join(DEMOS)).split()
        if pick == '3':
            robust(models, int(line('Cases', '50')), float(line('Largest move, as a share', '0.25')), int(line('Seed', '1')), float(line('Run until, or 0 for the whole run', '0')) or None)
        else:
            (weigh, plot, doubt)[{'1': 0, '2': 1, '4': 2}[pick]](models)


def main():
    if len(sys.argv) == 1:
        return interactive()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='command', required=True)
    for name in ('weigh', 'plot', 'robust', 'doubt'):
        p = sub.add_parser(name)
        p.add_argument('--models', nargs='+', default=list(DEMOS))
        if name == 'robust':
            p.add_argument('--cases', type=int, default=50)
            p.add_argument('--move', type=float, default=0.25, help='the largest move, as a share of each setting')
            p.add_argument('--seed', type=int, default=1)
            p.add_argument('--until', type=float, help='a shorter run')
    a = vars(ap.parse_args())
    return globals()[a.pop('command')](**a)


if __name__ == '__main__':
    sys.exit(main())
