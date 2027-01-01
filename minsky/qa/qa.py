# /// script
# dependencies = ["numpy", "scipy", "pyyaml", "pillow"]
# ///
"""
Before and after pictures and numbers for every change to mky.py, GUIDE.md or a model. Run without arguments for a menu.

Every picture is exported by Minsky itself from the built .mky: the canvas and what its bookmarks show as the file opens, and its tabs
after a run. Two versions that build the same file need no pictures, since Minsky would draw the same.

    qa.py quick                            the large models, last commit against the files as they are now
    qa.py quick --before 9db4ed4           the same against an older commit
    qa.py quick --before 2130ed0 --same-models     today's models through an old compiler
    qa.py full                             every model, large and unit, every page, the tests and the proof
    qa.py pair old.yml new.yml             two versions of one model, both with mky.py as it is now
    qa.py ask doom_loop --before 9db4ed4   folders in which fresh agents answer a question with the old and the new guide
    qa.py score runs/1228-1600-doom_loop   their answers side by side

Each command prints a table, what changed, and the pictures as markdown, the largest changes first.
"""
import argparse
import hashlib
import io
import json
import re
import subprocess
import sys
import tempfile
import textwrap
import time
import traceback
import types
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import yaml
from PIL import Image, ImageDraw, ImageFont

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                                      # the minsky folder
OUT, RUNS = HERE / 'out', HERE / 'runs'
LARGE, UNIT = (tuple(sorted(p.stem for p in (ROOT / d).glob('*.yml'))) for d in ('models', 'models/unit'))      # one question each, and one part of the compiler each
MODELS = (*LARGE, *UNIT)
# Where each model was in commits from before models/ existed: a file, or the name of a model printed in GUIDE.md
WAS = {**{n: f'mky/demo/{n}.yml' for n in ('doom_loop', 'debt_boom', 'housing')}, 'credit_crunch': 'mky/demo/scenarios.yml', 'rate_hike': 'mky/demo/model.yml',
       'velocity': 'cases/velocity/model.yml', 'us_quarterly': 'proof/models/us_discrete.yml',
       'euro_panel': 'proof/models/euro_panel.yml', 'us_annual': 'US national income, annual', 'sim': 'Model SIM', 'goodwin': 'Goodwin cycle', 'credit_economy': 'Credit economy'}
NOW = 'now'
WIDE, WINDOW = 1600, (1400, 850)                        # pixels across in a picture for the chat, and the window a bookmark is made for
GREY, GREEN, RED = (110, 110, 110), (20, 120, 60), (214, 60, 40)
ENGINE, PYTHON = ROOT / 'test-engine', '/opt/homebrew/bin/python3'      # Minsky 3.34.2, and the Python it was made for


def stop(text):
    raise SystemExit(text)


# ── Versions ────────────────────────────────────────────────────────────────

def git(*args):
    p = subprocess.run(['git', '-C', str(ROOT), *args], capture_output=True, text=True)
    return p.stdout if p.returncode == 0 else None


def content(ref, path):
    """A file of the minsky folder as it is now or was at a commit; None if it was not there."""
    if ref == NOW:
        return (ROOT / path).read_text(encoding='utf-8') if (ROOT / path).exists() else None
    return git('show', f'{ref}:./{path}')


def model_at(ref, name):
    """The model.yml of a model at a commit, or as it is now; None if it was not there."""
    if ref == NOW or git('ls-tree', ref, './models/'):
        return content(ref, f'models/{name}.yml') or content(ref, f'models/unit/{name}.yml')
    if name not in WAS:
        return None
    return content(ref, WAS[name]) if WAS[name].endswith('.yml') else printed(content(ref, 'mky/GUIDE.md')).get(WAS[name])


def printed(guide):
    """{name: text} of every complete model printed in the guide."""
    texts = re.findall(r'```yaml\n(.*?)```', guide or '', re.S)
    return {spec['name']: t for t in texts if isinstance(spec := yaml.safe_load(t), dict) and 'name' in spec and 'type' in spec}


def named(ref):
    return textwrap.shorten(title_of(ref), 90, placeholder=' ...')


def title_of(ref):
    return 'files as they are now' if ref == NOW else (git('log', '-1', '--format=%h  %s', ref) or stop(f'{ref} is not a commit')).strip()


LOADED = {}


def compiler(text):
    key = 'mky_' + hashlib.md5(text.encode()).hexdigest()[:10]
    if key not in LOADED:
        LOADED[key] = sys.modules[key] = types.ModuleType(key)
        exec(compile(text, key + '.py', 'exec'), LOADED[key].__dict__)
    return LOADED[key]


# ── Minsky ──────────────────────────────────────────────────────────────────

MINSKY = '''
import json, sys
sys.path.insert(0, sys.argv[1])
from pyminsky import minsky
folder = sys.argv[2]
ask = json.load(open(folder + "/ask.json"))
minsky.defaultFont("")                       # the font the app uses until someone picks another
minsky.load(folder + "/model.mky")
minsky.reset()
model, out = minsky.model, {"stop": "", "path": [], "plots": []}
items = [model.items[k] for k in range(len(model.items))]
def draw(k, kind, name):
    path = "%s/picture%d.png" % (folder, k)
    if kind == "tab":
        tabs = {t.name(): t for t in (minsky.publicationTabs[i] for i in range(len(minsky.publicationTabs)))}
        tabs[name].renderToPNG(path)
    elif kind == "view":                     # the window as it is after a click on the bookmark
        names = [b["name"] for b in model.bookmarks._properties()]
        model.gotoBookmark(next(i for i, n in enumerate(names) if n.lstrip("0123456789").lstrip() == name))
        minsky.canvas.renderToPNGCropped(path, {"left": 0, "top": 0, "zoom": 1.0, "width": ask["window"][0], "height": ask["window"][1]})
    else:
        model.setZoom(1)
        across = max(i.right() for i in items) - min(i.left() for i in items)
        model.setZoom(max(0.25, min(1, ask["wide"] / (across + 200))))
        minsky.renderCanvasToPNG(path)
after = ("tab", "canvas after a run")
for k, (kind, name) in enumerate(ask["pictures"]):
    if kind not in after:
        draw(k, kind, name)
if ask["plots"] or any(kind in after for kind, _ in ask["pictures"]):
    minsky.running(True)
    end, path, due, n, mark = minsky.tmax(), out["path"], 0, 0, minsky.t()
    names = [n for n in minsky.variableValues.keys() if not n.startswith("constant:")] if ask["plots"] else []
    def note():
        path.append([minsky.t(), {n: minsky.variableValues[n].value() for n in names}])
    note()
    try:
        while minsky.running() and minsky.t() < end:
            minsky.step()
            n += 1
            if n % 500 == 0:                 # beside a blowup the steps shrink to almost nothing, and the app seems to hang
                if minsky.t() - mark < 1e-4 * end:
                    out["stop"] = "Minsky gets stuck at t = %.4g: its steps shrink to almost nothing" % minsky.t()
                    break
                mark = minsky.t()
            if minsky.t() >= due:
                note(); due = minsky.t() + end / 200
    except RuntimeError as e:
        out["stop"] = "Minsky stops at t = %.4g" % minsky.t()
    if not out["stop"]:
        note()
    for p in items if ask["plots"] else []:
        if p.classType() == "PlotWidget":
            p.renderToPNG("%s/plot%d.png" % (folder, len(out["plots"])))
            out["plots"].append(p.title())
    for k, (kind, name) in enumerate(ask["pictures"]):
        if kind in after:
            draw(k, kind, name)
json.dump(out, open(folder + "/out.json", "w"))
'''


def need_engine():
    if not (ENGINE / 'pyminsky.so').exists():
        stop(f'{ENGINE} has no pyminsky.so. The pictures come from Minsky itself, and ../README.md says how to make it')


def minsky(text, pictures=(), plots=False, wide=WIDE):
    """
    Open a .mky in Minsky, in a process of its own. pictures lists what to export, as (kind, name): 'canvas' and 'view' (what a bookmark
    shows) as the file opens, 'tab' and 'canvas after a run' at the end of its run. plots adds every plot, and the values on the way.
    Returns {pictures: {(kind, name): png}, plots: [[title, png]], path, stop}; stop says where a run broke off.
    """
    with tempfile.TemporaryDirectory() as folder:
        folder = Path(folder)
        (folder / 'model.mky').write_text(text, encoding='utf-8')
        (folder / 'ask.json').write_text(json.dumps({'pictures': list(pictures), 'plots': plots, 'wide': wide, 'window': WINDOW}), encoding='utf-8')
        p = subprocess.run([PYTHON, '-c', MINSKY, str(ENGINE), str(folder)], capture_output=True, text=True)
        if p.returncode:
            raise RuntimeError(f'Minsky could not open or draw the model:\n{p.stderr[-1500:]}')
        out = json.loads((folder / 'out.json').read_text(encoding='utf-8'))
        out['plots'] = [[t, (folder / f'plot{i}.png').read_bytes()] for i, t in enumerate(out['plots'])]
        out['pictures'] = {tuple(x): (folder / f'picture{i}.png').read_bytes() for i, x in enumerate(pictures)}
    return out


def on_white(data):
    """A picture from Minsky, which leaves the background clear."""
    picture = Image.open(io.BytesIO(data)).convert('RGBA')
    page = Image.new('RGB', picture.size, 'white')
    page.paste(picture, (0, 0), picture)
    return page


# ── One model, two versions ─────────────────────────────────────────────────

class Side:
    """A model as one version of the compiler builds and runs it."""

    def __init__(self, code, text, files):
        self.mky, self.files = compiler(code), files
        self.spec = yaml.safe_load(text)
        self.built = self.mky.build(self.spec, files)
        self.model = self.mky.Model(self.spec, files)
        root = ET.fromstring(self.built)
        for e in root.iter():
            e.tag = e.tag.split('}')[-1]
        self.views = [re.sub(r'^\d+ ', '', b.findtext('name')) for b in root.iterfind('bookmarks/Bookmark')][1:]
        self.tabs = [t['title'] for t in getattr(self.model, 'canvas', {}).get('tabs') or []]
        items = [(float(i.findtext('x')), float(i.findtext('y'))) for i in root.iterfind('items/Item')]
        self.items = len(items)
        self.size = tuple(round(max(v) - min(v)) for v in zip(*items))

    def runs(self):
        """{scenario: result}, or {'': result} for a model without scenarios."""
        if not hasattr(self, '_runs'):
            self._runs = self.mky.compare(self.spec, files=self.files) if self.spec.get('scenarios') else {'': self.mky.run(self.spec, files=self.files)}
        return self._runs

    def report(self):
        if 'verify' not in vars(self.mky):
            return {'ok': None, 'errors': [], 'warnings': self.mky.check(self.spec, self.files), 'expect': []}
        return self.mky.verify(self.spec, self.files)


def moved(a, b):
    """The share of 24-pixel squares that differ between two pictures, and boxes round them; no boxes if the pictures have other sizes."""
    if a.size != b.size:
        w, h = max(a.width, b.width), max(a.height, b.height)
        a, b = [Image.new('RGB', (w, h), 'white') if p.size != (w, h) else p for p in (a, b)], [a, b]
        for sheet, p in zip(a, b):
            sheet.paste(p, (0, 0)) if sheet is not p else None
        share, _ = moved(*a)
        return max(share, 1e-6), []
    x, y = np.asarray(a, dtype=int), np.asarray(b, dtype=int)
    h, w = -(-x.shape[0] // 24), -(-x.shape[1] // 24)
    diff = np.zeros((h * 24, w * 24), bool)
    diff[:x.shape[0], :x.shape[1]] = abs(x - y).max(axis=2) > 40
    cells = diff.reshape(h, 24, w, 24).any(axis=(1, 3))
    ink = np.zeros((h * 24, w * 24), bool)
    ink[:x.shape[0], :x.shape[1]] = (np.minimum(x, y).min(axis=2) < 200)
    filled = ink.reshape(h, 24, w, 24).any(axis=(1, 3))
    share = cells.sum() / max(1, filled.sum())
    boxes, left = [], {(int(r), int(c)) for r, c in zip(*np.nonzero(cells))}
    while left:
        group, todo = [], [left.pop()]
        while todo:
            r, c = todo.pop()
            group.append((r, c))
            near = {(r + i, c + j) for i in range(-2, 3) for j in range(-2, 3)} & left
            left -= near
            todo += near
        rows, cols = zip(*group)
        boxes.append((min(cols) * 24 - 4, min(rows) * 24 - 4, max(cols) * 24 + 28, max(rows) * 24 + 28))
    apart = []                                          # boxes that overlap become one
    while boxes:
        b = boxes.pop()
        hit = next((o for o in boxes + apart if b[0] < o[2] and o[0] < b[2] and b[1] < o[3] and o[1] < b[3]), None)
        if hit:
            (boxes if hit in boxes else apart).remove(hit)
            boxes.append((min(b[0], hit[0]), min(b[1], hit[1]), max(b[2], hit[2]), max(b[3], hit[3])))
        else:
            apart.append(b)
    covered = sum((b[2] - b[0]) * (b[3] - b[1]) for b in apart) / (a.width * a.height)
    return share, apart if covered < 0.5 else []        # boxes round most of the picture point at nothing


def font(size):
    return ImageFont.load_default(size)


def sheet(title, rows):
    """Pictures under one another, or beside one another if they are tall; each as (heading, color, picture)."""
    pictures = [p for *_, p in rows]
    across = len(rows) > 1 and all(p.width < 0.8 * p.height for p in pictures)
    room = WIDE // len(rows) - 12 if across else WIDE
    small = [p.resize((max(1, round(p.width * k)), max(1, round(p.height * k))), Image.LANCZOS) if (k := min(1, room / p.width)) < 1 else p for p in pictures]
    width = sum(p.width + 12 for p in small) if across else max(p.width for p in small)
    width = max(width, 900)
    height = 44 + (max(p.height for p in small) + 40 if across else sum(p.height + 48 for p in small))
    out, x, y = Image.new('RGB', (width, height), 'white'), 0, 44
    pen = ImageDraw.Draw(out)
    pen.text((10, 8), title, fill='black', font=font(24))
    for (heading, color, _), p in zip(rows, small):
        w = p.width if across else width
        pen.rectangle((x, y, x + w, y + 30), fill=color)
        pen.text((x + 10, y + 5), heading, fill='white', font=font(17))
        out.paste(p, (x, y + 34))
        x, y = (x + p.width + 12, y) if across else (x, y + p.height + 48)
    return out


def outlined(picture, boxes):
    out = picture.copy()
    pen = ImageDraw.Draw(out)
    for b in boxes:
        pen.rectangle(b, outline=RED, width=2)
    return out


def results(a, b):
    """The variables whose paths differ most between two sets of runs, as (scenario, name, largest difference relative to its size)."""
    out = []
    for case in a.keys() & b.keys():
        x, y = a[case], b[case]
        for n in x.keys() & y.keys() - {'t'}:
            u, v = np.array(x[n], float), np.array(y[n], float)
            if len(x['t']) != len(y['t']):
                v = np.interp(x['t'], y['t'], v)
            gap = np.nanmax(abs(u - v)) if np.isfinite(u - v).any() else 0
            size = max(np.nanmax(abs(u)) if np.isfinite(u).any() else 0, 1e-12)
            if gap > 1e-6 * size:
                out.append((case, n, gap / size))
    return sorted(out, key=lambda r: -r[2])


def facts(side, report):
    held = sum(x['holds'] is True for x in report['expect'])
    return {'verify': {True: 'ok', False: 'FAILS', None: 'none yet'}[report['ok']], 'claims': f"{held}/{len(report['expect'])}", 'warnings': len(report['warnings']),
            'loops': len(getattr(side.model, 'loops', [])), 'items': side.items, 'canvas': f'{side.size[0]} x {side.size[1]}'}


def told(work, name, *args):
    """Run work in a process of its own. An error of a loaded compiler means nothing outside that process, so it leaves as text."""
    try:
        return work(name, *args)
    except Exception:
        raise RuntimeError(f'{name}\n{traceback.format_exc()}') from None


def job(name, codes, texts, files, labels, folder, every):
    """Everything about one model in both versions, with its pictures saved. Runs in a process of its own."""
    begin = time.time()
    out = {'name': name, 'notes': [], 'pictures': [], 'facts': [None, None]}
    if texts[0] == texts[1] and codes[0] == codes[1]:
        return {**out, 'same': True}
    sides = []
    for k in (0, 1):
        if texts[k] is None:
            out['notes'].append(f'not there {("before", "after")[k]}')
            sides.append(None)
            continue
        try:
            sides.append(Side(codes[k], texts[k], files))
        except Exception as e:
            out['notes'].append(f'does not build {("before", "after")[k]}: {str(e)[:300]}')
            sides.append(None)
    reports = [s and s.report() for s in sides]
    out['facts'] = [s and facts(s, r) for s, r in zip(sides, reports)]
    out['ok'] = bool(sides[1]) and reports[1]['ok'] is True
    if sides[1]:
        out['notes'] += [f'after: {p}' for p in reports[1]['errors']]
        out['notes'] += [f"after, claim fails: {x['says'] or x['what']} ({x['what']} is {x['value'] if isinstance(x['value'], str) else format(x['value'], '.4g')}, wanted {x['wanted']})" for x in reports[1]['expect'] if x['holds'] is False]
        out['notes'] += [f'after, {x}' for x in reports[1].get('untested', [])]
        old = reports[0]['warnings'] if sides[0] else []
        out['notes'] += [f'new warning: {w}' for w in reports[1]['warnings'] if w not in old and w not in reports[1].get('untested', [])]
    runs = [False, False]
    for k, s in enumerate(sides):
        if s:
            try:
                runs[k] = bool(s.runs())
            except s.mky.MkyError as e:
                out['notes'].append(f'does not run {("before", "after")[k]}: {str(e)[:300]}')
                out['ok'] = out['ok'] and k == 0
    if all(sides):
        if texts[0] != texts[1]:
            keys = [k for k in {**sides[0].spec, **sides[1].spec} if sides[0].spec.get(k) != sides[1].spec.get(k)]
            out['notes'].append('model.yml changed: ' + (', '.join(keys) or 'only its layout or comments'))
    if all(runs):
        first, last = [{n for r in s.runs().values() for n in r} - {'t'} for s in sides]
        for what, names in (('new', last - first), ('gone', first - last)):
            if names:
                out['notes'].append(f"{what} variables: {', '.join(sorted(names)[:12])}" + (f' and {len(names) - 12} more' if len(names) > 12 else ''))
        gaps = results(sides[0].runs(), sides[1].runs())
        out['notes'].append('results changed: ' + ', '.join(f"{n} by {g:.2g} of its size{f' in {c}' if c else ''}" for c, n, g in gaps[:4]) + (f' and {len(gaps) - 4} more' if len(gaps) > 4 else '')
                            if gaps else 'results the same' if first & last else 'no variable in common, so no results to compare')
    if all(sides) and sides[0].built == sides[1].built:
        out['notes'].append('both versions build the same file')
        return {**out, 'seconds': round(time.time() - begin, 1)}
    pages = [('canvas', None)]
    tabs = [x for s in sides if s for x in s.tabs]
    pages += [('tab', n) for n in dict.fromkeys(tabs)]
    pages += [('view', n) for n in dict.fromkeys(x for s in sides if s for x in s.views) if n != 'Whole model']
    wanted = [[(kind, n) for kind, n in pages if s and (kind == 'canvas' or kind == 'view' and n in s.views or kind == 'tab' and n in s.tabs)] for s in sides]
    with ThreadPoolExecutor() as both:
        drawn = list(both.map(lambda s, w: minsky(s.built, w) if s else {'pictures': {}, 'stop': ''}, sides, wanted))
    if drawn[0]['stop'] != drawn[1]['stop']:
        out['notes'] += [f"{label}: {d['stop'] or 'Minsky runs to the end'}" for label, s, d in zip(('before', 'after'), sides, drawn) if s]
    for kind, page in pages:
        a, b = (on_white(d['pictures'][kind, page]) if (kind, page) in d['pictures'] else None for d in drawn)
        share, boxes = moved(a, b) if a and b else (1, [])
        if share == 0 or not (a or b):
            continue
        rows = [(f'BEFORE   {labels[0]}', GREY, a)] * bool(a) + [(f'AFTER   {labels[1]}', GREEN, outlined(b, boxes) if b else None)] * bool(b)
        what = {'canvas': 'whole canvas', 'tab': f'{page} tab after a run', 'view': page}[kind]
        path = Path(folder) / f"{name}--{re.sub(r'[^a-z0-9]+', '-', what.lower()).strip('-')}.png"
        sheet(f'{name}: {what}' + ('' if a and b else '  (new)' if b else '  (gone)'), rows).save(path)
        out['pictures'].append((kind, what, round(float(share), 3), str(path)))
    views = sorted((p for p in out['pictures'] if p[0] == 'view'), key=lambda p: -p[2])
    out['pictures'] = [p for p in out['pictures'] if p[0] != 'view'] + (views if every else views[:2])
    return {**out, 'seconds': round(time.time() - begin, 1)}


# ── Comparing ───────────────────────────────────────────────────────────────

def table(head, rows):
    widths = [max(len(str(r[i])) for r in [head, *rows]) for i in range(len(head))]
    for r in [head, ['-' * w for w in widths], *rows]:
        print('  '.join(str(c).ljust(w) for c, w in zip(r, widths)).rstrip())


def compare(kind, models, codes, files, labels, every, extra=()):
    """models is {name: (yml before, yml after)}. extra holds long commands as (name, command, folder), run alongside."""
    need_engine()
    folder = OUT / f'{time.strftime("%m%d-%H%M%S")}-{kind}'
    folder.mkdir(parents=True)
    print(f'before  {labels[0]}\nafter   {labels[1]}\n', flush=True)
    begin, said, done = time.time(), time.time(), []
    side_jobs = [(n, subprocess.Popen(c, cwd=d, stdout=open(folder / f'{n}.txt', 'w'), stderr=subprocess.STDOUT)) for n, c, d in extra]
    with ProcessPoolExecutor() as pool:
        jobs = {pool.submit(told, job, n, codes, t, files, labels, str(folder), every): n for n, t in models.items()}
        waiting = set(jobs)
        while waiting or any(p.poll() is None for _, p in side_jobs):
            for f in [f for f in waiting if f.done()]:
                waiting.remove(f)
                try:
                    done.append(f.result())
                except (SystemExit, RuntimeError) as e:
                    for _, p in side_jobs:
                        p.kill()
                    pool.shutdown(cancel_futures=True)
                    stop(str(e))
                print(f"  {len(done)}/{len(jobs)}  {jobs[f]}  {'nothing to compare' if done[-1].get('same') else str(done[-1]['seconds']) + ' s'}", flush=True)
            if time.time() - said > 5:
                said = time.time()
                left = [jobs[f] for f in waiting] + [n for n, p in side_jobs if p.poll() is None]
                print(f'  {said - begin:.0f} s, still working on {", ".join(left)}', flush=True)
            time.sleep(0.1)
    order = list(models)
    done.sort(key=lambda r: order.index(r['name']))
    rows = []
    for r in done:
        if r.get('same'):
            rows.append([r['name'], *['same'] * 6])
            continue
        a, b = r['facts']
        rows.append([r['name'], *[(f'{a[k]} -> {b[k]}' if a[k] != b[k] else a[k]) if a and b else (f'- -> {b[k]}' if b else f'{a[k]} -> -' if a else '-')
                                  for k in ('verify', 'claims', 'warnings', 'loops', 'items', 'canvas')]])
    print()
    table(['model', 'verify', 'claims', 'warnings', 'loops', 'items', 'canvas'], rows)
    print()
    for r in done:
        for n in r['notes']:
            print(f"{r['name']}: {n}")
    bad = [r['name'] for r in done if not r.get('same') and not r['ok']]
    for n, p in side_jobs:
        text = (folder / f'{n}.txt').read_text()
        print(f"\n{n}: {'passed' if p.returncode == 0 else 'FAILED'}. {text.strip().splitlines()[-1] if text.strip() else ''}")
        if p.returncode:
            bad.append(n)
            print('\n'.join(re.findall(r'^(?:FAIL|ERROR|.*FAIL ).*', text, re.M)[:20]) + f'\n  all of it: {folder / f"{n}.txt"}')
    changed = [r for r in done if r['pictures']]
    print(f"\n{len(changed)} of {len(done)} models look different.\n" if changed else '\nNo picture changed.\n')
    for r in changed:
        for _, what, share, path in r['pictures']:
            print(f'![{r["name"]}: {what}, {min(share, 1):.0%} of it changed]({path})')
    print(f'\n{time.time() - begin:.0f} s, {"all well" if not bad else "look at " + ", ".join(bad)}')
    return 1 if bad else 0


def versions(before, after):
    codes = tuple(content(r, 'mky/mky.py') for r in (before, after))
    if None in codes:
        stop(f'there is no mky.py in {(before, after)[codes.index(None)]}')
    return codes, [named(before), named(after)]


def quick(before='HEAD', after=NOW, models=None, same_models=False):
    unknown = [m for m in models or [] if m not in MODELS]
    if unknown:
        stop(f"no model called {', '.join(unknown)}; there are {', '.join(MODELS)}")
    codes, labels = versions(before, after)
    chosen = {n: tuple(model_at(r, n) for r in ((after, after) if same_models else (before, after))) for n in models or LARGE}
    return compare('quick', chosen, codes, series(), labels, False)


def series():
    return {p.name: p.read_text(encoding='utf-8') for p in (ROOT / 'models/data').glob('*.csv')}


def full(before='HEAD', after=NOW):
    codes, labels = versions(before, after)
    models = {n: (model_at(before, n), model_at(after, n)) for n in MODELS}
    uv = ['uv', 'run', '--python', '/opt/homebrew/bin/python3', '--with']
    extra = [('tests', [*uv, 'scipy,pyyaml,numpy', 'python', '-m', 'unittest', 'discover', 'mky'], ROOT),
             ('proof', ['uv', 'run', '--with', 'numpy,scipy,statsmodels,pandas,pyyaml', 'python', 'proof.py', 'all'], ROOT / 'proof')] if after == NOW else []
    return compare('full', models, codes, series(), labels, True, extra)


def pair(before, after):
    texts = [Path(p).read_text(encoding='utf-8') for p in (before, after)]
    code = content(NOW, 'mky/mky.py')
    files = {**series(), **{p.name: p.read_text(encoding='utf-8') for x in (before, after) for p in Path(x).parent.glob('*.csv')}}
    return compare('pair', {Path(after).stem: tuple(texts)}, (code, code), files, [str(before), str(after)], True)


# ── Asking fresh agents ─────────────────────────────────────────────────────

PROMPT = '''Work only in the folder {folder}
Do not open, list or search anything outside it, and do not open mky.py: GUIDE.md is all you need to read. Its start says which sections you can skip.

Answer the question in question.md by building a model with mky.py.

- Every time you are about to call verify, first save the model as try_1.yml, then try_2.yml, and so on. Never change an earlier one.
- Look at the canvas with render before you finish.
- When you are done, leave model.yml, model.mky and answer.md. In answer.md, answer the question in at most 200 words for someone who
  has not seen the model, and say for which settings the answer would be different.
- At the end of answer.md, under the heading Friction, list what in the guide was missing, wrong or slowed you down.

Run Python with: uv run --python 3.12 --with scipy,pyyaml,numpy python'''


def questions():
    return yaml.safe_load((HERE / 'questions.yml').read_text(encoding='utf-8'))


def ask(question, before='HEAD', after=NOW, tries=3):
    known = questions()
    if question not in known:
        stop(f"no question called {question}; there are {', '.join(known)}")
    folder = RUNS / f'{time.strftime("%m%d-%H%M")}-{question}'
    if folder.exists():
        stop(f'{folder} is there already')
    prompts = []
    for side, ref in (('before', before), ('after', after)):
        pieces = {n: content(ref, f'mky/{n}') or stop(f'there is no {n} in {ref}') for n in ('mky.py', 'GUIDE.md')}
        for k in range(1, tries + 1):
            place = folder / side / str(k)
            place.mkdir(parents=True)
            for n, text in {**pieces, 'question.md': known[question]['ask'] + '\n'}.items():
                (place / n).write_text(text, encoding='utf-8')
            prompts.append(PROMPT.format(folder=place))
    (folder / 'versions.json').write_text(json.dumps({'question': question, 'before': named(before), 'after': named(after)}, indent=1), encoding='utf-8')
    print(f'{len(prompts)} folders in {folder}\nGive each prompt to an agent that has seen nothing of this conversation:\n')
    print('\n\n----\n\n'.join(prompts))
    print(f'\nThen: qa.py score {folder}')
    return 0


def answer(place, code):
    """What can be counted about one answer, and its picture. Runs in a process of its own."""
    place = Path(place)
    if not (place / 'model.yml').exists():
        return {'missing': True}
    mky = compiler(code)
    first = sorted(place.glob('try_*.yml'), key=lambda p: int(re.search(r'\d+', p.stem)[0]))
    out = {'tries': len(first), 'first': '-'}
    if first:
        out['first'] = 'ok' if mky.verify(yaml.safe_load(first[0].read_text(encoding='utf-8')))['ok'] else 'fails'
    try:
        side = Side(code, (place / 'model.yml').read_text(encoding='utf-8'), {})
    except mky.MkyError as e:
        return {**out, 'error': str(e)[:300]}
    s, m, report = side.spec, side.model, side.report()
    low = lambda n, k: m.params[n]['range'][k] if m.params[n]['range'] else m.params[n]['value'] * (0, 2)[k]
    vary = {}
    for n, p in m.params.items():                       # every setting moves by up to a quarter, inside its own range
        if n in s['parameters'] and p['value'] and 'series' not in p and n not in m.selectors and n not in m.bases:
            a, b = sorted((0.75 * p['value'], 1.25 * p['value']))
            a, b = max(a, min(low(n, 0), p['value'])), min(b, max(low(n, 1), p['value']))
            if a < b:
                vary[n] = (a, b)
    survives = '-'
    if report['expect'] and vary:
        tested = mky.stress(s, vary, cases=60)
        survives = f"{sum(x['held'] for x in tested) / (60 * len(tested)):.0%}"
    out.update(facts(side, report), tables=len(m.tables), equations=len(s.get('equations') or {}), cycle_plots=sum(bool(p['x']) for p in m.plots),
               explained=sum(bool(x.get('says')) for x in m.chosen), scenarios=len(s.get('scenarios') or {}), survives=survives)
    for (kind, _), data in minsky(side.built, [('canvas', None), *(('tab', n) for n in side.tabs[:1])])['pictures'].items():
        on_white(data).save(place / f"{'canvas' if kind == 'canvas' else 'dashboard'}.png")
    return out


def score(folder):
    folder = Path(folder).resolve()
    if not (folder / 'versions.json').exists():
        stop(f'{folder} was not made by qa.py ask')
    about, code = json.loads((folder / 'versions.json').read_text()), content(NOW, 'mky/mky.py')
    places = [p for side in ('before', 'after') for p in sorted((folder / side).iterdir()) if p.is_dir()]
    got = {}
    with ProcessPoolExecutor() as pool:                 # judged with today's compiler, so that both sides meet the same checks
        jobs = {pool.submit(told, answer, str(p), code): p for p in places}
        for f in as_completed(jobs):
            got[jobs[f]] = f.result()
            print(f'  {len(got)}/{len(places)}  {jobs[f].relative_to(folder)}', flush=True)
    print(f"\nbefore  {about['before']}\nafter   {about['after']}\n")
    keys = ('first', 'tries', 'verify', 'claims', 'survives', 'tables', 'equations', 'loops', 'explained', 'cycle_plots', 'scenarios', 'canvas')
    table(['answer', *(k.replace('_', ' ') for k in keys)], [[str(p.relative_to(folder)), *(['no model.yml', *'-' * (len(keys) - 1)] if got[p].get('missing') else [got[p].get(k, '-') for k in keys])] for p in places])
    print('\nfirst: did its first version pass verify. survives: how often its claims held in 60 cases with every setting moved by up to a quarter.')
    for p in places:
        if got[p].get('error'):
            print(f"{p.relative_to(folder)}: {got[p]['error']}")
    print(f"\nRead every answer.md and compare them on:\n" + '\n'.join(f'  - {x}' for x in questions()[about['question']]['look_for']) + '\n')
    for kind, what in (('canvas', 'the canvas'), ('dashboard', 'the dashboard after a run')):
        rows = [(f'{p.parent.name.upper()} {p.name}', GREY if p.parent.name == 'before' else GREEN, Image.open(p / f'{kind}.png').convert('RGB')) for p in places if (p / f'{kind}.png').exists()]
        if rows:
            path = folder / f'{kind}.png'
            sheet(f"{about['question']}: {what}", rows).save(path)
            print(f"![{about['question']}: {what}, before and after]({path})")
    return 0


# ── Menu and commands ───────────────────────────────────────────────────────

def line(text, default=''):
    return input(f'{text}{f" [{default}]" if default else ""}: ').strip() or default


def interactive():
    while True:
        print('\nModel QA\n  1  Quick: the large models, before and after\n  2  Full: every model and page, the tests and the proof\n'
              '  3  Two versions of one model\n  4  Prepare a question for fresh agents\n  5  Score their answers\n  q  Quit')
        pick = input('> ').strip().lower()
        if pick in ('q', ''):
            return 0
        try:
            if pick in ('1', '2'):
                more = {'before': line('Commit to compare with', 'HEAD'), 'after': line('Commit after, or now', NOW)}
                if pick == '1':
                    quick(models=line(f"Models, from {', '.join(MODELS)}", ' '.join(LARGE)).replace(',', ' ').split(),
                          same_models=line('Give both compilers the later model.yml, y or n', 'n') == 'y', **more)
                else:
                    full(**more)
            elif pick == '3':
                pair(line('model.yml before'), line('model.yml after'))
            elif pick == '4':
                known = questions()
                for n, q in known.items():
                    print(f"  {n}: {q['tests']}")
                ask(line('Question', next(iter(known))), line('Commit before', 'HEAD'), line('Commit after, or now', NOW), int(line('Agents on each side', '3')))
            elif pick == '5':
                made = sorted(p for p in RUNS.glob('*') if p.is_dir())
                for p in made:
                    print(f'  {p}')
                score(line('Folder', str(made[-1]) if made else ''))
            else:
                print('Pick a number from the list.')
        except SystemExit as e:
            print(e)


def main():
    if len(sys.argv) == 1:
        return interactive()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='command', required=True)
    for name in ('quick', 'full', 'ask'):
        p = sub.add_parser(name)
        if name == 'ask':
            p.add_argument('question')
            p.add_argument('--tries', type=int, default=3, help='agents on each side')
        p.add_argument('--before', default='HEAD', help='a commit; the last one if left out')
        p.add_argument('--after', default=NOW, help='a commit; the files as they are now if left out')
        if name == 'quick':
            p.add_argument('--models', nargs='+', help='the large models if left out')
            p.add_argument('--same-models', action='store_true', help='give both compilers the later model.yml, so that only the compiler differs')
    p = sub.add_parser('pair')
    p.add_argument('before')
    p.add_argument('after')
    p = sub.add_parser('score')
    p.add_argument('folder')
    a = vars(ap.parse_args())
    return globals()[a.pop('command')](**a)


if __name__ == '__main__':
    sys.exit(main())
