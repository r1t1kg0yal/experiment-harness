"""
Tests for mky.py. From the folder above:
uv run --python /opt/homebrew/bin/python3 --with scipy,pyyaml,numpy python -m unittest discover mky

Complete models in GUIDE.md are compiled, run in real Minsky through pyminsky,
and compared with a separate integration of the same equations. The compiler
itself never uses Minsky; only these tests do.
"""
import ast
import copy
import html
import inspect
import itertools
import json
import math
import re
import shlex
import string
import struct
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from unittest import mock
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import yaml

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import mky  # noqa: E402

TEXT = (HERE / 'GUIDE.md').read_text(encoding='utf-8')
BLOCKS = [yaml.safe_load(b) for b in re.findall(r'```yaml\n(.*?)```', TEXT, re.S)]
MODELS = {b['name']: b for b in BLOCKS if 'name' in b and 'type' in b}
KEPT = HERE.parent / 'models'
LARGE, UNIT = ({p.stem: p for p in folder.glob('*.yml')} for folder in (KEPT, KEPT / 'unit'))      # one economic question each, and one part of the compiler each
PLACES = {**LARGE, **UNIT}
CORE = ('boxes', 'credit_crunch', 'debt_boom', 'dollar_debt', 'doom_loop', 'housing', 'rate_hike', 'shadow_banks', 'wealth_classes')      # the drawing and the shape of their paths are tested closely
FILES = {p.name: p.read_text(encoding='utf-8') for p in (KEPT / 'data').glob('*.csv')}


def kept(name):
    return yaml.safe_load(PLACES[name].read_text(encoding='utf-8'))


SIM, US = MODELS['Model SIM'], MODELS['US national income, annual']
BANK = MODELS['Credit economy']
GOODWIN = MODELS['Goodwin cycle']
VERSIONS = {'3.34.2': 'test-engine', '3.18.0': '/Applications/ravel.app/Contents/Resources/build', '3.3.1': 'engine-3.3.1'}      # their own calculations and drawing
TABS_RIGHT = ('3.34.2', '3.18.0')          # Minsky 3.3 shrinks what is on a tab with the zoom of the canvas, and has no lines that mark a date

RUN = '''
import json, sys
sys.path.insert(0, sys.argv[1])
from pyminsky import minsky
minsky.load(sys.argv[2])
minsky.dimensionalAnalysis()       # the app does this on every run and reset
minsky.epsRel(1e-8); minsky.epsAbs(1e-8); minsky.running(True); minsky.reset()
while minsky.t() < float(sys.argv[3]):
    minsky.step()
print("RESULT" + json.dumps([minsky.t(), {k: minsky.variableValues[k].value() for k in minsky.variableValues.keys()}]))
'''

PORTS = '''
import json, math, sys
import xml.etree.ElementTree as ET
sys.path.insert(0, sys.argv[1])
from pyminsky import minsky
minsky.load(sys.argv[2])
minsky.renderCanvasToPNG(sys.argv[3])        # sizes are only known once drawn
placed = [minsky.model.items[k] for k in range(len(minsky.model.items))]
placed = {(i.classType().split(":")[0], round(i.x()), round(i.y())): i for i in placed}
root, ns, ports, gaps = ET.parse(sys.argv[2]).getroot(), "{http://minsky.sf.net/minsky}", {}, []
for i in root.find(ns + "items"):
    kind = i.findtext(ns + "type").split(":")[0]
    item = placed.get((kind, round(float(i.findtext(ns + "x"))), round(float(i.findtext(ns + "y")))))
    for k, p in enumerate(i.find(ns + "ports")):
        if item is not None and not (kind == "IntOp" and k == 0):  # an integral shares its first port with its variable
            ports[p.text] = item.portX(k), item.portY(k)
for w in root.find(ns + "wires"):
    c = [float(x.text) for x in w.iterfind(ns + "coords/" + ns + "float")]
    for tag, at in (("from", c[:2]), ("to", c[-2:])) if c else ():
        if w.findtext(ns + tag) in ports:
            gaps.append(math.dist(ports[w.findtext(ns + tag)], at))
print("RESULT" + json.dumps(gaps))
'''

DRAWN = '''
import json, struct, sys
sys.path.insert(0, sys.argv[1])
from pyminsky import minsky
minsky.defaultFont("")                       # the font the app uses until someone picks another
minsky.load(sys.argv[2])
if sys.argv[4:]:
    minsky.epsRel(1e-8); minsky.epsAbs(1e-8); minsky.reset(); minsky.running(True)
    while minsky.t() < float(sys.argv[4]) - 1e-9:
        minsky.step()
minsky.renderCanvasToPNG(sys.argv[3])
items = [minsky.model.items[k] for k in range(len(minsky.model.items))]
print("RESULT" + json.dumps([struct.unpack(">II", open(sys.argv[3], "rb").read()[16:24]), [[i.classType(), i.x(), i.y(), [[i.portX(k), i.portY(k)] for k in range(i.portsSize())]] for i in items]]))
'''


# One way to box each demo: what a box gives follows from what comes round the loop, so its plot is a curve
BOXES = {'debt_boom': [{'title': 'Investment', 'equations': ['Inv']}, {'title': 'Wage bargaining', 'equations': ['w']}],
         'boxes': ['r_B', {'title': 'Weak banks lend dearly', 'equations': ['Cap', 'r_L']}, {'title': 'Austerity', 'equations': ['Cuts', 'G']}],
         'credit_crunch': [{'title': 'Central bank', 'equations': ['r_P', 'r_L']}, {'title': 'Investment plans', 'equations': ['inv_plan']}],
         'housing': [{'title': 'Lending limit', 'equations': ['Value', 'Limit']}, {'title': 'Builders', 'equations': ['Margin', 'Starts']}],
         'rate_hike': [{'title': 'Wage growth', 'equations': ['g_w']}, {'title': 'Debt finance', 'equations': ['debt_share'], 'plot': 'time'}]}


def in_minsky(text, until, version='3.34.2'):
    """Final time and values, in a process of its own because pyminsky keeps global state."""
    with tempfile.NamedTemporaryFile('w', suffix='.mky', encoding='utf-8') as f:
        f.write(text)
        f.flush()
        p = subprocess.run([sys.executable, '-c', RUN, str(HERE.parent / VERSIONS[version]), f.name, str(until)],
                           capture_output=True, text=True, timeout=120)
    line = next((x for x in p.stdout.splitlines() if x.startswith('RESULT')), None)
    if line is None:
        raise AssertionError(p.stderr[-500:])
    return json.loads(line[6:])


def stop(spec):
    """When to stop a model: a discrete one ends with its last period."""
    m = mky.Model(spec, FILES)
    return m.sim['tmax'] if m.stepped else 30


def integrate(spec, until, steps=20000):
    """Fixed-step Runge-Kutta on the parsed equations, or one step per period if the model is discrete."""
    m = mky.Model(spec, FILES)
    if m.stepped:
        result = mky.run(spec, until=until, files=FILES)
        return {n: v[-1] for n, v in result.items()}
    names, start = list(m.states), m.start()

    def env(t, y):
        e = {**start, **dict(zip(names, y)), None: t}
        for n in m.order:
            e[n] = mky.value(m.eqs[n], e)
        return e

    def slope(t, y):
        e = env(t, y)
        return [mky.value(m.rate(n), e) for n in names]
    y, t, h = [start[n] for n in names], start[None], (until - start[None]) / steps
    for _ in range(steps):
        a = slope(t, y)
        b = slope(t + h / 2, [v + h / 2 * k for v, k in zip(y, a)])
        c = slope(t + h / 2, [v + h / 2 * k for v, k in zip(y, b)])
        d = slope(t + h, [v + h * k for v, k in zip(y, c)])
        y = [v + h / 6 * (p + 2 * q + 2 * r + s) for v, p, q, r, s in zip(y, a, b, c, d)]
        t += h
    return env(until, y)


def with_loops(spec):
    return {**spec, 'canvas': {**(spec.get('canvas') or {}), 'loops': True}}


def changed(spec, f):
    s = copy.deepcopy(spec)
    f(s)
    return s


DOOM = changed(kept('boxes'), lambda s: s['canvas'].pop('boxes'))      # its boxes have tests of their own


def essence(m):
    """What a model means, without defaults that are filled in when it is written."""
    return ({n: p['value'] for n, p in m.params.items()}, m.states, {n: mky.ordered(a) for n, a in m.eqs.items()}, {n: mky.ordered(m.rate(n)) for n in m.states},
            [(t['title'], t['cols'], t['rows']) for t in m.tables], sorted(((p['title'], p['left'], p['right'], p['x']) for p in m.plots), key=lambda p: p[0]))


def choice(command):
    """What to type in the menu for a command."""
    return str([n for n, _ in mky.MENU].index(command) + 1)


class Guide(unittest.TestCase):
    def test_models_compile_without_warnings(self):
        self.assertEqual(len(MODELS), 7)
        for name, spec in MODELS.items():
            with self.subTest(name):
                self.assertEqual(mky.check(spec, FILES), [])

    def test_models_run_in_minsky(self):
        for (name, spec), version in itertools.product(MODELS.items(), VERSIONS):
            with self.subTest(name, minsky=version):
                t, got = in_minsky(mky.build(spec, FILES), stop(spec), version)
                values = sorted(got.values())
                want = integrate(spec, t)
                for n in mky.Model(spec, FILES).info.keys() - mky.Model(spec, FILES).whole:
                    if abs(want[n]) < 1e-9:
                        want[n] = 0
                    near = min(values, key=lambda v: abs(v - want[n]))
                    self.assertAlmostEqual(near / (want[n] or 1), 1 if want[n] else 0, 4, n)

    def test_plots_keep_their_axes_in_every_minsky(self):
        """Minsky 3.3 has room for four lines on each side of a plot and goes by the place of a wire, so a file must always leave room for four."""
        axes = lambda spec: [[[x['variable'] for x in w['ports'].get(side) or []] for side in ('y_left', 'y_right')] + [w['ports'].get('x')] for w in spec['minsky_plots']['widgets']]
        styled = changed(BANK, lambda s: s.pop('canvas') and s['minsky_plots'].update(widgets=[{'title': 'Three', 'markers': ['t_slump', 'r_L'], 'ports': {
            'y_left': [{'variable': 'Loans'}, {'variable': 'Y'}], 'y_right': [{'variable': 'r_L', 'color': '#1f77b4'}]}}]))
        for spec in (GOODWIN, DOOM, BANK, styled):
            text = mky.build(spec)
            for version in VERSIONS:
                with self.subTest(spec['name'], minsky=version):
                    self.assertEqual(axes(mky.read(tabs_in_minsky(text, version)[1])), axes(mky.read(text)))
        plot = next(i for i in mky.parse_xml(mky.build(styled)).iterfind('items/Item') if i.findtext('type') == 'PlotWidget')
        colours = [mky.hex_colour([float(c.findtext(k)) for k in 'rgb']) for c in plot.iterfind('palette/*/colour')]
        self.assertEqual([colours[2], colours[4]], ['#1f77b4'] * 2)             # the right-hand line, by order and by place
        many = changed(BANK, lambda s: s['minsky_plots']['widgets'][0]['ports'].update(y_left=['Loans', 'Y', 'Wages', 'r_L', 'Dep_H']))
        self.assertIn('has 5 lines under y_left', ' '.join(mky.check(many)))

    def test_messages_in_the_guide_are_real(self):
        cases = {
            'which is not defined': lambda s: s['equations'].update(Y={'formula': 'velocity * dep_F'}),
            'algebraic loop': lambda s: s['equations'].update(Wages={'formula': 'Y'}, Y={'formula': 'Wages'}),
            'formula ends early': lambda s: s['equations'].update(Y={'formula': 'Max(Dep_F', '1)': None}),
            'defined more than once': lambda s: s['parameters'].update(Y={'default': 1}),
            'has no derivative and is in no Godley table': lambda s: s['state_variables'].update(X={'initial': 1}),
            'changes differently in': lambda s: s['godley_tables']['tables'][1].update(flows=[{'label': 'Rent', 'entries': {'Dep_F': 'Wages', 'E_F': 'Wages'}}]),
            'so it must be a state variable': lambda s: (s['state_variables'].pop('E_H'), s['equations'].update(E_H='Dep_H')),
            'would both be shown as': lambda s: s['parameters'].update(X={'default': 1, 'minsky_name': 'Y'}),
            'is in two sections': lambda s: s['canvas']['sections'][0].update(equations=['Y']),
            "is not one of the model's": lambda s: s['canvas']['sections'][0].update(equations=['Loans']),
            'needs smooth formulas': lambda s: s['simulation'].update(implicit=True),
            'is a lag': lambda s: s['equations'].update(Y={'formula': 'Dep_F(-1)'}),
            'array models': lambda s: s.update(tensor_variables=[]),
        }
        for message, f in cases.items():
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                mky.build(changed(BANK, f))

    def test_warnings_in_the_guide_are_real(self):
        def flip(s):
            s['godley_tables']['tables'][2]['flows'] = [{'label': 'Gift', 'entries': {'E_H': 'Wages'}}]
        cases = {'does not balance': flip,
                 'opening balances are out by': lambda s: s['state_variables']['E_H'].update(initial=30),
                 'left out, because': lambda s: s.update(chain_config={'default': 'x', 'named_configurations': {'x': {'chains': [['Lend', 'Y']]}}}),
                 'cut off at a comma': lambda s: s['parameters'].update(r_L=yaml.safe_load('{default: 0.05, unit: 1/year, description: a rate, yearly}')),
                 'is not used': lambda s: s['parameters']['r_L'].update(defualt=1)}
        for message, f in cases.items():
            with self.subTest(message):
                self.assertTrue(any(message in w for w in mky.check(changed(BANK, f))))
        for message in ('does not balance', 'opening balances are out by'):         # the file still builds, but it is not to be handed over
            with self.subTest(f'verify: {message}'):
                report = mky.verify(changed(BANK, cases[message]))
                self.assertEqual((report['ok'], len(report['errors'])), (False, 1))
                self.assertIn(message, report['errors'][0])
                self.assertFalse(any(message in w for w in report['warnings']))

    def test_every_other_key_is_reported(self):
        cases = {"parameters.r_L: 'label' is not used": lambda s: s['parameters']['r_L'].update(label='Loan rate'),
                 "'layout' is not used": lambda s: s.update(layout='wide'),
                 "godley_tables: 'enabled' is not used": lambda s: s['godley_tables'].update(enabled=False),
                 "'grid' is not used; put it under options": lambda s: s['minsky_plots']['widgets'][0].update(grid=False)}
        for message, f in cases.items():
            with self.subTest(message):
                self.assertTrue(any(message in w for w in mky.check(changed(BANK, f))))

    def test_models_show_what_they_claim(self):
        printed = {n for n in PLACES if kept(n)['name'] in MODELS and 'expect' not in kept(n)}
        self.assertEqual(printed, {'goodwin', 'sim', 'us_annual'})      # set against results worked out by hand or by others elsewhere in this file
        for name in PLACES.keys() - printed:
            with self.subTest(name):
                report = mky.verify(kept(name), FILES)
                self.assertTrue(report['expect'])
                owed = {'euro_panel': 'NFA_... falls below 0',                  # a country's net claims can be negative
                        # support falls faster as jobs grow in percent, and the Gini only drifts: with other seeds other lines get such a warning
                        'post_growth': 'wages 0.8 falling limit: Pub runs away|wages 0.8 free: Gini runs away'}.get(name)
                owed = [w for w in report['warnings'] if owed and re.match(owed, w)]
                self.assertEqual((report['ok'], report['errors'], report['warnings']), (True, [], owed))

    def test_large_models_have_balance_sheets(self):
        for name in LARGE:
            with self.subTest(name):
                self.assertTrue(kept(name)['godley_tables']['tables'])

    def test_homes_in_the_accounts_are_worth_price_times_number(self):
        got = mky.run(kept('housing'))
        for booked, value in zip(got['Homes'], got['Value']):
            self.assertAlmostEqual(booked / value, 1, 6)

    def test_every_mky_beside_a_model_is_up_to_date(self):
        self.assertEqual({p.with_suffix('') for p in PLACES.values()}, {p.with_suffix('') for p in KEPT.rglob('*.mky')})
        for path in PLACES.values():
            with self.subTest(path.stem):
                self.assertEqual(path.with_suffix('.mky').read_text(encoding='utf-8'), mky.build(kept(path.stem), FILES))

    def test_models_printed_in_the_guide_are_the_ones_we_keep(self):
        files = {kept(p.stem)['name']: p.read_text(encoding='utf-8') for p in PLACES.values()}
        for text in re.findall(r'```yaml\n(.*?)```', TEXT, re.S):
            name = (yaml.safe_load(text) or {}).get('name')
            if name in MODELS and yaml.safe_load(text) == MODELS[name]:
                with self.subTest(name):
                    self.assertEqual(text, files[name])
        self.assertEqual(re.search(r'```csv\n(.*?)```', TEXT, re.S)[1], FILES['us_annual.csv'])

    # The agent reads GUIDE.md and never mky.py, so whatever mky.py accepts or returns has to be in the guide.

    def told(self, what, names):
        self.assertEqual([n for n in names if not re.search(rf'(?<![\w-]){re.escape(n)}(?![\w-])', TEXT)], [], f'{what} missing from GUIDE.md')

    def test_every_function_is_in_the_guide(self):
        table = TEXT[TEXT.index('### Every function'):TEXT.index('What `verify` returns')]
        listed = dict(re.findall(r'^\| `(\w+)\((.*?)\)` \|', table, re.M))
        self.assertLessEqual({n for n in re.findall(r'^    (\w+)\(', mky.__doc__, re.M)}, {*listed})
        for name, shown in listed.items():
            with self.subTest(name):
                for p in inspect.signature(getattr(mky, name)).parameters.values():
                    if p.default is not p.empty and p.name not in ('files', 'progress'):
                        self.assertIn(f'{p.name}={p.default!r}', shown)
        for shared in ('files', 'progress'):
            self.assertIn(f'**`{shared}`:**', table)

    def test_everything_returned_is_in_the_guide(self):
        failed = mky.verify({**BANK, 'expect': [{'steady': 'Y'}, {'measure': 'last Y', 'above': 0, 'until': -1}]})
        fit = mky.estimates(US, FILES)['cons']
        for what, found in {'verify': [failed, *failed['expect']], 'estimates': [fit, fit['coefficients']['b_1']],
                            'loops': mky.loops(BANK), 'layouts': mky.layouts(BANK)}.items():
            self.told(f'{what}: keys', {k for x in found for k in x})
        self.assertLessEqual({'error', 'worst'}, {k for x in failed['expect'] for k in x})
        shaped = mky.verify({**BANK, 'expect': [{'behavior': {'Y': 'settles'}}]})
        self.told('verify: keys for a behavior', {*shaped, *shaped['expect'][0]})
        self.told('shapes', {*mky.SHAPES, 'at rest', 'too short to tell', 'no value'})
        self.told('behavior: keys', {k for s in (BANK, kept('doom_loop'), {**GOODWIN, 'simulation': {'tmax': 8}}) for x in mky.behavior(s).values() for k in x})
        some, none = mky.stress({**small('a * x', a=1), 'expect': [{'measure': 'last x', 'below': 1}, {'measure': 'at 999 x', 'below': 1}]}, {'a': (-1, 1)}, 20)
        tipped = mky.tipping({**small('a * x', a=1)}, {'a': (-1, 1)}, {'measure': 'last x', 'below': 1})[0]
        self.told('tipping: keys', {*tipped, *tipped['tips'][0]})
        self.told('stress: keys', {*some, *some['separates']['a'], *some['cases'][0], *none['cases'][0]})

    def test_every_key_option_and_function_name_is_in_the_guide(self):
        self.told('model.yml keys', {k for used in mky.KEYS.values() for k in used})
        self.told('measures', mky.MEASURES)
        self.told('formula functions', {*mky.MATH, *mky.MANY_ARG} - {'and_', 'or_', 'not_', 'pow', 'lt', 'le', 'eq'})
        source = Path(mky.__file__).read_text(encoding='utf-8')
        self.told('options', set(re.findall(r"'(--[\w-]+)'", source[source.index('def main():'):])))
        commands = TEXT[TEXT.index('| Command | Options | Writes |'):]
        for name, _ in mky.MENU:
            self.assertIn(f'| `{name} model.', commands)

    def test_the_guide_stands_alone(self):
        self.assertEqual(re.findall(r'\S*(?:models/|README|test_mky|proof/)\S*', TEXT), [])
        for name, spec in MODELS.items():
            with self.subTest(name):
                report = mky.verify(spec, FILES)
                self.assertEqual((report['ok'], report['errors'], report['warnings']), (True, [], []))

    def test_first_example_in_the_guide_works_as_written(self):
        code = re.search(r'```python\n(.*?)```', TEXT, re.S)[1].replace('path/to/folder', str(HERE))
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'model.yml').write_text(yaml.safe_dump(BANK, sort_keys=False), encoding='utf-8')
            p = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, cwd=folder)
            self.assertEqual((p.returncode, p.stderr), (0, ''))
            self.assertEqual(p.stdout.count('holds'), len(BANK['expect']))
            self.assertEqual((Path(folder) / 'model.mky').read_text(encoding='utf-8'), mky.build(BANK))
            self.assertTrue((Path(folder) / 'model.png').read_bytes().startswith(b'\x89PNG'))


class Compiler(unittest.TestCase):
    def test_same_bytes_in_every_process(self):
        code = f'import sys, json; sys.path.insert(0, {str(HERE)!r}); import mky; print(mky.build(json.loads(sys.argv[1])), end="")'
        out = {subprocess.run([sys.executable, '-c', code, json.dumps(BANK)], capture_output=True, text=True,
                              env={'PYTHONHASHSEED': seed}).stdout for seed in ('1', '2', '3')}
        self.assertEqual(out, {mky.build(BANK)})

    def test_formulas(self):
        env = {'a': 2.0, 'b': 3.0, 'c': -4.0, None: 5.0}
        for text, want in {'-a**2': -4, 'a - b - c': 3, 'a / b / c': 2 / 3 / -4, '2**-1': 0.5, 'a - (b - c)': -5, '2**3**2': 512,
                           'Max(a, b, c)': 3, 'log(100, 10)': 2, 'a < b and not c > 0': 1, 't * a': 10, 'a != b': 1,
                           'Piecewise((1, a > b), (2, b > a), (3, True))': 2}.items():
            with self.subTest(text):
                known = mky.substitute(mky.parse(text), lambda n: ('time',) if n == 't' else ('var', n))
                self.assertAlmostEqual(mky.value(known, env), want)
                again = mky.substitute(mky.parse(mky.show(known)), lambda n: ('time',) if n == 't' else ('var', n))
                self.assertAlmostEqual(mky.value(again, env), want)

    def test_csv(self):
        spec = {'name': 'Data', 'type': 'continuous', 'data_sources': [{'name': 'g', 'target': 'g', 'source': {'csv': {
            'path': 'x.csv', 'time_column': 'd', 'value_column': 'v', 'time_mode': 'year_frac'}}}]}
        m = mky.Model(spec, {'x.csv': 'd,v\n2020-01-01,1\n2021-01-01,3\n2022-01-01,\n'})
        self.assertEqual(m.eqs['g'][2], ((2020.0, 1.0), (2021.0, 3.0)))
        with self.assertRaisesRegex(mky.MkyError, 'pass the text of x.csv'):
            mky.build(spec)

    def test_parameter_used_only_as_a_starting_value(self):
        spec = {'name': 'Start', 'type': 'continuous', 'parameters': {'K_0': {'default': 7}},
                'state_variables': {'K': {'initial': 'K_0'}}, 'derivatives': [{'state_for': 'K', 'formula': '0 * K'}]}
        self.assertEqual(set(in_minsky(mky.build(spec), 1)[1].values()) - {0, 1}, {7})

    def test_units_reach_minsky_only_on_request(self):
        plain = mky.build(GOODWIN | {'simulation': {'time_unit': 'year'}})
        self.assertNotIn('<units>', plain + mky.build(BANK))
        units = dict(v='year', delta='1/year', alpha='1/year', beta='1/year', slope='1/year')
        spec = changed(GOODWIN, lambda s: s['simulation'].update(time_unit='year', check_units=True))
        for n, u in units.items():
            spec['parameters'][n]['unit'] = u
        text = mky.build(spec)
        in_minsky(text, 1)
        self.assertEqual(mky.edit(text, mky.read(text)), text)
        spec['parameters']['delta']['unit'] = 'year'
        for version in VERSIONS:
            with self.subTest(minsky=version), self.assertRaisesRegex(AssertionError, 'units'):
                in_minsky(mky.build(spec), 1, version)

    def test_awkward_text_survives_minsky(self):
        spec = changed(BANK, lambda s: s['parameters']['r_L'].update(description='Banks\' "rate" <5% & → β'))
        self.assertEqual(len(in_minsky(mky.build(spec), 1)[1]), len(in_minsky(mky.build(BANK), 1)[1]))


class Layouts(unittest.TestCase):
    def test_every_way_of_connecting(self):
        found = mky.layouts(GOODWIN, every=True)
        options = mky.choices(GOODWIN)
        links = set()
        for picks in itertools.product(*[[None, *t] for t in options.values()]):
            way = {a: b for a, b in zip(options, picks) if b}
            if not any(mky.Model._loops(way, a) for a in way):
                links.add(frozenset(way.items()))
        got = [frozenset(pair for path in x['chains'] for pair in zip(path, path[1:])) for x in found]
        self.assertEqual(len(got), len(set(got)))
        self.assertEqual(set(got), links)

    def test_circle_is_refused(self):
        circle = {'default': 'x', 'named_configurations': {'x': {'chains': [['omega', 'pi_s', 'g', 'lambda', 'g_wage', 'omega']]}}}
        with self.assertRaisesRegex(mky.MkyError, 'closes a loop'):
            mky.build({**GOODWIN, 'chain_config': circle})

    def test_connections_do_not_change_results(self):
        want = in_minsky(mky.build(BANK, chains='planar'), 30)
        for style in ('balanced', 'min_trees', 'depth_1'):
            with self.subTest(style):
                self.assertEqual(in_minsky(mky.build(BANK, chains=style), 30)[1].keys(), want[1].keys())
                for k, v in in_minsky(mky.build(BANK, chains=style), 30)[1].items():
                    self.assertAlmostEqual(v, want[1][k], 6, k)

    def test_canvas_choices_do_not_change_results(self):
        want = in_minsky(mky.build(BANK), 30)[1]
        for c in ({}, {'tables': 'left', 'plots': 'bottom', 'spacing': 'wide'}, {**BANK['canvas'], 'arrange': 'across', 'tables': 'bottom', 'plots': 'top'}):
            with self.subTest(c):
                got = in_minsky(mky.build({**BANK, 'canvas': c}), 30)[1]
                self.assertEqual({k: round(v, 6) for k, v in got.items()}, {k: round(v, 6) for k, v in want.items()})

    def test_functions(self):
        """An equation that calls functions is the one with their formulas written out."""
        spec = changed(GOODWIN, lambda s: s.update(functions={'line': {'inputs': ['x', 'x0', 'k'], 'formula': 'k * (x - x0)'},
                                                              'bend': {'inputs': ['x', 'y0', 'low'], 'formula': 'low + (y0 - low) * exp(line(x, 0, 2) / (y0 - low))'}}))
        with_call = changed(spec, lambda s: s['equations']['g_wage'].update(formula='bend(lambda - 0.9, 0, -0.04) + line(omega, 0, alpha)'))
        by_hand = changed(GOODWIN, lambda s: s['equations']['g_wage'].update(formula='-0.04 + 0.04 * exp(2 * (lambda - 0.9) / 0.04) + alpha * omega'))
        self.assertNotIn('function', ' '.join(mky.check(with_call)))
        self.assertEqual(mky.Model(with_call).eqs['g_wage'], mky.Model(by_hand).eqs['g_wage'])
        self.assertEqual(mky.run(with_call, until=5)['omega'], mky.run(by_hand, until=5)['omega'])
        for functions, formula, says in (
                ({'f': {'inputs': ['x'], 'formula': '2 * x'}}, 'f(lambda, 1)', r'^g_wage: f takes 1 input \(x\), not 2$'),
                ({'f': {'inputs': ['x'], 'formula': 'x + f(x)'}}, 'f(lambda)', '^g_wage: function f uses itself$'),
                ({'exp': {'inputs': ['x'], 'formula': 'x'}}, 'exp(lambda)', 'already a function of that name'),
                ({'omega': {'inputs': ['x'], 'formula': 'x'}}, 'lambda', 'the model has a variable of that name'),
                ({'f': {'inputs': ['x', 'y'], 'formula': 'x'}}, 'f(lambda, 1)', '^function f: its formula does not use y$'),
                ({'f': {'formula': 'x'}}, 'f(lambda)', 'write {inputs')):
            with self.subTest(says), self.assertRaisesRegex(mky.MkyError, says):
                mky.build(changed(spec, lambda s: (s.update(functions=functions), s['equations']['g_wage'].update(formula=formula))))
        self.assertRegex(' '.join(mky.check(changed(with_call, lambda s: s['functions']['line'].update(input=['x'])))), 'function line: .*input')

    def boxed(self):
        for name, boxes in BOXES.items():
            with self.subTest(name):
                plain_ = kept(name)
                yield name, plain_, changed(plain_, lambda s: s['canvas'].update(boxes=boxes))

    def test_boxes_do_not_change_results(self):
        numbers = lambda got: {k: v for k, v in got.items() if re.fullmatch(':[^:]+', k)}         # not what a box calls the names it takes
        for name, plain_, spec in self.boxed():
            text, until = mky.build(spec), min(25, plain_['simulation']['tmax'])
            for version in ('3.34.2', '3.3.1'):
                (t, want), (at, got) = in_minsky(mky.build(plain_), until, version), in_minsky(text, until, version)
                self.assertEqual((at, numbers(got).keys()), (t, numbers(want).keys()))
                self.assertLess(max(abs(got[k] - v) / max(1, abs(v)) for k, v in numbers(want).items()), 1e-9)

    def test_boxes_are_part_of_their_loops(self):
        """Every wire of a box leads somewhere, and what it takes and gives is what the loop passes on."""
        for name, plain_, spec in self.boxed():
            root = mky.parse_xml(mky.build(spec))
            groups, items = [*root.iterfind('groups/Group')], {i.findtext('id'): i for i in root.iterfind('items/Item')}
            ends = {tag: {w.findtext(tag) for w in root.iterfind('wires/Wire')} for tag in ('from', 'to')}
            self.assertEqual(len(groups), len(BOXES[name]))
            for g in groups:
                for e in g.iterfind('inVariables/int'):
                    self.assertIn(items[e.text].findall('ports/int')[1].text, ends['to'])
                out, = [items[e.text] for e in g.iterfind('outVariables/int')]
                if not any(out.findtext('name')[1:] in str(p.get('amount')) for p in spec.get('payments') or []):       # a payment reaches its stock through a table, by a dashed arrow
                    self.assertIn(out.find('ports/int').text, ends['from'])
                self.assertIn(out.findtext('name')[1:], {mky.display(b if isinstance(b, str) else b['equations'][-1]) for b in BOXES[name]} | {d.get('minsky_name') for d in spec['equations'].values()})
            self.assertEqual(mky.Model(spec).warnings, mky.Model(plain_).warnings)

    def test_boxes_are_drawn_as_in_minsky(self):
        for name, plain_, spec in self.boxed():
            text = mky.build(spec)
            size, _ = drawn_in_minsky(text)
            left, top, right, bottom = mky.Picture(mky.parse_xml(text), mky.Shown(text, text)).cv.whole()
            self.assertLessEqual(max(abs(right - left - size[0]), abs(bottom - top - size[1])), 3)
            for b in mky.Model(spec).boxes:
                self.assertTrue(mky.render(text, 'svg', group=b['title']))

    def test_the_title_of_a_box_has_room_above_its_plot(self):
        """Minsky writes the title over the top of the plot, which starts below a title of its own: blank lines, a twentieth of the height each."""
        for name, plain_, spec in self.boxed():
            root = mky.parse_xml(mky.build(spec))
            items = {i.findtext('id'): i for i in root.iterfind('items/Item')}
            for g in root.iterfind('groups/Group'):
                title, (w, h) = mky.Text(mky.latex(g.findtext('name'), 'regular')), (float(g.findtext(k)) for k in ('width', 'height'))
                blank = items[g.findtext('displayPlot')].findtext('name').split('\n')
                self.assertEqual({*blank}, {' '})
                self.assertGreater(sum(mky.Text(mky.plain(x), .05 * h).height for x in blank), title.height - 3)       # its last 3 are for the tails of letters
                sides = [max(2 * mky.Text(mky.latex(items[e.text].findtext('name').lstrip(':'))).width / 2 + 5 for e in g.iterfind(f'{side}/int')) for side in ('inVariables', 'outVariables')]
                self.assertLess(title.width / 2, w / 2 - max(sides))

    def test_every_wire_of_a_box_can_be_seen(self):
        """Minsky draws a wire only if one of its ends is outside every closed box."""
        two = changed(kept('boxes'), lambda s: s['canvas'].update(boxes=['r_B', 'Int', {'title': 'Banks', 'equations': ['Cap', 'r_L']}, 'Y_d', {'title': 'Cuts', 'equations': ['Cuts', 'G']}, 'Def']))
        apart = changed(two, lambda s: s['canvas'].update(join_loops=False))
        for name, spec in [(n, s) for n, _, s in self.boxed()] + [('side by side', two), ('side by side, loops apart', apart)]:
            with self.subTest(name):
                root = mky.parse_xml(mky.build(spec))
                home = {e.text: g.findtext('id') for g in root.iterfind('groups/Group') for e in g.iterfind('items/int')}
                whose = {p.text: home.get(i.findtext('id')) for i in root.iterfind('items/Item') for p in i.iterfind('ports/int')}
                for w in root.iterfind('wires/Wire'):
                    a, b = whose[w.findtext('from')], whose[w.findtext('to')]
                    self.assertTrue(a == b or a is None or b is None, w.findtext('id'))
                self.assertEqual(mky.run(spec), mky.run({**spec, 'canvas': {}}))
                new = mky.read(mky.build(spec))
                self.assertNotIn('unsupported', new)
                self.assertEqual(len(new['canvas']['boxes']), len(spec['canvas']['boxes']))
                (_, got), (_, want) = in_minsky(mky.build(spec), 5), in_minsky(mky.build({**spec, 'canvas': {}}), 5)
                self.assertEqual([k for k, v in want.items() if re.fullmatch(':[^:]+', k) and v == v and abs(got[k] - v) > 1e-9 * max(1, abs(v))], [])

    def test_boxes_can_be_read_and_edited(self):
        for name, plain_, spec in self.boxed():
            text = mky.build(spec)
            new, boxes = mky.read(text), mky.Model(spec).boxes
            self.assertNotIn('unsupported', new)
            self.assertCountEqual([(b['title'], b['equations'][-1], {*b['equations']}, b['plot']) for b in new['canvas']['boxes']],
                                  [(b['title'], b['gives'], {*b['names']}, b['face']) for b in boxes])
            self.assertEqual(len(new['minsky_plots']['widgets']), len(plain_['minsky_plots']['widgets']))
            self.assertEqual(mky.edit(text, new), text)
            mky.build(new)
            n = boxes[0]['gives']
            new['equations'][n]['formula'] = f"({new['equations'][n]['formula']}) * 1.01"
            edited = mky.edit(text, new)
            self.assertTrue(mky.render(edited, 'svg'))
            (_, got), (_, want) = in_minsky(edited, 5), in_minsky(mky.build(new), 5)
            self.assertLess(max(abs(got[k] - v) / max(1, abs(v)) for k, v in want.items() if re.fullmatch(':[^:]+', k)), 1e-9)

    def test_scenarios_are_short_and_can_open_on_another(self):
        spec = kept('velocity')
        other, spec = spec, changed(spec, lambda s: s['canvas'].pop('opens_with'))
        one, two = (mky.parse_xml(mky.build(s)) for s in (spec, other))
        opens = lambda root: {i.findtext('init') for i in root.iterfind('items/Item') if i.findtext('name') == 'scenario'}
        self.assertEqual((opens(one), opens(two)), ({'0'}, {'2'}))
        self.assertEqual(mky.run(spec, until=5)['P_level'], mky.run(other, until=5)['P_level'])
        until = spec['simulation']['tmax']
        (_, got), want = in_minsky(mky.build(other), until), mky.run(spec, set={'scenario': 'gradual response'}, until=until)
        self.assertLess(abs(got[':Money'] - want['Money'][-1]) + abs(got[':Income'] - want['Income'][-1]), 1e-3)
        with self.assertRaisesRegex(mky.MkyError, 'opens_with'):
            mky.build(changed(spec, lambda s: s['canvas'].update(opens_with='a flood')))
        for switch in (i for i in one.iterfind('items/Item') if i.findtext('type') == 'SwitchIcon'):      # neighbouring cases do not repeat a box
            cases = [next((w.findtext('from') for w in one.iterfind('wires/Wire') if w.findtext('to') == p.text)) for p in switch.findall('ports/int')[2:]]
            name = {p.text: (i.findtext('name'), i.findtext('init')) for i in one.iterfind('items/Item') for p in i.findall('ports/int')[:1] if (i.findtext('type') or '')[:3] == 'Var'}
            for a, b in zip(cases, cases[1:]) if len(cases) > 4 else ():
                self.assertTrue(a == b or name.get(a, 1) != name.get(b, 2), name.get(a))

    def test_what_a_box_can_hold(self):
        box = lambda *b: changed(kept('boxes'), lambda s: s['canvas'].update(boxes=[*b]))
        for boxes, says in ((['r_B', 'r_B'], 'r_B is already in a box'), (['nothing'], "'nothing' is not an equation"),
                            ([{'equations': ['Cap', 'Def']}], 'nothing else in the box uses Cap'), ([{'title': 'Banks'}], 'a box needs equations'),
                            ([{'equations': ['r_B'], 'plot': 'Y'}], "plot is 'Y'.*b_Y"), ([{'equations': ['r_B', 'Cap']}], 'goes through only part of it')):
            with self.subTest(str(boxes)), self.assertRaisesRegex(mky.MkyError, says):
                mky.build(box(*boxes))
        with self.assertRaisesRegex(mky.MkyError, 'drawn in its Godley table'):
            mky.build(changed(kept('credit_crunch'), lambda s: s['canvas'].update(boxes=['Loans'])))
        self.assertNotIn('canvas.boxes', ' '.join(mky.check(box('r_B', {'title': 'Banks', 'equations': ['Cap', 'r_L'], 'plot': False}))))
        off = changed(kept('credit_crunch'), lambda s: s['canvas'].update(boxes=['debt_ratio']))
        self.assertIn('is on no loop that is drawn', ' '.join(mky.check(off)))
        self.assertTrue(mky.render(mky.build(off), 'svg'))
        view = changed(box('r_B'), lambda s: s['canvas'].update(views=[{'title': 'The yield', 'show': ['r_B']}]))
        self.assertTrue(mky.render(mky.build(view), 'svg', view='The yield'))

    def test_loops(self):
        demo = kept('rate_hike')
        for name, spec in {**MODELS, 'demo': demo}.items():
            with self.subTest(name):
                text = mky.build(with_loops(spec), FILES)
                self.assertIn('<rotation>180</rotation>', text)
                (t, got), (_, want) = in_minsky(text, stop(spec)), in_minsky(mky.build(spec, FILES), stop(spec))
                got, want = ({re.sub(r'^\d+(?=:)', '', k): v for k, v in found.items() if 'constant' not in k} for found in (got, want))       # what belongs to a box has the address of the box before it
                self.assertEqual(got.keys(), want.keys())
                for k, v in want.items():
                    if 'constant' not in k and v == v:
                        self.assertLess(abs(got[k] - v), 1e-9 * max(1, abs(v)), k)
                again = mky.read(text)
                self.assertNotIn('unsupported', again)
                self.assertEqual(again.get('notes'), spec.get('notes'))
                self.assertEqual(mky.edit(text, again), text)

    def test_loops_that_minsky_would_stop_at_are_drawn_apart(self):
        """Minsky passes a wire three times at most when it checks units, and loops joined through several stocks can need a fourth."""
        whole = MODELS['People, firms and banks']
        spec = {**whole, 'canvas': {k: v for k, v in whole['canvas'].items() if k != 'loops'}}
        with self.assertRaisesRegex(AssertionError, 'wiring loop detected'):
            in_minsky(mky.write_xml(mky.whole_file(spec)), 1)
        for version in VERSIONS:
            in_minsky(mky.build(spec), 1, version)
        self.assertTrue(any('each loop is drawn on its own' in w for w in mky.verify(spec)['warnings']))
        self.assertTrue(all('wiring loop' in x['apart'] for x in mky.loops(spec) if x['drawn']))
        for spec in (*MODELS.values(), kept('rate_hike'), kept('agent_economy')):       # and no others are
            self.assertIsNone(mky.file_of(spec, FILES)[1])

    def test_which_loops_are_drawn(self):
        found = mky.loops(GOODWIN)
        self.assertEqual([(set(x['loop']), x['kind'], x['drawn']) for x in found], [({'omega', 'pi_s', 'g', 'lambda', 'g_wage'}, 'balancing', 1)])
        kinds = {tuple(sorted(x['loop'])): (x['kind'], x['drawn']) for x in mky.loops(BANK)}
        self.assertEqual(kinds['Loans', 'Repay'][0], 'balancing')
        self.assertEqual(kinds['Lend', 'Loans'][0], 'reinforcing')
        self.assertEqual(kinds['Cons', 'Dep_F', 'Dep_H', 'Wages', 'Y'][0], 'reinforcing')
        numbers = [n for _, n in kinds.values() if n]
        self.assertEqual(sorted(numbers), list(range(1, len(numbers) + 1)))
        listed = [x for x in mky.loops(kept('rate_hike')) if x['drawn']]               # the author's loops and no others
        self.assertCountEqual([{*x['loop']} for x in listed], [{*x['through']} for x in kept('rate_hike')['canvas']['loops']])
        self.assertEqual(len(listed), 4)
        self.assertIn('other loops run through this model and are not drawn', ' '.join(' '.join(i.findtext('detailedText') or '' for i in mky.parse_xml(mky.build(kept('rate_hike'))).iterfind('items/Item')).split()))
        self.assertGreaterEqual(len(numbers), 3)
        self.assertEqual(mky.loops(small('-x')), [])
        self.assertRegex(mky.check(with_loops(small('-x')))[-1], 'nothing to draw')
        with self.assertRaisesRegex(mky.MkyError, 'canvas.loops'):
            mky.build({**GOODWIN, 'canvas': {'loops': 'yes'}})

    def test_why_a_loop_is_not_joined(self):
        """Three loops through a, b and c: the first two are a pair, and the third has a reason for as long as it is a ring of its own."""
        def third(path, join=True):
            uses = {n: [] for n in string.ascii_lowercase}
            loops_ = ['abcdefpqrs', 'abcghituvw', path]
            for loop in loops_:
                for x, y in zip(loop, loop[1:] + loop[:1]):
                    uses[y] += [x] * (x not in uses[y])
            stocks = {n: uses.pop(n) for n in 'ak'}                     # each loop needs one
            spec = {'name': 'Rings', 'type': 'continuous', 'state_variables': {n: {'initial': 1} for n in stocks}, 'derivatives': [{'state_for': n, 'formula': f"0.01 * ({' + '.join(u) or 0})"} for n, u in stocks.items()],
                    'equations': {n: ' + '.join(f'0.1 * {x}' for x in u) for n, u in uses.items() if u}, 'simulation': {'tmax': 5},
                    'canvas': {'loops': [{'through': [*x], 'title': x, 'says': 'Round it goes.'} for x in loops_], 'join_loops': join}}
            m = mky.Model(spec)
            return next(x['apart'] for x in mky.loops(spec) if {*x['loop']} == {*path}), [f['numbers'] for f in m.figures]
        pair = 'loops 1 and 2 are a pair already. A third can join only as a short way round part of one of them, and this one '
        self.assertEqual(third('abcdklefpqrs'), (None, [[1, 2, 3]]))
        self.assertEqual(third('abcdklmnoefpqrs'), (pair + 'has 5 equations of its own, where 4 fit', [[1, 2]]))
        self.assertEqual(third('dkl'), (pair + 'leaves and comes back at the same place, d', [[1, 2]]))
        self.assertEqual(third('abcdklhituvw'), (pair + 'leaves at d and comes back at h, on another part of the figure', [[1, 2]]))
        self.assertEqual(third('abcdklefpqrs', join=False), ('canvas.join_loops is false', []))
        for name, spec in {**MODELS, 'rate_hike': kept('rate_hike'), 'boxes': kept('boxes'), 'housing': kept('housing')}.items():
            with self.subTest(name):
                m = mky.Model(with_loops(spec), FILES)
                joined = {k for f in m.figures for k in f['numbers']} if mky.file_of(with_loops(spec), FILES)[1] is None else set()
                for x in mky.loops(with_loops(spec), FILES):
                    self.assertEqual(x['apart'] is None, x['drawn'] is None or x['drawn'] in joined)

    def test_chosen_loops(self):
        through = ['Loans', 'Repay']
        spec = {**BANK, 'canvas': {**BANK['canvas'], 'loops': [{'title': 'Paying back', 'through': through}]}}
        self.assertEqual(set(next(x for x in mky.loops(spec) if x['drawn'])['loop']) <= {n for x in mky.loops(BANK) for n in x['loop']}, True)
        self.assertRegex(mky.build(spec), r'Paying&#0032;back')
        for message, loops in (('there is no link from Loans to Wages', [['Loans', 'Wages']]), ("'nope' is not one of the stocks", [['Loans', 'nope']]),
                               ('at least two', [['Loans']]), ('is true, false or a list', [{'title': 'x'}])):
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                mky.build({**BANK, 'canvas': {'loops': loops}})
        self.assertRegex(' '.join(mky.check({**BANK, 'canvas': {'loops': [through, through]}})), 'Repay. is left out, because all equations on it are already drawn on loop 1: drop it')

    def test_a_chosen_loop_that_is_not_drawn_is_reported(self):
        demo = kept('credit_crunch')
        own, apart = demo['canvas']['loops'], {'join_loops': False}
        shared = {'title': 'Lost pay', 'through': ['Dep', 'Cons', 'Y', 'Wages'], 'says': 'Spending is income.'}             # nothing of its own
        partly = {'title': 'Lost profit', 'through': ['Dep', 'Cons', 'Y', 'Prof'], 'says': 'Spending is profit.'}           # Prof is on no other
        for loop, first, more, advice in ((shared, False, {}, 'move it up the list, or drop it'), (shared, True, {}, None), (shared, False, apart, 'move it up the list, or drop it'),
                                          (partly, False, {}, 'move it up the list, set join_loops: false, or drop it'), (partly, True, {}, None), (partly, False, apart, None)):
            with self.subTest(loop['title'], first=first, **more):
                spec = {**demo, 'canvas': {**demo['canvas'], 'loops': [loop, *own] if first else [*own, loop], **more}}
                said = [w for w in mky.check(spec) if f"'{loop['title']}' is left out" in w]
                self.assertEqual(loop['title'].replace(' ', '&#0032;') in mky.build(spec), advice is None)
                self.assertEqual([w.split(': ', 1)[1] for w in said], [advice] if advice else [])

    def test_loops_that_share_a_stretch_are_one_figure(self):
        m = mky.Model(DOOM)
        (f,) = m.figures
        self.assertEqual(f['lanes'], {'middle': ['b_Y', 'r_B'], 'top': ['Int', 'Def', 'B'], 'bottom': ['Cap', 'r_L', 'Y_d', 'Y']})
        self.assertEqual((f['side']['start'], f['side']['names'], f['side']['end']), ('Int', ['Cuts', 'G'], 'Def'))
        drawn = [n for _, new in m.loops for n in new]
        self.assertEqual(len(drawn), len({*drawn}))
        self.assertEqual([m.loop_kind(x) for x, _ in m.loops], ['reinforcing', 'reinforcing', 'balancing'])

    def test_every_core_model_plays_to_its_end(self):
        for p in (PLACES[n] for n in CORE):
            with self.subTest(p.stem):
                spec = yaml.safe_load(p.read_text(encoding='utf-8'))
                end, values = in_minsky(p.with_suffix('.mky').read_text(encoding='utf-8'), spec['simulation']['tmax'])
                self.assertGreaterEqual(end, spec['simulation']['tmax'] - 1e-6)
                last = mky.run(spec)
                self.assertTrue(all(math.isfinite(v) for v in values.values() if v == v))
                self.assertTrue(last)

    def test_a_named_loop_without_a_says_is_reported(self):
        self.assertEqual([w for w in mky.check(DOOM) if 'has no says' in w], [])
        first, *rest = DOOM['canvas']['loops']
        spec = {**DOOM, 'canvas': {'loops': [{k: v for k, v in first.items() if k != 'says'}, *rest]}}
        self.assertEqual([w.split(':')[0] for w in mky.check(spec) if 'has no says' in w], ["canvas.loops 'The interest snowball' has no says"])
        self.assertEqual([w for w in mky.check({**DOOM, 'canvas': {}}) if 'has no says' in w], [])      # loops the compiler chose

    def test_loops_can_be_drawn_apart(self):
        for name, spec in {'doom loop': DOOM, **{n: kept(n) for n in ('rate_hike', 'credit_crunch')}}.items():
            with self.subTest(name):
                apart = {**spec, 'canvas': {**spec['canvas'], 'join_loops': False}}
                m = mky.Model(apart)
                self.assertEqual(m.figures, [])
                self.assertGreaterEqual(len(m.loops), 2)
                drawn = [n for _, new in m.loops for n in new]
                self.assertEqual(len(drawn), len({*drawn}))
                text = mky.build(apart)
                self.assertNotRegex(text, 'and&#0032;part&#0032;after|a&#0032;second&#0032;path')
                self.assertIn('Reinforcing:', text)
                (_, got), (_, want) = in_minsky(text, spec['simulation']['tmax']), in_minsky(mky.build(spec), spec['simulation']['tmax'])
                for k, v in want.items():
                    if 'constant' not in k and v == v:
                        self.assertLess(abs(got[k] - v), 1e-9 * max(1, abs(v)), k)
        with self.assertRaisesRegex(mky.MkyError, 'canvas.join_loops is .*true or false'):
            mky.build({**DOOM, 'canvas': {'join_loops': 'no'}})

    def test_loops_and_their_words_touch_nothing(self):
        demos = {n: kept(n) for n in CORE}
        for name, spec in {**MODELS, **demos, 'chosen by itself': with_loops(demos['rate_hike']),
                           **{f'{n}, apart': {**s, 'canvas': {**s['canvas'], 'join_loops': False}} for n, s in demos.items()}}.items():
            drawn, finish = [], mky.finish
            with mock.patch.object(mky, 'finish', lambda d, figure, *rest: drawn.append(figure) or finish(d, figure, *rest)):
                mky.build(spec, FILES)
            for k, (_, icons, wires, paths, texts, stories) in enumerate(drawn):
                with self.subTest(name, figure=k):
                    self.assertTrue(stories)
                    boxes = [i.box() for i in icons] + texts + [b for _, b in stories]
                    self.assertEqual([1 for a, b in itertools.combinations(boxes, 2) if mky.touch(a, b, 0)], [])
                    for (a, b, _), path in zip(wires, paths):
                        line, ends = mky.along(path, [t / 60 for t in range(61)]), (a.box(), b.box())
                        self.assertEqual([1 for box in boxes if box not in ends and any(mky.touch(box, (x, y, x, y), 0) for x, y in line)], [])

    def test_what_is_written_on_loops(self):
        words = lambda s: [' '.join((i.findtext('detailedText') or '').split()) for i in mky.parse_xml(mky.build(s)).iterfind('items/Item')
                           if (i.findtext('tooltip') or '').startswith(mky.LOOP_TIP)]
        got = words(DOOM)
        for text in ('Loop 1: The interest snowball', 'Reinforcing: a change feeds on itself', 'Balancing: a change is pushed back', 'What drives this model',
                     DOOM['canvas']['loops'][0]['says']):
            self.assertIn(text, got)
        self.assertRegex(' '.join(got), 'Loops 1 and 2 meet at debt to output and part after bond yield. Both feed a change')
        self.assertRegex(' '.join(got), 'Loop 3 is a second path from interest bill to deficit, and it works against the first')
        marks = [x for x in got if x[:1] in (mky.UP, mky.DOWN) and x[1:] in ('', ' start')]
        self.assertEqual((len(marks), sum('start' in x for x in marks)), (11, 1))
        loops = [{k: v for k, v in x.items() if k != 'says'} for x in DOOM['canvas']['loops']]
        self.assertIn('Debt to output up, bond yield up, interest bill up, deficit up, public debt up, debt to output up again', words({**DOOM, 'canvas': {'loops': loops}}))
        self.assertTrue(any(x.startswith('Off at the start: ') for x in words(Scenarios.DEMO)))
        self.assertGreater(len(mky.render(DOOM)), 10000)
        long = [{**DOOM['canvas']['loops'][0], 'says': 'It goes round and round. ' * 200}]
        with self.assertRaisesRegex(mky.MkyError, 'no room for what'):
            mky.build({**DOOM, 'canvas': {'loops': long}})
        self.assertRegex(' '.join(mky.check({**DOOM, 'canvas': {'loops': [{**loops[0], 'say': 'x'}]}})), "'say' is not used")

    def test_what_is_not_on_a_loop(self):
        demo = kept('rate_hike')
        apart = mky.off_loops(with_loops(demo))
        self.assertLess(len(apart), 12)
        self.assertRegex(mky.off_loops(demo)['Reval'], 'can be asked for in canvas.loops')      # the author listed four others
        self.assertRegex(apart['r_P'], 'nothing it affects comes back')
        self.assertRegex(apart['Bal_H'], 'only a result')
        self.assertEqual(mky.off_loops(GOODWIN), {})

    def test_words_and_tables_are_easy_to_read(self):
        self.assertEqual(mky.wrapped('Share of planned investment that is lost, from now on (0.25 to 6)', 60).split('\n')[1], '(0.25 to 6)')
        self.assertEqual(mky.wrapped('push = 1 if the year is later than five and before eight, otherwise 0', 66).split('\n')[1], 'otherwise 0')
        long = 'Prices do not fall in the standard setting. Set down to 1 to let them fall as easily as they rise, and see what is left of the result then.'
        spec = {**BANK, 'notes': [long, 'Two lines\nof my own']}
        text = mky.build(spec)
        self.assertNotIn(long, text)
        self.assertEqual(mky.read(text)['notes'], spec['notes'])
        self.assertEqual(mky.edit(text, spec), text)
        for name in ('credit_crunch', 'rate_hike', 'us_annual'):                    # every table is drawn with letters of the same size
            m = mky.Model(kept(name), FILES)
            for t in m.tables:
                kinds, cells = ['noAssetClass'] + [c for _, c in t['cols']], mky.godley_cells(m, t, lambda n: m.info[n]['label'])
                picture, trial = object.__new__(mky.Picture), mky.Canvas()
                picture.values = None
                picture.table(trial, *mky.by_class(cells, kinds))
                (w, h), (a, b, c, e) = mky.table_size(cells, kinds), trial.whole()
                self.assertAlmostEqual(min((w - 20) / (c - a), (h - 35) / (e - b)), 1, delta=.02)

    def test_a_legend_says_something_new(self):
        plot = lambda title, **k: mky.build(changed(GOODWIN, lambda s: s['minsky_plots'].update(widgets=[{'title': title, 'ports': {'y_left': [{'variable': 'lambda', **k}]}}])))
        has = lambda text: '<legend>' in text
        name = mky.Model(GOODWIN).legend('lambda')
        self.assertEqual([has(plot(f'{name} over time')), has(plot('The cycle')), has(plot(name, label='Jobs'))], [False, True, True])
        for text in (plot(name), plot('The cycle')):
            self.assertNotIn('legend', mky.read(text)['minsky_plots']['widgets'][0]['options'])
            self.assertEqual(mky.edit(text, mky.read(text)), text)

    def test_the_first_plots_fit_a_window(self):
        for name in CORE:
            d = mky.Drawer(mky.Model(kept(name)))
            placed = mky.dashboard(d, [d.start_here(), mky.overview(d)], [d.controls()] if d.m.canvas['controls'] else [])
            self.assertLess(max(x + b.width for b, x, _ in placed if b in d.on_dashboard[:2]), mky.WINDOW[0] - mky.EDGE, name)

    def test_the_canvas_suits_a_screen(self):
        demo = kept('rate_hike')
        for spec in (*MODELS.values(), demo):
            for loops in (True, False):
                with self.subTest(spec['name'], loops=loops):
                    m = mky.Model({**spec, 'canvas': {**(spec.get('canvas') or {}), 'loops': loops}}, FILES)
                    placed, _ = mky.canvas(mky.Drawer(m), m.beside_loops())
                    w, h = mky.extent(placed)
                    self.assertTrue(1.1 < w / h < 2.2, (w, h))
                    boxes = [(x, y, x + b.width, y + b.height) for b, x, y in placed]
                    self.assertEqual([1 for a, b in itertools.combinations(boxes, 2) if mky.touch(a, b, 0)], [])

    def test_the_canvas_takes_a_chosen_shape(self):
        demo = kept('rate_hike')
        for ratio, want in ((0.6, 0.6), (1, 1), ('4:3', 4 / 3), ('16:9', 16 / 9), (2.4, 2.4), (3.5, 3.5)):
            with self.subTest(ratio):
                m = mky.Model({**demo, 'canvas': {**demo['canvas'], 'ratio': ratio}})
                w, h = mky.extent(mky.canvas(mky.Drawer(m), m.beside_loops())[0])
                self.assertAlmostEqual(w / h / want, 1, delta=0.2)
        for canvas in ({'ratio': 0}, {'ratio': 969}, {'ratio': 'wide'}, {'ratio': True}, {'ratio': 2, 'arrange': 'down'}):
            with self.subTest(canvas), self.assertRaisesRegex(mky.MkyError, 'canvas.ratio'):
                mky.build({**demo, 'canvas': canvas})

    def test_nothing_touches_on_a_loop(self):
        demo = kept('rate_hike')
        for name, spec in {**MODELS, 'demo': demo}.items():
            m = mky.Model(with_loops(spec), FILES)
            d = mky.Drawer(m)
            d.links = m.beside_loops()
            where = dict.fromkeys(m.info, 'elsewhere')
            for loop, new in m.loops:
                with self.subTest(name, loop=loop):
                    self.assertEqual(mky.clashes(*mky.loop_icons(d, mky.racetrack(d, mky.stops(d, loop, new, where))[0])), 0)

    def test_loop_wires_start_and_end_at_minskys_ports(self):
        demo = kept('rate_hike')
        for spec, least in ((demo, 250), (REGIME, 40)):
            with self.subTest(spec['name']), tempfile.TemporaryDirectory() as folder:
                source = Path(folder) / 'model.mky'
                source.write_text(mky.build(with_loops(spec)), encoding='utf-8')
                p = subprocess.run([sys.executable, '-c', PORTS, str(HERE.parent / 'test-engine'), str(source), str(source.with_suffix('.png'))],
                                   capture_output=True, text=True, timeout=120)
                gaps = json.loads(next(x for x in p.stdout.splitlines() if x.startswith('RESULT'))[6:])
                self.assertGreater(len(gaps), least)
                self.assertLess(max(gaps), 4)

    def test_metadata_and_chains_are_read_back(self):
        again = mky.read(mky.build(BANK))
        for k in ('name', 'author', 'version', 'category', 'description', 'metadata'):
            self.assertEqual(again[k], BANK[k])
        self.assertEqual(again['parameters']['r_L']['unit'], '1/year')
        plain = {**BANK, 'canvas': {**BANK['canvas'], 'loops': False}}
        self.assertEqual(mky.Model(mky.read(mky.build(plain))).links, mky.Model(BANK).links)
        self.assertEqual(again['simulation'], {'tmax': 60, 'time_unit': 'year', 'step_max': 0.002})
        for arrange in ('wide', 'down', 'across'):
            spec = {**BANK, 'canvas': {**BANK['canvas'], 'arrange': arrange}}
            got = [{k: set(v) if isinstance(v, list) else v for k, v in s.items()} for s in mky.read(mky.build(spec))['canvas']['sections']]
            want = [{k: set(v) if isinstance(v, list) else v for k, v in s.items()} for s in BANK['canvas']['sections']]
            want[0]['tables'] = {'Private Banks', 'Firms', 'Households'}       # a .mky keeps only the displayed title
            self.assertEqual(got, want)


REGIME = yaml.safe_load("""
name: Policy regimes
type: continuous
parameters:
  rule: {default: 1, description: "0 fixed rate, 1 inflation, 2 inflation and jobs"}
  r_fix: {default: 0.03}
  a: {default: 1.5}
state_variables:
  emp: {initial: 0.97}
  infl: {initial: 0.04}
equations:
  r_P: {formula: "Switch(rule, r_fix, 0.03 + a * (infl - 0.02), 0.03 + a * (infl - 0.02) + emp - 0.95)"}
  gap: emp - 0.95
  pick: {formula: "Switch(t / 3, r_P, gap, infl, 4, 5, 6)"}
derivatives:
  - {state_for: emp, formula: "0.02 - 2 * (r_P - infl) - 0.5 * gap + 0 * pick"}
  - {state_for: infl, formula: 0.4 * gap}
simulation: {tmax: 20}
""")


class LoopStrength(unittest.TestCase):
    """Loops whose weight is known by hand."""

    @staticmethod
    def weigh(params, stocks, equations, rates, loops, tmax, result):
        return mky.weigh({'name': 'By hand', 'parameters': {n: {'default': v} for n, v in params.items()}, 'state_variables': {n: {'initial': v} for n, v in stocks.items()},
                          'equations': {n: {'formula': f} for n, f in equations.items()}, 'derivatives': [{'state_for': n, 'formula': f} for n, f in rates.items()],
                          'canvas': {'loops': loops}, 'simulation': {'t0': 0, 'tmax': tmax}}, result=result)

    def test_growth_up_to_a_limit(self):
        """S' = rS - cS^2 from 10 to a limit of 100: the lead passes at S = 50, at t = ln 9 / r."""
        o = self.weigh({'r': 0.5, 'c': 0.005}, {'S': 10}, {'Birth': 'r * S', 'Death': 'c * S * S'}, {'S': 'Birth - Death'}, [['S', 'Birth'], ['S', 'Death']], 20, 'last S')
        birth, death = o['loops']
        self.assertEqual([k for *_, k in o['lead']], [0, 1])
        self.assertAlmostEqual(o['lead'][0][1], math.log(9) / 0.5, delta=0.1)
        self.assertAlmostEqual(death['without'] / (1 + 9 * math.exp(10)), 1, places=6)
        for t, s, share, root, a, b in zip(o['t'], o['run']['S'], birth['share'], o['root'], birth['mode'], death['mode']):
            self.assertAlmostEqual(share, 0.5 / (0.5 + 0.01 * s), places=6)
            self.assertAlmostEqual(root, 0.5 - 0.01 * s, places=6)
            self.assertAlmostEqual(a, 0.5, places=6)
            self.assertAlmostEqual(b, -0.01 * s, places=6)

    def test_a_swing_and_what_calms_it(self):
        """x' = a(y - 1), y' = -b(x - 1) - d(y - 1): the long loop sets the length of a swing, the short one calms it."""
        o = self.weigh({'a': 0.5, 'b': 0.32, 'd': 0.1}, {'x': 1.2, 'y': 1}, {'up': 'a * (y - 1)', 'down': 'b * (x - 1)', 'drag': 'd * (y - 1)'},
                       {'x': 'up', 'y': '-down - drag'}, [['x', 'down', 'y', 'up'], ['y', 'drag']], 40, 'swing x')
        w = math.sqrt(0.16 - 0.0025)
        self.assertAlmostEqual(o['period'], 2 * math.pi / w, places=5)
        self.assertAlmostEqual(o['growth'], -0.05, places=6)
        long, short = (x['mode'][5] for x in o['loops'])
        self.assertAlmostEqual(long, 0.08j / w, places=6)
        self.assertAlmostEqual(short, -0.1 * complex(-0.05, w) / (2j * w), places=6)
        self.assertAlmostEqual(2 * long + short, o['root'][5], places=6)        # all loops 1% faster make the model 1% faster

    def test_two_that_compound(self):
        """S' = pS + qS: with one flow held at its opening value the other still grows."""
        o = self.weigh({'p': 0.05, 'q': 0.03}, {'S': 10}, {'F1': 'p * S', 'F2': 'q * S'}, {'S': 'F1 + F2'}, [['S', 'F1'], ['S', 'F2']], 20, 'last S')
        alone = lambda held, live: 10 * math.exp(live * 20) + held * 10 * (math.exp(live * 20) - 1) / live
        pair, = o['pairs']
        for key, v in (('neither', 26), ('first', alone(0.03, 0.05)), ('second', alone(0.05, 0.03)), ('both', 10 * math.exp(1.6))):
            self.assertAlmostEqual(pair[key], v, places=4)
        self.assertGreater(pair['extra'], 0)

    def test_only_on_request(self):
        self.assertEqual({k for x in mky.loops(DOOM) for k in x}, {'loop', 'kind', 'drawn', 'apart'})
        plain, weighed = (mky.build({**DOOM, 'canvas': {**DOOM['canvas'], **more}}) for more in ({}, {'loop_strength': True}))
        self.assertEqual(plain, mky.build(DOOM))
        self.assertEqual([x.count('stronger,') for x in (plain, weighed)], [0, 3])
        self.assertEqual([x['link'] for x in mky.loops(DOOM, strength='swing Y') if x['drawn']], [('Int', 'Def'), ('r_B', 'Cap'), ('G', 'Def')])


class Switches(unittest.TestCase):
    """Conditions and switches mean the same in Minsky, in run and when read back."""

    def spec(self, **eqs):
        return {'name': 'Switches', 'type': 'continuous', 'state_variables': {'S': {'initial': 1}}, 'equations': eqs,
                'derivatives': [{'state_for': 'S', 'formula': '0 * S'}],
                'parameters': {n: {'default': v} for n, v in {'nil': 0, 'minus': -1.5, 'half': 0.5, 'near': 1.9, 'two': 2, 'many': 9}.items()}}

    def test_cases_logic_and_guards(self):
        want = {}
        for n, k in {'nil': 0, 'minus': 0, 'half': 0, 'near': 1, 'two': 2, 'many': 99}.items():
            for cases in (2, 3, 5, 7):
                want[f"Switch({n}, {', '.join(str(10 + i) for i in range(cases))})"] = 10 + min(k, cases - 1)
        want |= {'Piecewise((1, near), (2, True))': 1, 'Piecewise((1, half), (2, True))': 2, 'near and two': 1, 'not half': 1, 'half or nil': 0,
                 'Piecewise((1 / nil, nil > 0), (7, True))': 7, 'Piecewise((7, nil <= 0), (3 / (2 * nil), True))': 7,
                 'Piecewise((log(minus), minus > 0), (minus ** 0.5, minus > 1), (7, True))': 7, 'Piecewise((sqrt(minus), minus > 0), (7, True))': 7,
                 'Piecewise((6 / two, two > 0), (7, True))': 3, 'Piecewise((1, two < 0), (6 / Piecewise((two, two > 1), (1, True)), True))': 3}
        spec = self.spec(**{f'X{i}': f for i, f in enumerate(want)})
        text = mky.build(spec)
        again = mky.read(text)
        for n in spec['equations']:
            self.assertEqual(mky.ordered(mky.Model(again).eqs[n]), mky.ordered(mky.Model(spec).eqs[n]), again['equations'][n])
            self.assertNotIn('Piecewise((1, minus', again['equations'][n]['formula'])
        ours = mky.run(spec, until=0.01)
        for version in VERSIONS:
            got = {k.lstrip(':'): v for k, v in in_minsky(text, 0.01, version)[1].items()}
            for n, (f, v) in zip(spec['equations'], want.items()):
                with self.subTest(f, minsky=version):
                    self.assertAlmostEqual(got[n], v)
                    self.assertAlmostEqual(ours[n][-1], v)

    def test_a_case_without_a_value_is_reported(self):
        spec = self.spec(ratio='1 / nil', X='Piecewise((ratio, nil > 0), (7, True))')
        self.assertTrue(math.isnan(in_minsky(mky.build(spec), 0.01)[1][':X']))
        self.assertTrue(math.isnan(mky.run(spec, until=0.01)['X'][-1]))
        spec = self.spec(X='Piecewise((1 / nil, two > 3), (7, True))')
        spec['derivatives'][0]['formula'] = 'X'
        with self.assertRaisesRegex(mky.MkyError, r'every case of a switch, and 1 / nil has no value'):
            mky.run(spec, until=0.01)

    def test_a_setting_that_chooses(self):
        self.assertEqual(mky.check(REGIME), [])
        text = mky.build(REGIME)
        rule = next(i for i in mky.parse_xml(text).iterfind('items/Item') if i.findtext('name') == 'rule')
        self.assertEqual([rule.findtext('slider/' + k) for k in ('min', 'max', 'step')], ['0', '2', '1'])
        self.assertEqual(mky.edit(text, mky.read(text)), text)
        for k in range(3):
            spec = changed(REGIME, lambda s: s['parameters']['rule'].update(default=k))
            t, got = in_minsky(mky.build(spec), 10)
            ours = mky.run(spec, until=t)
            for n in ('emp', 'infl', 'pick'):
                with self.subTest(n, rule=k):
                    self.assertAlmostEqual(got[':' + n], ours[n][-1], delta=1e-5 * max(1, abs(ours[n][-1])))

    def test_doubtful_conditions_are_reported(self):
        self.assertRegex(' '.join(mky.check(changed(REGIME, lambda s: s['parameters']['rule'].update(default=3)))), 'rule chooses between cases 0 to 2, but is 3')
        odd = changed(REGIME, lambda s: s['equations'].update(gap='Piecewise((1, t == 5), (0, True))'))
        self.assertRegex(' '.join(mky.check(odd)), 'almost never true')
        with self.assertRaisesRegex(mky.MkyError, 'at least two cases'):
            mky.build(self.spec(X='Switch(two, 1)'))


class Scenarios(unittest.TestCase):
    """A scenarios section does in Minsky what it does in run, and what writing the change by hand would do."""
    DEMO = kept('credit_crunch')

    def chosen(self, spec, k, until, version='3.34.2'):
        """What Minsky shows at the end with the setting moved to k."""
        text = mky.build(spec)
        moved = mky.edit(text, changed(mky.read(text), lambda s: s['parameters']['scenario'].update(default=k)))
        t, got = in_minsky(moved, until, version)
        return t, {plain(n): v for n, v in got.items()}

    def test_every_scenario_matches_minsky(self):
        sim = {**SIM, 'scenarios': {'baseline': {}, 'more spending': {'G_0': 'G_0 * 1.5', 'from': 10, 'until': 20}, 'tax cut': {'theta': 0.15, 'from': 10}}}
        for spec, until in ((self.DEMO, 7), (self.DEMO, 15), (sim, 15), (sim, 30)):
            m = mky.Model(spec)
            for k, name in enumerate(spec['scenarios']):
                with self.subTest(name, until=until):
                    t, shown = self.chosen(spec, k, until, [*VERSIONS][k % 3])
                    result = mky.run(spec, {'scenario': name}, until=t)
                    for n, d in m.info.items():
                        want = shown[plain(d['label'])]
                        self.assertLess(abs(result[n][-1] - want), (1e-9 if m.stepped else 1e-5) * max(1, abs(want)), n)

    def test_same_as_writing_the_change_by_hand(self):
        spec = {**BANK, 'scenarios': {'baseline': {}, 'dear loans': {'r_L': 'r_L * 2', 'g_boom': 0.1}, 'dated': {'r_L': 'r_L * 2', 'from': 10, 'until': 't_slump'}}}
        self.assertEqual(mky.check(spec), [])
        runs = mky.compare(spec)
        by_hand = {'baseline': BANK, 'dear loans': changed(BANK, lambda s: (s['parameters']['r_L'].update(default=0.1), s['parameters']['g_boom'].update(default=0.1))),
                   'dated': changed(BANK, lambda s: (s['parameters'].update(r_0=s['parameters'].pop('r_L')),
                                                     s['equations'].update(r_L='Piecewise((2 * r_0, t >= 10 and t < t_slump), (r_0, True))')))}
        for name, other in by_hand.items():
            for a, b in zip(runs[name]['Y'], mky.run(other)['Y']):
                self.assertAlmostEqual(a, b, 5)
        self.assertEqual({x for x in runs['dated']['r_L']}, {0.05, 0.1})

    def test_choosing(self):
        spec, by = self.DEMO, mky.compare(self.DEMO, until=10)
        self.assertEqual(list(by), list(spec['scenarios']))
        self.assertEqual(by['credit crunch'], mky.run(spec, {'scenario': 2}, until=10))
        self.assertEqual(by['baseline'], mky.run(spec, until=10))
        self.assertEqual(list(mky.compare(spec, 'rate rise', {'phi': 1}, 10)), ['rate rise'])
        rows = mky.sweep(spec, {'scenario': ['credit crunch', 3], 'phi': [0.6]}, 'min Y')
        self.assertLess(rows[0]['min Y'], rows[1]['min Y'])
        self.assertEqual(mky.run(spec, {'r_bar': 0.04}, 5), mky.run(spec, {'r_bar_base': 0.04}, 5))
        with_set = lambda n: {**spec, 'expect': [{'set': {n: 0.04}, 'measure': 'last Y', 'above': 0}], 'stress': {n: [0.02, 0.05]}}
        a, b = (with_set(n) for n in ('r_bar', 'r_bar_base'))
        self.assertEqual(mky.verify(a)['expect'], mky.verify(b)['expect'])
        a, b = (mky.stress({**x, 'expect': [{'measure': 'last Y', 'below': 100}]}, cases=4, until=5)[0]['cases'] for x in (a, b))
        self.assertEqual([x.get('value') for x in a], [x.get('value') for x in b])
        cases = {"there is no scenario 'boom'": lambda: mky.run(spec, {'scenario': 'boom'}), 'there is no scenario 9': lambda: mky.sweep(spec, {'scenario': [9]}),
                 'r_bar and r_bar_base are the same setting': lambda: mky.run(spec, {'r_bar': 0.1, 'r_bar_base': 0.1}), 'names no scenarios': lambda: mky.compare(BANK),
                 'sets the scenario itself': lambda: mky.compare(spec, set={'scenario': 1})}
        for message, f in cases.items():
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                f()

    def test_what_the_canvas_shows(self):
        text = mky.build(self.DEMO)
        self.assertEqual(mky.check(self.DEMO), [])
        for a, b in zip(essence(mky.Model(mky.read(text))), essence(mky.Model(self.DEMO))):       # plots come back in the order of their sections
            self.assertEqual(sorted(a, key=str) if isinstance(a, list) else a, sorted(b, key=str) if isinstance(b, list) else b)
        self.assertEqual(mky.edit(text, self.DEMO), text)
        menu = mky.Model(self.DEMO).params
        self.assertEqual([menu['scenario']['cases'], menu['rule_base']['cases']], [4, 2])      # both step by whole numbers
        self.assertEqual([s['title'] for s in mky.Model(self.DEMO).sections][-1], 'Scenarios')
        self.assertEqual([s['title'] for s in mky.Model({**GOODWIN, 'scenarios': {'baseline': {}, 'slow': {'alpha': 0}}}).sections], ['Model', 'Scenarios'])
        discrete = mky.Model({**SIM, 'scenarios': {'baseline': {}, 'tax cut': {'theta': 0.1}}})
        self.assertEqual([s['title'] for s in discrete.sections][:2], ['Model', 'Scenarios'])
        equation = lambda n: mky.equation(mky.Model(self.DEMO), n, str)
        self.assertEqual(equation('crunch'), 'crunch = crunch_base if scenario_now is 0 or 1, otherwise 0.15')
        self.assertEqual(equation('rule'), 'rule = 1 if scenario_now is 3, otherwise rule_base')

    def test_overlaid_runs(self):
        runs = mky.compare(self.DEMO, until=12)
        svg = mky.render(self.DEMO, 'svg', result=runs)
        self.assertEqual(svg, mky.render(mky.build(self.DEMO), 'svg', result=mky.compare(self.DEMO, until=12)))
        self.assertNotEqual(svg, mky.render(self.DEMO, 'svg', result={k: runs[k] for k in list(runs)[:2]}))
        loose = {f'r = {r}': mky.run(BANK, {'r_L': r}, until=20) for r in (0.02, 0.08)}         # any runs of one model will do
        self.assertNotEqual(mky.render(BANK, 'svg', result=loose), mky.render(BANK, 'svg', result=loose['r = 0.02']))
        with self.assertRaisesRegex(mky.MkyError, 'can tell 8 runs apart'):
            mky.render(BANK, 'svg', result={str(k): loose['r = 0.02'] for k in range(9)})

    def test_messages(self):
        def go(**scenarios):
            return {**BANK, 'scenarios': {'baseline': {}, **scenarios}}
        cases = {'names two or more cases': {**BANK, 'scenarios': {'baseline': {}}}, 'is the model as written': {**BANK, 'scenarios': {'a': {'r_L': 1}, 'b': {}}},
                 'changes nothing': go(a={'from': 5}), 'did you mean r_L': go(a={'r_l': 1}), 'sets Y, which is not a parameter; add one': go(a={'Y': 1}),
                 'can only use parameters and t': go(a={'r_L': 'Y / 100'}), 'use a time as a number': go(a={'r_L': 1, 'from': 'soon'}),
                 'before it starts': go(a={'r_L': 1, 'from': 5, 'until': 5}), 'use a number or a formula': go(a={'r_L': None}), 'a name in words': go(**{'2': {'r_L': 1}}),
                 'a name that scenarios need': changed(go(a={'r_L': 1}), lambda s: s['parameters'].update(scenario={'default': 0})),
                 'which sets the opening value of Loans': changed(go(a={'L_0': 1}), lambda s: (s['parameters'].update(L_0={'default': 100}), s['state_variables']['Loans'].update(initial='L_0'))),
                 'godley_tables holds a list called tables': {**BANK, 'godley_tables': BANK['godley_tables']['tables']}}
        for message, spec in cases.items():
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                mky.build(spec)
        for key, other in (('presets', 'scenarios'), ('experiments', 'scenarios')):
            self.assertIn(f"'{key}' is not used; write {other} instead", mky.check({**BANK, key: {}}))
        self.assertIn("'plots' is not used; write minsky_plots instead", mky.check({**GOODWIN, 'minsky_plots': None, 'plots': {}}) + mky.check({**{k: v for k, v in GOODWIN.items() if k != 'minsky_plots'}, 'plots': {}}))

    def test_from_a_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'model.yml').write_text(yaml.safe_dump(self.DEMO, sort_keys=False), encoding='utf-8')
            run = lambda *a, **k: subprocess.run([sys.executable, str(HERE / 'mky.py'), *a], cwd=d, capture_output=True, text=True, **k)
            typed = run('compare', 'model.yml', '--only', 'baseline', 'rate rise', '--measure', 'min Y', '--show', 'Y', '--until', '10', '-o', 'a.csv')
            self.assertEqual(typed.returncode, 0, typed.stderr)
            saved = [line.split(',') for line in (Path(d) / 'a.csv').read_text().splitlines()]
            self.assertEqual((len(saved), len({*saved[0]}), len(saved[0])), (403, len(saved[1]), len(saved[1])))       # no name twice
            self.assertEqual((saved[0][0], {row[0] for row in saved[1:]}), ('scenario', {'baseline', 'rate rise'}))
            menu = run(input=choice('compare') + '\nmodel.yml\n\n\nbaseline, rate rise\nmin Y\n10\n\nb.csv\nq\n')
            self.assertEqual((Path(d) / 'b.csv').read_bytes(), (Path(d) / 'a.csv').read_bytes(), menu.stdout + menu.stderr)
            self.assertEqual(run('run', 'model.yml', '--set', 'scenario=rate rise', '--until', '10').returncode, 0)
            self.assertIn('credit crunch', run('sweep', 'model.yml', '--vary', 'scenario=baseline,credit crunch', '--until', '10').stdout)
            self.assertEqual(run('render', 'model.yml', '-o', 'a.svg', '--compare', '--until', '10').returncode, 0)
            asked = run(input=choice('render') + '\nmodel.yml\n\n\n\ny\ny\n\n10\nb.svg\nq\n')
            self.assertEqual((Path(d) / 'b.svg').read_bytes(), (Path(d) / 'a.svg').read_bytes(), asked.stdout + asked.stderr)


def rows(m):
    """What each table does to each of its stocks: {table: {(row, stock): formula}}, however the tables were written."""
    return {t['name']: {(label, c, flow): k for (label, flow), row in t['rows'].items() for c, k in row.items()} for t in m.tables}


class Payments(unittest.TestCase):
    """A payment written once does what the same rows written by hand in every table would do."""
    BY_HAND = {
        'Bank': {'Lending': {'Loans': 'Lend', 'Dep_F': 'Lend'}, 'Repayment': {'Loans': '-Repay', 'Dep_F': '-Repay'}, 'Interest': {'Dep_F': '-Int_L', 'E_B': 'Int_L'},
                 'Wages': {'Dep_F': '-Wages', 'Dep_H': 'Wages'}, 'Consumption': {'Dep_H': '-Cons', 'Dep_F': 'Cons'}, 'Bank spending': {'Dep_F': 'Spend_B', 'E_B': '-Spend_B'}},
        'Firms': {'Lending': {'Dep_F': 'Lend', 'Loans': 'Lend'}, 'Repayment': {'Dep_F': '-Repay', 'Loans': '-Repay'}, 'Interest': {'Dep_F': '-Int_L', 'E_F': '-Int_L'},
                  'Wages': {'Dep_F': '-Wages', 'E_F': '-Wages'}, 'Consumption': {'Dep_F': 'Cons', 'E_F': 'Cons'}, 'Bank spending': {'Dep_F': 'Spend_B', 'E_F': 'Spend_B'}},
        'Households': {'Wages': {'Dep_H': 'Wages', 'E_H': 'Wages'}, 'Consumption': {'Dep_H': '-Cons', 'E_H': '-Cons'}}}
    SECTORS = {'type': 'continuous', 'parameters': {'a': 1, 'b': 2}, 'state_variables': {'K': 100, 'D': 50, 'DH': 30, 'L': 60, 'R': 20, 'B': 40},
               'godley_tables': {'tables': [
                   {'name': 'Firms', 'account': 'D', 'asset_columns': ['K', 'D'], 'liability_columns': ['L'], 'equity_column': 'NF'},
                   {'name': 'People', 'account': 'DH', 'asset_columns': ['DH', 'B'], 'equity_column': 'NP'},
                   {'name': 'Bank', 'account': 'R', 'asset_columns': ['L', 'R'], 'liability_columns': ['D', 'DH'], 'equity_column': 'NB'},
                   {'name': 'State', 'account': 'R', 'liability_columns': ['B', 'R'], 'equity_column': 'NS'}]}}

    def hand_written(self):
        def edit(s):
            del s['payments']
            for t in s['godley_tables']['tables']:
                t['flows'] = [{'label': k, 'entries': v} for k, v in self.BY_HAND[t['name']].items()]
            for n, v in (('E_B', 5), ('E_F', -40), ('E_H', 35)):
                s['state_variables'][n]['initial'] = v
        return changed(BANK, edit)

    def test_same_model_as_rows_by_hand(self):
        hand = self.hand_written()
        self.assertEqual(rows(mky.Model(BANK)), rows(mky.Model(hand)))
        self.assertEqual(mky.run(BANK), mky.run(hand))
        self.assertEqual(mky.build(BANK), mky.build(hand))
        text = mky.build(hand)
        self.assertEqual(mky.edit(text, BANK), text)
        self.assertEqual(rows(mky.Model(mky.read(text))).keys(), {'Private Banks', 'Firms', 'Households'})

    def test_every_kind(self):
        """What each table records, and that all of them balance."""
        cases = [
            (dict(**{'from': 'Bank'}, to='Firms', amount='a', **{'for': 'L'}), {'Firms': {'D': 1, 'L': 1}, 'Bank': {'L': 1, 'D': 1}}),
            (dict(**{'from': 'Firms'}, to='Bank', amount='a', **{'for': 'L'}), {'Firms': {'D': -1, 'L': -1}, 'Bank': {'L': -1, 'D': -1}}),
            (dict(**{'from': 'Firms'}, to='Bank', amount='a'), {'Firms': {'D': -1, 'NF': -1}, 'Bank': {'D': -1, 'NB': 1}}),
            (dict(**{'from': 'Bank'}, to='People', amount='a'), {'People': {'DH': 1, 'NP': 1}, 'Bank': {'DH': 1, 'NB': -1}}),
            (dict(**{'from': 'Firms'}, to='People', amount='a'), {'Firms': {'D': -1, 'NF': -1}, 'People': {'DH': 1, 'NP': 1}, 'Bank': {'D': -1, 'DH': 1}}),
            (dict(**{'from': 'Firms'}, to='State', amount='a'), {'Firms': {'D': -1, 'NF': -1}, 'Bank': {'R': -1, 'D': -1}, 'State': {'R': -1, 'NS': 1}}),
            (dict(**{'from': 'State'}, to='Bank', amount='a'), {'Bank': {'R': 1, 'NB': 1}, 'State': {'R': 1, 'NS': -1}}),
            (dict(**{'from': 'People'}, to='State', amount='a', **{'for': 'B'}), {'People': {'DH': -1, 'B': 1}, 'Bank': {'R': -1, 'DH': -1}, 'State': {'B': 1, 'R': -1}}),
            (dict(**{'from': 'State'}, to='People', amount='a', **{'for': 'B'}), {'People': {'DH': 1, 'B': -1}, 'Bank': {'R': 1, 'DH': 1}, 'State': {'B': -1, 'R': 1}}),
            (dict(**{'from': 'Firms'}, to='Firms', amount='a', **{'for': 'K'}), {'Firms': {'K': 1, 'NF': 1}}),
            (dict(changes={'K': '-a'}), {'Firms': {'K': -1, 'NF': -1}}),
            (dict(changes={'L': '-a'}), {'Firms': {'L': -1, 'NF': 1}, 'Bank': {'L': -1, 'NB': -1}})]
        for p, want in cases:
            with self.subTest(p):
                m = mky.Model({**self.SECTORS, 'payments': [{'label': 'x', **p}]})
                got = {}
                for name, cells in rows(m).items():
                    for (_, c, _), k in cells.items():
                        got.setdefault(name, {})[c] = k
                self.assertEqual(got, want)
                self.assertFalse([w for w in m.warnings if 'balance' in w])

    def test_two_things_at_once_and_other_accounts(self):
        spec = {**self.SECTORS, 'payments': [{'label': 'Repaid and lost', 'from': 'Firms', 'to': 'Bank', 'amount': 'a', 'for': 'L', 'changes': {'L': '-b'}}]}
        m = mky.Model(spec)
        self.assertEqual({t['name']: mky.show(mky.total(*[[mky.V(f) for (_, f), r in t['rows'].items() if r.get('L') == k] for k in (1, -1)])) for t in m.tables if 'L' in dict(t['cols'])},
                         dict.fromkeys(('Firms', 'Bank'), '-a_flow - b_flow'))
        mine = changed(self.SECTORS, lambda s: s['godley_tables']['tables'][0].pop('account'))
        one = mky.Model({**mine, 'payments': [{'label': 'x', 'from': 'Firms', 'to': 'People', 'amount': 'a', 'using': {'Firms': 'D'}}]})
        self.assertEqual(rows(one), rows(mky.Model({**self.SECTORS, 'payments': [{'label': 'x', 'from': 'Firms', 'to': 'People', 'amount': 'a'}]})))

    def test_messages(self):
        go = lambda **p: {**self.SECTORS, 'payments': [{'label': 'x', **p}]}
        ends = {'from': 'Firms', 'to': 'People'}
        cases = {"no Godley table 'Firm' .did you mean Firms": go(**{**ends, 'from': 'Firm'}, amount='a'), 'needs an amount': go(**ends), 'needs both from and to': go(to='Bank', amount='a'),
                 "for is 'LL'": go(**ends, amount='a', **{'for': 'LL'}), 'names net worth': go(**ends, amount='a', **{'for': 'NF'}), 'needs from, to and amount': go(),
                 "changes 'Q', which is in no": go(changes={'Q': 'a'}), 'passes through Bank and changes its net worth by': go(**ends, amount='a', using={'People': 'B'}),
                 'cannot read formula|formula ends early': go(**ends, amount='a *'), 'which neither pays nor is paid': go(**ends, amount='a', using={'State': 'R'}),
                 'payments is a list': {**self.SECTORS, 'payments': {'Wages': {}}}, 'uses wage, which is not defined': go(**ends, amount='wage'),
                 "account is 'E', which is not": changed(go(**ends, amount='a'), lambda s: s['godley_tables']['tables'][0].update(account='E')),
                 'no equity_column': changed(go(**ends, amount='a'), lambda s: s['godley_tables']['tables'][1].pop('equity_column')),
                 'changes nothing': go(**{'from': 'State', 'to': 'State'}, amount='a')}
        for message, spec in cases.items():
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                mky.check(spec)
        bare = changed(self.SECTORS, lambda s: s['godley_tables']['tables'][1].pop('account'))
        with self.assertRaises(mky.MkyError) as e:
            mky.check({**bare, 'payments': [{'label': str(k), **ends, 'amount': 'a'} for k in range(6)]})
        self.assertEqual(len(e.exception.problems), 1)                  # one missing account is one mistake
        self.assertIn("'form' is not used", ' '.join(mky.check({**go(**ends, amount='a'), 'payments': [{'label': 'x', **ends, 'amount': 'a', 'form': 1}]})))

    def test_opening_net_worth(self):
        m = mky.Model(BANK)
        self.assertEqual({n: m.start()[n] for n in m.worked_out}, {'E_B': 5, 'E_F': -40, 'E_H': 35})
        off = changed(BANK, lambda s: s['state_variables']['E_B'].update(initial=0))
        self.assertEqual(mky.check(off), ['Godley table Bank: opening balances are out by 5'])          # an opening value that is given is kept
        named = changed(BANK, lambda s: (s['parameters'].update(L_0={'default': 100}), s['state_variables']['Loans'].update(initial='L_0')))
        self.assertEqual(mky.run(named)['E_F'], mky.run(BANK)['E_F'])
        self.assertEqual(mky.check(named), [])

    def test_long_opening_balances_read_well_and_stay_exact(self):
        third = changed(BANK, lambda s: s['state_variables']['Loans'].update(initial=400 / 3))
        m, text = mky.Model(third), mky.build(third)
        self.assertEqual((m.states['Loans'], m.states['E_F']), ('Loans_0', 'EF_0'))
        self.assertEqual(m.start()['Loans'], 400 / 3)
        cells = re.findall(r'<string>([^<]*_0)</string>', text)
        self.assertTrue({'Loans_0', 'EF_0'} <= {*cells}, cells)
        self.assertFalse([c for c in cells if re.search(r'[\\\\{}]', c)])
        t, got = in_minsky(text, 5)
        self.assertLess(abs({plain(n): v for n, v in got.items()}['Loans'] / mky.run(third, until=t)['Loans'][-1] - 1), 1e-7)
        self.assertEqual(mky.edit(text, mky.read(text)), text)
        taken = changed(third, lambda s: s['parameters'].update(Loans_0={'default': 1}))
        self.assertEqual(mky.Model(taken).states['Loans'], 'Loans0')

    def test_groups_and_discrete_time(self):
        spec = {'name': 'Regions', 'type': 'discrete', 'for_each': {'r': ['n', 's']}, 'parameters': {'G_{r}': 10, 'theta': 0.2},
                'state_variables': {'H_{r}': 50, 'V_{r}': {}}, 'equations': {'T_{r}': 'theta * H_{r}(-1)'},
                'godley_tables': {'tables': [{'name': 'People {r}', 'account': 'H_{r}', 'asset_columns': ['H_{r}'], 'equity_column': 'V_{r}'},
                                             {'name': 'State', 'liability_columns': ['H_n', 'H_s'], 'equity_column': 'V_g'}]},
                'payments': [{'label': 'Spending {r}', 'from': 'State', 'to': 'People {r}', 'amount': 'G_{r}'}, {'label': 'Tax {r}', 'from': 'People {r}', 'to': 'State', 'amount': 'T_{r}'}]}
        self.assertEqual(mky.check(spec), [])
        r = mky.run(spec, until=60)
        self.assertAlmostEqual(r['H_n'][-1], 50, 6)
        self.assertEqual(r['V_g'][0], -100)
        t, got = in_minsky(mky.build(spec), 20)
        self.assertAlmostEqual({plain(n): v for n, v in got.items()}[plain('H_{s}')], mky.run(spec, until=t)['H_s'][-1])


class Checking(unittest.TestCase):
    DEMOS = [kept(n) for n in ('credit_crunch', 'rate_hike')]

    def test_every_mistake_at_once(self):
        def spoil(s):
            s['equations']['r_L']['formula'] = 'r_P + spred'
            s['equations']['Y']['formula'] = 'Con + Inv +'
            s['minsky_plots']['widgets'][0]['ports']['y_left'][0]['variable'] = 'YY'
            s['scenarios']['rate rise']['r_br'] = 1
            s['payments'][0]['to'] = 'Household'
            s['expect'][0]['steady'] = ['Yx']
        with self.assertRaises(mky.MkyError) as e:
            mky.check(changed(self.DEMOS[0], spoil))
        said = e.exception.problems
        self.assertEqual(len(said), 6, said)
        for part in ('did you mean spread', 'formula ends early', "uses 'YY'", 'did you mean r_bar', 'did you mean Households', 'Yx is not in the model'):
            self.assertEqual(sum(part in x for x in said), 1, part)
        self.assertTrue(str(e.exception).startswith('6 problems\n  1. '))
        with self.assertRaises(mky.MkyError) as e:
            mky.check({**SIM, 'equations': {**SIM['equations'], 'C': 'alpha_1 * YDD', 'Y': 'C + GG'}})
        self.assertEqual(len(e.exception.problems), 2, e.exception.problems)

    def test_tables_that_disagree_say_how(self):
        spec = changed(Payments().hand_written(), lambda s: s['godley_tables']['tables'][1]['flows'].pop(3))
        with self.assertRaisesRegex(mky.MkyError, r'Dep_F changes differently in table Bank and table Firms: table Bank less table Firms leaves - Wages\.'):
            mky.check(spec)

    def test_units(self):
        cases = {'spread works out in 1/\\$ year in equation r_L': ('r_L', 'r_P + spread * Loans'), 'Cons is in \\$/year, but K is in \\$': ('Y', 'Cons + Inv + K'),
                 'equation debt_ratio: debt_ratio is in a pure number, but Loans is in': ('debt_ratio', 'Loans')}
        for message, (n, f) in cases.items():
            spec = changed(self.DEMOS[0], lambda s: (s['equations'][n].update(formula=f), s['equations']['debt_ratio'].update(unit='share')) if n == 'debt_ratio' else s['equations'][n].update(formula=f))
            with self.subTest(message):
                self.assertRegex('\n'.join(mky.check(spec)), message)
        for spec in (*self.DEMOS, *MODELS.values()):
            with self.subTest(spec['name']):
                self.assertEqual([w for w in mky.check(spec, FILES) if w.startswith('units')], [])
        meant = changed(self.DEMOS[0], lambda s: (s['equations']['r_L'].update(formula='r_P + spread * Loans'), s['parameters']['spread'].update(unit='1/$ year')))
        self.assertEqual(mky.check(meant), [])
        for text, want in {'$ per year': {'$': 1, 'time': -1}, 'share of output': {}, 'years': {'time': 1}, '1/$ year': {'$': -1, 'time': -1}, '$/person/year': {'$': 1, 'person': -1, 'time': -1},
                           'USD/quarter': {'$': 1, 'time': -1}, 'constant 2015 prices': None, '': None}.items():
            self.assertEqual(mky.dimensions(text), want, text)

    def test_units_end_when_one_is_missing(self):
        spec = {'name': 'Homes', 'type': 'continuous', 'simulation': {'tmax': 10, 'time_unit': 'year'},
                'parameters': {'begun': {'default': .02, 'unit': '1/year'}, 'move': {'default': 10, 'unit': 'year'}, **{n: {'default': v} for n, v in {'build': 2, 'wear': .02, 'eps': 1, 'dear': 1, 'done': 2}.items()}},
                'state_variables': {'H': {'initial': 100}, 'U': {'initial': 4}},
                'equations': {'starts': {'formula': 'begun * H * dear ^ eps'}, 'sales': {'formula': 'H / move + done'}},
                'derivatives': [{'state_for': 'H', 'formula': 'done - wear * H'}, {'state_for': 'U', 'formula': 'starts - 3 * U / build'}]}
        p = subprocess.run([sys.executable, '-c', 'import json, mky, sys; print(mky.check(json.load(sys.stdin)))'], cwd=HERE, input=json.dumps(spec), capture_output=True, text=True, timeout=30)
        self.assertEqual((p.stdout.strip(), p.stderr), ('[]', ''))

    def test_unused_parameters(self):
        spare = changed(BANK, lambda s: s['parameters'].update(spare={'default': 1}))
        self.assertEqual(mky.check(spare), ['parameter spare is not used by anything'])
        self.assertEqual(mky.check({**spare, 'scenarios': {'baseline': {}, 'dear': {'r_L': 'r_L + spare'}}}), [])
        self.assertEqual(mky.check({**spare, 'scenarios': {'baseline': {}, 'dear': {'spare': 2}}}), ['parameter spare is not used by anything'])

    def test_verify(self):
        for spec in (*self.DEMOS, BANK):
            with self.subTest(spec['name']):
                r = mky.verify(spec)
                self.assertTrue(r['ok'], r)
                self.assertEqual((r['errors'], r['warnings']), ([], []))
                self.assertEqual(len(r['expect']), len(spec['expect']))
        self.assertEqual(mky.verify(self.DEMOS[0])['net_worth'], {'E_F': 130, 'E_H': 170})
        weak = mky.verify(changed(self.DEMOS[0], lambda s: s['scenarios']['credit crunch'].update(crunch=0.05)))
        self.assertFalse(weak['ok'])
        self.assertIn('Output falls about 6% while the crunch lasts', [x['says'] for x in weak['expect'] if not x['holds']])
        cases = {**BANK, 'scenarios': {'baseline': {}, 'dear': {'r_L': 0.1, 'from': 10}}}
        a, b, c = (mky.run(cases, s) for s in ({'scenario': 'baseline'}, {'scenario': 'dear'}, {'scenario': 'dear', 'tau_H': 2}))
        got = [x['value'] for x in mky.verify({**cases, 'expect': [{'scenario': 'dear', 'measure': 'min Y', 'minus': 'baseline', 'below': 0}, {'scenario': 'dear', 'set': {'tau_H': 2}, 'measure': 'max Y', 'minus': 'dear', 'above': 0},
                                                                   {'scenario': 'dear', 'measure': 'growth Y', 'minus': 'baseline', 'below': 0}]})['expect']]
        self.assertEqual(got[:2], [min(b['Y']) - min(a['Y']), max(c['Y']) - max(b['Y'])])
        self.assertAlmostEqual(got[2], b['Y'][-1] / b['Y'][0] - a['Y'][-1] / a['Y'][0])
        moving = mky.verify({**BANK, 'expect': [{'steady': ['r_L', 'Y'], 'within': 0.5}]})['expect'][0]
        self.assertEqual((moving['holds'], moving['worst']), (False, 'Y'))
        broken = mky.verify(changed(BANK, lambda s: s['equations'].update(Y='velocity * Dep')))
        self.assertEqual((broken['ok'], len(broken['errors'])), (False, 1))
        short = mky.verify(changed(BANK, lambda s: s['equations'].update(Cons={'formula': '80'})))
        self.assertRegex(' '.join(short['warnings']), 'Dep_H falls below 0 at t = ')
        with self.assertRaisesRegex(mky.MkyError, 'for the text of a .mky, pass read'):
            mky.run(mky.build(BANK))

    def test_expect_messages(self):
        cases = {'write one of above, below and between': {'measure': 'last Y'}, 'cannot measure': {'measure': 'final Y', 'above': 1}, 'Yy is not in the model .did you mean': {'measure': 'last Yy', 'above': 1},
                 'write two numbers': {'measure': 'last Y', 'between': 3}, 'above is .*write a number': {'measure': 'last Y', 'above': 'high'}, 'not one of the scenarios': {'scenario': 'boom', 'measure': 'last Y', 'above': 1},
                 'write one of measure': {'above': 1}, 'is not a shape.*did you mean growing swings': {'behavior': {'Y': 'growing swing'}}, 'gives each variable a shape': {'behavior': ['Y']},
                 'takes no number to compare': {'behavior': {'Y': 'settles'}, 'above': 1}, 'the time to judge from': {'behavior': {'Y': 'settles'}, 'from': 'soon'}, 'write one of .*steady': {'behavior': {'Y': 'settles'}, 'steady': 'Y'}, 'steady takes only within': {'steady': ['Y'], 'above': 1}, 'sets hike, which is not a parameter': {'set': {'hike': 1}, 'measure': 'last Y', 'above': 1},
                 'margin is -1; write a number above 0': {'measure': 'last Y', 'above': 1, 'margin': -1}, 'margin goes with': {'steady': ['Y'], 'margin': 1}, 'when.*write one of measure': {'measure': 'last Y', 'above': 1, 'when': {'above': 1}},
                 'when: .*Yy is not in the model': {'measure': 'last Y', 'above': 1, 'when': {'measure': 'last Yy', 'above': 1}}, 'when.*says': {'measure': 'last Y', 'above': 1, 'when': {'measure': 'last Y', 'above': 1, 'says': 'x'}}}
        for message, x in cases.items():
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                mky.check({**BANK, 'expect': [x]})
        with self.assertRaisesRegex(mky.MkyError, 'expect is a list'):
            mky.check({**BANK, 'expect': {'Y': 1}})

    def test_stress(self):
        # x' = a x from x = 1, so x ends below 1 exactly when a < 0, whatever b is
        spec = {**small('a * x', {'y': 'b'}, a=-0.5, b=1), 'expect': [{'measure': 'last x', 'below': 1, 'says': 'x shrinks'}, {'measure': 'last y', 'above': 0},
                                                                       {'measure': 'last x', 'set': {'a': 0.1}, 'above': 1}, {'measure': 'at 999 x', 'above': 0}]}
        spec['simulation'] = {**spec['simulation'], 'tmax': 5}
        before = copy.deepcopy(spec)
        ticks = []
        found = mky.stress(spec, {'a': (-1, 1), 'b': (1, 2)}, cases=60, progress=lambda i, n: ticks.append((i, n)))
        self.assertEqual((spec, ticks[-1], len(ticks)), (before, (282, 282), 282))              # 21 more for each setting that may tip the first one
        shrinks, always, own, never = found
        for c in shrinks['cases']:
            self.assertEqual(c['holds'], c['settings']['a'] < 0)
            self.assertAlmostEqual(c['value'], math.exp(5 * c['settings']['a']), 4)
        self.assertEqual(shrinks['held'] + shrinks['broken'], 60)
        self.assertEqual(shrinks['closest']['settings']['a'] > 0, True)
        self.assertEqual((next(iter(shrinks['separates'])), shrinks['separates']['a']['apart']), ('a', 1))
        self.assertLess(shrinks['separates']['b']['apart'], 0.6)
        self.assertTrue(-0.001 < shrinks['tips']['a']['held'] < 0 <= shrinks['tips']['a']['broken'] < 0.001, shrinks['tips'])
        self.assertNotIn('b', shrinks['tips'])
        self.assertEqual([(x['held'], x['broken'], x['unsolved'], x['closest'], x['separates']) for x in (always, own)], [(60, 0, 0, None, {})] * 2)
        self.assertEqual((never['unsolved'], 'error' in never['cases'][0]), (60, True))
        one = mky.stress(spec, {'a': (-1, 1), 'b': (1, 2)}, cases=60, only=[1])
        self.assertEqual(one, [shrinks])
        self.assertNotEqual(mky.stress(spec, {'a': (-1, 1), 'b': (1, 2)}, cases=60, only=1, seed=2), one)
        self.assertEqual(mky.stress(spec, {'b': (1, 2)}, cases=5, only=1, set={'a': 0.2})[0]['broken'], 5)
        # with scenarios: minus takes the same draw for both runs
        cases = {**BANK, 'scenarios': {'baseline': {}, 'dear': {'r_L': 0.1, 'from': 10}}, 'expect': [{'scenario': 'dear', 'measure': 'last Y', 'minus': 'baseline', 'below': 0}]}
        for c in mky.stress(cases, {'omega': (0.5, 0.7)}, cases=3)[0]['cases']:
            a, b = (mky.run(cases, {**c['settings'], 'scenario': s})['Y'][-1] for s in ('dear', 'baseline'))
            self.assertEqual(c['value'], a - b)

    def test_stress_in_several_processes(self):
        spec = {**small('a * x', {'y': 'b'}, a=-0.5, b=1), 'expect': [{'measure': 'last x', 'below': 1}, {'measure': 'last y', 'above': 1.5, 'margin': 0.1}, {'behavior': {'x': 'settles'}}, {'measure': 'at 999 x', 'above': 0}]}
        vary, all_ticks, found = {'a': (-1, 1), 'b': (1, 2)}, [], []
        for workers in (1, 3):
            ticks = []
            found.append(mky.stress(spec, vary, cases=20, workers=workers, progress=lambda *x: ticks.append(x)))
            all_ticks.append(ticks)
        self.assertEqual(repr(found[0]), repr(found[1]))
        self.assertTrue(found[0][0]['tips'] and found[0][1]['tips'])
        self.assertEqual(all_ticks[0], all_ticks[1])
        self.assertEqual(all_ticks[0][-1], (len(all_ticks[0]),) * 2)
        for wrong in (0, 2.5, 'all'):
            with self.assertRaisesRegex(mky.MkyError, 'workers is .*write how many processes'):
                mky.stress(spec, vary, cases=2, workers=wrong)
        # a caller that is not a file, a process that fails and one that is gone
        script = f'import sys, yaml; sys.path.insert(0, {str(HERE)!r}); import mky\nprint(mky.stress(yaml.safe_load({yaml.safe_dump(spec)!r}), {vary!r}, cases=4, only=1, workers=2)[0]["held"])'
        done = subprocess.run([sys.executable, '-'], input=script, capture_output=True, text=True)
        self.assertEqual((done.stdout.strip().isdecimal(), done.stderr), (True, ''))
        setup = (spec, None, [1], {}, None)
        with mky._Workers(2, setup, lambda: None) as crew, self.assertRaisesRegex(mky.MkyError, 'Traceback(?s:.*)no_such_piece'):
            crew.do([('no_such_piece',)])
        with mky._Workers(2, setup, lambda: None) as crew, self.assertRaisesRegex(mky.MkyError, 'stopped before it was done'):
            crew.children[0].kill()
            crew.children[1].kill()
            crew.do([('case', {'a': 0.1})] * 4)

    def test_a_sandbox_may_refuse_what_only_workers_need(self):
        spec = {**small('a * x', a=-0.5), 'expect': [{'measure': 'last x', 'below': 1}]}
        script = f"""
import builtins, sys, yaml
real = builtins.__import__
def guarded(name, scope=None, *rest):
    if (scope or {{}}).get('__name__') == 'mky' and name in ('multiprocessing', 'pickle', 'queue', 'subprocess', 'threading'):
        raise ImportError(name + ' refused')
    return real(name, scope, *rest)
builtins.__import__ = guarded
sys.path.insert(0, {str(HERE)!r})
import mky
spec = yaml.safe_load({yaml.safe_dump(spec)!r})
mky.build(spec), mky.verify(spec), mky.run(spec), mky.render(spec)
print(mky.stress(spec, {{'a': (-1, -0.1)}}, cases=4)[0]['held'])
try:
    mky.stress(spec, {{'a': (-1, -0.1)}}, cases=4, workers=2)
except ImportError as e:
    print(e)
"""
        done = subprocess.run([sys.executable, '-'], input=script, capture_output=True, text=True)
        self.assertEqual((done.stdout.split('\n')[1:], done.stderr), (['pickle refused', ''], ''))

    def test_blow_ups_settle_what_they_can(self):
        # x' = x^2 from x = 1 grows without limit at t = 1, and y falls with it
        spec = {**small('x ^ 2', {'y': '5 - x', 'z': '2'}), 'simulation': {'t0': 0, 'tmax': 3, 'time_unit': 'year'}}
        for what, want in (({'measure': 'max x', 'above': 50}, True), ({'measure': 'max x', 'below': 50}, False), ({'measure': 'last x', 'below': 2}, False), ({'measure': 'last x', 'between': [0, 9]}, False),
                           ({'measure': 'min y', 'below': 0}, True), ({'measure': 'growth x', 'above': 3}, True), ({'measure': 'swing x', 'above': 3}, True), ({'measure': 'at 0.5 x', 'between': [1.9, 2.1]}, True),
                           ({'measure': 'max x from 0.2 to 0.5', 'between': [1.9, 2.1]}, True), ({'measure': 'first x from 0.5', 'below': 1.9}, False), ({'measure': 'max x from 0.5', 'above': 50}, True), ({'measure': 'max z from 2', 'above': 1}, None),
                           ({'measure': 'first x', 'above': 2}, False), ({'steady': ['z', 'x']}, False), ({'measure': 'last z', 'above': 1}, None), ({'measure': 'at 2 x', 'above': 1}, None),
                           ({'measure': 'min x', 'above': 0}, None), ({'steady': 'z'}, None)):
            with self.subTest(what):
                found = mky.verify({**spec, 'expect': [what]})
                row, case = found['expect'][0], mky.stress({**spec, 'expect': [what]}, {'u': (0, 1)} if 'u' in spec['parameters'] else {'x': (1, 1.1)}, cases=1)[0]
                self.assertFalse(found['ok'])                               # the run still stops, which is an error of its own
                self.assertEqual(('error' in row, row['holds']), (want is None, bool(want)), row)
                self.assertEqual((case['held'], case['broken'], case['unsolved']), {True: (1, 0, 0), False: (0, 1, 0), None: (0, 0, 1)}[want])

    def test_a_claim_with_a_condition(self):
        # x' = a x from x = 1: with a below 0 there is nothing to stop, and b takes a down to a - b
        spec = {**small('(a - b * cure) * x', a=0.4, b=1, cure=0), 'scenarios': {'alone': {}, 'cured': {'cure': 1}}}
        spec['simulation'] = {**spec['simulation'], 'tmax': 5}
        claim = {'scenario': 'cured', 'measure': 'last x', 'below': 1, 'when': {'scenario': 'alone', 'measure': 'last x', 'above': 1}, 'says': 'The cure works where x grows'}
        one = {**spec, 'expect': [claim]}
        self.assertIs(mky.verify(one)['expect'][0]['holds'], True)
        found = mky.stress(one, {'a': (-1, 2), 'b': (0.5, 1.5)}, cases=60)[0]
        for c in found['cases']:
            a, b = c['settings'].values()
            self.assertEqual((c['holds'], c.get('why')), (None, 'condition not met') if a < 0 else (a < b, None))
        self.assertEqual(found['aside'], sum(c['settings']['a'] < 0 for c in found['cases']))
        self.assertEqual(found['held'] + found['broken'] + found['aside'], 60)
        self.assertGreater(min(found['held'], found['broken'], found['aside']), 0)
        self.assertAlmostEqual(found['tips']['a']['held'], 1, 2)                  # not 0, where the condition stops holding
        off = mky.verify(changed(one, lambda s: s['parameters']['a'].update(default=-0.4)))
        self.assertEqual((off['ok'], off['expect'][0]['holds'], off['expect'][0]['verdict'], len(off['untested'])), (True, None, 'condition not met', 1))
        self.assertRegex(off['untested'][0], 'NOT TESTED.*condition does not hold here: last x is 0.135335, wanted above 1')
        same = {**spec, 'expect': [{'scenario': 'cured', 'set': {'a': 3}, 'measure': 'last x', 'above': 5, 'when': {'measure': 'max x', 'above': 2}}]}
        self.assertIs(mky.verify(same)['expect'][0]['holds'], True)           # left out, the scenario and set are those of the claim
        short = {**spec, 'expect': [{**claim, 'set': {'a': -0.4}, 'when': {'scenario': 'alone', 'behavior': {'x': 'settles'}}, 'until': 1}]}
        self.assertRegex(mky.verify(short)['untested'][0], 'NOT TESTED.*its condition is too short to tell')

    def test_a_margin_counts_for_neither_side(self):
        spec = {**small('0 * x', {'y': 'a'}, a=0.4), 'expect': [{'measure': 'last y', 'below': 0, 'margin': 0.5}, {'measure': 'last y', 'between': [-0.6, 0.6], 'margin': 0.1}]}
        found = mky.verify(spec)
        self.assertEqual([(x['holds'], x['wanted']) for x in found['expect']], [(None, 'below 0 by more than 0.5'), (True, 'between -0.6 and 0.6 by more than 0.1')])
        self.assertRegex(found['untested'][0], 'TOO CLOSE to call.*within 0.5 of the limit')
        below, inside = mky.stress(spec, {'a': (-1, 1)}, cases=60)
        side = lambda v, out: None if out else v
        for c, d in zip(below['cases'], inside['cases']):
            a = c['settings']['a']
            self.assertIs(c['holds'], side(a < 0, abs(a) <= 0.5))
            self.assertIs(d['holds'], side(abs(a) < 0.6, 0.5 <= abs(a) <= 0.7))
        self.assertEqual(below['held'] + below['broken'] + below['close'], 60)
        values = sorted(c['settings']['a'] for c in below['cases'])
        self.assertEqual(below['spread'], (values[0], (values[29] + values[30]) / 2, values[-1]))
        self.assertTrue(-0.52 < below['tips']['a']['held'] <= -0.5 and 0.5 <= below['tips']['a']['broken'] < 0.52, below['tips'])

    def test_a_difference_from_a_run_that_blows_up(self):
        # x grows without limit at t = 1 unless tamed; y falls with it, and z never moves
        spec = {**small('(1 - tame) * x ^ 2', {'y': '5 - x', 'z': '2'}, tame=0), 'scenarios': {'wild': {}, 'tamed': {'tame': 1}}, 'simulation': {'t0': 0, 'tmax': 3}}
        for claim, want in (({'scenario': 'tamed', 'measure': 'max x', 'minus': 'wild', 'below': 0}, True), ({'scenario': 'tamed', 'measure': 'last x', 'minus': 'wild', 'below': -5}, True),
                            ({'scenario': 'tamed', 'measure': 'last x', 'minus': 'wild', 'above': 0}, False), ({'scenario': 'wild', 'measure': 'max x', 'minus': 'tamed', 'above': 9, 'margin': 2}, True),
                            ({'scenario': 'tamed', 'measure': 'min y', 'minus': 'wild', 'above': 3}, True), ({'scenario': 'tamed', 'measure': 'last z', 'minus': 'wild', 'below': 1}, None),
                            ({'scenario': 'wild', 'set': {'x': 1.1}, 'measure': 'max x', 'minus': 'wild', 'above': 0}, None), ({'scenario': 'tamed', 'measure': 'at 0.5 x', 'minus': 'wild', 'between': [-1.1, -0.9]}, True)):
            with self.subTest(claim):
                case = mky.stress({**spec, 'expect': [claim]}, {'y_0' if 'y_0' in spec['parameters'] else 'x': (0.99, 1.01)} if 'x' not in claim.get('set', {}) else {'tame': (0, 0.01)}, cases=1)[0]
                self.assertEqual((case['held'], case['broken'], case['unsolved']), {True: (1, 0, 0), False: (0, 1, 0), None: (0, 0, 1)}[want])

    def test_lines_that_hide_each_other(self):
        plot = lambda left, right=(), **x: {'widgets': [{'title': 'P', 'ports': {'y_left': [{'variable': v} for v in left], 'y_right': [{'variable': v} for v in right], **x}}]}
        base = small('-a * x', {'y': '3 + 2 * x', 'z': 'x ^ 3', 'k': '4'}, a=0.5)
        said = lambda p: [w for w in mky.verify({**base, 'minsky_plots': p})['warnings'] if 'on top of each other' in w]
        self.assertRegex(' '.join(said(plot(['x'], ['y']))), "plot 'P': x and y lie on top of each other")
        for p in (plot(['x', 'y']), plot(['x'], ['z']), plot(['x', 'k']), plot(['z'], ['y'], x='x')):
            self.assertEqual(said(p), [])

    def test_a_section_that_loops_empty(self):
        spec = changed(BANK, lambda s: s.setdefault('canvas', {}).pop('sections', None))
        loop = max((x for x, _ in mky.Model(spec).loops), key=len)
        moving = [n for n in loop if n in mky.Model(spec).nodes]
        spec['canvas']['sections'] = [{'title': 'Most', 'equations': moving[1:]}, {'title': 'One', 'equations': moving[:1]}]
        self.assertEqual(len([w for w in mky.check(spec) if "section 'One' is not drawn" in w and "'Most'" in w]), 1)

    def test_net_worth_follows_an_opening_stock(self):
        spec = Scenarios.DEMO
        m = mky.Model(spec)
        n = next(iter(m.worked_out))
        table = next(t for t in m.tables if n in dict(t['cols']))
        stock = next(c for c, _ in table['cols'] if c != n and m.start()[c])
        out = mky.run(spec, {stock: m.start()[stock] + 10}, 1)
        self.assertAlmostEqual(abs(out[n][0] - m.start()[n]), 10)
        for t in m.tables:
            self.assertAlmostEqual(sum(mky.SIDE[k] * out[c][0] for c, k in t['cols']), 0)

    def test_opening_formulas_follow_the_settings(self):
        spec = {'name': 'Bank', 'type': 'continuous', 'parameters': {'L_0': {'default': 120}, 'B_0': {'default': 80}, 'cap': {'default': 0.12}, 'r': {'default': 0.03, 'range': [0, 0.1]}},
                'state_variables': {'L': {'initial': 'L_0'}, 'B': {'initial': 'B_0'}, 'D': {'initial': 'L_0 + B_0 - cap * L_0'}, 'seen': {'initial': '2 * E'}, 'odd': {'initial': 'L_0 / 7'}, 'inv': {'initial': '1 / cap'}},
                'godley_tables': {'tables': [{'name': 'Bank', 'asset_columns': ['L', 'B'], 'liability_columns': ['D'], 'equity_column': 'E', 'flows': [{'label': 'Loans', 'entries': {'L': 'new', 'D': 'new'}}]}]},
                'equations': {'new': {'formula': 'r * L'}}, 'derivatives': [{'state_for': n, 'formula': '0'} for n in ('seen', 'odd', 'inv')], 'simulation': {'tmax': 5}}
        first = lambda **s: {n: v[0] for n, v in mky.run(spec, s).items()}
        self.assertEqual([round(first()[n], 9) for n in ('L', 'D', 'E')], [120, 185.6, 14.4])
        more = first(L_0=200)
        for n, want in {'L': 200, 'D': 256, 'E': 24, 'seen': 48, 'odd': 200 / 7}.items():
            self.assertAlmostEqual(more[n], want, msg=n)
        by_hand = changed(spec, lambda s: s['parameters']['L_0'].update(default=200))
        for n, v in mky.run(by_hand).items():           # as if the file had been written with that number
            self.assertAlmostEqual(more[n], v[0], msg=n)
        own = first(L_0=200, D=250)                     # what is set itself stays, and net worth takes the rest
        self.assertAlmostEqual(own['D'], 250)
        self.assertAlmostEqual(own['E'], 30)
        self.assertAlmostEqual(first(L=200)['D'], 185.6)
        self.assertAlmostEqual(mky.sweep(spec, {'L_0': [200]}, ['first D'])[0]['first D'], 256)
        held = {**spec, 'expect': [{'set': {'L_0': 200}, 'measure': 'first D', 'above': 255}, {'measure': 'first E', 'above': 5}]}
        self.assertTrue(mky.verify(held)['ok'])
        self.assertEqual([x['held'] for x in mky.stress(held, {'B_0': (50, 100), 'cap': (.1, .2)}, only=[2], cases=5)], [5])
        with self.assertRaisesRegex(mky.MkyError, 'the opening value of inv cannot be calculated with these settings'):
            first(cap=0)
        self.assertEqual(mky.check(spec), [])
        warned = mky.check({**spec, 'canvas': {'controls': ['r', 'cap', 'B_0']}})
        self.assertEqual([re.search(r'slider of (\w+) does not move the opening value of (.*) in Minsky', w).groups() for w in warned], [('cap', 'D and inv'), ('B_0', 'D')])
        lagged = {'name': 'Lag', 'type': 'discrete', 'parameters': {'a': {'default': 5}}, 'state_variables': {'S': {'initial': '2 * a'}},
                  'equations': {'was': {'formula': 'S(-1)'}}, 'derivatives': [{'state_for': 'S', 'formula': '1'}], 'simulation': {'tmax': 3}}
        self.assertEqual({n: v[0] for n, v in mky.run(lagged, {'a': 8}).items()}, {n: v[0] for n, v in mky.run(changed(lagged, lambda s: s['parameters']['a'].update(default=8))).items()})

    def test_stress_ranges_in_the_model(self):
        spec = {**small('a * x', {'y': 'b'}, a=-0.5, b=1), 'expect': [{'measure': 'last x', 'below': 1}]}
        kept = {**spec, 'stress': {'a': [-1, 1], 'b': [1, 2]}}
        want = mky.stress(spec, {'a': (-1, 1), 'b': (1, 2)}, cases=20)
        self.assertEqual(mky.stress(kept, cases=20), want)
        self.assertEqual({*mky.stress(kept, {'a': (-1, 0)}, cases=2)[0]['cases'][0]['settings']}, {'a'})
        self.assertEqual((mky.build(kept), mky.verify(kept)['warnings']), (mky.build(spec), mky.verify(spec)['warnings']))
        for message, given in (('is not a parameter or opening stock', {'aa': [0, 1]}), ('write its lowest and highest', {'a': [1, 0]}), ('stress gives each setting', [1])):
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                mky.build({**spec, 'stress': given})
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'm.yml').write_text(yaml.safe_dump(kept), encoding='utf-8')
            run = lambda *a: subprocess.run([sys.executable, str(HERE / 'mky.py'), *a], cwd=d, capture_output=True, text=True)
            typed, told = run('stress', 'm.yml', '--cases', '5', '-o', 'c.csv'), run('stress', 'm.yml', '--cases', '5', '--vary', 'a=-1:1', 'b=1:2')
            self.assertEqual((typed.returncode, typed.stdout.replace('wrote c.csv', '').strip()), (0, told.stdout.strip()))
            self.assertEqual((Path(d) / 'c.csv').read_text().splitlines()[0], 'expectation,says,a,b,value,outcome')

    def test_stress_messages(self):
        spec = {**small('a * x', a=-0.5), 'expect': [{'measure': 'last x', 'below': 1}]}
        cases = {'nothing to test': lambda: mky.stress({**spec, 'expect': []}, {'a': (0, 1)}), 'did you mean a': lambda: mky.stress(spec, {'aa': (0, 1)}),
                 'write its lowest and highest': lambda: mky.stress(spec, {'a': (1, 0)}), 'say what to vary': lambda: mky.stress(spec, {}),
                 'both varied and set': lambda: mky.stress(spec, {'a': (0, 1)}, set={'a': 1}), 'no expectation 2': lambda: mky.stress(spec, {'a': (0, 1)}, only=[2]),
                 'whole number of 1 or more': lambda: mky.stress(spec, {'a': (0, 1)}, cases=0), 'names its own scenario': lambda: mky.stress(spec, {'a': (0, 1)}, set={'scenario': 1})}
        for message, f in cases.items():
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                f()

    def test_stress_from_a_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'm.yml').write_text(yaml.safe_dump({**small('a * x', {'y': 'b'}, a=-0.5, b=1), 'expect': [
                {'measure': 'last x', 'below': 1, 'says': 'x shrinks'}, {'measure': 'last y', 'above': 0}]}), encoding='utf-8')
            run = lambda *a, **k: subprocess.run([sys.executable, str(HERE / 'mky.py'), *a], cwd=d, capture_output=True, text=True, **k)
            typed = run('stress', 'm.yml', '--vary', 'a=-0.1:0.1', '--set', 'b=2', '--only', '1', '--cases', '20', '--seed', '3', '--until', '4', '-o', 'c.csv')
            self.assertEqual(typed.returncode, 0, typed.stderr)
            self.assertRegex(typed.stdout, r'(?s)20 random cases, seed 3.*last x below 1  .x shrinks.*Broken closest.*with a=0\.0.*not a proof')
            rows = (Path(d) / 'c.csv').read_text().splitlines()
            self.assertEqual((rows[0], len(rows)), ('expectation,says,a,value,outcome', 21))
            menu = run(input=choice('stress') + '\nm.yml\na=-0.1:0.1\nb=2\n1\n20\n3\n4\n2\nc2.csv\nq\n')
            self.assertIn(typed.stdout.replace('c.csv', 'c2.csv'), menu.stdout)
            self.assertEqual((Path(d) / 'c2.csv').read_text().splitlines(), rows)
            self.assertIn('write name=lowest:highest', run('stress', 'm.yml', '--vary', 'a=1,2').stderr)

    def test_conditions_and_margins_from_a_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'm.yml').write_text(yaml.safe_dump({**small('0 * x', {'y': 'a'}, a=-0.5), 'expect': [
                {'measure': 'last y', 'below': 0, 'margin': 0.6}, {'measure': 'last y', 'above': 0, 'when': {'measure': 'last y', 'above': 0.2}}]}), encoding='utf-8')
            run = lambda *a: subprocess.run([sys.executable, str(HERE / 'mky.py'), *a], cwd=d, capture_output=True, text=True)
            typed = run('verify', 'm.yml')
            self.assertEqual(typed.returncode, 0, typed.stderr)
            self.assertRegex(typed.stdout, r'(?s)TOO CLOSE last y is -0.5, wanted below 0 by more than 0.6.*NOT TESTED last y is not judged.*2 of 2 expectations.*needs stress')
            typed = run('stress', 'm.yml', '--vary', 'a=-1:1', '--cases', '30', '-o', 'c.csv')
            self.assertRegex(typed.stdout, r'(?s)held +broken +too close +set aside +lowest +middle +highest\n')
            self.assertEqual({r.rsplit(',', 1)[1] for r in (Path(d) / 'c.csv').read_text().splitlines()[1:]}, {'held', 'broken', 'about the same', 'condition not met'})

    def test_verify_from_a_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            good, bad = Path(d) / 'good.yml', Path(d) / 'bad.yml'
            good.write_text(yaml.safe_dump(BANK, sort_keys=False), encoding='utf-8')
            bad.write_text(yaml.safe_dump({**BANK, 'expect': [{'measure': 'last Y', 'above': 100, 'says': 'Output doubles'}]}, sort_keys=False), encoding='utf-8')
            run = lambda *a, **k: subprocess.run([sys.executable, str(HERE / 'mky.py'), *a], cwd=d, capture_output=True, text=True, **k)
            typed = run('verify', 'good.yml')
            self.assertEqual(typed.returncode, 0, typed.stderr)
            self.assertIn('opening net worth: E_B 5, E_F -40, E_H 35', typed.stdout)
            self.assertIn(typed.stdout, run(input=choice('verify') + '\ngood.yml\nq\n').stdout)
            typed = run('verify', 'bad.yml')
            self.assertEqual(typed.returncode, 1)
            self.assertRegex(typed.stdout, r'FAILS  last Y is 17.5697, wanted above 100  .Output doubles')
            self.assertIn('1 of 1 expectations do not hold', typed.stderr)


class Behavior(unittest.TestCase):
    """Shapes of paths whose shape is known without the classifier."""
    SHOWN = {
        'settles straight': [(lambda t: 100 - 20 * math.exp(-t / 5), (25, 80, 400)), (lambda t: -5 + 8 * math.exp(-t / 3), (15, 60))],
        'overshoots': [(lambda t: 1 - math.exp(-.7 * t) * (math.cos(.7 * t) + math.sin(.7 * t)), (12, 30, 100))],
        'shrinking swings': [(lambda t: math.exp(-.1 * t) * math.cos(.5 * t), (40, 100, 400)), (lambda t: 500 + math.exp(-.01 * t) * math.cos(.5 * t), (40, 200, 1000))],
        'steady swings': [(lambda t: 5 + math.sin(t), (20, 100, 400)), (lambda t: math.sin(t) + .8 * math.sin(2 * t), (40, 80, 150))],
        'irregular': [(lambda t: math.sin(t) + .7 * math.sin(1.618 * t), (60, 150, 400))],
        'steady growth': [(lambda t: 100 * math.exp(.03 * t), (10, 50, 300)), (lambda t: 50 - 2 * t, (10, 100)), (lambda t: 100 * math.exp(.03 * t) * (1 + .05 * math.sin(.8 * t)), (40, 160, 400))],
        'runs away': [(lambda t: 100 + .1 * math.exp(.3 * t), (20, 60, 120)), (lambda t: 1 / (1 - t / 30), (25, 29.9)), (lambda t: 100 - math.exp(.2 * t), (20, 100))],
        'growing swings': [(lambda t: math.exp(.05 * t) * math.sin(t), (20, 40, 200))]}

    @staticmethod
    def seen(f, end, count=200):
        t = [end * i / count for i in range(count + 1)]
        got = mky.shape(t, [f(u) for u in t], coarse=count == 200)
        return Behavior.seen(f, end, min(4000, int(end / got['every']) + 1)) if got['every'] else got

    @staticmethod
    def judged(spec, claims, **more):
        return mky.verify({**spec, 'expect': [{'behavior': claims, **more}]})

    def test_every_shape_at_several_lengths(self):
        self.assertEqual({*self.SHOWN, 'settles'}, {*mky.SHAPES})
        for name, paths in self.SHOWN.items():
            for k, (f, ends) in enumerate(paths):
                for end in ends:
                    with self.subTest(name, path=k, end=end):
                        self.assertEqual(self.seen(f, end)['found'], {name})
        self.assertEqual(self.seen(lambda t: 3.0, 10)['found'], {'at rest'})

    def test_a_short_path_is_not_judged_and_says_how_long_to_run(self):
        for f, end in ((lambda t: 100 - 20 * math.exp(-t / 5), 6), (lambda t: math.sin(t), 6), (lambda t: 100 + 10 * math.exp(.2 * t), 4), (lambda t: math.exp(-.1 * t) * math.cos(.5 * t), 15)):
            got = self.seen(f, end)
            self.assertEqual(got['found'], set())
            for _ in range(5):                          # following the advice gets there
                if got['found']:
                    break
                self.assertGreater(got['until'], end)
                end = got['until']
                got = self.seen(f, end)
            self.assertEqual(len(got['found']), 1, got)

    def test_known_systems(self):
        lorenz = {'name': 'Lorenz', 'type': 'continuous', 'state_variables': {'x': 1, 'y': 1, 'z': 20}, 'simulation': {'tmax': 40},
                  'derivatives': [{'state_for': 'x', 'formula': '10 * (y - x)'}, {'state_for': 'y', 'formula': 'x * (28 - z) - y'}, {'state_for': 'z', 'formula': 'x * y - 8 * z / 3'}]}
        logistic = lambda a: {'name': 'Logistic', 'type': 'discrete', 'parameters': {'a': a}, 'equations': {'Y': {'formula': 'a * Y(-1) * (1 - Y(-1))', 'initial': 0.3}}, 'simulation': {'tmax': 100}}
        for spec, n, want in ((GOODWIN, 'lambda', 'steady swings'), (lorenz, 'x', 'irregular'), (logistic(2.8), 'Y', 'shrinking swings'), (logistic(3.2), 'Y', 'steady swings'),
                              (logistic(3.5), 'Y', 'steady swings'), (logistic(3.9), 'Y', 'irregular')):
            with self.subTest(want, model=spec['name']):
                row = self.judged(spec, {n: want})['expect'][0]
                self.assertEqual((row['holds'], row['value'], row['verdict']), (True, want, 'supported'), row)

    def test_core_models_keep_their_shape_when_run_longer(self):
        for path in (PLACES[n] for n in CORE):
            spec = yaml.safe_load(path.read_text(encoding='utf-8'))
            claims = [x for x in spec['expect'] if 'behavior' in x]
            self.assertTrue(claims, path.name)
            for x, k in itertools.product(claims, (1, 1.5, 2, 3)):
                with self.subTest(path.name, times=k):
                    row = mky._judge(mky.Runner(spec), {**x, 'until': k * x.get('until', spec['simulation']['tmax'])}, {})
                    self.assertIs(row['holds'], True, row)

    def test_verdicts(self):
        swings = kept('debt_boom')
        wrong = self.judged(swings, {'emp': 'settles'})
        self.assertEqual((wrong['ok'], wrong['untested'], wrong['expect'][0]['verdict'], wrong['expect'][0]['value']), (False, [], 'contradicted', 'growing swings'))
        short = self.judged(swings, {'emp': 'growing swings'}, until=15)
        row = short['expect'][0]
        self.assertEqual((short['ok'], row['holds'], row['verdict'], row['value']), (True, None, 'too short to tell', 'too short to tell'))
        self.assertEqual(len(short['untested']), 1)
        self.assertIn(short['untested'][0], short['warnings'])
        self.assertRegex(short['untested'][0], rf"NOT TESTED.*write until: {row['run_to']:g} in this entry")
        both = self.judged(swings, {'emp': 'growing swings', 'd_Y': 'settles'})['expect'][0]
        self.assertEqual((both['holds'], both['worst']), (False, 'd_Y'))

    def test_a_ratio_can_settle_while_its_parts_grow(self):
        spec = {'name': 'Growth', 'type': 'continuous', 'state_variables': {'Y': 100, 'D': 10}, 'equations': {'d': 'D / Y'}, 'simulation': {'tmax': 200},
                'derivatives': [{'state_for': 'Y', 'formula': '0.03 * Y'}, {'state_for': 'D', 'formula': '0.05 * Y - 0.02 * D'}]}
        report = self.judged(spec, {'Y': 'steady growth', 'd': 'settles straight'})
        self.assertIs(report['expect'][0]['holds'], True, report)

    def test_a_blow_up_supports_running_away_and_nothing_calmer(self):
        burst = small('a * x * x', a=1)
        yes, no = self.judged(burst, {'x': 'runs away'}), self.judged(burst, {'x': 'settles'})
        self.assertEqual((yes['ok'], yes['errors'], yes['expect'][0]['stopped']), (True, [], True))
        self.assertRegex(yes['warnings'][0], 'the run stops, as expectation 1 says it does: .*x grows without limit')
        self.assertEqual((no['ok'], no['expect'][0]['verdict'], len(no['errors'])), (False, 'contradicted', 1))

    def test_what_each_variable_does(self):
        did = mky.behavior(GOODWIN)
        self.assertEqual({n: x['shape'] for n, x in did.items()}, {'omega': 'steady swings', 'lambda': 'steady swings'})
        run = mky.run(GOODWIN, every=0.01)
        for n, x in did.items():
            self.assertEqual((x['first'], x['last']), (run[n][0], run[n][-1]))
            self.assertNotIn('loop', x)
            highs = [v for (_, v), (_, w) in zip(x['turns'], x['turns'][1:]) if v > w]
            self.assertAlmostEqual(max(highs), max(run[n]), 5)
        self.assertEqual([*mky.behavior(GOODWIN, {'slope': 0.1}, names='g')], ['g'])
        self.assertEqual(mky.behavior(GOODWIN, until=8)['omega']['shape'], 'too short to tell')
        self.assertGreater(mky.behavior(GOODWIN, until=8)['omega']['run_to'], 8)
        with self.assertRaisesRegex(mky.MkyError, 'omegas is not in the model'):
            mky.behavior(GOODWIN, names=['omegas'])
        spec = kept('doom_loop')
        self.assertEqual(mky.behavior(spec, {'scenario': 'banks lose nothing'}), mky.behavior(spec, {'scenario': 1}))
        self.assertEqual(mky.verify(spec)['behavior']['banks lose nothing'], mky.behavior(spec, {'scenario': 1}))

    def test_behavior_of_a_run_that_stops(self):
        burst = small('a * x * x', a=1)
        with self.assertRaises(mky.MkyError):
            mky.run(burst)
        x = mky.behavior(burst)['x']
        self.assertEqual((x['shape'], x['loop']), ('runs away', 'it feeds itself directly'))

    def test_what_runs_away_unclaimed_is_reported(self):
        said = lambda s: [w for w in mky.verify(s)['warnings'] if 'nothing under expect says so' in w]
        spec = kept('doom_loop')
        self.assertEqual(said(spec), [])
        silent = {**spec, 'expect': []}
        self.assertEqual([w.split(': ')[0] for w in said(silent)], [*spec['scenarios']])
        self.assertRegex(said(silent)[0], r"^baseline: b_Y runs away, .*on the loop 'The doom loop through banks': b_Y -> .*claim it: behavior: \{b_Y: runs away\}")
        for other in ({'behavior': {'Dep': 'settles'}}, {'set': {'risk': 0.06}, 'behavior': {'b_Y': 'runs away'}}):        # neither speaks of this run
            self.assertTrue(any(w.startswith('baseline: b_Y runs away') for w in said({**spec, 'expect': [other]})))
        swings = kept('debt_boom')
        self.assertEqual(said(swings), [])
        self.assertRegex(said({**swings, 'expect': []})[-1], 'swings wider and wider, and nothing under expect says so')

    def test_swings_that_grow_without_harm_are_not_reported(self):
        def cycle(grows, start, trend):
            return {'name': 'Cycle', 'type': 'continuous', 'parameters': {'a': grows, 'g': trend}, 'state_variables': {'x': start, 'z': 0, 'Level': 1}, 'equations': {'P': 'Level * (1 + x)'},
                    'derivatives': [{'state_for': 'x', 'formula': 'a * x - z'}, {'state_for': 'z', 'formula': 'x + a * z'}, {'state_for': 'Level', 'formula': 'g * Level'}],
                    'minsky_plots': {'widgets': [{'title': 'P', 'ports': {'y_left': ['P']}}]}, 'simulation': {'tmax': 100}}
        for grows, start, trend, why in ((0, 0.5, 0.03, 'its level grows'), (0.02, 1e-6, 0, 'knife edge'), (0.02, 0.05, 0, None), (0.02, 0.05, 0.03, None)):
            with self.subTest(grows=grows, start=start, trend=trend):
                spec = cycle(grows, start, trend)
                found = mky.behavior(spec, names=['P'])['P']
                self.assertEqual(found['shape'], 'growing swings')
                self.assertIn(why, found['mild']) if why else self.assertNotIn('mild', found)
                self.assertEqual(any(w.startswith('P swings wider') for w in mky.verify(spec)['warnings']), not why)

    def test_scenarios_are_judged_from_when_they_last_act(self):
        spec = {**small('(goal - x) / 2', goal=1), 'scenarios': {'baseline': {}, 'up': {'goal': 2, 'from': 5}, 'pulse': {'goal': 2, 'from': 5, 'until': 8}}}
        spec['simulation'] = {'tmax': 30}
        for name in ('up', 'pulse'):
            self.assertIs(self.judged(spec, {'x': 'settles straight'}, scenario=name)['expect'][0]['holds'], True, name)
        late = {**small('Piecewise((1, t < 20), ((5 - x) / 2, True))'), 'simulation': {'tmax': 60}}                 # up past 5 until t = 20, then back to it
        self.assertEqual([self.judged(late, {'x': 'settles'}, **{'from': t})['expect'][0]['evidence'].split(' after ')[-1].split(' without ')[-1] for t in (0, 20)], ['passing it once', 'passing it'])
        self.assertEqual([self.judged(late, {'x': 'settles straight'}, **{'from': t})['expect'][0]['holds'] for t in (0, 20)], [False, True])

    def test_tipping_finds_a_value_known_by_hand(self):
        """P' = crowd P^2 - cool P from P = 2 runs away if crowd is above cool / 2, and dies out below."""
        spec = {**small('crowd * x ** 2 - cool * x', x=2, crowd=0.04, cool=0.05), 'simulation': {'tmax': 30}}
        claim, search = {'behavior': {'x': 'runs away'}}, {'crowd': (0.001, 0.1)}
        found = mky.tipping(spec, search, claim, {'cool': [0.06, 0.1, 0.3]}, until=240)
        self.assertEqual([f['along'] for f in found], [{'cool': 0.06}, {'cool': 0.1}, {'cool': 0.3}])
        for f, known in zip(found, (0.03, 0.05)):
            [tip] = f['tips']
            self.assertTrue(tip['broken'] < known < tip['held'] < tip['broken'] + 1e-5 and tip['lasts'], tip)
        self.assertEqual((found[2]['tips'], {h for _, h in found[2]['seen']}), ([], {False}))
        self.assertEqual([t['lasts'] for t in mky.tipping(spec, search, claim, {'cool': [0.06]})[0]['tips']], [False])      # 30 is too short to tell it
        numbered = {**spec, 'expect': [{'measure': 'first x', 'above': 1}, {'measure': 'last x', 'above': 2}]}
        self.assertAlmostEqual(mky.tipping(numbered, search, 2, {'cool': [0.06]}, workers=2)[0]['tips'][0]['held'], 0.03, 4)
        for wrong, said in (({'claim': 3}, 'numbered 1 to 2'), ({'claim': {**claim, 'set': {'crowd': 1}}}, 'sets crowd itself'), ({'along': {'crowd': [1]}}, 'both varied and under along'), ({'vary': {'crowds': (0, 1)}}, 'did you mean crowd')):
            with self.assertRaisesRegex(mky.MkyError, said):
                mky.tipping(**{'spec': numbered, 'vary': search, **wrong})
        fixed = {**numbered, 'scenarios': {'baseline': {}, 'rush': {'crowd': 0.08}}}
        with self.assertRaisesRegex(mky.MkyError, 'gives crowd a value of its own'):
            mky.tipping(fixed, search, {'scenario': 'rush', **claim})
        self.assertRegex(mky.tips_in_words(found[0]), r'^breaks up to 0\.02\d+, holds from 0\.030\d*$')

    def test_stress_finds_what_divides_two_shapes(self):
        """The debt ratio of the doom loop runs away with cuts below 1.9285, found apart from this by runs of 20,000 years."""
        spec = {**DOOM, 'expect': [{'behavior': {'b_Y': 'runs away'}}]}
        found = mky.stress(spec, {'c_G': (0, 4)}, cases=12, until=60)[0]
        self.assertEqual(found['held'] + found['broken'] + found['untested'] + found['unsolved'], 12)
        self.assertGreater(min(found['held'], found['broken'], found['untested']), 0)
        self.assertEqual({c['holds'] for c in found['cases']}, {True, False, None})
        self.assertEqual(found['separates']['c_G']['apart'], 1)
        self.assertAlmostEqual(found['tips']['c_G']['held'], 1.9285, 2)
        self.assertAlmostEqual(found['tips']['c_G']['broken'], 1.9285, 2)

    def test_from_a_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'm.yml'
            run = lambda *a: subprocess.run([sys.executable, str(HERE / 'mky.py'), *a], cwd=d, capture_output=True, text=True)
            path.write_text(yaml.safe_dump({**small('a * x', a=-0.1), 'expect': [{'behavior': {'x': 'settles'}, 'until': 5}]}), encoding='utf-8')
            typed = run('verify', 'm.yml')
            self.assertEqual(typed.returncode, 0, typed.stderr)
            self.assertRegex(typed.stdout, r'(?s)warning: expectation 1 was NOT TESTED.*\nNOT TESTED behavior of x.*\nNOT TESTED: 1 of 1 expectations')
            typed = run('stress', 'm.yml', '--vary', 'a=-0.5:0.5', '--cases', '8', '-o', 'c.csv')
            self.assertRegex(typed.stdout, 'too short.*\n')
            self.assertIn('too short to tell', (Path(d) / 'c.csv').read_text())



TABS = '''
import json, struct, sys, zlib
sys.path.insert(0, sys.argv[1])
from pyminsky import minsky
minsky.defaultFont("")
minsky.load(sys.argv[2])
minsky.epsRel(1e-8); minsky.epsAbs(1e-8); minsky.reset()
if float(sys.argv[5]):
    minsky.running(True)
    while minsky.t() < float(sys.argv[5]):
        minsky.step()
m, out = minsky.model, {"bookmarks": [], "tabs": {}}
minsky.renderCanvasToPNG(sys.argv[3])
names = [b["name"] for b in m.bookmarks._properties()]
for k, name in enumerate(names):
    m.gotoBookmark(k)
    out["bookmarks"].append([name, m.x(), m.y(), m.zoomFactor() * m.relZoom()])
tabs = [t for t in (minsky.publicationTabs[i] for i in range(len(minsky.publicationTabs))) if len(t.items)]
for t in tabs:
    t.renderToPNG(sys.argv[3])
    out["tabs"][t.name()] = [len(t.items), struct.unpack(">II", open(sys.argv[3], "rb").read()[16:24])]
out["picture"] = zlib.crc32(open(sys.argv[3], "rb").read())
if sys.argv[6:]:                             # drag the slider that stands at x, y on the first tab to the right
    x, y = map(float, sys.argv[6:8])
    value = lambda: minsky.variableValues[":scenario"].value()
    for dx, dy in ((a, b) for b in range(-20, 1, 2) for a in range(-40, 41, 2)):
        tabs[0].mouseDown(x + dx, y + dy); tabs[0].mouseMove(x + dx + 25, y + dy); tabs[0].mouseUp(x + dx + 25, y + dy)
        if value():
            break
        tabs[0].mouseDown(x + dx + 25, y + dy); tabs[0].mouseMove(x + dx, y + dy); tabs[0].mouseUp(x + dx, y + dy)
    out["scenario"] = value()
minsky.save(sys.argv[4])
print("RESULT" + json.dumps(out))
'''


def tabs_in_minsky(text, version='3.34.2', drag=(), until=0):
    """Where each bookmark leads, the size of each tab, and the file as Minsky saves it."""
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / 'a.mky').write_text(text, encoding='utf-8')
        p = subprocess.run([sys.executable, '-c', TABS, str(HERE.parent / VERSIONS[version]), f'{d}/a.mky', f'{d}/a.png', f'{d}/b.mky', str(until), *map(str, drag)],
                           capture_output=True, text=True, timeout=120)
        line = next((x for x in p.stdout.splitlines() if x.startswith('RESULT')), None)
        if line is None:
            raise AssertionError(p.stderr[-500:])
        return json.loads(line[6:]), (Path(d) / 'b.mky').read_bytes()


class ViewsAndTabs(unittest.TestCase):
    """Bookmarks, the Dashboard and other tabs, and the lines that mark when a scenario starts and ends."""
    DEMO = Scenarios.DEMO
    BIG = kept('rate_hike')
    OWN = changed(DEMO, lambda s: s['canvas'].update(
        views=[{'title': 'Credit story', 'show': ['inv_target', 'Loans', 'Debt of firms to output']}],
        tabs=[{'title': 'Credit', 'plots': ['Output', 'Policy rate'], 'controls': ['scenario', 'crunch'], 'tables': ['Banks'], 'notes': ['Who pays for the crunch?']},
              {'title': 'Books', 'tables': ['Firms', 'Households']}]))

    @staticmethod
    def bookmarks(text):
        return {b.findtext('name'): [float(b.findtext(k)) for k in ('x', 'y', 'zoom')] for b in mky.parse_xml(text).iterfind('bookmarks/Bookmark')}

    @staticmethod
    def on(text, title='Dashboard'):
        """What is on a tab: {(type, name or words): (x, y)}."""
        root = mky.parse_xml(text)
        items = {i.findtext('id'): i for i in (*root.iterfind('items/Item'), *root.iterfind('publicationItems/Item'))}
        tab = next(t for t in root.iterfind('publicationTabs/PublicationTab') if t.findtext('name') == title)
        return {(i.findtext('type'), i.findtext('name') or i.findtext('detailedText')): (float(e.findtext('x')), float(e.findtext('y')))
                for e in tab.iterfind('items/PublicationItem') for i in [items[e.findtext('item')]]}

    def test_every_view_and_tab_opens_in_minsky(self):
        for spec, version in itertools.product((self.DEMO, self.BIG, self.OWN, self.many(self.DEMO, 16)), TABS_RIGHT):
            with self.subTest(spec['name'], minsky=version):
                text = mky.build(spec)
                got, saved = tabs_in_minsky(text, version)
                want = self.bookmarks(text)
                self.assertEqual([b[0] for b in got['bookmarks']], list(want))                  # none lost, and in this order in the menu
                for name, x, y, zoom in got['bookmarks']:
                    self.assertLess(max(abs(a - b) for a, b in zip((x, y, zoom), want[name])), .1)
                titles = [t['title'] for t in mky.Model(spec).canvas['tabs']]
                self.assertEqual(list(got['tabs']), titles)
                for title in titles:
                    self.assertEqual(got['tabs'][title][0], len(self.on(text, title)))
                    png = mky.render(text, tab=title)
                    (w, h), (across, down) = struct.unpack('>II', png[16:24]), got['tabs'][title][1]
                    self.assertLessEqual(abs(h - down), 3)
                    if version == '3.34.2' or 'verticalMarkers' not in text:        # 3.18.0 lists markers in the legend before they are drawn
                        self.assertLessEqual(abs(w - across), 3)
                again = mky.read(saved)
                self.assertEqual((again.get('canvas') or {}).get('tabs'), (mky.read(text).get('canvas') or {}).get('tabs'))
                self.assertEqual(self.on(mky.edit(saved, again), titles[0]).keys(), self.on(text, titles[0]).keys())

    @classmethod
    def many(cls, spec, count):
        """The spec with so many plots."""
        return changed(spec, lambda s: (s['minsky_plots'].update(widgets=[{**s['minsky_plots']['widgets'][k % 4], 'title': f'Plot {k}'} for k in range(count)]),
                                        [x.pop('plots', None) for x in s['canvas']['sections']]))

    @staticmethod
    def extent(text):
        """How far each tab reaches from its top left corner, with room for legends, and the zoom it opens with: {title: (width, height, zoom)}."""
        root, out = mky.parse_xml(text), {}
        items = {i.findtext('id'): i for i in (*root.iterfind('items/Item'), *root.iterfind('publicationItems/Item'))}
        for tab in root.iterfind('publicationTabs/PublicationTab'):
            ends = []
            for e in tab.iterfind('items/PublicationItem'):
                i, (x, y, u, v) = items[e.findtext('item')], (float(e.findtext(k)) for k in ('x', 'y', 'zoomX', 'zoomY'))
                w, h = (float(i.findtext(k) or 0) for k in ('width', 'height'))
                legend = 100 * (i.findtext('type') == 'PlotWidget' and float(i.findtext('legendGeometry/legendLeft') or 0) >= 1)
                ends.append((x + u * w / 2 + legend, y + v * h / 2))
            out[tab.findtext('name')] = (*map(max, zip(*ends)), float(tab.findtext('zoomFactor')))
        return out

    def test_every_page_is_shaped_like_a_screen(self):
        names = list(self.BIG['parameters'])
        cases = {**{f'{n} plots': self.many(self.DEMO, n) for n in (1, 2, 3, 5, 7, 9, 12, 16, 24)}, 'demo': self.BIG, 'own tabs': self.OWN, 'no text': GOODWIN, 'bank': BANK,
                 'settings': changed(self.BIG, lambda s: s['canvas'].update(controls=names[:14])),
                 'only settings, only tables': changed(self.BIG, lambda s: s['canvas'].update(tabs=[
                     {'title': 'Settings', 'controls': names[:12]}, {'title': 'Tables', 'tables': ['Firms', 'Banks', 'Households', 'Government']}]))}
        for name, spec in cases.items():
            text = mky.build(spec)
            for title, (w, h, zoom) in self.extent(text).items():
                with self.subTest(name, tab=title):
                    self.assertGreater(w / h, 1.3)
                    self.assertTrue(.6 <= zoom <= 1)
                    self.assertTrue(zoom == .6 or w * zoom <= 1400 and h * zoom <= 850, (w, h, zoom))
        for style in mky.layouts(self.BIG):
            w, h = struct.unpack('>II', mky.render(mky.build(self.BIG, chains=style['name']), scale=.1, values=False)[16:24])
            self.assertGreater(w / h, 1.3, style['name'])

    def test_the_scenario_slider_works_on_the_tab(self):
        for spec, version in itertools.product((self.DEMO, self.many(self.DEMO, 16)), TABS_RIGHT):
            text = mky.build(spec)
            zoom = self.extent(text)['Dashboard'][2]
            with self.subTest(minsky=version, zoom=zoom):
                got, _ = tabs_in_minsky(text, version, [k * zoom for k in self.on(text)['Variable:parameter', 'scenario']])
                self.assertGreaterEqual(got['scenario'], 1)

    def test_bookmarks(self):
        views = self.bookmarks(mky.build(self.OWN))
        self.assertEqual(list(views), ['00 Whole model', '01 Dashboard', '02 Who owes whom', '03 Rates and investment', '04 Output and income', '05 Scenarios', '06 Credit story'])
        self.assertTrue(all(.6 <= z <= 1 for n, (_, _, z) in views.items() if n[:2] not in ('00', '06')))
        text, (x, y, zoom) = mky.build(self.OWN), views['06 Credit story']
        shown = {mky.CAPTION + 'inv_{target}', 'Banks', 'Debt of firms to output'}
        for i in mky.parse_xml(text).iterfind('items/Item'):
            if {i.findtext('name'), what(i)} & shown and i.findtext('type') in ('Item', 'GodleyIcon', 'PlotWidget'):
                left, top, right, bottom = mky.box_of(i)
                self.assertTrue(0 <= left * zoom + x and right * zoom + x <= 1400 and 0 <= top * zoom + y and bottom * zoom + y <= 850)
        only = changed(self.OWN, lambda s: s['canvas'].update(bookmarks=False))
        self.assertEqual(list(self.bookmarks(mky.build(only))), ['00 Credit story'])
        self.assertIn("03 The policy rate rises and loans reprice slowly", self.bookmarks(mky.build(self.BIG)))

    def test_the_dashboard_on_the_canvas(self):
        """The settings and the first four plots are in view at full size, every plot is there once, and it comes back from read."""
        for spec in (self.DEMO, self.BIG, self.many(self.DEMO, 16)):
            with self.subTest(spec['name'], plots=len(spec['minsky_plots']['widgets'])):
                text = mky.build(spec)
                x, y, zoom = self.bookmarks(text)['01 Dashboard']
                self.assertEqual(zoom, 1)
                items = mky.parse_xml(text).findall('items/Item')
                plots = [i for i in items if i.findtext('type') == 'PlotWidget']
                self.assertEqual([i.findtext('name') for i in plots], [w['title'] for w in spec['minsky_plots']['widgets']])
                for i in plots[:4] + [i for i in items if what(i).startswith(mky.SETTING)]:
                    left, top, right, bottom = mky.box_of(i)
                    self.assertTrue(0 <= left + x and right + x <= 1400 and 0 <= top + y and bottom + y <= 850, i.findtext('name') or i.findtext('tooltip'))
                again = mky.read(text)
                self.assertNotIn('plots', again['canvas'])
                self.assertEqual(mky.check(again), mky.check(spec))
                self.assertEqual(self.bookmarks(mky.build(again)).keys(), self.bookmarks(text).keys())
        aside = changed(self.DEMO, lambda s: (s['canvas'].update(plots='right'), s['canvas']['sections'][1].update(plots=['Policy rate']), s['canvas']['sections'][2].update(plots=['Output'])))
        again = mky.read(mky.build(aside))
        self.assertIn('01 Start here', self.bookmarks(mky.build(aside)))
        self.assertEqual([again['canvas']['plots'], *(s.get('plots') for s in again['canvas']['sections'][1:3])], ['right', ['Policy rate'], ['Output']])
        self.assertIn('lists plots, but every plot is on the dashboard', ' '.join(mky.check(changed(aside, lambda s: s['canvas'].pop('plots')))))

    def test_what_the_dashboard_holds(self):
        text = mky.build(self.DEMO)
        on = self.on(text)
        words = ' '.join(' '.join(n.split()) for kind, n in on if kind == 'Item')
        self.assertEqual({n for kind, n in on if kind == 'PlotWidget'}, {w['title'] for w in self.DEMO['minsky_plots']['widgets']})
        self.assertEqual({n for kind, n in on if kind == 'Variable:parameter'}, {'scenario', 'r_{bar\\_base}', '\\phi', 'b_{rate}'})
        for said in (self.DEMO['name'], 'Firms borrow from banks', '2 credit crunch: From year 5 to year 8, banks do not', 'Set scenario to 3.'):
            self.assertIn(said, words)
        for spec in (changed(self.DEMO, lambda s: s['canvas'].update(tabs=False)), {k: v for k, v in GOODWIN.items() if k != 'minsky_plots'}):
            self.assertNotIn('PublicationTab', mky.build(spec))
        self.assertNotIn('Dashboard', mky.build(spec))
        self.assertEqual({k for k, _ in self.on(mky.build(self.OWN), 'Books')}, {'Item', 'GodleyIcon'})
        many = changed(self.DEMO, lambda s: s['minsky_plots']['widgets'].extend({'title': f'More {k}', 'ports': {'y_left': [{'variable': 'Y'}]}} for k in range(20)))
        root = mky.parse_xml(mky.build(many))
        plots = {i.findtext('id'): i for i in root.iterfind('items/Item') if i.findtext('type') == 'PlotWidget'}
        boxes = []
        for e in root.iterfind('publicationTabs/PublicationTab/items/PublicationItem'):
            if e.findtext('item') in plots:
                x, y = float(e.findtext('x')), float(e.findtext('y'))
                w, h = (float(plots[e.findtext('item')].findtext(a)) * float(e.findtext(b)) / 2 for a, b in (('width', 'zoomX'), ('height', 'zoomY')))
                self.assertGreaterEqual(h, 90)
                boxes.append((x - w, y - h, x + w, y + h))
        self.assertEqual(len(boxes), 24)
        self.assertFalse(any(mky.touch(a, b, 0) for a, b in itertools.combinations(boxes, 2)))

    def test_markers(self):
        text = mky.build(self.DEMO)
        plot = next(i for i in mky.parse_xml(text).iterfind('items/Item') if i.findtext('type') == 'PlotWidget')
        self.assertEqual([e.text for e in plot.iterfind('verticalMarkers/string')], ['scenario_{from}', 'scenario_{until}'])
        self.assertEqual(mky.read(text)['minsky_plots']['widgets'][0]['markers'], ['scenario_from', 'scenario_until'])
        for k, name in enumerate(self.DEMO['scenarios']):
            run = mky.run(self.DEMO, {'scenario': k}, until=12)
            svg = mky.render(self.DEMO, 'svg', result=run)
            self.assertEqual([run['scenario_from'][-1], run['scenario_until'][-1]], [[-1, -1], [5, -1], [5, 8], [5, 8]][k])
            self.assertEqual(svg.count('stroke="#8c8c8c"') > 0, k > 0, name)
        plain_ = changed(self.DEMO, lambda s: [w.update(markers=False) for w in s['minsky_plots']['widgets']])
        self.assertNotIn('verticalMarkers', mky.build(plain_))
        self.assertEqual(mky.edit(mky.build(plain_), plain_), mky.build(plain_))
        self.assertEqual(mky.edit(mky.build(plain_), mky.read(mky.build(plain_))), mky.build(plain_))
        own = changed(BANK, lambda s: s['minsky_plots']['widgets'][0].update(markers='t_slump'))
        self.assertEqual(mky.check(own), [])
        self.assertEqual(mky.read(mky.build(own))['minsky_plots']['widgets'][0]['markers'], ['t_slump'])
        with self.assertRaisesRegex(mky.MkyError, "markers names 'soon'"):
            mky.build(changed(BANK, lambda s: s['minsky_plots']['widgets'][0].update(markers=['soon'])))
        self.assertNotIn('verticalMarkers', mky.build({**BANK, 'scenarios': {'baseline': {}, 'dear loans': {'r_L': 0.1}}}))

    def test_minsky_draws_the_markers(self):
        """Only once the scenario has begun, and none in the baseline."""
        text = mky.build(self.DEMO)
        for k, version in itertools.product((0, 2), TABS_RIGHT):
            with self.subTest(scenario=k, minsky=version):
                chosen = mky.edit(text, changed(mky.read(text), lambda s: s['parameters']['scenario'].update(default=k)))
                without = re.sub(r'<verticalMarkers>.*?</verticalMarkers>', '', chosen, flags=re.S)
                pictures = [tabs_in_minsky(x, version, until=12)[0]['picture'] for x in (chosen, chosen, without)]
                self.assertEqual(pictures[0], pictures[1])
                if k or version == '3.34.2':                                    # 3.18.0 keeps the names in the legend, but the lines are out of sight
                    self.assertEqual(pictures[0] == pictures[2], k == 0)

    def test_read_and_edit(self):
        text = mky.build(self.DEMO)
        spec = mky.read(text)
        self.assertNotIn('tabs', spec['canvas'])
        own = mky.build(self.OWN)
        self.assertEqual(mky.edit(own, self.OWN), own)
        self.assertEqual(mky.edit(text, changed(self.DEMO, lambda s: s['canvas'].update(views=self.OWN['canvas']['views']))),
                         mky.build(changed(self.DEMO, lambda s: s['canvas'].update(views=self.OWN['canvas']['views']))))
        self.assertEqual(mky.read(own)['canvas']['tabs'][1], {'title': 'Books', 'tables': ['Firms', 'Households']})
        self.assertEqual(mky.read(own)['canvas']['tabs'][0]['controls'], ['scenario', 'crunch_base'])
        self.assertEqual(self.on(mky.edit(own, mky.read(own)), 'Credit'), self.on(own, 'Credit'))
        moved = text.replace('<x>%s</x>' % mky.number(self.on(text)['PlotWidget', 'Output'][0]), '<x>901.5</x>')         # someone moved some plots
        more = changed(spec, lambda s: (s['minsky_plots']['widgets'].append({'title': 'Loans', 'ports': {'y_left': [{'variable': 'Loans'}]}}),
                                        next(w for w in s['minsky_plots']['widgets'] if w['title'] == 'Policy rate')['ports']['y_left'].append({'variable': 'r_L'}),
                                        s.update(description='Firms borrow.')))
        after = mky.edit(moved, more)
        was, now = self.on(moved), self.on(after)
        self.assertEqual({n for k, n in now if k == 'PlotWidget'}, {n for k, n in was if k == 'PlotWidget'} | {'Loans'})
        self.assertTrue(all(now[k] == was[k] for k in was if k in now and k[0] != 'Item'))
        self.assertEqual(now['PlotWidget', 'Output'][0], 901.5)
        self.assertGreater(now['PlotWidget', 'Loans'][0], max(x for x, _ in was.values()))                                 # below, the page would be too tall
        w, h, zoom = self.extent(after)['Dashboard']
        self.assertTrue(w / h > 1.3 and w * zoom <= 1400)
        self.assertIn(('Item', 'Firms borrow.'), now)
        self.assertLess(self.bookmarks(after)['00 Whole model'][2], self.bookmarks(text)['00 Whole model'][2])
        self.assertEqual(len(tabs_in_minsky(after)[0]['bookmarks']), 6)
        fewer = changed(more, lambda s: (s['minsky_plots']['widgets'].pop(0), s['canvas'].pop('sections')))
        self.assertEqual(len([1 for k, _ in self.on(mky.edit(after, fewer)) if k == 'PlotWidget']), 4)
        self.assertNotIn('PublicationTab', mky.edit(mky.build(changed(self.DEMO, lambda s: s['canvas'].update(tabs=False))), more))
        self.assertIn(('GodleyIcon', 'Firms'), self.on(mky.edit(text, self.OWN), 'Books'))
        self.assertNotIn('<name>Dashboard</name>', mky.edit(text, self.OWN))

    def test_render(self):
        self.assertNotEqual(mky.render(self.DEMO, 'svg', tab='Dashboard'), mky.render(self.DEMO, 'svg'))
        self.assertEqual(mky.render(self.DEMO, 'svg', view='Who owes whom'), mky.render(mky.build(self.DEMO), 'svg', view='02 Who owes whom'))
        size = struct.unpack('>II', mky.render(self.DEMO, view='Whole model')[16:24])
        self.assertLessEqual(max(abs(size[0] - 1400), abs(size[1] - 850)), 1)
        cases = {"there is no tab 'Charts'; this file has 'Dashboard'": {'tab': 'Charts'}, "there is no view 'Credit'; this file has '00 Whole model'": {'view': 'Credit'},
                 'one at a time': {'tab': 'Dashboard', 'view': 'Whole model'}}
        for message, more in cases.items():
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                mky.render(self.DEMO, **more)
        with self.assertRaisesRegex(mky.MkyError, 'because this file has none'):
            mky.render(changed(self.DEMO, lambda s: s['canvas'].update(tabs=False)), tab='Dashboard')

    def test_messages(self):
        go = lambda **canvas: changed(self.DEMO, lambda s: s['canvas'].update(canvas))
        cases = {'canvas.views is a list such as': go(views={'title': 'x'}), 'canvas.tabs is a list such as': go(tabs=['Output']), 'two have the same title': go(tabs=[{'title': 'A', 'notes': ['x']}] * 2),
                 'can be drawn in many places': go(views=[{'title': 'A', 'show': ['phi']}]), "'Outputs' is not the name of": go(views=[{'title': 'A', 'show': ['Outputs']}]),
                 "view 'A' shows nothing": go(views=[{'title': 'A'}]), "tab 'A' is empty": go(tabs=[{'title': 'A'}]), "tab 'A': 'Y' is not the title of": go(tabs=[{'title': 'A', 'plots': ['Y']}]),
                 "'Y' is not one of the model's parameters": go(tabs=[{'title': 'A', 'controls': ['Y']}]), "'Bank' is not one of the model's tables": go(tabs=[{'title': 'A', 'tables': ['Bank']}]),
                 'so Minsky would delete it': changed(self.DEMO, lambda s: s['parameters']['phi'].update(hover='02 Who owes whom')),
                 'a name that scenarios need': changed(self.DEMO, lambda s: s['parameters'].update(scenario_from={'default': 0}))}
        for message, spec in cases.items():
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                mky.build(spec)
        self.assertTrue(any("'plot' is not used (did you mean plots?)" in w for w in mky.check(go(tabs=[{'title': 'A', 'plot': [], 'notes': ['x']}]))))

    def test_from_a_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'model.yml').write_text(yaml.safe_dump(self.DEMO, sort_keys=False), encoding='utf-8')
            run = lambda *a, **k: subprocess.run([sys.executable, str(HERE / 'mky.py'), *a], cwd=d, capture_output=True, text=True, **k)
            for typed, asked in ((('--tab',), '2\n\n'), (('--view', 'Who owes whom'), '3\nWho owes whom\n'), (('--area', '0', '0', '300', '200'), '4\n0 0 300 200\n')):
                with self.subTest(typed):
                    p = run('render', 'model.yml', '-o', 'a.svg', *typed)
                    self.assertEqual(p.returncode, 0, p.stderr)
                    menu = run(input=choice('render') + f'\nmodel.yml\n\n{asked}\n\nb.svg\nq\n')
                    self.assertEqual((Path(d) / 'b.svg').read_bytes(), (Path(d) / 'a.svg').read_bytes(), menu.stdout + menu.stderr)
                    (Path(d) / 'b.svg').unlink()


class RoundTrip(unittest.TestCase):
    def test_read_recovers_the_model(self):
        for name, spec in MODELS.items():
            with self.subTest(name):
                again = mky.read(mky.build(spec, FILES))
                self.assertNotIn('unsupported', again)
                if spec.get('agents'):                      # openings by agent and axes that go without saying are written in another way
                    here, there = mky.run(spec, files=FILES), mky.run(again)
                    self.assertEqual({n: v for n, v in here.items() if n in there and not np.allclose(v, there[n], equal_nan=True)}, {})
                    self.assertGreater(len(here.keys() & there.keys()), .9 * len(here))
                    continue
                a, b = mky.Model(spec, FILES), mky.Model(again)
                self.assertEqual(essence(a), essence(b))

    def test_edit_changes_facts_about_the_model(self):
        text = mky.build(BANK)
        spec = {**mky.read(text), 'author': 'Someone else', 'version': '2.0'}
        again = mky.read(mky.edit(text, spec))
        self.assertEqual((again['author'], again['version']), ('Someone else', '2.0'))

    def test_edit_keeps_every_text_when_a_formula_changes(self):
        def texts(s):
            return {(n, k): d[k] for part in ('parameters', 'state_variables', 'equations') for n, d in (s.get(part) or {}).items()
                    for k in ('description', 'short_description', 'unit', 'source', 'category') if d.get(k)}
        noted = changed(BANK, lambda s: (s['parameters']['tau_H'].update(source='A survey', category='Households', short_description='Speed'),
                                         s['equations']['Cons'].update(unit='$/year', short_description='Spending')))
        for spec in (noted, {**noted, 'simulation': {**noted['simulation'], 'check_units': True}}, Scenarios.DEMO):
            text = mky.build(spec)
            back = mky.read(text)
            for n in back['equations']:
                with self.subTest(spec['name'], equation=n):
                    want = changed(back, lambda s: s['equations'][n].update(formula=f"2 * ({s['equations'][n]['formula']})"))
                    self.assertEqual(texts(mky.read(mky.edit(text, want))), texts(back))

    def test_edit_finds_what_a_tab_shows_however_the_file_writes_its_name(self):
        demo = Scenarios.DEMO
        text = mky.build({**demo, 'canvas': {**demo['canvas'], 'tabs': [{'title': 'A', 'tables': ['Banks'], 'plots': ['Output'], 'controls': ['phi', 'b_rate']}]}})
        files = {'a colon for the whole model': text.replace('<name>\\phi</name>', '<name>:\\phi</name>').replace('<name>Y</name>', '<name>:Y</name>'),
                 'other braces': text.replace('<name>b_{rate}</name>', '<name>b_{rate</name>'),
                 'a table without a title': text.replace('<name>Banks</name>', '<name/>')}
        for what, file in files.items():
            with self.subTest(what):
                self.assertNotEqual(file, text)
                back = mky.read(file)
                bank = back['canvas']['tabs'][0]['tables'][0]
                after = mky.read(mky.edit(file, changed(back, lambda s: s['equations']['Inv'].update(formula='2 * inv_rate * K'))))
                self.assertEqual(after['canvas']['tabs'], back['canvas']['tabs'])
                view = mky.edit(file, changed(back, lambda s: s['canvas'].update(views=[{'title': 'Lending', 'show': ['Y', bank]}])))
                self.assertIn('Lending', view)
        with self.assertRaisesRegex(mky.MkyError, 'phi: an edit cannot change the name Minsky shows'):
            mky.edit(text, changed(mky.read(text), lambda s: s['parameters']['phi'].update(minsky_name='Phi^x')))

    def test_edit_changes_a_formula_and_its_text_together(self):
        text = mky.build(BANK)
        for words in ('Spending, doubled', ''):
            want = changed(mky.read(text), lambda s: (s['equations']['Cons'].update(formula='2 * Dep_H / tau_H', description=words),
                                                      s['parameters']['tau_H'].update(description=words)))
            again = mky.read(mky.edit(text, want))
            self.assertEqual([again[k][n].get('description', '') for k, n in (('equations', 'Cons'), ('parameters', 'tau_H'))], [words] * 2)

    def test_edit_keeps_what_did_not_change(self):
        text = mky.build(BANK)
        self.assertEqual(mky.edit(text, mky.read(text)), text)
        spec = mky.read(text)
        spec['parameters']['r_L']['default'] = 0.08
        spec['equations']['Cons']['formula'] = '0.9 * Dep_H / tau_H'
        after = mky.edit(text, spec)
        self.assertEqual(mky.Model(mky.read(after)).eqs, mky.Model(spec).eqs)
        t, got = in_minsky(after, 30)
        want = integrate(spec, t)['Loans']
        self.assertLess(min(abs(v / want - 1) for v in got.values()), 1e-4)


    def test_faults_in_a_drawing_are_read_as_minsky_does(self):
        spec = {'name': 'Faults', 'type': 'continuous', 'parameters': {'g': {'default': 0.05}, 'z': {'default': 0}}, 'state_variables': {'V': {'initial': 1}},
                'equations': {'dv': 'g * V', 'w': '2 * g * V', 'lev': 'V / z', 'a': 'V + g', 'b': 'V - g', 'q': 'V / g'},
                'derivatives': [{'state_for': 'V', 'formula': 'dv'}], 'simulation': {'tmax': 10}}

        def spare(root, at, rate):
            """A second integrator for V, before or after the first, with its own rate or none."""
            items, wires = root.find('items'), root.find('wires')
            op = next(i for i in items if i.findtext('type') == 'IntOp')
            extra = [copy.deepcopy(i) for i in (next(i for i in items if i.findtext('id') == op.findtext('intVar')), op)]
            for k, i in enumerate(extra):
                i.find('id').text = str(5000 + k)
                for p in i.find('ports'):
                    p.text = str(9000 + int(p.text))
            extra[1].find('intVar').text = '5000'
            for i in extra[::-1] if at == 0 else extra:
                items.insert(0 if at == 0 else len(items), i)
            if rate:
                wire = copy.deepcopy(wires[0])
                source = next(i for i in items if (i.findtext('name') or '').lstrip(':') == rate)
                for tag, v in (('id', '6000'), ('from', source.find('ports')[0].text), ('to', extra[1].find('ports')[1].text)):
                    wire.find(tag).text = v
                wires.append(wire)

        def cut(root, op, port):
            to = next(i for i in root.find('items') if i.findtext('type') == f'Operation:{op}').find('ports')[port].text
            for w in [w for w in root.find('wires') if w.findtext('to') == to]:
                root.find('wires').remove(w)
        cases = {**{f'integrator {at} {rate}': (spare, at, rate) for at in (0, 1) for rate in (None, 'w')},
                 **{f'{op} {port}': (cut, op, port) for op in ('add', 'subtract', 'divide') for port in (1, 2)}}
        for name, (f, *args) in cases.items():
            with self.subTest(name):
                root = mky.parse_xml(mky.build(spec))
                f(root, *args)
                text = mky.write_xml(root)
                again = mky.read(text)
                self.assertNotIn('unsupported', again)
                t, got = in_minsky(text, 10)
                shown = {plain(k): v for k, v in got.items()}
                result = mky.run(again, until=t)
                for n in ('V', 'dv', 'w', 'a', 'b', 'q'):
                    self.assertAlmostEqual(result[n][-1], shown[n], 5, n)
                again['derivatives'][0]['formula'] = '3 * g * V'
                t, got = in_minsky(mky.edit(text, again), 10)
                self.assertAlmostEqual({plain(k): v for k, v in got.items()}['V'], math.exp(0.15 * t), 4)

    def test_a_stock_nothing_changes_is_reported(self):
        text = mky.build({'name': 'Orphan', 'type': 'continuous', 'parameters': {'q': {'default': 4}}, 'equations': {'y': 'q + 1'}})
        text = text.replace('Variable:parameter', 'Variable:stock')
        with self.assertRaisesRegex(AssertionError, 'integral not defined'):
            in_minsky(text, 1)
        self.assertRegex(mky.read(text)['unsupported'][0], 'q is a stock that no Godley table')


def plain(name):
    """A displayed name as bare letters and digits, with Greek letters spelled out."""
    spelled = (unicodedata.name(c, '').split()[-1].lower().replace('lamda', 'lambda') if '\u03b1' <= c <= '\u03c9' else c
               for c in re.sub(r'<[^>]*>', '', name))
    return re.sub(r'[\W_]', '', ''.join(spelled))


def small(rate, equations=None, x=1, **parameters):
    return {'name': 'Small', 'type': 'continuous', 'parameters': {n: {'default': v} for n, v in parameters.items()},
            'state_variables': {'x': {'initial': x}}, 'equations': equations or {},
            'derivatives': [{'state_for': 'x', 'formula': rate}], 'simulation': {'tmax': 20}}


class Running(unittest.TestCase):
    def test_run_matches_minsky(self):
        demo = kept('rate_hike')
        for name, spec in {**MODELS, 'demo': demo, 'scenarios': Scenarios.DEMO}.items():
            with self.subTest(name):
                text = mky.build(spec, FILES)
                t, got = in_minsky(text, 24 if stop(spec) == 30 else stop(spec))
                shown, late = {plain(k): v for k, v in got.items()}, {*mky.Model(spec, FILES).read.values()}        # copies for the tables, which Minsky shows a step late
                for source in (spec, mky.read(text)):
                    result = mky.run(source, until=t, files=FILES)
                    m = mky.Model(source, FILES)
                    for n, d in m.info.items():
                        if n in m.whole or n in late:
                            continue
                        want = shown[plain(d['label'])]
                        self.assertLess(abs(result[n][-1] - want), 1e-5 * max(1, abs(want)), n)

    def test_known_answers(self):
        self.assertAlmostEqual(mky.run(small('-k * x', k=0.5))['x'][-1], 4.5399929762e-05, 9)
        pulse = small('p', {'p': '(t >= 7) * (t < 7.001)'}, x=0)
        self.assertAlmostEqual(mky.run(pulse)['x'][-1], 0.001, 9)                       # far shorter than a step
        self.assertAlmostEqual(mky.run(small('k * x', {'g': 'Diff(x) / x'}, k=0.3))['g'][-1], 0.3)
        self.assertEqual(mky.run({'name': 'x', 'equations': {'y': '2 * t'}}, until=2, every=1), {'t': [0, 1, 2], 'y': [0, 2, 4]})

    def test_settings(self):
        before = copy.deepcopy(BANK)
        written = changed(BANK, lambda s: s['parameters']['g_slump'].update(default=0.02))
        self.assertEqual(mky.run(BANK, {'g_slump': 0.02}), mky.run(written))
        self.assertEqual(mky.run(BANK, {'Dep_H': 40, 'E_H': 40, 'E_B': 0})['Dep_H'][0], 40)
        self.assertEqual(BANK, before)

    def test_sweep_and_measures(self):
        rows = mky.sweep(BANK, {'g_slump': [0.02, 0.06], 'omega': [0.5, 0.7]}, ['last Y', 'min Y', 'at 30.1 Y'])
        self.assertEqual([(r['g_slump'], r['omega']) for r in rows], [(0.02, 0.5), (0.02, 0.7), (0.06, 0.5), (0.06, 0.7)])
        one = mky.run(BANK, {'g_slump': 0.06, 'omega': 0.5})
        self.assertEqual((rows[2]['last Y'], rows[2]['min Y']), (one['Y'][-1], min(one['Y'])))
        self.assertAlmostEqual(rows[2]['at 30.1 Y'], mky.run(BANK, {'g_slump': 0.06, 'omega': 0.5}, until=30.1)['Y'][-1], 2)
        self.assertEqual(list(mky.sweep(BANK, [{'r_L': 0.03}])[0]), ['r_L', 'last Loans', 'last Y', 'last debt_ratio'])
        r = {'t': [0, 1, 3], 'y': [2, 4, 1]}
        want = {'first': 2, 'last': 1, 'min': 1, 'max': 4, 'change': -1, 'growth': -0.5, 'mean': 8 / 3, 'when_min': 3, 'when_max': 1, 'at 2': 2.5}
        self.assertEqual({k: mky.measure(r, f'{k} y') for k in want}, want)

    def test_measures_of_part_of_a_run(self):
        r = {'t': [0, 1, 3, 4], 'y': [2, 4, 1, 1], 'late': [2, 2, 2, 2], 'gap': [math.nan, 0, 1, 2]}
        want = {'first y from 2': 2.5, 'max y from 2': 2.5, 'swing y from 2': 1.5, 'swing y from late': 1.5, 'min y to 2': 2, 'last y to 2': 2.5, 'max y from 0.5 to 1': 4, 'mean y from 3': 1, 'change y from 1 to 3': -3,
                'when_max y from 2': 2, 'when_min y from 2': 3, 'growth y from 1': -0.75, 'swing gap from 1': 2, 'swing y from 0 to 4': 3}
        self.assertEqual({k: mky.measure(r, k) for k in want}, want)
        self.assertTrue(math.isnan(mky.measure(r, 'swing gap')))
        for what, message in {'swing y from 3 to 2': 'ends before it starts', 'swing y from 9': 'looks at t = 9 to 4, and the run covers t = 0 to 4', 'swing y from soon': 'soon is not a time', 'at 1 y from 2': 'cannot measure', 'swing z from 1': 'z is not in the model'}.items():
            with self.subTest(what), self.assertRaisesRegex(mky.MkyError, message):
                mky.measure(r, what)
        fading = {**small('v', {'late': 'dates * 2'}, dates=10), 'state_variables': {'x': {'initial': 1}, 'v': {'initial': 0}}}
        fading['derivatives'].append({'state_for': 'v', 'formula': '-x - 0.4 * v'})
        spec = {**fading, 'parameters': {'dates': {'default': 10}}, 'expect': [{'measure': 'swing x', 'above': 1}, {'measure': 'swing x from dates', 'below': 0.3}, {'measure': 'swing x from 10', 'below': 0.3}, {'measure': 'max x to 5', 'above': 0.9}]}
        self.assertEqual([x['holds'] for x in mky.verify(spec)['expect']], [True] * 4)
        a, b = (mky.verify(spec)['expect'][k]['value'] for k in (1, 2))
        self.assertEqual(a, b)
        self.assertEqual([x['held'] for x in mky.stress(spec, {'dates': (8, 12)}, cases=3)], [3] * 4)
        row = mky.sweep(spec, {'dates': [10, 15]}, ['swing x from dates', 'swing x from 10'])
        self.assertEqual(row[0]['swing x from dates'], row[0]['swing x from 10'])
        self.assertLess(row[1]['swing x from dates'], row[0]['swing x from dates'])
        for what, message in {'swing x from 99': 'the run covers t = 0 to 20', 'swing x from late': 'late is not a time'}.items():
            with self.subTest(what), self.assertRaisesRegex(mky.MkyError, message):
                mky.sweep(spec, {'dates': [1]}, what)
        with self.assertRaisesRegex(mky.MkyError, "from goes into the measure itself: 'swing x from 10'"):
            mky.check({**spec, 'expect': [{'measure': 'swing x', 'from': 10, 'below': 1}]})
        dated = {**spec, 'scenarios': {'baseline': {}, 'push': {'dates': 12, 'from': 2, 'until': 6}}}
        dated = {**dated, 'expect': [{'scenario': 'push', 'measure': f'swing x from {n}', 'below': 9} for n in ('scenario_until', 6)]}
        self.assertEqual(*(x['value'] for x in mky.verify(dated)['expect']))
        text = mky.build({**GOODWIN, 'canvas': {**(GOODWIN.get('canvas') or {}), 'loop_strength': f"swing {[*mky.Model(GOODWIN).states][0]} from 20"}})
        self.assertIn('10% stronger', text.replace('&#0032;', ' '))

    def test_a_case_with_no_solution_does_not_stop_a_sweep(self):
        good, bad = mky.sweep(small('a * x * x', a=1), {'a': [-1, 1]}, 'last x')
        self.assertAlmostEqual(good['last x'], 1 / 21)
        self.assertRegex(bad['error'], 'past about t = 1:')
        good, bad = mky.sweep(small('a * x', a=1), {'a': [-1, 1e10]}, 'last x')      # overflows inside one step
        self.assertIn('last x', good)
        self.assertRegex(bad['error'], 'grows without limit')

    def test_a_blow_up_before_the_next_reported_time_does_not_stop_a_sweep(self):
        good, bad = mky.sweep(small('Piecewise((0, t < 10.03), (a * x * x, True))', a=1), {'a': [0.01, 1e10]}, 'last x')
        self.assertAlmostEqual(good['last x'], 1 / (1 - 0.01 * 9.97), 5)
        self.assertRegex(bad['error'], r'past about t = 10\.03')

    def test_a_run_that_stops_names_the_cause_and_a_way_out(self):
        with self.assertRaises(mky.MkyError) as e:
            mky.run(DOOM, until=40)
        said = str(e.exception)
        self.assertRegex(said, r"past about t = 28\.04: b_Y grows without limit, because Y, which it is divided by, goes to 0\. It is on the loop 'The doom loop through banks': b_Y -> .* -> b_Y\. It gets to t = 40 with ")
        for n, v in re.findall(r'(\w+) at ([\d.]+) instead of', said):
            self.assertEqual(mky.run(DOOM, {n: float(v)}, until=40)['t'][-1], 40)
        with self.assertRaisesRegex(mky.MkyError, 'x grows without limit. It feeds itself directly'):
            mky.run(small('a * x * x', a=1))
        with self.assertRaisesRegex(mky.MkyError, "scenario 'fast': .* It gets to t = 20 with"):
            mky.compare({**small('a * x * x - b * x', a=1, b=2), 'scenarios': {'baseline': {}, 'fast': {'a': 3}}})
        doubling = {'name': 'Square', 'type': 'discrete', 'parameters': {'a': 3}, 'equations': {'Y': {'formula': 'a * Y(-1) ** 2', 'initial': 2}}, 'simulation': {'tmax': 30}}
        with self.assertRaisesRegex(mky.MkyError, 'Y grows without limit'):
            mky.run(doubling)

    def test_a_flow_without_a_value_stops_nothing_else(self):
        spec = small('-x', {'y': '1 / z', 'w': 'y + 1', 'late': 'ln(x - 0.5)'}, z=0)
        r = mky.run(spec)
        self.assertAlmostEqual(r['x'][-1], math.exp(-20), 9)
        self.assertTrue(all(v != v for v in r['y'] + r['w'] + r['late'][-1:]))
        self.assertAlmostEqual(r['late'][0], math.log(0.5))
        row = mky.sweep(spec, {'z': [0, 2]}, ['max y', 'last x', 'min late'])
        self.assertTrue(row[0]['max y'] != row[0]['max y'] and row[1]['min late'] != row[1]['min late'])
        self.assertEqual(row[1]['max y'], 0.5)

    def test_many_at_once(self):
        def go(_):
            return mky.sweep(BANK, {'g_slump': [0.02, 0.06]}, 'last Y')
        with ThreadPoolExecutor(8) as pool:
            self.assertTrue(all(x == go(0) for x in pool.map(go, range(16))))

    def test_messages(self):
        cases = {'did you mean g_slump': lambda: mky.run(BANK, {'g_slum': 1}), 'is calculated by the model': lambda: mky.run(BANK, {'Y': 1}),
                 'is not a number': lambda: mky.run(BANK, {'r_L': 'high'}), 'opening balances of table Bank': lambda: mky.run(BANK, {'Loans': 1, next(iter(mky.Model(BANK).worked_out)): 5}),
                 'say when to stop': lambda: mky.run({**GOODWIN, 'simulation': {}}), 'cannot measure': lambda: mky.sweep(BANK, {'r_L': [0]}, 'peak Y'),
                 'the run covers t = 0 to 60': lambda: mky.sweep(BANK, {'r_L': [0]}, 'at 99 Y'), 'leaves out parts': lambda: mky.run({**BANK, 'unsupported': ['x']}),
                 'y cannot be calculated at t = 0': lambda: mky.run(small('y', {'y': '1 / x'}, x=0)),
                 'derivatives is a list': lambda: mky.run({**GOODWIN, 'derivatives': {'omega': {'formula': 'omega'}}})}
        for message, f in cases.items():
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                f()

    def test_guide_examples(self):
        text = (HERE / 'GUIDE.md').read_text(encoding='utf-8').split('## 15. ')[1].split('## 16. ')[0]
        names = {'mky': mky, 'spec': BANK, 'print': lambda *x: None}
        for block in re.findall(r'```python\n(.*?)```', text, re.S):
            exec(block, names)
        self.assertEqual(len(names['rows']), 2)
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'model.yml').write_text(yaml.safe_dump(names['cases']), encoding='utf-8')
            lines = re.findall(r'^python mky.py (.*)$', text, re.M)
            for line in lines:
                p = subprocess.run([sys.executable, str(HERE / 'mky.py'), *shlex.split(line)], cwd=d, capture_output=True, text=True)
                self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual([len((Path(d) / f).read_text().splitlines()) for f in ('results.csv', 'sweep.csv')], [202, 13])


class Baseline(unittest.TestCase):
    HIKE = kept('rate_hike')
    BOOM = kept('debt_boom')

    def test_a_growing_economy_worked_out_by_hand(self):
        # at rest K grows with labour and productivity, 3%: investment is (delta + 0.03) v = 0.24 of output, so the profit share is normal, and employment is emp_n
        found = mky.baseline(self.BOOM, ['emp', 'pi_s', 'd_Y'], ['K', 'w', 'D'])
        want = {'K': 0.95 * 107 * 3, 'D': (0.24 - 0.16) / 0.03 * 0.95 * 107, 'w': 1 - 0.16 - 0.04 * (0.24 - 0.16) / 0.03}
        for n, v in want.items():
            self.assertAlmostEqual(found['values'][n] / v, 1, 8, n)
        self.assertLess(max(found['drift'].values()), 1e-6)

    def test_recovers_the_demo_from_wrong_settings(self):
        free = ['payout', 'inv_0', 'lev_0', 'cap_B', 'c_wealth', 'gov_share', 'int_G0', 'res_ratio']
        spoiled = changed(self.HIKE, lambda s: [s['parameters'][n].update(default=s['parameters'][n]['default'] * k) for n, k in zip(free, (.6, 1.5, .8, 1.4, 1.3, .7, 2, .5))])
        before = copy.deepcopy(spoiled)
        steady = ['emp', 'prof_rate', 'inv_rate', 'omega', 'burden', *(f'{n} / Y' for n in ('Loans', 'Dep_F', 'Dep_H', 'Bonds', 'Res', 'YD_e', 'E_B', 'K'))]
        found = mky.baseline(spoiled, steady, free, set={'hike': 0})
        self.assertEqual(spoiled, before)
        for n in free:
            self.assertAlmostEqual(found['values'][n] / self.HIKE['parameters'][n]['default'], 1, 2, n)
        self.assertLess(max(found['drift'].values()), 1e-6)
        self.assertEqual(found['spec']['parameters']['hike']['default'], 0)

    def test_scenarios_and_net_worth(self):
        found = mky.baseline(Scenarios.DEMO, ['Y', 'K', 'YD_e'], ['c_basic', 'YD_e', 'r_bar'], {'Dep / Y': 1.5})
        self.assertLess(max(found['drift'].values()), 1e-6)
        self.assertAlmostEqual(found['values']['r_bar'], 0.03 + (170 / 1.5 - 100) * 3 / 300 * 0.1 / 0.2, 6)     # more use of capacity, so dearer loans to hold investment
        self.assertEqual(mky.check(found['spec']), [])

    def test_messages(self):
        steady = ['emp', 'pi_s', 'd_Y']
        cases = {'did you mean emp': lambda: mky.baseline(self.BOOM, ['empp'], ['K']), 'free fewer': lambda: mky.baseline(self.BOOM, ['emp'], ['K', 'w']),
                 'many baselines fit: k_0 and pi_n': lambda: mky.baseline(self.BOOM, steady, ['K', 'w', 'D', 'k_0', 'pi_n'], {'emp': 0.95, 'd_Y': 1}), 'no baseline found': lambda: mky.baseline(self.BOOM, steady, ['K']),
                 'continuous time': lambda: mky.baseline(SIM, ['Y'], ['G']), 'say what must hold still': lambda: mky.baseline(self.BOOM, [], ['K']),
                 'is not a parameter or stock': lambda: mky.baseline({**self.BOOM}, steady, ['KK']), 'write a number': lambda: mky.baseline(self.BOOM, steady, ['K'], {'emp': 'high'}),
                 'worked out from the rest': lambda: mky.baseline(Scenarios.DEMO, ['Y'], ['E_F']), 'both free and set': lambda: mky.baseline(self.BOOM, steady, ['K'], set={'K': 1})}
        for message, f in cases.items():
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                f()

    def test_from_a_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'm.yml').write_text(yaml.safe_dump(self.BOOM, sort_keys=False), encoding='utf-8')
            run = lambda *a, **k: subprocess.run([sys.executable, str(HERE / 'mky.py'), *a], cwd=d, capture_output=True, text=True, **k)
            typed = run('baseline', 'm.yml', '--steady', 'emp', 'pi_s', 'D / Y', '--free', 'N', 'w', 'D', 'k_0', '--target', 'emp=0.95', 'd_Y=1', '-o', 'a.yml')
            self.assertEqual(typed.returncode, 0, typed.stderr)
            menu = run(input=choice('baseline') + '\nm.yml\nemp pi_s "D / Y"\nN w D k_0\nemp=0.95 d_Y=1\n\nb.yml\nq\n')
            self.assertIn(typed.stdout.replace('a.yml', 'b.yml'), menu.stdout)
            made = yaml.safe_load((Path(d) / 'b.yml').read_text())
            self.assertAlmostEqual(mky.run(made)['d_Y'][-1], 1, 6)


class Discrete(unittest.TestCase):
    def same_in_minsky(self, spec, files=None, tolerance=1e-9):
        """Run a model in Minsky and with run(), and compare every variable in the last period."""
        m = mky.Model(spec, files)
        t, got = in_minsky(mky.build(spec, files), m.sim['tmax'])
        result = mky.run(spec, until=t, files=files)
        self.assertAlmostEqual(result['t'][-1], t)
        shown = {plain(k): v for k, v in got.items()}
        for n, d in m.info.items():
            if n in m.whole or n in {*m.read.values()}:         # not one number, or a copy for the tables that Minsky shows a step late and uses in time
                continue
            want, value = shown[plain(d['label'])], result[n][-1]
            if value is None or value != value:
                self.assertTrue(want is None or want != want, n)
            else:
                self.assertLess(abs(value - want), tolerance * max(1, abs(want)), n)
        return result

    def test_published_answers(self):
        """Table 3.4 of Godley and Lavoie (2007), at the precision printed there."""
        r = mky.run(changed(SIM, lambda s: s['equations'].update(H_close='H')))
        for n, want in {'Y': (38.5, 47.9, 100), 'T': (7.7, 9.6, 20), 'YD': (30.8, 38.3, 80), 'C': (18.5, 27.9, 80), 'H_close': (12.3, 22.7, 80)}.items():
            self.assertEqual([round(r[n][i], 1) for i in (1, 2, -1)], list(want), n)

    def test_lags_and_starting_values(self):
        spec = {'name': 'Lags', 'type': 'discrete', 'state_variables': {'K': {'initial': 10}},
                'equations': {'a': {'formula': 'a(-1) + 1', 'initial': 5}, 'b': 'a(-2)', 'c': 'd(a) + dlog(a)', 'e': 'K(-1)', 'f': 'K', 'g': 't(-1)'},
                'derivatives': [{'state_for': 'K', 'formula': 'a'}], 'simulation': {'tmax': 4}}
        r = self.same_in_minsky(spec)
        self.assertEqual({n: r[n][:3] for n in 'abefg'}, {'a': [6, 7, 8], 'b': [5, 5, 6], 'e': [10, 16, 23], 'f': [16, 23, 31], 'g': [-1, 0, 1]})
        self.assertEqual(r['K'], r['e'])

    def test_circles(self):
        base = {'name': 'Circle', 'type': 'discrete', 'simulation': {'tmax': 6}}
        line = self.same_in_minsky({**base, 'equations': {'x': '10 + 0.5 * y - 0.2 * z', 'y': '0.3 * x + z', 'z': '4 + 0.1 * x - 0.4 * y'}})
        for x, y, z in zip(line['x'], line['y'], line['z']):
            self.assertAlmostEqual(x, 10 + 0.5 * y - 0.2 * z, 12)
            self.assertAlmostEqual(z, 4 + 0.1 * x - 0.4 * y, 12)
        curve = self.same_in_minsky({**base, 'equations': {'x': {'formula': 'exp(-x)', 'initial': 0.5}}})
        self.assertAlmostEqual(curve['x'][-1], 0.5671432904097838, 12)

    def test_estimates(self):
        """Against the normal equations solved here from the raw file."""
        rows = {float(r[0]): dict(zip(('C', 'I', 'G', 'CA', 'T', 'B', 'N'), map(float, r[1:])))
                for r in (x.split(',') for x in FILES['us_annual.csv'].split()[2:])}
        for r in rows.values():
            r['Y'] = r['C'] + r['I'] + r['G'] + r['CA']
            r['YD'] = r['Y'] - r['T']
        years = range(1991, 2020)
        ln = math.log
        y = [ln(rows[k]['C'] / rows[k - 1]['C']) for k in years]
        x = [[1, ln(rows[k]['YD'] / rows[k - 1]['YD']), ln(rows[k - 1]['YD'] / rows[k - 1]['C'])] for k in years]
        a = [[sum(r[i] * r[j] for r in x) for j in range(3)] + [sum(r[i] * v for r, v in zip(x, y))] for i in range(3)]
        for i in range(3):
            a[i] = [v / a[i][i] for v in a[i]]
            for j in range(3):
                if j != i:
                    a[j] = [v - a[j][i] * w for v, w in zip(a[j], a[i])]
        got = mky.estimates(US, FILES)['cons']
        self.assertEqual(got['observations'], len(y))
        for b, want in zip(('b_0', 'b_1', 'b_2'), a):
            self.assertAlmostEqual(got['coefficients'][b]['value'], want[3], 9)

    def test_residuals_reproduce_the_data_then_forecast(self):
        future = FILES['us_annual.csv'] + '2026,,5800,5600,-1100,,,\n2027,,6000,5800,-1100,,,\n'
        spec = changed(US, lambda s: s.update(parameters={'use_residuals': {'default': 1}}))
        r = self.same_in_minsky(spec, {'us_annual.csv': future}, 1e-8)
        for t, y, actual in zip(r['t'], r['Y'], r['Y_actual']):
            if t <= 2025:
                self.assertAlmostEqual(y / actual, 1, 9)
        self.assertEqual(r['t'][-1], 2027)
        self.assertGreater(r['Y'][-1], r['Y'][-3])

    def test_for_each(self):
        spec = {'name': 'Two', 'type': 'discrete', 'for_each': {'c': ['DEU', 'FRA']}, 'parameters': {'G_{c}': {'default': 5}},
                'equations': {'C_{c}': '0.5 * Y_{c}', 'Y_{c}': 'C_{c} + G_{c}', 'Y_all': 'Y_DEU + Y_FRA'}, 'simulation': {'tmax': 3}}
        self.assertAlmostEqual(self.same_in_minsky(spec)['Y_all'][-1], 20)

    def test_sums_and_values_for_each_label(self):
        spec = {'name': 'Classes', 'type': 'discrete', 'for_each': {'c': ['N', 'S'], 'q': ['low', 'top']},
                'parameters': {'W_{c}_{q}': {'default': {'low': 1, 'top': 3}}, 'k_{c}': {'default': {'N': 10, 'S': 20}}},
                'equations': {'T_{c}': 'k_{c} * Sum(q, W_{c}_{q})', 'share_{c}_{q}': 'W_{c}_{q} / Sum(q, W_{c}_{q})', 'All': 'Sum(c, Sum(q, W_{c}_{q} ** 2)) - 1'}, 'simulation': {'tmax': 1}}
        got = self.same_in_minsky(spec)
        self.assertEqual([got[n][-1] for n in ('T_N', 'T_S', 'share_N_low', 'share_S_top', 'All')], [40, 80, 0.25, 0.75, 19])
        for says, formula in (('Sum first names what it adds over, c or q here', 'Sum(W_N_{q})'), ('not contain {q}', 'Sum(q, k_N)'), ('is not closed', 'Sum(q, W_N_{q}')):
            with self.subTest(says), self.assertRaisesRegex(mky.MkyError, says):
                mky.build(changed(spec, lambda s: s['equations'].update(All=formula)))
        with self.assertRaisesRegex(mky.MkyError, 'gives no value for S'):
            mky.build(changed(spec, lambda s: s['parameters']['k_{c}'].update(default={'N': 10})))
        with self.assertRaisesRegex(mky.MkyError, 'for_each lists the labels of q'):
            mky.build(small('Sum(q, x_{q})'))

    def test_data_in_continuous_time(self):
        spec = {'name': 'Fit', 'type': 'continuous', 'data': {'file': 'us_annual.csv'}, 'sample': {'start': 1995}, 'parameters': {'speed': {'default': 1}},
                'estimates': {'e': {'y': 'log(C)', 'x': {'c_0': 1, 'c_1': 'log(Y)'}}}, 'state_variables': {'Cons': {'initial': 4900}},
                'equations': {**{n: f'observed({n})' for n in ('I', 'G', 'CA')}, 'Y': 'C + I + G + CA', 'C': 'Cons', 'C_target': 'exp(c_0 + c_1 * log(Y))'},
                'derivatives': [{'state_for': 'Cons', 'formula': 'speed * (C_target - Cons)'}]}
        self.same_in_minsky(changed(spec, lambda s: s['sample'].update(end=2010)), FILES, 1e-5)

    def test_data_can_be_edited(self):
        text = mky.build(US, FILES)
        self.assertEqual(mky.edit(text, mky.read(text)), text)
        spec = mky.read(text)
        name = next(n for n, p in spec['parameters'].items() if 'series' in p and n.startswith('G'))
        last = list(spec['parameters'][name]['series'])[-1]
        spec['parameters'][name]['series'][last] += 100
        again = mky.edit(text, spec)
        t, got = in_minsky(again, 2025)
        want = mky.run(spec, until=t)['Y'][-1]
        self.assertNotAlmostEqual(want, mky.run(US, files=FILES)['Y'][-1], 3)
        self.assertLess(min(abs(v / want - 1) for v in got.values() if v is not None), 1e-9)

    def test_names_in_the_guide_exist(self):
        made = mky.lower(US, FILES)
        for n in ('b_1', 'b_1_se', 'b_1_t', 'cons_R2', 'cons_DW', 'cons_n', 'cons_residual', 'Y_gap'):
            self.assertIn(n, made['equations'])
        self.assertEqual((made['type'], made['parameters']['use_residuals']['default']), ('stepped', 0))

    def test_two_countries_whose_incomes_depend_on_each_other(self):
        """Imports of one are exports of the other, so both incomes are found together. Set against the two equations solved by hand."""
        spec = kept('two_countries')
        self.assertEqual([c['exact'] for c in mky.Model(spec).solved], [True])
        got, (end, played) = mky.run(spec), in_minsky(mky.build(spec), 60)
        H, G, mu = [60.0, 60.0], (20, 25), (0.18, 0.25)
        a, b = (1 - 0.7 * 0.8 + m for m in mu)
        for t in range(61):
            x, y = (g + 0.3 * h for g, h in zip(G, H))
            Y = (b * x + mu[1] * y) / (a * b - mu[0] * mu[1]), (a * y + mu[0] * x) / (a * b - mu[0] * mu[1])
            for n, want in zip(('Y_N', 'Y_S', 'H_N', 'H_S'), (*Y, *H)):
                self.assertAlmostEqual(got[n][t], want, 9, f'{n} in period {t}')
            if t < 60:
                H = [H[k] + G[k] - 0.2 * Y[k] + mu[1 - k] * Y[1 - k] - mu[k] * Y[k] for k in (0, 1)]
        self.assertEqual(end, 60)
        shown = {plain(k): v for k, v in played.items()}
        for n, want in zip(('Y_N', 'Y_S', 'H_N', 'H_S'), (*Y, *H)):
            self.assertAlmostEqual(shown[plain(n)], want, 9, n)

    def test_link_into_a_circle_is_left_out(self):
        spec = changed(SIM, lambda s: s.update(chain_config={'default': 'x', 'named_configurations': {'x': {'chains': [['T', 'YD', 'C', 'Y']]}}}))
        self.assertTrue(any('left out, because' in w for w in mky.check(spec)))
        self.same_in_minsky(spec)

    def test_messages(self):
        def eq(**new):
            return lambda s: s['equations'].update(new)
        gap = {'us_annual.csv': FILES['us_annual.csv'].replace('\n2000,', '\n2050,')}
        cases = [
            ('is a lag', SIM, lambda s: s.update(type='continuous'), None),
            ('no single answer exists', SIM, eq(A='B', B='A'), None),
            ('takes a starting value', SIM, eq(A='exp(-A)'), None),
            ('needs a data section', SIM, eq(A='observed(Y)'), None),
            ('pass the text of us_annual.csv', US, lambda s: None, {}),
            ('where the data have no value', US, lambda s: s['sample'].update(start=1990), FILES),
            ('needs a value before the first period', US, eq(Z='0.5 * Z(-1) + G'), FILES),
            ('is not an identity between series that do', US, eq(Z='V + t', W='observed(Z)'), FILES),
            ('depend on each other', US, lambda s: s['state_variables'].update(V={'initial': '-E_g'}, E_g={'initial': '-V'}), FILES),
            ('is not a parameter or a stock', US, lambda s: s['state_variables'].update(V={'initial': '2 * Y'}), FILES),
            ('is a name the compiler needs', US, lambda s: s.update(parameters={'C_lag1': {'default': 1}}), FILES),
            ('periods must follow each other', US, lambda s: None, gap),
            ('constant or a combination of the other regressors', US,
             lambda s: s['estimates'].update(q={'y': 'C', 'x': {'a_0': 1, 'a_1': 'Y', 'a_2': '2 * Y'}}), FILES),
            ('cannot apply .* to a whole series', US,
             lambda s: s['estimates'].update(q={'y': 'C', 'x': {'a_0': 1, 'a_1': 'Max(Y, 3)'}}), FILES),
        ]
        for message, spec, f, files in cases:
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                mky.build(changed(spec, f), files)
        with self.assertRaisesRegex(mky.MkyError, 'once per period'):
            mky.run(SIM, every=0.5)

    def test_from_a_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'model.yml').write_text(yaml.safe_dump(US), encoding='utf-8')
            (Path(d) / 'us_annual.csv').write_text(FILES['us_annual.csv'], encoding='utf-8')
            for line, expected in {'estimates model.yml': 'Durbin-Watson', 'build model.yml -o model.mky': 'solved together',
                                   'run model.mky --show Y': '2025', 'sweep model.yml --vary use_residuals=0,1 --measure "last Y"': 'last Y'}.items():
                p = subprocess.run([sys.executable, str(HERE / 'mky.py'), *shlex.split(line)], cwd=d, capture_output=True, text=True)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertIn(expected, p.stdout)



class Agents(unittest.TestCase):
    """Many people, firms and banks with numbers of their own."""
    same_in_minsky = Discrete.same_in_minsky
    TOWN = MODELS['A town of five hundred']

    @staticmethod
    def small(equations, agents=None, until=6, **more):
        return {'name': 'Agents', 'type': 'discrete', 'agents': agents or {'people': 30, 'shops': 7}, 'equations': equations, 'simulation': {'t0': 0, 'tmax': until}, **more}

    def each(self, spec, names, until=None, settings=None):
        r = mky.Runner(spec)
        r.keep = {*names}
        return r.run(settings, until)

    def test_functions_agree_with_minsky(self):
        """Each answer is weighed by the number of the agent, so that a value given to the wrong one shows."""
        weigh = lambda a, kind='people': f'sum(({a}) * (1 + {kind}))'
        spec = self.small({'x': 'uniform(people)', 'shop': 'floor(7 * uniform(people))', 'price': '1 + uniform(shops)', 'z': 'normal(people)',
                           'one': weigh('gather(price, shop)'), 'two': weigh('sum(x * (shop == shops), people)', 'shops'), 'three': weigh('turns(x, people)'),
                           'four': weigh('ahead(x)'), 'five': weigh('ahead(price, 1 / price, shops)', 'shops'), 'six': weigh('pick(price, shops, people)'), 'seven': weigh('survive(x, people)'),
                           'eight': weigh('rank(x, people)'), 'nine': 'quantile(x, 0.5, people)', 'ten': weigh('z'), 'eleven': 'uniform()', 'twelve': 'mean(x) + supremum(x) - infimum(x)',
                           'left': 'turns(x, people)', 'line': 'ahead(price)', 'deal': 'match(x, left, price, line)', 'thirteen': weigh('sum(deal, shops)'), 'fourteen': weigh('sum(deal, people)', 'shops')})
        self.same_in_minsky(spec, tolerance=1e-7)

    def test_a_switch_between_rules_that_differ_by_agent(self):
        """Minsky's own switch ends the whole app if a later case has more values than the first."""
        for rule in (-1, 0, 1, 2, 5):
            with self.subTest(rule):
                spec = self.small({'x': 'uniform(people)', 'y': 'Switch(rule, 1, x, 2 * x)', 'z': 'sum(y * (1 + people))', 'v': 'sum(Switch(rule, x, 3, mean(x)) * (1 + people))'}, parameters={'rule': {'default': rule}})
                got = self.same_in_minsky(spec, tolerance=1e-7)
                self.assertAlmostEqual(got['z'][-1], {-1: 465, 0: 465, 1: got['z'][-1]}.get(rule, got['z'][-1]))

    def test_agents_in_continuous_time(self):
        spec = {'name': 'Cycles', 'type': 'continuous', 'agents': {'cycles': 200}, 'parameters': {'pace': {'each': 'cycles', 'default': '1 + 0.3 * (uniform(cycles) - 0.5)'}, 'tie': {'default': 0.5}},
                'state_variables': {'phase': {'each': 'cycles', 'initial': '6.283 * uniform(cycles)'}}, 'equations': {'c': 'mean(cos(phase))', 's': 'mean(sin(phase))', 'sync': 'sqrt(c**2 + s**2)'},
                'derivatives': [{'state_for': 'phase', 'formula': 'pace + tie * (s * cos(phase) - c * sin(phase))'}], 'simulation': {'tmax': 30}}
        t, got = in_minsky(mky.build(spec), 30)
        here = mky.run(spec, until=t)
        self.assertTrue(here['sync'][0] < 0.2 and here['sync'][-1] > 0.9)                       # cycles that pull at each other fall into step
        self.assertLess(min(abs(v - here['sync'][-1]) for v in got.values() if v is not None), 1e-6)

    def test_a_payment_within_one_sector(self):
        spec = kept('town')
        spec = spec | {'payments': [*spec['payments'], {'label': 'Gifts', 'from': 'People', 'to': 'People', 'amount': 'Tax'}]}
        with self.assertRaisesRegex(mky.MkyError, 'stays inside People'):
            mky.build(spec)

    def test_tables_keep_up_with_agents_in_continuous_time(self):
        spec = {'name': 'Savers', 'type': 'continuous', 'agents': {'people': 200}, 'parameters': {
                    'aim': {'default': 0.2}, 'jump': {'default': 0.5}, 'pace': {'each': 'people', 'default': '0.5 + uniform(people)'}, 'off': {'each': 'people', 'default': 'uniform(people) - 0.5'}},
                'state_variables': {'N': {'each': 'people', 'initial': 1}, 'Dep': {'initial': 'sum(N)'}, 'E_H': {}, 'E_B': {}},
                'equations': {'goal': 'aim - jump * (t > 5)', 'mood': '0.1 * mean(N) + goal', 'save': 'pace * (mood + off - N)', 'Flow': 'sum(save)', 'apart': 'Dep - sum(N)'},
                'derivatives': [{'state_for': 'N', 'formula': 'save'}], 'simulation': {'tmax': 20, 'step_max': 0.05},
                'godley_tables': {'tables': [{'name': 'People', 'account': 'Dep', 'asset_columns': ['Dep'], 'equity_column': 'E_H'},
                                             {'name': 'Bank', 'account': 'Dep', 'liability_columns': ['Dep'], 'equity_column': 'E_B'}]},
                'payments': [{'label': 'Saving', 'from': 'Bank', 'to': 'People', 'amount': 'Flow'}]}
        for version in VERSIONS:
            t, got = in_minsky(mky.build(spec), 8, version)
            got = {plain(k): v for k, v in got.items()}
            self.assertLess(abs(got['apart']), 1e-9)                                            # it was 3 when a table took the flow of the last step
            self.assertLess(abs(got['Dep'] - mky.run(spec, until=t)['Dep'][-1]), 1e-4)

    def test_an_edit_reaches_every_agent(self):
        """What opens with a number for each agent is changed in place, and nothing else moves."""
        town = kept('town')
        text = mky.build(town)
        places = lambda x: Counter((i.findtext('type'), i.findtext('x'), i.findtext('y')) for i in mky.parse_xml(x).iterfind('items/Item'))
        for what, change in {'nothing': lambda s: None, 'a setting': lambda s: s['parameters']['hours'].update(default='2 + uniform(people)'),
                             'an opening that now differs': lambda s: s['state_variables']['M'].update(initial='2 * uniform(people)'),
                             'an opening before the first period': lambda s: s['equations']['income'].update(initial=3), 'how many': lambda s: s['agents'].update(people=300)}.items():
            with self.subTest(what):
                spec = changed(town, change)
                edited = mky.edit(text, spec)
                self.assertFalse(places(text) - places(edited))
                t, got = in_minsky(edited, 20)
                here = mky.run(spec, until=t)
                for n in ('Dep', 'Y', 'apart'):
                    self.assertAlmostEqual(got[':' + n], here[n][-1], delta=1e-6 * (1 + abs(here[n][-1])))

    def test_an_edit_keeps_what_every_model_opens_with(self):
        for name in ('dollar_debt', 'velocity', 'agent_economy', 'inflation_learning', 'fair_coin'):
            with self.subTest(name):
                opens = lambda x: sorted((i.findtext('name'), i.findtext('x'), i.findtext('y'), i.findtext('init') or '') for i in mky.parse_xml(x).iterfind('items/Item') if (i.findtext('type') or '').startswith('Variable:'))
                text = mky.build(kept(name), FILES)
                self.assertEqual(opens(mky.edit(text, kept(name), FILES)), opens(text))

    def test_functions_give_the_right_answers(self):
        import numpy as np
        got = self.each(self.small({'x': 'uniform(people)', 'line': 'turns(x, people)', 'place': 'rank(x, people)', 'q': 'quantile(x, share, people)', 'who': 'pick(shops == 3, shops, people)',
                                    'shop': 'people - 7 * floor(people / 7)', 'by_shop': 'sum(x * (shop == shops), people)', 'w': 'x * (people < 2)', 'kept': 'survive(w, people)', 'dear': 'ahead(by_shop, by_shop, shops)'},
                                   {'people': 30, 'shops': 7, 'parts': 3}, parameters={'share': {'each': 'parts', 'values': [.1, .5, .9]}}),
                        ['x', 'line', 'place', 'q', 'who', 'by_shop', 'kept', 'dear', 'w'])
        flat = lambda n, i: np.asarray(got[n][i], float).ravel()
        for i in range(7):
            x, line = flat('x', i), flat('line', i)
            order = np.argsort(line)
            np.testing.assert_allclose(line[order], np.cumsum(x[order]) - x[order], atol=1e-12)          # a line: each stands behind the sum of those before
            np.testing.assert_array_equal(flat('place', i), np.argsort(np.argsort(x)))
            np.testing.assert_allclose(flat('q', i), np.sort(x)[[2, 14, 26]], atol=1e-12)
            self.assertEqual({*flat('who', i)}, {3})
            np.testing.assert_allclose(flat('by_shop', i), [x[k::7].sum() for k in range(7)])
            kept, w = np.bincount(flat('kept', i).astype(int), minlength=30), flat('w', i)
            self.assertTrue((abs(kept - 30 * w / w.sum()) < 1).all())                                     # copies in proportion, to less than one
            y = np.sort(flat('by_shop', i))
            np.testing.assert_allclose(np.sort(flat('dear', i)), np.cumsum(y) - y, atol=1e-12)
        self.assertGreater(len({tuple(np.argsort(flat('line', i))) for i in range(7)}), 6)                # another order every period

    def test_random_numbers(self):
        import numpy as np
        spec = self.small({'u': 'uniform(people)', 'v': 'uniform(people)', 'a': 'uniform(people, 7)', 'b': 'uniform(people, 7)', 'z': 'normal(people)', 'one': 'uniform()'}, {'people': 2000}, 50)
        got = self.each(spec, 'uvabz')
        u, v, a, b, z = (np.array([np.ravel(x) for x in got[n]]) for n in 'uvabz')
        self.assertTrue((a == b).all())
        self.assertTrue(u.min() > 0 and u.max() < 1)
        for x, y in ((u[1:], u[:-1]), (u, v), (u[:, 1:], u[:, :-1])):         # from one period, one call and one person to the next
            self.assertLess(abs(np.corrcoef(x.ravel(), y.ravel())[0, 1]), 0.02)
        self.assertLess(abs(u.mean() - 0.5), 0.01)
        self.assertLess(abs(z.mean()) + abs(z.std() - 1), 0.03)
        self.assertEqual(len({*got['one']}), 51)
        again, other = self.each(spec, 'u')['u'], self.each(spec, 'u', settings={'seed': 2})['u']
        self.assertTrue((np.array(again) == np.array(got['u'])).all())
        self.assertFalse((np.array(other) == np.array(got['u'])).any())

    def test_openings_by_formula(self):
        got = self.each(self.small({'total': 'sum(M)'}, state_variables={'M': {'each': 'people', 'initial': 'base + uniform(people)'}, 'All': {'initial': 'sum(M)'}},
                                   parameters={'base': {'default': 2}}, derivatives=[{'state_for': 'M', 'formula': '0 * M'}, {'state_for': 'All', 'formula': '0 * All'}]), ['M'])
        self.assertAlmostEqual(got['All'][0], float(got['M'][0].sum()), 9)
        self.assertEqual(len({*got['M'][0].ravel().tolist()}), 30)
        self.assertTrue(2 < got['M'][0].min() and got['M'][0].max() < 3)

    def test_accounts_of_agents_match_the_tables(self):
        self.assertLess(max(mky.run(self.TOWN)['apart']), 1e-9)
        self.same_in_minsky(self.TOWN, tolerance=1e-7)
        for name in ('agent_economy', 'failing_firms', 'people_firms_banks'):
            with self.subTest(name):
                self.same_in_minsky({**kept(name), 'simulation': {**kept(name)['simulation'], 'tmax': 15}}, tolerance=1e-6)

    def test_one_number_for_everyone(self):
        """Minsky stops at a look-up in one number, so where everyone counts the same it is written out for each."""
        weigh = lambda a: f'sum(({a}) * (1 + people))'
        got = self.same_in_minsky(self.small({'one': weigh('turns(1, people)'), 'two': weigh('turns(h * (1 + t), people)'), 'three': weigh('rank(h, people)'), 'four': weigh('ahead(1, people, people)'),
                                              'places': 'sum(turns(1, people))'}, parameters={'h': {'default': 2}}), tolerance=1e-7)
        self.assertEqual({*got['places']}, {30 * 29 / 2})
        for formula in ('gather(h, people)', 'runningSum(h, people)', 'sum(h, people)'):
            with self.subTest(formula), self.assertRaisesRegex(mky.MkyError, 'differs? over'):
                mky.build(self.small({'x': formula}, parameters={'h': {'default': 2}}))

    def test_a_payment_may_be_a_formula_with_totals(self):
        for amount in ('tax * sum(wage)', '-tax * sum(wage)', '-(tax * sum(wage)) / size(people)', 'tax * Dep(-1)', 'sum(wage) * (1 - tax)', 'uniform() * mean(wage * (people > 3))', 'sum(turns(wage, people) < 9) / 10'):
            with self.subTest(amount):
                spec = self.small({'apart': 'Dep + Dep_G'}, parameters={'tax': {'default': 0.2}, 'wage': {'each': 'people', 'default': '1 + uniform(people)'}},
                                  state_variables={'Dep': {'initial': 30}, 'Dep_G': {'initial': -30}, 'E_P': {}, 'E_G': {}},
                                  godley_tables={'tables': [{'name': 'People', 'account': 'Dep', 'asset_columns': ['Dep'], 'equity_column': 'E_P'},
                                                            {'name': 'Government', 'account': 'Dep_G', 'asset_columns': ['Dep_G'], 'equity_column': 'E_G'}]},
                                  payments=[{'label': 'Taxes', 'from': 'People', 'to': 'Government', 'amount': amount}])
                got = self.same_in_minsky(spec, tolerance=1e-7)
                self.assertLess(max(map(abs, got['apart'])), 1e-9)
                self.assertEqual(got['Dep'][-1] > 30, amount.startswith('-'))

    def test_tries_in_the_guide_follow_a_link_that_changes(self):
        part = next(b for b in BLOCKS if 'guess' in (b.get('equations') or {}))
        spec = {**self.small({'truth': 'Piecewise((1, t < 100), (2, True))', 'x': '2 * normal()', 'y': 'truth * x + 0.5 * normal()', **part['equations']}, {'tries': 500}, 200),
                **{k: part[k] for k in ('state_variables', 'derivatives')}}
        for drift, misses in ((0.05, lambda m: m < 0.15), (0, lambda m: m > 0.5)):
            got = mky.run({**spec, 'parameters': {'drift': {'default': drift}, 'noise': {'default': 0.5}}})
            self.assertLess(abs(got['b_m'][99] - 1), 0.2)
            self.assertTrue(misses(abs(sum(got['b_m'][130:]) / len(got['b_m'][130:]) - 2)), drift)

    def test_opening_values_follow_the_seed(self):
        """Another seed is another set of people, in run as in a file built with it. Look-ups work there as they do in equations."""
        each = lambda f, kind='people': {'each': kind, 'default': f}
        spec = self.small({'first': 'sum(home == 0)', 'gap': 'sum(Abs(place - rank(x, people)))', 'gap_2': 'sum(Abs(before - ahead(x)))', 'top': 'sum(x > high)', 'queue': 'sum(line)', 'alike': 'sum(Abs(a - b))',
                           'pairs': 'sum(link)', 'total': 'sum(M)'}, {'people': 300, 'shops': 5},
                          parameters={'size': each('1 / (1 + shops)', 'shops'), 'home': each('pick(size, shops, people)'), 'x': each('exp(normal(people))'), 'place': each('rank(x, people)'),
                                      'before': each('ahead(x)'), 'high': each('quantile(x, 0.9, people)'), 'line': each('turns(1, people)'), 'a': each('uniform(people, 7)'), 'b': each('uniform(people, 7)'),
                                      'link': each('uniform(people, shops)', ['people', 'shops'])},
                          state_variables={'M': {'each': 'people', 'initial': 'x * (1 + a)'}}, derivatives=[{'state_for': 'M', 'formula': '0 * M'}])
        self.assertEqual(mky.check(spec), [])
        seen = set()
        for seed in (1, 2, 3):
            at = {**spec, 'parameters': {'seed': {'default': seed}, **spec['parameters']}}
            got, built = mky.run(spec, {'seed': seed}), self.same_in_minsky(at, tolerance=1e-7)
            for n in spec['equations']:
                self.assertAlmostEqual(got[n][-1], built[n][-1], 9, n)
            self.assertEqual([got[n][-1] for n in ('gap', 'gap_2', 'top', 'queue', 'alike')], [0, 0, 30, 300 * 299 / 2, 0])
            self.assertTrue(100 < got['first'][-1] < 160)               # its odds are 0.44
            seen.add((got['total'][-1], got['pairs'][-1]))
        self.assertEqual(len(seen), 3)
        for formula, message in (('match(x, x, x, x)', 'works in equations only'), ('survive(x, people)', 'works in equations only'), ('uniform()', 'names whom it is for')):
            with self.subTest(formula), self.assertRaisesRegex(mky.MkyError, message):
                mky.build({**spec, 'parameters': {**spec['parameters'], 'z': each(formula)}})

    def test_loans_between_banks(self):
        """The recipe in the guide: what banks lent adds up to what they owe, and a failure costs those who lent to it."""
        spec = self.small({'failed': 'And(banks == 2, t == 1)', 'lent': 'sum(X(-1), peers)', 'owes': 'relabel(sum(X(-1), banks), banks)', 'lost': 'sum(X(-1) * relabel(failed, peers), peers)',
                           'gap': 'sum(lent) - sum(owes)', 'all': 'sum(lost)', 'due': 'sum(owes * failed)', 'own': 'sum(lost * failed)'}, {'banks': 9, 'peers': 9}, 3,
                          state_variables={'X': {'each': ['banks', 'peers'], 'initial': 'uniform(banks, peers) * (banks != peers)'}}, derivatives=[{'state_for': 'X', 'formula': '-X(-1) * relabel(failed, peers)'}])
        got = self.same_in_minsky(spec, tolerance=1e-7)
        self.assertTrue(got['all'][1] > 1 and abs(got['all'][1] - got['due'][1]) < 1e-9 and max(map(abs, got['gap'])) < 1e-9 and got['own'][1] == 0)
        self.assertEqual(got['all'][2], 0)

    def test_what_is_read_back_runs_the_same(self):
        for name in ('fair_coin', 'shoppers', 'failing_firms', 'agent_economy', 'inflation_views', 'inflation_learning', 'town', 'people_firms_banks'):
            with self.subTest(name):
                spec = kept(name)
                text = mky.build(spec, FILES)
                back = mky.read(text)
                self.assertNotIn('unsupported', back)
                self.assertEqual({k: v for k, v in mky.Model(spec, FILES).agents.items() if k in back['agents']}, {**back['agents']})
                self.assertEqual(mky.edit(text, back), text)
                until = mky.Model(spec, FILES).sim['t0'] + 5
                a, b = mky.run(spec, until=until, files=FILES), mky.run(back, until=until)
                for n in a.keys() & b.keys():
                    self.assertLessEqual(abs(a[n][-1] - b[n][-1]), 1e-9 * max(1, abs(a[n][-1])), n)
                self.assertGreater(len(a.keys() & b.keys()), 9)

    def test_drawn_after_a_run(self):
        spec = {**self.TOWN, 'simulation': {'t0': 0, 'tmax': 20}}
        self.assertTrue(mky.render(spec, result=mky.run(spec)).startswith(b'\x89PNG'))

    def test_plots_name_their_agents(self):
        plot = lambda pen: self.small({'x': 'uniform(people)'}, minsky_plots={'widgets': [{'title': 'P', 'ports': {'y_left': [pen]}}]})
        m = mky.Model(plot({'variable': 'x', 'label': 'Person', 'agents': [0, 4]}))
        self.assertEqual([m.legend(v) for v, *_ in m.plots[0]['left']], ['Person 0', 'Person 4'])
        self.assertTrue(any('agents' in w for w in mky.check(plot({'variable': 'x'}))))

    def test_mistakes_say_what_to_do(self):
        for equations, message in (({'x': 'uniform(peple)'}, 'peple is not under agents'), ({'x': 'quantile(1)'}, 'quantile'), ({'x': 'turns(people)'}, 'random order')):
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                mky.build(self.small(equations))
        with self.assertRaisesRegex(mky.MkyError, '2 or more'):
            mky.build(self.small({'x': '1'}, {'people': 1}))

    def test_no_stored_text_can_stop_minsky_from_opening_a_file(self):
        root = mky.ET.Element('Minsky')
        mky.put(root, 'tensorData', 'a=<=b=<c=&=<=')
        text = mky.write_xml(root)
        self.assertNotIn('=&lt;=', text)
        self.assertEqual(html.unescape(re.search('<tensorData>(.*?)</', text)[1]), 'a=<=b=<c=&=<=')

    def test_sweeps_over_seeds(self):
        rows = mky.sweep(self.TOWN, {'G': [90, 110]}, ['last idle', 'mean low'], until=20, seeds=4)
        self.assertEqual(list(rows[0]), ['G', 'last idle', 'sd of last idle', 'mean low', 'sd of mean low'])
        alone = [mky.sweep(self.TOWN, {'G': [90], 'seed': [k]}, ['mean low'], until=20)[0]['mean low'] for k in (1, 2, 3, 4)]
        self.assertAlmostEqual(rows[0]['mean low'], sum(alone) / 4, 12)
        self.assertEqual(rows, mky.sweep(self.TOWN, {'G': [90, 110]}, ['last idle', 'mean low'], until=20, seeds=4, workers=3))
        with self.assertRaisesRegex(mky.MkyError, 'this model has none'):
            mky.sweep(GOODWIN, [{}], seeds=3)

    def test_distributions(self):
        found = mky.distribution(self.TOWN, ['M', 'hours'], at=[0, 60])
        self.assertEqual(list(found), ['month 0', 'month 60'])
        self.assertEqual([len(x) for x in found['month 0'].values()], [500, 500])
        told = [mky.inequality(x['M']) for x in found.values()]
        self.assertAlmostEqual(told[0]['gini'], 0, 9)
        self.assertGreater(told[1]['gini'], 0.1)
        self.assertAlmostEqual(mky.inequality([0, 0, 0, 1])['gini'], 0.75)
        self.assertNotIn('gini', mky.inequality([-1, 2]))
        self.assertEqual(list(mky.distribution(self.TOWN, 'M', at=[60], only=[])), ['baseline, month 60', 'cuts, month 60'])
        with self.assertRaisesRegex(mky.MkyError, 'no number for each agent'):
            mky.distribution(self.TOWN, 'Y')

    def test_curves_are_drawn_without_a_run(self):
        rows = mky.sweep(self.TOWN, {'G': [90, 110]}, ['last idle'], until=10, seeds=2)
        spread = mky.distribution_curves(mky.distribution(self.TOWN, 'M', at=[0, 60]))
        for text, lines in ((spread, 4), (mky.sweep_curves(rows, {'G': [90, 110]}), 3)):
            back = mky.read(text)
            self.assertNotIn('unsupported', back)
            self.assertEqual(len(back['parameters']), lines)
            self.assertTrue(all('along' in p for p in back['parameters'].values()))
            self.assertNotIn('Press Play', text)
            self.assertEqual(mky.build(back), text)
            self.assertTrue(mky.render(text).startswith(b'\x89PNG'))
            in_minsky(text, 1)

    def test_fit_finds_what_it_was_given(self):
        spec = {**self.small({'x': 'a * mean(uniform(people)) + b', 'y': 'b * (1 + 0.1 * uniform())'}, until=30), 'parameters': {'a': {'default': 1}, 'b': {'default': 1}, 'c': {'default': 1}}}
        spec['equations']['z'] = '0 * c'
        found = mky.fit(spec, {'a': (0, 5), 'b': (0, 4), 'c': (0, 1)}, [{'measure': 'mean x', 'value': 3.5, 'give': 0.02}, {'measure': 'mean y', 'value': 2.1, 'give': 0.02}], cases=60, rounds=4, seeds=2)
        s = found['settings']
        self.assertAlmostEqual(s['b']['middle'], 2, 1)
        self.assertAlmostEqual(s['a']['middle'], 3, 0)
        self.assertGreater(s['c']['left'], 0.7)                               # nothing says anything about it
        self.assertLess(s['b']['left'], 0.1)
        for part in (found, s['a'], found['matches'][0], found['together'][0], found['cases'][0]):
            for k in part:
                self.assertRegex(TEXT, rf'`{k}`')

    def test_from_a_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'm.yml').write_text(yaml.safe_dump({**self.TOWN, 'simulation': {'t0': 0, 'tmax': 12}}, sort_keys=False), encoding='utf-8')
            run = lambda *a, **k: subprocess.run([sys.executable, str(HERE / 'mky.py'), *a], cwd=d, capture_output=True, text=True, **k)
            number = {n: str(i) for i, (n, _) in enumerate(mky.MENU, 1)}
            free = ('--free', 'c_Y=0.5:0.9', '--match', 'mean idle=0.07:0.01', '--cases', '20', '--rounds', '2', '--seeds', '1')
            one, two = run('fit', 'm.yml', *free), run(input=choice('fit') + '\nm.yml\nc_Y=0.5:0.9\nmean idle=0.07:0.01\n\n20\n2\n1\n\n\n\n\nq\n')
            self.assertEqual(one.returncode, 0, one.stderr)
            self.assertRegex(one.stdout, r'(?s)c_Y.*mean idle')
            self.assertIn(one.stdout.strip(), two.stdout, two.stderr)
            for typed, asked in ((('distribution', 'm.yml', '--show', 'M', '--at', '0', '12', '-o', 'a.mky'), f"{number['distribution']}\nm.yml\nM\n0 12\n\n\nb.mky\nq\n"),
                                 (('sweep', 'm.yml', '--vary', 'G=90,110', '--seeds', '2', '--measure', 'last idle', '-o', 'a.mky'), f"{number['sweep']}\nm.yml\nG=90,110\n2\n\nlast idle\n\n\nb.mky\nq\n")):
                with self.subTest(typed[0]):
                    one, two = run(*typed), run(input=asked)
                    self.assertEqual(one.returncode, 0, one.stderr)
                    self.assertIn(one.stdout.replace('a.mky', 'b.mky').strip(), two.stdout)
                    self.assertEqual((Path(d) / 'a.mky').read_text(), (Path(d) / 'b.mky').read_text())


class Names(unittest.TestCase):
    def test_no_helper_replaces_another(self):
        """Two functions of one name: the later wins, and whatever called the first quietly does something else."""
        tree = ast.parse(Path(mky.__file__).read_text(encoding='utf-8'))
        for scope in (tree, *(x for x in ast.walk(tree) if isinstance(x, ast.ClassDef))):
            names = [x.name for x in scope.body if isinstance(x, (ast.FunctionDef, ast.ClassDef))]
            self.assertEqual({n for n in names if names.count(n) > 1}, set())

    def test_no_variable_hides_a_function(self):
        """A name that a function gives a value further down is a variable of its own from its first line, so calling the helper of that name above fails."""
        tree = ast.parse(Path(mky.__file__).read_text(encoding='utf-8'))
        helpers = {x.name for x in tree.body if isinstance(x, ast.FunctionDef)}
        for f in (x for x in ast.walk(tree) if isinstance(x, ast.FunctionDef)):
            own, rest = [], [*f.body]
            while rest:
                x = rest.pop()
                own.append(x)
                if not isinstance(x, (ast.FunctionDef, ast.ClassDef, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                    rest += ast.iter_child_nodes(x)
            made = {x.id: 0 for x in own if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store) and x.id in helpers}
            for n in made:
                first = min(x.lineno for x in own if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store) and x.id == n)
                self.assertFalse([x.lineno for x in own if isinstance(x, ast.Call) and isinstance(x.func, ast.Name) and x.func.id == n and x.lineno < first], f'{f.name}: {n}')


def drawn_in_minsky(text, until=None):
    """Minsky's own picture size, before or after a run, and where it puts every port, item by item."""
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / 'a.mky').write_text(text, encoding='utf-8')
        p = subprocess.run(['/opt/homebrew/bin/python3', '-c', DRAWN, str(HERE.parent / VERSIONS['3.34.2']), f'{d}/a.mky', f'{d}/a.png', *([] if until is None else [str(until)])], capture_output=True, text=True)
        return json.loads(p.stdout.split('RESULT')[1])


def sheet():
    """Every operation, then each other kind of icon turned eight ways, and some that were resized."""
    root, count = ET.Element('Minsky'), itertools.count()
    mky.put(root, 'schemaVersion', 3)
    ET.SubElement(root, 'wires')
    items = ET.SubElement(root, 'items')

    def item(kind, x, y, ports, turn=0, w=0, h=0, scale=1, **more):
        e = ET.SubElement(items, 'Item')
        for k, v in {'id': next(count), 'type': kind, 'x': x, 'y': y, 'scaleFactor': scale, 'rotation': turn, 'width': w, 'height': h, **more}.items():
            mky.put(e, k, v)
        p = ET.SubElement(e, 'ports')
        for _ in range(ports):
            mky.put(p, 'int', next(count))
        return e
    two = {'add', 'subtract', 'multiply', 'divide', 'pow', 'le', 'lt', 'eq', 'min', 'max', 'and_', 'or_', 'log', 'covariance', 'correlation',
           'linearRegression', 'innerProduct', 'outerProduct', 'gather', 'meld', 'merge', 'polygamma'}
    for k, o in enumerate([*mky.TEXT_ICONS, *mky.LINE_ICONS, 'differentiate', 'floor']):
        item(f'Operation:{o}', 40 + 60 * (k % 12), 40 + 50 * (k // 12), 3 if o in two else 1 if o in {'time', 'euler', 'pi', 'zero', 'one', 'inf'} else 2)
    names = [r'\tau_\mathrm{RD}', r'GDP^{CO_2}', r'\sqrt{x}_t', r'x_\tau y', r'r_{P^.}', r'\sqrt[3]2', r'\mathbf{W}_{t+1}', 'K:L_r']
    for k, turn in enumerate(range(0, 360, 45)):
        x = 60 + 110 * k
        item('Operation:subtract', x, 360, 3, turn)
        item('Variable:flow', x, 430, 2, turn, name=':' + names[k])
        item('Variable:parameter', x, 510, 1, turn, name=f'par{k}', init=str(2.5 * 10 ** (k - 3)))
        item('Item', x, 590, 0, turn, detailedText='Note a_b^2')
        item('SwitchIcon', x, 670, 4, turn, 40, 40)
        held = item('Variable:integral', x + 20, 780, 2, name=f's{k}', init=str(k))
        integral = item('IntOp', x, 780, 0, turn, intVar=held.findtext('id'))
        mky.put(integral.find('ports'), 'int', held.findtext('ports/int'))
        for _ in range(2):
            mky.put(integral.find('ports'), 'int', next(count))
        item('VarConstant', x, 860, 1, turn, init=str(-1.2345 * 10 ** (k - 4)))
    item('Operation:multiply', 60, 960, 3, 0, 60, 50)
    item('Operation:max', 450, 960, 3, 90, 60, 40)
    item('Variable:flow', 320, 960, 2, 0, 120, 50, name='wide')
    item('Item', 620, 960, 0, 0, 0, 0, 2, detailedText=r'Large \alpha_{t+1} \beta^2 & <x>')
    return mky.write_xml(root)


HOVERED = '''
import json, sys
sys.path.insert(0, sys.argv[1])
from pyminsky import minsky
minsky.defaultFont("")
minsky.load(sys.argv[2])
def drawn():
    minsky.renderCanvasToPNG(sys.argv[3])
    return open(sys.argv[3], "rb").read()
minsky.canvas.mouseMove(-1e5, -1e5)
before, got, seen = drawn(), [], set()
items = [minsky.model.items[k] for k in range(len(minsky.model.items))]
for i in items:
    shown = None
    if i.visible():
        minsky.canvas.mouseMove(i.x(), i.y())
        shown = [j.tooltip() for j in items if j.mouseFocus()]
        if i.classType() not in seen and i.tooltip():
            seen.add(i.classType())
            shown.append(drawn() != before)
    got.append([i.classType(), i.tooltip(), shown])
print("RESULT" + json.dumps(got))
'''


def hovered_in_minsky(text, version):
    """Each item, its hover text, and what is shown with the mouse on it: the texts, then whether the picture changed, for one item of each kind."""
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / 'model.mky').write_text(text, encoding='utf-8')
        p = subprocess.run([sys.executable, '-c', HOVERED, str(HERE.parent / VERSIONS[version]), f'{d}/model.mky', f'{d}/model.png'], capture_output=True, text=True, timeout=120)
    line = next((x for x in p.stdout.splitlines() if x.startswith('RESULT')), None)
    if line is None:
        raise AssertionError(p.stderr[-500:])
    return json.loads(line[6:])


def what(item):
    """What a note is, whatever its hover text says."""
    return mky.in_words(item.findtext('tooltip') or '', back=True)


def plotted(**options):
    """The bank model with other options on its first plot."""
    return changed(BANK, lambda s: s['minsky_plots']['widgets'][0].update(options=options))


class Explained(unittest.TestCase):
    """The words on the canvas, and where legends and colours go."""

    def notes(self, text, start):
        return {what(i): i.findtext('detailedText') for i in mky.parse_xml(text).iterfind('items/Item') if i.findtext('type') == 'Item' and what(i).startswith(start)}

    def test_equations_are_captioned(self):
        captions = self.notes(mky.build(BANK), mky.CAPTION)
        said = {n for n, d in mky.Model(BANK).info.items() if d.get('about') or d['tip']} & mky.Model(BANK).eqs.keys()
        self.assertTrue(said)
        self.assertLessEqual({mky.CAPTION + mky.Model(BANK).info[n]['label'] for n in said}, {*captions})
        self.assertEqual(captions[mky.CAPTION + 'Int_L'].split('\n')[0], 'Int_L = r_L × Loans')

    def test_equations_are_written_out(self):
        label = lambda n: {'omega': '\\omega'}.get(n, mky.display(n))
        for formula, want in (('a*b/(c+d)', 'a × b / (c + d)'), ('a - (b - c)', 'a + c - b'), ('x**2', 'x^{2}'), ('Max(a, 0) * b', 'max(a, 0) × b'),
                              ('Piecewise((a, t < 5), (b, True))', 'a if t < 5, otherwise b'), ('Piecewise((a, t < 5), (b, True)) * c', '(a if t < 5, otherwise b) × c'),
                              ('c + Switch(k, a, b, d)', 'c + (a if k is 0, b if k is 1, otherwise d)'), ('-a/b', '(-a) / b'), ('exp(a)', 'exp(a)')):
            with self.subTest(formula):
                self.assertEqual(mky.written(mky.parse(formula), label), want)

    def test_editing_with_the_original_model_moves_nothing(self):
        demo = kept('rate_hike')
        for spec in (*MODELS.values(), demo):
            with self.subTest(spec['name']):
                text = mky.build(spec, FILES)
                places = lambda s: [(i.findtext('id'), i.findtext('x'), i.findtext('y')) for i in mky.parse_xml(s).iterfind('items/Item')]
                self.assertEqual(places(mky.edit(text, spec, FILES)), places(text))
        self.assertEqual(self.notes(mky.build({**BANK, 'canvas': {'captions': False}}), mky.CAPTION), {})

    def test_an_edit_keeps_captions_true(self):
        text = mky.build(GOODWIN)
        name = next(n for n in GOODWIN['equations'])
        spec = changed(mky.read(text), lambda s: s['equations'][name].update(description='Said another way'))
        label = mky.Model(GOODWIN).info[name]['label']
        after = mky.edit(text, spec)
        self.assertEqual(self.notes(after, mky.CAPTION + label)[mky.CAPTION + label], '\\pi_s = 1 - {\\omega}\nSaid another way')
        spec['equations'][name]['formula'] = f"2 * ({spec['equations'][name]['formula']})"
        again = mky.edit(after, spec)
        tips = [what(i) for i in mky.parse_xml(again).iterfind('items/Item')]
        self.assertEqual(tips.count(mky.CAPTION + label), 1)
        self.assertEqual(mky.edit(again, mky.read(again)), again)

    def test_start_here(self):
        spec = {**BANK, 'canvas': {'start_here': ['Set r_L to 0.1.'], 'controls': ['r_L']}}
        text = mky.build(spec)
        self.assertTrue(self.notes(text, mky.OWN_STEP)[mky.OWN_STEP].endswith('Set r_L to 0.1.'))
        self.assertEqual(mky.read(text)['canvas']['controls'], ['r_L'])
        self.assertEqual(mky.read(text)['canvas']['start_here'], ['Set r_L to 0.1.'])
        self.assertNotIn('notes', mky.read(text) if 'notes' not in BANK else {})
        self.assertEqual(self.notes(mky.build({**BANK, 'canvas': {'start_here': False}}), mky.START).keys(), {mky.PLOTS})

    def test_names_in_texts_are_shown_as_in_minsky(self):
        """Minsky reads h_min as h with a small m, and then in, and drops the space after \\eta. What read gives back is what was written."""
        text = 'With h_min at 0.02 and eta at 1, growth of jobs (h_min / 2) and x_other stay.'
        shown = 'With h_{min} at 0.02 and {\\eta} at 1, growth of jobs (h_{min} / 2) and x_other stay.'
        spec = {'name': 'Words', 'type': 'continuous', 'description': text, 'notes': [text], 'parameters': {'h_min': {'default': 0.02, 'description': text}, 'eta': {'default': 1}},
                'state_variables': {'jobs': {'initial': 1}}, 'derivatives': [{'state_for': 'jobs', 'formula': '-pay'}],
                'equations': {'pay': {'formula': 'h_min * eta * jobs', 'description': text}, 'half': 'pay / 2'},
                'minsky_plots': {'widgets': [{'title': 'Jobs', 'description': text, 'ports': {'y_left': ['jobs']}}]},
                'canvas': {'start_here': [text], 'controls': ['h_min'], 'sections': [{'title': 'One', 'note': text, 'equations': ['pay']}, {'title': 'Two', 'equations': ['half']}],
                           'loops': [{'through': ['jobs', 'pay'], 'title': 'Decay', 'says': text}], 'tabs': [{'title': 'Page', 'plots': ['Jobs'], 'notes': [text]}]}}
        file = mky.build(spec)
        root = mky.parse_xml(file)
        said = [' '.join(x.split()) for x in (i.findtext('detailedText') or '' for i in root.iter('Item') if i.findtext('type') == 'Item') if 'x_other' in x]
        self.assertGreaterEqual(len(said), 9)                           # about, step, setting, equation, plot, section, loop, note, tab
        for x in said:
            self.assertIn(shown, x)
        self.assertEqual(''.join(run[0] for run in mky.latex(shown)), 'With hmin at 0.02 and η at 1, growth of jobs (hmin / 2) and xother stay.')
        again = mky.read(file)
        self.assertEqual((again['notes'], again['canvas']['start_here'], again['canvas']['sections'][0]['note'], again['canvas']['tabs'][0]['notes'], again['minsky_plots']['widgets'][0]['description']),
                         ([text], [text], text, [text], text))
        self.assertEqual(mky.edit(file, again), file)
        renamed = mky.edit(file, changed(again, lambda s: s['equations']['pay'].update(description='Falls with h_min each year')))
        self.assertIn('h_{min}&#0032;each', renamed)

    def test_start_here_explains_the_last_cell_of_a_table(self):
        def step(*opening):
            stocks = dict(zip(('L', 'B', 'D', 'G'), opening))
            spec = {'name': 'Bank', 'type': 'continuous', 'parameters': {'L_0': {'default': 90}}, 'equations': {'new': '0.1 * L'},
                    'state_variables': {n: {'initial': v} for n, v in stocks.items()},
                    'godley_tables': {'tables': [{'name': 'Bank', 'asset_columns': ['L', 'B'], 'liability_columns': ['D', 'G'], 'equity_column': 'E',
                                                  'flows': [{'label': 'Loans', 'entries': {'L': 'new', 'D': 'new'}}]}]}}
            return next(i.findtext('detailedText') for i in mky.parse_xml(mky.build(spec)).iterfind('items/Item') if 'last cell is 0' in ' '.join((i.findtext('detailedText') or '').split()))
        said = lambda *opening: ' '.join(step(*opening).split()).split('last cell is 0.')[1].strip()
        self.assertEqual(said(90, 33, 108, 5), '')
        self.assertEqual(said('L_0', 33, 108, 5), 'In the first row, Initial Conditions, that cell can show names instead: what they are worth adds up to 0.')
        self.assertEqual(said(90, 33, 108.16, 5), '3.55271e-15 is 0 with a rounding error.')

    def test_tables_and_plots_keep_their_descriptions(self):
        def describe(s):
            s['godley_tables']['tables'][0]['description'] = 'Who lends'
            s['minsky_plots']['widgets'][0]['description'] = 'What to watch'
        again = mky.read(mky.build(changed(BANK, describe)))
        self.assertEqual(again['godley_tables']['tables'][0]['description'], 'Who lends')
        self.assertEqual(again['minsky_plots']['widgets'][0]['description'], 'What to watch')
        text = mky.build(BANK)
        spec = mky.read(text)
        spec['godley_tables']['tables'][0]['description'] = 'Who lends'
        self.assertEqual(mky.read(mky.edit(text, spec))['godley_tables']['tables'][0]['description'], 'Who lends')

    def test_legends(self):
        for given, written in ((None, 'boundingBox'), ('outside', 'boundingBox'), ('left', 'left'), ('right', 'right'), (False, None)):
            with self.subTest(given):
                text = mky.build(plotted(**({} if given is None else {'legend': given})))
                plot = next(i for i in mky.parse_xml(text).iterfind('items/Item') if i.findtext('type') == 'PlotWidget')
                self.assertEqual(plot.findtext('legend'), written)
                self.assertEqual(mky.read(text)['minsky_plots']['widgets'][0].get('options', {}).get('legend', 'outside'), 'outside' if given is None else given)

    def test_colours_when_the_right_side_has_more_lines(self):
        ports = {'y_left': [{'variable': 'Loans', 'color': '#111111'}], 'y_right': [{'variable': 'Y', 'color': '#222222'}, {'variable': 'r_L', 'color': '#333333'}]}
        spec = changed(BANK, lambda s: s['minsky_plots']['widgets'][0].update(ports=ports))
        text = mky.build(spec)
        plot = next(i for i in mky.parse_xml(text).iterfind('items/Item') if i.findtext('type') == 'PlotWidget')
        self.assertEqual([mky.hex_colour([float(c.findtext(k)) for k in 'rgb']) for c in plot.iterfind('palette/*/colour')][:3], ['#111111', '#222222', '#333333'])
        got = mky.read(text)['minsky_plots']['widgets'][0]['ports']
        self.assertEqual([x['color'] for side in ('y_left', 'y_right') for x in got[side]], ['#111111', '#222222', '#333333'])

    def test_messages(self):
        cases = [('canvas.start_here is true, false or a list', {'start_here': 'Go'}), ("is not one of the model's parameters", {'controls': ['Loans']}),
                 ('canvas.captions is', {'captions': 'yes'})]
        for message, canvas in cases:
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                mky.build({**BANK, 'canvas': canvas})
        with self.assertRaisesRegex(mky.MkyError, 'use outside, left, right or false'):
            mky.build(plotted(legend='top'))
        self.assertTrue(any('y1min is left out' in w for w in mky.check(plotted(y1min=0))))


class Hover(unittest.TestCase):
    """What Minsky shows when the mouse is on something."""
    LONG = 'Banks create deposits when they lend, and the deposits are gone again when the loans are repaid'

    @classmethod
    def setUpClass(cls):
        def f(s):
            s['parameters']['r_L'].update(short_description='Loan rate', description='Interest rate on loans')
            s['parameters']['tau_H'].update(short_description='Speed', description='How fast', hover='Uses snake_case, 5% & <more>')
            s['state_variables']['Loans'].update(short_description='Loans', description='Bank loans to firms')
            s['state_variables']['E_B'] = {**(s['state_variables'].get('E_B') or {}), 'short_description': 'Bank capital', 'description': 'What the bank owns less what it owes'}
            s['equations']['Y'].update(short_description='Output', description='Output of firms')
            s['godley_tables']['tables'][0]['description'] = cls.LONG
            s['minsky_plots']['widgets'][0].update(description='What to watch', hover='Watch the turn')
            s['minsky_plots']['widgets'][0]['ports'] = {'y_left': [{'variable': 'Loans'}, {'variable': 'Y', 'label': 'GDP'}]}
        cls.SPEC = changed(BANK, f)
        cls.TEXT = mky.build(cls.SPEC)

    def items(self, text):
        return [(i.findtext('type'), i.findtext('name') or '', i.findtext('tooltip') or '') for i in mky.parse_xml(text).iterfind('items/Item')]

    def lines(self, text):
        """The name of each line in the first plot's legend, found the way Minsky finds it."""
        root = mky.parse_xml(text)
        owner = {p.text: i for i in root.iterfind('items/Item') for p in i.iterfind('ports/int')}
        plot = next(i for i in root.iterfind('items/Item') if i.findtext('type') == 'PlotWidget')
        tips = {n: tip for kind, n, tip in self.items(text) if kind.startswith('Variable') and tip}
        ports = {p.text for p in plot.iterfind('ports/int')}
        return [w.findtext('tooltip') or tips.get(owner[w.findtext('from')].findtext('name')) or owner[w.findtext('from')].findtext('name')
                for w in root.iterfind('wires/Wire') if w.findtext('to') in ports]

    def test_minsky_shows_it(self):
        want = {'Loan rate: Interest rate on loans', 'Uses snake\\_case, 5% & <more>', 'Loans: Bank loans to firms', 'Output of firms', 'Watch the turn', mky.hover_text(self.LONG)}
        for version in ('3.34.2', '3.18.0'):
            with self.subTest(version):
                got = hovered_in_minsky(self.TEXT, version)
                shown = {t for _, _, x in got if x for t in x if isinstance(t, str)}
                self.assertLessEqual(want - {'Loans: Bank loans to firms'}, shown)
                self.assertTrue(all(tip in x for _, tip, x in got if x and tip))
                changed_picture = {kind.split(':')[0]: x[-1] for kind, _, x in got if x and x[-1] in (True, False)}
                self.assertEqual({k: changed_picture.get(k) for k in ('Variable', 'GodleyIcon', 'PlotWidget', 'Item')}, dict.fromkeys(('Variable', 'GodleyIcon', 'PlotWidget', 'Item'), True))
                self.assertIn('Bank capital: What the bank owns less what it owes', [tip for _, tip, x in got if x is None])      # its table hides it

    def test_integrals_show_their_stock_and_its_equation(self):
        spec = changed(GOODWIN, lambda s: next(iter(s['state_variables'].values())).update(short_description='Wage share', description='Wages as a share of output', hover=None))
        n = next(iter(spec['state_variables']))
        text = mky.build(spec)
        tips = [tip for kind, _, tip in self.items(text) if kind == 'IntOp']
        self.assertTrue(any(t.startswith('Wage share: Wages as a share of output\nd ') and ' / dt = ' in t for t in tips), tips)
        for version in ('3.34.2', '3.18.0'):
            with self.subTest(version):
                self.assertTrue(all(tip in x and x[-1] is not False for kind, tip, x in hovered_in_minsky(text, version) if kind == 'IntOp'))
        own = changed(spec, lambda s: s['state_variables'][n].update(hover='The share of labour'))
        self.assertIn(('IntOp', '', 'The share of labour'), self.items(mky.build(own)))
        self.assertIn(('IntOp', '', 'The share of labour'), self.items(mky.edit(text, own)))

    def test_every_version_opens_it(self):
        for version in VERSIONS:
            with self.subTest(version):
                new, old = in_minsky(self.TEXT, 10, version), in_minsky(mky.build(BANK), 10, version)
                self.assertEqual(new, old)

    def test_it_comes_back(self):
        back = mky.read(self.TEXT)
        for part, n in (('parameters', 'r_L'), ('parameters', 'tau_H'), ('state_variables', 'Loans'), ('state_variables', 'E_B'), ('equations', 'Y')):
            with self.subTest(n):
                keys = ('short_description', 'description', 'hover')
                self.assertEqual({k: back[part][n].get(k) for k in keys}, {k: self.SPEC[part][n].get(k) for k in keys})
        table, plot = back['godley_tables']['tables'][0], back['minsky_plots']['widgets'][0]
        self.assertEqual((table['description'], table.get('hover'), plot['description'], plot['hover']), (self.LONG, None, 'What to watch', 'Watch the turn'))
        self.assertEqual(mky.edit(self.TEXT, back), self.TEXT)
        self.assertEqual(mky.edit(self.TEXT, self.SPEC), self.TEXT)

    def test_every_mix_of_texts_comes_back(self):
        for texts in itertools.product(('', 'Rate', 'Rate: of a kind'), ('', 'Rate of interest', 'What a loan costs: in a year', 'a_b costs \\omega'), ('', 'Own text', 'First line\nsecond line')):
            given = {k: v for k, v in zip(('short_description', 'description', 'hover'), texts) if v}
            with self.subTest(given):
                def f(s):
                    for k in ('short_description', 'description', 'hover'):
                        s['parameters']['r_L'].pop(k, None)
                    s['parameters']['r_L'].update(given)
                back = mky.read(mky.build(changed(BANK, f)))['parameters']['r_L']
                self.assertEqual({k: back[k] for k in ('short_description', 'description', 'hover') if k in back}, given)

    def test_legends_keep_their_names(self):
        self.assertEqual(self.lines(self.TEXT), ['Loans', 'GDP'])
        ports = mky.read(self.TEXT)['minsky_plots']['widgets'][0]['ports']['y_left']
        self.assertEqual([p.get('label') for p in ports], [None, 'GDP'])
        renamed = changed(self.SPEC, lambda s: s['state_variables']['Loans'].update(short_description='Credit'))
        self.assertEqual(self.lines(mky.edit(self.TEXT, renamed)), ['Credit', 'GDP'])

    def test_our_pictures_name_lines_as_minsky_does(self):
        """Minsky gives every copy of a variable the hover text of one, so a line without a label has it too."""
        def f(s):
            for n in ('Loans', 'Y'):
                s['state_variables' if n == 'Loans' else 'equations'][n].update(description=None)
            s['minsky_plots']['widgets'][0]['ports'] = {'y_left': [{'variable': 'Loans', 'label': 'Loans'}, {'variable': 'Y'}]}
        text = mky.build(changed(self.SPEC, f))
        self.assertNotIn('Output', [w.findtext('tooltip') for w in mky.parse_xml(text).iterfind('wires/Wire')])
        reader = mky.Reader(text)
        reader.spec()
        self.assertEqual([name for _, name in next(iter(reader.pens.values()))[0]], ['Loans', 'Output'])
        self.assertEqual(self.lines(text), ['Loans', 'Output'])

    def test_a_marker_shows_its_name_alone(self):
        def f(s):
            s['minsky_plots']['widgets'][0]['markers'] = ['r_L']
        self.assertIn('Loan rate', [tip for _, n, tip in self.items(mky.build(changed(self.SPEC, f))) if n == 'r_L'])

    def test_an_edit_changes_it_in_place(self):
        def f(s):
            s['parameters']['r_L']['description'] = 'What firms pay'
            s['godley_tables']['tables'][0]['hover'] = 'The bank'
            s['minsky_plots']['widgets'][0].pop('hover')
            s['state_variables']['E_B']['short_description'] = 'Net worth'
        text = mky.edit(self.TEXT, changed(self.SPEC, f))
        tips = {tip for _, _, tip in self.items(text)}
        self.assertLessEqual({'Loan rate: What firms pay', 'The bank', 'What to watch', 'Net worth: What the bank owns less what it owes'}, tips)
        self.assertFalse({'Loan rate: Interest rate on loans', 'Watch the turn'} & tips)
        places = lambda s: [(i.findtext('id'), i.findtext('x'), i.findtext('y')) for i in mky.parse_xml(s).iterfind('items/Item')]
        self.assertEqual(places(text), places(self.TEXT))

    def test_notes_say_what_they_are(self):
        """In words a reader understands, and files that still have the older names are read and edited as before."""
        for spec in (BANK, GOODWIN, Scenarios.DEMO):
            with self.subTest(spec['name']):
                text = mky.build(spec)
                root = mky.parse_xml(text)
                notes = mky.notes_of(root)
                self.assertFalse([i.findtext('tooltip') for i in notes if mky.in_words(i.findtext('tooltip')) != i.findtext('tooltip')])
                for i in notes:
                    mky.replace(i, 'tooltip', what(i))
                older = mky.write_xml(root)
                self.assertNotEqual(older, text)
                self.assertEqual(mky.read(older), mky.read(text))
                self.assertEqual(mky.edit(older, mky.read(older)), older)

    def test_lines_are_short_and_join_again(self):
        for text in (self.LONG, 'one', '', 'x' * 100 + ' y', 'a_b ' * 40 + 'end', 'first line\nsecond ' + self.LONG):
            with self.subTest(text[:20]):
                self.assertEqual(mky.plain_text(mky.hover_text(text)), text)
                self.assertTrue(all(len(x) <= mky.HOVER + 1 or ' ' not in x.strip() for x in mky.folded(text).split('\n')))


class Drawing(unittest.TestCase):
    def same_as_minsky(self, text, values=True):
        size, items = drawn_in_minsky(text)
        root = mky.parse_xml(text)
        ours = mky.Picture(root, mky.Shown(text, text) if values else None)
        theirs = {(kind, round(x, 1), round(y, 1)): ports for kind, x, y, ports in items}
        pairs, closed = [], {e.text for e in root.iterfind('groups/Group/items/int')}                     # Minsky lists what is in a box with the box
        for i in root.iterfind('items/Item'):
            mine = [p.text for p in i.find('ports')]
            if i.findtext('id') not in closed and ours.ports.keys() & {*mine} and i.findtext('type') != 'Variable:integral':       # an integral shares ports with its variable
                at = theirs[i.findtext('type'), round(float(i.findtext('x')), 1), round(float(i.findtext('y')), 1)]
                pairs += [(ours.ports[p], q) for p, q in zip(mine, at)]
        self.assertGreater(len(pairs), (len(ours.ports) - sum(len(i.find('ports')) for i in root.iterfind('items/Item') if i.findtext('id') in closed)) / 2)
        self.assertLess(max(math.dist(a, b) for a, b in pairs), .02)
        left, top, right, bottom = ours.cv.whole()
        self.assertLessEqual(max(abs(right - left - size[0]), abs(bottom - top - size[1])), 3)        # the outermost letters differ slightly

    def test_models_are_laid_out_as_in_minsky(self):
        demo = kept('rate_hike')
        texts = [mky.build(s, FILES) for m in [*MODELS.values(), demo, Scenarios.DEMO] for s in (m, with_loops(m))]
        with ThreadPoolExecutor(6) as pool:
            for k, failed in enumerate(pool.map(lambda t: self.trial(t), texts)):
                with self.subTest(k):
                    self.assertIsNone(failed)

    def trial(self, text):
        try:
            self.same_as_minsky(text)
        except (AssertionError, mky.MkyError) as e:
            return str(e)

    def test_every_icon_name_and_turn(self):
        self.same_as_minsky(sheet(), values=False)

    def test_files(self):
        text = mky.build(BANK)
        png = mky.render(BANK, scale=.5)
        size = struct.unpack('>II', png[16:24])
        self.assertEqual(png[:8], b'\x89PNG\r\n\x1a\n')
        self.assertEqual(png, mky.render(text, scale=.5))
        svg = ET.fromstring(mky.render(text, 'svg', scale=.5))
        self.assertLessEqual(max(abs(float(svg.get(k)) - v) for k, v in zip(('width', 'height'), size)), 1)
        self.assertEqual(struct.unpack('>II', mky.render(text, area=(0, 0, 200, 100), scale=2)[16:24]), (400, 200))
        self.assertNotEqual(png, mky.render(text, scale=.5, values=False))

    def test_after_a_run_the_size_is_minskys(self):
        for spec, until in ((GOODWIN, 100), (SIM, 60)):
            with self.subTest(spec['name']):
                text = mky.build(spec)
                size, _ = drawn_in_minsky(text, until)
                shown = mky.Shown(spec, text, result=mky.run(spec, until=until))
                left, top, right, bottom = mky.Picture(mky.parse_xml(text), shown, shown.lines).cv.whole()
                self.assertLessEqual(max(abs(right - left - size[0]), abs(bottom - top - size[1])), 3)

    def test_plots_fill_in_after_a_run(self):
        result = mky.run(BANK, {'r_L': .04}, until=20)
        text = mky.build(BANK)
        shown = mky.Shown(BANK, text, result=result)
        self.assertAlmostEqual(shown('r_L'), .04)
        self.assertEqual(shown('Loans'), result['Loans'][-1])
        plot = next(iter(shown.reader.pens))
        self.assertEqual([(side, name) for side, _, _, name in shown.lines(plot)], [(0, 'Loans'), (0, 'Output'), (1, 'Interest rate')][:len(shown.lines(plot))])
        self.assertEqual(shown.lines(plot)[0][2], result['Loans'])
        self.assertEqual(mky.render(BANK, 'svg', result=result), mky.render(text, 'svg', result=mky.run(mky.read(text), {'r_L': .04}, until=20)))
        self.assertNotEqual(mky.render(BANK, 'svg', result=result), mky.render(BANK, 'svg'))

    def test_axes_after_a_run(self):
        for ends, want in (((0, 10), (-1, 11)), ((5, 5), (0, 10)), ((-5, -5), (-10, 0)), ((0, 0), (-1, 1))):
            self.assertEqual(mky.around(*ends, False), want)
        self.assertEqual(mky.around(0, 10, True), (-1, 13))
        self.assertEqual([x for _, x in mky.axis(0, 1)[0]][:3], ['0', '0.1', '0.2'])
        self.assertEqual(mky.axis(0, 1, True)[0][1][1], '10%')
        self.assertEqual(mky.axis(0, 9000)[1], mky.plain('×1000'))
        self.assertEqual(mky.axis(0, 9000)[0][2][1], '2')
        for is_x in (True, False):                      # at rest but for rounding, and a small move far from 0: Minsky starts the axis lower
            for ends in ((1.1 - 1e-15, 1.1 + 2e-15), (99999.6, 100000.4)):
                self.assertLess(len(mky.axis(*mky.around(*ends, is_x))[0]), 102)
        self.assertEqual(mky.around(1.1 - 1e-15, 1.1 + 2e-15, True)[0], 1)
        for is_x in (True, False):                      # at rest but for rounding, and a small move far from 0: Minsky starts the axis lower
            for ends in ((1.1 - 1e-15, 1.1 + 2e-15), (99999.6, 100000.4)):
                self.assertLess(len(mky.axis(*mky.around(*ends, is_x))[0]), 102)
        self.assertEqual(mky.around(1.1 - 1e-15, 1.1 + 2e-15, True)[0], 1)

    def test_a_tables_hidden_variables_are_not_drawn(self):
        root = mky.parse_xml(mky.build(BANK))
        before = len(mky.Picture(root, None).cv.shapes)
        table = next(i for i in root.iterfind('items/Item') if i.findtext('type') == 'GodleyIcon')
        extra = copy.deepcopy(next(i for i in root.iterfind('items/Item') if i.findtext('type') == 'Variable:flow'))
        for k, p in enumerate(extra.find('ports')):
            p.text = str(900000 + k)
            mky.put(table.find('ports'), 'int', p.text)
        root.find('items').append(extra)
        self.assertEqual(len(mky.Picture(root, None).cv.shapes), before)

    def test_messages(self):
        text = mky.build(BANK)
        cases = [('png or svg', text, {'kind': 'pdf'}), ('scale must be', text, {'scale': 0}), ('area is left', text, {'area': (0, 0, 0, 5)}),
                 ('use a smaller scale', text, {'scale': 50}), ('turn on editor mode', text.replace('<editorMode>true', '<editorMode>false'), {}),
                 ('three deep', text.replace('>Firms<', '>a_{b_{c_d}}<'), {}), ('older Minsky', text.replace('<schemaVersion>3', '<schemaVersion>2'), {}),
                 ('its width in Minsky is not known', text.replace('>Firms<', '>\u4e2d<'), {})]
        for message, source, how in cases:
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                mky.render(source, **how)
        result = mky.run(BANK, until=5)
        cases = [('does not come from a run of this model', GOODWIN, result), ('does not cover a bar plot after a run', plotted(plotType='bar'), result),
                 ('does not cover y1min', text.replace('<legend>', '<y1min>0</y1min><legend>', 1), result)]
        for message, source, ran in cases:
            with self.subTest(message), self.assertRaisesRegex(mky.MkyError, message):
                mky.render(source, result=ran)

    def test_from_a_terminal(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / 'model.yml').write_text(yaml.safe_dump(BANK), encoding='utf-8')
            run = lambda *a, **k: subprocess.run([sys.executable, str(HERE / 'mky.py'), *a], cwd=d, capture_output=True, text=True, **k)
            self.assertEqual(run('render', 'model.yml', '--scale', '0.5').returncode, 0)
            self.assertEqual(run('render', 'model.yml', '-o', 'part.svg', '--area', '0', '0', '300', '200', '--no-values').returncode, 0)
            self.assertEqual(run('render', 'model.yml', '-o', 'ran.png', '--scale', '0.5', '--run', '--set', 'r_L=0.04', '--until', '20').returncode, 0)
            self.assertIn('wrote menu2.png', run(input=choice('render') + '\nmodel.yml\n0.5\n\n\ny\nr_L=0.04\n20\nmenu2.png\nq\n').stdout)
            self.assertEqual((Path(d) / 'menu2.png').read_bytes(), (Path(d) / 'ran.png').read_bytes())
            self.assertIn('add --run', run('render', 'model.yml', '--until', '20').stderr)
            self.assertIn('wrote menu.png', run(input=choice('render') + '\nmodel.yml\n0.5\n\n\n\nmenu.png\nq\n').stdout)
            self.assertEqual((Path(d) / 'menu.png').read_bytes(), (Path(d) / 'model.png').read_bytes())


if __name__ == '__main__':
    unittest.main()
