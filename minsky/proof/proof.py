#!/usr/bin/env python3
"""
Does unmodified Minsky support empirical and discrete-time SFC models? Runs the evidence.

    uv run --with numpy,scipy,statsmodels,pandas,pyyaml python proof.py            menu
    uv run --with ... python proof.py all                                          every check
    uv run --with ... python proof.py sim | us | tracking | forecast | continuous | panel | countries | limits | moving | build

Each model.yml is compiled to a .mky by ../mky/mky.py, saved by Minsky, reopened, and run in
Minsky's own engine. The answers are compared with a referee below, written straight from the
equations with numpy, statsmodels and scipy. The referee shares no code with the compiler.
"""
import argparse
import json
import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm
import yaml
from scipy.integrate import solve_ivp
from scipy.optimize import brentq

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'mky'))
import mky  # noqa: E402

MINSKY = HERE.parent / 'test-engine'                                        # unmodified release 3.34.2
PYTHON = '/opt/homebrew/bin/python3'                                        # the Python that build links to
FILES = {p.name: p.read_text() for p in (HERE / 'data').glob('*.csv')}
MODELS = ('sim', 'us_discrete', 'us_continuous', 'euro_panel', 'two_country')

RUN = r'''
import json, sys
sys.path.insert(0, sys.argv[1])
from pyminsky import minsky as m
job = json.loads(sys.argv[2])
def opened(path):
    m.load(path)
    for n, v in job["set"].items():
        m.variableValues[":" + n].init(str(v))
        for i in range(len(m.model.items)):
            item = m.model.items[i]
            if item.classType() == "Variable:parameter" and item.name() == n:
                item.init(str(v))
    m.running(True); m.reset()
opened(job["path"])
m.save(job["path"] + ".saved"); opened(job["path"] + ".saved")
names = [k for k in m.variableValues.keys() if k.startswith(":")]
def now():
    return {k[1:]: m.variableValues[k].value() for k in names}
rows = [[m.t(), now()]]
while len(rows) <= job["steps"] and m.t() < job["until"]:
    m.step(); rows.append([m.t(), now()])
if job["picture"]:
    m.canvas.recentre() if hasattr(m.canvas, "recentre") else None
    m.renderCanvasToPNG(job["picture"])
print("RESULT" + json.dumps({"version": m.minskyVersion(), "rows": rows}))
'''


def spec(name):
    return yaml.safe_load((HERE / 'models' / f'{name}.yml').read_text())


def compiled(name):
    path = HERE / 'out' / f'{name}.mky'
    path.parent.mkdir(exist_ok=True)
    path.write_text(mky.build(spec(name), FILES))
    return path


def minsky(name, steps=10 ** 9, until=1e300, picture=None, **settings):
    """Compile, save in Minsky, reopen and run. Returns a table: one row per step, plain names as columns."""
    return execute(compiled(name).read_text(), mky.Model(spec(name), FILES), steps, until, picture, settings)


def execute(text, model, steps, until=1e300, picture=None, settings=None):
    label = {n.replace('_', '', 1): n for n in model.info}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / 'model.mky'
        work.write_text(text)
        job = {'path': str(work), 'steps': steps, 'until': until, 'picture': picture,
               'set': {mky.display(k): v for k, v in (settings or {}).items()}}
        p = subprocess.run([PYTHON, '-c', RUN, str(MINSKY), json.dumps(job)], capture_output=True, text=True, timeout=900)
    line = next((x for x in p.stdout.splitlines() if x.startswith('RESULT')), None)
    if line is None:
        raise RuntimeError(p.stderr.strip()[-800:] or f'Minsky stopped with code {p.returncode}')
    got = json.loads(line[6:])
    table = pd.DataFrame([{'t': t, **{label.get(re.sub('<[^>]*>', '', k), k): v for k, v in row.items()}} for t, row in got['rows']])
    table.attrs['version'] = got['version']
    return table


# ── Checks ──────────────────────────────────────────────────────────────────

LOG = []


def check(what, error, limit):
    ok = bool(error <= limit)
    LOG.append((what, ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {what:<66} largest error {error:.1e}", flush=True)


def worst(got, want):
    """Largest error, relative to the size of the right answer."""
    got, want = np.asarray(got, float), np.asarray(want, float)
    if got.shape != want.shape or not np.isfinite(got).all():
        return math.inf
    return float(np.max(np.abs(got - want) / np.maximum(np.abs(want), 1e-6 * max(1.0, float(np.max(np.abs(want)))))))


def balance(table, rows):
    return max(float(np.max(np.abs(sum(k * table[n] for n, k in row.items())) / max(1.0, float(np.max(np.abs(table[next(iter(row))])))))) for row in rows)


def data(name):
    return pd.read_csv(HERE / 'data' / name, index_col='period')


# ── 1. Discrete time ────────────────────────────────────────────────────────

def sim():
    print('\n1. Discrete time: Godley and Lavoie, model SIM')
    got = minsky('sim', steps=100)
    print(f"     Minsky {got.attrs['version']}, one step per period, C depends on Y and Y on C")
    H, want = 0.0, []
    for t in range(1, 102):
        G = 20.0 if t >= 2 else 0.0
        Y = (G + 0.4 * H) / (1 - 0.6 * 0.8)
        want.append((G, Y, 0.2 * Y, 0.6 * 0.8 * Y + 0.4 * H, H))
        H += G - 0.2 * Y
    want = np.array(want)
    check('G, Y, T, C and opening H in all 101 periods', max(worst(got[n], want[:, i]) for i, n in enumerate(('G', 'Y', 'T', 'C', 'H_h'))), 1e-12)
    book = {'Y': 38.5, 'T': 7.7, 'C': 18.5}                                 # their Table 3.4, period 2, one decimal
    check('period 2 equals the published table, to its one decimal', max(abs(round(got[n][1], 1) - v) for n, v in book.items()), 1e-9)
    check('steady state is Y = 100, C = 80, H = 80', max(abs(got[n].iloc[-1] - v) for n, v in {'Y': 100, 'C': 80, 'H_h': 80}.items()), 1e-2)


# ── 2 and 3. The United States, quarterly ───────────────────────────────────

def us_estimates():
    """The four equations by ordinary least squares in statsmodels."""
    d = data('us_quarterly.csv')
    d['GDP'] = d.C + d.I + d.G + d.X - d.M
    d['YD'] = d.GDP + d.F - d['T']
    d['tr'] = d['T'] / d.GDP
    dl, L = lambda x: np.log(x).diff(), lambda x: x.shift(1)                # noqa: E731
    eqs = {'cons': (dl(d.C), {'b_1': dl(d.YD), 'b_2': np.log(L(d.YD) / L(d.C)), 'b_3': np.log(L(d.V) / L(d.C))}, 'b_0'),
           'inv': (dl(d.I), {'i_1': dl(d.GDP), 'i_2': np.log(L(d.GDP) / L(d.I))}, 'i_0'),
           'imp': (dl(d.M), {'m_1': dl(d.GDP), 'm_2': np.log(L(d.GDP) / L(d.M))}, 'm_0'),
           'tax': (d.tr, {'t_1': L(d.tr), 't_2': dl(d.GDP)}, 't_0')}
    fits, res = {}, {}
    for e, (y, x, c) in eqs.items():
        X = pd.DataFrame(x).assign(**{c: 1.0})
        fits[e] = sm.OLS(y['1990Q3':'2019Q4'], X['1990Q3':'2019Q4']).fit()
        res[e] = y - X @ fits[e].params
    return d, fits, res


def us_paths(d, fits, res, residuals):
    """Period by period, finding the GDP that satisfies every equation with a bracketing root finder."""
    p = {k: v for f in fits.values() for k, v in f.params.items()}
    past, out = d.loc['1990Q2'], []
    B, W = past.B, past.N
    prev = {k: past[k] for k in ('C', 'I', 'M', 'GDP', 'YD', 'tr')}
    for q in d.index[d.index.get_loc('1990Q3'):]:
        x, u = d.loc[q], {e: residuals * r[q] for e, r in res.items()}

        def rest(Y):
            g = math.log(Y / prev['GDP'])
            tr = p['t_0'] + p['t_1'] * prev['tr'] + p['t_2'] * g + u['tax']
            YD = Y + x.F - tr * Y
            C = prev['C'] * math.exp(p['b_0'] + p['b_1'] * math.log(YD / prev['YD']) + p['b_2'] * math.log(prev['YD'] / prev['C'])
                                     + p['b_3'] * math.log((B + W) / prev['C']) + u['cons'])
            inv = prev['I'] * math.exp(p['i_0'] + p['i_1'] * g + p['i_2'] * math.log(prev['GDP'] / prev['I']) + u['inv'])
            M = prev['M'] * math.exp(p['m_0'] + p['m_1'] * g + p['m_2'] * math.log(prev['GDP'] / prev['M']) + u['imp'])
            return {'GDP': Y, 'C': C, 'I': inv, 'M': M, 'T': tr * Y, 'YD': YD, 'tr': tr}

        def gap(Y):
            r = rest(Y)
            return Y - (r['C'] + r['I'] + x.G + x.X - r['M'])
        Y = brentq(gap, prev['GDP'] * 0.8, prev['GDP'] * 1.2, xtol=1e-11, rtol=1e-15)
        now = rest(Y)
        out.append({'period': q, **now, 'B': B, 'N': W, 'V': B + W})
        B, W, prev = B + x.G - now['T'], W + x.X - now['M'] + x.F, now
    return pd.DataFrame(out).set_index('period')


US_ROWS = ({'V': 1, 'B': -1, 'N': -1}, {'B': 1, 'E_g': 1}, {'N': 1, 'E_r': 1})


def us(picture=None):
    print('\n2. Estimation and discrete simulation on US national accounts')
    d, fits, res = us_estimates()
    want = us_paths(d, fits, res, 0)
    got = minsky('us_discrete', steps=len(want) - 1, picture=picture)
    first = got.iloc[0]
    print(f'     {len(d)} quarters of data, 4 estimated equations, {len(want)} quarters simulated')
    print('     coefficient     Minsky   statsmodels   std. error    t')
    for f in fits.values():
        for b in sorted(f.params.index):
            print(f"       {b}       {first[b]:10.6f}   {f.params[b]:10.6f}   {first[b + '_se']:10.6f} {first[b + '_t']:6.2f}")
    names = [(b, f) for f in fits.values() for b in f.params.index]
    check(f'{len(names)} coefficients', worst([first[b] for b, _ in names], [f.params[b] for b, f in names]), 1e-7)
    check(f'{len(names)} standard errors', worst([first[b + '_se'] for b, _ in names], [f.bse[b] for b, f in names]), 1e-7)
    check('R-squared of each equation', worst([first[e + '_R2'] for e in fits], [f.rsquared for f in fits.values()]), 1e-7)
    check('Durbin-Watson of each equation', worst([first[e + '_DW'] for e in fits], [sm.stats.durbin_watson(f.resid) for f in fits.values()]), 1e-7)
    for n in ('GDP', 'C', 'I', 'M', 'T', 'B', 'N'):
        check(f'{n} in all {len(want)} quarters', worst(got[n], want[n]), 1e-9)
    check('every balance sheet balances in every quarter', balance(got, US_ROWS), 1e-12)
    check('GDP satisfies its own equation in every quarter', float(np.max(np.abs(got.GDP_gap / got.GDP))), 1e-9)
    inside = want.index <= '2019Q4'
    actual = d.GDP[want.index].to_numpy()
    miss = np.abs(got.GDP.to_numpy() / actual - 1)
    print(f'     for information, average miss of simulated GDP against the data: {miss[inside].mean():.1%} to 2019, {miss[~inside].mean():.1%} after')
    return got, d


def tracking():
    print('\n3. Tracking: with the estimated residuals added back, the model must reproduce history')
    d, *_ = us_estimates()
    n = len(d.index[d.index.get_loc('1990Q3'):])
    got, real = minsky('us_discrete', steps=n - 1, use_residuals=1), d.iloc[-n:]
    for v in ('GDP', 'C', 'I', 'M', 'T'):
        check(f'{v} equals the published data, 1990Q3 to {d.index[-1]}', worst(got[v], real[v]), 1e-9)
    opening = d.shift(1).iloc[-n:]
    for v, name in (('B', 'government net debt'), ('N', 'net foreign claims')):
        check(f'opening {name} equals the data', float(np.max(np.abs(got[v].to_numpy() - opening[v].to_numpy())) / np.max(np.abs(opening[v]))), 1e-9)


# ── 4. Beyond the data ──────────────────────────────────────────────────────

def forecast():
    print('\n4. Forecast: the last 12 quarters are blanked, except what the model takes as given')
    d, *_ = us_estimates()
    n, model, table = len(d.index[d.index.get_loc('1990Q3'):]), spec('us_discrete'), data('us_quarterly.csv')
    table.loc[table.index[-12:], ['C', 'I', 'M', 'T', 'B', 'N', 'V']] = float('nan')
    files = {'us_quarterly.csv': table.to_csv()}
    got = execute(mky.build(model, files), mky.Model(model, files), n - 1, settings={'use_residuals': 1})
    real = d.iloc[-n:]
    _, fits, _ = us_estimates()
    want = us_paths(d, fits, {e: r.where(r.index < table.index[-12], 0) for e, r in us_estimates()[2].items()}, 1)
    check('GDP equals the published data while they last', worst(got.GDP[:-12], real.GDP[:-12]), 1e-9)
    check('then GDP, C, I, M and T follow the equations alone', max(worst(got[v], want[v]) for v in ('GDP', 'C', 'I', 'M', 'T')), 1e-9)
    check('every balance sheet balances throughout', balance(got, US_ROWS), 1e-12)


# ── 5. Continuous time ──────────────────────────────────────────────────────

def continuous():
    print('\n5. Continuous time, same data and accounts')
    d = data('us_quarterly.csv')
    d['GDP'] = d.C + d.I + d.G + d.X - d.M
    d['YD'] = d.GDP + d.F - d['T']
    s = d['1990Q1':'2019Q4']
    a = sm.OLS(np.log(s.C), sm.add_constant(np.column_stack([np.log(s.YD), np.log(s.V)]))).fit().params.to_numpy()
    b = sm.OLS(s['T'], sm.add_constant(s.GDP)).fit().params.to_numpy()
    grid = 1989.75 + np.arange(len(d)) / 4
    at = lambda n, t: np.interp(t, grid, d[n])                              # noqa: E731

    def flows(t, y):
        Y = y[0] / 4 + at('I', t) + at('G', t) + at('X', t) - at('M', t)
        T = b[0] + b[1] * Y
        return Y, T, Y + at('F', t) - T

    def slope(t, y):
        Y, T, YD = flows(t, y)
        target = 4 * math.exp(a[0] + a[1] * math.log(YD) + a[2] * math.log(y[1] + y[2]))
        return [2 * (target - y[0]), 4 * (at('G', t) - T), 4 * (at('X', t) - at('M', t) + at('F', t))]
    got = minsky('us_continuous', until=2020)
    y, t, out = [3700, d.B['1989Q4'], d.N['1989Q4']], 1990.0, []
    stops = got.t.to_numpy()
    for stop in stops:                                                      # restart at every data point, where the slope jumps
        while t < stop - 1e-13:
            nxt = min(stop, math.floor(t * 4 + 1 + 1e-9) / 4)
            y, t = solve_ivp(slope, (t, nxt), y, method='DOP853', rtol=1e-12, atol=1e-9).y[:, -1], nxt
        out.append([*y, flows(stop, y)[0]])
    out = np.array(out)
    print(f'     {len(stops)} solver steps from 1990 to {stops[-1]:.2f}')
    check('5 coefficients', worst(got.iloc[0][['c_0', 'c_1', 'c_2', 't_0', 't_1']], [*a, *b]), 1e-7)
    for i, n in enumerate(('Cons', 'B', 'N', 'GDP')):
        check(f'{n} at every step', float(np.max(np.abs(got[n] - out[:, i])) / np.max(np.abs(out[:, i]))), 1e-6)
    check('every balance sheet balances at every step', balance(got, US_ROWS), 1e-10)


# ── 6. Several countries ────────────────────────────────────────────────────

def panel():
    print('\n6. Four euro economies from one set of equations')
    d = data('euro_quarterly.csv')
    first = d.index.get_loc('1995Q3')
    n = len(d) - first
    got, worst_b, worst_x = minsky('euro_panel', steps=n - 1), 0, 0
    for c in ('DEU', 'FRA', 'ITA', 'ESP'):
        Y, C, X, M = (d[f'{k}_{c}'] for k in 'YCXM')
        A, g = Y - C - X + M, np.log(Y).diff()
        s = slice('1995Q3', '2019Q4')
        f = sm.OLS(np.log(C).diff()[s], sm.add_constant(np.column_stack([g[s], np.log(Y / C).shift(1)[s]]))).fit().params.to_numpy()
        h = sm.OLS(np.log(M).diff()[s], sm.add_constant(g[s])).fit().params.to_numpy()
        worst_b = max(worst_b, worst([got[f'{k}_{c}'][0] for k in 'abgpq'], [*f, *h]))
        y, cc, m, nfa, out = Y.iloc[first - 1], C.iloc[first - 1], M.iloc[first - 1], 0.0, []
        for i in range(first, len(d)):
            def parts(v):
                r = math.log(v / y)
                return cc * math.exp(f[0] + f[1] * r + f[2] * math.log(y / cc)), m * math.exp(h[0] + h[1] * r)
            v = brentq(lambda v: v - (parts(v)[0] + A.iloc[i] + X.iloc[i] - parts(v)[1]), 0.6 * y, 1.6 * y, xtol=1e-12, rtol=1e-15)
            opening = nfa
            cc, m = parts(v)
            y = v
            nfa += X.iloc[i] - m
            out.append((y, cc, m, opening))
        for k, col in zip(('Y', 'C', 'M', 'NFA'), np.array(out).T):
            worst_x = max(worst_x, float(np.max(np.abs(got[f'{k}_{c}'] - col)) / np.max(np.abs(col))))
    check('20 coefficients', worst_b, 1e-7)
    check(f'Y, C, M and foreign claims of each country in all {n} quarters', worst_x, 1e-6)
    check('every balance sheet balances', balance(got, [{f'NFA_{c}': 1, f'W_{c}': -1} for c in ('DEU', 'FRA', 'ITA', 'ESP')]), 1e-12)


# ── 7. Two unknowns at once ──────────────────────────────────────────────────

def countries():
    print('\n7. Two countries whose incomes depend on each other')
    got, H = minsky('two_country', steps=60, G_0_S=25), np.array([60.0, 60.0])
    mu, G, want = np.array([0.18, 0.25]), np.array([20.0, 25.0]), []
    A = np.array([[1 - 0.7 * 0.8 + mu[0], -mu[1]], [-mu[0], 1 - 0.7 * 0.8 + mu[1]]])
    for _ in range(61):
        Y = np.linalg.solve(A, G + 0.3 * H)
        want.append((*Y, *H))
        H = H + G - 0.2 * Y + mu[::-1] * Y[::-1] - mu * Y
    want = np.array(want)
    check('output and money of both, 61 periods', max(worst(got[n], want[:, i]) for i, n in enumerate(('Y_N', 'Y_S', 'H_N', 'H_S'))), 1e-12)


# ── 8. What it cannot do ────────────────────────────────────────────────────

def only_mark_series(model):
    model.whole, model.from_series = {n for n, p in model.params.items() if 'series' in p}, set()


GUARDS = {'_exact_openings': lambda model: None, '_series': only_mark_series}


def limits():
    print('\n8. Limits of unmodified Minsky. Each is shown by a small model')
    clock = {'name': 'x', 'type': 'stepped', 'simulation': {'t0': 0, 'step_max': 1},
             'state_variables': {'k': {'initial': 0}}, 'derivatives': [{'state_for': 'k', 'formula': '1'}]}
    stored = {'parameters': {'D_obs': {'series': {'2000': 10, '2001': 20, '2002': 30, '2003': 40}}}}

    def table(flow, opening=0):
        return {'godley_tables': {'tables': [{'name': 'Bank', 'asset_columns': [{'name': 'A'}], 'equity_column': {'name': 'E'},
                                              'flows': [{'label': 'flow', 'entries': {'A': flow, 'E': flow}}]}]},
                'state_variables': {'k': {'initial': 0}, 'A': {'initial': opening}, 'E': {'initial': opening}}}

    def attempt(what, change, wanted, steps=3, unguarded=None):
        """unguarded names a step of the compiler to leave out, so that Minsky gets what the compiler would have prevented."""
        said, guard = '', unguarded and getattr(mky.Model, unguarded)
        try:
            if guard:
                setattr(mky.Model, unguarded, GUARDS[unguarded])
            model = {**clock, **change}
            got = execute(mky.build(model), mky.Model(model), steps)
        except RuntimeError as e:
            got, said = None, str(e).splitlines()[-1]
        finally:
            if guard:
                setattr(mky.Model, unguarded, guard)
        ok, seen = wanted(got, said)
        LOG.append((what, bool(ok)))
        print(f"  {'SHOWN    ' if ok else 'NOT SHOWN'}  {what}\n                {seen}", flush=True)
    show = lambda x: [float(f'{v:.6g}') for v in x]                         # noqa: E731
    attempt('a formula using t is displayed one step late; a clock kept as a stock is right', {'equations': {'by_t': 't', 'by_clock': 'k'}},
            lambda g, _: (show(g.by_t) != show(g.t) and show(g.by_clock) == show(g.t), f'time {show(g.t)}, from t {show(g.by_t)}, from clock {show(g.by_clock)}'))
    attempt('an opening balance typed into a table keeps six digits', table('k', 2400.92375),
            lambda g, _: (g.A[0] != 2400.92375, f'wrote 2400.92375, Minsky opened at {float(g.A[0])}'), unguarded='_exact_openings')
    attempt('the compiler names it as a parameter instead, which is exact', table('k', 2400.92375),
            lambda g, _: (g.A[0] == 2400.92375, f'Minsky opened at {float(g.A[0])}'))
    attempt('a flow that depends on a computed tensor is displayed one step late', {**stored, **table('x'), 'equations': {'twice': 'D_obs * k', 'x': 'gather(twice, k)'}},
            lambda g, _: (show(g.x) != [0, 20, 60, 120] and show(g.A) == [0, 0, 20, 80], f'flow should be [0, 20, 60, 120], shown {show(g.x)}; balance is right, {show(g.A)}'))
    attempt('the same written from stored data and stocks only is right', {**stored, **table('x'), 'equations': {'x': 'gather(D_obs * k, k)'}},
            lambda g, _: (show(g.x) == [0, 20, 60, 120] and show(g.A) == [0, 0, 20, 80], f'flow shown {show(g.x)}'))
    attempt('a whole vector cannot be a flow in a table', {**stored, **table('x'), 'equations': {'x': 'D_obs * 2'}},
            lambda g, said: (g is None, f'Minsky says: {said}' if said else f'Minsky gives {show(g.A)}'), unguarded='_series')
    attempt('past the last data point a series is missing, with no message', {**stored, 'equations': {'x': 'gather(D_obs, k)'}},
            lambda g, _: (not math.isfinite(g.x.iloc[-1]), f'series of 4 read for 6 periods: {show(g.x)}'), steps=5)


# ── Coefficients that move ───────────────────────────────────────────────────

def moving_spec(**keys):
    """The US model from 2000Q3 on, with a consumption equation estimated again every quarter."""
    m = spec('us_discrete')
    m['sample']['start'] = '2000Q3'
    del m['estimates']['cons']['to']
    m['estimates']['cons'].update(keys)
    return m


def moving():
    print('\n9. A consumption equation estimated again every quarter, on the data up to the quarter before')
    d, *_ = us_estimates()
    dl, names = lambda x: np.log(x).diff(), ['b_0', 'b_1', 'b_2', 'b_3']     # noqa: E731
    X = pd.DataFrame({'b_0': 1.0, 'b_1': dl(d.YD), 'b_2': np.log(d.YD / d.C).shift(1), 'b_3': np.log(d.V / d.C).shift(1)})['1990Q3':]
    y, first = dl(d.C)['1990Q3':], X.index.get_loc('2000Q3')
    for keys in ({'forget': 1}, {'forget': 0.98}, {'forget': 0.95}, {'window': 40}):
        model, b, se = moving_spec(**keys), [], []
        for k in range(first, len(X)):
            i = k - keys.get('window', k)
            w = keys.get('forget', 1) ** np.arange(k - i - 1, -1, -1.0)
            f = sm.WLS(y.iloc[i:k], X.iloc[i:k], weights=w).fit()
            b.append(f.params)
            se.append(f.bse * math.sqrt(f.df_resid / (w.sum() - 4)))        # weights count as observations
        got, here = execute(mky.build(model, FILES), mky.Model(model, FILES), len(b) - 1), mky.run(model, files=FILES)
        what = ' '.join(f'{k} {v}' for k, v in keys.items())
        check(f'{what}: 4 coefficients in {len(b)} quarters', worst(got[names], b), 1e-7)
        check(f'{what}: their standard errors', worst(got[[n + '_se' for n in names]], se), 1e-7)
        check(f'{what}: mky.run gives what Minsky gives', max(worst(got[n], here[n]) for n in (*names, 'C', 'GDP', 'B', 'V')), 1e-7)
        real = execute(mky.build(model, FILES), mky.Model(model, FILES), len(b) - 1, settings={'use_residuals': 1})
        check(f'{what}: with residuals, C is the data', worst(real.C, d.C['2000Q3':]), 1e-9)
    model = moving_spec(forget=0.98, to='2019Q4', after='model')
    got = execute(mky.build(model, FILES), mky.Model(model, FILES), len(b) - 1)
    late = got[got.t > 2020.1]
    check('estimated on its own output, no coefficient moves', max(float(np.ptp(late[n])) for n in names), 1e-12)
    print(f"     while the standard error of b_1 falls from {late.b_1_se.iloc[0]:.4f} to {late.b_1_se.iloc[-1]:.4f}")


def picture():
    out = HERE / 'out' / 'us_discrete.png'
    us(str(out))
    print(f'  saved {out}')


JOBS = {'sim': ('Discrete time: textbook model', sim), 'us': ('US model: estimates and simulation', us),
        'tracking': ('US model reproduces history', tracking), 'forecast': ('US model carries on past its data', forecast),
        'continuous': ('Continuous time', continuous),
        'panel': ('Four countries', panel), 'countries': ('Two countries solved together', countries), 'limits': ('Known limits', limits),
        'moving': ('Prototype: coefficients that move', moving),
        'build': ('Only compile the .mky files', lambda: [print('  ' + str(compiled(n))) for n in MODELS]),
        'picture': ('Save a picture of the US model canvas', picture)}
CHECKS = ('sim', 'us', 'tracking', 'forecast', 'continuous', 'panel', 'countries', 'limits')


def run(names):
    LOG.clear()
    for n in names:
        JOBS[n][1]()
    if LOG:
        bad = [w for w, ok in LOG if not ok]
        print(f"\n{len(LOG) - len(bad)} of {len(LOG)} checks passed" + ''.join(f'\n  failed: {w}' for w in bad))
    return not any(not ok for _, ok in LOG)


def menu():
    keys = ['all', *JOBS]
    while True:
        print('\nEmpirical SFC in unmodified Minsky')
        for i, k in enumerate(keys, 1):
            print(f"  {i}. {'Run every check' if k == 'all' else JOBS[k][0]}")
        pick = input('  q. Quit\n> ').strip().lower()
        if pick in ('q', ''):
            return
        if pick.isdigit() and 1 <= int(pick) <= len(keys):
            k = keys[int(pick) - 1]
            run(CHECKS if k == 'all' else [k])


if __name__ == '__main__':
    if len(sys.argv) == 1:
        menu()
    else:
        ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
        ap.add_argument('what', choices=['all', *JOBS])
        what = ap.parse_args().what
        sys.exit(0 if run(CHECKS if what == 'all' else [what]) else 1)
