"""
Agent-based demos for Minsky: many agents in one vector, in files that stock Minsky opens.

    python demo.py                        menu
    python demo.py build  [NAME ...]      NAME.yml -> NAME.mky
    python demo.py run    [NAME ...]      run in Minsky's own engine and print the results
    python demo.py draw   [NAME ...]      the canvas after a run, as Minsky draws it, in out/

A model is an ordinary model.yml with one more section, `agents`, that says which parameters hold a number for each agent:

    agents: {idx: iota(2000), W_0: one(2000)}     iota counts from 0, one gives 1 to each, rand draws between 0 and 1

mky.py does not know this section yet, so the values are written into the finished file here. Options: --engine 3.34.2 or 3.18.0,
--until T, --set NAME=VALUE.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / 'mky'))
import mky  # noqa: E402

OUT = HERE / 'out'
ENGINES = {'3.34.2': HERE.parent / 'test-engine', '3.18.0': Path('/Applications/ravel.app/Contents/Resources/build')}
ENGINE = r'''
import json, sys, time
sys.path.insert(0, sys.argv[1])
from pyminsky import minsky
job = json.loads(sys.argv[2])
minsky.defaultFont("")
minsky.load(job["file"])
minsky.reset(); minsky.running(True)
names = [k for k in minsky.variableValues.keys() if k.startswith(":")]
t0, rows = time.time(), []
def row(): rows.append([minsky.t()] + [minsky.variableValues[k].value() for k in names])
row()
while minsky.t() < job["until"] - 1e-9:
    minsky.step(); row()
took = time.time() - t0
if job["picture"]:
    minsky.renderCanvasToPNG(job["picture"])
import re
names = [re.sub("<[^>]*>", "", re.sub("<(span|sub)", r"_<\1", k, count=1)).lstrip(":").replace("{", "").replace("}", "") for k in names]      # r<span ...>b</span> is r_b
print("RESULT" + json.dumps({"names": names, "rows": rows, "took": took}))
'''


def models():
    return sorted(p.stem for p in HERE.glob('*.yml'))


def text_of(name, settings=None):
    """The .mky, with a number for each agent where the model asks for one."""
    spec = yaml.safe_load((HERE / f'{name}.yml').read_text(encoding='utf-8'))
    agents = spec.pop('agents')
    for k, v in (settings or {}).items():
        spec['parameters'][k]['default'] = v
    text = mky.build(spec)
    for k, start in agents.items():
        head, _, sub = k.partition('_')
        shown = f'{re.escape(head)}_\\{{?{re.escape(sub)}\\}}?' if sub else re.escape(k)           # shop_no is written shop_{no}
        text, n = re.subn(rf'(<name>:?{shown}</name>\s*(?:<(\w+)>[^<]*</\2>\s*)*?<init>)[^<]*(</init>)', lambda x: x[1] + start + x[3], text)
        if not n:
            raise SystemExit(f'{name}: no parameter {k} found in the file')
    return text, spec


def simulate(name, engine='3.34.2', until=None, settings=None, picture=None):
    text, spec = text_of(name, settings)
    OUT.mkdir(exist_ok=True)
    file = OUT / f'{name}.mky'
    file.write_text(text, encoding='utf-8')
    job = {'file': str(file), 'until': until or spec['simulation']['tmax'], 'picture': str(picture) if picture else None}
    p = subprocess.run([sys.executable, '-c', ENGINE, str(ENGINES[engine]), json.dumps(job)], capture_output=True, text=True)
    line = next((x for x in p.stdout.splitlines() if x.startswith('RESULT')), None)
    if line is None:
        raise SystemExit(f'{name}: Minsky {engine} stopped (exit {p.returncode}) {p.stderr.strip()[-400:]}')
    return json.loads(line[6:]), spec


def build(names, **_):
    for n in names:
        (HERE / f'{n}.mky').write_text(text_of(n)[0], encoding='utf-8')
        print(f'{n}.mky')


def run(names, engine, until, settings):
    for n in names:
        r, spec = simulate(n, engine, until, settings)
        plotted = [l['variable'] for w in spec['minsky_plots']['widgets'] for side in ('y_left', 'y_right') for l in w['ports'].get(side, [])]
        print(f"\n{n}, Minsky {engine}: {len(r['rows']) - 1} periods in {r['took']:.1f} s")
        rows, labels = r['rows'], r['names']
        marks = [0, len(rows) // 4, len(rows) // 2, 3 * len(rows) // 4, len(rows) - 1]
        print(f"{'':>14}" + ''.join(f't = {rows[i][0]:<8.6g}' for i in marks))
        for v in dict.fromkeys(plotted):
            if v in labels:
                print(f'{v:>14}' + ''.join(f'{rows[i][1 + labels.index(v)]:<12.4g}' for i in marks))


def draw(names, engine, until, settings):
    for n in names:
        picture = OUT / f'{n}.png'
        simulate(n, engine, until, settings, picture)
        print(picture)


def pairs(items):
    return {k: float(v) for k, v in (x.split('=', 1) for x in items or [])}


def menu():
    while True:
        print('\n1 build   2 run   3 draw   0 quit')
        what = input('> ').strip()
        if what in ('0', ''):
            return
        task = {'1': build, '2': run, '3': draw}.get(what)
        if not task:
            continue
        every = models()
        print('  '.join(f'{i} {n}' for i, n in enumerate(every, 1)), ' Enter for all')
        chosen = input('model> ').strip()
        names = [every[int(chosen) - 1]] if chosen else every
        if task is build:
            build(names)
            continue
        engine = input('engine, 3.34.2 or 3.18.0 [3.34.2]> ').strip() or '3.34.2'
        until = input('until [the whole run]> ').strip()
        task(names, engine=engine, until=float(until) if until else None, settings=pairs(input('settings, such as tax=0.02 [none]> ').split()))


def main():
    if len(sys.argv) == 1:
        return menu()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('task', choices=['build', 'run', 'draw'])
    p.add_argument('names', nargs='*')
    p.add_argument('--engine', choices=ENGINES, default='3.34.2')
    p.add_argument('--until', type=float)
    p.add_argument('--set', nargs='+')
    a = p.parse_args()
    {'build': build, 'run': run, 'draw': draw}[a.task](a.names or models(), engine=a.engine, until=a.until, settings=pairs(a.set))


if __name__ == '__main__':
    main()
