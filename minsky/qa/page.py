# /// script
# dependencies = ["numpy", "scipy", "pyyaml", "pillow"]
# ///
"""
One interactive page for each change: small demos run by mky.py before and after it. Run without arguments for a menu.

    page.py list                           the demo files there are
    page.py build behavior-report          demos/behavior-report.yml -> pages/behavior-report.html
    page.py build behavior-report --open   and show it in the browser
    page.py build behavior-report --before 9db4ed4 --after 2953ca3      other versions than the file names

A demo file says what changed and lists demos. Each has a toy model of its own, made to show the change:

    title: What changed, in a few words
    why: One or two sentences on why it is better.
    before: c0d10ad                        the commit before the change
    after: 2953ca3                         the commit with it, once there is one; until then, the files as they are now
    demos:
      - title: What this demo shows
        look: What to do and what to look at.
        model: |                           the toy model; or models/NAME.yml, each version with its own
          name: ...
        before_model: |                    only if the change is to the model
          name: ...
        try: {k: [0, 0.5, 1]}              sliders: parameters, or tmax; every combination is run in both versions
        charts: [[D, Y], [r]]              results, one chart for each list
        rows: 11                           dots where a table of that many rows reads the path
        commands: [verify model.yml]       what mky.py prints
        code: print(mky.run(spec)['D'][-1])        Python with mky and spec at hand
        canvas: true                       the drawing, to swipe across; or {tab: Dashboard} or {view: Credit}

The page needs no network and no other file.
"""
import argparse
import base64
import contextlib
import io
import itertools
import json
import math
import os
import subprocess
import sys
import tempfile
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import yaml
from PIL import Image

import qa

DEMOS, PAGES = qa.HERE / 'demos', qa.HERE / 'pages'
KEYS = {'title', 'look', 'model', 'before_model', 'try', 'charts', 'rows', 'commands', 'code', 'canvas'}
MOST = 80                                               # combinations of slider values in one demo
SIDES = ('before', 'after')


# ── Reading a demo file ─────────────────────────────────────────────────────

def names():
    return sorted(p.stem for p in DEMOS.glob('*.yml'))


def load(name):
    path = DEMOS / f'{name}.yml'
    if not path.exists():
        qa.stop(f"no demo file called {name}; there are {', '.join(names()) or 'none'}")
    page = yaml.safe_load(path.read_text(encoding='utf-8'))
    for k in ('title', 'why', 'before', 'demos'):
        if not page.get(k):
            qa.stop(f'{path.name} has no {k}')
    for d in page['demos']:
        where = f"{path.name}, demo '{d.get('title')}'"
        if set(d) - KEYS:
            qa.stop(f"{where}: {', '.join(sorted(set(d) - KEYS))} is not used; the keys are {', '.join(sorted(KEYS))}")
        if not all(d.get(k) for k in ('title', 'look', 'model')):
            qa.stop(f'{where} needs a title, a look and a model')
        if not any(d.get(k) for k in ('charts', 'commands', 'code', 'canvas')):
            qa.stop(f'{where} shows nothing; give it charts, commands, code or canvas')
        if math.prod(len(v) for v in (d.get('try') or {}).values()) > MOST:
            qa.stop(f'{where} has more than {MOST} combinations of settings')
    return page


def texts(demo, refs):
    """The model.yml of a demo in both versions."""
    def of(model, ref):
        if '\n' in model:
            return model
        return qa.content(ref, model) or qa.stop(f"there is no {model} in {ref}")
    return of(demo.get('before_model') or demo['model'], refs[0]), of(demo['model'], refs[1])


# ── One demo, one version, one combination of settings ──────────────────────

def changed(text, case):
    spec = yaml.safe_load(text)
    for n, v in case.items():
        if n == 'tmax':
            spec.setdefault('simulation', {})['tmax'] = v
        elif n not in (spec.get('parameters') or {}):
            raise ValueError(f'{n} under try is not a parameter of the model, and not tmax')
        elif isinstance(spec['parameters'][n], dict):
            spec['parameters'][n]['default'] = v
        else:
            spec['parameters'][n] = v
    return spec


def paths(mky, spec, files, wanted):
    """{scenario: {t, names, stop}}, up to the point where a run stops if it does."""
    runner, out = mky.Runner(spec, files), {}
    for case in spec.get('scenarios') or [None]:
        try:
            r, stop = runner.run({'scenario': case} if case else {}), ''
        except mky.Unbounded as e:
            r, stop = e.path, str(e)
        for n in wanted:
            if n not in r:
                raise ValueError(f'{n} under charts is not in the model')
        keep = [i for i in range(len(r['t'])) if all(math.isfinite(r[n][i]) for n in wanted)]
        keep = list({f"{r['t'][i]:.6g}": i for i in [*keep[::max(1, len(keep) // 400)], *keep[-1:]]}.values())        # each time once
        out[case or ''] = {'t': [float(f"{r['t'][i]:.6g}") for i in keep], 'x': {n: [float(f'{r[n][i]:.6g}') for i in keep] for n in wanted}, 'stop': stop}
    return out


def printed(mky, command, spec, files):
    """What a command prints, run in a folder that holds model.yml and the CSV files, and whether it failed."""
    said, kept, args, failed = io.StringIO(), os.getcwd(), sys.argv, False
    with tempfile.TemporaryDirectory() as folder:
        for n, text in {**files, 'model.yml': yaml.safe_dump(spec, sort_keys=False, allow_unicode=True)}.items():
            (Path(folder) / n).write_text(text, encoding='utf-8')
        os.chdir(folder)
        sys.argv = ['mky.py', *command.split()]
        try:
            with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
                failed = bool(mky.main())
        except SystemExit as e:
            failed = e.code not in (None, 0)
            said.write(f'{e.code}\n' if isinstance(e.code, str) else '')
        finally:
            os.chdir(kept)
            sys.argv = args
    return {'text': said.getvalue().rstrip(), 'failed': failed}


def snippet(mky, code, spec):
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said):
            exec(code, {'mky': mky, 'spec': spec})
    except Exception as e:                              # a version without the function says so on the page
        text = str(e).replace(mky.__name__, 'mky')
        return {'text': (said.getvalue() + f'{type(e).__name__}: {text}').rstrip(), 'failed': True}
    return {'text': said.getvalue().rstrip(), 'failed': False}


def drawing(mky, spec, files, what):
    more = what if isinstance(what, dict) else {}
    run = mky.Runner(spec, files).run({})
    scale = 1
    if not more:
        across = [float(i.findtext('x')) for i in mky.parse_xml(mky.build(spec, files)).iterfind('items/Item')]
        scale = max(0.25, min(1, 2000 / (max(across) - min(across) + 200)))
    return mky.render(spec, scale=scale, result=run, files=files, **more)


def work(k, side, case, code, text, demo, files, first):
    """Everything one version shows at one combination of settings. Runs in a process of its own."""
    try:
        mky, spec = qa.compiler(code), changed(text, case)
        wanted, out = list(dict.fromkeys(n for c in demo.get('charts') or [] for n in c)), {}
        if wanted:
            out['paths'] = paths(mky, spec, files, wanted)
        out['said'] = [{'what': f'python mky.py {c}', **printed(mky, c, spec, files)} for c in demo.get('commands') or []]
        if demo.get('code'):
            out['said'].append({'what': demo['code'].rstrip(), **snippet(mky, demo['code'], spec)})
        if first and demo.get('canvas'):
            out['canvas'] = drawing(mky, spec, files, demo['canvas'])
        return k, side, out
    except Exception:
        raise RuntimeError(f"demo '{demo['title']}', {SIDES[side]}, {case}\n{traceback.format_exc()}") from None


# ── What differs ────────────────────────────────────────────────────────────

def differs(cases):
    """In words, what is different between the two versions over all combinations; worked out, not claimed."""
    out, pairs = [], [(a, b) for a, b in cases]
    if 'paths' in pairs[0][1]:
        gap = 0
        for a, b in pairs:
            for s in a['paths'].keys() & b['paths'].keys():
                p, q = a['paths'][s], b['paths'][s]
                if p == q:
                    continue
                if p['stop'] != q['stop'] or abs(p['t'][-1] - q['t'][-1]) > 1e-6:
                    gap = math.inf
                    continue
                for n in p['x'].keys() & q['x'].keys():
                    u, v = np.array(p['x'][n]), np.interp(p['t'], q['t'], q['x'][n])
                    gap = max(gap, float(abs(u - v).max() / (abs(u).max() or 1)))
        out.append(['Results', gap > 1e-5, 'differ' if gap > 1e-5 else 'the same'])
    for i, x in enumerate(pairs[0][1]['said']):
        n = sum(a['said'][i]['text'] != b['said'][i]['text'] for a, b in pairs)
        out.append([x['what'].replace('python mky.py ', '').split()[0] if x['what'].startswith('python mky.py') else 'Python', n > 0, f'differs at {n} of {len(pairs)} settings' if len(pairs) > 1 and n else 'differs' if n else 'the same'])
    return out


def png(picture):
    data = io.BytesIO()
    picture.save(data, 'PNG', optimize=True)
    return 'data:image/png;base64,' + base64.b64encode(data.getvalue()).decode()


def canvases(a, b):
    a, b = (Image.open(io.BytesIO(x)).convert('RGB') for x in (a, b))
    share, boxes = qa.moved(a, b)
    return {'share': round(float(share), 4), 'before': png(a), 'after': png(b), 'sizes': [a.size, b.size], 'boxes': [list(map(int, x)) for x in boxes]}


# ── The page ────────────────────────────────────────────────────────────────

def build(name, before=None, after=None, show=False):
    page, begin = load(name), time.time()
    refs = str(before or page['before']), str(after or page.get('after') or qa.NOW)
    codes, labels = qa.versions(*refs)
    files, demos, jobs = qa.series(), [], []
    print(f'before  {labels[0]}\nafter   {labels[1]}\n', flush=True)
    for d in page['demos']:
        pair, tries = texts(d, refs), d.get('try') or {}
        own = (yaml.safe_load(pair[1]).get('parameters') or {})
        value = lambda n: yaml.safe_load(pair[1]).get('simulation', {}).get('tmax') if n == 'tmax' else own[n]['default'] if isinstance(own.get(n), dict) else own.get(n)
        start = [vs.index(value(n)) if value(n) in vs else 0 for n, vs in tries.items()]
        grid = list(itertools.product(*(range(len(v)) for v in tries.values())))
        about = lambda n: 'Length of the run' if n == 'tmax' else own[n].get('description', '') if isinstance(own.get(n), dict) else ''
        demos.append({'title': d['title'], 'look': d['look'], 'models': pair if pair[0] != pair[1] else [pair[1]], 'charts': d.get('charts') or [], 'rows': d.get('rows') or 0,
                      'try': [{'name': n, 'values': vs, 'about': about(n)} for n, vs in tries.items()], 'start': start, 'grid': {}})
        for at in grid:
            case = {n: vs[i] for (n, vs), i in zip(tries.items(), at)}
            jobs += [((len(demos) - 1, at), side, case, codes[side], pair[side], d, files, list(at) == start) for side in (0, 1)]
    got, said = {}, time.time()
    with ProcessPoolExecutor() as pool:
        waiting = [pool.submit(work, *j) for j in jobs]
        for i, f in enumerate(as_completed(waiting), 1):
            try:
                k, side, out = f.result()
            except (RuntimeError, SystemExit) as e:
                pool.shutdown(cancel_futures=True)
                qa.stop(str(e))
            got[k, side] = out
            if time.time() - said > 4:
                said = time.time()
                print(f'  {i} of {len(jobs)} runs', flush=True)
    for k, d in enumerate(demos):
        cases = {at: [got[(k, at), s] for s in (0, 1)] for (j, at), s in got if j == k and s == 0}
        d['differs'] = differs(list(cases.values()))
        drawn = cases[tuple(d['start'])]
        if 'canvas' in drawn[0]:
            d['canvas'] = canvases(*(x.pop('canvas') for x in drawn))
            share = d['canvas']['share']
            d['differs'].append(['Canvas', share > 0, f'{min(share, 1):.0%} of it changed' if share else 'the same'])
        d['grid'] = {','.join(map(str, at)): v for at, v in cases.items()}
        print(f"  {d['title']}: " + '; '.join(f'{a} {c}' for a, _, c in d['differs']))
        if not any(x for _, x, _ in d['differs']) and len(d['models']) == 1:
            print('    NOTHING DIFFERS: this demo does not show the change')
    data = {'title': page['title'], 'why': page['why'], 'labels': labels, 'demos': demos}
    PAGES.mkdir(exist_ok=True)
    path = PAGES / f'{name}.html'
    path.write_text((qa.HERE / 'page.html').read_text(encoding='utf-8').replace('/*DATA*/null', json.dumps(data, ensure_ascii=False).replace('</', '<\\/')), encoding='utf-8')
    print(f'\n{path}\n{path.stat().st_size / 1e6:.1f} MB, {time.time() - begin:.0f} s')
    if show:
        subprocess.run(['open', str(path)], check=True)
    return 0


def list_():
    for n in names():
        print(f'  {n:28}{load(n)["title"]}')
    return 0


def interactive():
    while True:
        print('\nBefore and after pages\n  1  List the demo files\n  2  Build a page\n  3  Build a page and open it\n  q  Quit')
        pick = input('> ').strip().lower()
        if pick in ('q', ''):
            return 0
        try:
            if pick == '1':
                list_()
            elif pick in ('2', '3'):
                list_()
                page = load(name := qa.line('Which'))
                build(name, qa.line('Commit before', str(page['before'])), qa.line('Commit after, or now', str(page.get('after') or qa.NOW)), pick == '3')
            else:
                print('Pick a number from the list.')
        except SystemExit as e:
            print(e)


def main():
    if len(sys.argv) == 1:
        return interactive()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='command', required=True)
    sub.add_parser('list')
    p = sub.add_parser('build')
    p.add_argument('name')
    p.add_argument('--before', help='a commit; the one in the demo file if left out')
    p.add_argument('--after', help='a commit; the one in the demo file if left out, or else the files as they are now')
    p.add_argument('--open', action='store_true', dest='show', help='show it in the browser')
    a = vars(ap.parse_args())
    return {'list': list_, 'build': build}[a.pop('command')](**a)


if __name__ == '__main__':
    sys.exit(main())
