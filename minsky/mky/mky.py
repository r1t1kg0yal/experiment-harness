#!/usr/bin/env python3
"""
Headless Minsky: model.yml <-> .mky, without the Minsky software.

    build(spec)       model spec (dict)          -> .mky text
                      build(spec, files={path: csv text}) when data_sources name CSV files
    read(text)        .mky text                  -> model spec (dict)
    edit(text, spec)  .mky text + changed spec   -> .mky text, untouched parts left in place
    check(spec)       model spec                 -> warnings; raises MkyError if it cannot compile
    layouts(spec)     model spec                 -> the ways its equations can be connected on the canvas
    loops(spec)       model spec                 -> its feedback loops, and which of them canvas: {loops: true} draws
    run(spec)         model spec                 -> {'t': [...], variable: [...]}, solved without Minsky
    sweep(spec, vary) model spec + settings      -> one row of results per combination of settings
    estimates(spec)   model spec                 -> its coefficients, standard errors and fit
    lower(spec)       model spec                 -> the same model in plain parameters, stocks and equations

A model can be in continuous or discrete time, hold data series, and estimate its own
coefficients from them. Minsky then does all of that arithmetic itself.

Nothing here touches the disk except the command line, so it runs in a sandbox.
Standard library only, except that running a continuous model needs scipy, and YAML text needs PyYAML.

The same spec always gives the same bytes. Positions come from the spec alone:
equations are drawn as trees, inputs on the left and result on the right, so
wires never cross. chain_config chooses which equations are joined into one
tree, and canvas chooses sections, where tables and plots go, and whether feedback
loops are drawn as loops.

GUIDE.md, beside this file, is the full guide to writing model.yml.
"""
import argparse
import base64
import csv
import datetime
import difflib
import io
import itertools
import math
import re
import struct
import sys
import time
import warnings
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path


class MkyError(Exception):
    """The model or file cannot be handled; the message says why."""


# ── Formulas ────────────────────────────────────────────────────────────────
# A parsed formula is nested tuples:
#   ('num', v) ('var', name) ('time',) ('const', op) ('data', name, ((t, v), ...))
#   ('sum', plus, minus) ('prod', over, under) ('fn', op, args)
#   ('if', ((condition, value), ...), otherwise)
# and, until lower() has written them out:
#   ('lag', name, periods) ('delta', a) ('observed', name) ('fitted', estimate)

ONE_ARG = {n: n for n in (
    'sqrt exp ln sin cos tan asin acos atan sinh cosh tanh abs floor frac Gamma fact '
    'sum product infimum supremum any all infIndex supIndex runningSum runningProduct '
    'difference differencePlus index size shape mean median stdDev moment histogram').split()}
ONE_ARG.update(Abs='abs', factorial='fact', gamma='Gamma', Not='not_', Diff='differentiate',
               differentiate='differentiate')
TWO_ARG = {n: n for n in ('polygamma innerProduct outerProduct gather meld merge covariance '
                          'correlation linearRegression').split()}
MANY_ARG = {'Min': 'min', 'Max': 'max', 'min': 'min', 'max': 'max', 'And': 'and_', 'Or': 'or_'}
COMPARE = {'Lt': '<', 'Le': '<=', 'Gt': '>', 'Ge': '>=', 'Eq': '==', 'Ne': '!=',
           'StrictLessThan': '<', 'StrictGreaterThan': '>'}
BOOLEAN = {'lt', 'le', 'eq', 'and_', 'or_', 'not_'}
TOKEN = re.compile(r'\s*(?:(\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)|([^\W\d]\w*)'
                   r'|(\*\*|<=|>=|==|!=|[-+*/^<>(),]))')


def total(plus, minus):
    """Sum of terms, flattened; plain numbers stay as written."""
    p, m = [], []
    for terms, same, other in ((plus, p, m), (minus, m, p)):
        for a in terms:
            if a[0] == 'sum':
                same.extend(a[1])
                other.extend(a[2])
            else:
                same.append(a)
    if len(p) == 1 and not m:
        return p[0]
    if not p and len(m) == 1 and m[0][0] == 'num':
        return ('num', -m[0][1])
    return ('sum', tuple(p), tuple(m))


def ratio(over, under):
    o, u = [], []
    for terms, same, other in ((over, o, u), (under, u, o)):
        for a in terms:
            if a[0] == 'prod':
                same.extend(a[1])
                other.extend(a[2])
            else:
                same.append(a)
    return o[0] if len(o) == 1 and not u else ('prod', tuple(o), tuple(u))


def compare(op, a, b):
    if op in ('>', '>='):
        a, b, op = b, a, {'>': '<', '>=': '<='}[op]
    if op == '!=':
        return ('fn', 'not_', (('fn', 'eq', (a, b)),))
    return ('fn', {'<': 'lt', '<=': 'le', '==': 'eq'}[op], (a, b))


class Parser:
    def __init__(self, text, known=None):
        self.known = known              # the model's names, where lags and data may be used
        self.text, self.toks, self.i, pos = str(text).strip(), [], 0, 0
        while pos < len(self.text):
            m = TOKEN.match(self.text, pos)
            if not m:
                raise MkyError(f"cannot read formula at '{self.text[pos:pos + 12]}' in: {self.text}")
            self.toks.append(m.group(1, 2, 3))
            pos = m.end()

    def peek(self):
        t = self.toks[self.i] if self.i < len(self.toks) else (None, None, None)
        return t[2] or t[1]

    def take(self, want=None):
        if self.i >= len(self.toks) or (want and self.peek() != want):
            raise MkyError(f"formula ends early or lacks '{want or 'a value'}' (quote it in YAML if it has a comma): {self.text}")
        self.i += 1
        return self.toks[self.i - 1]

    def parse(self):
        a = self.logic('or')
        if self.i < len(self.toks):
            raise MkyError(f"unexpected '{self.peek() or self.toks[self.i][0]}' in formula: {self.text}")
        return a

    def logic(self, word):
        inner = (lambda: self.logic('and')) if word == 'or' else self.negation
        args = [inner()]
        while self.peek() == word:
            self.take()
            args.append(inner())
        return args[0] if len(args) == 1 else ('fn', word + '_', tuple(args))

    def negation(self):
        if self.peek() == 'not':
            self.take()
            return ('fn', 'not_', (self.negation(),))
        a = self.sum()
        if self.peek() in ('<', '<=', '>', '>=', '==', '!='):
            op = self.take()[2]
            a = compare(op, a, self.sum())
        return a

    def sum(self):
        a = self.product()
        while self.peek() in ('+', '-'):
            op, b = self.take()[2], self.product()
            a = total((a, b), ()) if op == '+' else total((a,), (b,))
        return a

    def product(self):
        a = self.unary()
        while self.peek() in ('*', '/'):
            op, b = self.take()[2], self.unary()
            a = ratio((a, b), ()) if op == '*' else ratio((a,), (b,))
        return a

    def unary(self):
        if self.peek() in ('+', '-'):
            op, a = self.take()[2], self.unary()
            return a if op == '+' else total((), (a,))
        a = self.atom()
        if self.peek() in ('**', '^'):
            self.take()
            a = ('fn', 'pow', (a, self.unary()))
        return a

    def args(self):
        self.take('(')
        out = []
        while self.peek() != ')':
            out.append(self.logic('or') if self.peek() != '(' else self.pair_or_expr())
            if self.peek() == ',':
                self.take()
        self.take(')')
        return out

    def pair_or_expr(self):
        """Inside Piecewise, '(value, condition)' is a pair; anything else is an expression."""
        start = self.i
        self.take('(')
        a = self.logic('or')
        if self.peek() == ',':
            self.take()
            b = self.logic('or')
            self.take(')')
            return ('pair', a, b)
        self.i = start
        return self.logic('or')

    def atom(self):
        num, name, sym = self.take()
        if num:
            return ('num', float(num))
        if sym == '(':
            a = self.logic('or')
            self.take(')')
            return a
        if not name:
            raise MkyError(f"unexpected '{sym}' in formula: {self.text}")
        if name in ('True', 'False'):
            return ('num', float(name == 'True'))
        return self.call(name) if self.peek() == '(' else ('var', name)

    def call(self, name):
        args = self.args()
        n = len(args)
        back = -args[0][1] if n == 1 and args[0][0] == 'num' else 0
        if self.known is not None and n == 1:
            if back > 0 and (name in self.known or name not in ONE_ARG and name != 'log'):
                if back != int(back):
                    raise MkyError(f'{name}(-{back:g}): a lag is a whole number of periods')
                return ('lag', name, int(back))
            if name in ('d', 'dlog'):
                return ('delta', args[0] if name == 'd' else ('fn', 'ln', tuple(args)))
            if name in ('observed', 'fitted'):
                if args[0][0] != 'var':
                    raise MkyError(f'{name}() takes one name: {self.text}')
                return (name, args[0][1])
        if name == 'Piecewise':
            if not args or any(a[0] != 'pair' for a in args) or args[-1][2] != ('num', 1.0):
                raise MkyError(f"Piecewise needs (value, condition) pairs ending in (value, True): {self.text}")
            return ('if', tuple((c, v) for _, v, c in args[:-1]), args[-1][1]) if n > 1 else args[0][1]
        if any(a[0] == 'pair' for a in args):
            raise MkyError(f"unexpected pair in {name}(...): {self.text}")
        if name in ONE_ARG and n == 1:
            return ('fn', ONE_ARG[name], tuple(args))
        if name == 'log' and n in (1, 2):
            return ('fn', 'ln' if n == 1 else 'log', tuple(args))
        if name == 'pow' and n == 2 or name in TWO_ARG and n == 2:
            return ('fn', name, tuple(args))
        if name in MANY_ARG and n:
            return args[0] if n == 1 else ('fn', MANY_ARG[name], tuple(args))
        if name in COMPARE and n == 2:
            return compare(COMPARE[name], *args)
        if back > 0:
            raise MkyError(f'{name}(-{back:g}) is a lag; set type: discrete to use lags')
        if name in ('d', 'dlog', 'observed', 'fitted'):
            raise MkyError(f'{name}() needs type: discrete or a data section: {self.text}')
        raise MkyError(f"unknown function {name}() with {n} argument(s) in: {self.text}")


def parse(text):
    return Parser(text).parse()


def number(v):
    return str(int(v)) if v == int(v) and abs(v) < 1e15 else repr(float(v))


def show(a, level=0):
    """Formula text; level is how tightly the surroundings bind."""
    kind = a[0]
    if kind == 'num':
        return number(a[1]) if a[1] >= 0 or level == 0 else f'({number(a[1])})'
    if kind in ('var', 'const'):
        return a[1]
    if kind == 'time':
        return 't'
    if kind == 'lag':
        return f'{a[1]}(-{a[2]})'
    if kind in ('observed', 'fitted'):
        return f'{kind}({a[1]})'
    if kind == 'delta':
        return f'dlog({show(a[1][2][0])})' if a[1][:2] == ('fn', 'ln') else f'd({show(a[1])})'
    if kind == 'data':
        return f'data({a[1]})'
    if kind == 'if':
        return 'Piecewise(' + ', '.join(f'({show(v)}, {show(c)})' for c, v in a[1]) + f', ({show(a[2])}, True))'
    if kind == 'sum':
        s = ' + '.join(show(x, 2) for x in a[1])
        s += ''.join((' - ' if s or i else '-') + show(x, 2) for i, x in enumerate(a[2]))
        return f'({s})' if level > 1 else s
    if kind == 'prod':
        s = ' * '.join(show(x, 3) for x in a[1]) or '1'
        s += ''.join(' / ' + show(x, 4) for x in a[2])
        return f'({s})' if level > 2 else s
    op, args = a[1], a[2]
    if op in ('lt', 'le', 'eq'):
        s = f"{show(args[0], 1)} {dict(lt='<', le='<=', eq='==')[op]} {show(args[1], 1)}"
        return f'({s})' if level else s
    if op == 'pow':
        return f'{show(args[0], 5)}**{show(args[1], 5)}' if level < 5 else f'({show(a)})'
    name = {'min': 'Min', 'max': 'Max', 'and_': 'And', 'or_': 'Or', 'not_': 'Not', 'differentiate': 'Diff'}.get(op, op)
    return f"{name}({', '.join(show(x) for x in args)})"


def names_in(a):
    """Variable names in a formula, in order of appearance."""
    if a[0] == 'var':
        return [a[1]]
    if a[0] == 'data':
        return []
    return [n for x in a[1:] if isinstance(x, tuple) for n in _names(x)]


def _names(x):
    return names_in(x) if x and isinstance(x[0], str) else [n for y in x for n in _names(y)]


def substitute(a, f):
    """Replace every ('var', name) by f(name)."""
    if a[0] == 'var':
        return f(a[1])
    if a[0] == 'data':
        return a
    return tuple(x if not isinstance(x, tuple) else
                 substitute(x, f) if x and isinstance(x[0], str) else
                 tuple(_sub(y, f) for y in x) for x in a)


def _sub(y, f):
    return substitute(y, f) if y and isinstance(y[0], str) else tuple(_sub(z, f) for z in y)


CONSTANTS = {'pi': math.pi, 'euler': math.e, 'zero': 0.0, 'one': 1.0, 'inf': math.inf}
MATH = dict(sqrt=math.sqrt, exp=math.exp, ln=math.log, sin=math.sin, cos=math.cos, tan=math.tan, asin=math.asin,
            acos=math.acos, atan=math.atan, sinh=math.sinh, cosh=math.cosh, tanh=math.tanh, abs=abs,
            floor=math.floor, frac=lambda x: x - math.floor(x), Gamma=math.gamma, fact=lambda x: math.gamma(x + 1),
            not_=lambda x: float(x <= 0.5), pow=math.pow, log=lambda x, b: math.log(x) / math.log(b),
            lt=lambda x, y: float(x < y), le=lambda x, y: float(x <= y), eq=lambda x, y: float(x == y),
            min=min, max=max, and_=lambda *x: float(all(v > 0.5 for v in x)),
            or_=lambda *x: float(any(v > 0.5 for v in x)))


def value(a, env):
    """Evaluate a scalar formula; env maps names to numbers, with 't' under the key None."""
    kind = a[0]
    if kind == 'num':
        return a[1]
    if kind == 'var':
        return env[a[1]]
    if kind == 'time':
        return env[None]
    if kind == 'const':
        return CONSTANTS[a[1]]
    if kind == 'sum':
        return sum(value(x, env) for x in a[1]) - sum(value(x, env) for x in a[2])
    if kind == 'prod':
        return math.prod(value(x, env) for x in a[1]) / math.prod(value(x, env) for x in a[2])
    if kind == 'if':
        return next((value(v, env) for c, v in a[1] if value(c, env) >= 1), None) \
            if any(value(c, env) >= 1 for c, _ in a[1]) else value(a[2], env)
    if kind == 'data':
        t, pts = env[None], a[2]
        if t <= pts[0][0]:
            return pts[0][1]
        for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
            if t <= t1:
                return v0 + (v1 - v0) * (t - t0) / (t1 - t0)
        return pts[-1][1]
    if a[1] not in MATH:
        raise NotImplementedError(a[1])
    return MATH[a[1]](*(value(x, env) for x in a[2]))


# ── The model ───────────────────────────────────────────────────────────────

CLASSES = {'asset': 'asset_columns', 'liability': 'liability_columns', 'equity': 'equity_columns',
           'noAssetClass': 'other_columns'}
SIDE = {'asset': 1, 'noAssetClass': 1, 'liability': -1, 'equity': -1}
SIMULATION = {'step_min': 'stepMin', 'step_max': 'stepMax', 'n_steps': 'nSteps', 'rtol': 'epsRel', 'atol': 'epsAbs',
              'order': 'order', 'implicit': 'implicit', 'time_unit': 'timeUnit', 'tmax': 'tmax', 't0': 't0'}
SIM_DEFAULT = {'step_min': 0, 'step_max': 0.01, 'n_steps': 1, 'rtol': 0.01, 'atol': 0.001, 'order': 4,
               'implicit': False, 'time_unit': '', 'tmax': math.inf, 't0': 0, 'check_units': False}
ABOUT = ('reference', 'version', 'date', 'category', 'categories')      # model facts kept in its description
FACTS = ('unit', 'category', 'source')                                  # variable facts kept in its help text
DASHES = ('solid', 'dash', 'dot', 'dashDot')
PALETTE = [(0, 0, 0), (1, 0, 0), (0, .6, 0), (0, 0, 1), (1, 0, 1), (0, 1, 1), (1, .647, 0), (.627, .125, .941)]
PLOT_OPTIONS = ('logx', 'logy', 'ypercent', 'grid', 'subgrid', 'legend', 'plotType', 'xlabel', 'ylabel', 'y1label',
                'xmin', 'xmax', 'ymin', 'ymax', 'y1min', 'y1max')


def identifier(text, taken=()):
    s = re.sub(r'\W+', '_', re.sub(r'[\\{}]', '', text)).strip('_') or 'x'
    s = 'v_' + s if s[0].isdigit() else s
    out, n = s, 2
    while out in taken:
        out, n = f'{s}_{n}', n + 1
    return out


GREEK = set('alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi pi rho sigma tau upsilon phi chi '
            'psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega'.split())


def display(name):
    """How a plain name is written in Minsky: pi_r -> \\pi_r, Birth_Rate -> Birth_{Rate}, a_b_c -> a_{b\\_c}."""
    head, *rest = name.split('_')
    if not head or '' in rest:
        return name.replace('_', '\\_')
    greek = [('\\' + w if w in GREEK else w) for w in (head, *rest)]
    sub = '\\_'.join(greek[1:])
    return greek[0] + (f'_{sub}' if len(sub) == 1 else f'_{{{sub}}}' if sub else '')


def as_shown(label):
    """Minsky takes names that look the same for one variable, so K_{B is K_{B}."""
    return re.sub(r'[{}]', '', label)


def entries(section, spec):
    """A named section as (name, dict) pairs; accepts a mapping or a list of {name: ...}."""
    block = spec.get(section) or {}
    pairs = block.items() if isinstance(block, dict) else [(b.get('name'), b) for b in block]
    for k, v in pairs:
        if not isinstance(k, str) or not re.fullmatch(r'[^\W\d]\w*', k):
            raise MkyError(f'{section}: {k!r} is not a usable name; use letters, digits and _ (quote it in YAML)')
        yield k, v if isinstance(v, dict) else {'value': v}


class Model:
    """A checked spec: every formula parsed, every name resolved, Godley rows reduced to one flow each."""

    def __init__(self, spec, files=None):
        if not isinstance(spec, dict):
            raise MkyError('the spec must be a mapping')
        if spec.get('type', 'continuous') not in ('continuous', 'discrete', 'stepped'):
            raise MkyError(f"type is '{spec['type']}'; use continuous or discrete")
        if not all(isinstance(d, dict) for d in spec.get('derivatives') or []):
            raise MkyError('derivatives is a list, with entries such as {state_for: K, formula: I - delta * K}')
        spec = repeat(spec)
        self.files, self.warnings = files or {}, unused_keys(spec)
        self.spec, low = _lower(spec, self.files)
        spec, self.solved, self.fits = self.spec, low.solved if low else [], low.fits if low else {}
        self.added = {n for names in low.sections.values() for n in names} if low else set()        # what lower() wrote for itself
        self.stepped = spec.get('type') == 'stepped'                    # Minsky adds each flow once per step
        self.name, self.description = str(spec.get('name') or ''), str(spec.get('description') or '').strip()
        self.info, self.params, self.states, self.eqs, self.derivs = {}, {}, {}, {}, {}
        self._variables()
        self._tables()
        self._exact_openings()
        self._labels()
        self._resolve()
        self._order()
        self._series()
        self._check_stocks()
        self._plots()
        self._canvas()
        self.sim = dict(SIM_DEFAULT)
        self.sim.update({k: v for k, v in (spec.get('simulation') or {}).items() if k in SIM_DEFAULT and v is not None})
        self.sim['tmax'] = float(self.sim['tmax'])
        if self.stepped:
            self.sim.update(order=1, implicit=False)
        elif self.sim['order'] == 1 and not self.sim['implicit']:
            raise MkyError('simulation: with order 1 and implicit false, Minsky adds each flow once per step whatever the length of the step. '
                           'Use type: discrete if that is meant, or else order 2 or 4')
        self._check_smooth()
        self.author = str(spec.get('author') or '')
        about = {k: spec[k] for k in ABOUT if spec.get(k)}
        about.update(spec.get('metadata') or {})
        self.about = {str(k): ', '.join(map(str, v)) if isinstance(v, list) else str(v).strip() for k, v in about.items()}
        self.notes = [str(n) for n in spec.get('notes') or []]
        self.warnings += [f'not carried over: {u}' for u in spec.get('unsupported') or []]
        self.loops = self.drawn_loops(self.all_loops()) if self.canvas['loops'] else []
        if self.canvas['loops'] and not self.loops:
            self.warnings.append('canvas.loops: nothing to draw; a loop needs an integral or two equations of its own, '
                                 'and cannot run through equations that several variables or repeated correction solve together')

    def _variables(self):
        def note(name, d):
            text = str(d.get('detailed_description') or d.get('description') or '').strip()
            facts = [f'{k.capitalize()}: {str(d[k]).strip()}' for k in FACTS if d.get(k)]
            self.info[name] = {'label': d.get('minsky_name') or display(name), 'tip': str(d.get('short_description') or ''),
                               'text': '\n'.join([text] * bool(text) + facts), 'unit': minsky_unit(d.get('unit'))}
        for n, d in entries('parameters', self.spec):
            v = d.get('default', d.get('value'))
            if v is None and not d.get('series'):
                raise MkyError(f'parameter {n} has no default')
            self.params[n] = {'value': float(v or 0), 'range': d.get('range')}
            if d.get('series'):
                self.params[n]['series'] = tuple((str(k), None if x is None or x != x else float(x)) for k, x in d['series'].items())
            note(n, d)
        for n, d in entries('state_variables', self.spec):
            v = d.get('initial', d.get('value', 0))
            self.states[n] = v if isinstance(v, str) and not _is_number(v) else float(v or 0)
            note(n, d)
        for n, d in entries('equations', self.spec):
            if 'formula' not in d and 'value' not in d:
                raise MkyError(f'equation {n} has no formula')
            try:
                self.eqs[n] = parse(d.get('formula', d.get('value')))
            except MkyError as e:
                raise MkyError(f'equation {n}: {e}') from None
            note(n, d)
        targets = dict(entries('algebraic_variables', self.spec))
        for d in self.spec.get('data_sources') or []:
            n = d['target']
            self.eqs[n] = ('data', str(d.get('name') or n), data_points(d, self.files))
            note(n, targets.get(n) or d)
        seen = [n for part in (self.params, self.states, self.eqs) for n in part]
        double = sorted({n for n in seen if seen.count(n) > 1})
        if double:
            raise MkyError(f"defined more than once: {', '.join(double)}")

        for d in self.spec.get('derivatives') or []:
            n = d.get('state_for') or d.get('stock')
            if n not in self.states:
                raise MkyError(f"derivative {d.get('name')}: state_for is {n!r}, which is not a state variable")
            if n in self.derivs:
                raise MkyError(f'{n} has two derivatives')
            try:
                self.derivs[n] = parse(d['formula'])
            except MkyError as e:
                raise MkyError(f'derivative of {n}: {e}') from None

    def _tables(self):
        block = self.spec.get('godley_tables') or {}
        self.tables, helpers = [], {}
        declared = block.get('tables') or [] if block.get('enabled', True) else []
        for t in declared:
            cols = []
            for cls, key in CLASSES.items():
                found = list(t.get(key) or [])
                if cls == 'equity' and t.get('equity_column'):
                    found.append(t['equity_column'])
                cols += [(c['name'] if isinstance(c, dict) else c, cls) for c in found]
            order = list(CLASSES)
            cols.sort(key=lambda c: order.index(c[1]))
            table = {'name': str(t['name']), 'title': str(t.get('display_name') or t['name']), 'cols': cols, 'rows': {}}
            for f in t.get('flows') or []:
                for col, term in (f.get('entries') or {}).items():
                    self._entry(table, helpers, col, str(f.get('label') or f.get('name') or ''), parse(term), 1)
            self.tables.append(table)
        by_name = {t['name']: t for t in self.tables}
        if len(by_name) < len(self.tables):
            raise MkyError('two Godley tables share a name')
        if self.tables:
            for d in self.spec.get('derivatives') or []:
                for g in d.get('godley') or []:
                    if g.get('table') not in by_name:
                        raise MkyError(f"derivative of {d.get('state_for')}: no Godley table named {g.get('table')!r}")
                    for x in g.get('transactions') or []:
                        self._entry(by_name[g['table']], helpers, d.get('state_for') or d.get('stock'),
                                    str(x.get('label') or ''), parse(x['term']), -1 if x.get('sign') == '-' else 1)
        for t in self.tables:
            for col, _ in t['cols']:
                if col in self.eqs or col in self.params:
                    raise MkyError(f"{col} is a column of Godley table {t['name']}, so it must be a state variable")
                if col not in self.states:
                    self.states[col] = 0.0
                    self.info[col] = {'label': display(col), 'tip': '', 'text': '', 'unit': ''}
        self.stocks = {c for t in self.tables for c, _ in t['cols']}

    def _entry(self, table, helpers, col, label, term, sign):
        """Add a term to a table. Minsky holds one flow per cell, so sums become several rows."""
        if col not in dict(table['cols']):
            raise MkyError(f"Godley table {table['name']} has no column {col}")
        for k, atom in linear(term):
            flow = atom[1] if atom[0] == 'var' and atom[1] in self.eqs else helpers.get(atom)
            if flow is None:
                base = atom[1] + '_flow' if atom[0] == 'var' else label or f"{table['name']}_flow"
                flow = helpers[atom] = identifier(base, {*self.eqs, *self.params, *self.states})
                self.eqs[flow] = atom
                self.info[flow] = {'label': display(flow), 'tip': '', 'text': f'Godley flow: {show(atom)}', 'unit': ''}
            row = table['rows'].setdefault((label, flow), {})
            row[col] = row.get(col, 0) + sign * k

    def _exact_openings(self):
        """Minsky rounds a number typed as an opening balance to six digits, so longer ones become parameters."""
        for n in sorted(self.stocks):
            v = self.states[n]
            if not isinstance(v, str) and float(f'{v:.6g}') != v:
                name = identifier(n + '_open', self.info)
                self.params[name] = {'value': v, 'range': None}
                self.info[name] = {'label': display(name), 'tip': '', 'text': f'Opening balance of {n}', 'unit': self.info[n]['unit']}
                self.states[n] = name

    def _labels(self):
        seen = {}
        for n, d in self.info.items():
            other = seen.setdefault(as_shown(d['label']), n)
            if other != n:
                raise MkyError(f"{other} and {n} would both be shown as {d['label']}, which Minsky treats as one variable")

    def _resolve(self):
        known = {*self.params, *self.states, *self.eqs}

        def resolve(where):
            def f(n):
                if n in known:
                    return ('var', n)
                if n in ('t', 'time'):
                    return ('time',)
                if n in CONSTANTS:
                    return ('const', n)
                close = [k for k in sorted(known) if k.lower() == n.lower()]
                raise MkyError(f'{where} uses {n}, which is not defined' + (f' (did you mean {close[0]}?)' if close else ''))
            return f
        for n in self.eqs:
            self.eqs[n] = substitute(self.eqs[n], resolve(f'equation {n}'))
        for n in self.derivs:
            self.derivs[n] = substitute(self.derivs[n], resolve(f'derivative of {n}'))
        for n, v in self.states.items():
            if isinstance(v, str) and v not in self.params:
                raise MkyError(f'initial value of {n} is {v!r}; use a number or a parameter name')
            if n not in self.stocks and n not in self.derivs:
                raise MkyError(f'state variable {n} has no derivative and is in no Godley table')

    def _order(self):
        """Equations in calculation order; an algebraic loop is an error, as it is in Minsky."""
        self.order, state = [], {}

        def visit(n, path):
            if state.get(n) == 2:
                return
            if state.get(n) == 1:
                raise MkyError('algebraic loop: ' + ' -> '.join(path[path.index(n):] + [n]))
            state[n] = 1
            for m in names_in(self.eqs[n]):
                if m in self.eqs:
                    visit(m, path + [n])
            state[n] = 2
            self.order.append(n)
        limit = sys.getrecursionlimit()
        sys.setrecursionlimit(max(limit, 5000 + 10 * len(self.eqs)))
        for n in self.eqs:
            visit(n, [])
        sys.setrecursionlimit(limit)

    def _series(self):
        """Which names hold a whole series, and which are worked out from one."""
        self.whole = {n for n, p in self.params.items() if 'series' in p}
        self.from_series = set()
        for n in self.order if self.whole else ():
            if self.whole & set(names_in(self.eqs[n])):
                self.from_series.add(n)
            if self.is_series(self.eqs[n]):
                self.whole.add(n)
        for n in self.states if self.whole else ():
            if self.is_series(self.rate(n)):
                raise MkyError(f'{n} changes by a whole series; a stock or table needs one number, such as observed(X)')
        late = [n for n in self._needed(self.rate(n) for n in self.stocks) if n in self.whole] if self.whole else []
        if late:
            self.warnings.append(f"{', '.join(late)}: what depends on this is shown one step late, because it holds a series that a Godley table needs; "
                                 'write it into the formulas that use it')

    def is_series(self, a):
        if a[0] == 'var':
            return a[1] in self.whole
        if a[0] == 'fn' and (a[1] in TO_NUMBER or a[1] == 'gather'):
            return a[1] == 'gather' and self.is_series(a[2][1])
        return any(self.is_series(x) for x in parts(a))

    def calculate(self, n, env):
        return evaluate(self.eqs[n], env) if n in self.from_series else value(self.eqs[n], env)

    def start(self):
        env = {n: dict((k, math.nan if v is None else v) for k, v in p['series']) if 'series' in p else p['value'] for n, p in self.params.items()}
        env.update({n: env[v] if isinstance(v, str) else v for n, v in self.states.items()})
        env[None] = float(self.sim['t0']) if hasattr(self, 'sim') else 0.0
        return env

    def net_flow(self, table, col):
        """The Godley column as one formula."""
        sides = ([], [])
        for (_, f), row in table['rows'].items():
            k = row.get(col)
            if k:
                sides[k < 0].append(('var', f) if abs(k) == 1 else ratio((('num', abs(k)), ('var', f)), ()))
        return total(*sides) if sides[0] or sides[1] else ('num', 0.0)

    def rate(self, state):
        """Formula for d(state)/dt as Minsky will compute it."""
        if state in self.stocks:
            return self.net_flow(next(t for t in self.tables if state in dict(t['cols'])), state)
        return self.derivs[state]

    def opening_gaps(self, env):
        """Tables whose opening balances do not balance -> by how much."""
        out = {}
        for t in self.tables:
            gap = sum(SIDE[k] * env[c] for c, k in t['cols'])
            if abs(gap) > 1e-6 * max([1, *(abs(env[c]) for c, _ in t['cols'])]):
                out[t['name']] = gap
        return out

    def _check_stocks(self):
        for t in self.tables:
            sides = dict(t['cols'])
            for (label, flow), row in t['rows'].items():
                gap = sum(SIDE[sides[c]] * k for c, k in row.items())
                if abs(gap) > 1e-9:
                    self.warnings.append(f"Godley table {t['name']}: row '{label}' ({flow}) does not balance")
        for name, gap in self.opening_gaps(self.start()).items():
            self.warnings.append(f'Godley table {name}: opening balances are out by {gap:g}')
        for n in sorted(self.stocks):
            forms = [(f"table {t['name']}", self.net_flow(t, n)) for t in self.tables if n in dict(t['cols'])]
            if n in self.derivs:
                forms.append(('its derivative', self.derivs[n]))
            if len({frozenset(_counted(f)) for _, f in forms}) == 1:
                continue
            needed = self._needed(f for _, f in forms) if len(forms) > 1 else ()
            for trial in range(3 if len(forms) > 1 else 0):
                env = self._probe(trial)
                try:
                    for m in needed:
                        env[m] = self.calculate(m, env)
                    got = [(w, value(f, env)) for w, f in forms]
                except (NotImplementedError, ArithmeticError, ValueError, TypeError):
                    self.warnings.append(f'could not confirm that every definition of {n} agrees')
                    break
                (w0, v0), scale = got[0], max(1e-9, *(abs(v) for v in env.values() if not isinstance(v, dict) and math.isfinite(v)))
                bad = next(((w, v) for w, v in got[1:] if abs(v - v0) > 1e-9 * scale), None)
                if bad:
                    raise MkyError(f'{n} changes differently in {w0} ({brief(forms[0][1])}) and {bad[0]} '
                                   f'({brief(dict(forms)[bad[0]])}). Minsky only uses the tables, so they must agree')

    def _needed(self, formulas):
        found, todo = set(), [n for f in formulas for n in names_in(f)]
        while todo:
            n = todo.pop()
            if n in self.eqs and n not in found:
                found.add(n)
                todo += names_in(self.eqs[n])
        return [n for n in self.order if n in found]

    def _probe(self, trial):
        """Opening values, nudged by a fixed amount per name, so equal formulas agree and unequal ones do not."""
        env = self.start()
        for n in env:
            if n is not None and not isinstance(env[n], dict):
                k = zlib.crc32(f'{trial}{n}'.encode()) / 2 ** 32
                env[n] = env[n] * (1 + 0.2 * k) + (0.01 * k if n in self.states else 0)
        env[None] += trial * 7.3
        return env

    def _plots(self):
        self.plots = []
        block = self.spec.get('minsky_plots') or {}
        for i, w in enumerate((block.get('widgets') or []) if block.get('enabled', True) else []):
            ports, title = w.get('ports') or {}, str(w.get('title') or '')

            def pen(p):
                p = p if isinstance(p, dict) else {'variable': p}
                if p.get('variable') not in self.info:
                    raise MkyError(f"plot '{title or i + 1}' uses {p.get('variable')!r}, which is not defined")
                style = {k: p[k] for k in ('color', 'width', 'dash') if p.get(k) is not None}
                if 'color' not in style and isinstance(p.get('pen'), int):
                    style['color'] = hex_colour(PALETTE[p['pen'] % len(PALETTE)])
                if not re.fullmatch('#[0-9a-fA-F]{6}', style.get('color', '#000000')):
                    raise MkyError(f"plot '{title or i + 1}': colour {style['color']!r} should look like \"#1f77b4\"")
                if style.get('dash', 'solid') not in DASHES:
                    raise MkyError(f"plot '{title or i + 1}': dash is {style['dash']!r}; use {', '.join(DASHES)}")
                return p['variable'], str(p.get('label') or ''), tuple(sorted(style.items()))
            x = ports.get('x')
            x = x[0] if isinstance(x, list) and x else x
            options = {k: v for k, v in {**w, **(w.get('options') or {})}.items() if k in PLOT_OPTIONS and v is not None}
            if options.get('legend') is True:
                options['legend'] = 'left'
            self.plots.append({'title': title, 'left': [pen(p) for p in ports.get('y_left') or []],
                               'right': [pen(p) for p in ports.get('y_right') or []],
                               'x': pen(x)[0] if x and x not in ('t', 'time') else None, 'options': options,
                               'size': (float(w.get('width') or 300), float(w.get('height') or 200))})


    def _check_smooth(self):
        """Minsky differentiates every formula for an implicit solve, and the argument of Diff."""
        def jumps(a):
            if a[0] == 'data' or a[0] == 'fn' and a[1] in ('lt', 'le', 'eq', 'floor', 'frac'):
                return True
            return any(jumps(x) for x in parts(a))

        def diffs(a):
            return ([a[2][0]] if a[:2] == ('fn', 'differentiate') else []) + [d for x in parts(a) for d in diffs(x)]
        rates = {n: self.rate(n) for n in self.states}
        jobs = [(f'Diff in {n}', d) for n, a in (*self.eqs.items(), *rates.items()) for d in diffs(a)]
        if self.sim['implicit']:
            jobs += [('simulation.implicit', a) for a in rates.values()]
        for where, a in jobs:
            bad = where if jumps(a) else next((n for n in self._needed([a]) if jumps(self.eqs[n])), None)
            if bad:
                raise MkyError(f'{where} needs smooth formulas, but {bad} uses a comparison, floor, frac or data. '
                               + ('Set implicit: false' if where == 'simulation.implicit' else 'Write its rate of change out'))

    # connections and canvas -----------------------------------------------
    def targets(self):
        """Every node that has a drawing of its own -> the nodes whose formula uses it."""
        body = {**{n: self.derivs[n] for n in self.derivs if n not in self.stocks}, **self.eqs}
        out = {n: [] for n in body}
        for n, a in body.items():
            for m in dict.fromkeys(names_in(a)):
                if m in out and m != n:
                    out[m].append(n)
        return out

    def _canvas(self):
        c = self.spec.get('canvas') or {}
        self.canvas = {'columns': c.get('columns'), 'bookmarks': c.get('bookmarks', True), 'loops': c.get('loops', False)}
        if not isinstance(self.canvas['loops'], bool):
            raise MkyError(f"canvas.loops is {c['loops']!r}; use true or false")
        for key, allowed in (('tables', 'top left right bottom'), ('plots', 'right left bottom top'),
                             ('spacing', 'normal compact wide'), ('arrange', 'down across')):
            v = c.get(key) or allowed.split()[0]
            if v not in allowed.split():
                raise MkyError(f"canvas.{key} is {v!r}; use {', '.join(allowed.split())}")
            self.canvas[key] = v
        self.nodes = self.targets()
        self.sections, taken = [], {}
        known = {'equations': set(self.nodes), 'tables': {t['name'] for t in self.tables}, 'plots': {p['title'] for p in self.plots}}
        for s in c.get('sections') or []:
            section = {'title': str(s.get('title') or ''), 'note': str(s.get('note') or '').strip()}
            for kind, names in known.items():
                section[kind] = list(s.get(kind) or [])
                for n in section[kind]:
                    if n not in names:
                        why = ' (it is drawn in its Godley table)' if n in self.stocks else ''
                        raise MkyError(f"canvas section '{section['title']}': {n!r} is not one of the model's {kind}{why}")
                    if (kind, n) in taken:
                        raise MkyError(f"canvas: {n!r} is in two sections")
                    taken[kind, n] = len(self.sections)
            self.sections.append(section)
        rest = {'title': 'Other' if self.sections else '', 'note': '',
                **{k: [n for n in seq if (k, n) not in taken] for k, seq in
                   (('equations', list(self.nodes)), ('tables', [t['name'] for t in self.tables]), ('plots', [p['title'] for p in self.plots]))}}
        if any(rest[k] for k in known) or not self.sections:
            self.sections.append(rest)
        self.section_of = {n: i for i, s in enumerate(self.sections) for n in s['equations']}
        self.chains = self.spec.get('chain_config') or {}
        self.links = self.connect(self.chains.get('default') or 'planar')

    def connect(self, name):
        """The named way of joining equations, as {equation: the equation it is drawn into}."""
        named = self.chains.get('named_configurations') or {}
        key = str(name)
        key = key[7:] if key.startswith('author_') and key[7:] in named else key
        if key in named:
            return self._authored(key, named[key])
        if key == 'planar':
            return {}
        if key == 'min_trees':
            return self._grow(None)
        if key == 'balanced':
            options = [self._grow(k) for k in range(1, self.longest(self._grow(None)) + 1)]
            return min(options, key=lambda x: (len(self.nodes) - len(x)) * (2 + self.longest(x)), default={})
        kind, _, k = key.rpartition('_')
        if kind == 'depth' and k.isdigit():
            return self._grow(int(k))
        if kind == 'way' and k.isdigit():
            return self._way(int(k))
        raise MkyError(f"chain_config: no configuration named {key!r}; use planar, balanced, min_trees, depth_N, way_N"
                       + ''.join(f', {n}' for n in named))

    def _authored(self, key, config):
        alias = {str(d[k]): d.get('state_for') or d.get('stock') for d in self.spec.get('derivatives') or [] for k in ('name', 'symbol') if d.get(k)}
        wanted = [pair for path in config.get('chains') or [] for pair in zip(path, path[1:])]
        for a, b in (config.get('equation_chains') or {}).items():
            b = b.get('chains_to') if isinstance(b, dict) else b
            b = b if isinstance(b, list) else [b] if b else []
            wanted += [(a, x) for x in b]
        links = {}
        for a, b in wanted:
            a, b = alias.get(a, a), alias.get(b, b)
            for n in (a, b):
                if n not in self.info:
                    raise MkyError(f'chain {key}: {n!r} is not defined')
            if links.get(a) == b:
                continue
            why = (f'{a} is already drawn into {links[a]}' if a in links else
                   f'{a} is a parameter' if a in self.params else
                   next((f'{n} is drawn in its Godley table' for n in (a, b) if n in self.stocks), None) or
                   ('' if b in self.nodes[a] else f'the formula of {b} does not use {a}'))
            if why:
                self.warnings.append(f'chain {key}: {a} -> {b} left out, because {why}')
                continue
            links[a] = b
            if self._loops(links, a):
                raise MkyError(f'chain {key}: {a} -> {b} closes a loop; leave one link out')
        return links

    @staticmethod
    def _loops(links, start):
        n, seen = links.get(start), {start}
        while n is not None and n not in seen:
            seen.add(n)
            n = links.get(n)
        return n is not None

    def _grow(self, limit):
        """Fewest trees in which no chain has more than limit links (None: no limit). Stays inside sections."""
        uses = {n: [t for t in ts if self.section_of[t] == self.section_of[n]] for n, ts in self.nodes.items()}
        feeds = {n: [m for m in uses if n in uses[m]] for n in uses}
        left, links, place = dict.fromkeys(uses), {}, {n: i for i, n in enumerate(uses)}

        def reach(n):
            seen, todo = {n}, [n]
            while todo:
                for t in uses[todo.pop()]:
                    if t in left and t not in seen:
                        seen.add(t)
                        todo.append(t)
            return len(seen)
        while left:
            ends = [n for n in left if not any(t in left for t in uses[n])]
            root = ends[-1] if ends else min(left, key=lambda n: (reach(n), n not in self.states, place[n]))
            level, depth = [root], 0
            del left[root]
            while level and (limit is None or depth < limit):
                following = []
                for n in level:
                    for m in feeds[n]:
                        if m in left:
                            links[m] = n
                            del left[m]
                            following.append(m)
                level, depth = following, depth + 1
        return links

    def ways(self):
        """How many combinations of links exist, counting those that would close a loop."""
        return math.prod(1 + len(t) for t in self.nodes.values())

    def _way(self, k):
        """Combination k of every possible choice; way_0 joins nothing."""
        if k >= self.ways():
            raise MkyError(f'chain_config: way_{k} does not exist; the last is way_{self.ways() - 1}')
        links, rest = {}, k
        for n, t in self.nodes.items():
            rest, pick = divmod(rest, 1 + len(t))
            if pick:
                links[n] = t[pick - 1]
        if any(self._loops(links, n) for n in links):
            raise MkyError(f'chain_config: way_{k} closes a loop, so it cannot be drawn')
        return links

    def longest(self, links):
        def up(n):
            return 1 + up(links[n]) if n in links else 0
        return max((up(n) for n in links), default=0)

    # feedback loops -------------------------------------------------------
    def all_loops(self):
        """
        The shortest loop through each link of the model, as lists of names. Ties go to the model's own order.
        Every loop passes through a stock. Solver steps are passed through only where one variable is solved for exactly.
        """
        hidden = self.whole | {n for c in self.solved if not c['exact'] or len(c['by']) > 1 for n in c['steps']}
        body = {n: a for n, a in {**{n: self.rate(n) for n in self.states}, **self.eqs}.items() if n not in hidden}
        feeds = {n: [] for n in body}
        for n, a in body.items():
            for m in dict.fromkeys(names_in(a)):
                if m in feeds and m != n:
                    feeds[m].append(n)
        place, found = {n: i for i, n in enumerate(body)}, {}
        for a in feeds:
            for b in feeds[a]:
                came, todo = {b: None}, [b]
                for n in todo:
                    if n == a:
                        break
                    for m in feeds[n]:
                        if m not in came:
                            came[m] = n
                            todo.append(m)
                if a in came:
                    path = [a]
                    while path[-1] != b:
                        path.append(came[path[-1]])
                    path.reverse()
                    k = path.index(min(path, key=place.get))
                    found[tuple(path[k:] + path[:k])] = True
        return [list(x) for x in found]

    def drawn_loops(self, found):
        """
        The loops worth drawing, as [(loop, the names worked out on it)]: the one with most equations first, then
        any that adds an integral or two equations. Each equation is worked out once, and tables work out their own stocks.
        """
        done, out, place = set(), [], {n: i for i, n in enumerate([*self.states, *self.eqs])}
        while True:
            best = None
            for loop in found:
                new = [n for n in loop if n not in self.stocks and n not in done]
                own = [n for n in new if n not in self.added]
                if len(own) < 2 and not any(n in self.states for n in own):
                    continue
                gaps = sum(n not in new and loop[i - 1] in new for i, n in enumerate(loop))
                key = (-len(new), gaps, len(loop), [place[n] for n in loop])
                if best is None or key < best[0]:
                    best = key, loop, set(new)
            if best is None:
                return out
            out.append(best[1:])
            done |= best[2]

    def loop_kind(self, loop):
        """Whether a rise anywhere on a loop comes back as a further rise or as a fall, at the opening values."""
        env = self.start()
        for n in self.order:
            try:
                env[n] = self.calculate(n, env)
            except (ArithmeticError, ValueError, TypeError, NotImplementedError):
                env[n] = math.nan
        sign = 1
        for a, b in zip(loop, loop[1:] + loop[:1]):
            f, h = self.eqs.get(b) or self.rate(b), 1e-6 * max(1, abs(env[a]))
            try:
                up = evaluate(f, {**env, a: env[a] + h}) - evaluate(f, {**env, a: env[a] - h})
            except (ArithmeticError, ValueError, TypeError, NotImplementedError):
                up = 0
            if not abs(up) > 1e-14:
                return 'no effect at the start'
            sign *= 1 if up > 0 else -1
        return 'reinforcing' if sign > 0 else 'balancing'

    def beside_loops(self):
        """Short equations with one use, drawn straight into the loop that uses them. As {equation: where it is used}."""
        on = {n: self.loop_home(new) for _, new in self.loops for n in new}
        links, size = {}, {}
        for n in reversed(self.order):
            uses = self.nodes[n]
            if n in on or len(uses) != 1 or on.get(uses[0]) != self.section_of[n]:
                continue
            size[n] = len(list(names_in(self.eqs[n]))) + size.get(uses[0], 0)
            if size[n] <= 4:
                links[n], on[n] = uses[0], self.section_of[n]
        return links

    def loop_home(self, new):
        """The section a loop is drawn in: the one that lists most of its equations."""
        homes = [self.section_of[n] for n in new]
        return min(set(homes), key=lambda k: (-homes.count(k), k))


def parts(a):
    """The formulas directly inside a formula."""
    if a[0] in ('var', 'num', 'const', 'time', 'data'):
        return []

    def walk(x):
        if isinstance(x, tuple) and x:
            return [x] if isinstance(x[0], str) else [y for z in x for y in walk(z)]
        return []
    return [y for x in a[1:] for y in walk(x)]


def minsky_unit(unit):
    """A unit Minsky can read, such as $/year or kg m^2/s. Pure numbers have none."""
    u = str(unit or '').strip()
    if u.lower() in ('dimensionless', 'fraction', 'ratio', 'percent', 'share', 'index', 'none', '1', '%'):
        return ''
    word = r'(?:1|[^\W\d]\w*(?:\^-?\d+)?|[$€£¥]\w*(?:\^-?\d+)?)'
    return u if re.fullmatch(rf'{word}(?: {word})*(?:/{word}(?: {word})*)?', u) else ''


def hex_colour(rgb):
    return '#' + ''.join(f'{round(255 * v):02x}' for v in rgb)


def brief(a):
    s = show(a)
    return s if len(s) < 120 else s[:117] + '...'


def _is_number(s):
    try:
        float(s)
        return True
    except ValueError:
        return False


def linear(a):
    """Split into (coefficient, term) pairs: -2*x + y -> [(-2, x), (1, y)]."""
    if a[0] == 'num' and a[1] == 0:
        return []
    if a[0] == 'sum':
        return [p for x in a[1] for p in linear(x)] + [(-k, x) for y in a[2] for k, x in linear(y)]
    if a[0] == 'prod':
        k = math.prod(x[1] for x in a[1] if x[0] == 'num')
        rest = tuple(x for x in a[1] if x[0] != 'num')
        if len(rest) < len(a[1]) and rest:
            return [(k * c, x) for c, x in linear(ratio(rest, a[2]))] if k else []
        if not a[2] and len(rest) == 1:
            return linear(rest[0])
    return [(1, a)]


def _counted(a):
    """linear(a) with equal terms added up, so that the order of rows does not matter."""
    out = {}
    for k, x in linear(a):
        out[x] = out.get(x, 0) + k
    return [(x, k) for x, k in out.items() if k]


def data_points(d, files):
    source, name = d.get('source') or {}, d.get('name')
    if source.get('inline'):
        pts = source['inline'].items()
    elif source.get('csv'):
        c = source['csv']
        if c.get('path') not in files:
            raise MkyError(f"data source {name}: pass the text of {c.get('path')} as files={{path: text}}")
        rows = list(csv.DictReader(io.StringIO(files[c['path']])))
        for key in ('time_column', 'value_column'):
            if not rows or c.get(key) not in rows[0]:
                raise MkyError(f"data source {name}: {key} {c.get(key)!r} is not a column of {c['path']}")
        rows = [q for q in rows if (q[c['value_column']] or '').strip()]
        mode = str(c.get('time_mode', 'number')).lower()
        try:
            times = {'number': lambda: [float(q[c['time_column']]) for q in rows],
                     'index': lambda: [i * float(c.get('time_unit', 1)) for i in range(len(rows))],
                     'normalized': lambda: [i / max(1, len(rows) - 1) for i in range(len(rows))],
                     'year_frac': lambda: [year_fraction(q[c['time_column']], c.get('time_format', '%Y-%m-%d')) for q in rows],
                     }[mode]()
            pts = list(zip(times, (float(q[c['value_column']]) for q in rows)))
        except KeyError:
            raise MkyError(f"data source {name}: time_mode is {mode!r}; use number, index, normalized or year_frac") from None
        except ValueError as e:
            raise MkyError(f'data source {name}: {e}') from None
    else:
        raise MkyError(f'data source {name} needs source.inline ({{time: value}}) or source.csv')
    pts = tuple(sorted((float(t), float(v)) for t, v in pts))
    if not pts:
        raise MkyError(f'data source {name} has no points')
    return pts


def year_fraction(text, form):
    d = datetime.datetime.strptime(text.strip(), form)
    return d.year + (d.timetuple().tm_yday - 1) / 365


# ── Discrete time and data ──────────────────────────────────────────────────
# Minsky holds parameters, stocks and equations. Lowering writes everything else out in those terms:
#   a lag          a small stock that takes the value of its variable once per period
#   data           a parameter holding the whole series, read at the current period by gather
#   an estimate    ordinary equations, from the means and covariances of the series
#   a circle       equations that depend on each other in one period, solved by further equations
# Minsky calculates whatever feeds a Godley table first, and that pass does not look inside operations on
# series. A series held in an ordinary variable is therefore read there one step late. Every expression on
# series written here uses only stored data, parameters and stocks, never another variable.

SPREAD, ROUNDS = 1e-4, 4                                                # trial step and rounds for circles that are not linear
SERIES_AXIS = 'period'
SMOOTH_ON_SERIES = {'ln', 'exp', 'sqrt', 'pow', 'abs'}


def V(n):
    return ('var', n)


def N(x):
    return ('num', float(x))


def F(op, *args):
    return ('fn', op, args)


def plus(over, under=()):
    """A sum without its zeros."""
    p, m = [x for x in over if x != N(0)], [x for x in under if x != N(0)]
    return total(p, m) if p or m else N(0)


def times(over, under=()):
    """A product without its ones; zero if any factor is."""
    if N(0) in over:
        return N(0)
    o, u = [x for x in over if x != N(1)], [x for x in under if x != N(1)]
    return ratio(o, u) if o or u else N(1)


def rewrite(a, f):
    """Replace every node for which f gives something other than None."""
    new = f(a)
    return new if new is not None else tuple(_rewrite(x, f) if isinstance(x, tuple) else x for x in a)


def _rewrite(x, f):
    return rewrite(x, f) if x and isinstance(x[0], str) else tuple(_rewrite(y, f) for y in x)


def uses(a):
    """Every variable in a formula with its lag: X + X(-1) -> [('X', 0), ('X', 1)]."""
    if a[0] in ('var', 'lag'):
        return [(a[1], a[2] if a[0] == 'lag' else 0)]
    return [n for x in parts(a) for n in uses(x)]


def mentions(a, kinds):
    return a[0] in kinds or any(mentions(x, kinds) for x in parts(a))


def earlier(a, k):
    """The same formula k periods earlier."""
    def f(x):
        if x[0] in ('observed', 'fitted'):
            raise MkyError('d() and dlog() take only variables')
        return ('lag', x[1], k + (x[2] if x[0] == 'lag' else 0)) if x[0] in ('var', 'lag') else None
    return rewrite(a, f)


def undelta(a):
    return rewrite(a, lambda x: total((undelta(x[1]),), (earlier(undelta(x[1]), 1),)) if x[0] == 'delta' else None)


def repeat(spec):
    """Write anything containing {name} once per label of for_each."""
    for name, labels in (spec.get('for_each') or {}).items() if isinstance(spec, dict) else ():
        tag = '{' + str(name) + '}'

        def fill(x, label):
            if isinstance(x, str):
                return x.replace(tag, str(label))
            if isinstance(x, dict):
                return {fill(k, label): fill(v, label) for k, v in x.items()}
            return [fill(v, label) for v in x] if isinstance(x, list) else x

        def tagged(x):
            return any(isinstance(y, str) and tag in y for y in ([x] if isinstance(x, str) else x.values() if isinstance(x, dict) else
                                                                 x if isinstance(x, list) else ()))

        def each(x):
            if isinstance(x, dict):
                return {k2: v2 for k, v in x.items() for k2, v2 in
                        ([(fill(k, c), fill(v, c)) for c in labels] if isinstance(k, str) and tag in k else [(k, each(v))])}
            if isinstance(x, list):
                return [z for y in x for z in ([fill(y, c) for c in labels] if tagged(y) else [each(y)])]
            return x
        spec = each({k: v for k, v in spec.items() if k != 'for_each'})
    return spec


def month_number(label):
    """1990, 1990Q2, 1990M07, 1990-07 or 1990-07-31, as months since year 0."""
    m = re.fullmatch(r'(\d{4})(?:-?([QqMm-])(\d{1,2})(?:-\d{1,2})?)?', label.strip())
    k = int(m[3]) if m and m[3] else 1
    if not m or not 1 <= k <= (4 if (m[2] or '') in 'Qq' and m[2] else 12):
        raise MkyError(f'data: cannot read period {label!r}; write 1990, 1990Q1, 1990M01 or 1990-01-31')
    return int(m[1]) * 12 + (k - 1) * (3 if (m[2] or '') in ('Q', 'q') else 1)


def components(body):
    """Groups of equations that depend on each other, in calculation order (Tarjan)."""
    needs = {n: list(dict.fromkeys(m for m in names_in(a) if m in body)) for n, a in body.items()}
    return _groups(needs)


def _groups(needs):
    index, low, stack, on, out = {}, {}, [], set(), []

    def visit(n):
        index[n] = low[n] = len(index)
        stack.append(n)
        on.add(n)
        for m in needs[n]:
            if m not in index:
                visit(m)
                low[n] = min(low[n], low[m])
            elif m in on:
                low[n] = min(low[n], index[m])
        if low[n] == index[n]:
            group = []
            while not group or group[-1] != n:
                group.append(stack.pop())
                on.discard(group[-1])
            out.append(group[::-1])
    for n in needs:
        if n not in index:
            visit(n)
    return out


def affine(a, moving):
    """True when a formula is certainly a straight line in the moving variables."""
    if not moving & set(names_in(a)) or a[0] == 'var':
        return True
    if a[0] == 'sum':
        return all(affine(x, moving) for x in (*a[1], *a[2]))
    return (a[0] == 'prod' and not any(moving & set(names_in(x)) for x in a[2])
            and sum(bool(moving & set(names_in(x))) for x in a[1]) == 1 and all(affine(x, moving) for x in a[1]))


def slope(a, change):
    """How much a straight-line formula moves when each variable in change moves by the formula given there."""
    if a[0] == 'var':
        return change.get(a[1], N(0))
    if a[0] == 'sum':
        return plus([slope(x, change) for x in a[1]], [slope(x, change) for x in a[2]])
    if a[0] == 'prod':
        for i, x in enumerate(a[1]):
            if set(change) & set(names_in(x)):
                return times((*a[1][:i], slope(x, change), *a[1][i + 1:]), a[2])
    return N(0)


def tidy(a):
    """Drop zeros and ones from sums and products."""
    if a[0] == 'sum':
        return plus([tidy(x) for x in a[1]], [tidy(x) for x in a[2]])
    return times([tidy(x) for x in a[1]], a[2]) if a[0] == 'prod' else a


class Lowering:
    def __init__(self, spec, files):
        self.spec, self.files, self.discrete = spec, files, spec.get('type') == 'discrete'
        self.params = {n: dict(d) for n, d in entries('parameters', spec)}
        self.states = {n: dict(d) for n, d in entries('state_variables', spec)}
        given = dict(entries('equations', spec))
        self.before = {n: float(d['initial']) for n, d in given.items() if d.get('initial') is not None}
        self.info = {n: {k: v for k, v in d.items() if k not in ('formula', 'value', 'initial')} for n, d in given.items()}
        data, wanted = spec.get('data') or {}, spec.get('estimates') or {}
        names = data.get('series') or []
        self.taken = {*self.params, *self.states, *given}
        self.names = {*self.taken, *names, *(b for d in wanted.values() for b in d.get('x') or {})}
        for n, d in given.items():
            if 'formula' not in d and 'value' not in d:
                raise MkyError(f'equation {n} has no formula')
        self.eqs = {n: self.parse(f'equation {n}', d.get('formula', d.get('value'))) for n, d in given.items()}
        self.rates, self.aka = {}, {}
        for d in spec.get('derivatives') or []:
            n = d.get('state_for') or d.get('stock')
            if n in self.rates:
                raise MkyError(f'{n} has two derivatives')
            if n not in self.states:
                raise MkyError(f"derivative {d.get('name')}: state_for is {n!r}, which is not a state variable")
            self.rates[n] = self.parse(f'derivative of {n}', d['formula'])
            self.aka[n] = {k: v for k, v in d.items() if k not in ('stock', 'godley')}
        if self.discrete and spec.get('data_sources'):
            raise MkyError('data_sources are read in continuous time; in a discrete model use data, or Piecewise with t')
        self.clock = identifier('clock', self.names)
        self.sections = {'Data': [], 'Estimation': [], 'Timing': [], 'Solver': []}
        self.out, self.solved, self.fits = {}, [], {}
        self.load(data, names)
        self.estimate(wanted)
        self.tables()
        limit = sys.getrecursionlimit()
        sys.setrecursionlimit(max(limit, 5000 + 20 * len(self.eqs)))
        self.model()
        sys.setrecursionlimit(limit)

    def parse(self, where, text):
        try:
            return Parser(text, self.names).parse()
        except MkyError as e:
            raise MkyError(f'{where}: {e}') from None

    def put(self, name, formula, section, tip=''):
        self.free(name)
        self.out[name] = formula
        self.sections[section].append(name)
        self.info[name] = {'description': tip} if tip else {}
        return V(name)

    def free(self, name):
        if name in self.out or name in self.taken or name in self.params or name in self.states:
            raise MkyError(f'{name} is a name the compiler needs for itself; rename yours')

    # data -----------------------------------------------------------------
    def load(self, data, names):
        sample = self.spec.get('sample') or {}
        self.labels, self.series, self.stores, self.start, self.freq = [], {}, {}, 0, sample.get('frequency') or 1
        self.t0 = float((self.spec.get('simulation') or {}).get('t0') or 0)
        if not data:
            if sample.get('start') is not None:
                self.t0 = month_number(str(sample['start'])) / 12
            return
        if data.get('file') not in self.files:
            raise MkyError(f"data: pass the text of {data.get('file')} as files={{path: text}}")
        head, *rows = [r for r in csv.reader(io.StringIO(self.files[data['file']])) if any(x.strip() for x in r)] or [[]]
        self.labels = [r[0].strip() for r in rows]
        months = [month_number(x) for x in self.labels]
        if len(months) < 2:
            raise MkyError(f"data: {data['file']} needs a header and at least two periods")
        self.gap = months[1] - months[0]
        late = next((self.labels[i] for i in range(1, len(months)) if months[i] - months[i - 1] != self.gap), None)
        if late or self.gap not in (1, 3, 6, 12):
            raise MkyError(f"data: periods must follow each other, one per month, quarter, half year or year; look at {late or self.labels[1]}")
        self.freq = 12 // self.gap
        if sample.get('frequency') not in (None, self.freq):
            raise MkyError(f"sample: frequency is {sample['frequency']}, but {data['file']} has {self.freq} periods a year")
        self.periods = [m // self.gap for m in months]
        self.years = [p * self.gap / 12 for p in self.periods]
        picks = dict(names) if isinstance(names, dict) else {n: n for n in names or head[1:]}
        self.names |= set(picks)
        for n, column in picks.items():
            if column not in head[1:]:
                raise MkyError(f"data: {data['file']} has no column {column!r}")
            k = head.index(column, 1)
            try:
                self.series[n] = [float(r[k]) if len(r) > k and r[k].strip() else math.nan for r in rows]
            except ValueError as e:
                raise MkyError(f'data: column {column}: {e}') from None
        self.start = self.find(sample['start'], 'sample.start') if sample.get('start') is not None else 0
        self.end = self.find(sample['end'], 'sample.end') if sample.get('end') is not None else len(self.labels) - 1
        self.t0 = self.years[self.start]

    def find(self, label, where):
        label = str(label)
        p = self.labels.index(label) if label in self.labels else None
        if p is None:
            wanted = month_number(label) // self.gap
            p = self.periods.index(wanted) if wanted in self.periods else None
        if p is None:
            raise MkyError(f'{where}: {label} is not in the data, which run from {self.labels[0]} to {self.labels[-1]}')
        return p

    def store(self, name, values, tip, skip=0):
        """A series kept in the file, without its first skip periods."""
        self.free(name)
        self.params[name] = {'series': dict(zip(self.labels[skip:], (None if v != v else v for v in values[skip:]))), 'description': tip}
        return V(name)

    def stored(self, n):
        """The history of n as stored data. Identities such as GDP are worked out from their parts here."""
        if not self.labels:
            raise MkyError(f'observed({n}) needs a data section')
        if n not in self.stores:
            tip = f'{n} from data' + (f': {show(self.eqs[n])}' if n in self.eqs and n not in self.series else '')
            self.stores[n] = self.store(n + '_obs', [self.past(n, i) for i in range(len(self.labels))], tip)
        return self.stores[n]

    def recorded(self, n, seen=()):
        """True when the data give a history for n, directly or through an identity."""
        if n in self.series or n in self.params or n in ('t', 'time') and n not in self.names:
            return bool(self.labels)
        return n in self.eqs and n not in seen and all(self.recorded(m, (*seen, n)) for m, _ in uses(self.eqs[n])) \
            and not mentions(self.eqs[n], ('observed', 'fitted'))

    def past(self, n, i):
        """The observed value of n in period i, missing where the data do not reach."""
        if i < 0:
            return math.nan
        if n in self.series:
            return self.series[n][i]
        if n in ('t', 'time') and n not in self.names:
            return self.years[i]
        if not self.recorded(n):
            raise MkyError(f'{n} has no data, and its equation is not an identity between series that do')
        return self.at(self.eqs[n], i)

    def at(self, a, i):
        """A formula in the observed values of period i."""
        env = {n: float(d.get('default', d.get('value', 0)) or 0) for n, d in self.params.items()}
        a = rewrite(undelta(a), lambda x: None if x[0] not in ('var', 'lag') or x[0] == 'var' and x[1] in env else
                    V(x[1]) if x[1] in env else N(self.past(x[1], i - (x[2] if x[0] == 'lag' else 0))))
        try:
            return float(value(a, env))
        except (ArithmeticError, ValueError, TypeError):
            return math.nan

    def history(self, a):
        """A formula over whole series, in Minsky's own operations. Returns it and the leading periods it loses."""
        lost = [0]

        def f(x):
            if x[0] in ('if', 'observed', 'fitted') or x[0] == 'fn' and x[1] not in SMOOTH_ON_SERIES:
                raise MkyError(f'cannot apply {show(x)} to a whole series; give it an equation of its own and use its name')
            if x[0] == 'delta':
                inner, k = self.history(x[1])
                lost[0] = max(lost[0], k + 1)
                return F('difference', inner)
            if x[0] in ('var', 'lag'):
                if x[1] in self.params:
                    return V(x[1])
                base, k = self.stored(x[1]), x[2] if x[0] == 'lag' else 0
                for _ in range(k):                                      # X less its own change is X one period earlier
                    base = total((base,), (F('difference', base),))
                lost[0] = max(lost[0], k)
                return base
        return rewrite(a, f), lost[0]

    # estimation -----------------------------------------------------------
    def estimate(self, wanted):
        for e, d in wanted.items():
            where = f'estimate {e}'
            if not self.labels:
                raise MkyError(f'{where} needs data')
            if not isinstance(d, dict) or 'y' not in d or not d.get('x'):
                raise MkyError(f'{where} needs y, and x as {{coefficient: regressor}}')
            y, xs = self.parse(where, d['y']), {b: self.parse(where, x) for b, x in d['x'].items()}
            const, slopes = [b for b, x in xs.items() if x == N(1)], [b for b, x in xs.items() if x != N(1)]
            if len(const) != 1 or not slopes:
                raise MkyError(f'{where} needs one constant, written as 1, and at least one regressor')
            c, columns_ = const[0], {'y': y, **{b: xs[b] for b in slopes}}
            for b, a in columns_.items():
                if all(n in self.params for n, _ in uses(a)):
                    raise MkyError(f"{where}: {show(a)} is the same in every period")
            seen = {b: [self.at(a, i) for i in range(len(self.labels))] for b, a in columns_.items()}
            full = [i for i in range(len(self.labels)) if all(math.isfinite(v[i]) for v in seen.values())]
            if not full:
                raise MkyError(f'{where}: no period has data for every term')
            i, j = (self.find(d[k], f'{where}, {k}') if d.get(k) is not None else z for k, z in (('from', full[0]), ('to', full[-1])))
            missing = next(((self.labels[k], show(columns_[b])) for k in range(i, j + 1) for b in columns_ if not math.isfinite(seen[b][k])), None)
            if missing:
                raise MkyError(f'{where}: {missing[1]} has no value in {missing[0]}')
            if j - i + 1 <= len(xs):
                raise MkyError(f'{where}: {j - i + 1} periods are too few for {len(xs)} coefficients')
            self.check_independent(where, {b: seen[b][i:j + 1] for b in slopes}, xs)
            try:
                whole = {b: self.history(a) for b, a in columns_.items()}
            except MkyError as problem:
                raise MkyError(f'{where}: {problem}') from None
            lost = max(k for _, k in whole.values())
            self.fits[e] = {'x': xs, 'const': c, 'slopes': slopes, 'whole': whole, 'last': full[-1]}
            self.least_squares(e, self.fits[e], lost, i, j)
        if self.fits:
            self.params.setdefault('use_residuals', {'default': 0, 'range': [0, 1],
                                   'description': '1 adds the estimated residuals back, so the model reproduces history'})

    def check_independent(self, where, columns_, xs):
        rest = {b: [v - sum(x) / len(x) for v in x] for b, x in columns_.items()}
        done = []
        for b, x in rest.items():
            size = sum(v * v for v in x)
            for q in done:
                k = sum(v * w for v, w in zip(x, q)) / sum(w * w for w in q)
                x = [v - k * w for v, w in zip(x, q)]
            if sum(v * v for v in x) <= 1e-12 * size or not size:
                raise MkyError(f'{where}: {show(xs[b])} is constant or a combination of the other regressors, so {b} cannot be estimated')
            done.append(x)

    def least_squares(self, e, fit, lost, i, j):
        put = lambda name, a, tip='': self.put(name, a, 'Estimation', tip and f'{e}: {tip}')
        xs, c, slopes = fit['x'], fit['const'], fit['slopes']
        # every column is multiplied by this one, so that all have the same periods, as covariance requires
        use = self.store(e + '_in', [1.0 if i <= k <= j else math.nan for k in range(len(self.labels))],
                         f'{e}: 1 from {self.labels[i]} to {self.labels[j]}, the estimation sample', lost)
        cols = {b: ratio((a, use), ()) for b, (a, _) in fit['whole'].items()}
        n = put(e + '_n', F('sum', use), 'observations')
        mean = {b: put(f'{e}_{b}_mean', F('mean', v)) for b, v in cols.items()}
        # sweeping the covariance matrix gives the slopes, their covariance and the residual variance
        order = [*slopes, 'y']
        S = {(p, q): put(f'{e}_s_{p}_{q}', F('covariance', cols[p], cols[q])) for a, p in enumerate(order) for q in order[a:]}
        at = lambda M, p, q: M[p, q] if (p, q) in M else M[q, p]
        syy = S['y', 'y']
        for r, k in enumerate(slopes, 1):
            pivot, new = at(S, k, k), {}
            for p, q in S:
                if p == q == k:
                    a = ratio((N(-1),), (pivot,))
                elif k in (p, q):
                    a = ratio((at(S, p, q),), (pivot,))
                else:
                    a = total((at(S, p, q),), (ratio((at(S, p, k), at(S, q, k)), (pivot,)),))
                new[p, q] = put(f'{e}_w{r}_{p}_{q}', a)
            S = new
        for b in slopes:
            put(b, at(S, b, 'y'), f'coefficient on {show(xs[b])}')
        put(c, total((mean['y'],), tuple(ratio((V(b), mean[b]), ()) for b in slopes)), 'constant')
        less_one = total((n,), (N(1),))
        s2 = put(e + '_s2', ratio((S['y', 'y'], less_one), (total((n,), (N(len(xs)),)),)), 'residual variance')
        scale = ratio((s2,), (less_one,))
        for b in slopes:
            put(b + '_se', F('sqrt', ratio((N(-1), S[b, b], scale), ())), f'standard error of {b}')
        lever = total(tuple(ratio((N(-1), at(S, p, q), mean[p], mean[q]), ()) for p in slopes for q in slopes), ())
        put(c + '_se', F('sqrt', total((ratio((s2,), (n,)), ratio((lever, scale), ())), ())), f'standard error of {c}')
        for b in xs:
            put(b + '_t', ratio((V(b),), (V(b + '_se'),)), f't-statistic of {b}')
        put(e + '_R2', total((N(1),), (ratio((S['y', 'y'],), (syy,)),)), 'R-squared')
        inside = put(e + '_e', total((cols['y'],), (V(c), *(ratio((V(b), cols[b]), ()) for b in slopes))), 'residual in the sample')
        step = put(e + '_de', F('difference', inside))
        put(e + '_DW', ratio((F('sum', F('pow', step, N(2))),), (F('sum', F('pow', inside, N(2))),)), 'Durbin-Watson')

    # the model itself -----------------------------------------------------
    def tables(self):
        """Every table with its cells parsed, transactions written under derivatives included."""
        block = self.spec.get('godley_tables') or {}
        self.books = [dict(t) for t in (block.get('tables') or [] if block.get('enabled', True) else [])]
        by_name = {t['name']: t for t in self.books}
        self.net = {}
        for t in self.books:
            t['flows'] = [dict(f) for f in t.get('flows') or []]
            for key in (*CLASSES.values(), 'equity_column'):
                for col in ([t[key]] if key == 'equity_column' else t[key]) if t.get(key) else []:
                    col = col['name'] if isinstance(col, dict) else col
                    self.states.setdefault(col, {})
                    self.net.setdefault(col, (t['name'], []))
        for d in self.spec.get('derivatives') or [] if self.books else []:
            for g in d.get('godley') or []:
                if g.get('table') not in by_name:
                    raise MkyError(f"derivative of {d.get('state_for')}: no Godley table named {g.get('table')!r}")
                for x in g.get('transactions') or []:
                    sign = '-' if x.get('sign') == '-' else ''
                    by_name[g['table']]['flows'].append({'label': x.get('label') or '',
                                                         'entries': {d.get('state_for') or d.get('stock'): f"{sign}({x['term']})"}})
        for t in self.books:
            for f in t['flows']:
                where = f"Godley table {t['name']}, {f.get('label') or f.get('name') or 'a flow'}"
                f['entries'] = {c: self.parse(where, x) for c, x in (f.get('entries') or {}).items()}
                for c, a in f['entries'].items():
                    if c in self.net and self.net[c][0] == t['name']:
                        self.net[c][1].append(a)

    def now(self):
        """Periods since the start, as something that may appear among series."""
        if self.discrete:
            self.ticking = True
            return V(self.clock)
        return times((plus((('time',),), (N(self.t0),)), N(self.freq)))

    def date(self, back=0):
        """t itself, a number of periods back."""
        if not self.discrete:
            return ('time',)
        return plus((times((self.now(),), (N(self.freq),)), N(self.t0)), (N(back / self.freq),))

    def look(self, name, series, lost, tip, hold=None):
        """A series in the current period; one that lost its first periods starts that much later. hold is the last period to read."""
        if name not in self.out:
            now = self.now() if hold is None else F('min', self.now(), N(hold - self.start))
            self.put(name, F('gather', series, plus((now, N(max(0, self.start - lost))), (N(max(0, lost - self.start)),))), 'Data', tip)
        return V(name)

    def fitted(self, e):
        if e not in self.fits:
            raise MkyError(f'fitted({e}): there is no estimate called {e}')
        fit = self.fits[e]
        if e + '_residual' not in self.out:
            now = {b: self.look(f'{e}_{b}_now', a, k, f'{b} of {e} in the data', fit['last']) for b, (a, k) in fit['whole'].items()}
            residual = self.put(e + '_residual', total((now['y'],), (V(fit['const']), *(ratio((V(b), now[b]), ()) for b in fit['slopes']))),
                                'Data', f'Residual of {e} in the current period; after the data end, the last one')
            # Minsky's switch passes on a missing value even from the side it does not choose, hence hold above
            within = F('and_', compare('>', V('use_residuals'), N(0.5)), compare('<=', self.now(), N(fit['last'] - self.start + 1e-6)))
            self.put(e + '_add', ('if', ((within, residual),), N(0)), 'Data',
                     f'Residual added to {e}: only while use_residuals is 1 and the data last')
        return total((V(fit['const']), *(ratio((V(b), self.clean(fit['x'][b])), ()) for b in fit['slopes']), V(e + '_add')), ())

    def clean(self, a):
        """A formula in names that Minsky can hold."""
        def f(x):
            if x[0] == 'delta':
                return self.clean(undelta(x))
            if x[0] == 'fitted':
                return self.fitted(x[1])
            if x[0] == 'observed':
                return self.look(x[1] + '_data', self.stored(x[1]), 0, f'{x[1]} in the data')
            if x[:2] == ('fn', 'differentiate') and self.discrete:
                raise MkyError('Diff is a rate of change in continuous time; in a discrete model write d(X)')
            if x[0] not in ('var', 'lag'):
                return None
            n, k = x[1], x[2] if x[0] == 'lag' else 0
            if n in ('t', 'time') and n not in self.names:
                return self.date(k)
            if n in self.params:
                return V(n)
            if k and not self.discrete:
                raise MkyError(f'{n}(-{k}) is a lag; set type: discrete to use lags')
            if n in self.states:
                return self.lag(n, k) if k else V(self.closing(n)) if self.discrete else None
            if k and n not in self.eqs and n not in self.out:
                raise MkyError(f'{n}(-{k}) is used, but {n} is not defined')
            return self.lag(n, k) if k else None
        return rewrite(a, f)

    def cleaned(self, where, a):
        try:
            return self.clean(a)
        except MkyError as e:
            raise MkyError(f'{where}: {e}') from None

    def closing(self, n):
        self.closed.setdefault(n + '_end', n)
        return n + '_end'

    def lag(self, n, k):
        if k == 1 and n in self.states:
            return V(n)                                                 # Minsky shows a stock's opening balance
        if k == 1 and n in self.closed:
            return V(self.closed[n])
        if f'{n}_lag{k}' not in self.lagged:
            self.lagged[f'{n}_lag{k}'] = (n, k)
            if k > 1:
                self.lag(n, k - 1)
        return V(f'{n}_lag{k}')

    def model(self):
        self.lagged, self.closed, self.guessed, self.from_data, self.ticking = {}, {}, set(), set(), False
        body = {n: self.cleaned(f'equation {n}', a) for n, a in self.eqs.items()}
        rates = {n: self.cleaned(f'derivative of {n}', a) for n, a in self.rates.items()}
        for t in self.books:
            for f in t['flows']:
                f['entries'] = {c: self.cleaned(f"Godley table {t['name']}, {f.get('label') or 'a flow'}", a) for c, a in f['entries'].items()}
        while self.closed.keys() - body.keys():                         # a closing balance may need further ones
            for name in [n for n in self.closed if n not in body]:
                self.free(name)
                n = self.closed[name]
                change = plus(self.net[n][1]) if n in self.net else self.rates.get(n)
                if change is None:
                    raise MkyError(f'state variable {n} has no derivative and is in no Godley table')
                body[name] = plus((V(n), self.clean(change)))
                self.sections['Timing'].append(name)
                self.info[name] = {'description': f'{n} at the end of the period'}
        if self.discrete:
            self.solve(body)
        else:
            self.out.update(body)
        self.open_stocks()
        for name, (n, k) in list(self.lagged.items()):
            self.free(name)
            before = self.lag(n, k - 1) if k > 1 else V(n)
            rates[name] = total((before,), (V(name),))
            self.states[name] = {'initial': self.opening(n, k), 'description': f'{n}, {k} period{"s" * (k > 1)} earlier'}
            self.sections['Timing'].append(name)
        for n in self.guessed:
            if not self.states[self.closed.get(n) or n + '_lag1']['initial']:
                raise MkyError(f'{n} depends on itself within the period, and finding it takes a starting value: set initial on equation {n}')
        if self.ticking:
            self.states[self.clock] = {'initial': 0, 'description': 'Periods since the start'}
            rates[self.clock] = N(1)
            self.sections['Timing'].append(self.clock)
        self.derivatives = [{**self.aka.get(n, {}), 'state_for': n, 'formula': show(a)} for n, a in rates.items()]

    def before_start(self, n, k):
        v = self.past(n, self.start - k)
        if not math.isfinite(v):
            raise MkyError(f'{n} is needed {k} period{"s" * (k > 1)} before {self.labels[self.start]}, where the data have no value; '
                           + ('start the sample later or give its initial value' if n not in self.eqs else f'start the sample later or set initial on {n}'))
        return v

    def opening(self, n, k):
        """What a lag holds before the first period."""
        if n in self.states:
            return self.before_start(n, k) if n in self.from_data else self.states[n]['initial']
        if n in self.before:
            return self.before[n]
        if self.recorded(n):
            return self.before_start(n, k)
        if self.labels:
            raise MkyError(f'{n}(-{k}) needs a value before the first period, and {n} has no data: set initial on equation {n}')
        return 0.0

    def open_stocks(self):
        known = {n: float(d.get('default', d.get('value', 0)) or 0) for n, d in self.params.items() if 'series' not in d}
        busy = []

        def settle(n):
            if n in known:
                return
            if n in busy:
                raise MkyError(f'initial values depend on each other: {" -> ".join(busy[busy.index(n):] + [n])}')
            busy.append(n)
            d = self.states[n]
            v = d.get('initial', d.get('value', 0))
            if v == 'data':
                self.from_data.add(n)
                v = self.before_start(n, 1)
            elif isinstance(v, str) and not _is_number(v) and v not in self.params:
                a = self.parse(f'initial value of {n}', v)
                for m, k in uses(a):
                    if k or m not in known and m not in self.states:
                        raise MkyError(f'initial value of {n} is {v!r}, but {m} is not a parameter or a stock')
                    settle(m)
                v = value(a, known)
            d['initial'] = v
            known[n] = known[v] if isinstance(v, str) and v in known else float(v or 0)
            busy.pop()
        for n in self.states:
            settle(n)

    # equations that depend on each other ----------------------------------
    def has_start(self, n):
        return n in self.before and self.before[n] != 0 or n not in self.closed and self.recorded(n)

    def tears(self, group, body):
        """The fewest variables that, once known, leave the rest calculable in order."""
        needs = {n: [m for m in dict.fromkeys(names_in(body[n])) if m in group] for n in group}
        busy = sorted(group, key=lambda n: (not self.has_start(n), -sum(n in v for v in needs.values()), n))

        def ordered(out):
            found = _groups({n: [m for m in v if m not in out] for n, v in needs.items() if n not in out})
            return None if any(len(g) > 1 or g[0] in needs[g[0]] for g in found) else [n for g in found for n in g]
        for k in range(1, len(busy) + 1):
            if math.comb(len(busy), k) > 3000:
                break
            for pick in itertools.combinations(busy, k):
                order = ordered(pick)
                if order is not None:
                    return list(pick), order
        pick = []
        while True:                                                     # too many to try them all: take the busiest each time
            found = next((g for g in _groups({n: [m for m in v if m not in pick] for n, v in needs.items() if n not in pick})
                          if len(g) > 1 or g[0] in needs[g[0]]), None)
            if found is None:
                return pick, ordered(pick)
            pick.append(next(n for n in busy if n in found))

    def solve(self, body):
        for group in components(body):
            if len(group) == 1 and group[0] not in names_in(body[group[0]]):
                self.out[group[0]] = body[group[0]]
                continue
            tears, order = self.tears(group, body)
            linear = all(affine(body[n], set(group)) for n in group)
            put = lambda name, a, tip='': self.put(name, a, 'Solver', tip)
            before = len(self.sections['Solver'])
            guess = [N(0)] * len(tears)
            if not linear:
                guess = [self.lag(n, 1) for n in tears]
                self.guessed |= {*tears}

            def trial(tag, values):
                """The whole circle worked out from trial values. Returns what each trial variable then comes to."""
                known = dict(zip(tears, values))

                def work(n):
                    return tidy(substitute(body[n], lambda m: known.get(m, V(m))))
                for n in order:
                    a = work(n)
                    known[n] = a if a[0] == 'num' else put(f'{n}_{tag}', a, f'{n} at trial values of {", ".join(tears)}')
                return [put(f'{n}_{tag}', work(n), f'{n} implied by the trial values') for n in tears]
            for r in range(1, 2 if linear else ROUNDS + 1):
                base = trial(f'{r}a' if not linear else 'at0', guess)
                M = [[None] * len(tears) for _ in tears]
                for j, t in enumerate(tears):
                    if linear:
                        change = {n: N(0) for n in group}
                        change[t] = N(1)
                        for n in order:
                            a = slope(body[n], change)
                            change[n] = a if a[0] == 'num' else put(f'{n}_per_{t}', a, f'Change in {n} per unit of {t}')
                        moved_ = [slope(body[n], change) for n in tears]
                    else:
                        other = put(f'{t}_{r}_try', ratio((guess[j], N(1 + SPREAD)), ()), f'A nearby trial value of {t}')
                        there = trial(f'{r}{"bcdefghijklmnopqrstuvwxyz"[j] if j < 25 else f"x{j}"}', [*guess[:j], other, *guess[j + 1:]])
                        moved_ = [ratio((total((a,), (b,)),), (total((other,), (guess[j],)),)) for a, b in zip(there, base)]
                    for i, a in enumerate(moved_):
                        gap = N((i == j) - a[1]) if a[0] == 'num' else plus((N(i == j),), (a,))
                        if i == j and gap == N(0):
                            raise MkyError(f"algebraic loop: {', '.join(group)} only depend on each other, so no single answer exists")
                        M[i][j] = gap if gap[0] == 'num' else put(f'{tears[i]}_{r}_{t}_gap' if len(tears) > 1 else f'{t}_{r}_slope', gap,
                                                                  f'Change in the error of {tears[i]} per unit of {t}')
                right = [plus((a,), (g,)) for a, g in zip(base, guess)]
                for k in range(len(tears)):                             # elimination, then substitution back
                    for i in range(k + 1, len(tears)):
                        if M[i][k] == N(0):
                            continue
                        f = put(f'{tears[i]}_{r}_{tears[k]}_factor', times((M[i][k],), (M[k][k],)))
                        for j in range(k + 1, len(tears)):
                            if M[k][j] != N(0):
                                M[i][j] = put(f'{tears[i]}_{r}_{tears[j]}_gap{k + 2}', plus((M[i][j],), (times((f, M[k][j])),)))
                        right[i] = put(f'{tears[i]}_{r}_right{k + 2}', plus((right[i],), (times((f, right[k])),)))
                step = [None] * len(tears)
                for i in reversed(range(len(tears))):
                    a = times((plus((right[i],), [times((M[i][j], step[j])) for j in range(i + 1, len(tears))]),), (M[i][i],))
                    step[i] = put(f'{tears[i]}_{r}_step', a, f'Correction to {tears[i]}') if len(tears) > 1 else a
                last = linear or r == ROUNDS
                guess = [plus((g, s)) if last else put(f'{n}_{r}', plus((g, s)), f'Improved value of {n}') for n, g, s in zip(tears, guess, step)]
            self.out.update(zip(tears, guess))
            self.out.update({n: body[n] for n in order})
            for n in tears:
                put(f'{n}_gap', total((V(n),), (body[n],)), f'Should be zero: {n} less its own equation')
            self.solved.append({'circle': [n for n in group if n in self.eqs] or group, 'by': tears, 'exact': linear,
                                'steps': self.sections['Solver'][before:]})

    # result ---------------------------------------------------------------
    def result(self):
        s = {k: v for k, v in self.spec.items() if k not in ('data', 'sample', 'estimates')}
        s['type'] = 'stepped' if self.discrete else 'continuous'
        s['parameters'], s['state_variables'], s['derivatives'] = self.params, self.states, self.derivatives
        s['equations'] = {n: {**self.info.get(n, {}), 'formula': show(a)} for n, a in self.out.items()}
        for t in self.books:
            t['flows'] = [{**f, 'entries': {c: show(a) for c, a in f['entries'].items()}} for f in t['flows']]
        if self.books:
            s['godley_tables'] = {'tables': self.books}
        sim = dict(self.spec.get('simulation') or {})
        sim['t0'] = self.t0
        if self.labels and sim.get('tmax') is None:
            sim['tmax'] = self.years[self.end]
        if self.discrete:
            sim['step_max'] = 1 / self.freq
        s['simulation'] = sim
        notes = {'Data': 'Series stored in this file, and their value in the current period.',
                 'Estimation': 'Least squares, worked out from the stored series when the model starts.',
                 'Timing': 'Values from earlier periods, closing balances and the clock.',
                 'Solver': 'Finds the values that satisfy equations which depend on each other in the same period.'}
        made = [{'title': k, 'note': notes[k], 'equations': v} for k, v in self.sections.items() if v]
        if made:
            canvas_ = dict(self.spec.get('canvas') or {})
            own = [dict(x) for x in canvas_.get('sections') or []]
            things = {'equations': [n for n in (*self.out, *self.rates) if n not in self.net],
                      'tables': [t['name'] for t in self.books],
                      'plots': [str(w.get('title') or '') for w in (self.spec.get('minsky_plots') or {}).get('widgets') or []]}
            rest = {k: [n for n in v if not any(n in (x.get(k) or []) for x in (*own, *made))] for k, v in things.items()}
            if any(rest.values()):
                own.append({'title': 'Other' if own else 'Model', **rest})
            s['canvas'] = {**canvas_, 'sections': own + made}
        return s


def lower(spec, files=None):
    """
    Write a model's lags, data, estimates and simultaneous equations out as plain parameters, stocks and
    equations. A discrete model comes back as type stepped, in which a stock's name means its opening balance.
    """
    return _lower(repeat(spec), files)[0]


def _lower(spec, files):
    params, states = (dict(entries(k, spec)) for k in ('parameters', 'state_variables'))
    formulas = any(isinstance(d.get('initial'), str) and not _is_number(d['initial']) and d['initial'] not in params for d in states.values())
    if spec.get('type') != 'discrete' and not formulas and not any(spec.get(k) for k in ('data', 'sample', 'estimates')):
        return spec, None
    low = Lowering(spec, files or {})
    return low.result(), low


# Series are held as {period: number} while evaluating.

def on_series(f, *xs):
    """Apply f period by period, over the periods that every series has."""
    rows = [x for x in xs if isinstance(x, dict)]
    if not rows:
        return f(*xs)

    def one(k):
        try:
            return f(*(x[k] if isinstance(x, dict) else x for x in xs))
        except (ArithmeticError, ValueError):
            return math.nan
    return {k: one(k) for k in rows[0] if all(k in r for r in rows)}


def _present(x):
    return [v for v in x.values() if v == v]


def _covariance(x, y):
    both = [(x[k], y[k]) for k in x if k in y and x[k] == x[k] and y[k] == y[k]]
    mx, my = (math.fsum(v) / len(both) for v in zip(*both))
    return math.fsum((a - mx) * (b - my) for a, b in both) / (len(both) - 1)


def _gather(x, at):
    v = list(x.values())
    at = round(at) if math.isfinite(at) and abs(at - round(at)) < 1e-9 else at
    if not 0 <= at <= len(v) - 1:
        return math.nan
    i = int(at)
    return v[i] if at == i else v[i] + (v[i + 1] - v[i]) * (at - i)


def _difference(x):
    keys = list(x)
    return {k: x[k] - x[j] for j, k in zip(keys, keys[1:])}


ON_SERIES = {'sum': lambda x: math.fsum(_present(x)), 'mean': lambda x: math.fsum(_present(x)) / len(_present(x)),
             'covariance': _covariance, 'gather': _gather, 'difference': _difference}
TO_NUMBER = {'sum', 'product', 'infimum', 'supremum', 'any', 'all', 'infIndex', 'supIndex', 'size', 'mean', 'median', 'stdDev', 'moment',
             'covariance', 'correlation', 'innerProduct'}


def evaluate(a, env):
    """value(), for formulas in which some names hold a series."""
    if a[0] == 'sum':
        n = len(a[1])
        return on_series(lambda *v: sum(v[:n]) - sum(v[n:]), *(evaluate(x, env) for x in (*a[1], *a[2])))
    if a[0] == 'prod':
        n = len(a[1])
        return on_series(lambda *v: math.prod(v[:n]) / math.prod(v[n:]), *(evaluate(x, env) for x in (*a[1], *a[2])))
    if a[0] == 'if':
        return next((evaluate(v, env) for c, v in a[1] if evaluate(c, env) >= 1), None) \
            if any(evaluate(c, env) >= 1 for c, _ in a[1]) else evaluate(a[2], env)
    if a[0] == 'fn':
        xs = [evaluate(x, env) for x in a[2]]
        if a[1] in ON_SERIES and isinstance(xs[0], dict):
            return ON_SERIES[a[1]](*xs)
        if a[1] not in MATH:
            raise NotImplementedError(a[1])
        return on_series(MATH[a[1]], *xs)
    return value(a, env)


def pack_series(series):
    """A series in the binary form Minsky keeps in <tensorData>."""
    text = lambda s: struct.pack('<Q', len(s.encode())) + s.encode()
    raw = struct.pack(f'<Q{len(series)}d', len(series), *(math.nan if v is None else v for _, v in series))
    raw += struct.pack('<QQ', 0, 1)                                     # every value present; one axis
    raw += text(SERIES_AXIS) + struct.pack('<i', 0) + text('') + struct.pack('<Q', len(series)) + b''.join(text(k) for k, _ in series)
    packed = zlib.compress(raw, 9)
    return base64.a85encode(packed + b'\0' * (-len(packed) % 4)).decode().replace('z', '!!!!!').replace(']', '~')


def unpack_series(text):
    """The reverse, or None for anything other than one axis of named periods."""
    try:
        raw = zlib.decompressobj().decompress(base64.a85decode(re.sub(r'\s', '', text).replace('~', ']')))
        at = [0]

        def take(form):
            got = struct.unpack_from('<' + form, raw, at[0])
            at[0] += struct.calcsize('<' + form)
            return got

        def word():
            n, = take('Q')
            at[0] += n
            return raw[at[0] - n:at[0]].decode()
        n, = take('Q')
        values = take(f'{n}d')
        if take('QQ') != (0, 1):
            return None
        word()
        if take('i') != (0,):
            return None
        word()
        labels = [word() for _ in range(take('Q')[0])]
        return dict(zip(labels, (None if v != v else v for v in values))) if len(set(labels)) == n else None
    except (ValueError, struct.error, zlib.error):
        return None


# Keys that mean something here, then keys other tools read from the same file.
_DOC = 'description short_description detailed_description minsky_name unit category source'
KEYS = {k: (set(a.split()), set(b.split())) for k, (a, b) in {
    '': ('name type description author metadata parameters state_variables equations derivatives data_sources '
         'algebraic_variables godley_tables minsky_plots chain_config canvas simulation notes unsupported '
         'data sample estimates for_each ' + ' '.join(ABOUT),
         'plots layout mode simulation_config presets default_plot estimator_config dsl_emit_order experiments'),
    'parameters': (_DOC + ' default value range series', 'type label symbol'),
    'state_variables': (_DOC + ' initial value', 'label symbol'),
    'equations': (_DOC + ' formula value initial', 'label symbol'),
    'data': ('file series', 'description source'),
    'sample': ('start end frequency', ''),
    'estimate': ('y x from to', 'description'),
    'algebraic_variables': (_DOC, 'label symbol'),
    'derivatives': ('state_for stock formula godley', 'name symbol ' + _DOC),
    'data_sources': ('name target ' + _DOC, ''),
    'godley table': ('name display_name flows asset_columns liability_columns equity_column equity_columns other_columns',
                     'description label'),
    'godley flow': ('name label entries', 'description'),
    'godley block': ('table transactions', 'asset_class'),
    'transaction': ('term label sign', 'description'),
    'plot': ('title ports width height options ' + ' '.join(PLOT_OPTIONS), 'id column row order description'),
    'plot options': (' '.join(PLOT_OPTIONS), 'autoscale'),
    'pen': ('variable label color width dash pen', ''),
    'chain_config': ('default named_configurations', 'architecture author chains'),
    'chain': ('label description equation_chains chains', ''),
    'canvas': ('tables plots spacing arrange columns bookmarks loops sections', ''),
    'section': ('title note equations tables plots', ''),
    'simulation': (' '.join(SIM_DEFAULT), 'mode gs_max_iter gs_relax'),
}.items()}


def unused_keys(spec):
    """Warnings for keys nothing reads: usually a misspelling."""
    out = []

    def look(where, kind, d):
        if isinstance(d, dict):
            used, others = KEYS[kind]
            for k in d:
                if k not in used and k not in others and d[k] is None:
                    out.append(f'{where}{k!r} is the end of a text cut off at a comma; put the whole text in quotes')
                elif k not in used and k not in others:
                    near = difflib.get_close_matches(str(k), used, 1)
                    out.append(f"{where}{k!r} is not used" + (f' (did you mean {near[0]}?)' if near else ''))

    for k in spec:
        if str(k).startswith('tensor'):
            raise MkyError(f'{k}: array models are not supported')
    look('', '', spec)
    for section in ('parameters', 'state_variables', 'equations', 'algebraic_variables'):
        for n, d in entries(section, spec):
            look(f'{section}.{n}: ', section, d)
    for d in spec.get('data_sources') or []:
        look(f"data source {d.get('name')}: ", 'data_sources', d)
    for t in (spec.get('godley_tables') or {}).get('tables') or []:
        look(f"Godley table {t.get('name')}: ", 'godley table', t)
        for f in t.get('flows') or []:
            look(f"Godley table {t.get('name')}, flow {f.get('label') or f.get('name')}: ", 'godley flow', f)
    for d in spec.get('derivatives') or []:
        where = f"derivative of {d.get('state_for') or d.get('stock')}: "
        look(where, 'derivatives', d)
        for g in d.get('godley') or []:
            look(where, 'godley block', g)
            for x in g.get('transactions') or []:
                look(where, 'transaction', x)
    for w in (spec.get('minsky_plots') or {}).get('widgets') or []:
        look(f"plot {w.get('title')!r}: ", 'plot', w)
        look(f"plot {w.get('title')!r}: ", 'plot options', w.get('options'))
        for p in [p for k in ('y_left', 'y_right') for p in (w.get('ports') or {}).get(k) or []]:
            look(f"plot {w.get('title')!r}: ", 'pen', p)
    look('chain_config: ', 'chain_config', spec.get('chain_config'))
    for n, c in ((spec.get('chain_config') or {}).get('named_configurations') or {}).items():
        look(f'chain {n}: ', 'chain', c)
    look('canvas: ', 'canvas', spec.get('canvas'))
    for c in (spec.get('canvas') or {}).get('sections') or []:
        look(f"canvas section {c.get('title')!r}: ", 'section', c)
    look('simulation: ', 'simulation', spec.get('simulation'))
    look('data: ', 'data', spec.get('data'))
    look('sample: ', 'sample', spec.get('sample'))
    for n, d in (spec.get('estimates') or {}).items():
        look(f'estimate {n}: ', 'estimate', d)
    return out


# ── XML ─────────────────────────────────────────────────────────────────────

NAMESPACE = 'http://minsky.sf.net/minsky'


def parse_xml(text):
    """Minsky writes non-ASCII text one signed byte at a time (&#-30;&#-109;...), which XML parsers refuse."""
    if isinstance(text, bytes):
        text = text.decode('utf-8', 'surrogateescape')
    text = re.sub(r'(?:&#0*-\d+;)+',
                  lambda m: bytes(256 - int(n) for n in re.findall(r'-(\d+)', m.group())).decode('utf-8', 'replace'), text)
    text = re.sub(r'&#0*(?:[0-8]|1[124-9]|2\d|3[01]);', '', text)
    try:
        root = ET.fromstring(text.strip())
    except ET.ParseError as e:
        raise MkyError(f'not readable as XML: {e}') from None
    for e in root.iter():
        e.tag = e.tag.split('}')[-1]
    version = root.findtext('schemaVersion')
    if root.tag != 'Minsky' or version not in ('2', '3'):
        raise MkyError(f'schema version {version or "0"} is too old; open and save it once in Minsky 2.19 or later')
    return root


def write_xml(root):
    def esc(s):
        s = s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
        return re.sub(r'[ \t\r\n"\']', lambda m: f'&#{ord(m.group()):04d};', s)    # Minsky misreads bare quotes

    out = []

    def walk(e, depth):
        pad, attrs = ' ' * depth, f' xmlns="{NAMESPACE}"' if depth == 0 else ''
        if len(e):
            out.append(f'{pad}<{e.tag}{attrs}>')
            for c in e:
                walk(c, depth + 1)
            out.append(f'{pad}</{e.tag}>')
        else:
            text = e.text or ''
            out.append(f"{pad}<{e.tag}{attrs}>{esc(text) if text.strip() or e.tag == 'string' else ''}</{e.tag}>")
    walk(root, 0)
    return '\n'.join(out) + '\n'


def put(parent, tag, content=None):
    e = ET.SubElement(parent, tag)
    if isinstance(content, bool):
        e.text = 'true' if content else 'false'
    elif isinstance(content, (int, float)):
        e.text = 'NaN' if content != content else ('INF' if content > 0 else '-INF') if math.isinf(content) else number(content)
    elif content is not None:
        e.text = str(content)
    return e


def fill(parent, tag, item_tag, contents):
    e = put(parent, tag)
    for c in contents:
        put(e, item_tag, c)
    return e


def replace(item, tag, content):
    """Set a child's text, keeping its place."""
    new, old = put(item, tag, content), item.find(tag)
    if old is not new:
        old.text = new.text
        item.remove(new)


# ── Layout ──────────────────────────────────────────────────────────────────
# Sizes are estimates of what Minsky draws, on the generous side.

ROW, GAP_X, GAP_Y = 40, 45, 34
SPACING = {'compact': 0.75, 'normal': 1, 'wide': 1.4}


def text_width(s):
    return 9 * len(re.sub(r'[\\{}_^]', '', re.sub(r'\\[A-Za-z]+', 'x', s))) + 26


class Node:
    """An icon in an equation tree. inputs: (port, Node), top to bottom."""

    def __init__(self, kind, width, inputs=(), **data):
        self.kind, self.width, self.inputs, self.data = kind, width, list(inputs), data


class Block:
    """Things that are placed together: a drawing function and the space it needs."""

    def __init__(self, width, height, draw):
        self.width, self.height, self.draw = width, height, draw


class Drawer:
    def __init__(self, model, next_id=0, label=None):
        self.m, self.next_id = model, next_id
        self.items, self.wires, self.described = [], [], set()
        self.links, self.pending, self.filled = {}, set(), set()
        self.label = label or (lambda n: model.info[n]['label'])

    def new_id(self):
        self.next_id += 1
        return self.next_id - 1

    # items ----------------------------------------------------------------
    def item(self, kind, x, y, ports, width=0, height=0):
        """ports: a count, or ids to reuse."""
        e = ET.Element('Item')
        put(e, 'id', self.new_id())
        put(e, 'type', kind)
        put(e, 'x', round(x, 1))
        put(e, 'y', round(y, 1))
        put(e, 'scaleFactor', 1)
        put(e, 'rotation', 0)
        put(e, 'width', width)
        put(e, 'height', height)
        ids = [self.new_id() for _ in range(ports)] if isinstance(ports, int) else ports
        fill(e, 'ports', 'int', ids)
        put(e, 'bookmark', False)
        self.items.append(e)
        return e, ids

    def wire(self, a, b, tip=''):
        w = ET.Element('Wire')
        if tip:
            put(w, 'tooltip', tip)
        put(w, 'id', self.new_id())
        put(w, 'from', a)
        put(w, 'to', b)
        self.wires.append(w)

    def variable(self, n, x, y, ports=None, describe=False):
        m = self.m
        kind = ('parameter' if n in m.params else 'stock' if n in m.stocks else 'integral' if n in m.states else 'flow')
        e, ids = self.item(f'Variable:{kind}', x, y, ports or {'parameter': 1, 'stock': 1}.get(kind, 2))
        put(e, 'name', self.label(n))
        if n in m.params and 'series' in m.params[n]:
            if n not in self.filled:
                self.filled.add(n)
                put(e, 'tensorData', pack_series(m.params[n]['series']))
        elif n in m.params:
            put(e, 'init', number(m.params[n]['value']))
            slider(e, m.params[n])
        elif n in m.states:
            v = m.states[n]
            put(e, 'init', self.label(v) if isinstance(v, str) else number(v))
        if (describe or n not in m.eqs) and n not in self.described:
            self.described.add(n)
            for tag, key in (('detailedText', 'text'), ('tooltip', 'tip')):
                if m.info[n][key]:
                    put(e, tag, m.info[n][key])
            if m.sim['check_units'] and m.info[n]['unit'] and n not in m.eqs:      # Minsky works out the units of flows itself
                put(e, 'units', m.info[n]['unit'])
        return e, ids

    # equation trees -------------------------------------------------------
    def tree(self, a):
        kind = a[0]
        if kind == 'var':
            if a[1] in self.pending:
                self.pending.discard(a[1])
                return self.defined(a[1])
            return Node('var', text_width(self.label(a[1])), name=a[1])
        if kind == 'num':
            return Node('VarConstant', text_width(number(a[1])), init=number(a[1]))
        if kind == 'time':
            return Node('Operation:time', 30)
        if kind == 'const':
            return Node(f'Operation:{a[1]}', 34)
        if kind == 'data':
            return Node('DataOp', text_width(a[1]) + 10, [(1, Node('Operation:time', 30))], name=a[1], points=a[2])
        if kind == 'if':
            result = a[2]
            for cond, val in reversed(a[1]):
                sel = cond if cond[0] == 'fn' and cond[1] in BOOLEAN else compare('>=', cond, ('num', 1.0))
                result = Node('SwitchIcon', 60, [(1, self.tree(sel)), (2, result if isinstance(result, Node) else self.tree(result)),
                                                 (3, self.tree(val))])
            return result
        if kind == 'sum':
            plus, minus = a[1], a[2]
            if not plus and len(minus) == 1:
                return self.binary('multiply', (('num', -1.0),), minus)
            if minus:
                return self.binary('subtract', plus or (('num', 0.0),), minus)
            return self.binary('add', plus[:1], plus[1:])
        if kind == 'prod':
            if a[2]:
                return self.binary('divide', a[1] or (('num', 1.0),), a[2])
            return self.binary('multiply', a[1][:1], a[1][1:])
        op, args = a[1], a[2]
        if len(args) == 1:
            return Node(f'Operation:{op}', 44, [(1, self.tree(args[0]))])
        return self.binary(op, args[:1], args[1:])

    def binary(self, op, first, second):
        """Minsky lets several wires share one port of + - * / min max and or, but not when some carry a series."""
        inner = {'add': 'add', 'subtract': 'add', 'multiply': 'multiply', 'divide': 'multiply'}.get(op)
        if inner and len(first) + len(second) > 2 and any(self.m.is_series(x) for x in (*first, *second)):
            def pairs(xs):
                node = self.tree(xs[0])
                for x in xs[1:]:
                    node = Node(f'Operation:{inner}', 44, [(1, node), (2, self.tree(x))])
                return node
            return Node(f'Operation:{op}', 44, [(1, pairs(first)), (2, pairs(second))])
        return Node(f'Operation:{op}', 44, [(1, self.tree(x)) for x in first] + [(2, self.tree(x)) for x in second])

    def defined(self, n):
        """The tree that calculates n. Equations linked to it are drawn in place, where n first uses them."""
        outer, self.pending = self.pending, {a for a, b in self.links.items() if b == n}
        root = self.tree(self.m.eqs[n] if n in self.m.eqs else self.m.derivs[n])
        self.pending = outer
        integral = n not in self.m.eqs
        return Node('IntOp' if integral else 'def', text_width(self.label(n)) + (45 if integral else 0), [(1, root)], name=n)

    def block(self, root):
        columns, rows = [], [0]

        def place(node, depth):
            while len(columns) <= depth:
                columns.append(0)
            columns[depth] = max(columns[depth], node.width)
            node.depth = depth
            ys = [place(c, depth + 1) for _, c in node.inputs]
            if node.kind == 'SwitchIcon':
                ys = ys[1:]            # level with its cases; the selector comes in from above
            if ys:
                node.y = (ys[0] + ys[-1]) / 2
            else:
                node.y = rows[0] * ROW
                rows[0] += 1
            return node.y
        place(root, 0)
        width = sum(columns) + GAP_X * (len(columns) - 1)
        right = [width - sum(columns[:d]) - GAP_X * d for d in range(len(columns))]

        def draw(x0, y0):
            def emit(node):
                x, y = x0 + right[node.depth] - node.width / 2, y0 + ROW / 2 + node.y
                sources = [(p, emit(c)) for p, c in node.inputs]
                ports = self.icon(node, x, y)
                for p, src in sources:
                    self.wire(src, ports[p])
                return ports[0]
            emit(root)
        return Block(width, rows[0] * ROW, draw)

    def icon(self, node, x, y):
        k, d = node.kind, node.data
        if k in ('var', 'def'):
            return self.variable(d['name'], x, y, describe=k == 'def')[1]
        if k == 'IntOp':
            var, vp = self.variable(d['name'], x + 20, y, describe=True)
            e, ports = self.item('IntOp', x - (node.width - 45) / 2, y, [vp[0], self.new_id(), self.new_id()])
            put(e, 'intVar', var.findtext('id'))
            return ports
        if k == 'VarConstant':
            e, ports = self.item(k, x, y, 1)
            put(e, 'init', d['init'])
            return ports
        if k == 'SwitchIcon':
            return self.item(k, x, y, 4, 32, 32)[1]
        if k == 'DataOp':
            e, ports = self.item(k, x, y, 2)
            put(e, 'name', d['name'])
            points = put(e, 'dataOpData')
            for t, v in d['points']:
                pair = put(points, 'pair')
                put(pair, 'first', t)
                put(pair, 'second', v)
            return ports
        inputs = 0 if not node.inputs else 1 if max(p for p, _ in node.inputs) == 1 else 2
        e, ports = self.item(k, x, y, 1 + inputs)
        if k == 'Operation:difference':
            put(e, 'arg', 1)
        return ports

    # other blocks ---------------------------------------------------------
    def godley(self, t):
        data = godley_cells(self.m, t, self.label)
        widths = [max(len(r[c]) for r in data) * 8 + 24 for c in range(len(data[0]))]
        w, h = max(260, sum(widths) + 50), 26 * len(data) + 70

        def draw(x, y):
            e, _ = self.item('GodleyIcon', x + w / 2, y + h / 2, 0, w, h)
            put(e, 'name', t['title'])
            fill_godley(e, data, t)
            for tag, on in (('editorMode', True), ('buttonDisplay', False), ('variableDisplay', False)):
                put(e, tag, on)
        return Block(w + 20, h + 20, draw)

    def plot(self, p):
        left, right, n = p['left'], p['right'], max(1, len(p['left']), len(p['right']))
        w, h = p['size'][0], max(p['size'][1], 36 * n)
        lw = max([text_width(self.label(v)) for v, *_ in left] or [0])
        rw = max([text_width(self.label(v)) for v, *_ in right] or [0])
        styles = {n * side + i: {'color': hex_colour(PALETTE[(i + side * len(left)) % len(PALETTE)]), **dict(style)}
                  for side, pens in enumerate((left, right)) for i, (_, _, style) in enumerate(pens)}
        x_plot = lw + GAP_X + w / 2

        def draw(x0, y0):
            e, ports = self.item('PlotWidget', x0 + x_plot, y0 + h / 2, 6 + 4 * n, w, h)
            put(e, 'name', p['title'])
            for k, v in {'grid': True, 'legend': 'left', 'plotType': 'line', **p['options']}.items():
                if (k, v) != ('legend', False):         # Minsky shows a legend whenever the tag is present
                    put(e, k, v)
            legend = put(e, 'legendGeometry')
            for k, v in (('legendLeft', .1), ('legendTop', .95), ('legendFontSz', .03)):
                put(legend, k, v)
            palette = put(e, 'palette')
            for i in range(2 * n):
                look, style = styles.get(i, {}), put(palette, 'LineStyle')
                rgb = bytes.fromhex(look.get('color', '#000000')[1:])
                colour = put(style, 'colour')
                for k, v in zip('rgba', (*(round(c / 255, 4) for c in rgb), 1)):
                    put(colour, k, v)
                put(style, 'width', look.get('width', 1))
                put(style, 'dashStyle', look.get('dash', 'solid'))
            for side, pens in enumerate((left, right)):
                for i, (v, tip, _) in enumerate(pens):
                    at = x0 + lw - text_width(self.label(v)) / 2 if side == 0 else x0 + x_plot + w / 2 + GAP_X + text_width(self.label(v)) / 2
                    self.wire(self.variable(v, at, y0 + h * (i + .5) / n)[1][0], ports[6 + side * n + i], tip)
            if p['x']:
                src = self.variable(p['x'], x0 + x_plot, y0 + h + 36)[1][0]
                for side, pens in enumerate((left, right)):
                    for i in range(len(pens)):
                        self.wire(src, ports[6 + (2 + side) * n + i])
        return Block(lw + GAP_X + w + (GAP_X + rw if right else 0), h + (56 if p['x'] else 0), draw)

    def note(self, text, tip='', scale=1):
        lines = text.split('\n')
        w, h = 7 * scale * max(map(len, lines)), 20 * scale * len(lines)

        def draw(x, y):
            e, _ = self.item('Item', x + w / 2, y + h / 2, 0, w, h)
            replace(e, 'scaleFactor', scale)
            put(e, 'detailedText', text)
            if tip:
                put(e, 'tooltip', tip)
        return Block(w, h, draw)

    def definition(self, n):
        return self.block(self.defined(n))


def slider(e, p):
    lo, hi = p['range'] or (min(0, 2 * p['value']), max(0, 2 * p['value']) or 1)
    s = put(e, 'slider')
    for k, v in (('stepRel', False), ('visible', True), ('min', float(lo)), ('max', float(hi)), ('step', (float(hi) - float(lo)) / 100)):
        put(s, k, v)


def godley_cells(m, t, label):
    def cell(k, flow):
        return '' if not k else {1: '', -1: '-'}.get(k, number(k)) + label(flow)

    def opening(v):
        return label(v) if isinstance(v, str) else number(v)
    cols = [c for c, _ in t['cols']]
    flows = {}
    for name, flow in t['rows']:
        flows.setdefault(name, []).append(flow)
    rows = [[f'{name} ({label(flow)})'.strip() if len(flows[name]) > 1 else name or label(flow)] + [cell(row.get(c), flow) for c in cols]
            for (name, flow), row in t['rows'].items()]
    return [['Flows / Stock Vars'] + [label(c) for c in cols], ['Initial Conditions'] + [opening(m.states[c]) for c in cols]] + rows


def fill_godley(e, data, t):
    for tag in ('data', 'assetClasses'):
        for old in e.findall(tag):
            e.remove(old)
    d = put(e, 'data')
    for row in data:
        fill(d, 'vector', 'string', row)
    fill(e, 'assetClasses', 'AssetClass', ['noAssetClass'] + [cls for _, cls in t['cols']])


def shelves(blocks, x0, y0, limit, gap=1.0):
    """Left to right, wrapping at limit. Returns placements and the bottom."""
    out, x, y, tall = [], x0, y0, 0
    for b in blocks:
        if x > x0 and x + b.width > x0 + limit:
            x, y, tall = x0, y + tall + GAP_Y * gap, 0
        out.append((b, x, y))
        x, tall = x + b.width + 2 * GAP_X * gap, max(tall, b.height)
    return out, y + tall


def columns(blocks, x0, y0, shape=1.3, count=None, gap=1.0):
    """Top to bottom in count columns, or as many as bring width/height nearest to shape. Returns placements, right, bottom."""
    best = None
    for k in [count] if count else range(1, min(len(blocks), 12) + 1):
        goal = max(sum(b.height + GAP_Y * gap for b in blocks) / k, max((b.height for b in blocks), default=0))
        out, x, y, wide, bottom = [], x0, y0, 0, y0
        for b in blocks:
            if y > y0 and y + b.height > y0 + goal + ROW:
                x, y, wide = x + wide + 2 * GAP_X * gap, y0, 0
            out.append((b, x, y))
            y, wide = y + b.height + GAP_Y * gap, max(wide, b.width)
            bottom = max(bottom, y)
        score = abs(math.log(max(1, x + wide - x0) / max(1, bottom - y0) / shape))
        if best is None or score < best[0] - 1e-9:
            best = (score, out, x + wide, bottom)
    return best[1:] if best else ([], x0, y0)


def extent(placed):
    return max((x + b.width for b, x, _ in placed), default=0), max((y + b.height for b, _, y in placed), default=0)


def moved(placed, dx, dy):
    return [(b, x + dx, y + dy) for b, x, y in placed]


def arrange(d, section, links, rings=()):
    """One section, laid out from (0, 0): its loops and equations in the middle, tables and plots on the sides asked for."""
    m, c = d.m, d.m.canvas
    gap = SPACING[c['spacing']]
    roots = [n for n in section['equations'] if n not in links]
    feeds = set(links.values())
    joined, single = [d.definition(n) for n in roots if n in feeds], [d.definition(n) for n in roots if n not in feeds]
    joined.sort(key=lambda b: -b.width * b.height)
    if joined:
        body = columns(joined, 0, 0, 1.6, c['columns'], gap)[0]
        w, h = extent(body)
        rest, below = shelves(single, 0, 0, max(w, 900), gap)
        body += moved(rest, 0, h + 1.5 * GAP_Y * gap)
    else:
        body = columns(single, 0, 0, 1.3, c['columns'], gap)[0]
    if rings:
        top, low = shelves(rings, 0, 0, max(1100, *(b.width for b in rings)), 1.4 * gap)
        body = top + moved(body, 0, low + 2 * GAP_Y * gap)
    by_name = {t['name']: t for t in m.tables}
    tables = [d.godley(by_name[n]) for n in section['tables']]
    plots = [d.plot(p) for p in m.plots if p['title'] in section['plots']]
    for side, blocks, shape in ((c['plots'], plots, 0.6), (c['tables'], tables, 0.6)):
        if not blocks:
            continue
        w, h = extent(body)
        if side in ('top', 'bottom'):
            row, bottom = shelves(blocks, 0, 0, max(w, 1200 if body else 2400), gap)
            body = row + moved(body, 0, bottom + 2 * GAP_Y * gap) if side == 'top' and body else \
                body + moved(row, 0, h + 2 * GAP_Y * gap if body else 0)
        else:
            stack = columns(blocks, 0, 0, shape if body else 1.3, None if h < 900 or len(blocks) > 4 else 1, gap)[0]
            step = 2.5 * GAP_X * gap
            body = moved(stack, w + step if body else 0, 0) if side == 'right' and not body else \
                body + moved(stack, w + step, 0) if side == 'right' else stack + moved(body, extent(stack)[0] + step, 0)
    return body


# ── Feedback loops ──────────────────────────────────────────────────────────
# A loop runs left to right along the top and back along the bottom. Icons on the way back are turned
# round, and Minsky keeps their text upright. Port positions here were measured in Minsky 3.34.2.

LANE, BRANCH, REACH, LINK, CORNER = 46, 36, 52, 34, 62    # distance and row height of side inputs, their run-up, gap between icons, end curves
SWAPS = ('Operation:add', 'Operation:multiply', 'Operation:min', 'Operation:max')      # x op y is y op x
LOOP_TIP = 'Feedback loop'


LETTERS = {c: w for w, cs in {4: 'fijlt', 5: 'I', 6: 'rsz', 7: 'cekvxyJ1', 9: 'LTYZ', 10: 'ABEFPRVX', 11: 'wCKN', 12: 'mDGHOQU', 13: 'MW'}.items() for c in cs}
LETTERS.update({'\\' + g: w for w, gs in {4: 'iota', 7: 'tau', 8: 'chi lambda nu xi zeta', 10: 'alpha Gamma', 11: 'omega phi Delta Sigma Upsilon Xi',
                                          12: 'psi Lambda Omega', 13: 'Phi Psi Theta', 14: 'Pi', 16: 'epsilon'}.items() for g in gs.split()})


def shown_width(label):
    """The width of a variable's box in Minsky, letter by letter."""
    low, deep, width = False, 0, 24
    for c in re.findall(r'\\[A-Za-z]+|\\.|.', label):
        if c in '_^':
            low = True
        elif c == '{':
            deep += 1
        elif c == '}':
            deep -= 1
            low = low and deep > 0
        else:
            width += LETTERS.get(c, 9 if len(c) > 2 else 8) * (0.86 if low else 1)
            low = low and deep > 0
    return width


class Icon:
    """An icon on or beside a loop, and where its wires meet it. way is 1 pointing right, -1 pointing left."""

    def __init__(self, d, node, way, x=0.0, y=0.0):
        k, self.node, self.way, self.x, self.y = node.kind, node, way, x, y
        self.half = 0
        if k in ('var', 'def', 'IntOp'):
            self.half = shown_width(d.label(node.data['name'])) / 2
        elif k == 'VarConstant':
            v = abs(float(node.data['init']))
            self.half = 16 if not v or 0.1 <= v < 1000 else 18 if 1000 <= v < 1e4 else 20 if 0.01 <= v < 0.1 else 24 if 0.001 <= v < 0.01 else 33
        elif k == 'DataOp':
            self.half = 5 * len(node.data['name']) + 14
        self.back, self.front = (10, 24 + 2 * self.half) if k == 'IntOp' else (26, 26) if k == 'SwitchIcon' else (self.half,) * 2 if self.half else (10, 14)
        self.tall = 24 if k == 'SwitchIcon' else 14

    def out(self):
        """((x, y), direction) of the wire that leaves."""
        k = self.node.kind
        return (self.x + self.way * (22 + 2 * self.half if k == 'IntOp' else 16 if k == 'SwitchIcon' else self.half or 12), self.y), (self.way, 0)

    def into(self, port):
        k = self.node.kind
        if k == 'SwitchIcon':
            return ((self.x, self.y - 24), (0, 1)) if port == 1 else ((self.x - 24 * self.way, self.y + (-8 if port == 2 else 8)), (self.way, 0))
        if k == 'def':
            return (self.x + self.way * (2 - self.half), self.y), (self.way, 0)
        single = k == 'DataOp' or k != 'IntOp' and max([p for p, _ in self.node.inputs] or [1]) == 1
        return (self.x - self.way * (self.half if k == 'DataOp' else 8), self.y + (0 if single else -9 if port == 1 else 9)), (self.way, 0)

    def box(self):
        ends = self.x - self.way * self.back, self.x + self.way * self.front
        return min(ends), self.y - self.tall, max(ends), self.y + self.tall

    def draw(self, d, dx, dy):
        before, x, y = len(d.items), self.x + dx, self.y + dy
        if self.node.kind == 'IntOp':
            var, vp = d.variable(self.node.data['name'], x + self.way * (20 + self.half), y, describe=True)
            e, ports = d.item('IntOp', x, y, [vp[0], d.new_id(), d.new_id()])
            put(e, 'intVar', var.findtext('id'))
        else:
            ports = d.icon(self.node, x, y)
        for e in d.items[before:] if self.way < 0 else ():
            replace(e, 'rotation', 180)
        return ports


class Stop:
    """One icon on a loop with the inputs that join it from the side, or a dashed link through a table or another loop."""

    def __init__(self, d, node=None, port=1, side=(), text=''):
        self.d, self.node, self.port, self.side, self.text = d, node, port, list(side), text
        self.back = self.front = 3.3 * len(self.words(1)) + 4
        if node:
            icon = Icon(d, node, 1)
            self.back, self.front = icon.back, icon.front
        self.plans = {way: self.plan(way) for way in (1, -1)}

    def words(self, way):
        return f'- - -  {self.text}  - - - >' if way > 0 else f'< - - -  {self.text}  - - -'

    def plan(self, way):
        """(port the loop enters by, side icons as (node, parent, port, distance back, height), reach back and depth above and below)."""
        port, side = self.port, self.side
        if self.node and self.node.kind in SWAPS and len(side) == 1 and len(self.node.inputs) == 2:
            port, side = (2, [(1, side[0][1])]) if way > 0 else (1, [(2, side[0][1])])       # keeps the middle of the loop clear
        icons, reach, depth = [], {True: 0, False: 0}, {True: 0, False: 0}
        for above in (True, False):
            here = [(p, c) for p, c in side if above == (p == 1 if self.node.kind != 'SwitchIcon' else p < port)]
            if not here:
                continue
            rows, widths, spots = [0], [], []

            def place(node, parent, p, level):
                while len(widths) <= level:
                    widths.append(0)
                icon = Icon(self.d, node, way)
                widths[level] = max(widths[level], icon.back + icon.front)
                spot = [node, parent, p, level, 0]
                spots.append(spot)
                ys = [place(c, node, q, level + 1) for q, c in sorted(node.inputs, key=lambda x: x[0])]
                if node.kind == 'SwitchIcon':
                    rows[0] += 0.4
                    ys = ys[1:]
                spot[4] = (ys[0] + ys[-1]) / 2 if ys else rows[0]
                rows[0] += 0 if ys else 1
                return spot[4]
            for p, c in sorted(here, key=lambda x: x[0]):
                place(c, None, p, 0)
            last = max(s[4] for s in spots)
            icons += [(node, parent, p, REACH + sum(widths[:level]) + 30 * level, -LANE - BRANCH * (last - row) if above else LANE + BRANCH * row)
                      for node, parent, p, level, row in spots]
            reach[above], depth[above] = REACH + sum(widths) + 30 * (len(widths) - 1), LANE + BRANCH * last + 16
        return port, icons, reach, depth


def bend(start, end, ts=None):
    """A wire's handles, so that it leaves and arrives in the directions given; or the points at ts along it. No handles if straight will do."""
    ((x0, y0), (c0, s0)), ((x1, y1), (c1, s1)) = start, end
    dx, dy = x1 - x0, y1 - y0
    far, across = math.hypot(dx, dy), abs(dx * s0 - dy * c0)
    if (c0, s0) == (c1, s1):
        if across < 2:
            return [(x0 + t * dx, y0 + t * dy) for t in ts or ()]
        k0 = k1 = far / 2
    elif c0 == -c1:                                                     # a half turn
        ahead = dx * c0
        k0, k1 = 0.66 * across + max(0, ahead), 0.66 * across + max(0, -ahead)
    else:                                                               # down into the top of a switch
        k0, k1 = 0.55 * abs(dx), 0.55 * abs(dy)
    p = (x0, y0), (x0 + k0 * c0, y0 + k0 * s0), (x1 - k1 * c1, y1 - k1 * s1), (x1, y1)
    ts = ts or ((0.25, 0.5, 0.75) if far > 45 or c0 == -c1 else (0.33, 0.67))
    return [tuple((1 - t) ** 3 * a + 3 * t * (1 - t) ** 2 * b + 3 * t * t * (1 - t) * c + t ** 3 * e for a, b, c, e in zip(*p)) for t in ts]


def stops(d, loop, new, elsewhere):
    """
    The icons along a loop. An equation in new is entered where it uses the one before it. The others are worked
    out in a table or on another loop, so a dashed link names that place and the last of them follows it.
    """
    first = next((i for i, n in enumerate(loop) if n in new and loop[i - 1] not in new), 0)
    loop, out = loop[first:] + loop[:first], []
    for i, n in enumerate(loop):
        before, after = loop[i - 1], loop[(i + 1) % len(loop)]
        if n not in new:
            if before in new or elsewhere[before] != elsewhere[n]:
                out.append(Stop(d, text=elsewhere[n]))
            if after in new or elsewhere[after] != elsewhere[n]:
                out.append(Stop(d, Node('var', 0, name=n)))
            continue
        level = [[d.defined(n)]]
        while not (level[0][-1].kind == 'var' and level[0][-1].data['name'] == before):
            path = level.pop(0)
            level += [path + [c] for _, c in path[-1].inputs]
        path = level[0]                                                 # from n back to the one before, by the shortest way
        for node, source in list(zip(path, path[1:]))[::-1]:
            k = next(i for i, (_, c) in enumerate(node.inputs) if c is source)
            out.append(Stop(d, node, node.inputs[k][0], node.inputs[:k] + node.inputs[k + 1:]))
    return out


def racetrack(d, track):
    """[(stop, x, y, way)] and the middle: the cheapest split into a top and a bottom on which nothing touches."""
    def lane(part, way):
        ends, at, lead, deep = {None: -LINK, True: -1e9, False: -1e9}, [], 0, 0
        for stop in part:
            _, _, reach, depth = stop.plans[way]
            s = max([ends[None] + LINK + stop.back] + [ends[k] + 22 + reach[k] for k in reach if reach[k]])
            for k in reach:
                if reach[k]:
                    ends[k] = s - REACH
                    lead = max(lead, reach[k] - s - (CORNER if k == (way > 0) else 0))        # may hang over the end curve only on the outside
            ends[None] = s + stop.front
            deep = max(deep, depth[way < 0])
            at.append(s)
        return at, ends[None], lead, deep
    joints = {i + k for i, stop in enumerate(track) if stop.text for k in (0, 1)}
    options = []
    for i in range(1, len(track)):
        top, bottom = lane(track[:i], 1), lane(track[i:], -1)
        long = [x[1] + x[2] for x in (top, bottom)]
        width, height = max(*long, 120), max(top[3] + bottom[3] + 40, 2 * CORNER)
        cost = 1.5 * (width + height) + abs(long[0] - long[1]) + 0.9 * abs(width - 1.8 * (height - 2 * CORNER))
        options.append((i in joints, round(cost, 6), i, width, height, top, bottom))         # a dashed link stays level with both its ends
    options.sort(key=lambda o: o[:3])
    best = None
    for grow in range(0, 401, 40):
        for _, _, i, width, height, *lanes in options:
            width, height, out = width + grow, height + grow / 2, []
            for part, way, (at, used, lead, _) in ((track[:i], 1, lanes[0]), (track[i:], -1, lanes[1])):
                spare = (width - lead - used) / (len(part) + 1)
                for k, (s, stop) in enumerate(zip(at, part)):
                    s += lead + spare * (k + 1)
                    out.append((stop, s, 0, 1) if way > 0 else (stop, width - s, height, -1))
            bad = clashes(*loop_icons(d, out))
            if best is None or bad < best[0]:
                best = bad, out, (width / 2, height / 2)
            if not bad:
                return best[1:]
    return best[1:]


def loop_icons(d, placed):
    """Every icon of a loop, its wires as (from, to, port), and the boxes its dashed links fill."""
    icons, wires, texts, main = [], [], [], []
    for stop, x, y, way in placed:
        if stop.text:
            texts.append((x - stop.back, y - 10, x + stop.back, y + 10))
            main.append(None)
            continue
        here, made = Icon(d, stop.node, way, x, y), {}
        for node, parent, port, back, v in stop.plans[way][1]:
            icon = made[id(node)] = Icon(d, node, way, 0, y + v)
            icon.x = x - way * (back + icon.front)
            wires.append((icon, made[id(parent)] if parent else here, port))
        icons += [here, *made.values()]
        main.append(here)
    wires += [(a, b, stop.plans[way][0]) for (stop, _, _, way), a, b in zip(placed, main[-1:] + main[:-1], main) if a and b]
    return icons, wires, texts


def touch(a, b, margin):
    return a[0] - margin < b[2] and b[0] - margin < a[2] and a[1] - margin < b[3] and b[1] - margin < a[3]


def clashes(icons, wires, texts):
    """How many boxes touch each other, or a wire that is not theirs."""
    boxes = [(i, i.box()) for i in icons] + [(None, b) for b in texts]
    bad = sum(touch(p, q, 6) for (_, p), (_, q) in itertools.combinations(boxes, 2))
    for a, b, port in wires:
        line = bend(a.out(), b.into(port), [t / 24 for t in range(25)])
        bad += sum(i is not a and i is not b and any(touch(p, (x, y, x, y), 3) for x, y in line) for i, p in boxes)
    return bad


def loop_blocks(d):
    """The model's loops as blocks for the layout, by section."""
    m, out = d.m, {}
    elsewhere = {c: t['title'] for t in reversed(m.tables) for c, _ in t['cols']}
    elsewhere.update({n: f'loop {k}' for k, (_, new) in enumerate(m.loops, 1) for n in new})
    for k, (loop, new) in enumerate(m.loops, 1):
        title = d.note(f'Loop {k}\n{m.loop_kind(loop)}', f'{LOOP_TIP}: ' + ' -> '.join(loop + loop[:1]), 1.3)
        out.setdefault(m.loop_home(new), []).append(loop_block(d, stops(d, loop, new, elsewhere), title))
    return out


def loop_block(d, track, title):
    placed, middle = racetrack(d, track)
    icons, wires, texts = loop_icons(d, placed)
    boxes, lines = [i.box() for i in icons] + texts, [(a.out(), b.into(port)) for a, b, port in wires]
    points = [p for line in lines for p in bend(*line, [t / 24 for t in range(25)])]
    left, top = min(min(b[0] for b in boxes), min(x for x, _ in points)), min(min(b[1] for b in boxes), min(y for _, y in points))
    right, bottom = max(max(b[2] for b in boxes), max(x for x, _ in points)), max(max(b[3] for b in boxes), max(y for _, y in points))
    w, h = title.width / 2, title.height / 2

    def free(at):
        own = middle[0] + at[0] - w, middle[1] + at[1] - h, middle[0] + at[0] + w, middle[1] + at[1] + h
        return not any(touch(own, b, 6) for b in boxes) and not any(touch(own, (x, y, x, y), 6) for x, y in points)
    spots = sorted(itertools.product(range(-600, 601, 20), range(-60, 61, 10)), key=lambda p: (math.hypot(p[0], 3 * p[1]), p))
    spot = next(filter(free, spots), None)
    if spot is None:                                                    # no room inside, so above
        spot = 0, top - 12 - h - middle[1]
        top -= 12 + 2 * h

    def draw(x0, y0):
        dx, dy = x0 - left, y0 - top
        ports = {id(i): i.draw(d, dx, dy) for i in icons}
        for stop, x, y, way in placed:
            if stop.text:
                e, _ = d.item('Item', x + dx, y + dy, 0, 2 * stop.back, 20)
                put(e, 'detailedText', stop.words(way))
                put(e, 'tooltip', LOOP_TIP)
        for (a, b, port), (start, end) in zip(wires, lines):
            d.wire(ports[id(a)][0], ports[id(b)][port])
            handles = bend(start, end)
            if handles:
                fill(d.wires[-1], 'coords', 'float', [round(c, 2) for x, y in (start[0], *handles, end[0]) for c in (x + dx, y + dy)])
        title.draw(middle[0] + spot[0] - w + dx, middle[1] + spot[1] - h + dy)
    return Block(right - left, bottom - top, draw)


def canvas(d, links):
    """Everything on the canvas, and a bookmark for each titled section."""
    m, marks = d.m, []
    on = {n for _, new in m.loops for n in new}
    d.links = links = {a: b for a, b in links.items() if a not in on}
    rings = loop_blocks(d)
    gap = SPACING[m.canvas['spacing']]
    byline = ' | '.join(x for x in (m.author, m.about.get('version'), m.about.get('date')) if x)
    head = ([d.note(m.name, m.description, 1.6)] if m.name else []) + ([d.note(byline, 'About this model')] if byline else [])
    head += [d.note(n) for n in m.notes]
    placed, y = columns(head, 0, 0, count=1, gap=0.3)[::2]
    x = 0
    y = top = y + GAP_Y * gap if head else 0
    used = {n for a in (*m.eqs.values(), *(m.derivs[n] for n in m.derivs if n not in m.stocks)) for n in names_in(a)}
    spare = [d.block(d.tree(('var', n))) for n in m.params if n not in used]
    for i, section in enumerate(m.sections):
        inside = arrange(d, {**section, 'equations': [n for n in section['equations'] if n not in on]}, links, rings.get(i, ()))
        if spare and i == len(m.sections) - 1:
            w, h = extent(inside)
            inside += moved(shelves(spare, 0, 0, max(w, 900), gap)[0], 0, h + GAP_Y if inside else 0)
        if not inside:
            continue
        title = []
        if section['title']:
            title = columns([d.note(section['title'], 'Section', 1.3)] + ([d.note(section['note'], 'Section note')] if section['note'] else []),
                            0, 0, count=1, gap=0.2)[0]
            marks.append((section['title'], x, y))
        inside = title + moved(inside, 0, extent(title)[1] + 0.6 * GAP_Y if title else 0)
        w, h = extent(inside)
        placed += moved(inside, x, y)
        if m.canvas['arrange'] == 'down':
            y += h + 3 * GAP_Y * gap
        else:
            x, y = x + w + 4 * GAP_X * gap, top
    return placed, marks


def build(spec, files=None, chains=None):
    """
    Compile a model spec to .mky text. files holds the text of any CSVs the spec names;
    chains names a way of connecting equations to use instead of the spec's own default.
    """
    m = Model(spec, files)
    d = Drawer(m)
    placed, marks = canvas(d, m.connect(chains) if chains is not None else m.beside_loops() if m.loops and not m.chains.get('default') else m.links)
    for block, x, y in placed:
        block.draw(x + 50, y + 50)

    root = ET.Element('Minsky')
    put(root, 'schemaVersion', 3)
    put(root, 'minskyVersion', '3.4.0')
    put(root, 'author', m.author)
    put(root, 'title', m.name)
    put(root, 'description', about_text(m))
    put(root, 'wires').extend(d.wires)
    put(root, 'items').extend(d.items)
    for tag in ('groups', 'lockGroups'):
        put(root, tag)
    write_simulation(put(root, 'rungeKutta'), m.sim)
    put(root, 'zoomFactor', 1)
    shelf = put(root, 'bookmarks')
    for title, x, y in marks if m.canvas['bookmarks'] else []:
        e = put(shelf, 'Bookmark')
        for k, v in (('x', -x), ('y', -y), ('zoom', 1), ('name', title)):
            put(e, k, v)
    for tag in ('dimensions', 'conversions'):
        put(root, tag)
    return write_xml(root)


def layouts(spec, files=None, every=False):
    """
    The ways a model's equations can be joined up, each as {name, trees, longest, chains}. Any name can be
    chain_config.default. every=True lists each possible way, for models small enough to list.
    """
    m = Model(spec, files)
    named = list((m.chains.get('named_configurations') or {}))
    if every:
        if m.ways() > 10000:
            raise MkyError(f'{m.ways():,} combinations are too many to list; pick links from choices(spec) and write them as chains')
        names = [f'way_{k}' for k in range(m.ways())]
    else:
        names = named + ['planar'] + [f'depth_{k}' for k in range(1, m.longest(m._grow(None)))] + ['balanced', 'min_trees']
    out = []
    for name in names:
        try:
            links = m.connect(name)
        except MkyError:
            if name in named:
                raise
            continue            # this combination closes a loop
        out.append({'name': name, 'trees': len(m.nodes) - len(links), 'longest': m.longest(links), 'chains': paths(links)})
    return out


def loops(spec, files=None):
    """
    A model's feedback loops, as [{loop, kind, drawn}]. kind is reinforcing or balancing, judged at the opening
    values. drawn is its number on the canvas under canvas: {loops: true}, or None. The drawn ones come first.
    """
    m = Model(spec, files)
    found = m.all_loops()
    shown = [loop for loop, _ in m.drawn_loops(found)]
    return [{'loop': x, 'kind': m.loop_kind(x), 'drawn': shown.index(x) + 1 if x in shown else None}
            for x in shown + [x for x in found if x not in shown]]


def choices(spec, files=None):
    """Each equation -> the equations it can be drawn into. One of them, or none, may be chosen."""
    return {n: t for n, t in Model(spec, files).nodes.items() if t}


def paths(links):
    """Links as the fewest paths, ready to paste into a named configuration as chains."""
    out, done = [], set()
    ends = set(links.values())
    for n in sorted(links, key=lambda n: (n in ends, -Model.longest(None, _tail(links, n)))):
        if n in done:
            continue
        path = [n]
        while path[-1] in links and path[-1] not in done:
            done.add(path[-1])
            path.append(links[path[-1]])
        out.append(path)
    return out


def _tail(links, n):
    out = {}
    while n in links:
        out[n] = links[n]
        n = links[n]
    return out


def about_text(m):
    """The model's description, with its other facts as 'key: value' lines."""
    facts = dict(m.about)
    if m.sim['time_unit'] and not m.sim['check_units']:
        facts['time_unit'] = m.sim['time_unit']
    return '\n'.join([m.description] * bool(m.description) + [f'{k}: {v}' for k, v in facts.items()])


def write_simulation(e, sim):
    """Minsky checks units on every run once it knows any, the time unit included, so it gets them only on request."""
    for k, tag in SIMULATION.items():
        v = sim[k] if k != 'time_unit' or sim['check_units'] else ''
        replace(e, tag, bool(v) if k == 'implicit' else str(v) if k == 'time_unit' else
                int(v) if k in ('order', 'n_steps') else float(v))


def check(spec, files=None):
    """Warnings about a spec; raises MkyError if it cannot compile."""
    return Model(spec, files).warnings


# ── Reading .mky ────────────────────────────────────────────────────────────

ARGUMENT_FREE = {'zero': ('num', 0.0), 'one': ('num', 1.0), 'time': ('time',)}
KEEP_QUIET = {'Item', 'GodleyIcon', 'PlotWidget', 'IntOp', 'VarConstant', 'SwitchIcon', 'DataOp', 'Operation:integrate'}
CELL = re.compile(r'\s*([+-]?)\s*(\d*\.?\d*(?:[eE][+-]?\d+)?)\s*(.*?)\s*$', re.S)


class Reader:
    """Walks wires backwards from every variable to recover its formula."""

    def __init__(self, text):
        self.root = parse_xml(text)
        self.items = self.root.find('items')
        self.wires = self.root.find('wires')
        self.items = self.items if self.items is not None else put(self.root, 'items')
        self.wires = self.wires if self.wires is not None else put(self.root, 'wires')
        self.by_id = {i.findtext('id'): i for i in self.items}
        self.unsupported, self.memo, self.active, self.opening = [], {}, set(), {}
        self._groups()
        self.owner, self.into = {}, {}
        for rank in ('GodleyIcon', 'IntOp', ''):     # variables last: they own the ports they share
            for i in self.items:
                kind = i.findtext('type')
                if (kind if kind in ('GodleyIcon', 'IntOp') else '') == rank:
                    for k, p in enumerate(self.ports(i)):
                        self.owner[p] = (i, k)
        for w in self.wires:
            self.into.setdefault(w.findtext('to'), []).append(w)
        self._names()

    @staticmethod
    def ports(i):
        e = i.find('ports')
        return [p.text for p in e] if e is not None else []

    def _groups(self):
        self.group, self.parent, self.title = {}, {}, {}
        groups = self.root.find('groups')
        for g in groups if groups is not None else []:
            gid = g.findtext('id')
            self.title[gid] = g.findtext('name') or f'group{gid}'
            for tag in ('items', 'inVariables', 'outVariables'):
                for e in g.find(tag) if g.find(tag) is not None else []:
                    self.group[e.text] = gid
        for g in self.title:
            self.parent[g] = self.group.get(g)

    def scope(self, item_id, name):
        """Minsky scoping: 'x' belongs to its own group, ':x' to the nearest enclosing group that has x."""
        g = self.group.get(item_id)
        if not name.startswith(':'):
            return g, name
        name = name[1:]
        g = self.parent.get(g)
        while g is not None and (g, name) not in self.local:
            g = self.parent.get(g)
        return g, name

    def _names(self):
        self.variables = [i for i in self.items if (i.findtext('type') or '').startswith('Variable:')]
        self.local = {(self.group.get(i.findtext('id')), i.findtext('name') or '') for i in self.variables}
        self.ids, self.copies = {}, {}
        for i in self.variables:
            key = self.scope(i.findtext('id'), i.findtext('name') or '')
            if key not in self.ids:
                base = key[1] if key[0] is None or (None, key[1]) not in self.local else f'{key[1]}_{self.title[key[0]]}'
                self.ids[key] = identifier(base, {*self.ids.values(), *CONSTANTS, 't', 'time'})
            self.copies.setdefault(self.ids[key], []).append(i)
        self.keys = {v: k for k, v in self.ids.items()}

    def var(self, i):
        return self.ids[self.scope(i.findtext('id'), i.findtext('name') or '')]

    def note(self, text):
        if text not in self.unsupported:
            self.unsupported.append(text)

    # formulas ---------------------------------------------------------------
    def sources(self, port):
        out = []
        for w in self.into.get(port, ()):
            if w.findtext('from') in self.owner:
                out.append(self.source(*self.owner[w.findtext('from')]))
            else:
                self.note(f"wire {w.findtext('id')} starts nowhere")
        return out

    def one(self, port, i):
        found = self.sources(port)
        if len(found) != 1:
            self.note(f"{i.findtext('type')} (item {i.findtext('id')}) has an unwired input, read as 0")
            return ('num', 0.0)
        return found[0]

    def source(self, i, index):
        iid = i.findtext('id')
        if iid not in self.memo:
            if iid in self.active:
                raise MkyError(f"items wired in a loop at {i.findtext('type')} (item {iid})")
            self.active.add(iid)
            self.memo[iid] = self._source(i)
            self.active.discard(iid)
        return self.memo[iid]

    def _source(self, i):
        kind, p = i.findtext('type') or '', self.ports(i)
        if kind.startswith('Variable:'):
            return ('var', self.var(i))
        if kind in ('IntOp', 'Operation:integrate'):
            return ('var', self.var(self.by_id[i.findtext('intVar')]))
        if kind == 'VarConstant':
            init = i.findtext('init') or '0'
            if not _is_number(init):
                self.note(f'constant {init!r} is not a number, read as 0')
            return ('num', float(init) if _is_number(init) else 0.0)
        if kind == 'SwitchIcon':
            sel, cases = self.one(p[1], i), [self.one(q, i) for q in p[2:]]
            if sel[0] == 'fn' and sel[1] in BOOLEAN and len(cases) == 2:
                return ('if', ((sel, cases[1]),), cases[0])
            return ('if', tuple((compare('<', sel, ('num', k + 1.0)), c) for k, c in enumerate(cases[:-1])), cases[-1])
        if kind == 'DataOp':
            data = i.find('dataOpData')
            pts = tuple(sorted((float(q.findtext('first')), float(q.findtext('second'))) for q in data)) if data is not None else ()
            if not pts:
                self.note(f"data item {i.findtext('name')!r} is empty, read as 0")
                return ('num', 0.0)
            if [s for s in self.sources(p[1])] != [('time',)]:
                self.note(f"data item {i.findtext('name')!r} is driven by something other than time")
            return ('data', i.findtext('name') or 'data', pts)
        op = kind.split(':')[-1]
        if op in ARGUMENT_FREE:
            return ARGUMENT_FREE[op]
        if op in CONSTANTS:
            return ('const', op)
        if op in ('add', 'subtract'):
            a, b = self.sources(p[1]), self.sources(p[2])
            return total(a + b, ()) if op == 'add' and a + b else total(a, b) if a or b else ('num', 0.0)
        if op in ('multiply', 'divide'):
            a, b = self.sources(p[1]), self.sources(p[2])
            return ratio(a + b, ()) if op == 'multiply' and a + b else ratio(a, b) if a or b else ('num', 1.0)
        if op in ('min', 'max', 'and_', 'or_'):
            args = self.sources(p[1]) + self.sources(p[2])
            return args[0] if len(args) == 1 else ('fn', op, tuple(args)) if args else ('num', 0.0)
        if op == 'percent':
            return ratio((('num', 100.0), self.one(p[1], i)), ())
        known = {*ONE_ARG.values(), *TWO_ARG, 'log', 'pow', 'lt', 'le', 'eq'}
        if op == 'rho':
            op = 'correlation'
        if op not in known:
            self.note(f'{kind} (item {i.findtext("id")}) has no formula equivalent')
        elif i.findtext('axis') or op in ('moment', 'histogram', 'difference', 'differencePlus') and i.findtext('arg') not in (None, '', '1'):
            self.note(f'{op} (item {i.findtext("id")}) uses an axis or argument that formulas cannot express')
        return ('fn', op, tuple(self.one(q, i) for q in p[1:]))

    # the spec ---------------------------------------------------------------
    def spec(self):
        params, states, eqs, derivs, data, extra = {}, {}, {}, [], [], {}
        self.defining = {}
        self.integrators = {}
        for i in self.items:
            if i.findtext('type') in ('IntOp', 'Operation:integrate') and i.findtext('intVar') in self.by_id:
                self.integrators.setdefault(self.var(self.by_id[i.findtext('intVar')]), []).append(i)
        # Minsky follows the first integrator that has a rate wired in, and ignores any others
        integrals = {n: next((i for i in found if self.into.get(self.ports(i)[1])), found[0]) for n, found in self.integrators.items()}
        tables = self._godleys()
        columns_ = {c['name'] for t in tables for k in CLASSES.values() for c in t.get(k, [])}

        def define(n, a, info):
            if a[0] == 'data':
                data.append({'name': a[1], 'target': n, **info, 'source': {'inline': dict(a[2])}})
            else:
                holder = self._lift_data(a, data, lambda base: identifier(base, {*self.keys, *extra}), extra)
                eqs[n] = {'formula': show(holder), **info}
        for n, copies in self.copies.items():
            info = self._info(n, copies)
            init = self.opening.get(n) or next((c.findtext('init') for c in copies if c.findtext('init')), '0')
            wired = next((c for c in copies if len(self.ports(c)) > 1 and self.into.get(self.ports(c)[1])), None)
            if n in integrals or n in columns_:
                states[n] = {'initial': self._initial(init, copies[0]), **info}
                if n in integrals and n not in columns_:
                    op = integrals[n]
                    self.defining[n] = op
                    p = self.ports(op)
                    if len(p) > 2 and self.into.get(p[2]):
                        start = self.one(p[2], op)
                        if start[0] not in ('num', 'var'):
                            self.note(f'{n} starts from a formula ({show(start)}); its saved initial value is used')
                        else:
                            states[n]['initial'] = start[1]
                    derivs.append({'state_for': n, 'formula': show(self._lift_data(
                        self.one(p[1], op), data, lambda base: identifier(base, {*self.keys, *extra}), extra))})
            elif wired is not None:
                self.defining[n] = wired
                define(n, self.one(self.ports(wired)[1], wired), info)
            else:
                if not _is_number(init):
                    self.note(f'{n} starts from {init!r}, read as 0')
                held = next((c.findtext('tensorData') for c in copies if c.findtext('tensorData')), None)
                series = unpack_series(held) if held else None
                if held and series is None:
                    self.note(f'{n} holds array data')
                if self.lone_stock(n):
                    self.note(f'{self.keys[n][1]} is a stock that no Godley table or integrator changes, so Minsky will not run the model; '
                              'its name may be misspelled')
                params[n] = {'series': series, **info} if series else {'default': float(init) if _is_number(init) else 0.0, **self._range(copies), **info}
        for n, v in list(states.items()):
            if isinstance(v['initial'], str) and v['initial'] not in params:
                self.note(f"{n} starts from {v['initial']}, which is not a parameter; read as 0")
                v['initial'] = 0.0
        plots = self._plots(eqs, define)
        chains = self._chains()
        for i in self.items:
            kind = i.findtext('type') or ''
            if kind not in KEEP_QUIET and not kind.startswith(('Variable:', 'Operation:')):
                self.note(f'{kind} (item {i.findtext("id")})')
        for i in self.variables:
            n = self.var(i)
            if (i.findtext('tensorData') or i.findtext('url')) and 'series' not in params.get(n, {}):
                self.note(f'{n} holds array data')
        notes = [(i.findtext('detailedText'), i.findtext('tooltip') or '') for i in self.items
                 if i.findtext('type') == 'Item' and i.findtext('detailedText')]
        notes = [n for n in notes if n[1] not in ('About this model', 'Section', 'Section note') and not n[1].startswith(LOOP_TIP)]
        title = self.root.findtext('title') or (notes[0][0].split('\n')[0] if notes else 'Minsky model')
        out = {'name': title, 'type': 'continuous'}
        text, facts = split_facts(self.root.findtext('description') or '', None)
        if notes and notes[0][0] == title:
            text = text or notes.pop(0)[1]
            notes = [n for n in notes if n[0] != title]
        notes = [n[0] for n in notes]
        if text:
            out['description'] = text
        if self.root.findtext('author'):
            out['author'] = self.root.findtext('author')
        out.update({k: facts.pop(k) for k in ABOUT if k in facts})
        time_unit = facts.pop('time_unit', None)
        if facts:
            out['metadata'] = facts
        for key, block in (('parameters', params), ('state_variables', states), ('equations', eqs),
                           ('derivatives', derivs), ('data_sources', data)):
            if block:
                out[key] = block
        if tables:
            out['godley_tables'] = {'tables': tables}
        if plots:
            out['minsky_plots'] = {'widgets': plots}
        sim = self._simulation()
        if sim.get('order') == 1 and not sim.get('implicit'):
            out['type'] = 'stepped'
            del sim['order']
        if time_unit:
            sim['time_unit'] = time_unit
        if sim:
            out['simulation'] = sim
        if chains:
            out['chain_config'] = {'default': 'as_drawn', 'named_configurations': {'as_drawn': {'chains': chains}}}
        sections = self._sections(tables, plots)
        if sections:
            out['canvas'] = sections
        if notes:
            out['notes'] = notes
        if self.unsupported:
            out['unsupported'] = self.unsupported
        return out

    def _lift_data(self, a, data, name, extra):
        """Data can only feed a variable in a spec, so data inside a formula gets a variable of its own."""
        if a[0] == 'data':
            if a not in extra.values():
                n = name(a[1])
                extra[n] = a
                data.append({'name': a[1], 'target': n, 'source': {'inline': dict(a[2])}})
            return ('var', next(k for k, v in extra.items() if v == a))

        def walk(x):
            if not isinstance(x, tuple):
                return x
            return self._lift_data(x, data, name, extra) if x and isinstance(x[0], str) else tuple(walk(y) for y in x)
        return tuple(walk(x) for x in a)

    def _info(self, n, copies):
        label = self.keys[n][1]
        out = {'minsky_name': label} if label != display(n) else {}
        for tag, key in (('tooltip', 'short_description'), ('detailedText', 'description')):
            text = next((c.findtext(tag) for c in copies if c.findtext(tag)), None)
            if text and key == 'description':
                text, facts = split_facts(text, FACTS)
                out.update(facts)
            if text:
                out[key] = text
        unit = next((c.findtext('units') for c in copies if c.findtext('units')), None)
        if unit and self.kind_of(copies) != 'flow':
            out.setdefault('unit', unit)
        return out

    def _sections(self, tables, plots):
        """Which titled section each thing sits in, judged by where it is."""
        def at(i):
            return float(i.findtext('x') or 0), float(i.findtext('y') or 0)
        texts = [i for i in self.items if i.findtext('type') == 'Item']
        heads = [i for i in texts if i.findtext('tooltip') == 'Section']
        if not heads:
            return {}
        starts = [(at(i)[0] - float(i.findtext('width') or 0) / 2, at(i)[1]) for i in heads]
        across = len({round(x) for x, _ in starts}) > 1
        out = [{'title': i.findtext('detailedText')} for i in heads]

        def home(i):
            axis = 0 if across else 1
            inside = [k for k, start in enumerate(starts) if start[axis] <= at(i)[axis]]
            return out[max(inside, key=lambda k: starts[k][axis])] if inside else {}
        for i in texts:
            if i.findtext('tooltip') == 'Section note':
                home(i)['note'] = i.findtext('detailedText')
        icons = [i for i in self.items if i.findtext('type') == 'GodleyIcon']
        for kind, things in (('tables', [(t['name'], i) for t, i in zip(tables, icons)]), ('equations', self.defining.items()),
                             ('plots', [(w['title'], self.by_id[k]) for w, k in zip(plots, self.plot_ids)])):
            for n, i in things:
                home(i).setdefault(kind, []).append(n)
        return {**({'arrange': 'across'} if across else {}), 'sections': [s for s in out if s['title'] != 'Other']}

    def lone_stock(self, n):
        """A stock that nothing changes, under this name or one that looks the same. Files before format 3 are repaired by Minsky."""
        return (any(self.kind_of([c]) == 'stock' for c in self.copies[n]) and int(self.root.findtext('schemaVersion') or 0) >= 3
                and not any(m != n and as_shown(self.keys[m][1]) == as_shown(self.keys[n][1]) for m in self.copies))

    @staticmethod
    def kind_of(copies):
        return (copies[0].findtext('type') or '').split(':')[-1]

    def _chains(self):
        """Which equations are wired straight into another one, as paths."""
        home = {}
        for n, i in self.defining.items():
            home[self.ports(i)[0]] = n
        links = {}
        for n, i in self.defining.items():
            todo, seen = [w.findtext('from') for w in self.into.get(self.ports(i)[1], ())], set()
            while todo:
                p = todo.pop()
                if p in seen or p not in self.owner:
                    continue
                seen.add(p)
                if p in home:
                    links.setdefault(home[p], set()).add(n)
                elif not (self.owner[p][0].findtext('type') or '').startswith('Variable:'):
                    todo += [w.findtext('from') for q in self.ports(self.owner[p][0])[1:] for w in self.into.get(q, ())]
        single = {a: next(iter(b)) for a, b in links.items() if len(b) == 1 and b != {a}}
        kept = {}
        for a, b in single.items():
            kept[a] = b
            if Model._loops(kept, a):
                del kept[a]
        return paths(kept)

    def _range(self, copies):
        s = next((c.find('slider') for c in copies if c.find('slider') is not None), None)
        if s is None or not all(_is_number(s.findtext(k) or 'x') for k in ('min', 'max')):
            return {}
        lo, hi = float(s.findtext('min')), float(s.findtext('max'))
        return {'range': [lo, hi]} if math.isfinite(lo) and math.isfinite(hi) and lo < hi else {}

    def _initial(self, text, item):
        if _is_number(text):
            return float(text)
        return self.ids.get(self.scope(item.findtext('id'), text), text)

    def _godleys(self):
        out = []
        for i in self.items:
            if i.findtext('type') != 'GodleyIcon':
                continue
            data = [[c.text or '' for c in row] for row in i.find('data')] if i.find('data') is not None else []
            classes = [c.text for c in i.find('assetClasses')] if i.find('assetClasses') is not None else []
            iid, title = i.findtext('id'), i.findtext('name') or ''
            name = title or f'Godley{len(out) + 1}'
            while name in [t['name'] for t in out]:
                name += "'"
            t = {'name': name, **({'display_name': title} if title and title != name else {})}

            def ref(text):
                key = self.scope(iid, text)
                if key not in self.ids:
                    self.ids[key] = identifier(key[1], {*self.ids.values(), *CONSTANTS, 't', 'time'})
                    self.keys[self.ids[key]] = key
                    self.copies[self.ids[key]] = [_stub(text)]
                return self.ids[key]
            cols = {}
            for c, header in enumerate(data[0][1:] if data else [], 1):
                if header.strip():
                    cls = classes[c] if c < len(classes) and classes[c] in CLASSES else 'noAssetClass'
                    cols[c] = ref(header.strip())
                    t.setdefault(CLASSES[cls], []).append({'name': cols[c]})
            for row in data[1:]:
                first = row[0].strip().lower().replace(' ', '')
                cells = {c: row[c].strip() for c in cols if c < len(row) and row[c].strip()}
                if first.startswith('initialcondition'):
                    self.opening.update((cols[c], text) for c, text in cells.items())
                    continue
                found = {}
                for c, text in cells.items():
                    sign, k, flow = CELL.match(text).groups()
                    if not flow:
                        if k and float(k):
                            self.note(f"Godley table {name}: cell '{text}' has no flow name")
                        continue
                    k = float(k or 1) * (-1 if sign == '-' else 1)
                    found[cols[c]] = show(ratio((('num', k), ('var', ref(flow))), ())) if abs(k) != 1 else ('-' if k < 0 else '') + ref(flow)
                if found:
                    t.setdefault('flows', []).append({'label': row[0].strip(), 'entries': found})
            out.append(t)
        return out

    def _plots(self, eqs, define):
        out = []
        for i in self.items:
            if i.findtext('type') != 'PlotWidget':
                continue
            p, title = self.ports(i), i.findtext('name') or ''
            n = max(0, (len(p) - 6) // 4)

            styles = i.find('palette')

            def pens(ports, first=None):
                got = []
                for at, q in enumerate(ports):
                    for w in self.into.get(q, ()):
                        if w.findtext('from') not in self.owner:
                            continue
                        a = self.source(*self.owner[w.findtext('from')])
                        if a[0] != 'var':
                            v = identifier('plotted', {*self.keys, *eqs})
                            define(v, a, {})
                            self.keys[v] = (None, v)
                            a = ('var', v)
                        got.append({'variable': a[1], **({'label': w.findtext('tooltip')} if w.findtext('tooltip') else {}),
                                    **({} if first is None else pen_style(styles, first + at))})
                return got
            left, right, xs = pens(p[6:6 + n], 0), pens(p[6 + n:6 + 2 * n], n), pens(p[6 + 2 * n:])
            if any(self.into.get(q) for q in p[:6]):
                self.note(f"plot '{title}' has wired axis limits")
            if len({x['variable'] for x in xs}) > 1:
                self.note(f"plot '{title}' uses several x variables; the first is kept")
            options = {}
            for k in PLOT_OPTIONS:
                v = i.findtext(k)
                if v and v not in ('NaN', 'nan', 'false', 'automatic'):
                    options[k] = True if v == 'true' else float(v) if _is_number(v) else v
            if i.findtext('grid') == 'false':
                options['grid'] = False
            legend = {'true': 'left', 'false': False}.get(i.findtext('legend') or 'false', i.findtext('legend'))
            if legend != 'left':
                options['legend'] = legend
            if not left and not right:
                self.note(f"plot '{title}' has nothing wired to it")
                continue
            out.append({'title': title, 'width': float(i.findtext('width') or 300), 'height': float(i.findtext('height') or 200),
                        'ports': {'y_left': left, 'y_right': right, 'x': xs[0]['variable'] if xs else None},
                        **({'options': options} if options else {}), '_id': i.findtext('id')})
        self.plot_ids = [w.pop('_id') for w in out]
        return out

    def _simulation(self):
        e, out = self.root.find('rungeKutta'), {}
        for k, tag in SIMULATION.items():
            v = e.findtext(tag) if e is not None else None
            if v in (None, ''):
                continue
            v = v == 'true' if k == 'implicit' else v if k == 'time_unit' else float(v)
            if v != SIM_DEFAULT[k]:
                out[k] = int(v) if k in ('order', 'n_steps') else v
        if out.get('time_unit') or any(i.findtext('units') for i in self.items):
            out['check_units'] = True
        return out


def split_facts(text, keys):
    """Take 'Key: value' lines off the end of a text. keys limits which are recognised."""
    lines, facts = text.split('\n'), {}
    while lines and (m := re.fullmatch(r'([^\W\d]\w*): (.+)', lines[-1])):
        key = m[1] if keys is None else m[1].lower()
        if keys is not None and key not in keys:
            break
        facts[key] = m[2]
        lines.pop()
    return '\n'.join(lines).strip(), dict(reversed(facts.items()))


def pen_style(palette, i):
    styles = list(palette) if palette is not None else []
    if not styles:
        return {}
    s, out = styles[i % len(styles)], {}
    c = s.find('colour')
    if c is not None:
        colour = hex_colour([min(1, max(0, float(c.findtext(k) or 0))) for k in 'rgb'])
        if colour != hex_colour(PALETTE[i % len(PALETTE)]):
            out['color'] = colour
    if float(s.findtext('width') or 1) != 1:
        out['width'] = float(s.findtext('width'))
    if s.findtext('dashStyle') in DASHES[1:]:
        out['dash'] = s.findtext('dashStyle')
    return out


def _stub(name):
    e = ET.Element('Item')
    put(e, 'id', -1)
    put(e, 'name', name)
    return e


def read(text):
    """Recover the model spec from .mky text. What a spec cannot hold is listed under 'unsupported'."""
    return Reader(text).spec()


# ── Editing .mky ────────────────────────────────────────────────────────────

def edit(text, spec, files=None):
    """
    Apply a changed spec to an existing .mky file. Start from read(text), change it, pass it back.
    Values change in place. Rewritten or new equations, tables and plots are drawn below the model.
    """
    r = Reader(text)
    old, new = Model(r.spec()), Model(spec, files)
    root = r.root
    kinds = lambda m, n: ('p' if n in m.params else 's' if n in m.stocks else 'i' if n in m.states else 'f' if n in m.eqs else '')

    def label(n):
        if n in r.keys and r.keys[n][0] is not None:
            raise MkyError(f"{n} is private to group '{r.title[r.keys[n][0]]}'; its formula has to be edited inside the group")
        return new.info[n]['label'] if n in new.info else n
    everything = [n for n in dict.fromkeys([*old.info, *new.info])]
    changed = [n for n in everything if kinds(old, n) in ('i', 'f', '') and kinds(new, n) in ('i', 'f')
               and (kinds(old, n) != kinds(new, n) or (new.eqs.get(n) or new.derivs.get(n)) != (old.eqs.get(n) or old.derivs.get(n)))]
    retyped = [n for n in everything if kinds(old, n) and kinds(new, n) and kinds(old, n) != kinds(new, n)]
    if retyped:
        raise MkyError(f"{', '.join(retyped)}: an edit cannot turn one kind of variable into another; rename it or rebuild the file")
    gone = [n for n in old.info if not kinds(new, n)]

    ids = [int(e.text) for e in root.iter() if e.tag in ('id', 'int') and (e.text or '').lstrip('-').isdigit()]
    d = Drawer(new, max(ids, default=-1) + 1, label)
    d.described = set(old.info)
    d.filled = {n for n in old.params if 'series' in old.params[n]}

    def feeding(port):
        return [w for w in r.wires if w.findtext('to') == port]

    def drop_wire(w):
        r.wires.remove(w)
        src = r.owner.get(w.findtext('from'))
        if src and not any(x.findtext('from') == w.findtext('from') for x in r.wires):
            drop_item(src[0])

    def drop_item(i, force=False):
        """Remove an item nothing uses any more, and whatever only fed it."""
        if i not in list(r.items):
            return
        kind = i.findtext('type')
        ports = r.ports(i)
        if not force:
            if kind in ('IntOp', 'GodleyIcon') or i in r.defining.values():
                return
            if kind.startswith('Variable:') and any(op.findtext('intVar') == i.findtext('id') for op in r.items if op.findtext('type') == 'IntOp'):
                return
        r.items.remove(i)
        for tag in root.iter('items'):
            for e in [e for e in tag if e.tag == 'int' and e.text == i.findtext('id')]:
                tag.remove(e)
        for p in ports[1:]:
            for w in feeding(p):
                drop_wire(w)

    def undefine(n):
        holder = r.defining.pop(n, None)
        if holder is None:
            return
        ports = r.ports(holder)
        if holder.findtext('type') == 'IntOp':
            for op in r.integrators[n]:                 # all of them: Minsky would follow one left behind
                out = r.ports(op)[0]
                drop_item(op, force=True)
                if not any(w.findtext('from') == out for w in r.wires):
                    drop_item(r.by_id[op.findtext('intVar')])
        else:
            for w in feeding(ports[1]):
                drop_wire(w)
            if not any(w.findtext('from') == ports[0] for w in r.wires):
                drop_item(holder)

    for n in changed + gone:
        undefine(n)
    for n in gone:
        for i in r.copies.get(n, []):
            if i in list(r.items):
                for w in [w for w in r.wires if w.findtext('from') in r.ports(i)[:1]]:
                    r.wires.remove(w)
                drop_item(i, force=True)

    for n in new.info:
        if n in old.info:
            before, after = (old.params.get(n), new.params.get(n)) if n in new.params else (old.states.get(n), new.states.get(n))
            for i in r.copies.get(n, []):
                if before != after and not (n in new.params and 'series' in after):
                    v = after['value'] if n in new.params else after
                    replace(i, 'init', d.label(v) if isinstance(v, str) else number(v))
                    if n in new.params and before['range'] != after['range']:
                        for s in i.findall('slider'):
                            i.remove(s)
                        slider(i, after)
            for tag, key in (('tooltip', 'tip'), ('detailedText', 'text')):
                if old.info[n][key] != new.info[n][key] and r.copies.get(n):
                    replace(r.copies[n][0], tag, new.info[n][key])
            if new.sim['check_units'] and n not in new.eqs and old.info[n]['unit'] != new.info[n]['unit']:
                for i in r.copies.get(n, []):
                    replace(i, 'units', new.info[n]['unit'])

    icons = [i for i in r.items if i.findtext('type') == 'GodleyIcon']
    old_tables = {t['name']: (t, i) for t, i in zip(old.tables, icons)}
    fresh = []
    for t in new.tables:
        if t['name'] not in old_tables:
            fresh.append(d.godley(t))
        else:
            was, icon = old_tables[t['name']]
            opening = lambda m, x: [m.states[c] for c, _ in x['cols']]
            if (was['cols'], was['rows'], opening(old, was)) != (t['cols'], t['rows'], opening(new, t)):
                inner = lambda n: (r.keys[n][1] if n in r.keys and r.keys[n][0] == r.group.get(icon.findtext('id')) else label(n))
                fill_godley(icon, godley_cells(new, t, inner), t)
    for name, (_, icon) in old_tables.items():
        if name not in {t['name'] for t in new.tables}:
            r.items.remove(icon)

    keep = list(zip(old.plots, r.plot_ids))
    for p in new.plots:
        match = next((k for k in keep if k[0] == p), None)
        if match:
            keep.remove(match)
        else:
            fresh.append(d.plot(p))
    for _, pid in keep:
        i = r.by_id[pid]
        for p in r.ports(i):
            for w in feeding(p):
                drop_wire(w)
        if i in list(r.items):
            r.items.remove(i)

    body = [d.definition(n) for n in changed]
    named = {i.findtext('name') for i in r.items}
    body += [d.block(d.tree(('var', n))) for n in new.params if n not in old.params and n not in
             {m for c in changed for m in names_in(new.eqs.get(c) or new.derivs[c])} and new.info[n]['label'] not in named]
    top_level = [i for i in r.items if i.findtext('id') not in r.group]
    half = lambda i, k: float(i.findtext(k) or 0) / 2
    left = min([float(i.findtext('x')) - half(i, 'width') for i in top_level] or [0])
    below = max([float(i.findtext('y')) + half(i, 'height') for i in top_level] or [0]) + 120
    for block, x, y in shelves(body + fresh, left, below, 1600)[0]:
        block.draw(x, y)
    r.items.extend(d.items)
    r.wires.extend(d.wires)
    for n, p in new.params.items():                     # one copy of each series carries its data
        if 'series' in p and n in old.info:
            copies = [i for i in r.items if (i.findtext('type') or '') == 'Variable:parameter' and i.findtext('name') == d.label(n)]
            held = [i for i in copies if i.findtext('tensorData')]
            if copies and (not held or p['series'] != old.params[n].get('series')):
                replace((held or copies)[0], 'tensorData', pack_series(p['series']))
    for tag, f in (('author', lambda m: m.author), ('title', lambda m: m.name), ('description', about_text)):
        if f(new) != f(old):
            replace(root, tag, f(new))
    if new.sim != old.sim:
        e = root.find('rungeKutta')
        write_simulation(e if e is not None else put(root, 'rungeKutta'), new.sim)
    return write_xml(root)


# ── Running ─────────────────────────────────────────────────────────────────

class Runner:
    """A model ready to solve repeatedly with different settings."""

    def __init__(self, spec, files=None):
        if spec.get('unsupported'):
            raise MkyError('this spec leaves out parts of its .mky file, so its results could differ from Minsky: '
                           + '; '.join(spec['unsupported']) + ". Delete 'unsupported' from the spec to run it anyway")
        self.m = m = Model(spec, files)
        if 't' in m.info:
            raise MkyError('results are listed against t, so the model cannot have a variable called t; rename it')
        self.names = list(m.states)
        rates = {n: m.rate(n) for n in self.names}
        plain = {n: self._without_diff(a) for n, a in m.eqs.items()}
        self.rates = [self._without_diff(a) for a in rates.values()]
        m.eqs = plain
        m._order()                                      # a rate of change can bring in further variables
        for n, a in (*m.eqs.items(), *zip(self.names, self.rates)):
            odd = sorted({op for op in _functions(a) if op not in MATH and op not in ON_SERIES})
            if odd:
                raise MkyError(f"{n} uses {', '.join(odd)}, an array operation that run does not cover")
        self.fixed = set()                              # worked out once: estimates, and anything else that never changes
        for n in m.order:
            if not mentions(m.eqs[n], ('time', 'data')) and all(x in m.params or x in self.fixed for x in names_in(m.eqs[n])):
                self.fixed.add(n)
        self.constant, self.varying = [n for n in m.order if n in self.fixed], [n for n in m.order if n not in self.fixed]
        needed = m._needed(self.rates)
        self.moving = [n for n in needed if n not in self.fixed]                     # worked out at every solver step
        self.idle = {*m.order} - {*needed}              # no stock depends on these, so one without a value stops nothing

    def _without_diff(self, a):
        if a[:2] == ('fn', 'differentiate'):
            return self._without_diff(self._slope(a[2][0]))
        if a[0] in ('num', 'var', 'time', 'const', 'data'):
            return a
        return tuple(x if not isinstance(x, tuple) else self._inside(x) for x in a)

    def _inside(self, x):
        return self._without_diff(x) if x and isinstance(x[0], str) else tuple(self._inside(y) for y in x)

    def _slope(self, a):
        """Formula for the rate of change of a formula, by the chain rule."""
        zero, one, two = ('num', 0.0), ('num', 1.0), ('num', 2.0)
        times = lambda *x: zero if zero in x else ratio(tuple(y for y in x if y != one) or (one,), ())
        over = lambda x, y: zero if x == zero else ratio((x,), (y,))
        plus = lambda p, q=(): total(tuple(x for x in p if x != zero) or (zero,), tuple(x for x in q if x != zero))
        fn = lambda op, *x: ('fn', op, x)
        kind, d = a[0], self._slope
        if kind in ('num', 'const'):
            return zero
        if kind == 'time':
            return one
        if kind == 'var':
            n = a[1]
            return zero if n in self.m.params else self.m.rate(n) if n in self.m.states else d(self.m.eqs[n])
        if kind == 'sum':
            return plus([d(x) for x in a[1]], [d(x) for x in a[2]])
        if kind == 'prod':
            up = [times(d(x), *a[1][:i], *a[1][i + 1:]) for i, x in enumerate(a[1])]
            down = [over(times(d(x), a), x) for x in a[2]]
            return plus([over(u, times(*a[2])) if a[2] else u for u in up], down)
        if kind == 'if':
            return ('if', tuple((c, d(v)) for c, v in a[1]), d(a[2]))
        op, x = a[1], a[2]
        if op in ('min', 'max'):
            inner = x[0]
            out = d(x[0])
            for y in x[1:]:
                keep = fn('le', inner, y) if op == 'min' else fn('le', y, inner)
                inner, out = fn(op, inner, y), ('if', ((keep, out),), d(y))
            return out
        if op == 'pow':
            base, power = x
            if d(power) == zero:
                return times(power, fn('pow', base, plus([power], [one])), d(base))
            return times(a, plus([times(d(power), fn('ln', base)), over(times(power, d(base)), base)]))
        if op == 'log':
            return d(ratio((fn('ln', x[0]),), (fn('ln', x[1]),)))
        u, du = x[0], d(x[0])
        square = lambda v: fn('pow', v, two)
        rules = {'ln': lambda: over(du, u), 'exp': lambda: times(a, du), 'sqrt': lambda: over(du, times(two, a)),
                 'sin': lambda: times(fn('cos', u), du), 'cos': lambda: times(('num', -1.0), fn('sin', u), du),
                 'tan': lambda: over(du, square(fn('cos', u))), 'sinh': lambda: times(fn('cosh', u), du),
                 'cosh': lambda: times(fn('sinh', u), du), 'tanh': lambda: over(du, square(fn('cosh', u))),
                 'asin': lambda: over(du, fn('sqrt', plus([one], [square(u)]))),
                 'acos': lambda: times(('num', -1.0), over(du, fn('sqrt', plus([one], [square(u)])))),
                 'atan': lambda: over(du, plus([one, square(u)])),
                 'abs': lambda: ('if', ((fn('le', zero, u), du),), times(('num', -1.0), du)),
                 'differentiate': lambda: d(d(u))}
        if du == zero:
            return zero
        if op not in rules:
            raise MkyError(f'cannot work out the rate of change of {show(a)}; write it out')
        return rules[op]()

    # settings ------------------------------------------------------------
    def check_names(self, settings):
        for n in settings:
            if n in self.m.eqs:
                raise MkyError(f'{n} is calculated by the model, so it cannot be set; set a parameter it depends on')
            if 'series' in self.m.params.get(n, {}):
                raise MkyError(f'{n} holds a whole series, so it cannot be set to a number')
            if n not in self.m.params and n not in self.m.states:
                near = difflib.get_close_matches(str(n), [*self.m.params, *self.m.states], 1)
                raise MkyError(f'{n} is not a parameter or stock' + (f' (did you mean {near[0]}?)' if near else ''))
            if not _is_number(settings[n]) or not math.isfinite(float(settings[n])):
                raise MkyError(f'{n} is set to {settings[n]!r}, which is not a number')

    def opening(self, settings):
        self.check_names(settings)
        env = {n: v if isinstance(v, dict) else float(settings.get(n, v)) for n, v in self.m.start().items() if n in self.m.params}
        for n, v in self.m.states.items():
            env[n] = float(settings[n]) if n in settings else env[v] if isinstance(v, str) else v
        env[None] = float(self.m.sim['t0'])
        before = self.m.opening_gaps(self.m.start())
        for name, gap in self.m.opening_gaps(env).items():
            if name not in before:
                raise MkyError(f'these settings leave the opening balances of table {name} out by {gap:g}; set another of its stocks too')
        return env

    # solving --------------------------------------------------------------
    def _fill(self, env, names, idle=()):
        for n in names:
            try:
                env[n] = self.m.calculate(n, env)
            except (ArithmeticError, ValueError, TypeError) as e:
                if n in idle:
                    env[n] = math.nan
                    continue
                raise MkyError(f'{n} cannot be calculated at t = {env[None]:g} ({e}): {brief(self.m.eqs[n])}') from None
        return env

    def _turns(self, env, start, end):
        """Known times at which a formula jumps or bends, so that the solver can stop there and never step over one."""
        fixed, still = {}, set(self.m.params)

        def steady(a):
            """Depends on nothing but time and parameters."""
            return all(n in still or n in self.m.eqs and known(n) for n in names_in(a))

        def known(n):
            if n not in fixed:
                fixed[n] = steady(self.m.eqs[n])
            return fixed[n]

        def at(a, t):
            e = {**env, None: t}
            self._fill(e, [n for n in self.m._needed([a]) if n not in self.fixed])
            return evaluate(a, e)
        found = set()

        def look(a):
            if a[0] == 'data':
                found.update(t for t, _ in a[2])
            pairs = ()
            if a[0] == 'fn' and a[1] in ('lt', 'le', 'eq', 'min', 'max'):
                pairs = itertools.combinations(a[2], 2)
            elif a[:2] == ('fn', 'abs'):
                pairs = ((a[2][0], ('num', 0.0)),)
            if a[:2] == ('fn', 'gather') and steady(a[2][1]):              # a series bends at every one of its periods
                i0, i1 = at(a[2][1], start), at(a[2][1], end)
                if i0 != i1:
                    found.update(start + (i - i0) * (end - start) / (i1 - i0) for i in range(math.ceil(min(i0, i1)), math.floor(max(i0, i1)) + 1))
            for x, y in pairs:
                if steady(x) and steady(y):
                    gap, mid = total((x,), (y,)), (start + end) / 2
                    try:
                        g0, g1, g2 = at(gap, start), at(gap, mid), at(gap, end)
                    except MkyError:
                        continue
                    if g0 != g2 and abs(g0 - 2 * g1 + g2) <= 1e-9 * (abs(g0) + abs(g2)):       # a straight line in t
                        found.add(start - g0 * (end - start) / (g2 - g0))
            for x in parts(a):
                look(x)
        for a in (*(self.m.eqs[n] for n in self.moving), *self.rates):
            look(a)
        return sorted(t for t in found if start < t < end)

    def _steps(self, env, start, end):
        """As Minsky does it: report the period, then add each flow to its stock once."""
        size = float(self.m.sim['step_max'])
        times, rows = [start + i * size for i in range(round((end - start) / size) + 1)], []
        for t in times:
            env[None] = t
            self._fill(env, self.varying, self.idle)
            for c in self.m.solved:
                for n in c['by']:
                    if abs(env[f'{n}_gap']) > 1e-6 * max(1.0, abs(env[n])):
                        raise MkyError(f"no solution found at t = {t:g} for {', '.join(c['circle'])}, which depend on each other")
            rows.append({n: env[n] for n in self.m.info if not isinstance(env[n], dict)})
            try:
                env.update([(n, env[n] + evaluate(a, env)) for n, a in zip(self.names, self.rates)])
            except (ArithmeticError, ValueError, TypeError) as e:
                raise MkyError(f'the stocks cannot be updated at t = {t:g} ({e})') from None
        return {'t': times, **{n: [row[n] for row in rows] for n in rows[0]}}

    def run(self, settings=None, until=None, every=None):
        env = self._fill(self.opening(settings or {}), self.constant, self.idle)
        start = env[None]
        end = float(self.m.sim['tmax'] if until is None else until)
        if not math.isfinite(end):
            raise MkyError('say when to stop: set until, or simulation.tmax in the model')
        if end <= start:
            raise MkyError(f'the run must end after it starts, at t = {start:g}')
        if self.m.stepped:
            if every is not None:
                raise MkyError('every has no use here: a discrete model is reported once per period')
            return self._steps(env, start, end)
        from scipy.integrate import solve_ivp
        every = (end - start) / 200 if every is None else float(every)
        if every <= 0:
            raise MkyError('every must be more than 0')
        count = int((end - start) / every + 1e-9)
        times = [start + i * every for i in range(count + 1)]
        if end - times[-1] > 1e-9 * (end - start):
            times.append(end)
        times[-1] = end
        self._fill(dict(env), self.moving)              # a stock that cannot even start is reported at the start
        y, rows, stops, tiny = [env[n] for n in self.names], [], [start, *self._turns(env, start, end), end], 1e-12 * (end - start)
        calls = [0]
        for a, b in zip(stops, stops[1:]):
            def slope(t, y, a=a, b=b):
                calls[0] += 1
                if calls[0] > 500000:
                    raise MkyError(f'gave up at about t = {t:g} after 500,000 steps: something there changes too fast or keeps flipping')
                e = {**env, **dict(zip(self.names, y.tolist())), None: min(max(t, a + tiny), b - tiny)}
                self._fill(e, self.moving)
                try:
                    return [evaluate(x, e) if self.m.whole else value(x, e) for x in self.rates]
                except (ArithmeticError, ValueError, TypeError) as err:
                    raise MkyError(f'the stocks cannot be updated at t = {t:g} ({err})') from None
            wanted = [t for t in times if a <= t < b or t == b == end]
            if self.names and b - a > 4 * tiny:
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore')     # the outcome is checked below
                    s = solve_ivp(slope, (a, b), y, method='Radau', t_eval=[*wanted, b][:len(wanted) + (b != end)],
                                  rtol=1e-8, atol=1e-10, max_step=(end - start) / 200)
                if s.status < 0 or len(s.t) < len(wanted) or any(not math.isfinite(v) for v in s.y.ravel().tolist()):
                    last = s.t[-1] if len(s.t) else a
                    raise MkyError(f'the solution cannot be followed past about t = {last:g}: something grows without limit or changes too fast')
                rows += s.y.T.tolist()[:len(wanted)]
                y = s.y[:, -1].tolist()
            else:
                rows += [y] * len(wanted)
        out = {'t': times, **{n: [] for n in self.m.info if n not in self.m.whole}}
        for t, y in zip(times, rows):
            e = self._fill({**env, **dict(zip(self.names, y)), None: t}, self.varying, self.idle)
            for n in out.keys() - {'t'}:
                out[n].append(e[n])
        return out


def _functions(a):
    return ([a[1]] if a[0] == 'fn' else []) + [op for x in parts(a) for op in _functions(x)]


def run(spec, set=None, until=None, every=None, files=None):
    """
    Solve a model without Minsky. Returns {'t': [...], name: [...]} for every parameter, stock and equation.
    set changes parameters or opening stocks for this run; until defaults to simulation.tmax; every is the gap
    between reported times, a 200th of the run if left out. It does not affect accuracy. A discrete model is
    reported once per period, and its stocks, as in Minsky, at their opening balance.
    """
    return Runner(spec, files).run(set, until, every)


def estimates(spec, files=None):
    """
    Every estimate in a model: {name: {observations, R2, DW, coefficients: {name: {value, se, t}}}}, worked out
    without Minsky by the same formulas that go into the .mky.
    """
    r = Runner(spec, files)
    env = r._fill(r.opening({}), r.constant)
    return {e: {'observations': int(env[e + '_n']), 'R2': env[e + '_R2'], 'DW': env[e + '_DW'],
                'coefficients': {b: {'value': env[b], 'se': env[b + '_se'], 't': env[b + '_t']} for b in fit['x']}} for e, fit in r.m.fits.items()}


MEASURES = {
    'first': lambda t, x: x[0], 'last': lambda t, x: x[-1], 'min': lambda t, x: min(x), 'max': lambda t, x: max(x),
    'change': lambda t, x: x[-1] - x[0], 'growth': lambda t, x: x[-1] / x[0] - 1,
    'mean': lambda t, x: sum((b - a) * (p + q) / 2 for a, b, p, q in zip(t, t[1:], x, x[1:])) / (t[-1] - t[0]),
    'when_min': lambda t, x: t[x.index(min(x))], 'when_max': lambda t, x: t[x.index(max(x))]}


def measure(result, what):
    """One number from a run: 'min emp', 'last Y', 'when_max debt', or 'at 10 Y' for the value at t = 10."""
    words = str(what).split()
    if len(words) == 3 and words[0] == 'at' and _is_number(words[1]) and words[2] in result:
        t, x, at = result['t'], result[words[2]], float(words[1])
        if not t[0] <= at <= t[-1]:
            raise MkyError(f'measure {what!r}: the run covers t = {t[0]:g} to {t[-1]:g}')
        i = max(1, next(i for i, v in enumerate(t) if v >= at))
        return x[i - 1] + (x[i] - x[i - 1]) * (at - t[i - 1]) / (t[i] - t[i - 1])
    if len(words) != 2 or words[0] not in MEASURES or words[1] not in result:
        raise MkyError(f"cannot measure {what!r}; write one of {', '.join(MEASURES)} and a variable, or 'at 10 Y'")
    if any(v != v for v in result[words[1]]) and words[0] not in ('first', 'last'):
        return math.nan
    try:
        return MEASURES[words[0]](result['t'], result[words[1]])
    except ZeroDivisionError:
        raise MkyError(f'measure {what!r}: {words[1]} starts at 0') from None


def sweep(spec, vary, measures=None, until=None, every=None, files=None, progress=None):
    """
    Run a model once per case. vary is {name: [values]} for every combination, or a list of {name: value} for
    exact cases. Returns one dict per case: its settings, then its measures (see measure), or 'error' and the
    reason if that case has no solution. progress(done, total) is called after each run.
    """
    runner = Runner(spec, files)
    cases = [dict(zip(vary, v)) for v in itertools.product(*vary.values())] if isinstance(vary, dict) else [dict(c) for c in vary]
    for c in cases:
        runner.check_names(c)
    m = runner.m
    if measures is None:
        plotted = dict.fromkeys(v for p in m.plots for v, *_ in (*p['left'], *p['right']))
        measures = [f'last {n}' for n in plotted or m.states]
    measures = [measures] if isinstance(measures, str) else list(measures)
    for w in measures:                                  # a misspelled measure stops the sweep before it starts
        words = str(w).split()
        if len(words) not in (2, 3) or words[-1] not in ('t', *m.info) or words[0] not in ('at', *MEASURES):
            measure({'t': []}, w)
        end = m.sim['tmax'] if until is None else until
        if words[0] == 'at' and not (_is_number(words[1]) and m.sim['t0'] <= float(words[1]) <= end):
            raise MkyError(f"measure {w!r}: the time must be a number from {m.sim['t0']:g} to {end:g}")
    out = []
    for i, c in enumerate(cases, 1):
        try:
            result = runner.run(c, until, every)
            out.append({**c, **{w: measure(result, w) for w in measures}})
        except MkyError as e:
            out.append({**c, 'error': str(e)})
        if progress:
            progress(i, len(cases))
    return out


# ── Command line ────────────────────────────────────────────────────────────

def load_yaml(path):
    import yaml
    try:
        return yaml.safe_load(Path(path).expanduser().read_text(encoding='utf-8'))
    except yaml.YAMLError as e:
        raise MkyError(f'{path} is not valid YAML: {e}') from None


def dump_yaml(spec):
    import yaml
    return yaml.safe_dump(spec, sort_keys=False, allow_unicode=True, width=110)


def load_mky(path):
    return Path(path).expanduser().read_bytes()


def save(text, path):
    Path(path).expanduser().write_text(text, encoding='utf-8')
    print(f'wrote {path}')


def csv_files(spec):
    paths = [((d.get('source') or {}).get('csv') or {}).get('path') for d in spec.get('data_sources') or []] + [(spec.get('data') or {}).get('file')]
    return {p: Path(p).expanduser().read_text(encoding='utf-8-sig') for p in paths if p}


def warn(spec, files=None):
    m = Model(spec, files)
    for w in m.warnings:
        print(f'warning: {w}')
    for c in m.solved:
        print(f"solved together each period{'' if c['exact'] else ', by repeated correction'}: {', '.join(c['circle'])}")


def load(source):
    """A spec and its CSV files, from a model.yml or a .mky."""
    spec = read(load_mky(source)) if str(source).endswith('.mky') else load_yaml(source)
    return spec, csv_files(spec)


def settings(texts):
    """['hike=0.02', 'tau=3'] -> {'hike': 0.02, 'tau': 3.0}"""
    out = {}
    for x in texts or []:
        n, _, v = x.partition('=')
        if not _is_number(v):
            raise MkyError(f'cannot read setting {x!r}; write name=number')
        out[n.strip()] = float(v)
    return out


def grid(texts):
    """['hike=0:0.05:6', 'tau=1,2,4'] -> {'hike': six even values, 'tau': [1, 2, 4]}"""
    out = {}
    for x in texts or []:
        n, _, v = x.partition('=')
        ends = v.split(':')
        if len(ends) == 3 and all(map(_is_number, ends)) and float(ends[2]) >= 2:
            lo, hi, k = float(ends[0]), float(ends[1]), int(float(ends[2]))
            out[n.strip()] = [round(lo + (hi - lo) * i / (k - 1), 12) for i in range(k)]
        elif v and all(map(_is_number, v.split(','))):
            out[n.strip()] = [float(y) for y in v.split(',')]
        else:
            raise MkyError(f'cannot read {x!r}; write name=1,2,4 or name=from:to:count')
    return out


def table(names, rows):
    cells = [[str(n) for n in names]] + [[f'{v:.6g}' if isinstance(v, (int, float)) else str(v) for v in row] for row in rows]
    wide = [max(len(row[i]) for row in cells) for i in range(len(names))]
    for row in cells:
        print('  '.join(c.rjust(w) for c, w in zip(row, wide)))


def save_csv(names, rows, path):
    text = io.StringIO()
    csv.writer(text, lineterminator='\n').writerows([names, *rows])
    save(text.getvalue(), path)


def act(command, source, changes=None, out=None, chains=None, every=None, set=None, until=None, show=None, vary=None, measure=None):
    source = str(source)
    if command == 'build':
        spec = load_yaml(source)
        files = csv_files(spec)
        warn(spec, files)
        save(build(spec, files, chains), out or str(Path(source).with_suffix('.mky')))
    elif command == 'read':
        spec = read(load_mky(source))
        for u in spec.get('unsupported', []):
            print(f'not expressible: {u}')
        save(dump_yaml(spec), out or str(Path(source).with_suffix('.yml')))
    elif command == 'edit':
        spec = load_yaml(changes)
        files = csv_files(spec)
        warn(spec, files)
        save(edit(load_mky(source), spec, files), out or source)
    elif command == 'layouts':
        spec = load_yaml(source)
        files = csv_files(spec)
        found = layouts(spec, files, every)
        print(f"{'name':28}{'trees':>6}{'longest chain':>15}")
        for x in found:
            print(f"{x['name']:28}{x['trees']:>6}{x['longest']:>15}")
        print(f'{Model(spec, files).ways():,} combinations in all, way_0 onwards')
        print('\nEach equation can be drawn into one of:')
        for n, t in choices(spec, files).items():
            print(f"  {n}: {', '.join(t)}")
        for x in found if out else []:
            save(build(spec, files, x['name']), Path(out).expanduser() / f"{Path(source).stem}.{x['name']}.mky")
    elif command == 'loops':
        found = loops(*load(source))
        for x in found:
            print(f"{x['drawn'] or '-':>3}  {x['kind']:24}{' -> '.join(x['loop'] + x['loop'][:1])}")
        print(f"{len(found)} loops. A number means canvas: {{loops: true}} draws it." if found else 'no feedback loops')
    elif command == 'check':
        warn(*load(source))
        print('compiles')
    elif command == 'estimates':
        spec, files = load(source)
        found = estimates(spec, files)
        if not found:
            raise MkyError('this model has no estimates')
        names = ['estimate', 'coefficient', 'value', 'std error', 't']
        rows = [[e, b, x['value'], x['se'], x['t']] for e, d in found.items() for b, x in d['coefficients'].items()]
        table(names, rows)
        print()
        table(['estimate', 'observations', 'R2', 'Durbin-Watson'], [[e, d['observations'], d['R2'], d['DW']] for e, d in found.items()])
        if out:
            save_csv(names, rows, out)
    elif command == 'run':
        spec, files = load(source)
        result = run(spec, settings(set), until, every, files)
        plots = Model(spec, files).plots
        shown = show or list(dict.fromkeys(v for p in plots for v, *_ in (*p['left'], *p['right']))) or [n for n in result if n != 't']
        for n in shown:
            if n not in result:
                raise MkyError(f'{n} is not in the model')
        rows = list(zip(*(result[n] for n in ['t', *shown])))
        table(['t', *shown], [rows[round(i * (len(rows) - 1) / 10)] for i in range(11)] if len(rows) > 11 else rows)
        gaps = [n for n, v in result.items() if any(x != x for x in v)]
        if gaps:
            print(f"no value at some times (nan), such as a division by zero: {', '.join(gaps)}")
        if out:
            save_csv(list(result), zip(*result.values()), out)
    elif command == 'sweep':
        spec, files = load(source)
        cases = grid(vary)
        if not cases:
            raise MkyError('say what to vary, such as --vary hike=0:0.05:6')
        last = [time.monotonic()]

        def progress(done, of):
            if time.monotonic() - last[0] > 3 and done < of:
                last[0] = time.monotonic()
                print(f'  {done} of {of} runs', flush=True)
        rows = sweep(spec, cases, measure, until, every, files, progress)
        names = list(dict.fromkeys(k for row in rows for k in row))
        table(names, [[row.get(n, '') for n in names] for row in rows])
        if out:
            save_csv(names, [[row.get(n, '') for n in names] for row in rows], out)


MENU = (('build', 'Build a .mky from a model.yml'), ('read', 'Read a .mky into a model.yml'),
        ('edit', 'Apply a changed model.yml to a .mky'), ('check', 'Check a model.yml or .mky'),
        ('layouts', 'List the ways a model.yml can be connected, and optionally build each'),
        ('loops', 'List the feedback loops of a model.yml or .mky'),
        ('estimates', 'Show the coefficients a model.yml estimates'), ('run', 'Run a model.yml or .mky without Minsky'), ('sweep', 'Run it over many parameter values'))


def interactive():
    while True:
        print('\nHeadless Minsky')
        for i, (_, text) in enumerate(MENU, 1):
            print(f'  {i}  {text}')
        print('  q  Quit')
        pick = input('> ').strip().lower()
        if pick in ('q', ''):
            return
        if pick not in [str(i) for i in range(1, len(MENU) + 1)]:
            print('Pick a number from the list.')
            continue
        command = MENU[int(pick) - 1][0]
        source = input('File: ').strip().strip('"\'')
        changes = input('Changed model.yml: ').strip().strip('"\'') if command == 'edit' else None
        chains = input('Connections (Enter for the default): ').strip() if command == 'build' else None
        more = {}
        if command == 'layouts':
            more['every'] = input('List every combination? y/N: ').strip().lower() == 'y'
        if command == 'run':
            more['set'] = input('Change settings, such as hike=0.02 tau=3 (Enter for none): ').split()
            more['show'] = input('Variables to show (Enter for the plotted ones): ').replace(',', ' ').split()
        if command == 'sweep':
            more['vary'] = input('Vary, such as hike=0:0.05:6 tau=1,2,4: ').split()
            more['measure'] = [x.strip() for x in input('Measure, such as min emp, last Y (Enter for the plotted ones): ').split(',') if x.strip()] or None
        if command in ('run', 'sweep'):
            until, gap = input('Stop at (Enter for the model\'s own): ').strip(), input('Time between results (Enter for a 200th of the run): ').strip()
            if any(x and not _is_number(x) for x in (until, gap)):
                print('Those must be numbers.')
                continue
            more.update(until=float(until) if until else None, every=float(gap) if gap else None)
        ask = {'check': None, 'loops': None, 'estimates': 'Save as CSV (Enter to skip): ', 'layouts': 'Folder to build them in (Enter to only list): ', 'run': 'Save all results as CSV (Enter to skip): ',
               'sweep': 'Save as CSV (Enter to skip): '}.get(command, 'Save as (Enter for the default): ')
        out = input(ask).strip().strip('"\'') if ask else None
        try:
            act(command, source, changes, out or None, chains or None, **more)
        except (MkyError, OSError) as e:
            print(f'error: {e}')


def main():
    if len(sys.argv) == 1:
        return interactive()
    ap = argparse.ArgumentParser(description='Headless Minsky: model.yml <-> .mky, and running models. Run without arguments for a menu.')
    sub = ap.add_subparsers(dest='command', required=True)
    for name, text in MENU:
        p = sub.add_parser(name, help=text)
        p.add_argument('source')
        if name == 'edit':
            p.add_argument('changes', help='the changed model.yml')
        if name == 'build':
            p.add_argument('--chains', help='a way of connecting equations, from the layouts command')
        if name == 'layouts':
            p.add_argument('--every', action='store_true', help='list every combination')
        if name == 'run':
            p.add_argument('--set', nargs='+', metavar='NAME=NUMBER', help='parameters or opening stocks to change')
            p.add_argument('--show', nargs='+', metavar='NAME', help='variables to print; the plotted ones if left out')
        if name == 'sweep':
            p.add_argument('--vary', nargs='+', required=True, metavar='NAME=VALUES', help='name=1,2,4 or name=from:to:count')
            p.add_argument('--measure', action='append', metavar='"min NAME"', help='repeat for more; the last value of each plotted variable if left out')
        if name in ('run', 'sweep'):
            p.add_argument('--until', type=float, help='stop time; the model\'s own if left out')
            p.add_argument('--every', type=float, help='time between results; a 200th of the run if left out')
        if name not in ('check', 'loops'):
            p.add_argument('-o', '--out', help={'layouts': 'folder to build each one in', 'run': 'CSV file for every variable',
                                                'sweep': 'CSV file', 'estimates': 'CSV file'}.get(name, 'file to write'))
    a = ap.parse_args()
    try:
        act(**vars(a))
    except (MkyError, OSError) as e:
        sys.exit(f'error: {e}')


if __name__ == '__main__':
    main()
