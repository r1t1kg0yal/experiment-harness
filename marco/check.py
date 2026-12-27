#!/usr/bin/env python3
"""
Check three MaRCo@BIS methods against separate calculations, using only common scientific packages.

    bvar        posterior mean of a Minnesota BVAR     against the prior-precision formula in numpy
    scenario    forecast given a path for one variable  against conditioning a joint normal in numpy
    factor      monthly factor with missing months      against statsmodels' DynamicFactorMQ

The library is read from Research/reference_repos/. plotly and PyYAML are blocked, because an
agent's sandbox may not have them, so its modules are loaded one by one and its own __init__ is skipped.

    uv run --python 3.12 --with numpy==1.26.4,pandas==2.2.3,scipy,statsmodels python check.py       # menu
    uv run --python 3.12 --with numpy==1.26.4,pandas==2.2.3,scipy,statsmodels python check.py all
"""
import argparse
import importlib
import sys
import time
import types
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
LIB = HERE.parents[3] / 'Research/reference_repos/agent_frameworks/marco_bis/scripts/lib'
sys.dont_write_bytecode = True
warnings.filterwarnings('ignore', category=FutureWarning)


class Blocked:
    def find_spec(self, name, path=None, target=None):
        if name.split('.')[0] in ('plotly', 'yaml'):
            raise ModuleNotFoundError(f'{name} is blocked: the sandbox may not have it')


def marco(name):
    if 'marco' not in sys.modules:
        sys.meta_path.insert(0, Blocked())
        package = types.ModuleType('marco')
        package.__path__ = [str(LIB)]
        sys.modules['marco'] = package
    return importlib.import_module(f'marco.{name}')


def fred(name, header_rows):
    raw = pd.read_csv(HERE / f'data/fred_{name}.csv').iloc[header_rows:]
    dates = pd.to_datetime(raw.iloc[:, 0])
    table = raw.iloc[:, 1:].apply(pd.to_numeric, errors='coerce').set_axis(dates, axis=0)
    return table[table.index.notna()]


def quarterly():
    q = fred('qd', 2)
    table = pd.DataFrame({'gdp': 100 * np.log(q.GDPC1), 'prices': 100 * np.log(q.PCECTPI), 'unemployment': q.UNRATE,
                          'policy_rate': q.FEDFUNDS, 'ten_year': q.GS10})
    return table.loc['1985':'2019']


def check(what, error, limit):
    ok = bool(error <= limit)
    print(f'  {"pass" if ok else "FAIL"}  {what:<62} {error:9.1e}  (limit {limit:.0e})')
    return ok


def bvar():
    lib, data, lags, tight = marco('bvar'), quarterly(), 4, 0.2
    prior = lib.MinnesotaPrior(lambda_1=tight, mu=0, delta=0)
    start = time.time()
    fit = lib.fit_minnesota_bvar(data, lags=lags, prior=prior)
    print(f'  5 variables, {lags} lags, {len(data)} quarters, {time.time() - start:.2f} s')
    y, n = data.to_numpy(), data.shape[1]
    x = np.column_stack([y[lags - l:-l] for l in range(1, lags + 1)] + [np.ones(len(y) - lags)])
    pre = y[:max(4 * lags + 10, len(y) // 4)]
    scale = []
    for i in range(n):
        own = np.column_stack([pre[lags - l:-l, i] for l in range(1, lags + 1)] + [np.ones(len(pre) - lags)])
        scale.append(np.std(pre[lags:, i] - own @ np.linalg.lstsq(own, pre[lags:, i], rcond=None)[0], ddof=1))
    precision = np.diag(np.append(np.concatenate([(np.array(scale) * l / tight) ** 2 for l in range(1, lags + 1)]),
                                  prior.lambda_4 ** -2))
    mean = np.zeros((n * lags + 1, n))
    mean[:n] = np.eye(n)
    want = np.linalg.solve(x.T @ x + precision, x.T @ y[lags:] + precision @ mean)
    return check('posterior mean of the coefficients', np.abs(fit.B_hat - want).max(), 1e-6)


def scenario():
    data, h, lags = quarterly(), 8, 4
    fit = marco('bvar').fit_minnesota_bvar(data, lags=lags)
    n, k = data.shape[1], list(data).index('policy_rate')
    path = np.linspace(data.policy_rate.iloc[-1], data.policy_rate.iloc[-1] + 2, h)
    start = time.time()
    got = marco('forecast').conditional_forecast(fit, h, {'policy_rate': path}, n_paths=20000, seed=1)
    print(f'  policy rate up 2 points over {h} quarters, 20,000 paths, {time.time() - start:.1f} s')
    a = [fit.B_hat[l * n:(l + 1) * n].T for l in range(lags)]
    psi = [np.eye(n)]
    for s in range(1, h):
        psi.append(sum(a[l] @ psi[s - 1 - l] for l in range(min(s, lags))))
    history, free = list(data.to_numpy()[-lags:]), []
    for _ in range(h):
        history.append(fit.B_hat[-1] + sum(a[l] @ history[-1 - l] for l in range(lags)))
        free.append(history[-1])
    free = np.concatenate(free)
    g = np.block([[psi[i - j] if i >= j else np.zeros((n, n)) for j in range(h)] for i in range(h)])
    v = g @ np.kron(np.eye(h), fit.Sigma_u) @ g.T
    pick = np.arange(h) * n + k
    gain = np.linalg.solve(v[np.ix_(pick, pick)], v[pick]).T
    mean = (free + gain @ (path - free[pick])).reshape(h, n)
    sd = np.sqrt(np.clip(np.diag(v - gain @ v[pick]), 0, None)).reshape(h, n)
    others = [i for i in range(n) if i != k]
    ok = check('central forecast of every variable', np.abs(got.point - mean).max(), 1e-5)
    return check('width of the bands, relative', np.abs(got.paths.std(0)[:, others] / sd[:, others] - 1).max(), 3e-2) and ok


def factor():
    from statsmodels.tsa.api import DynamicFactorMQ
    m = fred('md', 1)
    names = ['INDPRO', 'PAYEMS', 'DPCERA3M086SBEA', 'W875RX1', 'CMRMTSPLx', 'HOUST', 'UNRATE', 'CUMFNS']
    logs = [c for c in names if c not in ('HOUST', 'UNRATE', 'CUMFNS')]
    x = m[names].copy()
    x[logs] = 100 * np.log(x[logs])
    x['HOUST'] = np.log(x['HOUST'])
    x = x.diff().loc['1985':'2019'].asfreq('MS')
    ragged = x.copy()
    ragged.iloc[-2:, [2, 3, 4]] = np.nan
    ragged.iloc[-1, [0, 7]] = np.nan
    lib = marco('dfm')
    start = time.time()
    fit = lib.fit_dfm_bayesian(ragged, lib.DFMSpec(1), n_iter=2000, burn_in=500, seed=1)
    print(f'  8 monthly series, {len(x)} months, last months missing for 5 of them, {time.time() - start:.0f} s')
    referee = DynamicFactorMQ(ragged, factors=1, factor_orders=1, idiosyncratic_ar1=False).fit(disp=False)
    other = referee.factors.smoothed.iloc[:, 0].to_numpy()
    common = fit.common_component_posterior_mean
    want = np.outer(other, [referee.params[f'loading.0->{c}'] for c in names])
    ok = check('factor over the whole sample, 1 - correlation', 1 - abs(np.corrcoef(common[:, 0], other)[0, 1]), 1e-2)
    hidden = ragged.isna().to_numpy() & x.notna().to_numpy()
    return check('estimates for the missing months, in standard deviations', np.abs(common - want)[hidden].max(), 1e-1) and ok


JOBS = {'bvar': bvar, 'scenario': scenario, 'factor': factor}


def run(names):
    results = []
    for name in names:
        print(f'\n{name}')
        results.append(JOBS[name]())
    print(f'\n{sum(results)} of {len(results)} checks passed')
    return all(results)


def menu():
    while True:
        print('\nMaRCo@BIS checks\n  1. Run all')
        for i, name in enumerate(JOBS, 2):
            print(f'  {i}. {name}')
        pick = input('  q. Quit\n> ').strip().lower()
        if pick == 'q':
            return
        if pick == '1':
            run(JOBS)
        elif pick.isdigit() and 2 <= int(pick) < 2 + len(JOBS):
            run([list(JOBS)[int(pick) - 2]])


if __name__ == '__main__':
    if len(sys.argv) == 1:
        menu()
    else:
        ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
        ap.add_argument('what', choices=['all', *JOBS])
        what = ap.parse_args().what
        sys.exit(0 if run(JOBS if what == 'all' else [what]) else 1)
