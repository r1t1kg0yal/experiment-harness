# /// script
# dependencies = ["numpy", "scipy", "pyyaml", "pillow"]
# ///
"""
One interactive page for each change: small demos, before and after it. Run without arguments for a menu.

Every chart and every drawing of a canvas is a picture exported by Minsky itself, from the .mky built from the demo's model and run at
the file's own settings. So a result can be shown only if the model plots it, and anyone who opens the file and presses Play sees the same.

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
        charts: true                       results: every plot on the model's canvas, or a list of their titles
        commands: [verify model.yml]       what mky.py prints
        code: print(mky.run(spec)['D'][-1])        Python with mky and spec at hand
        canvas: true                       the drawing, to swipe across; or {tab: Dashboard}

The page needs no network and no other file.
"""
import argparse
import base64
import contextlib
import hashlib
import io
import itertools
import json
import math
import os
import re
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
KEYS = {'title', 'look', 'model', 'before_model', 'try', 'charts', 'commands', 'code', 'canvas'}
MOST = 80                                               # combinations of slider values in one demo
SIDES = ('before', 'after')
ENGINE, PYTHON = qa.HERE.parent / 'test-engine', '/opt/homebrew/bin/python3'      # Minsky 3.34.2, and the Python it was made for

MINSKY = '''
import json, sys
sys.path.insert(0, sys.argv[1])
from pyminsky import minsky
folder, tab = sys.argv[2], sys.argv[3]
minsky.defaultFont("")                       # the font the app uses until someone picks another
minsky.load(folder + "/model.mky")
minsky.reset(); minsky.running(True)
end, stop, path, due, n, mark = minsky.tmax(), "", [], 0, 0, minsky.t()
names = [n for n in minsky.variableValues.keys() if not n.startswith("constant:")]
def note():
    path.append([minsky.t(), {n: minsky.variableValues[n].value() for n in names}])
note()
try:
    while minsky.running() and minsky.t() < end:
        minsky.step()
        n += 1
        if n % 500 == 0:                     # beside a blowup the steps shrink to almost nothing, and the app seems to hang
            if minsky.t() - mark < 1e-4 * end:
                stop = "Minsky gets stuck at t = %.4g: its steps shrink to almost nothing" % minsky.t()
                break
            mark = minsky.t()
        if minsky.t() >= due:
            note(); due = minsky.t() + end / 200
except RuntimeError as e:
    stop = "Minsky stops at t = %.4g" % minsky.t()
if not stop:
    note()
items = [minsky.model.items[k] for k in range(len(minsky.model.items))]
plots = []
for p in items:
    if p.classType() == "PlotWidget":
        p.renderToPNG("%s/plot%d.png" % (folder, len(plots)))
        plots.append(p.title())
if tab == "canvas":
    minsky.renderCanvasToPNG(folder + "/canvas.png")
elif tab:
    tabs = {t.name(): t for t in (minsky.publicationTabs[i] for i in range(len(minsky.publicationTabs)))}
    tabs[tab].renderToPNG(folder + "/canvas.png")
open(folder + "/out.json", "w").write(json.dumps({"stop": stop, "path": path, "plots": plots}))
'''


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


def minsky(text, tab=''):
    """Run a .mky in Minsky to the end of its run: its plots as pictures, the values on the way, and its canvas or a tab if asked for."""
    with tempfile.TemporaryDirectory() as folder:
        (Path(folder) / 'model.mky').write_text(text, encoding='utf-8')
        p = subprocess.run([PYTHON, '-c', MINSKY, str(ENGINE), folder, tab], capture_output=True, text=True)
        if p.returncode:
            raise RuntimeError(f'Minsky could not run the model:\n{p.stderr[-1500:]}')
        out = json.loads((Path(folder) / 'out.json').read_text(encoding='utf-8'))
        out['plots'] = [[t, (Path(folder) / f'plot{i}.png').read_bytes()] for i, t in enumerate(out['plots'])]
        if tab:
            out['canvas'] = (Path(folder) / 'canvas.png').read_bytes()
    return out


def opened(mky, spec, files, case):
    """The .mky of a model, opening on a scenario."""
    return mky.build({**spec, 'canvas': {**(spec.get('canvas') or {}), 'opens_with': case}} if case else spec, files)


def plots(mky, spec, files, wanted):
    """{scenario: {plots, stop, path}} from Minsky."""
    out = {}
    for case in spec.get('scenarios') or ['']:
        got = minsky(opened(mky, spec, files, case))
        have = [t for t, _ in got['plots']]
        if missing := [t for t in ([] if wanted is True else wanted) if t not in have]:
            raise ValueError(f"no plot called {', '.join(missing)} on the canvas; a result is shown by plotting it in the model, which has {', '.join(have) or 'no plots'}")
        if not have:
            raise ValueError('the model has no plots; a result is shown by plotting it in the model')
        got['plots'] = [x for x in got['plots'] if wanted is True or x[0] in wanted]
        out[case] = got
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
    text = '\n'.join(x for x in said.getvalue().splitlines() if not re.fullmatch(r'  [\d,]+ of [\d,]+ \w+', x))      # without how far it has got
    return {'text': text.rstrip(), 'failed': failed}


def snippet(mky, code, spec):
    said = io.StringIO()
    try:
        with contextlib.redirect_stdout(said):
            exec(code, {'mky': mky, 'spec': spec})
    except Exception as e:                              # a version without the function says so on the page
        text = str(e).replace(mky.__name__, 'mky')
        return {'text': (said.getvalue() + f'{type(e).__name__}: {text}').rstrip(), 'failed': True}
    return {'text': said.getvalue().rstrip(), 'failed': False}


def work(k, side, case, code, text, demo, files, first):
    """Everything one version shows at one combination of settings. Runs in a process of its own."""
    try:
        mky, spec = qa.compiler(code), changed(text, case)
        out = {}
        if demo.get('charts'):
            out['runs'] = plots(mky, spec, files, demo['charts'])
        out['said'] = [{'what': f'python mky.py {c}', **printed(mky, c, spec, files)} for c in demo.get('commands') or []]
        if demo.get('code'):
            out['said'].append({'what': demo['code'].rstrip(), **snippet(mky, demo['code'], spec)})
        if first and demo.get('canvas'):
            out['canvas'] = minsky(mky.build(spec, files), demo['canvas']['tab'] if isinstance(demo['canvas'], dict) else 'canvas')['canvas']
        if first:
            out['file'], out['warnings'] = mky.build(spec, files), mky.check(spec, files)
        return k, side, out
    except Exception:
        raise RuntimeError(f"demo '{demo['title']}', {SIDES[side]}, {case}\n{traceback.format_exc()}") from None


# ── What differs ────────────────────────────────────────────────────────────

def differs(cases):
    """In words, what is different between the two versions over all combinations; worked out, not claimed."""
    out, pairs = [], [(a, b) for a, b in cases]
    if 'runs' in pairs[0][1]:
        gap, looks = 0, 0
        for a, b in pairs:
            both = a['runs'].keys() & b['runs'].keys()
            looks += any(a['runs'][s]['plots'] != b['runs'][s]['plots'] for s in both) or a['runs'].keys() != b['runs'].keys()
            for s in both:
                (p, e), (q, f) = ((r['path'], r['stop']) for r in (a['runs'][s], b['runs'][s]))
                if p == q and e == f:
                    continue
                if e != f or abs(p[-1][0] - q[-1][0]) > 1e-3 * abs(p[-1][0]):
                    gap = math.inf
                    continue
                t, w = [x[0] for x in p], [x[0] for x in q]
                for n in p[0][1].keys() & q[0][1].keys():
                    u, v = np.array([x[1][n] for x in p], float), np.interp(t, w, np.array([x[1][n] for x in q], float))
                    gap = max(gap, float(np.nanmax(abs(u - v)) / (np.nanmax(abs(u)) or 1)))
        out.append(['Results in Minsky', gap > 1e-3, 'differ' if gap > 1e-3 else 'the same'])
        out.append(['Plots', looks > 0, f'differ at {looks} of {len(pairs)} settings' if looks and len(pairs) > 1 else 'differ' if looks else 'the same'])
    for i, x in enumerate(pairs[0][1]['said']):
        n = sum(a['said'][i]['text'] != b['said'][i]['text'] for a, b in pairs)
        out.append([x['what'].replace('python mky.py ', '').split()[0] if x['what'].startswith('python mky.py') else 'Python', n > 0, f'differs at {n} of {len(pairs)} settings' if len(pairs) > 1 and n else 'differs' if n else 'the same'])
    return out


def png(picture):
    data = io.BytesIO()
    picture.save(data, 'PNG', optimize=True)
    return 'data:image/png;base64,' + base64.b64encode(data.getvalue()).decode()


def canvases(a, b):
    def on_white(data):                                 # Minsky leaves the background clear
        picture = Image.open(io.BytesIO(data)).convert('RGBA')
        sheet = Image.new('RGB', picture.size, 'white')
        sheet.paste(picture, (0, 0), picture)
        return sheet
    a, b = on_white(a), on_white(b)
    a, b = (x.resize((2400, round(x.height * 2400 / x.width)), Image.LANCZOS) if x.width > 2400 else x for x in (a, b))
    share, boxes = qa.moved(a, b)
    return {'share': round(float(share), 4), 'before': png(a), 'after': png(b), 'sizes': [a.size, b.size], 'boxes': [list(map(int, x)) for x in boxes]}


# ── The page ────────────────────────────────────────────────────────────────

def build(name, before=None, after=None, show=False):
    page, begin = load(name), time.time()
    if not (ENGINE / 'pyminsky.so').exists():
        qa.stop(f'{ENGINE} has no pyminsky.so. The charts are pictures from Minsky itself, and ../README.md says how to make it')
    refs = str(before or page['before']), str(after or page.get('after') or qa.NOW)
    codes, labels = qa.versions(*refs)
    files, demos, jobs, pictures = qa.series(), [], [], {}
    print(f'before  {labels[0]}\nafter   {labels[1]}\n', flush=True)
    for d in page['demos']:
        pair, tries = texts(d, refs), d.get('try') or {}
        own = (yaml.safe_load(pair[1]).get('parameters') or {})
        value = lambda n: yaml.safe_load(pair[1]).get('simulation', {}).get('tmax') if n == 'tmax' else own[n]['default'] if isinstance(own.get(n), dict) else own.get(n)
        start = [vs.index(value(n)) if value(n) in vs else 0 for n, vs in tries.items()]
        grid = list(itertools.product(*(range(len(v)) for v in tries.values())))
        about = lambda n: 'Length of the run' if n == 'tmax' else own[n].get('description', '') if isinstance(own.get(n), dict) else ''
        demos.append({'title': d['title'], 'look': d['look'], 'models': pair if pair[0] != pair[1] else [pair[1]], 'charts': bool(d.get('charts')),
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
        d['file'], warnings = [(x.pop('file'), x.pop('warnings')) for x in drawn][1]
        for run in (r for pair in cases.values() for side in pair for r in side.get('runs', {}).values()):
            del run['path']
            for x in run['plots']:                      # each picture once, however many settings show it
                key = hashlib.sha256(x[1]).hexdigest()[:16]
                pictures[key], x[1] = x[1], key
        if 'canvas' in drawn[0]:
            d['canvas'] = canvases(*(x.pop('canvas') for x in drawn))
            share = d['canvas']['share']
            d['differs'].append(['Canvas', share > 0, f'{min(share, 1):.0%} of it changed' if share else 'the same'])
        d['grid'] = {','.join(map(str, at)): v for at, v in cases.items()}
        print(f"  {d['title']}: " + '; '.join(f'{a} {c}' for a, _, c in d['differs']))
        for w in warnings:
            print(f'    warning about its model: {w}')
        if not any(x for _, x, _ in d['differs']) and len(d['models']) == 1:
            print('    NOTHING DIFFERS: this demo does not show the change')
    data = {'title': page['title'], 'why': page['why'], 'labels': labels, 'demos': demos, 'pictures': {k: 'data:image/png;base64,' + base64.b64encode(v).decode() for k, v in pictures.items()}}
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
