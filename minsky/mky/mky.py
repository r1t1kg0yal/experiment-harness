#!/usr/bin/env python3
"""
Headless Minsky: model.yml <-> .mky, without the Minsky software.

    build(spec)       model spec (dict)          -> .mky text
                      build(spec, files={path: csv text}) when data_sources name CSV files
    read(text)        .mky text                  -> model spec (dict)
    edit(text, spec)  .mky text + changed spec   -> .mky text, untouched parts left in place
    check(spec)       model spec                 -> warnings; raises MkyError, listing every problem, if it cannot compile
    verify(spec)      model spec                 -> all of that, opening net worth, and whether each result in expect holds
    layouts(spec)     model spec                 -> the ways its equations can be connected on the canvas
    loops(spec)       model spec                 -> its feedback loops, and which of them are drawn as loops
    run(spec)         model spec                 -> {'t': [...], variable: [...]}, solved without Minsky
    sweep(spec, vary) model spec + settings      -> one row of results per combination of settings
    stress(spec, vary) model spec + ranges       -> how often each result in expect fails with random settings, and where
    tipping(spec, vary) model spec + ranges      -> the value of a setting at which a result in expect stops holding, also along a second setting
    baseline(spec, steady, free) model spec      -> the settings at which chosen variables hold still, and take the values you want
    behavior(spec)    model spec                 -> {variable: what it does: settles, swings, runs away ..., its turning points, and the loop that drives it}
    compare(spec)     model spec with scenarios  -> {scenario: what run returns for it}
    estimates(spec)   model spec                 -> its coefficients, standard errors and fit
    render(source)    model spec or .mky text    -> a picture of the canvas, laid out as Minsky draws it
    lower(spec)       model spec                 -> the same model in plain parameters, stocks and equations

A model can be in continuous or discrete time, hold data series, and estimate its own
coefficients from them. Minsky then does all of that arithmetic itself.

Nothing here touches the disk except the command line, so it runs in a sandbox.
Standard library only, except that running a continuous model needs scipy, agents and a PNG need numpy, fit needs both, and YAML text needs PyYAML.

The same spec always gives the same bytes. Positions come from the spec alone:
equations are drawn as trees, inputs on the left and result on the right, so
wires never cross. chain_config chooses which equations are joined into one
tree, and canvas chooses sections, where tables and plots go, and which feedback
loops are drawn as loops.

GUIDE.md, beside this file, is the full guide to writing model.yml.
"""
import argparse
import base64
import bisect
import collections
import csv
import datetime
import difflib
import functools
import io
import itertools
import math
import random
import re
import shlex
import statistics
import struct
import sys
import textwrap
import time
import warnings
import xml.etree.ElementTree as ET
import zlib
from fractions import Fraction
from pathlib import Path


class MkyError(Exception):
    """The model or file cannot be handled; the message says why, and problems lists each reason."""

    def __init__(self, *problems):
        self.problems = [*dict.fromkeys(map(str, problems))]
        super().__init__(self.problems[0] if len(self.problems) == 1 else
                         f'{len(self.problems)} problems' + ''.join(f'\n  {k}. {x}' for k, x in enumerate(self.problems, 1)))


class TooLarge(MkyError):
    """A formula gives a number too large to hold."""


class Unbounded(MkyError):
    """A run stopped because something grew without limit. path is what run would have returned, up to there."""

    def __init__(self, text, runner, settings, end, path, source=None):
        super().__init__(text)
        self.runner, self.settings, self.end, self.path, self.source = runner, settings, end, path, source

    def explained(self):
        """The same, with the settings closest to these for which the run gets to its end."""
        return MkyError(f'{self}. {self.runner.way_out(self.settings, self.end)}')


class Gather:
    """Keeps the errors met inside each `with gather:`, so that a model's mistakes are reported together."""

    def __init__(self):
        self.found = []

    def __enter__(self):
        return self

    def __exit__(self, kind, error, _):
        if kind is not None and issubclass(kind, MkyError):
            self.found += error.problems
            return True

    def stop(self):
        if self.found:
            raise MkyError(*self.found)


# ── Formulas ────────────────────────────────────────────────────────────────
# A parsed formula is nested tuples:
#   ('num', v) ('var', name) ('time',) ('const', op) ('data', name, ((t, v), ...))
#   ('sum', plus, minus) ('prod', over, under) ('fn', op, args)
#   ('if', ((condition, value), ...), otherwise)        a condition holds from 1 up
#   ('fn', 'switch', (setting, case 0, case 1, case 2, ...))
# and, until lower() has written them out:
#   ('lag', name, periods) ('delta', a) ('observed', name) ('fitted', estimate)

ONE_ARG = {n: n for n in (
    'sqrt exp ln sin cos tan asin acos atan sinh cosh tanh abs floor frac Gamma fact '
    'sum product infimum supremum any all infIndex supIndex runningSum runningProduct '
    'difference differencePlus index size shape mean median stdDev moment histogram').split()}
ONE_ARG.update(Abs='abs', factorial='fact', gamma='Gamma', Not='not_', Diff='differentiate',
               differentiate='differentiate')
DRAWS = ('uniform', 'normal')           # random numbers, one for each agent and period
ALONG = {*('sum product infimum supremum any all infIndex supIndex runningSum runningProduct size mean median stdDev relabel rank').split()}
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


def comparison(op, a, b):
    if op in ('>', '>='):
        a, b, op = b, a, {'>': '<', '>=': '<='}[op]
    if op == '!=':
        return ('fn', 'not_', (('fn', 'eq', (a, b)),))
    return ('fn', {'<': 'lt', '<=': 'le', '==': 'eq'}[op], (a, b))


def choose(pairs, otherwise):
    """The first value whose condition holds. A choice inside the last case joins the list."""
    if not pairs:
        return otherwise
    return ('if', (*pairs, *otherwise[1]), otherwise[2]) if otherwise[0] == 'if' else ('if', tuple(pairs), otherwise)


def switch(setting, cases):
    """Case 0, 1, 2 and so on, by a setting that is rounded down and held between the first and the last."""
    return choose(((setting, cases[1]),), cases[0]) if len(cases) == 2 else ('fn', 'switch', (setting, *cases))


ONE = ('num', 1.0)


def _risky(a, touched, protect):
    """a with protect() around whatever could leave it without a value and depends on something in touched."""
    if a[0] == 'if' or a[:2] == ('fn', 'switch') or not isinstance(a[0], str):
        return a
    inner = lambda x: _risky(x, touched, protect)
    safe = lambda x: protect(inner(x)) if touched & {*names_in(x), *('t',) * mentions(x, ('time',))} else inner(x)
    if a[0] == 'sum':
        return ('sum', tuple(map(inner, a[1])), tuple(map(inner, a[2])))
    if a[0] == 'prod':
        return ('prod', tuple(map(inner, a[1])), tuple(map(safe, a[2])))
    if a[0] != 'fn':
        return a
    op, x = a[1], a[2]
    if op in ('ln', 'log') or op == 'pow' and not (x[1][0] == 'num' and x[1][1] >= 0 and x[1][1] == int(x[1][1])):
        return ('fn', op, (safe(x[0]), *map(inner, x[1:])))
    return ('fn', op, tuple(map(inner, x)))


def guarded(a):
    """
    Minsky works out every case of a switch and multiplies those not chosen by 0, so 1/b spoils the result at b = 0 even
    under the condition b > 0. Here such a b is replaced by 1 whenever its case is not chosen.
    """
    if a[0] in ('var', 'num', 'const', 'time', 'data'):
        return a
    a = tuple(tuple(guarded(y) if isinstance(y[0], str) else tuple(map(guarded, y)) for y in x) if isinstance(x, tuple) and x and not isinstance(x[0], str)
              else guarded(x) if isinstance(x, tuple) and x else x for x in a)
    if a[0] != 'if':
        return a
    tests, cases = [c for c, _ in a[1]], [*(v for _, v in a[1]), a[2]]
    for k, v in enumerate(cases):
        touched = {n for c in tests[:k + 1] for n in (*names_in(c), *('t',) * mentions(c, ('time',)))}
        before = tuple((c, ONE) for c in tests[:k])
        cases[k] = _risky(v, touched, lambda x: ('if', (*before, (tests[k], x)), ONE) if k < len(tests) else choose(before, x))
    return ('if', tuple(zip(tests, cases)), cases[-1])


def unguarded(a):
    """A formula as its author wrote it, without what guarded() added."""
    if a[0] != 'if':
        return tuple(_unguarded(x) if isinstance(x, tuple) else x for x in a) if a[0] != 'data' else a
    tests, cases = [ordered(c) for c, _ in a[1]], [*(v for _, v in a[1]), a[2]]

    def strip(x, k):
        def f(y):
            if y[0] != 'if':
                return None
            own, values = [ordered(c) for c, _ in y[1]], [*(v for _, v in y[1]), y[2]]
            shared = min(k + 1, len(tests))
            if own[:shared] != tests[:shared] or values[:k] != [ONE] * k:
                return None
            if k == len(tests):                         # a choice in the last case has joined the list
                return strip(choose(y[1][k:], y[2]), k)
            return strip(values[k], k) if values[k + 1:] == [ONE] else None
        return rewrite(x, f)
    cases = [unguarded(strip(v, k)) for k, v in enumerate(cases)]
    return ('if', tuple(zip((unguarded(c) for c, _ in a[1]), cases)), cases[-1])


def _unguarded(x):
    return unguarded(x) if x and isinstance(x[0], str) else tuple(_unguarded(y) for y in x)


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
            a = comparison(op, a, self.sum())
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
        if name in DRAWS or name == 'draw' and [x[0] for x in args] == ['num']:
            own, over = [x for x in args if x[0] == 'num'], [x[1] for x in args if x[0] == 'var']
            if len(own) > 1 or len(own) + len(over) < n:
                raise MkyError(f'{name}() takes the kinds of agents that each get a number of their own, such as {name}(firms), or nothing: {self.text}')
            return ('fn', ' '.join([name, *over]), (*own, ('var', 'seed'), ('time',)) if own else ())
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
        if name == 'ahead' and (n == 1 or n == 3 and args[2][0] == 'var'):
            return ('fn', 'ahead' if n == 1 else f'ahead {args[2][1]}', tuple(args[:2]))
        if name == 'turns' and n in (2, 3) and args[1][0] == 'var' and (n == 2 or args[2][0] == 'num'):
            return ('fn', f'turns {args[1][1]}', (args[0], *args[2:]))
        if name == 'pick' and n in (3, 4) and args[1][0] == args[2][0] == 'var' and (n == 3 or args[3][0] == 'num'):
            return ('fn', f'pick {args[1][1]} {args[2][1]}', (args[0], *args[3:]))
        if name == 'survive' and n in (2, 3) and args[1][0] == 'var' and (n == 2 or args[2][0] == 'num'):
            return ('fn', f'survive {args[1][1]}', (args[0], *args[2:]))
        if name == 'match' and n == 4:
            return ('fn', 'match', tuple(args))
        if name == 'quantile' and n == 3 and args[2][0] == 'var':
            return ('fn', f'quantile {args[2][1]}', tuple(args[:2]))
        if name in QUEUES and not (name == 'rank' and n == 2 and args[1][0] == 'var'):
            raise MkyError({'quantile': 'quantile(x, 0.5, people) is the value of x that this share of the people do not go above', 'survive': 'survive(weight, tries) fills the place of each try with the number of a try, so that each gets copies in proportion to its weight', 'pick': 'pick(weight, firms, people) gives each of the people the number of a firm, drawn with odds in proportion to weight', 'turns': 'turns(x, people) is how much x stands before each of the people when they line up in random order', 'rank': 'rank(x, firms) is the place of each firm by x, from 0 for the lowest', 'match': 'match(want, before, supply, ahead of it) takes four things: what each side has, and how much stands in line before it',
                            'ahead': 'ahead(x) is how much x stands before each in line, in order of their numbers, and ahead(x, price, sellers) in order of price'}[name] + f': {self.text}')
        if name == 'Piecewise':
            if not args or any(a[0] != 'pair' for a in args) or args[-1][2] != ('num', 1.0):
                raise MkyError(f"Piecewise needs (value, condition) pairs ending in (value, True): {self.text}")
            return choose(tuple((c, v) for _, v, c in args[:-1]), args[-1][1])
        if name == 'Switch':
            if n < 3:
                raise MkyError(f'Switch needs a setting and at least two cases, as in Switch(rule, a, b): {self.text}')
            return switch(args[0], args[1:])
        if any(a[0] == 'pair' for a in args):
            raise MkyError(f"unexpected pair in {name}(...): {self.text}")
        if name in ONE_ARG and n == 1:
            return ('fn', ONE_ARG[name], tuple(args))
        if name in ALONG and n == 2 and args[1][0] == 'var':            # the axis goes with the operation: sum(x, firms) is ('fn', 'sum firms', (x,))
            return ('fn', f'{name} {args[1][1]}', (args[0],))
        if name == 'log' and n in (1, 2):
            return ('fn', 'ln' if n == 1 else 'log', tuple(args))
        if name == 'pow' and n == 2 or name in TWO_ARG and n == 2:
            return ('fn', name, tuple(args))
        if name in MANY_ARG and n:
            return args[0] if n == 1 else ('fn', MANY_ARG[name], tuple(args))
        if name in COMPARE and n == 2:
            return comparison(COMPARE[name], *args)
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
    name = {'min': 'Min', 'max': 'Max', 'and_': 'And', 'or_': 'Or', 'not_': 'Not', 'differentiate': 'Diff', 'switch': 'Switch'}.get(op, op)
    name, *axis = name.split(' ')
    return f"{name}({', '.join([*axis, *(show(x) for x in args[:1])] if name in (*DRAWS, 'draw') else [show(args[0]), *axis, *(show(x) for x in args[1:])] if name in ('turns', 'pick', 'survive') else [*(show(x) for x in args), *axis])})"


def ordered(a):
    """A formula with its terms and factors in a fixed order, so that a * b and b * a compare equal."""
    if not isinstance(a, tuple) or not a or a[0] == 'data':
        return a
    if not isinstance(a[0], str):
        return tuple(ordered(x) for x in a)
    if a[0] == 'sum' and not a[1] and len(a[2]) == 1:       # -x is read back as -1 * x
        return ordered(ratio((('num', -1.0), a[2][0]), ()))
    if a[0] == 'prod':
        a = ratio([ordered(x) for x in a[1]], [ordered(x) for x in a[2]])
        if a[0] != 'prod':
            return a
    out = [ordered(x) for x in a]
    if a[0] in ('sum', 'prod'):
        out[1:] = [tuple(sorted(x, key=repr)) for x in out[1:]]
    if a[0] == 'fn' and a[1] in ('min', 'max', 'and_', 'or_', 'eq'):
        out[2] = tuple(sorted(out[2], key=repr))
    return tuple(out)


def written(a, label, level=0):
    """A formula as people write it, with names as Minsky shows them."""
    kind, inner = a[0], lambda x, k=0: written(x, label, k)
    if kind == 'var':
        return label(a[1])
    if kind == 'lag':
        return f'{label(a[1])}(-{a[2]})'
    if kind == 'observed':
        return f'{label(a[1])} in the data'
    if kind == 'fitted':
        return f'estimate {a[1]}'
    if kind == 'delta':
        return f'Δ{inner(a[1], 5)}'
    if kind == 'if':
        s = ', '.join(f'{inner(v)} if {inner(c)}' for c, v in a[1]) + f', otherwise {inner(a[2])}'
        return f'({s})' if level else s
    if kind == 'sum':
        s = ' + '.join(inner(x, 2) for x in a[1])
        s += ''.join((' - ' if s or i else '-') + inner(x, 2) for i, x in enumerate(a[2]))
        return f'({s})' if level > 1 else s
    if kind == 'prod':
        s = ' × '.join(inner(x, 3) for x in a[1]) or '1'
        s += ''.join(' / ' + inner(x, 4) for x in a[2])
        return f'({s})' if level > 2 else s
    if kind != 'fn':
        return show(a, level)
    op, args = a[1], a[2]
    if op == 'switch':
        cases, rest = args[1:], args[-1]
        same = {v: [k for k, w in enumerate(cases) if w == v] for v in cases}
        if args[0] in (('var', SCENARIO), ('var', IN_FORCE)):           # never outside its cases, so any of them can be the rest
            rest = max(reversed(cases), key=lambda v: len(same[v]))
        else:
            same = {k: [k] for k in range(len(cases) - 1)}
        told = [(cases[k[0]], ', '.join(map(str, k[:-1])) + ' or ' * (len(k) > 1) + str(k[-1])) for v, k in same.items() if v != rest]
        s = ', '.join(f'{inner(v)} if {inner(args[0])} is {k}' for v, k in told) + f', otherwise {inner(rest)}'
        return f'({s})' if level else s
    if op in ('lt', 'le', 'eq'):
        s = f"{inner(args[0], 1)} {dict(lt='<', le='≤', eq='=')[op]} {inner(args[1], 1)}"
        return f'({s})' if level else s
    if op == 'pow':
        plain_power = args[1][0] == 'num' and args[0][0] in ('var', 'num')
        s = f'{inner(args[0], 5)}^{{{number(args[1][1])}}}' if plain_power else f'{inner(args[0], 5)} to the power {inner(args[1], 5)}'
        return s if level < 3 or plain_power else f'({s})'
    if op in ('and_', 'or_'):
        s = f' {op[:-1]} '.join(inner(x, 1) for x in args)
        return f'({s})' if level else s
    if op == 'draw':
        return 'the draw of the period'
    if op.split(' ')[0] in DRAWS:
        return f"{op.split(' ')[0]} random number" + (f" for each of {' x '.join(op.split(' ')[1:])}" if ' ' in op else '')
    if ' ' in op:
        name, *axis = op.split(' ')
        if name in ('turns', 'pick', 'survive', 'quantile'):
            return f"{name}({', '.join([*(inner(x) for x in args), *axis])})"
        axis = axis[0]
        return inner(args[0], level) if name == 'relabel' else f'{name} over {axis}({inner(args[0])})'
    return f"{ {'not_': 'not', 'differentiate': 'd/dt '}.get(op, op)}({', '.join(inner(x) for x in args)})"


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
class NoRoot(ValueError):
    """Minsky takes the root of a negative number without its sign, so it spoils nothing where it is not chosen."""


def root(x):
    if x < 0:
        raise NoRoot('the square root of a negative number')
    return math.sqrt(x)


MATH = dict(sum=lambda x: x, sqrt=root, exp=math.exp, ln=math.log, sin=math.sin, cos=math.cos, tan=math.tan, asin=math.asin,
            acos=math.acos, atan=math.atan, sinh=math.sinh, cosh=math.cosh, tanh=math.tanh, abs=abs,
            floor=math.floor, frac=lambda x: x - math.floor(x), Gamma=math.gamma, fact=lambda x: math.gamma(x + 1),
            not_=lambda x: float(x <= 0.5), pow=math.pow, log=lambda x, b: math.log(x) / math.log(b),
            lt=lambda x, y: float(x < y), le=lambda x, y: float(x <= y), eq=lambda x, y: float(x == y),
            min=min, max=max, and_=lambda *x: float(all(v > 0.5 for v in x)),
            or_=lambda *x: float(any(v > 0.5 for v in x)))


def chosen(a, env, work):
    """The case a switch is set to. As in Minsky, there is no result if a case that is not chosen has no value."""
    if a[0] == 'if':
        cases = [*(v for _, v in a[1]), a[2]]
        k = [work(c, env) >= 1 for c, _ in a[1]] + [True]
        k = k.index(True)
    else:
        cases, x = a[2][1:], work(a[2][0], env)
        k = min(max(int(x), 0), len(cases) - 1) if math.isfinite(x) else 0 if x < 0 else len(cases) - 1
        if x != x:
            return math.nan
    for i, v in enumerate(cases):
        if i != k and v[0] not in ('num', 'const'):
            try:
                got = work(v, env)
            except NoRoot:
                continue
            except (ArithmeticError, ValueError):
                got = math.nan
            if not isinstance(got, dict) and not math.isfinite(got):
                raise ArithmeticError(f'Minsky works out every case of a switch, and {show(unguarded(v))} has no value even though it is not chosen; '
                                      'keep it from dividing by zero or taking the log of zero there')
    return work(cases[k], env)


# Minsky takes every word in such a formula that a model also uses for that variable, so the words here are ones no model has
DRAW = ('var draw_n := floor(time*5040+0.5); var draw_s := floor(abs(draw_y)); var draw_a := (draw_n*12345671+{k}*7654321+draw_s*3571193+17)%67108859; '
        + 3 * 'draw_a := (draw_a*draw_a+draw_n+{k}*31+draw_s*977)%67108859; ')
DRAW = {'uniform': DRAW + '(draw_a+0.5)/67108859', 'draw': DRAW + '1000+draw_a'}


def draw(kind, k, seed, t):
    """
    The random number of stream k in the period that starts at t, or the large one of which each agent takes a multiple. It needs no memory,
    and all products are whole numbers that a float holds exactly, so this and the formula in DRAW, which Minsky uses, give the same numbers.
    """
    M, n, seed = 67108859.0, math.floor(t * 5040 + 0.5), math.floor(abs(seed))
    a = math.fmod(n * 12345671.0 + k * 7654321.0 + seed * 3571193.0 + 17, M)
    for _ in range(3):
        a = math.fmod(a * a + n + k * 31.0 + seed * 977.0, M)
    return 1000 + a if kind == 'draw' else (a + 0.5) / M


def value(a, env):
    """Evaluate a scalar formula; env maps names to numbers, with 't' under the key None."""
    if AXES in env:
        if _by_agent(a, env):
            return over_agents(a, env)
        env = {n: v for n, v in env.items() if n != AXES}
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
    if kind == 'if' or a[:2] == ('fn', 'switch'):
        return chosen(a, env, value)
    if kind == 'data':
        t, pts = env[None], a[2]
        if t <= pts[0][0]:
            return pts[0][1]
        for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
            if t <= t1:
                return v0 + (v1 - v0) * (t - t0) / (t1 - t0)
        return pts[-1][1]
    if a[1] in DRAW:
        return draw(a[1], *(value(x, env) for x in a[2]))
    if a[1] not in MATH:
        raise NotImplementedError(a[1])
    return MATH[a[1]](*(value(x, env) for x in a[2]))


def _pick(k, cases, plain_):
    """The case a switch is set to, if every case that is worked out has a value."""
    for v in plain_:
        if v - v != 0:
            raise ArithmeticError
    return cases[k]


def _number_of(x, last):
    return min(max(int(x), 0), last)


def _at(t, times, values):
    if t <= times[0]:
        return values[0]
    if t > times[-1]:
        return values[-1]
    i = bisect.bisect_left(times, t)
    return values[i - 1] + (values[i] - values[i - 1]) * (t - times[i - 1]) / (times[i] - times[i - 1])


def as_python(formulas, inputs, outputs, still=()):
    """
    The formulas {name: formula}, in order, as one Python function of (time, [inputs]) that gives the outputs, each a formula too. still
    names what does not change during a run; the function is made for its values by calling what this returns with them. It gives
    exactly the numbers value() does, and raises an ArithmeticError or a ValueError wherever value() has more to say about a switch or a mistake.
    """
    names, held = {n: f'v{k}' for k, n in enumerate((*inputs, *still, *formulas))}, []

    def code(a):
        kind = a[0]
        if kind == 'num':
            return repr(float(a[1])) if math.isfinite(a[1]) else f"float('{a[1]}')"
        if kind == 'var':
            return names[a[1]]
        if kind == 'time':
            return 't'
        if kind == 'const':
            return code(('num', CONSTANTS[a[1]]))
        if kind == 'data':
            held.append(tuple(zip(*a[2])))
            return f'at(t, *held[{len(held) - 1}])'
        if kind in ('sum', 'prod'):
            def side(xs):
                xs = [code(x) for x in xs]
                return f"({' + '.join(xs) if kind == 'sum' else ' * '.join(xs)})" if len(xs) < 3 or kind == 'prod' else f"sum(({', '.join(xs)}))"
            sign = '-' if kind == 'sum' else '/'
            return f'({side(a[1])} {sign} {side(a[2])})' if a[1] and a[2] else side(a[1]) if a[1] else f"({'0' if kind == 'sum' else '1.0'} {sign} {side(a[2])})"
        if kind == 'if' or a[1] == 'switch':
            cases = [*(v for _, v in a[1]), a[2]] if kind == 'if' else a[2][1:]
            which = ''.join(f'{k} if {code(c)} >= 1 else ' for k, (c, _) in enumerate(a[1])) + str(len(a[1])) if kind == 'if' else f'number_of({code(a[2][0])}, {len(cases) - 1})'
            shown = [code(v) for v in cases]
            return f"pick({which}, ({', '.join(shown)},), ({''.join(x + ', ' for x, v in zip(shown, cases) if v[0] not in ('num', 'const'))}))"
        return f"f_{a[1]}({', '.join(code(x) for x in a[2])})"
    lines = [f'    {names[n]} = {code(a)}' for n, a in formulas.items()]
    out = f"    return [{', '.join(code(a) for a in outputs)}]"
    unpack = lambda ns, x: f"{', '.join(names[n] for n in ns)}, = {x}" if ns else 'pass'
    text = '\n'.join(['def make(still):', '  ' + unpack(still, 'still'), '  def run(t, given):', '    ' + unpack(inputs, 'given'), *lines, out, '  return run'])
    space = {'at': _at, 'pick': _pick, 'number_of': _number_of, 'held': held, **{f'f_{n}': f for n, f in MATH.items()}}
    exec(compile(text, 'formulas', 'exec'), space)
    return space['make']


# ── The model ───────────────────────────────────────────────────────────────

CLASSES = {'asset': 'asset_columns', 'liability': 'liability_columns', 'equity': 'equity_columns',
           'noAssetClass': 'other_columns'}
SIDE = {'asset': 1, 'noAssetClass': 1, 'liability': -1, 'equity': -1}
SIMULATION = {'step_min': 'stepMin', 'step_max': 'stepMax', 'n_steps': 'nSteps', 'rtol': 'epsRel', 'atol': 'epsAbs',
              'order': 'order', 'implicit': 'implicit', 'time_unit': 'timeUnit', 'tmax': 'tmax', 't0': 't0'}
SIM_DEFAULT = {'step_min': 0, 'step_max': 0.01, 'n_steps': 1, 'rtol': 0.01, 'atol': 0.001, 'order': 4,
               'implicit': False, 'time_unit': '', 'tmax': math.inf, 't0': 0, 'check_units': False}
ABOUT = ('reference', 'version', 'date', 'category')      # model facts kept in its description
FACTS = ('unit', 'category', 'source')                                  # variable facts kept in its help text
DASHES = ('solid', 'dash', 'dot', 'dashDot')
LEGENDS = ('outside', 'left', 'right', False)
PLOT_DEFAULTS = {'grid': True, 'legend': 'outside', 'plotType': 'line'}
MARKER = {'color': '#8c8c8c', 'dash': 'dash'}
PALETTE = [(0, 0, 0), (1, 0, 0), (0, .6, 0), (0, 0, 1), (1, 0, 1), (0, 1, 1), (1, .647, 0), (.627, .125, .941)]
PER_SIDE = 4       # lines on each side of a plot in Minsky 3.3, which has room for no more or fewer
PLOT_OPTIONS = ('logx', 'logy', 'ypercent', 'grid', 'subgrid', 'legend', 'plotType', 'xlabel', 'ylabel', 'y1label',
                'xmin', 'xmax', 'ymin', 'ymax', 'y1min', 'y1max')


def titled_by(title, lines, marks):
    """Whether a plot needs no legend: it has one line, and the title says its name. lines are the names in the legend."""
    return len(lines) == 1 and not marks and bool(lines[0]) and lines[0].casefold() in title.casefold()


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
    """A named section as (name, dict) pairs; accepts a mapping or a list of {name: ...}, and Y: C + I for Y: {formula: C + I}."""
    main = {'parameters': 'default', 'state_variables': 'initial'}.get(section, 'formula')
    block = spec.get(section) or {}
    if not isinstance(block, dict) and not (isinstance(block, list) and all(isinstance(b, dict) for b in block)):
        raise MkyError(f"{section} gives each name its settings, such as {{Y: {{{'formula: C + I' if section == 'equations' else 'initial: 100' if section == 'state_variables' else 'default: 1'}}}}}")
    pairs = block.items() if isinstance(block, dict) else [(b.get('name'), b) for b in block]
    for k, v in pairs:
        if not isinstance(k, str) or not re.fullmatch(r'[^\W\d]\w*', k):
            raise MkyError(f'{section}: {k!r} is not a usable name; use letters, digits and _ (quote it in YAML)')
        v = v if isinstance(v, dict) else {main: v}
        if section == 'parameters' and isinstance(v.get('default'), str) and not _is_number(v['default']) and not v.get('each'):
            raise MkyError(f"parameter {k} is a number that stays the same, and its default is {v['default']!r}; if it follows a formula, move it to equations under the same name")
        yield k, v


def near(name, names):
    """A guess at what a misspelled name was meant to be, to put after an error."""
    names = [str(n) for n in names]
    close = [n for n in sorted(names) if n.lower() == str(name).lower()] or difflib.get_close_matches(str(name), names, 1, .65)
    return f' (did you mean {close[0]}?)' if close else ''


def columns_of(t):
    """The columns of a Godley table as [(stock, class)], assets first."""
    out = []
    for cls, key in CLASSES.items():
        found = [*(t.get(key) or []), *([t['equity_column']] if cls == 'equity' and t.get('equity_column') else [])]
        out += [(c['name'] if isinstance(c, dict) else c, cls) for c in found]
    return out


def shape_of(ratio):
    """canvas.ratio as width over height: 1.7, or "16:9"."""
    if ratio is None:
        return None
    m = re.fullmatch(r'\s*([\d.]+)\s*:\s*([\d.]+)\s*', ratio) if isinstance(ratio, str) else None
    sides = m.groups() if m else (ratio, 1)
    if isinstance(ratio, bool) or not all(_is_number(x) and float(x) > 0 for x in sides) or not 0.2 <= float(sides[0]) / float(sides[1]) <= 5:
        raise MkyError(f'canvas.ratio is {ratio!r}; use width over height from 0.2 to 5, such as 1.7, or "16:9" in quotes')
    return float(sides[0]) / float(sides[1])


class Model:
    """A checked spec: every formula parsed, every name resolved, Godley rows reduced to one flow each."""

    def __init__(self, spec, files=None):
        if not isinstance(spec, dict):
            raise MkyError('this needs a model spec, the content of a model.yml as a dict; for the text of a .mky, pass read(text)')
        if spec.get('type', 'continuous') not in ('continuous', 'discrete', 'stepped'):
            raise MkyError(f"type is '{spec['type']}'; use continuous or discrete")
        if not all(isinstance(d, dict) for d in spec.get('derivatives') or []):
            raise MkyError('derivatives is a list, with entries such as {state_for: K, formula: I - delta * K}')
        spec = with_agents(repeat(spec))
        self.agents, self.read, self.totals, self.early = spec.get('agents') or {}, {}, {}, []           # read: {flow: the copy that a table reads}; totals: {name: the formula it was in}
        self.files, self.warnings, self.unbalanced, self.bad = files or {}, unused_keys(spec), [], Gather()
        spec = with_functions(spec, self.bad)
        written = spec                                                  # as its author wrote it
        spec = with_payments(spec, self.bad)
        before, self.worked_out = with_net_worth(spec)
        spec = before
        try:
            spec, self.menu, self.bases = scenario_menu(spec, self.files)       # scenario names; parameters they change -> their baselines
        except MkyError as e:                                           # go on without them, to find what else is wrong
            self.bad.found += e.problems
            named = {n for c in (spec['scenarios'].values() if isinstance(spec['scenarios'], dict) else ()) for n in (c if isinstance(c, dict) else ())}
            stand_in = {n: {'default': 0} for n in (SCENARIO, IN_FORCE, STARTS, ENDS, *(f'{n}_base' for n in named))}
            spec, self.menu, self.bases = {**spec, 'parameters': {**stand_in, **dict(entries('parameters', spec))}}, [], {}
            self.menu = list(spec['scenarios']) if isinstance(spec['scenarios'], dict) else []
        with self.bad:
            self.spec, low = _lower(spec, self.files)
        if not hasattr(self, 'spec'):
            self.bad.stop()
        self.source = {**low.rates, **low.eqs} if low else None         # the formulas before lower() rewrote them
        spec, self.solved, self.fits = self.spec, low.solved if low else [], low.fits if low else {}
        self.openings = low.openings if low else {}                     # stocks that open at a formula, which Minsky gets as a number
        self.added = {n for names in low.sections.values() for n in names} if low else set()        # what lower() wrote for itself
        self.stepped = spec.get('type') == 'stepped'                    # Minsky adds each flow once per step
        self.name, self.description = str(spec.get('name') or ''), str(spec.get('description') or '').strip()
        self.info, self.params, self.states, self.eqs, self.derivs, self.opens_each, self.over = {}, {}, {}, {}, {}, {}, {}
        self.whole, self.from_series = set(), set()                     # left empty if something above is wrong, so that the rest can still be checked
        self._variables()
        self._tables()
        self._exact_openings()
        self._labels()
        self._resolve()
        if not self.bad.found:
            self._order()
            self._series()
            self._check_stocks()
        self._plots()
        self._canvas()
        self._expect(written)
        self._stress(written)
        self._fit(written)
        self.bad.stop()
        self._hover()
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
        self.opening, self.figures = None, []
        found = self.all_loops() if self.canvas['loops'] else []
        self.loops = self.drawn_loops(found)
        self._enter_boxes()
        self._emptied()
        self.undrawn = sum({*x} not in [{*loop} for loop, _ in self.loops] for x in found)
        if (spec.get('canvas') or {}).get('loops') and not self.loops:
            self.warnings.append('canvas.loops: nothing to draw; a loop needs an integral or two equations of its own, '
                                 'and cannot run through equations that several variables or repeated correction solve together')
        drawn = [{*loop} for loop, _ in self.loops]
        for k, x in enumerate(self.chosen):
            loop, title = {*x['through']}, x.get('title') or ' -> '.join(x['through'])
            if drawn and (loop not in drawn or any(loop == {*y['through']} for y in self.chosen[:k])):
                on = [str(i) for i, (_, new) in enumerate(self.loops, 1) if new & loop]
                own = loop - {*self.stocks}.union(*(y['through'] for y in self.chosen[:k]))         # without any, it has no place in either style
                self.warnings.append(f"canvas.loops {title!r} is left out, because {'' if own else 'all '}equations on it are already drawn on loop{'s' * (len(on) > 1)} "
                                     f"{' and '.join([', '.join(on[:-1])] * (len(on) > 1) + on[-1:])}: "
                                     + ('move it up the list, ' * (len(loop - {*self.stocks}) > 1) + 'set join_loops: false, ' * bool(own) + 'or drop it').removeprefix('or '))
            elif loop in drawn and not str(x.get('says') or '').strip():
                self.warnings.append(f"canvas.loops {title!r} has no says: write in a sentence or two why a change comes back round")
        shown = dict.fromkeys([*self.canvas['controls'], *(n for t in self.canvas['tabs'] for n in t['controls'])])
        for n in shown:
            late = [x for x, a in self.openings.items() if n in names_in(a) and x not in self.added]
            if late:
                self.warnings.append(f"canvas.controls: the slider of {n} does not move the opening value of {' and '.join(late)} in Minsky, which keeps the number worked out here. "
                                     'run, sweep, stress and verify do work it out again. Leave it off the canvas, or say so in its description')
        self.warnings += unused_parameters({**written, 'parameters': {n: d for n, d in entries('parameters', written) if n not in getattr(self.agents, 'made', ())}}, self.info) + Units(before).problems()

    def _variables(self):
        def note(name, d):
            text = str(d.get('description') or '').strip()
            facts = [f'{k.capitalize()}: {str(d[k]).strip()}' for k in FACTS if d.get(k)]
            self.info[name] = {'label': d.get('minsky_name') or display(name), 'tip': ' '.join(str(d.get('short_description') or '').split()), 'own': own_hover(d),
                               'text': '\n'.join([text] * bool(text) + facts), 'about': text, 'unit': minsky_unit(d.get('unit'))}
        for n, d in entries('parameters', self.spec):
            v = d.get('default')
            if v is None and not d.get('series'):
                self.bad.found.append(f'parameter {n} has no default')
            self.params[n] = {'value': float(v or 0), 'range': d.get('range')}
            if d.get('each'):
                self.params[n].update(each=tuple(d['each']), values=d['values'])
            if d.get('series'):
                if d.get('along'):
                    self.params[n]['along'] = str(d['along'])
                self.params[n]['series'] = tuple((str(k), None if x is None or x != x else float(x)) for k, x in d['series'].items())
            note(n, d)
        for n, d in entries('state_variables', self.spec):
            v = d.get('initial', 0)
            self.states[n] = v if isinstance(v, str) and not _is_number(v) else float(v or 0)
            if d.get('each'):
                self.opens_each[n] = tuple(d['each']), d['values']
            note(n, d)
        for n, d in entries('equations', self.spec):
            self.eqs[n] = ('num', 0.0)
            note(n, d)
            with self.bad:
                if 'formula' not in d:
                    raise MkyError(f'equation {n} has no formula')
                try:
                    self.eqs[n] = parse(d['formula'])
                except MkyError as e:
                    raise MkyError(f'equation {n}: {e}') from None
        for d in self.spec.get('data_sources') or []:
            n = d['target']
            self.eqs[n] = ('data', str(d.get('name') or n), data_points(d, self.files))
            note(n, d)
        seen = [n for part in (self.params, self.states, self.eqs) for n in part]
        double = sorted({n for n in seen if seen.count(n) > 1})
        if double:
            self.bad.found.append(f"defined more than once: {', '.join(double)}")

        for d in self.spec.get('derivatives') or []:
            n = d.get('state_for')
            with self.bad:
                if n not in self.states:
                    raise MkyError(f"derivatives: state_for is {n!r}, which is not a state variable")
                if n in self.derivs:
                    raise MkyError(f'{n} has two derivatives')
                self.derivs[n] = ('num', 0.0)
                if 'formula' not in d:
                    raise MkyError(f'derivative of {n} has no formula')
                try:
                    self.derivs[n] = parse(d['formula'])
                except MkyError as e:
                    raise MkyError(f'derivative of {n}: {e}') from None

    def _tables(self):
        block = self.spec.get('godley_tables') or {}
        self.tables, helpers, self.cells = [], {}, {}
        declared = block.get('tables') or []
        for t in declared:
            cols = columns_of(t)
            table = {'name': str(t['name']), 'title': str(t.get('display_name') or t['name']), 'cols': cols, 'rows': {},
                     'about': ' '.join(str(t.get('description') or '').split())}
            table['hover'] = hover_text(own_hover(t) or table['about'])
            for f in t.get('flows') or []:
                for col, term in (f.get('entries') or {}).items():
                    label = str(f.get('label') or '')
                    with self.bad:
                        try:
                            term = parse(term)
                        except MkyError as e:
                            raise MkyError(f"Godley table {t['name']}, {label or 'a flow'}: {e}") from None
                        self._entry(table, helpers, col, label, term)
            self.tables.append(table)
        if len({t['name'] for t in self.tables}) < len(self.tables):
            raise MkyError('two Godley tables share a name')
        for t in self.tables:
            for col, _ in t['cols']:
                if col in self.eqs or col in self.params:
                    self.bad.found.append(f"{col} is a column of Godley table {t['name']}, so it must be a state variable")
                if col not in self.states:
                    self.states[col] = 0.0
                    self.info[col] = {'label': display(col), 'tip': '', 'text': '', 'unit': ''}
        self.stocks = {c for t in self.tables for c, _ in t['cols']}

    def _entry(self, table, helpers, col, label, term):
        """Add a term to a table. Minsky holds one flow per cell, so sums become several rows."""
        if col not in dict(table['cols']):
            raise MkyError(f"Godley table {table['name']} has no column {col}{near(col, dict(table['cols']))}")
        for k, atom in linear(term):
            flow = atom[1] if atom[0] == 'var' and atom[1] in self.eqs else helpers.get(atom)
            if flow is None:
                base = atom[1] + '_flow' if atom[0] == 'var' else label or f"{table['name']}_flow"
                flow = helpers[atom] = identifier(base, {*self.eqs, *self.params, *self.states})
                self.eqs[flow] = atom
                self.cells[flow] = f"Godley table {table['name']}, {label or 'a flow'}"
                self.info[flow] = {'label': display(flow), 'tip': '', 'text': f'Godley flow: {show(atom)}', 'unit': ''}
            row = table['rows'].setdefault((label, flow), {})
            row[col] = row.get(col, 0) + k

    def _exact_openings(self):
        """
        Minsky rounds a number typed as an opening balance to six digits, so longer ones become parameters. It shows their names in the
        table as they are typed, so they get names without braces: Loans_0 for Loans, EF_0 for E_F.
        """
        for n in sorted(self.stocks):
            v = self.states[n]
            if not isinstance(v, str) and float(f'{v:.6g}') != v:
                short = n.replace('_', '')
                name = next((x for x in (f'{short}_0', f'{short}0') if x not in self.info), None) or identifier(f'{short}_0', self.info)
                self.params[name] = {'value': v, 'range': None}
                self.info[name] = {'label': display(name), 'tip': '', 'text': f'Opening balance of {n}', 'unit': self.info[n]['unit']}
                self.states[n] = name

    def _labels(self):
        seen = {}
        for n, d in self.info.items():
            other = seen.setdefault(as_shown(d['label']), n)
            if other != n:
                self.bad.found.append(f"{other} and {n} would both be shown as {d['label']}, which Minsky treats as one variable")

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
                self.bad.found.append(f'{where} uses {n}, which is not defined{near(n, known)}')
                return ('num', 1.0)
            return f
        for n in self.eqs:
            self.eqs[n] = substitute(self.eqs[n], resolve(self.cells.get(n) or f'equation {n}'))
        for n in self.derivs:
            self.derivs[n] = substitute(self.derivs[n], resolve(f'derivative of {n}'))
        self.source = {**self.eqs, **self.derivs, **(self.source or {})}
        self.selectors = {}
        for n, a in (*self.eqs.items(), *self.derivs.items()):
            self._selectors(n, a)
        if self.menu:
            self.params[SCENARIO]['cases'] = len(self.menu)
        for part in (self.eqs, self.derivs):
            part.update({n: guarded(a) for n, a in part.items()})
        for n, v in self.states.items():
            if isinstance(v, str) and v not in self.params:
                self.bad.found.append(f'initial value of {n} is {v!r}; use a number or a parameter name')
            if n not in self.stocks and n not in self.derivs:
                self.bad.found.append(f'state variable {n} has no derivative and is in no Godley table')

    def _selectors(self, n, a):
        """Parameters that only choose between cases step by 1 on their sliders. Comparisons that are almost never true are reported."""
        if a[0] == 'if' or a[:2] == ('fn', 'switch'):
            for x, cases in [(c, 2) for c, _ in a[1]] if a[0] == 'if' else [(a[2][0], len(a[2]) - 1)]:
                v = x[1] if x[0] == 'var' else None
                by = self.eqs.get(v, ())                # a choice that scenarios change is made with its baseline's slider
                if by[:2] == ('fn', 'switch') and by[2][0] in (('var', SCENARIO), ('var', IN_FORCE)):
                    v += '_base'
                if v in self.params and 'series' not in self.params[v]:
                    p = self.params[v]
                    self.selectors[v] = p['cases'] = max(cases, p.get('cases', 0))
                    if p['value'] not in range(p['cases']):
                        self.warnings.append(f"{n}: {v} chooses between cases 0 to {cases - 1}, but is {p['value']:g}")
        if a[:2] == ('fn', 'eq') and self.spec.get('type') == 'continuous' and any(
                mentions(x, ('time',)) or any(v not in self.params for v in names_in(x)) for x in a[2]):
            self.warnings.append(f'{n}: {show(a)} compares values that change without a break, so it is almost never true; use < or > instead')
        for x in parts(a):
            self._selectors(n, x)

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
        if self.agents:
            return self._agents()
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

    def _agents(self):
        """Over which kinds of agents each name differs."""
        self.sure = False                       # while the lags find their shapes, nothing is called wrong
        while True:
            self.over = {**{n: p['each'] for n, p in self.params.items() if 'each' in p}, **{n: k for n, (k, _) in self.opens_each.items()}}
            for n in self.order:
                with self.bad:
                    try:
                        self.over[n] = self.kinds_of(self.eqs[n])
                    except MkyError as e:
                        raise MkyError(f'{n}: {e}') from None
            grown = False
            for n in self.added & {*self.derivs} if not self.bad.found else ():           # a lag that the compiler wrote has the shape of what it remembers
                kinds = self.kinds_of(self.derivs[n])
                if {*kinds} - {*self.over.get(n, ())}:
                    import numpy as np
                    has, values = self.opens_each.get(n, ((), [float(self.states[n])]))
                    now = np.broadcast_to(np.reshape(values, [c if k in has else 1 for k, c in self.agents.items()]), [c if k in kinds else 1 for k, c in self.agents.items()])
                    self.opens_each[n], grown = (kinds, now.ravel().tolist()), True
            if self.sure:
                break
            self.sure = not grown
        for n in self.order if not self.bad.found else ():
            with self.bad:
                self.eqs[n] = _rewrite(self.eqs[n], lambda a: self.spread(n, a))
        for n in self.states:
            has, gets = self.over.get(n, ()), self.kinds_of(self.rate(n))
            if gets != has and {*gets} < {*has} and n in self.derivs:       # the same change for all of them, which Minsky needs written out for each
                self.derivs[n] = total((self.derivs[n], *(ratio((('num', 0.0), ('var', k)), ()) for k in has if k not in gets)), ())
                continue
            if {*has} != {*gets}:
                self.bad.found.append(f"{n} {'differs over ' + ' and '.join(has) if has else 'is one number'}, but its change {'differs over ' + ' and '.join(gets) if gets else 'is one number'}"
                                      + (f'; give it each: {gets[0]}' if gets and not has and n not in self.stocks else ''))
        for n in self.order if self.whole else ():
            if self.whole & {*names_in(self.eqs[n])} and not self.over[n]:
                self.from_series.add(n)
                if self.holds_series(self.eqs[n]):
                    self.whole.add(n)
        self.whole |= {n for n, k in self.over.items() if k}
        self._totals_apart()
        self._read_by_tables()

    def spread(self, n, a):
        """Minsky stops at a gather or relabel of one number. In a line where everyone counts the same, that number is written out for each of them."""
        op, _, axis = a[1].partition(' ') if a[0] == 'fn' else ('', '', '')
        if op not in ('gather', 'relabel') or self.is_series(a[2][0]):
            return None
        each = lambda x, kinds: total((x, *(ratio((('num', 0.0), ('var', k)), ()) for k in kinds)), ())
        if op == 'relabel':
            return each(a[2][0], [axis])
        if n not in self.added:
            raise MkyError(f'{n}: gather(x, i) needs an x that differs over one kind of agent, and {show(a[2][0])} is one number')
        x, line = a[2]
        return ('fn', 'gather', (each(x, self.kinds_of(line)), line))

    def _totals_apart(self):
        """
        Totals inside a formula over agents become equations of their own. Minsky would work them out again for every agent, so that
        x / sum(x) for 8,000 agents takes more than a second a step in place of two thousandths.
        """
        names, order = {}, []

        def lift(a, user, around):
            op, _, axis = a[1].partition(' ') if a[0] == 'fn' else ('', '', '')
            total_of = op in TO_NUMBER and op != 'size'
            within = {*self.kinds_of(a[2][0])} if total_of else around
            new = tuple(_rewrite(x, lambda b: lift(b, user, within)) if isinstance(x, tuple) else x for x in a) if a[0] not in ('var', 'num', 'const', 'time', 'data') else a
            if not total_of or not within or not {*self.kinds_of(a)} < around:
                return new
            if new not in names:
                one = new[2][0][1] if new[2][0][0] == 'var' else user
                n = names[new] = identifier('_'.join(x for x in (op, one, axis and 'by', *(k for k in self.kinds_of(a))) if x), {*self.info})
                self.over[n] = self.kinds_of(a)
                label = self.info[one]['label'] if one in self.info else one
                self.info[n] = {**self.info[user], 'label': (label if '^' not in label else '{' + label + '}') + '^{' + op + '}', 'tip': f"{op} of {show(new[2][0])}", 'text': f"A part of {user}, worked out once for all of them.", 'about': '', 'own': ''}
                if self.over[n]:
                    self.whole.add(n)
                self.from_series.add(n)
                self.eqs[n], self.totals[n] = new, user
                self.added.add(n)
                order.append(n)
            return ('var', names[new])

        for n in [*self.order]:
            self.eqs[n] = lift(self.eqs[n], n, {*self.over.get(n, ())})
            order.append(n)
        for n in self.derivs:
            self.derivs[n] = lift(self.derivs[n], n, {*self.over.get(n, ())})
        self.order[:] = order

    def _read_by_tables(self):
        """
        Minsky works out the flows of a table before the arrays they add up, so they, and all that uses them, would come a step late. Here the
        table reads a copy of each. In discrete time Minsky works everything out twice in a step, so the copy is right by the time the stocks
        change. The copy is a sum of one number, because for anything simpler Minsky would work out the flow itself early again. In continuous
        time it works everything out once, so there the totals get copies of their own, in order.
        """
        flows = [*dict.fromkeys(f for t in self.tables for _, f in t['rows'])]
        if self.spec.get('type', 'continuous') == 'continuous':
            return self._in_order([f for f in flows if self._waits(f)])
        for flow in flows:
            a = self.eqs.get(flow, ('', ''))
            copied = a[:2] == ('fn', 'sum') and a[2][0][0] == 'var' and not self.over.get(a[2][0][1]) and a[2][0][1] not in self.whole      # read from a file that has them
            if not copied and any(n in self.from_series or self.over.get(n) or self.whole & {*names_in(self.eqs[n])} for n in self._needed([('var', flow)])):
                self.read[flow] = self._copy(flow, ('fn', 'sum', (('var', flow),)), f'{flow} as the balance sheets read it. Minsky shows it one step late, but uses it on time.')

    def _copy(self, n, formula, text, mark='T'):
        twin = identifier(f'{n}_{mark}', {*self.info})
        self.eqs[twin], self.over[twin] = formula, ()
        self.info[twin] = {**self.info[n], 'label': in_table(self.info[n]['label'], mark), 'tip': f"{self.info[n]['tip'] or n}, for the table", 'text': text, 'about': '', 'own': ''}
        self.order.append(twin)
        self.added.add(twin)
        return twin

    def _waits(self, n):
        """Whether an array operation on the way to n reads another equation. Minsky takes what it finds there, and does not work it out first."""
        return any(self.whole & {*names_in(self.eqs[k])} and {*names_in(self.eqs[k])} & {*self.eqs} - {*self.states} for k in self._needed([('var', n)]))

    def _in_order(self, flows, longest=4000):
        """
        Copies for tables in continuous time. Minsky works out the terms of a plain sum from left to right, each with all that leads to it, so a
        sum of x < x over every total, in the order in which they need each other, has each ready for the next. It adds 0 and has no unit. What
        agents have one each of is written out within the totals. A total is never written out within another, for it would be added up again for every agent.
        """
        totals, twin = [n for n in self._needed([('var', f) for f in flows]) if not self.over.get(n) and n not in self.whole and n not in self.states], {}
        for n in totals:
            if not self._waits(n):
                continue
            count = [0]

            def put(x):
                count[0] += 1
                if count[0] > longest:
                    raise MkyError(f'{n}: too many equations lead from the stocks of agents to this total for a table in continuous time, where Minsky works out '
                                   'the flows of tables first. Use type: discrete, or put a stock in between')
                if x[0] == 'var' and x[1] in twin:
                    return ('var', twin[x[1]])
                if x[0] == 'var' and x[1] in self.eqs and x[1] in self.whole and x[1] not in self.states:
                    return _rewrite(self.eqs[x[1]], put)
            twin[n] = self._copy(n, _rewrite(self.eqs[n], put), f'{n} straight from the stocks, for the balance sheets. Minsky works out the flows of a table before anything else.', '0')
        if not flows:
            return
        ready = identifier('ready', {*self.info})
        self.info[ready] = {**self.info[flows[0]], 'label': 'ready', 'tip': 'Always 1. Has Minsky work out the totals in order', 'unit': '', 'about': '', 'own': '',
                            'text': 'Always 1. Minsky works out the terms of a sum from left to right, so each total is ready for the next, and all of them for the tables.'}
        self.eqs[ready], self.over[ready] = ('sum', (('num', 1.0), *(comparison('<', x, x) for x in (('var', twin.get(n, n)) for n in totals))), ()), ()
        self.order.append(ready)
        self.added.add(ready)
        for f in flows:
            self.read[f] = self._copy(f, ratio((('var', ready), ('var', twin[f])), ()), f'{f} as the balance sheets read it.')
        self.early = [*twin.values(), ready]

    def kinds_of(self, a):
        """The kinds of agents over which a formula differs, in the order of the agents section."""
        if a[0] == 'var':
            return self.over.get(a[1], ())
        below = [self.kinds_of(x) for x in parts(a)]
        found = {k for x in below for k in x}
        if a[0] == 'fn':
            op, _, axis = a[1].partition(' ')
            if axis and axis not in self.agents:
                raise MkyError(f'{op}(..., {axis}): {axis} is not under agents{near(axis, self.agents)}')
            if op == 'relabel':
                return (axis,)
            if op == 'gather':
                found = {*below[1]}
            elif axis:
                if axis not in found and self.sure:
                    raise MkyError(f'{op}(..., {axis}): what is inside does not differ over {axis}')
                found -= set() if op.startswith('running') else {axis}
            elif op in TO_NUMBER:
                found = set()
        return tuple(k for k in self.agents if k in found)

    def is_series(self, a):
        return bool(self.agents and self.kinds_of(a)) or self.holds_series(a)

    def holds_series(self, a):
        if a[0] == 'var':
            return a[1] in self.whole
        if a[0] == 'fn' and (a[1] in TO_NUMBER or a[1] == 'gather'):
            return a[1] == 'gather' and self.holds_series(a[2][1])
        return any(self.holds_series(x) for x in parts(a))

    def calculate(self, n, env):
        return evaluate(self.eqs[n], env) if n in self.from_series else value(self.eqs[n], env)

    def start(self):
        env = {n: dict((k, math.nan if v is None else v) for k, v in p['series']) if 'series' in p else p['value'] for n, p in self.params.items()}
        env.update({n: env[v] if isinstance(v, str) else v for n, v in self.states.items()})
        env[None] = float(self.sim['t0']) if hasattr(self, 'sim') else 0.0
        if self.agents:
            import numpy as np
            each = {**{n: (p['each'], p['values']) for n, p in self.params.items() if 'each' in p}, **self.opens_each}
            env.update({n: np.array(v, float).reshape([c if k in kinds else 1 for k, c in self.agents.items()]) for n, (kinds, v) in each.items()})
            env[AXES] = self.agents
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
                    self.unbalanced.append(f"Godley table {t['name']}: row '{label}' ({flow}) does not balance")
        for name, gap in self.opening_gaps(self.start()).items():
            self.unbalanced.append(f'Godley table {name}: opening balances are out by {gap:g}')
        self.warnings += self.unbalanced                                # Minsky runs such a file, so only verify refuses it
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
                    one, other = (dict(_counted(f)) for f in (forms[0][1], dict(forms)[bad[0]]))
                    odd = {x: one.get(x, 0) - other.get(x, 0) for x in (*one, *other) if one.get(x, 0) != other.get(x, 0)}
                    apart = [f"{'+' if k > 0 else '-'} {'' if abs(k) == 1 else f'{abs(k):g} * '}{brief(x)}" for x, k in odd.items()]
                    self.bad.found.append(f"{n} changes differently in {w0} and {bad[0]}: {w0} less {bad[0]} leaves {' '.join(apart)}. "
                                          'Minsky only uses the tables, so they must agree')
                    break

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
        for i, w in enumerate(block.get('widgets') or []):
            ports, title = w.get('ports') or {}, str(w.get('title') or '')

            def pen(p):
                p = p if isinstance(p, dict) else {'variable': p}
                if p.get('variable') not in self.info:
                    self.bad.found.append(f"plot '{title or i + 1}' uses {p.get('variable')!r}, which is not defined{near(p.get('variable'), self.info)}")
                style = {k: p[k] for k in ('color', 'width', 'dash') if p.get(k) is not None}
                if not re.fullmatch('#[0-9a-fA-F]{6}', style.get('color', '#000000')):
                    raise MkyError(f"plot '{title or i + 1}': colour {style['color']!r} should look like \"#1f77b4\"")
                if style.get('dash', 'solid') not in DASHES:
                    raise MkyError(f"plot '{title or i + 1}': dash is {style['dash']!r}; use {', '.join(DASHES)}")
                if self.over.get(p['variable']):
                    self.warnings.append(f"plot '{title or i + 1}' draws {p['variable']} for the first ten of the {self.over[p['variable']][0]} in one look, and their numbers spoil the time axis; name up to {PER_SIDE} of them, such as {{variable: {p['variable']}, agents: [0, 1, 2]}}")
                name = str(p.get('label') or '')
                return p['variable'], '' if name == self.legend(p['variable']) else name, tuple(sorted(style.items()))
            x = ports.get('x')
            x = x[0] if isinstance(x, list) and x else x
            options = {k: v for k, v in (w.get('options') or {}).items() if k in PLOT_OPTIONS and v is not None}
            if options.get('legend') is True:
                options['legend'] = 'outside'
            if options.get('legend', False) not in LEGENDS:
                raise MkyError(f"plot '{title or i + 1}': legend is {options['legend']!r}; use outside, left, right or false")
            if options.pop('y1min', None) is not None:
                self.warnings.append(f"plot '{title or i + 1}': y1min is left out, because Minsky then hides the lines on the right-hand axis")
            marks = w.get('markers', [] if x and x not in ('t', 'time') else [n for n in (STARTS, ENDS) if n in self.eqs]) or []
            marks = marks if isinstance(marks, list) else [marks]
            for n in marks:
                if n not in self.info or 'series' in self.params.get(n, {}):
                    self.bad.found.append(f"plot '{title or i + 1}': markers names {n!r}; list parameters or variables, and a line is drawn at the value of each")
            if {STARTS, ENDS} & {*marks} and not (x and x not in ('t', 'time')):        # Minsky before July 2025 stretches the axis to any marker
                options.setdefault('xmin', float((self.spec.get('simulation') or {}).get('t0') or 0))
            for side in ('y_left', 'y_right'):
                if len(ports.get(side) or []) > PER_SIDE:
                    self.warnings.append(f"plot '{title or i + 1}' has {len(ports[side])} lines under {side}; Minsky 3.3 has room for {PER_SIDE} on a side and draws the rest wrongly. Split it into two plots")
            left, right = ([pen(p) for p in ports.get(side) or []] for side in ('y_left', 'y_right'))
            if titled_by(title, [name or self.legend(v) for v, name, _ in (*left, *right)], marks) and not self.menu:
                options.setdefault('legend', False)
            self.plots.append({'title': title, 'markers': marks, 'left': left, 'right': right,
                               'x': pen(x)[0] if x and x not in ('t', 'time') else None, 'options': options,
                               'about': ' '.join(str(w.get('description') or '').split()),
                               'hover': hover_text(own_hover(w) or ' '.join(str(w.get('description') or '').split())),
                               'size': (float(w.get('width') or 300), float(w.get('height') or 200))})


    def legend(self, n):
        """What a plot calls a line that has no label."""
        d = self.info.get(n)
        return d['tip'] or d['label'] if d else ''

    def _hover(self):
        """
        What Minsky shows when the mouse is on a variable: its name and what it means, or its own hover text. A marker's hover text is
        also its name in the legend, so there it is the name alone. A name that cannot be told from that is kept with the other facts.
        """
        marked = {n for p in self.plots for n in p['markers']}
        for n, d in self.info.items():
            about = ' '.join(d.get('about', d['text']).split())
            d['hover'] = hover_text(d['own']) if d.get('own') else d['tip'] if n in marked else hover_text(name_and_meaning(d['tip'], about))
            if short_name(plain_text(d['hover']), about) != d['tip']:
                d['text'] = '\n'.join([d['text']] * bool(d['text']) + [f"Called: {d['tip'] or '-'}"])

    def _check_smooth(self):
        """Minsky differentiates every formula for an implicit solve, and the argument of Diff."""
        def jumps(a):
            if a[0] in ('data', 'if') or a[0] == 'fn' and a[1] in ('lt', 'le', 'eq', 'floor', 'frac', 'switch'):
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
        self.canvas = {'columns': c.get('columns'), 'bookmarks': c.get('bookmarks', True), 'loops': c.get('loops', True), 'join_loops': c.get('join_loops', True),
                       'captions': c.get('captions', True), 'loop_strength': c.get('loop_strength', False)}
        self.roles = {}
        if not isinstance(self.canvas['loop_strength'], (bool, str)):
            raise MkyError("canvas.loop_strength is true, false or the result to weigh loops by, such as 'swing Y'")
        for key in ('captions', 'join_loops'):
            if not isinstance(self.canvas[key], bool):
                raise MkyError(f"canvas.{key} is {c[key]!r}; use true or false")
        chosen = self.canvas['loops'] if isinstance(self.canvas['loops'], list) else []
        self.chosen = [{'through': x} if isinstance(x, list) else x for x in chosen]
        if not isinstance(self.canvas['loops'], (bool, list)) or not all(isinstance(x, dict) and isinstance(x.get('through'), list) for x in self.chosen):
            raise MkyError("canvas.loops is true, false or a list such as [{title: Debt burden, through: [Loans, Int_L, Lend]}]")
        start = c.get('start_here', True)
        if not isinstance(start, bool) and not (isinstance(start, list) and all(isinstance(x, str) for x in start)):
            raise MkyError('canvas.start_here is true, false or a list of things to try, each a text in quotes')
        self.canvas.update(start_here=start is not False, steps=[' '.join(x.split()) for x in start] if isinstance(start, list) else [],
                           controls=list(c.get('controls') or []))
        for n in self.canvas['controls']:
            if n not in self.params or 'series' in self.params[n]:
                self.bad.found.append(f"canvas.controls: {n!r} is not one of the model's parameters{near(n, self.params)}")
        first = c.get('opens_with')
        if first is not None and (not self.menu or first not in self.menu):
            raise MkyError(f"canvas.opens_with is {first!r}; " + (f"use one of the scenarios: {', '.join(self.menu)}" if self.menu else 'it names one of the scenarios, and this model has none'))
        self.opens_on = self.menu.index(first) if first is not None else None
        for key, allowed in (('tables', 'top left right bottom'), ('plots', 'dashboard right left bottom top'),
                             ('spacing', 'normal compact wide'), ('arrange', 'wide down across')):
            v = c.get(key) or allowed.split()[0]
            if v not in allowed.split():
                raise MkyError(f"canvas.{key} is {v!r}; use {', '.join(allowed.split())}")
            self.canvas[key] = v
        self._views(c)
        self.canvas['ratio'] = shape_of(c.get('ratio'))
        if self.canvas['ratio'] and self.canvas['arrange'] != 'wide':
            raise MkyError(f"canvas.ratio needs arrange: wide; {self.canvas['arrange']} puts every section in one line")
        self.nodes = self.targets()
        self._boxes(c.get('boxes'))
        self.sections, taken = [], {}
        known = {'equations': set(self.nodes), 'tables': {t['name'] for t in self.tables}, 'plots': {p['title'] for p in self.plots}}
        for s in [*(c.get('sections') or []), *([{'title': 'For the balance sheets', 'made': True, 'equations': [*self.early, *self.read.values()],
                                                  'note': 'Copies of totals over agents, which the tables read in place of the totals themselves. Nothing else uses them.'}] if self.read else [])]:
            section = {'title': str(s.get('title') or ''), 'note': str(s.get('note') or '').strip(), 'made': bool(s.get('made')), 'rest': bool(s.get('rest'))}
            for kind, names in known.items():
                section[kind] = [x for n in s.get(kind) or [] for x in [*([t for t, user in self.totals.items() if user == n] if kind == 'equations' else ()), n]]
                for n in section[kind]:
                    if n not in names:
                        why = ' (it is drawn in its Godley table)' if n in self.stocks else near(n, names)
                        self.bad.found.append(f"canvas section '{section['title']}': {n!r} is not one of the model's {kind}{why}")
                    elif (kind, n) in taken:
                        self.bad.found.append(f"canvas: {n!r} is in two sections")
                    taken[kind, n] = len(self.sections)
            self.sections.append(section)
        self.dashboard = bool(self.plots) and self.canvas['plots'] == 'dashboard'
        if self.dashboard:
            for s in self.sections:
                if s['plots']:
                    self.warnings.append(f"canvas section '{s['title']}' lists plots, but every plot is on the dashboard. Leave them out, or set canvas.plots to right to draw them in the sections")
                    s['plots'] = []
            self.sections = [s for s in self.sections if any(s[k] for k in known)]
            taken.update({('plots', p['title']): None for p in self.plots})
        rest = {'title': 'Other' if not all(s['made'] for s in self.sections) else 'Model' if self.sections else '', 'note': '', 'made': False,
                **{k: [n for n in seq if (k, n) not in taken] for k, seq in
                   (('equations', list(self.nodes)), ('tables', [t['name'] for t in self.tables]), ('plots', [p['title'] for p in self.plots]))}}
        if any(rest[k] for k in known) or not self.sections:
            self.sections.append(rest)
        self.sections.sort(key=lambda s: s['made'])                     # what the compiler wrote comes last
        self.section_of = {n: i for i, s in enumerate(self.sections) for n in s['equations']}
        self.chains = self.spec.get('chain_config') or {}
        self.links = {} if self.bad.found else self.connect(self.chains.get('default') or 'planar')

    def _views(self, c):
        """Bookmarks and tabs asked for. Views hold ('plot' or 'table', its title) and ('equation', name); tabs hold titles, names and texts."""
        plots, tables = [p['title'] for p in self.plots], {t['name']: t['title'] for t in self.tables}
        home = {x: t['title'] for t in reversed(self.tables) for x, _ in t['cols']}

        def titled(key, example):
            given = c.get(key) or []
            if not isinstance(given, list) or not all(isinstance(x, dict) and str(x.get('title') or '').strip() for x in given):
                raise MkyError(f'canvas.{key} is a list such as {example}')
            names = [str(x['title']).strip() for x in given]
            if len(set(names)) < len(names):
                raise MkyError(f'canvas.{key}: two have the same title')
            return zip(names, given)

        def listed(where, x, key):
            v = x.get(key) or []
            return [str(n) for n in v] if isinstance(v, list) else [str(v)]
        self.canvas['views'] = []
        for title, x in titled('views', '[{title: Credit story, show: [Lend, Loans, Debt to output]}]'):
            show = []
            for n in listed(title, x, 'show'):
                thing = (('plot', n) if n in plots else ('table', tables[n]) if n in tables else ('table', home[n]) if n in home else
                         ('equation', n) if n in self.eqs or n in self.derivs else None)
                if thing is None:
                    self.bad.found.append(f"canvas view '{title}': {n!r} is not the name of an equation, stock or table, or the title of a plot"
                                          + (' (a parameter can be drawn in many places)' if n in self.params else ''))
                show.append(thing)
            if not show:
                raise MkyError(f"canvas view '{title}' shows nothing; list equations, stocks, tables or plots under show")
            self.canvas['views'].append({'title': title, 'show': show})
        if c.get('tabs', True) in (True, None):
            self.canvas['tabs'] = [{'title': DASHBOARD, 'plots': plots, 'tables': [], 'controls': self.canvas['controls'],
                                    'notes': [str(n) for n in self.spec.get('notes') or []], 'usual': True}] if plots else []
            return
        self.canvas['tabs'] = []
        for title, x in titled('tabs', '[{title: Dashboard, plots: [Output], controls: [r_L], notes: ["What to look for."]}]'):
            tab = {'title': title, **{k: listed(title, x, k) for k in ('plots', 'tables', 'controls', 'notes')}, 'usual': False}
            for key, allowed, what in (('plots', plots, "the title of one of the model's plots"), ('tables', tables, "one of the model's tables"),
                                       ('controls', [n for n in self.params if 'series' not in self.params[n]], "one of the model's parameters")):
                for n in tab[key]:
                    if n not in allowed:
                        self.bad.found.append(f"canvas tab '{title}': {n!r} is not {what}{near(n, allowed)}")
            if not any(tab[k] for k in ('plots', 'tables', 'controls', 'notes')):
                raise MkyError(f"canvas tab '{title}' is empty; give it plots, tables, controls or notes")
            self.canvas['tabs'].append(tab)

    def _boxes(self, given):
        """
        Equations drawn as one box, as {title, names, gives, takes, face}. The last of names is what the box gives; takes is what
        its equations use that moves and is not worked out in it. face is false, or what its plot has on the horizontal axis if that is chosen.
        """
        self.boxes, self.boxed, order = [], {}, {n: i for i, n in enumerate([*self.states, *self.eqs])}
        if given is not None and (not isinstance(given, list) or not all(isinstance(b, (str, dict)) for b in given)):
            raise MkyError('canvas.boxes is a list of equations, such as [g_w], or of {title: Investment plan, equations: [inv_target, inv_rate]}')
        for b in given or []:
            b = {'equations': [b]} if isinstance(b, str) else b
            names = b.get('equations')
            names = [names] if isinstance(names, str) else names
            if isinstance(names, list):
                names = [x for n in names for x in (*(t for t, user in self.totals.items() if user == n and t not in names), n)]
            with self.bad:
                if not isinstance(names, list) or not names:
                    raise MkyError('canvas.boxes: a box needs equations, such as {title: Investment plan, equations: [inv_target, inv_rate]}')
                where = f"canvas.boxes '{b.get('title') or names[-1]}'"
                for n in names:
                    if n not in self.nodes or n in self.whole and not self.agents:
                        raise MkyError(f'{where}: {n!r} is not an equation that can be drawn in a box'
                                       + (' (it is drawn in its Godley table)' if n in self.stocks else ' (it is solved together with others)' if n in self.whole else near(n, self.nodes)))
                    if n in self.boxed or names.count(n) > 1:
                        raise MkyError(f'{where}: {n} is already in a box')
                rate = lambda n: names_in(self.eqs[n] if n in self.eqs else self.derivs[n])
                loose = [n for n in names[:-1] if not any(n in rate(u) for u in names if u != n)]
                if loose:
                    raise MkyError(f'{where}: nothing else in the box uses {loose[0]}. What a box gives is its last equation, {names[-1]}')
                takes = sorted({m for n in names for m in rate(n) if m in order and m not in names}, key=order.get)
                face = b.get('plot', True)
                if not isinstance(face, bool) and face != 'time' and face not in takes:
                    raise MkyError(f"{where}: plot is {face!r}; use true, false, time or one of what the box takes{f' ({', '.join(takes)})' if takes else ''}")
                self.boxes.append({'title': str(b.get('title') or self.info[names[-1]]['tip'] or self.info[names[-1]]['label']), 'names': names, 'gives': names[-1], 'takes': takes, 'face': face})
                self.boxed.update({n: self.boxes[-1] for n in names})

    def outside(self, n):
        """The name by which an equation stands on the canvas: what its box gives, or its own."""
        return self.boxed[n]['gives'] if n in self.boxed else n

    def keeps_boxes(self, names, new, ring=False):
        """Whether a stretch of a loop that works out new goes through each of its boxes from end to end."""
        for b in self.boxes:
            on = [i for i, n in enumerate(names) if n in b['names']]
            if on and any(names[i] in new for i in on):
                if ring and b['gives'] in names:        # a loop has no first name of its own
                    k = names.index(b['gives']) + 1
                    names = names[k:] + names[:k]
                    on = [i for i, n in enumerate(names) if n in b['names']]
                if names[on[-1]] != b['gives'] or on != [*range(on[0], on[-1] + 1)] or not all(names[i] in new for i in on) or ring and len(on) == len(names):
                    return False
        return True

    def thin(self, names, new):
        """A stretch of a loop without what is worked out inside a box on it."""
        return [n for n in names if n not in new or self.outside(n) == n]

    def _enter_boxes(self):
        """Puts what comes round a loop first among what a box takes, which is in the middle of its edge, and on its plot."""
        for b in self.boxes:
            here = [loop[i - 1] for loop, new in self.loops for i, n in enumerate(loop) if n in b['names'] and n in new and loop[i - 1] in b['takes']]
            b['takes'].sort(key=lambda n: here.index(n) if n in here else len(here))
            if b['face'] is True:
                b['face'] = here[0] if here else b['takes'][0] if len(b['takes']) == 1 else 'time'
        for k, (loop, new) in enumerate(self.loops, 1):
            if not self.keeps_boxes(loop, new, True) and not any(k in f['numbers'] for f in self.figures):
                b = next(b for b in self.boxes if {*b['names']} & new and {*b['names']} & {*loop})
                raise MkyError(f"canvas.boxes '{b['title']}': loop {k} ({' -> '.join(loop)}) goes through only part of it. Draw only {b['gives']} as a box, or list equations that the loop passes one after the other")
        apart = [b for b in self.boxes if b['gives'] not in self.added and not any(b['gives'] in new for _, new in self.loops)]
        self.warnings += [f"canvas.boxes '{b['title']}' is on no loop that is drawn, so what it does to the rest is hard to see. Box an equation of a loop, or list a loop through {b['gives']}" for b in apart]

    def connect(self, name):
        """The named way of joining equations, as {equation: the equation it is drawn into}."""
        named = self.chains.get('named_configurations') or {}
        key = str(name)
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
        wanted = [pair for path in config.get('chains') or [] for pair in zip(path, path[1:])]
        links = {}
        for a, b in wanted:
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
        hidden = (set() if self.agents else self.whole) | {n for c in self.solved if not c['exact'] or len(c['by']) > 1 for n in c['steps']}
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

    def takes(self, n):
        """The names in the formula of an equation or in the change of a stock."""
        return names_in(self.eqs[n] if n in self.eqs else self.rate(n))

    def between(self, a, b, loop):
        """What the compiler wrote between two names that the author links: lags, closing balances and totals over agents."""
        came, todo = {b: None}, [b]
        for n in todo:
            for x in self.takes(n):
                if x == a:
                    path = [n]
                    while path[-1] != b:
                        path.append(came[path[-1]])
                    return path[:-1]
                if x in self.added and x not in came and x not in loop and (x in self.eqs or x in self.states):
                    came[x] = n
                    todo.append(x)
        return []

    def chosen_loops(self):
        """The loops the author asked for, as [(loop, title)], each checked link by link."""
        out, place = [], {n: i for i, n in enumerate([*self.states, *self.eqs])}
        wrong = Gather()
        for x in self.chosen:
            loop = list(x['through'])
            loop = loop[:-1] if len(loop) > 1 and loop[0] == loop[-1] else loop
            where = f"canvas.loops '{x['title']}'" if x.get('title') else 'canvas.loops'
            odd = [n for n in loop if n not in place]
            if odd or len(loop) < 2 or len({*loop}) < len(loop):
                wrong.found.append(f'{where}: ' + (f'{odd[0]!r} is not one of the stocks or equations{near(odd[0], place)}' if odd else 'name at least two variables, each once'))
                continue
            loop = x['through'] = [n for a, b in zip(loop, loop[1:] + loop[:1]) for n in [a, *self.between(a, b, loop)]]
            for a, b in zip(loop, loop[1:] + loop[:1]):
                if a not in self.takes(b):
                    wrong.found.append(f'{where}: {b} does not use {a}, so there is no link from {a} to {b}; mky.loops(spec) lists the loops there are')
            k = loop.index(min(loop, key=place.get))
            out.append((loop[k:] + loop[:k], str(x.get('title') or '')))
        wrong.stop()
        return out

    def _expect(self, spec):
        """The results the model must show, checked for sense here and against a run by verify."""
        given, self.expected = spec.get('expect') or [], []
        if not isinstance(given, list) or not all(isinstance(x, dict) for x in given):
            self.bad.found.append('expect is a list, with entries such as {measure: last debt_ratio, above: 1.5, says: Debt keeps growing}')
            return
        known = {'t', *self.info}
        for k, x in enumerate(given, 1):
            where = f"expect, {x.get('says') or x.get('measure') or k}"
            with self.bad:
                self._claim(x, where, known)
                if x.get('when') is not None:
                    if not isinstance(x['when'], dict):
                        raise MkyError(f'{where}: when is a condition, such as {{scenario: baseline, measure: max debt_ratio, above: 2}}')
                    if {'when', 'margin', 'says'} & {*x['when']}:
                        raise MkyError(f'{where}: when takes the keys of a claim, except says, margin and when')
                    self._claim(_condition(x), f'{where}, when', known)
                self.expected.append(x)

    def _claim(self, x, where, known):
        """Checks one claim about a run, or the condition for one."""
        for key in ('scenario', 'minus'):
            if x.get(key) is not None and x[key] not in self.menu:
                raise MkyError(f"{where}: {key} is {x[key]!r}, which is not one of the scenarios{near(x[key], self.menu)}")
        for n in x.get('set') or {}:
            if n not in self.params and n not in self.states and n not in self.bases:
                raise MkyError(f'{where}: sets {n}, which is not a parameter or stock{near(n, [*self.params, *self.states])}')
        if sum(x.get(kind) is not None for kind in ('measure', 'steady', 'behavior')) != 1:
            raise MkyError(f'{where}: write one of measure, such as min Y, steady, such as [Y, debt_ratio], and behavior, such as {{Y: growing swings}}')
        if x.get('from') is not None and x.get('measure') is not None:
            raise MkyError(f"{where}: from goes into the measure itself: '{x['measure']} from {x['from']}'")
        if x.get('from') is not None and (x.get('behavior') is None or not _is_number(x['from']) and x['from'] not in self.params):
            raise MkyError(f"{where}: from is {x['from']!r}; with behavior, it is the time to judge from, as a number or the name of a parameter")
        if x.get('behavior') is not None:
            names = x['behavior']
            if not isinstance(names, dict) or not names:
                raise MkyError(f'{where}: behavior gives each variable a shape, such as {{Y: growing swings}}')
            if {'above', 'below', 'between', 'minus', 'within'} & {*x}:
                raise MkyError(f'{where}: behavior takes no number to compare with; put measure in an entry of its own')
            for n, kind in names.items():
                if kind not in SHAPES:
                    raise MkyError(f"{where}: {kind!r} is not a shape{near(kind, SHAPES)}; use {', '.join(SHAPES)}")
        elif x.get('steady') is not None:
            names = x['steady'] if isinstance(x['steady'], list) else [x['steady']]
            if {'above', 'below', 'between', 'minus'} & {*x}:
                raise MkyError(f'{where}: steady takes only within, the largest share by which a variable may leave its opening value')
            if not _is_number(x.get('within', 0.001)):
                raise MkyError(f"{where}: within is {x['within']!r}; write a number, such as 0.001")
        else:
            try:
                names = [measured(x['measure'], known, self.dates())[1]]
            except MkyError as e:
                raise MkyError(f'{where}: {e}') from None
            ends = [k2 for k2 in ('above', 'below', 'between') if x.get(k2) is not None]
            if len(ends) != 1:
                raise MkyError(f'{where}: write one of above, below and between')
            v = x[ends[0]]
            v = v if ends[0] == 'between' and isinstance(v, list) else [v]
            if len(v) != (2 if ends[0] == 'between' else 1) or not all(isinstance(y, (int, float)) for y in v):
                raise MkyError(f"{where}: {ends[0]} is {x[ends[0]]!r}; write {'two numbers, such as [93, 95]' if ends[0] == 'between' else 'a number'}")
        for n in names:
            if n not in known:
                raise MkyError(f'{where}: {n} is not in the model{near(n, known)}')
        if x.get('margin') is not None and x.get('measure') is None:
            raise MkyError(f'{where}: margin goes with measure only, as how near to its limit counts for neither side')
        if x.get('margin') is not None and (not _is_number(x['margin']) or not float(x['margin']) > 0):
            raise MkyError(f"{where}: margin is {x['margin']!r}; write a number above 0, how near to the limit counts for neither side")

    def dates(self):
        """Names that a measure can give as a time: parameters, and when the chosen scenario starts and ends."""
        return [*self.params, *(n for n in (STARTS, ENDS) if n in self.eqs)]

    def _stress(self, spec):
        """The settings stress moves when it is given none, each with its lowest and highest value."""
        given, self.ranges = spec.get('stress') or {}, {}
        if not isinstance(given, dict):
            self.bad.found.append('stress gives each setting its lowest and highest value, such as {r_L: [0.01, 0.12]}')
            return
        for n, ends in given.items():
            with self.bad:
                if n in self.selectors or n == SCENARIO:
                    raise MkyError(f'stress: {n} chooses the scenario, which each entry of expect names for itself')
                if n not in self.params and n not in self.states and n not in self.bases:
                    raise MkyError(f'stress: {n} is not a parameter or opening stock{near(n, [*self.params, *self.states])}')
                self.ranges[n] = _ends(n, ends)

    def _fit(self, spec):
        """What fit may change and what it has to match, as the spec gives them."""
        given = spec.get('fit') or {}
        self.fit = {'free': {}, 'match': []}
        if not isinstance(given, dict):
            self.bad.found.append('fit needs free, the settings to find with their ranges, and match, a list of what they must match')
            return
        for n, ends in (given.get('free') or {}).items():
            with self.bad:
                if n not in self.params and n not in self.states and n not in self.bases:
                    raise MkyError(f'fit: {n} is not a parameter or opening stock{near(n, [*self.params, *self.states])}')
                self.fit['free'][n] = _ends(n, ends)
        for x in given.get('match') or []:
            with self.bad:
                self.fit['match'].append(self.target(x))

    def target(self, x):
        """One thing that fit has to match, checked."""
        if not isinstance(x, dict) or ('path' in x) == ('measure' in x):
            raise MkyError("fit: each entry of match is {measure: mean jobless, value: 0.06, give: 0.01} or {path: infl, to: infl_data}")
        names = ['t', *(n for n in self.info if n not in self.whole)]
        if 'path' in x:
            for k in ('path', 'to'):
                if x.get(k) not in names:
                    raise MkyError(f'fit: {k} is {x.get(k)!r}, which is not a variable with one number at a time{near(str(x.get(k)), names)}')
        else:
            if 'value' not in x:
                raise MkyError(f"fit: {x['measure']} needs the value to match")
            for what in (x['measure'], *([] if _is_number(x['value']) else [x['value']])):
                measured(what, names, self.dates())
        for k in ('give', 'from'):
            if k in x and (not _is_number(x[k]) or k == 'give' and float(x[k]) < 0):
                raise MkyError(f'fit: {k} is {x[k]!r}; write a number')
        return dict(x)

    def worth_drawing(self, found):
        """
        The loops worth drawing, as [(loop, the names worked out on it)]: the author's own and no others or, if none are listed, the one
        with most equations, then any that adds an integral or two equations, or a single one that goes out and back through one table.
        Each equation is worked out once, and tables work out their own stocks.
        """
        done, out, place = set(), [], {n: i for i, n in enumerate([*self.states, *self.eqs])}
        for loop, _ in self.chosen_loops():
            new = {n for n in loop if n not in self.stocks and n not in done}
            if new:                                                     # one with nothing of its own is reported with the others that are not drawn
                out.append((loop, new))
                done |= new
        while True:
            best = None
            for loop in () if self.chosen else found:
                new = [n for n in loop if n not in self.stocks and n not in done]
                own = [n for n in new if n not in self.added]
                gaps = sum(n not in new and loop[i - 1] in new for i, n in enumerate(loop))
                if len(own) < 2 and not any(n in self.states for n in own) and not (own and all(n in self.stocks for n in loop if n not in new) and gaps == 1):
                    continue
                if not self.keeps_boxes(loop, {*new}, True):
                    continue
                key = (-len(new), gaps, len(loop), [place[n] for n in loop])
                if best is None or key < best[0]:
                    best = key, loop, set(new)
            if best is None:
                return out
            out.append(best[1:])
            done |= best[2]

    def drawn_loops(self, found):
        """
        worth_drawing, with loops that share a stretch put side by side unless join_loops is false. figures says which are drawn as one: the
        stretch both run through in the middle, one loop above it, the other below, and maybe a second path beside a lane.
        """
        free, self.figures = self.worth_drawing(found), []
        while self.canvas['join_loops']:                                # the pair with most equations first
            best = None
            for (a, x), (b, y) in itertools.combinations(free, 2):
                cut = shared(a, b, x | y, self.stocks)
                if cut and all(self.keeps_boxes(lane, x | y) for lane in cut) and (best is None or len(x | y) > best[0]):
                    best = len(x | y), (a, x), (b, y), cut
            if best is None:
                break
            _, one, two, lanes = best
            free = [f for f in free if f[0] not in (one[0], two[0])]
            self.figures.append({'loops': [one, two], 'lanes': dict(zip(('middle', 'top', 'bottom'), lanes)), 'side': None})
        done = {n for f in self.figures for _, new in f['loops'] for n in new}
        for f in self.figures:
            f['side'] = self.second_path(found, f, done)
            done |= {*f['side']['names']} if f['side'] else set()
        singles = []
        for loop, new in free:                                          # what an inner lane took is no longer worked out here
            new = new - done
            if len(new) > 1 or new and not any(n in done for n in loop):
                singles.append(([(loop, new)], None))
        groups = [(f['loops'] + ([(f['side']['loop'], {*f['side']['names']})] if f['side'] else []), f) for f in self.figures] + singles
        out = []
        for members, f in sorted(groups, key=lambda g: self.loop_home({n for _, new in g[0] for n in new})):    # numbered as they are met on the canvas
            if f:
                f['numbers'] = [len(out) + k for k in range(1, len(members) + 1)]
            out += members
        return out

    def second_path(self, found, f, done):
        """The longest other way from one place on a lane to a later one, through equations not drawn yet: one the author asked for, if any are listed."""
        best, asked = None, [x for x, _ in self.chosen_loops()]
        here = {n for _, new in f['loops'] for n in new}                # a path can only end at an equation worked out on this figure
        for loop in asked or found:
            for lane, names in f['lanes'].items():
                for i, u in enumerate(loop):
                    if u not in names or u in self.stocks or loop[(i + 1) % len(loop)] in names:
                        continue
                    run = []
                    for n in loop[i + 1:] + loop[:i + 1]:
                        if n in done or n in self.stocks:
                            break
                        run.append(n)
                    rank = len(run)
                    if (run and n in names and n in here and n not in self.stocks and names.index(n) > names.index(u) and len(run) <= SECOND_PATH
                            and names[names.index(n) - 1] != run[-1] and self.keeps_boxes(run, {*run}) and self.outside(u) == u and (best is None or rank > best['rank'])):
                        best = {'names': run, 'lane': lane, 'start': u, 'end': n, 'rank': rank}
        if best:                                                        # the loop it closes: along the lanes, but by the second path
            whole = f['lanes']['middle'] + f['lanes']['bottom' if best['lane'] == 'bottom' else 'top']
            best['loop'] = whole[:whole.index(best['start']) + 1] + best['names'] + whole[whole.index(best['end']):]
        return best

    def apart(self, drawn, k):
        """Why loop k of those drawn is a ring of its own, or None if it is part of a joined figure."""
        (loop, new), others = drawn[k - 1], [(j, x, y) for j, (x, y) in enumerate(drawn, 1) if j != k]
        if any(k in f['numbers'] for f in self.figures):
            return None
        if not others:
            return 'it is the only loop drawn'
        if not self.canvas['join_loops']:
            return 'canvas.join_loops is false'
        numbers = lambda js: listed([str(j) for j in js])
        for f in self.figures:
            why = self.no_second_path(loop, f, drawn)
            if why:
                pair = f['numbers'][:2]
                return f'loops {numbers(pair)} are a pair already. A third can join only as a short way round part of one of them, and this one {why}'
        for j, x, y in others:
            both = [n for n in loop if n in x and n not in self.stocks]
            if both:
                cut = shared(loop, x, new | y, self.stocks)
                return f'it shares {listed(both)} with loop {j}, but ' + (
                    'a box on them is not passed from end to end' if cut else
                    'has no other equation' if {*loop} - {*x} <= self.stocks else
                    f'loop {j} has no other equation' if {*x} - {*loop} <= self.stocks else
                    'not as one stretch that each comes to and leaves by an equation of its own')
        meets = {n: j for j, x, _ in others for n in loop if n in x}
        return 'it shares no equation with another drawn loop' + (f', only {balances([*meets])}' if meets else '')

    def no_second_path(self, loop, f, drawn):
        """What keeps a loop from being the second path of a figure, by the rules of second_path, or None if they share no equation."""
        lanes = f['lanes']
        on = {n for names in lanes.values() for n in names}
        if not any(n in on and n not in self.stocks for n in loop):
            return None
        k = next(i for i, n in enumerate(loop) if n in on and loop[(i + 1) % len(loop)] not in on) if any(n not in on for n in loop) else None
        if k is None:
            return 'has no equation that they do not draw'
        turned, runs = loop[k + 1:] + loop[:k + 1], []                  # what is off the lanes, each with where it leaves and comes back
        for n, before in zip(turned, turned[-1:] + turned[:-1]):
            if n not in on:
                if before in on:
                    runs.append([before, [], None])
                runs[-1][1].append(n)
            elif before not in on:
                runs[-1][2] = n
        if len(runs) > 1:
            return f'leaves them {len(runs)} times, at {listed([u for u, _, _ in runs])}'
        (u, run, n), = runs
        held = [x for x in (u, *run, n) if x in self.stocks]
        elsewhere = {x: j for j, (_, new) in enumerate(drawn, 1) if j not in f['numbers'] for x in run if x in new and drawn[j - 1][0] != loop}
        if n not in {x for _, new in f['loops'] for x in new} and n not in self.stocks:
            return f'comes back at {n}, which is drawn on another loop'
        if held:
            return f'passes {balances(held)}'
        if elsewhere:
            x, j = next(iter(elsewhere.items()))
            return f'needs {x}, which is drawn on loop {j}'
        if len(run) > SECOND_PATH:
            return f'has {len(run)} equations of its own, where {SECOND_PATH} fit'
        same = [names for names in lanes.values() if u in names and n in names]
        if not same:
            return f'leaves at {u} and comes back at {n}, on another part of the figure'
        if u == n:
            return f'leaves and comes back at the same place, {u}'
        if all(names.index(n) <= names.index(u) for names in same):
            return f'comes back at {n}, which is before {u}, where it leaves'
        if f['side']:
            return f"finds that place taken by loop {f['numbers'][2]}"
        return 'does not pass a box on its way from end to end'

    def effect(self, a, b):
        """Whether a rise in a raises (1), lowers (-1) or does not move (0) b, at the opening values."""
        if self.opening is None:
            self.opening = env = self.start()
            for n in self.order:
                try:
                    env[n] = self.calculate(n, env)
                except (ArithmeticError, ValueError, TypeError, NotImplementedError):
                    env[n] = math.nan
        env = self.opening
        f = self.eqs.get(b) or self.rate(b)
        try:
            if a in self.whole or b in self.whole:                      # all agents together, and far enough for some of them to change their minds
                import numpy as np
                h = 0.01 * max(float(np.nanmax(np.abs(env[a]))), 1e-9)
                up = evaluate(f, {**env, a: env[a] + h}) - evaluate(f, {**env, a: env[a] - h})
                up = float(np.nanmean(up)) if np.isfinite(up).any() else 0
            else:
                h = 1e-6 * max(1, abs(env[a]))
                up = evaluate(f, {**env, a: env[a] + h}) - evaluate(f, {**env, a: env[a] - h})
        except (ArithmeticError, ValueError, TypeError, NotImplementedError):
            return 0
        return 0 if not abs(up) > 1e-14 else 1 if up > 0 else -1

    def moves(self, names, first=1):
        """Which way each of a chain of variables moves when the first one does."""
        out = [first]
        for a, b in zip(names, names[1:]):
            out.append(out[-1] * self.effect(a, b))
        return out

    def loop_kind(self, loop):
        """Whether a rise anywhere on a loop comes back as a further rise or as a fall, at the opening values."""
        return {1: 'reinforcing', -1: 'balancing', 0: 'no effect at the start'}[self.moves(loop + loop[:1])[-1]]

    def of_loop(self, loop, what):
        """What the author wrote about a loop: its title, or what it says."""
        return next((str(x.get(what) or '') for x in self.chosen if {*x['through']} == {*loop}), '')

    def beside_loops(self):
        """
        How equations are joined when there are loops, as {equation: where it is used}: as chain_config says, and
        any other equation that a loop uses straight into that loop, while what hangs there stays small.
        """
        on = {n: self.loop_home(new) for _, new in self.loops for n in new}
        links = {a: b for a, b in self.links.items() if a not in on}
        if str(self.chains.get('default')) == 'planar':
            return links
        uses = lambda n: len(names_in(self.eqs[n] if n in self.eqs else self.derivs[n]))
        size = dict.fromkeys(on, 0)
        while joined := [a for a, b in links.items() if b in on and a not in on]:
            for a in joined:
                on[a], size[a] = on[links[a]], size[links[a]] + uses(a)
        rest = [n for n in [*reversed(self.order), *(n for n in self.states if n not in self.stocks)] if n not in on and n not in links and n not in self.added]
        while True:
            found = None
            for n in rest:
                home = next((u for u in self.nodes[n] if u in on and self.section_of[n] in (on[u], self.section_of[u])), None)
                if home is not None:
                    leaves = size[home] + uses(n)
                    if leaves <= 6:
                        found = n, home, leaves
                        break
            if not found:
                return links
            n, links[n], size[n] = found[0], found[1], found[2]
            on[n] = on[links[n]]
            size[links[n]] = size[n]
            rest.remove(n)

    def _emptied(self):
        """Says which sections are not drawn, because loops take their equations to other sections."""
        joined = [{n for k in f['numbers'] for n in self.loops[k - 1][1]} for f in self.figures]
        rings = joined + [new for k, (_, new) in enumerate(self.loops, 1) if not any(k in f['numbers'] for f in self.figures)]
        homes = {n: self.loop_home(new) for new in rings for n in new}
        for i, s in enumerate(self.sections):
            if s['title'] and not s['made'] and not s.get('rest') and s['equations'] and not s['tables'] and not s['plots'] and i not in homes.values() and all(n in homes for n in s['equations']):
                to = ', '.join(f"'{self.sections[k]['title']}'" for k in sorted({homes[n] for n in s['equations']}))
                self.warnings.append(f"canvas section '{s['title']}' is not drawn: all its equations are on loops drawn in {to}. Leave it out, or list more of a loop's equations in it")

    def loop_home(self, new):
        """The section a loop is drawn in: the one that lists most of its equations."""
        homes = [self.section_of[n] for n in new]
        return min(set(homes), key=lambda k: (-homes.count(k), k))


def listed(names):
    return ' and '.join([', '.join(names[:-1])] * (len(names) > 1) + names[-1:])


def balances(stocks):
    return f"the balance{'s' * (len(stocks) > 1)} {listed(stocks)}, which {'a table works' if len(stocks) == 1 else 'tables work'} out"


SECOND_PATH = 4                                         # the most equations on a second path beside a lane


def shared(a, b, new, stocks):
    """(the stretch both loops run through, the rest of a, the rest of b), or None if they do not share just one."""
    common = {n for n in a if n in b and n not in stocks}
    best = None
    for i, n in enumerate(a):
        if n not in common or n not in new:
            continue
        p, q, run = a[i:] + a[:i], b[b.index(n):] + b[:b.index(n)], []
        for x, y in zip(p, q):
            if x != y:
                break
            run.append(x)
        if common <= {*run} and (best is None or len(run) > len(best[0])):
            best = run, p[len(run):], q[len(run):]
    if best is None or not best[1] or not best[2] or best[1][-1] == best[2][-1]:
        return None
    if best[0][-1] not in new or best[1][0] not in new or best[2][0] not in new:
        return None                                     # a wire has to run round each end
    return best


def parts(a):
    """The formulas directly inside a formula."""
    if a[0] in ('var', 'num', 'const', 'time', 'data'):
        return []

    def walk(x):
        if isinstance(x, tuple) and x:
            return [x] if isinstance(x[0], str) else [y for z in x for y in walk(z)]
        return []
    return [y for x in a[1:] for y in walk(x)]


def throughout(a):
    """A formula and every formula inside it."""
    return [a, *(y for x in parts(a) for y in throughout(x))]


PURE = ('', 'dimensionless', 'fraction', 'ratio', 'percent', 'share', 'index', 'none', '1', '%')


def minsky_unit(unit):
    """A unit Minsky can read, such as $/year or kg m^2/s. Pure numbers have none."""
    u = str(unit or '').strip()
    if u.lower() in PURE:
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
        minus = lambda x: x[0] == 'sum' and not x[1] and len(x[2]) == 1         # -tax * Y is read as (-tax) * Y
        if any(map(minus, (*a[1], *a[2]))):
            k = math.prod(-1 for x in (*a[1], *a[2]) if minus(x))
            return [(k * c, x) for c, x in linear(ratio(*(tuple(x[2][0] if minus(x) else x for x in side) for side in a[1:])))]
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


def with_sums(x, classes):
    """Write Sum(q, W_{q}) out as (W_low + W_top), over the labels that for_each gives q."""
    if isinstance(x, dict):
        return {k: with_sums(v, classes) for k, v in x.items()}
    if isinstance(x, list):
        return [with_sums(v, classes) for v in x]
    at = re.search(r'(?<!\w)Sum\s*\(', x) if isinstance(x, str) else None
    if not at:
        return x
    deep, end = 1, at.end()
    while end < len(x) and deep:
        deep += {'(': 1, ')': -1}.get(x[end], 0)
        end += 1
    name, comma, body = (y.strip() for y in x[at.end():end - 1].partition(','))
    if deep:
        raise MkyError(f'{x}: a bracket of Sum( is not closed')
    if not comma or name not in classes:
        known = ' or '.join(classes)
        raise MkyError(f'{x}: Sum first names what it adds over, ' + (f'{known} here, as in Sum({next(iter(classes))}, x_{{{next(iter(classes))}}})' if classes else 'as in Sum(q, x_{q}), and for_each lists the labels of q'))
    if '{' + name + '}' not in body:
        raise MkyError(f'{x}: what Sum adds up does not contain {{{name}}}, so it is the same for every label')
    return f"{x[:at.start()]}({' + '.join(f'({with_sums(body.replace(chr(123) + name + chr(125), str(c)), classes)})' for c in classes[name])}){with_sums(x[end:], classes)}"


def repeat(spec):
    """Write anything containing {name} once per label of for_each. A value given as {label: value, ...} is a different one for each label."""
    if not isinstance(spec, dict):
        return spec
    classes = {str(k): v for k, v in (spec.get('for_each') or {}).items()}
    spec = with_sums(spec, classes)
    for name, labels in classes.items():
        tag = '{' + str(name) + '}'

        def fill(x, label):
            if isinstance(x, str):
                return x.replace(tag, str(label))
            if isinstance(x, dict):
                if x and {*map(str, x)} <= {*map(str, labels)}:
                    if len(x) < len(labels):
                        raise MkyError(f"for_each {name}: {x} gives no value for {', '.join(str(c) for c in labels if str(c) not in {*map(str, x)})}")
                    return fill({str(k): v for k, v in x.items()}[str(label)], label)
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


def tidied(a):
    """A formula without the sums and products that numbers alone make up, such as x - 0 and 0 - 0.04."""
    a = tuple(tidied(x) if isinstance(x, tuple) and x and isinstance(x[0], str) else tuple(_tidied(y) for y in x) if isinstance(x, tuple) else x for x in a) if a[0] != 'data' else a
    if a[0] not in ('sum', 'prod'):
        return a
    numbers_, rest = ([[x for x in side if (x[0] == 'num') == y] for side in a[1:]] for y in (True, False))
    over, under = ([x[1] for x in side] for side in numbers_)
    if a[0] == 'sum':
        k = round(math.fsum(over) - math.fsum(under), 12)
        return total(*rest) if rest[0] + rest[1] and not k else ('num', k) if not rest[0] + rest[1] else total(*([x for x in side if x != ('num', 0.0)] for side in a[1:]))
    if 0 in over + under:
        return a if 0 in under else ('num', 0.0)
    k = math.prod(over) / math.prod(under)
    return ('num', k) if not rest[0] + rest[1] else ratio(*(rest if k == 1 else ([x for x in side if x != ONE] for side in a[1:])))


def _tidied(x):
    return tidied(x) if isinstance(x, tuple) and x and isinstance(x[0], str) else tuple(map(_tidied, x)) if isinstance(x, tuple) else x


def with_functions(spec, bad):
    """
    Write each call of a function under functions out as its formula, with what it is given in place of its inputs. Names in the
    formula that are not inputs are the model's own.
    """
    given = spec.get('functions')
    if given is None:
        return spec
    spec, made = {k: v for k, v in spec.items() if k != 'functions'}, {}
    names = {n for k in ('parameters', 'state_variables', 'equations') for n, _ in entries(k, spec)}
    taken = {*ONE_ARG, *TWO_ARG, *MANY_ARG, *COMPARE, *CONSTANTS, 'log', 'pow', 'Piecewise', 'Switch', 'd', 'dlog', 'observed', 'fitted', 't', 'time'}
    if not isinstance(given, dict):
        bad.found.append('functions gives each name its inputs and its formula, such as {response: {inputs: [x, x0, slope], formula: slope * (x - x0)}}')
        return spec
    for f, d in given.items():
        with bad:
            inputs = d.get('inputs') if isinstance(d, dict) else None
            if not isinstance(inputs, list) or not inputs or not isinstance(d.get('formula'), str):
                raise MkyError(f'function {f}: write {{inputs: [x, x0, slope], formula: slope * (x - x0)}}')
            odd = [x for x in (f, *inputs) if not isinstance(x, str) or not re.fullmatch(r'[^\W\d]\w*', x)]
            if odd or len({*inputs}) < len(inputs):
                raise MkyError(f'function {f}: ' + (f'{odd[0]!r} is not a usable name; use letters, digits and _' if odd else 'it has two inputs with one name'))
            if f in names or f in taken:
                raise MkyError(f"function {f}: {'the model has a variable' if f in names else 'there is already a function'} of that name; choose another")
            unused = [x for x in inputs if not re.search(rf'(?<!\w){x}(?!\w)', d['formula'])]
            if unused:
                raise MkyError(f'function {f}: its formula does not use {unused[0]}')
            made[f] = inputs, d['formula']
    call = re.compile(r'(?<!\w)(' + '|'.join(map(re.escape, made)) + r')\s*\(') if made else None

    def expand(text, where, within=()):
        at = call.search(text)
        if not at:
            return text
        f, deep, start, args = at[1], 1, at.end(), []
        for k in range(at.end(), len(text)):
            deep += {'(': 1, ')': -1}.get(text[k], 0)
            if not deep or deep == 1 and text[k] == ',':
                args.append(text[start:k].strip())
                start = k + 1
            if not deep:
                break
        inputs, formula = made[f]
        if f in within:
            raise MkyError(f'{where}: function {f} uses itself')
        if deep:
            raise MkyError(f'{where}: a bracket of {f}( is not closed')
        if len(args) != len(inputs) or not all(args):
            raise MkyError(f"{where}: {f} takes {len(inputs)} input{'s' * (len(inputs) > 1)} ({', '.join(inputs)}), not {len([a for a in args if a])}")
        put_in = {x: a if re.fullmatch(r'\w+(\.\d*)?', a) else f'({a})' for x, a in zip(inputs, (expand(a, where, within) for a in args))}
        body = re.sub(r'(?<![\w.])[^\W\d]\w*', lambda w: put_in.get(w[0], w[0]), expand(formula, where, (*within, f)))
        return f'{text[:at.start()]}({body}){expand(text[k + 1:], where, within)}'

    def through(d, key, where):
        with bad:
            if isinstance(d.get(key), str) and call.search(d[key]):
                return {**d, key: show(tidied(Parser(expand(d[key], where), names).parse()))}
        return d
    if made:
        for section, key in (('equations', 'formula'), ('state_variables', 'initial')):
            if spec.get(section):
                spec[section] = {n: through(d, key, n) for n, d in entries(section, spec)}
        for section, key, name in (('derivatives', 'formula', 'state_for'), ('payments', 'amount', 'label')):
            if isinstance(spec.get(section), list):
                spec[section] = [through(d, key, f"{'the rate of' if name == 'state_for' else 'payment'} {d.get(name)}") if isinstance(d, dict) else d for d in spec[section]]
    bad.stop()                                          # or every call of a function with a mistake in it is one more
    return spec


def with_payments(spec, bad):
    """
    Write each payment into every table it touches. A payment moves an amount from the account of one sector to that of
    another; for names what the payer gets in return, and what is left over is a gain or loss of net worth. An entry with only
    changes is not a payment, such as wear of machines: it changes the stocks it names, and net worth takes the rest.
    """
    given = spec.get('payments')
    if given is None:
        return spec
    spec = {k: v for k, v in spec.items() if k != 'payments'}
    block = spec.get('godley_tables') or {}
    tables = [dict(t) for t in block.get('tables') or []]
    cols, rows = {str(t['name']): dict(columns_of(t)) for t in tables}, {str(t['name']): [] for t in tables}
    names = {n for k in ('parameters', 'state_variables', 'equations') for n, _ in entries(k, spec)} | {c for t in cols.values() for c in t}
    if not isinstance(given, list) or not all(isinstance(p, dict) for p in given):
        bad.found.append('payments is a list, with entries such as {label: Wages, from: Firms, to: Households, amount: Wages}')
        return spec
    lots = re.compile(r'(?<!\w)(' + '|'.join((*DRAWS, 'turns', 'pick', 'survive')) + r')\s*\(')
    for i, p in enumerate(given):                       # drawn once, or each account it touches would get a number of its own
        if lots.search(str(p.get('amount'))):
            n = identifier(str(p.get('label') or 'Payment'), names)
            names.add(n)
            spec['equations'] = {**dict(entries('equations', spec)), n: {'formula': p['amount'], 'short_description': str(p.get('label') or n)}}
            given = [*given[:i], {**p, 'amount': n}, *given[i + 1:]]
    accounts, lacking = {str(t['name']): t['account'] for t in tables if t.get('account')}, {}
    for t, a in list(accounts.items()):
        if cols[t].get(a) in (None, 'equity'):
            bad.found.append(f'Godley table {t}: account is {a!r}, which is not one of its assets or liabilities{near(a, cols[t])}')
            accounts[t], lacking[t] = None, None         # said once, not at every payment

    for k, p in enumerate(given, 1):
        where, changes = f"payment {p.get('label') or k!r}", {}

        def add(stock, text, gain):
            """gain: 1 or -1, times the formula."""
            try:
                formula = Parser(text, names).parse()
            except MkyError as e:
                raise MkyError(f'{where}: {e}') from None
            for x, n in _counted(formula):
                row = changes.setdefault(stock, {})
                row[x] = row.get(x, 0) + gain * n

        def pick(key, table):
            """The stock that using or for names for this sector."""
            v = p.get(key)
            if isinstance(v, dict):
                v = v.get(table)
                if v is not None and v not in cols[table]:
                    raise MkyError(f'{where}: {key} gives {table} {v!r}, which is not in its table{near(v, cols[table])}')
            return v if v in cols[table] else None

        def move(table, stock, gain):
            """The sector gains or loses by a stock: more of an asset, or less of a debt, is a gain."""
            add(stock, p['amount'], gain * SIDE[cols[table][stock]])

        with bad:
            if not p.get('label'):
                raise MkyError(f'{where} has no label')
            sides = [p.get('from'), p.get('to')]
            if (sides[0] is None) != (sides[1] is None):
                raise MkyError(f'{where} needs both from and to; for something that is not a payment, such as wear of machines, give only changes')
            if sides[0] is None and not p.get('changes'):
                raise MkyError(f'{where} needs from, to and amount, or changes such as {{K: -Depr}}')
            if sides[0] is not None:
                for t in sides:
                    if t not in cols:
                        raise MkyError(f'{where}: there is no Godley table {t!r}{near(t, cols)}')
                if p.get('amount') is None:
                    raise MkyError(f'{where} needs an amount, such as the name of an equation')
                payer, payee = sides
                for key in ('using', 'for'):
                    v = p.get(key)
                    if isinstance(v, dict) and {*v} - {*sides}:
                        raise MkyError(f'{where}: {key} names {sorted(map(str, {*v} - {*sides}))[0]!r}, which neither pays nor is paid')
                    if v is not None and not isinstance(v, dict) and v not in cols[payer] and v not in cols[payee]:
                        raise MkyError(f'{where}: {key} is {v!r}, which is not in the table of {' or '.join(dict.fromkeys(sides))}{near(v, [*cols[payer], *cols[payee]])}')
                    if v is not None and any(cols[t].get(x) == 'equity' for t in sides for x in [pick(key, t)] if x):
                        raise MkyError(f'{where}: {key} names net worth, which takes the gain or loss by itself')
                if payer != payee:
                    out, into = (pick('using', t) or accounts.get(t) for t in sides)
                    if out in cols[payee]:              # paid with a claim on the payee, such as a deposit at the bank
                        into = None
                    elif into in cols[payer]:
                        out = None
                    short = [t for t, mine, theirs in ((payer, out, into), (payee, into, out)) if mine is None and (theirs is None or theirs not in cols[t])]
                    for t in short:
                        if lacking.setdefault(t, []) is not None:
                            lacking[t].append(str(p['label']))
                    if short:
                        continue
                    for t, stock, gain in ((payer, out, -1), (payee, into, 1)):
                        if stock is not None:
                            move(t, stock, gain)
                got, gave = pick('for', payer), pick('for', payee)
                if got is not None:
                    move(payer, got, 1)
                if gave is not None and gave != got:
                    move(payee, gave, -1)
            for stock, text in (p.get('changes') or {}).items():
                if not any(stock in t for t in cols.values()):
                    raise MkyError(f'{where} changes {stock!r}, which is in no Godley table{near(stock, {c for t in cols.values() for c in t})}')
                add(stock, text, 1)
            changes = {c: {x: n for x, n in row.items() if abs(n) > 1e-12} for c, row in changes.items()}
            if not any(changes.values()):
                raise MkyError(f'{where} changes nothing: what is paid with is also what is bought' if payer != payee else
                               f'{where} stays inside {payer}, whose table holds them all as one, so it changes nothing there. Between agents of one kind only their derivatives move '
                               'money: leave the payment out, or send it through somebody else, such as banks')
            for turn in range(len(tables) + 1):         # one sector's net worth can be another's asset, so go round until all balance
                over = False
                for t, own in cols.items():
                    gap = {}
                    for c, cls in own.items():
                        for x, n in changes.get(c, {}).items():
                            gap[x] = gap.get(x, 0) + SIDE[cls] * n
                    gap = {x: n for x, n in gap.items() if abs(n) > 1e-12}
                    if not gap:
                        continue
                    over, worth = True, [c for c, cls in own.items() if cls == 'equity']
                    text = brief(_summed(gap))
                    if sides[0] is not None and t not in sides and turn == 0:
                        raise MkyError(f'{where} passes through {t} and changes its net worth by {text}, though {t} neither pays nor is paid. '
                                       f'Something else in that table must move too: name it under changes, such as {{stock: {text}}}')
                    if len(worth) != 1:
                        raise MkyError(f'{where} changes the net worth of {t} by {text}, ' + ('but that table has no equity_column' if not worth else
                                       f"which has {len(worth)} equity columns; say which under changes, such as {{{worth[0]}: {text}}}"))
                    row = changes.setdefault(worth[0], {})
                    for x, n in gap.items():
                        row[x] = row.get(x, 0) + n
                if not over:
                    break
            for t, own in cols.items():
                cells = {c: show(_summed(changes[c])) for c in own if any(changes.get(c, {}).values())}
                if cells:
                    rows[t].append({'label': str(p['label']), 'entries': cells})
    for t, labels in lacking.items():
        if labels:
            could = [c for c, cls in cols[t].items() if cls != 'equity']
            bad.found.append(f"Godley table {t} has no account for its payments to go through ({', '.join(labels[:4])}{', ...' if len(labels) > 4 else ''}): "
                             f"add account: to the table, or using: to the payment, with one of {', '.join(could) or 'its assets or liabilities'}")
    for t in tables:
        t['flows'] = rows[str(t['name'])] + list(t.get('flows') or [])
    return {**spec, 'godley_tables': {**block, 'tables': tables}}


def _summed(terms):
    """{term: how many} as one formula."""
    sides = ([], [])
    for x, n in terms.items():
        if abs(n) > 1e-12:
            sides[n < 0].append(x if abs(n) == 1 else ratio((('num', abs(n)), x), ()))
    return total(*sides)


def with_net_worth(spec):
    """
    Net worth without an opening value is worked out from the rest of its table. Returns the spec and the names worked out.
    """
    tables, states, made = (spec.get('godley_tables') or {}).get('tables') or [], dict(entries('state_variables', spec)), []
    given = lambda n: states.get(n, {}).get('initial')
    waiting = []
    for t in tables:
        own = columns_of(t)
        blank = [c for c, cls in own if cls == 'equity' and given(c) is None]
        if len(blank) == 1:
            waiting.append((blank[0], [(c, SIDE[cls]) for c, cls in own if c != blank[0]]))
    states = {n: dict(d) for n, d in states.items()}
    for _ in range(len(waiting)):                       # one table's net worth can be an asset in another
        for item in list(waiting):
            n, others = item
            if any(c == x for c, _ in others for x, _ in waiting):
                continue
            parts_ = [(k, given(c) or 0) for c, k in others]
            if all(_is_number(v) for _, v in parts_):
                worth = float(f'{math.fsum(k * float(v) for k, v in parts_):.12g}')
                worth = 0.0 if abs(worth) < 1e-12 * sum(abs(float(v)) for _, v in parts_) else worth           # what is left of decimals that cancel
            else:
                worth = show(total([V(c) for c, k in others if k > 0], [V(c) for c, k in others if k < 0]))
            states[n] = {**states.get(n, {}), 'initial': worth}
            waiting.remove(item)
            made.append(n)
    return ({**spec, 'state_variables': states}, made) if made else (spec, [])


SCENARIO, IN_FORCE, STARTS, ENDS = 'scenario', 'scenario_now', 'scenario_from', 'scenario_until'


def opens(spec, files):
    """The time at which a run begins."""
    first = (spec.get('sample') or {}).get('start')
    if first is None and (spec.get('data') or {}).get('file') in files:
        rows = csv.reader(io.StringIO(files[spec['data']['file']]))
        first = next((r[0] for r in itertools.islice(rows, 1, None) if any(x.strip() for x in r)), None)
    return float((spec.get('simulation') or {}).get('t0') or 0) if first is None else month_number(str(first)) / 12


def scenario_menu(spec, files):
    """
    Write scenarios out as one setting that chooses, and a switch for each parameter they change. The parameter's own
    name then holds the value in force, and its slider becomes name_base. Dates become variables too, which plots over time
    mark with a line. Returns the spec, the scenario names and {name: name_base}.
    """
    given = spec.get('scenarios')
    if given is None:
        return spec, [], {}
    if not isinstance(given, dict) or len(given) < 2 or not all(v is None or isinstance(v, dict) for v in given.values()):
        raise MkyError('scenarios names two or more cases, such as {baseline: {}, rate rise: {r_P0: 0.05, from: 5}}')
    names, cases = [str(n) for n in given], [dict(v or {}) for v in given.values()]
    params, eqs, states = (dict(entries(k, spec)) for k in ('parameters', 'equations', 'state_variables'))
    known, words = {*params, *eqs, *states}, ('description', 'from', 'until')
    for n in names:
        if _is_number(n):
            raise MkyError(f'scenarios: give scenario {n!r} a name in words')
    if set(cases[0]) - {'description'}:
        raise MkyError(f"scenarios: the first one, {names[0]!r}, is the model as written, so it changes nothing: write {names[0]}: {{}}")
    changes, bad = [{n: v for n, v in c.items() if n not in words} for c in cases], Gather()
    for name, c in zip(names[1:], changes[1:]):
        if not c:
            bad.found.append(f'scenario {name!r} changes nothing')
        for n in c:
            if n in eqs or n in states:
                bad.found.append(f'scenario {name!r} sets {n}, which is not a parameter; add one that {n} depends on and set that')
            elif n not in params:
                bad.found.append(f'scenario {name!r} sets {n}, which is not a parameter{near(n, params)}')
            elif params[n].get('series'):
                bad.found.append(f'scenario {name!r} sets {n}, which holds a whole series')
    bad.stop()
    bases = {n: n + '_base' for n in params if any(n in c for c in changes)}
    dates = [(n, w) for n, w in ((STARTS, 'from'), (ENDS, 'until')) if any(w in c for c in cases)]
    for n in (SCENARIO, *[IN_FORCE] * bool(dates), *(n for n, _ in dates), *bases.values(), *(w for w in words if w in params)):
        if n in known:
            raise MkyError(f'{n} is a name that scenarios need for themselves; rename yours')
    for n, d in states.items():
        v = d.get('initial')
        moved_ = [x for x in names_in(parse(v)) if x in bases] if isinstance(v, str) and not _is_number(v) else []
        if moved_:
            raise MkyError(f'scenarios change {moved_[0]}, which sets the opening value of {n}. A stock opens before any scenario acts, '
                           f'so the change needs a parameter of its own: add {moved_[0]}_cut with default 0, write ({moved_[0]} - {moved_[0]}_cut) wherever an equation uses {moved_[0]}, and let the scenario set {moved_[0]}_cut')

    def text(name, what, v):
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            raise MkyError(f'scenario {name!r}: {what} is {v!r}; use a number or a formula')

        def baseline(n):
            if n in params:
                return ('var', bases.get(n, n))
            if n in known or n not in ('t', 'time', *CONSTANTS):
                raise MkyError(f'scenario {name!r}: {what} uses {n}, but can only use parameters and t')
            return ('var', n)
        try:
            return show(substitute(parse(v), baseline))
        except MkyError as e:
            raise e if str(e).startswith('scenario ') else MkyError(f'scenario {name!r}: {what}: {e}') from None

    for name, c in zip(names, cases):
        for w in ('from', 'until'):
            if w in c and not _is_number(c[w]) and c[w] not in params:
                raise MkyError(f'scenario {name!r}: {w} is {c[w]!r}; use a time as a number, or the name of a parameter')
        if all(w in c and _is_number(c[w]) for w in ('from', 'until')) and float(c['from']) >= float(c['until']):
            raise MkyError(f"scenario {name!r} ends at {c['until']}, before it starts")
    made, setting = {}, SCENARIO
    begin = opens(spec, files) if dates else 0
    for n, w in dates:                                  # no date is a time just before the run, where a plot does not reach
        each = [number(begin - 1)] + [text(s, w, c[w]) if w in c else number(begin - 1) for s, c in zip(names[1:], cases[1:])]
        does, none = ('starts', 'before the run begins') if w == 'from' else ('ends', 'never')
        made[n] = {'formula': f"Switch({SCENARIO}, {', '.join(each)})", 'short_description': f'Scenario {does}',
                   'description': f'When the chosen scenario {does}; {number(begin - 1)} is {none}'}
    if dates:
        lasts = f' or {ENDS} < {number(begin)}' * any('until' not in c for c in cases[1:])
        when = ' and '.join(f't >= {n}' if w == 'from' else f'(t < {n}{lasts})' for n, w in dates)
        made[IN_FORCE] = {'formula': f'Piecewise(({SCENARIO}, {when}), (0, True))', 'description': f'The scenario in force now; 0 is the {names[0]}'}
        setting = IN_FORCE
    for n, base in bases.items():
        d = {k: v for k, v in params[n].items() if k in _DOC.split()}
        made[n] = {**d, 'formula': f"Switch({setting}, {', '.join(text(s, n, c[n]) if n in c else base for s, c in zip(names, changes))})"}

    def slider_for(n, d):
        if n not in bases:
            return n, d
        more = {k: f'Baseline value. {d[k]}' for k in ('description', 'short_description', 'hover') if d.get(k)}
        return bases[n], {**d, **(more or {'description': f'Baseline value of {n}'}), **({'minsky_name': f"{d['minsky_name']} base"} if d.get('minsky_name') else {})}
    menu = {SCENARIO: {'default': 0, 'range': [0, len(names) - 1], 'description': ', '.join(f'{k} {n}' for k, n in enumerate(names))}}
    lines = [f"0 {names[0]}: {cases[0].get('description') or 'the model as written'}"]
    for k, (name, c) in enumerate(zip(names, cases)):
        if k:
            span = ''.join(f' {w} {c[w]}' for w in ('from', 'until') if w in c)
            lines.append(f"{k} {name}: " + str(c.get('description') or ', '.join(f'{n} becomes {text(name, n, v)}' for n, v in changes[k].items()) + span))
    canvas_ = dict(spec.get('canvas') or {})
    placed = {n for x in canvas_.get('sections') or [] for n in x.get('equations') or []}
    own = [n for n in made if n not in placed]
    if own:
        canvas_['sections'] = [*(canvas_.get('sections') or []),
                               {'title': 'Scenarios', 'note': '\n'.join(wrapped(x, 110) for x in lines), 'equations': own, 'made': True}]
    controls = [bases.get(n, n) for n in canvas_.get('controls') or []]
    canvas_['controls'] = controls if SCENARIO in controls else [SCENARIO, *controls]
    if isinstance(canvas_.get('tabs'), list):
        canvas_['tabs'] = [{**x, 'controls': [bases.get(n, n) for n in x.get('controls') or []]} if isinstance(x, dict) else x for x in canvas_['tabs']]
    return {**{k: v for k, v in spec.items() if k != 'scenarios'}, 'parameters': {**menu, **dict(slider_for(n, d) for n, d in params.items())},
            'equations': {**made, **eqs}, 'canvas': canvas_}, names, bases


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
        odd = [n for n, d in given.items() if d.get('initial') is not None and not _is_number(d['initial'])]
        if odd:
            raise MkyError(f"equation {odd[0]}: initial is {given[odd[0]]['initial']!r}; write a number, or a formula in a model with agents")
        self.before = {n: float(d['initial']) for n, d in given.items() if d.get('initial') is not None}
        self.info = {n: {k: v for k, v in d.items() if k not in ('formula', 'initial')} for n, d in given.items()}
        data, wanted = spec.get('data') or {}, spec.get('estimates') or {}
        names = data.get('series') or []
        self.taken = {*self.params, *self.states, *given}
        self.names = {*self.taken, *names, *(b for d in wanted.values() for b in d.get('x') or {})}
        bad, self.eqs, self.rates = Gather(), {}, {}
        for n, d in given.items():
            with bad:
                if 'formula' not in d:
                    raise MkyError(f'equation {n} has no formula')
                self.eqs[n] = self.parse(f'equation {n}', d['formula'])
        for d in spec.get('derivatives') or []:
            n = d.get('state_for')
            with bad:
                if n in self.rates:
                    raise MkyError(f'{n} has two derivatives')
                if n not in self.states:
                    raise MkyError(f"derivatives: state_for is {n!r}, which is not a state variable")
                if 'formula' not in d:
                    raise MkyError(f'derivative of {n} has no formula')
                self.rates[n] = self.parse(f'derivative of {n}', d['formula'])
        bad.stop()
        if self.discrete and spec.get('data_sources'):
            raise MkyError('data_sources are read in continuous time; in a discrete model use data, or Piecewise with t')
        self.clock = identifier('clock', self.names)
        self.sections = {'Data': [], 'Estimation': [], 'Timing': [], 'Solver': [], 'Random numbers': [], 'Quantiles': []}
        self.out, self.solved, self.fits = {}, [], {}
        self.moved = {b for d in wanted.values() if isinstance(d, dict) and (d.get('forget') or d.get('window')) for b in d.get('x') or {}}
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
        env = {n: float(d.get('default') or 0) for n, d in self.params.items()}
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
            moving = self.moves(where, d, len(xs), i, j)
            if moving:
                i = self.start - moving['window'] if moving['window'] else i
            self.check_independent(where, {b: seen[b][i:self.start if moving else j + 1] for b in slopes}, xs)
            try:
                whole = {b: self.history(a) for b, a in columns_.items()}
            except MkyError as problem:
                raise MkyError(f'{where}: {problem}') from None
            lost = max(k for _, k in whole.values())
            self.fits[e] = {'x': xs, 'const': c, 'slopes': slopes, 'whole': whole, 'last': full[-1]}
            if moving:
                self.fits[e].update(moving, y=y)
                self.open_moving(e, self.fits[e], {**seen, c: [1.0] * len(self.labels)}, range(i, self.start))
            else:
                self.least_squares(e, self.fits[e], lost, i, j)
        if self.fits:
            self.params.setdefault('use_residuals', {'default': 0, 'range': [0, 1],
                                   'description': '1 adds the estimated residuals back, so the model reproduces history'})

    def moves(self, where, d, count, i, j):
        """How an estimate is made again every period, or None when it is made once."""
        given = [k for k in ('forget', 'window') if d.get(k) is not None]
        if not given:
            if d.get('after') is not None:
                raise MkyError(f'{where}: after needs forget or window, which make the coefficients move')
            return None
        if len(given) == 2:
            raise MkyError(f'{where} takes forget or window, not both')
        if not self.discrete:
            raise MkyError(f'{where}: {given[0]} needs type: discrete')
        forget, window = d.get('forget', 1), d.get('window')
        if not _is_number(forget) or not 0 < float(forget) <= 1:
            raise MkyError(f'{where}: forget is the weight kept from one period to the next, above 0 and at most 1')
        if window is not None and (not isinstance(window, int) or window <= count):
            raise MkyError(f'{where}: window is a whole number of periods, more than its {count} coefficients')
        if d.get('after') not in (None, 'hold', 'model'):
            raise MkyError(f'{where}: after is hold or model')
        need = window or count + 1
        if self.start - i < need:
            raise MkyError(f'{where}: {max(0, self.start - i)} periods of data come before {self.labels[self.start]}, and the first estimate needs {need}; start the sample later')
        if j < self.start:
            raise MkyError(f'{where}: to is before {self.labels[self.start]}, the first period simulated, so nothing would move')
        own = d.get('after') == 'model'
        if own and window and self.end - j > window:
            raise MkyError(f'{where}: with after: model, a window of {window} can run {window} periods past the data; use forget')
        return {'forget': float(forget), 'window': window, 'own': own, 'to': j}

    def cross(self, e, b, q):
        """The stock that holds one cell of P, the inverse of the regressors' cross products."""
        return V(f'{e}_P_{b}_{q}' if f'{e}_P_{b}_{q}' in self.states else f'{e}_P_{q}_{b}')

    def open_moving(self, e, fit, seen, sample):
        """The estimate on the data before the first period simulated, in exact fractions, as opening values of stocks."""
        xs, k = list(fit['x']), len(fit['x'])
        w = {t: Fraction(fit['forget'] ** (sample[-1] - t)) for t in sample}
        z = {b: {t: Fraction(seen[b][t]) for t in sample} for b in (*xs, 'y')}
        dot = lambda p, q: sum(w[t] * z[p][t] * z[q][t] for t in sample)
        rows = [[*(dot(p, q) for q in xs), *(Fraction(p == q) for q in xs)] for p in xs]
        for r in range(k):
            rows[r] = [v / rows[r][r] for v in rows[r]]
            rows = [row if i == r else [v - row[r] * u for v, u in zip(row, rows[r])] for i, row in enumerate(rows)]
        xy = [dot(p, 'y') for p in xs]
        found = [sum(p * v for p, v in zip(row[k:], xy)) for row in rows]

        def stock(name, value_, tip=''):
            self.free(name)
            self.states[name] = {'initial': float(value_), 'description': f'{e}: {tip}'}
            self.sections['Estimation'].append(name)
        for b, v in zip(xs, found):
            stock(b, v, f'coefficient on {show(fit["x"][b])}, from data up to the period before')
        for i, p in enumerate(xs):
            for q, v in list(zip(xs, rows[i][k:]))[i:]:
                stock(f'{e}_P_{p}_{q}', v, 'inverse of the cross products of the regressors')
        stock(e + '_ssr', dot('y', 'y') - sum(b * v for b, v in zip(found, xy)), 'sum of squared residuals')
        if fit['window'] is None:
            stock(e + '_n', sum(w.values()), 'observations, each counted by its weight')

    def move(self, e, rates):
        """
        Recursive least squares: P x is how far each coefficient moves per unit of surprise. With a window, the
        period that leaves it is taken out in the same step. Coefficients in force come from the period before,
        so they never depend on the period they are used in.
        """
        fit, xs = self.fits[e], list(self.fits[e]['x'])
        put = lambda name, a, tip='': self.put(name, a, 'Estimation', tip and f'{e}: {tip}')
        f, window, one = N(fit['forget']), fit['window'], {fit['const']: N(1)}
        dot = lambda u, v: [times((u[b], v[b])) for b in xs]
        P = lambda b: {q: self.cross(e, b, q) for q in xs}
        in_data, B = comparison('<=', self.now(), N(fit['to'] - self.start + 1e-6)), {b: V(b) for b in xs}
        z = {**self.current(e), **one}
        if fit['own']:
            own = {b: self.clean(a) for b, a in {'y': fit['y'], **{b: fit['x'][b] for b in fit['slopes']}}.items()}
            z.update({b: put(f'{e}_{b}_seen', ('if', ((in_data, z[b]),), a), f'{b} in the data, then in the model') for b, a in own.items()})
            miss = put(e + '_surprise', total((z['y'],), tuple(dot(B, z))), 'what the coefficients in force did not foresee')
        else:
            miss = self.residual(e)
        g = {b: put(f'{e}_{b}_gain', plus(dot(P(b), z)), f'pull of a surprise on {b}') for b in xs}
        h = put(e + '_h', plus((f, *dot(z, g))), 'how unusual the period is')
        change = {b: [ratio((g[b], miss), (h,))] for b in xs}
        less = {(p, q): (ratio((g[p], g[q]), (h,)),) for i, p in enumerate(xs) for q in xs[i:]}
        more, ssr = dict.fromkeys(less, ()), [ratio((f, miss, miss), (h,))]
        out = []
        if window:
            old = {**{b: self.look(f'{e}_{b}_old', a, k, f'{b} of {e} in the period that leaves the window', back=window)
                      for b, (a, k) in fit['whole'].items()}, **one}
            link = put(e + '_link', ratio((plus(dot(g, old)),), (h,)))
            back = {b: put(f'{e}_{b}_back', total(tuple(dot(P(b), old)), (ratio((g[b], link), ()),)), f'pull of the leaving period on {b}') for b in xs}
            left = put(e + '_left', total((N(1),), tuple(dot(old, back))))
            gone = put(e + '_gone', total((old['y'],), (*dot(B, old), ratio((link, miss), ()))), 'residual of the leaving period')
            change = {b: (change[b], [ratio((back[b], gone), (left,))]) for b in xs}
            more = {(p, q): (ratio((back[p], back[q]), (left,)),) for p, q in less}
            out = [ratio((gone, gone), (left,))]
        else:
            change = {b: (v, []) for b, v in change.items()}
        fade = lambda name: [ratio((N(1 - fit['forget']), V(name)), ())] if fit['forget'] != 1 else []
        flows = {b: plus(*v) for b, v in change.items()}
        for p, q in less:
            cell = self.cross(e, p, q)
            flows[cell[1]] = ratio((plus((*fade(cell[1]), *more[p, q]), less[p, q]),), (f,)) if fit['forget'] != 1 else plus(more[p, q], less[p, q])
        flows[e + '_ssr'] = plus(ssr, (*fade(e + '_ssr'), *out))
        if not window:
            flows[e + '_n'] = plus((N(1),), fade(e + '_n'))
        if not fit['own'] and fit['to'] < self.end:
            on = put(e + '_on', ('if', ((in_data, N(1)),), N(0)), '1 while there are data to estimate on; after that the coefficients hold')
            flows = {n: ratio((on, a), ()) for n, a in flows.items()}
        rates.update(flows)
        spare = total((N(window) if window else V(e + '_n'),), (N(len(xs)),))
        s2 = put(e + '_s2', ratio((V(e + '_ssr'),), (spare,)), 'residual variance')
        for b in xs:
            put(b + '_se', F('sqrt', ratio((s2, self.cross(e, b, b)), ())), f'standard error of {b}')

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
        self.books = [dict(t) for t in (block.get('tables') or [])]
        self.net = {}
        for t in self.books:
            t['flows'] = [dict(f) for f in t.get('flows') or []]
            for key in (*CLASSES.values(), 'equity_column'):
                for col in ([t[key]] if key == 'equity_column' else t[key]) if t.get(key) else []:
                    col = col['name'] if isinstance(col, dict) else col
                    self.states.setdefault(col, {})
                    self.net.setdefault(col, (t['name'], []))
        for t in self.books:
            for f in t['flows']:
                where = f"Godley table {t['name']}, {f.get('label') or 'a flow'}"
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

    def look(self, name, series, lost, tip, hold=None, back=0):
        """A series in the current period, or back periods before; one that lost its first periods starts that much later. hold is the last period to read."""
        if name not in self.out:
            now = self.now() if hold is None else F('min', self.now(), N(hold - self.start))
            self.put(name, F('gather', series, plus((now, N(max(0, self.start - lost - back))), (N(max(0, lost + back - self.start)),))), 'Data', tip)
        return V(name)

    def current(self, e):
        fit = self.fits[e]
        return {b: self.look(f'{e}_{b}_now', a, k, f'{b} of {e} in the data', fit['last']) for b, (a, k) in fit['whole'].items()}

    def residual(self, e):
        fit = self.fits[e]
        if e + '_residual' not in self.out:
            now = self.current(e)
            self.put(e + '_residual', total((now['y'],), (V(fit['const']), *(ratio((V(b), now[b]), ()) for b in fit['slopes']))),
                     'Data', f'Residual of {e} in the current period; after the data end, the last one')
        return V(e + '_residual')

    def fitted(self, e):
        if e not in self.fits:
            raise MkyError(f'fitted({e}): there is no estimate called {e}')
        fit = self.fits[e]
        if e + '_add' not in self.out:
            residual = self.residual(e)
            # Minsky's switch passes on a missing value even from the side it does not choose, hence hold above
            within = F('and_', comparison('>', V('use_residuals'), N(0.5)), comparison('<=', self.now(), N(fit['last'] - self.start + 1e-6)))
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
            if x[0] == 'fn' and x[1].split(' ')[0] in QUEUES:
                return self.queued(*x[1].partition(' ')[::2], [self.clean(y) for y in x[2]])
            if x[0] == 'fn' and x[1].split(' ')[0] in DRAWS:
                if self.spec.get('type') == 'stepped' and x[2] and ' ' not in x[1]:
                    return None                                         # read from a file, where it stands by itself already
                if not self.discrete:
                    raise MkyError(f"{x[1].split(' ')[0]}() gives a number for each period, so it needs type: discrete")
                return self.drawn(x[1].split(' '), x[2])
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
            if n in self.moved and not k:
                return V(n)                                             # a coefficient in force, not its closing value
            if n in self.states:
                return self.lag(n, k) if k else V(self.closing(n)) if self.discrete else None
            if k and n not in self.eqs and n not in self.out:
                raise MkyError(f'{n}(-{k}) is used, but {n} is not defined' + (f'; the data have it, so add the equation {n}: observed({n})' if n in (self.spec.get('data') or {}).get('series', ()) else ''))
            return self.lag(n, k) if k else None
        return rewrite(a, f)

    def queued(self, what, kind, xs):
        """Places in line. Each agent is compared with every other, for which Minsky needs the same agents once more on an axis of their own."""
        fn = lambda op, *args: ('fn', op, args)
        if what == 'match':                                 # two lines side by side: each pair trades as much as their stretches overlap
            want, before, supply, ahead = xs
            return fn('max', N(0), total((fn('min', plus((before, want)), plus((ahead, supply))),), (fn('max', before, ahead),)))
        if not kind:
            return total((fn('runningSum', xs[0]),), (xs[0],))
        if what in ('pick', 'survive'):
            return self.picked(what, *(kind.split(' ') * 2)[:2], *xs)
        if kind not in (self.spec.get('agents') or {}):
            raise MkyError(f"{what}(..., {kind}): {kind} is not under agents{near(kind, self.spec.get('agents') or {})}")
        if what == 'turns':
            return self.shuffled(kind, *xs)
        if what == 'quantile':
            return self.quantile(kind, *xs)
        x, key, twin = xs[0], xs[-1], twin_of(kind)
        other = fn(f'relabel {twin}', key)
        first = plus((fn('lt', other, key), times((fn('eq', other, key), fn('lt', V(twin), V(kind))))))         # equals in order of their numbers
        return fn(f'sum {twin}', first if what == 'rank' else times((first, fn(f'relabel {twin}', x))))

    def shuffled(self, kind, x, *given):
        """
        What stands before each in a line in random order. A shuffle sends agent i to place a i + b, counted round the circle of n places, and
        c (j - b), with a c = 1 on that circle, finds who stands at place j. One such shuffle would keep some pairs apart for ever, so there are
        two, with a fixed disorder between them, and every period draws an a and a b for each. Adding up along the line then takes look-ups and
        a running sum, where comparing everyone with everyone would take n times as much.
        """
        if not self.discrete:
            raise MkyError('turns() lines agents up anew each period, so it needs type: discrete')
        fn, n = lambda op, *args: ('fn', op, args), fn_size(kind)
        around = lambda a: fn('floor', plus((times((n, fn('frac', ratio((a,), (n,))))), N(0.5))))         # the remainder, with a worked out once only
        k = self.stream(given)
        place, line = f'turn_{kind}_{k}', f'line_{kind}_{k}'
        if place not in self.extra:
            there, back = [], []
            for name in (f'draw_{k}', f'draw_{k}_2'):
                self.drawing(name, 'draw', k + 500000 * (name != f'draw_{k}'))
                shift = fn('floor', times((n, fn('frac', times((V(name), N(0.6180339887)))))))
                for way, out in ((f'hop_{kind}', there), (f'back_{kind}', back)):
                    which = f'{way}_{name[5:]}'
                    self.extra[which] = fn('gather', V(way), around(V(name)))
                    out.append((V(which), shift))
            mix, unmix = V(f'mix_{kind}'), V(f'unmix_{kind}')
            go = lambda way, a: around(plus((times((way[0], a)), way[1])))
            come = lambda way, a: around(times((way[0], total((a, n), (way[1],)))))
            self.extra[place] = go(there[1], fn('gather', mix, go(there[0], V(kind))))
            self.extra[line] = come(back[0], fn('gather', unmix, come(back[1], V(kind))))
        stood = fn('gather', x, V(line))
        before = f'before_{kind}_{k}'
        for i in itertools.count(2):
            if before not in self.extra:
                break
            before = f'before_{kind}_{k}_{i}'
        self.extra[before] = fn('gather', total((fn('runningSum', stood),), (stood,)), V(place))
        self.tips.update({before: f'What stands before each of the {kind}, who line up in random order', place: f'Place of each of the {kind} in line', line: f'Who stands at each place in the line of the {kind}'})
        steps = [n for d in (f'draw_{k}', f'draw_{k}_2') for n in (d, f'hop_{kind}_{d[5:]}', f'back_{kind}_{d[5:]}')]
        if k in self.queued_up:                             # two lines in the same order share their steps, which one box cannot hold for both
            self.queued_up[k] = None
        else:
            self.queued_up[k] = {'title': f'Random line of {kind}' + (f' {k}' if len(self.queued_up) else ''), 'equations': [*steps, place, line, before], 'plot': False}
        return V(before)

    def quantile(self, kind, x, share):
        """
        The lowest x that at least this share of agents do not go above. Minsky cannot sort, so the range is halved 18 times, each time
        keeping the half in which the share is reached, and then the next agent's own x is taken. Agents closer together than a 260,000th of
        the range are not told apart. Ranking them would take as many comparisons for each agent as there are agents.
        """
        fn, k, steps = lambda op, *args: ('fn', op, args), len(self.sorted) + 1, []
        name = lambda what: f'{what}_{kind}_{k}'

        def put(n, a):
            self.free(n)
            self.extra[n] = a
            steps.append(n)
            return V(n)
        if x[0] != 'var':
            x = put(name('of'), x)
        span = put(name('span'), times((N(1 + 2 ** -17), plus((fn(f'supremum {kind}', x),), (fn(f'infimum {kind}', x),)))))
        at = put(name('from'), plus((fn(f'infimum {kind}', x),), (times((N(2 ** -18), span)),)))
        for i in range(1, 19):
            half = times((N(2.0 ** -i), span))
            at = put(name(f'at{i}'), plus((at, times((half, fn('lt', fn(f'sum {kind}', fn('le', x, plus((at, half)))), times((share, fn_size(kind)))))))))
        found = put(name('found'), fn(f'infimum {kind}', plus((x, times((N(2), span, fn('le', x, at)))))))
        self.tips.update(dict.fromkeys(steps, f'A step in finding the value that a given share of the {kind} do not go above'))
        self.sorted.append({'title': f'Quantiles of {kind}' + (f' {k}' if k > 1 else ''), 'equations': steps, 'plot': False})
        return found

    def picked(self, what, among, kind, weight, *given):
        """
        One of `among` for each of `kind`: how many of the running totals of the weights stay below a random share of their sum. Survivors are
        found with shares at even distances from one random start, which leaves less to luck.
        """
        sizes = self.spec.get('agents') or {}
        for k in (among, kind):
            if k not in sizes:
                raise MkyError(f'{what}(...): {k} is not under agents{near(k, sizes)}')
        fn = lambda op, *args: ('fn', op, args)
        k = self.stream(given)
        mark = self.drawn(['uniform', kind], (N(k),)) if what == 'pick' else ratio((plus((V(kind), self.drawn(['uniform'], (N(k),)))),), (fn_size(kind),))
        axis = among
        line = f'odds_{among}_{k}'
        while line in self.names:
            line += '_'
        self.extra[line] = fn(f'runningSum {among}', weight)
        below = V(line)
        if among == kind:
            axis = twin_of(kind)
            below = fn(f'relabel {axis}', below)
        return fn('min', fn(f'sum {axis}', fn('le', below, times((mark, fn(f'sum {among}', weight))))), plus((fn_size(among), N(-1))))

    def stream(self, given=()):
        if given:
            return int(given[0][1])
        self.streams = next(k for k in itertools.count(self.streams + 1) if k not in self.numbered)
        return self.streams

    def drawing(self, name, op, k):
        if name not in self.extra:                          # an equation of its own, because Minsky cannot work it out inside a formula over agents
            self.free(name)
            self.extra[name] = ('fn', op, (N(k), V('seed'), ('time',)))

    def drawn(self, asked, given):
        """Random numbers: one for the economy, or one for each agent, who takes a multiple of the draw of the period that is his own."""
        (what, *kinds), sizes = asked, self.spec.get('agents') or {}
        lacks = [k for k in kinds if k not in sizes]
        if lacks:
            raise MkyError(f'{what}({lacks[0]}): {lacks[0]} is not under agents{near(lacks[0], sizes)}')

        def one(k):
            name, op = (f'draw_{k}', 'draw') if kinds else (f'chance_{k}', 'uniform')
            self.drawing(name, op, k)
            if not kinds:
                return V(name)
            return ('fn', 'frac', (times((V(luck_of(kinds, sizes)), V(f'draw_{k}'))),))
        k = self.stream(given)
        if what == 'uniform':
            return one(k)
        second = k + 500000 if given else self.stream()
        return times((('fn', 'sqrt', (times((N(-2), ('fn', 'ln', (one(k),)))),)), ('fn', 'cos', (times((N(2 * math.pi), one(second))),))))

    def cleaned(self, where, a):
        try:
            return self.clean(a)
        except MkyError as e:
            raise MkyError(f'{where}: {e}') from None

    def closing(self, n):
        self.closed.setdefault(n + '_end', n)
        return n + '_end'

    def lag(self, n, k):
        if k == 1 and n in self.states and n not in self.moved:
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
        self.tips, self.queued_up, self.sorted = {}, {}, []
        self.streams, self.extra, self.numbered = 0, {}, {next(y[1] for y in x[2][::-1] if y[0] == 'num') for a in (*self.eqs.values(), *self.rates.values()) for x in throughout(a) if x[0] == 'fn' and (x[1].split(' ')[0] in DRAWS and x[2] or x[1].startswith(('turns ', 'pick ', 'survive ')) and len(x[2]) > 1)}
        bad, body, rates = Gather(), {}, {}
        for into, what, formulas in ((body, 'equation', self.eqs), (rates, 'derivative of', self.rates)):
            for n, a in formulas.items():
                with bad:
                    into[n] = self.cleaned(f'{what} {n}', a)
        for t in self.books:
            for f in t['flows']:
                for c, a in f['entries'].items():
                    with bad:
                        f['entries'][c] = self.cleaned(f"Godley table {t['name']}, {f.get('label') or 'a flow'}", a)
        bad.stop()
        for e, fit in self.fits.items():
            if 'forget' in fit:
                self.move(e, rates)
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
        sorting = {n for b in self.sorted for n in b['equations']}
        for name, a in self.extra.items():
            self.put(name, a, 'Quantiles' if name in sorting else 'Random numbers', self.tips.get(name) or 'The draw of each period. Every agent multiplies it by a number of his own and keeps what is behind the point')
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
            agents = self.spec.get('agents') or {}
            rule, each, values = agents.before[n] if n in getattr(agents, 'before', {}) else (getattr(agents, 'rules', {}).get(n), *(self.states.get(n, {}).get(x) for x in ('each', 'values')))
            if rule is not None:
                agents.rules[name] = rule
            if each:
                self.states[name].update(each=each, values=values)
            elif values:
                self.states[name]['initial'] = values[0]
            if n in self.openings:
                self.openings[name] = self.openings[n]
            self.sections['Timing'].append(name)
        for n in self.guessed:
            if not self.states[self.closed.get(n) or n + '_lag1']['initial']:
                raise MkyError(f'{n} depends on itself within the period, and finding it takes a starting value: set initial on equation {n}')
        if self.ticking:
            self.states[self.clock] = {'initial': 0, 'description': 'Periods since the start'}
            rates[self.clock] = N(1)
            self.sections['Timing'].append(self.clock)
        self.derivatives = [{'state_for': n, 'formula': show(a)} for n, a in rates.items()]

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
        known = {n: float(d.get('default') or 0) for n, d in self.params.items() if 'series' not in d}
        busy, self.openings = [], {}                    # each formula, after those it uses

        def settle(n):
            if n in known:
                return
            if n in busy:
                raise MkyError(f'initial values depend on each other: {" -> ".join(busy[busy.index(n):] + [n])}')
            busy.append(n)
            d = self.states[n]
            v = d.get('initial', 0)
            if v == 'data':
                self.from_data.add(n)
                v = self.before_start(n, 1)
            elif isinstance(v, str) and not _is_number(v) and v not in self.params:
                a = self.parse(f'initial value of {n}', v)
                for m, k in uses(a):
                    if k or m not in known and m not in self.states:
                        raise MkyError(f'initial value of {n} is {v!r}, but {m} is not a parameter or a stock')
                    settle(m)
                v, self.openings[n] = value(a, known), a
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
        s['type'] = 'stepped' if self.discrete or self.spec.get('type') == 'stepped' else 'continuous'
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
                 'Random numbers': 'One large number for each period and each kind of chance. An agent multiplies it by a number of his own and keeps what is behind the point.',
                 'Quantiles': 'Minsky cannot sort, so each box narrows the range down to the value that the given share of agents do not go above.',
                 'Solver': 'Finds the values that satisfy equations which depend on each other in the same period.'}
        if self.moved:
            notes['Estimation'] = 'Least squares. ' + ', '.join(e for e, f in self.fits.items() if 'forget' in f) + ' again every period, by adding the new period to the last estimate; any others once, when the model starts.'
        made = [{'title': k, 'note': notes[k], 'equations': v, 'rest': True} for k, v in self.sections.items() if v]
        if made:
            canvas_ = dict(self.spec.get('canvas') or {})
            given = [dict(x) for x in canvas_.get('sections') or []]
            own, made = [x for x in given if not x.get('made')], [{k: v for k, v in x.items() if k != 'made'} for x in given if x.get('made')] + made
            things = {'equations': [n for n in (*self.out, *self.rates) if n not in self.net],
                      'tables': [t['name'] for t in self.books],
                      'plots': [str(w.get('title') or '') for w in (self.spec.get('minsky_plots') or {}).get('widgets') or []]
                      if canvas_.get('plots') not in (None, 'dashboard') else []}
            rest = {k: [n for n in v if not any(n in (x.get(k) or []) for x in (*own, *made))] for k, v in things.items()}
            if any(rest.values()):
                own.append({'title': 'Other' if own else 'Model', 'rest': True, **rest})
            s['canvas'] = {**canvas_, 'sections': own + made}
            lines = [*(b for b in self.queued_up.values() if b), *self.sorted]
            if lines:
                s['canvas']['boxes'] = [*(canvas_.get('boxes') or []), *lines]
        return s


def lower(spec, files=None):
    """
    Write a model's lags, data, estimates and simultaneous equations out as plain parameters, stocks and
    equations. A discrete model comes back as type stepped, in which a stock's name means its opening balance.
    """
    bad = Gather()
    spec, _ = with_net_worth(with_payments(with_functions(with_agents(repeat(spec)), bad), bad))
    bad.stop()
    return _lower(scenario_menu(spec, files or {})[0], files)[0]


def _lower(spec, files):
    params, states = (dict(entries(k, spec)) for k in ('parameters', 'state_variables'))
    formulas = bool(spec.get('agents')) or any(isinstance(d.get('initial'), str) and not _is_number(d['initial']) and d['initial'] not in params for d in states.values())
    if spec.get('type') != 'discrete' and not formulas and not any(spec.get(k) for k in ('data', 'sample', 'estimates')):
        return spec, None
    low = Lowering(spec, files or {})
    return low.result(), low


# ── Agents ──────────────────────────────────────────────────────────────────
# Each kind of agent is an axis, and a name with `each` holds a number for every agent of a kind. While evaluating, such names are numpy
# arrays with one dimension for each kind, in the order of the agents section, of length 1 where they do not differ. So any two of them
# combine as they do in Minsky, which matches axes by name.

AXES = '\0axes'          # the key under which an env keeps {kind: number of agents}


QUEUES = ('rank', 'ahead', 'match', 'turns', 'pick', 'survive', 'quantile')
twin_of = lambda kind: f'{kind}_too'


def in_table(label, mark='T'):
    return f'{label}^{mark}' if '^' not in label else f'{label}{mark}'


fn_size = lambda kind: ('fn', 'size', (('var', kind),))


def luck_of(kinds, sizes):
    """The name of the numbers by which the agents of one kind, or each pair of two kinds, draw."""
    return 'luck_' + '_'.join(k for k in sizes if k in kinds)


def opening_draws(a, name):
    """
    Random numbers in an opening value are drawn by seed and written into the file: others for each name and each place in the formula. Places in
    line and picks are worked out here as well, where a formula for Minsky would take equations.
    """
    count = itertools.count()

    def f(x):
        op, _, axis = x[1].partition(' ') if x[0] == 'fn' else ('', '', '')
        if op in ('match', 'survive'):
            raise MkyError(f'the opening value of {name} uses {op}(), which works in equations only')
        if op not in (*DRAWS, *QUEUES):
            return None
        if op in DRAWS and not axis:
            raise MkyError(f'the opening value of {name}: {op}() names whom it is for, such as {op}(firms)')
        need = {'quantile': 2, 'ahead': 1 + bool(axis)}.get(op, 0 if op in DRAWS else 1)
        args, stream = tuple(rewrite(y, f) for y in x[2][:need]), x[2][need:]                   # a number given last stands for the same draw wherever it is written
        draw = ((*stream, *[('num', 0.0)] * 2) if stream else tuple(('num', float(v)) for v in (next(count), *map(ord, name)))) + (('var', 'seed'),)
        return ('fn', f'{op} once {axis}'.rstrip(), (('num', float(len(args))), *args, *(draw if op in (*DRAWS, 'turns', 'pick') else ())))
    return rewrite(a, f)


def _once(op, whose, args, luck, sizes, kinds, np):
    """A function of opening_draws. luck is what its random numbers start from."""
    *name, seed = [int(round(v)) for v in luck] or [0]
    rng = np.random.default_rng(name + [seed] * (seed != 1))
    flat = lambda x, k: np.broadcast_to(x, [sizes[k] if k == kind else 1 for kind in kinds]).ravel()
    laid = lambda x, k: np.asarray(x, float).reshape([sizes[k] if k == kind else 1 for kind in kinds])
    if op in DRAWS:
        order = [k for k in kinds if k in whose]
        x = getattr(rng, {'uniform': 'random', 'normal': 'standard_normal'}[op])([sizes[k] for k in order])
        return x.reshape([sizes[k] if k in order else 1 for k in kinds])
    if op == 'pick':
        among, kind = whose
        odds = np.cumsum(flat(args[0], among))
        return laid(np.minimum(np.searchsorted(odds, rng.random(sizes[kind]) * odds[-1], 'right'), sizes[among] - 1), kind)
    kind = whose[0] if whose else next(k for k, n in zip(kinds, np.shape(args[0])) if n > 1)
    x = flat(args[0], kind)
    if op == 'quantile':
        return float(np.sort(x)[max(0, math.ceil(float(np.ravel(args[1])[0]) * len(x) - 1e-9) - 1)])
    line = rng.permutation(len(x)) if op == 'turns' else np.argsort(x if op == 'rank' else flat(args[1], kind), kind='stable') if len(args) > 1 or op == 'rank' else np.arange(len(x))
    out = np.empty(len(x))
    out[line] = np.arange(len(x)) if op == 'rank' else np.cumsum(x[line]) - x[line]
    return laid(out, kind)


def with_plotted_agents(spec):
    """
    A plot line with `agents` becomes one line for each agent named, from an equation that looks him up. Given a whole vector, Minsky first
    draws it across agents and then adds time to the same lines, which spoils the axis, and it gives all of them the same look.
    """
    widgets = (spec.get('minsky_plots') or {}).get('widgets') or []
    if not any(isinstance(p, dict) and 'agents' in p for w in widgets for side in ('y_left', 'y_right') for p in (w.get('ports') or {}).get(side) or []):
        return spec
    made, have, out = {}, dict(entries('equations', spec)), []
    for w in widgets:
        ports = dict(w.get('ports') or {})
        for side in ('y_left', 'y_right'):
            lines = []
            for p in ports.get(side) or []:
                if not isinstance(p, dict) or 'agents' not in p:
                    lines.append(p)
                    continue
                v, who, said = p.get('variable'), p['agents'], p.get('labels')
                who = who if isinstance(who, list) else [who]
                if not who or not all(isinstance(k, int) and not isinstance(k, bool) and k >= 0 for k in who):
                    raise MkyError(f"plot {w.get('title')!r}: agents is {p['agents']!r}; list their numbers, such as [0, 1, 2]")
                if said is not None and (not isinstance(said, list) or len(said) != len(who)):
                    raise MkyError(f"plot {w.get('title')!r}: labels has to name each of the {len(who)} agents of {v}")
                name = have.get(v, {}).get('short_description') or dict(entries('state_variables', spec)).get(v, {}).get('short_description') or str(v)
                for i, k in enumerate(who):
                    n, label = f'{v}_{k}', str(said[i]) if said else f"{p.get('label') or name} {k}"
                    if n in have:
                        raise MkyError(f"plot {w.get('title')!r} needs the name {n} for agent {k} of {v}; give your own {n} another name")
                    made.setdefault(n, {'formula': f'gather({v}, {k})', 'short_description': label, 'description': f'Number {k} of {v}'})
                    lines.append({**{x: y for x, y in p.items() if x not in ('agents', 'labels')}, 'variable': n, 'label': label})
            if side in ports:
                ports[side] = lines
        out.append({**w, 'ports': ports})
    canvas = dict(spec.get('canvas') or {})
    canvas['sections'] = [*(canvas.get('sections') or []), {'title': 'For the plots', 'made': True, 'note': 'Single agents, looked up by number.', 'equations': [*made]}]
    return {**spec, 'equations': {**have, **made}, 'minsky_plots': {**spec['minsky_plots'], 'widgets': out}, 'canvas': canvas}


class Kinds(dict):
    """The agents section, {kind: how many}, with the formulas behind opening values, which change with the settings they use."""
    rules, before, made = {}, {}, set()


def with_agents(spec):
    """
    The agents section written out: a parameter that numbers the agents of each kind, and the opening values of everything with `each`, or
    that adds up such things. Also the seed, where a formula asks for random numbers.
    """
    formulas = [d.get('formula') if isinstance(d, dict) else d for k in ('equations', 'derivatives', 'functions') for v in [spec.get(k) or []] for d in (v.values() if isinstance(v, dict) else v)]
    formulas += [p.get('amount') for p in spec.get('payments') or [] if isinstance(p, dict)]
    books = spec.get('godley_tables')                    # a mistake in its shape is told later
    formulas += re.findall(r"[^'\"]+", str(books)) if books else []
    opens = [d.get(key) for part, key in (('parameters', 'default'), ('state_variables', 'initial'), ('equations', 'initial')) for _, d in entries(part, spec) if isinstance(d, dict)]
    lots = re.compile(r'(?<!\w)(' + '|'.join((*DRAWS, 'turns', 'pick', 'survive')) + r')\s*\(')
    if any(lots.search(str(f)) for f in [*formulas, *opens]) and 'seed' not in dict(entries('parameters', spec)):
        spec = {**spec, 'parameters': {**dict(entries('parameters', spec)), 'seed': {'default': 1, 'range': [1, 100], 'short_description': 'Which random numbers',
                                       'description': 'Each whole number gives another series of random numbers, the same one every time.'
                                       + ' What agents open with is drawn when the file is built, and stays as it is in Minsky.' * any(lots.search(str(f)) for f in opens)}}}
    if not spec.get('agents') or isinstance(spec['agents'], Kinds):
        return spec
    import numpy as np
    spec = with_plotted_agents(spec)
    odd = [k for k, v in spec['agents'].items() if not _is_number(v) or int(v) != float(v) or int(v) < 2] if isinstance(spec['agents'], dict) else ['agents']
    if odd:
        raise MkyError(f'agents: {odd[0]} needs how many there are, 2 or more, such as agents: {{firms: 500, banks: 10}}')
    kinds = Kinds({str(k): int(v) for k, v in spec['agents'].items()})
    kinds.rules, kinds.before = {}, {}
    out = {**spec, **{k: {n: dict(d) for n, d in entries(k, spec)} for k in ('parameters', 'state_variables', 'equations')}}
    for k in [*kinds]:
        if any(re.search(rf'(?<!\w)(rank|ahead|survive)\s*\(.*,\s*{re.escape(k)}\s*\)|(?<!\w)pick\s*\(.*,\s*{re.escape(k)}\s*,\s*{re.escape(k)}\s*[,)]', str(f), re.S) for f in formulas):
            kinds[twin_of(k)] = kinds[k]
    used = {}                                           # the kinds whose numbers a formula asks for; the others are axes only
    for f in [*formulas, *(d.get(key) for part, key in (('parameters', 'default'), ('state_variables', 'initial'), ('equations', 'initial')) for _, d in entries(part, spec))]:
        for k in spec['agents'] if isinstance(f, str) else ():
            if re.search(rf'(?<!\w){re.escape(k)}(?!\w)', re.sub(rf'(?<!\w)({"|".join(DRAWS)})\s*\([^()]*\)|,\s*{re.escape(k)}\s*(?=[,)])', '', f)) or re.search(rf'(?<!\w)({"|".join(QUEUES)}|gather)\s*\(|(?<!\w)relabel\s*\(.*,\s*{re.escape(k)}\s*\)', f, re.S):
                used[k] = True
    numbers = {k: {'default': 0, 'each': [k], 'values': list(range(v)), 'short_description': f'Number of each of the {k}', 'description': f'0 to {v - 1:,}'} for k, v in kinds.items() if k not in spec['agents'] or k in used}
    for k in [k for k in kinds if any(re.search(rf'(?<!\w)turns\s*\(.*,\s*{re.escape(k)}\s*[,)]', str(f), re.S) for f in formulas)]:
        n = kinds[k]
        hops = [a for a in range(1, n) if math.gcd(a, n) == 1]
        pairs = [a for lo, hi in zip(hops, hops[::-1]) for a in (lo, hi)]      # each way and its mirror image equally often, so that no one is favoured
        hops = [pairs[i % len(pairs)] for i in range(n)]
        mix = np.random.default_rng([n, *map(ord, k)]).permutation(n)
        numbers[f'mix_{k}'] = {'default': 0, 'each': [k], 'values': mix.tolist(), 'short_description': f'A fixed disorder of the {k}', 'description': 'Between two shuffles.'}
        numbers[f'unmix_{k}'] = {'default': 0, 'each': [k], 'values': np.argsort(mix).tolist(), 'short_description': f'The way back from the disorder of the {k}', 'description': 'Between two shuffles.'}
        numbers[f'hop_{k}'] = {'default': 0, 'each': [k], 'values': hops, 'short_description': f'Ways to shuffle the {k}', 'description': 'How far apart neighbours are put in line.'}
        numbers[f'back_{k}'] = {'default': 0, 'each': [k], 'values': [pow(a, -1, n) for a in hops], 'short_description': f'Ways to find the {k} again', 'description': 'Who stands at a given place.'}
    for call in {m[0] for f in formulas for m in re.finditer(r'(?<!\w)(?:' + '|'.join(DRAWS) + r')\s*\(([^()]*)\)', str(f))} | {f'uniform({k})' for k in kinds for f in formulas if re.search(rf'(?<!\w)pick\s*\(.*,\s*\w+\s*,\s*{re.escape(k)}\s*[,)]', str(f), re.S)}:
        whose = [k for k in kinds if re.search(rf'(?<!\w){k}(?!\w)', call)]
        if whose:
            size = math.prod(kinds[k] for k in whose)
            numbers[luck_of(whose, kinds)] = {'default': 0, 'each': whose, 'values': np.random.default_rng([size, *map(ord, ''.join(whose))]).random(size).tolist(),
                                              'short_description': f"Random numbers of the {' and '.join(whose)}", 'description': 'Each keeps the same one for the whole run.'}
    kinds.made = {*numbers, 'seed'}
    clash = [k for k in kinds if any(k in dict(entries(x, spec)) for x in ('parameters', 'state_variables', 'equations'))]
    if clash:
        raise MkyError(f'{clash[0]} is a kind of agents, so its name holds their numbers; give the other {clash[0]} another name')
    out['parameters'], out['agents'] = {**numbers, **out['parameters']}, kinds
    env = {AXES: kinds, None: 0.0, 'seed': float((out['parameters'].get('seed') or {}).get('default') or 0)}
    for section, key in (('parameters', 'default'), ('state_variables', 'initial')):
        for n, d in out[section].items():
            given = d.get(key, 0)
            if not d.get('each'):
                if _is_number(given):
                    env[n] = float(given)
                elif key == 'initial' and isinstance(given, str) and given != 'data':
                    a = parse(given)                    # an opening total over agents
                    if all(x in env for x in names_in(a)) and any(np.size(env[x]) > 1 for x in names_in(a)):
                        env[n] = d[key] = float(over_agents(a, env))
                        kinds.rules[n] = a
                continue
            d['each'] = [d['each']] if isinstance(d['each'], str) else list(d['each'])
            odd = [k for k in d['each'] if k not in kinds]
            if odd:
                raise MkyError(f"{n}: each names {', '.join(odd)}, which is not under agents")
            if 'values' in d:
                given = d['values']
            shape = [v if k in d['each'] else 1 for k, v in kinds.items()]
            if isinstance(given, (list, tuple)):
                order = [kinds[k] for k in d['each']]
                if len(np.ravel(given)) != math.prod(order):
                    raise MkyError(f'{n} has {len(np.ravel(given))} values for {math.prod(order)} agents')
                x = np.asarray(given, float).reshape(order).transpose([d['each'].index(k) for k in kinds if k in d['each']]).reshape(shape)
            else:
                a = ('num', float(given)) if _is_number(given) else opening_draws(parse(given), n)
                lacks = [x for x in names_in(a) if x not in env]
                if lacks:
                    raise MkyError(f"the opening value of {n} uses {', '.join(lacks)}; it can use numbers, parameters and what stands above it")
                x = np.broadcast_to(np.asarray(over_agents(a, env), float), shape)
                kinds.rules[n] = a
            d['each'] = [k for k in kinds if k in d['each']]
            d['values'], d[key], env[n] = x.ravel().tolist(), 0, np.array(x)
    for n, d in out['equations'].items():               # what an equation gave before the first period
        given = d.get('initial')
        if isinstance(given, str) and not _is_number(given):
            a = opening_draws(parse(given), n)
            lacks = [x for x in names_in(a) if x not in env]
            if lacks:
                raise MkyError(f"the opening value of {n} uses {', '.join(lacks)}; it can use numbers, parameters and state variables")
            x = np.asarray(over_agents(a, env), float)
            shape = x.shape or (1,) * len(kinds)
            kinds.before[n] = a, [k for k, size in zip(kinds, shape) if size > 1], x.ravel().tolist()
            d['initial'] = 0
    return out


def _by_agent(a, env):
    """Whether a formula has anything to do with agents."""
    return any(getattr(env.get(n), 'shape', None) for n in names_in(a)) or any(x[0] == 'fn' and ' ' in x[1] for x in throughout(a))


def _settled(x):
    """A plain number where nothing differs between agents."""
    return float(x.reshape(-1)[0]) if getattr(x, 'size', 2) == 1 else x


def over_agents(a, env):
    """What a formula gives for every agent, by Minsky's rules: what has no value is left out of sums, and is nan rather than an error elsewhere."""
    import numpy as np
    with np.errstate(all='ignore'):
        return _over(a, env, np, env[AXES], list(env[AXES]))


def _over(a, env, np, sizes, kinds):
    go = lambda x: _over(x, env, np, sizes, kinds)
    kind = a[0]
    if kind == 'num':
        return a[1]
    if kind == 'var':
        x = env[a[1]]
        return np.array([*x.values()]) if isinstance(x, dict) else x
    if kind == 'time':
        return env[None]
    if kind == 'const':
        return CONSTANTS[a[1]]
    if kind == 'data':
        return float(np.interp(env[None], [t for t, _ in a[2]], [v for _, v in a[2]]))
    if kind == 'sum':
        out = 0.0
        for x in a[1]:
            out = out + go(x)
        for x in a[2]:
            out = out - go(x)
        return out
    if kind == 'prod':
        over, under = 1.0, 1.0
        for x in a[1]:
            over = over * go(x)
        for x in a[2]:
            under = under * go(x)
        return _settled(np.divide(over, under)) if a[2] else over
    if kind == 'if':
        out = go(a[2])
        for c, v in reversed(a[1]):
            out = np.where(np.asarray(go(c)) >= 0.5, go(v), out)
        return _settled(out)
    if a[1].split(' ')[1:2] == ['once']:
        what, _, *whose = a[1].split(' ')
        n, *xs = [go(x) for x in a[2]]
        return _once(what, whose, xs[:int(n)], xs[int(n):], sizes, kinds, np)
    if a[1] in DRAW:
        return draw(a[1], *(go(x) for x in a[2]))
    op, _, axis = a[1].partition(' ')
    xs = [go(x) for x in a[2]]
    if op == 'switch':
        k = np.clip(np.floor(np.asarray(xs[0], float)), 0, len(xs) - 2).astype(int)
        return _settled(np.choose(k, np.broadcast_arrays(*xs[1:])))
    f = _ELEMENTWISE(np).get(op)
    if f:
        return _settled(np.asarray(f(*xs), float))
    x = np.asarray(xs[0], float)
    x = x if x.ndim else x.reshape([1] * len(kinds))
    at = kinds.index(axis) if axis else None
    if op == 'relabel':
        here = [i for i, n in enumerate(x.shape) if n > 1]
        if len(here) != 1 or x.shape[here[0]] != sizes[axis]:
            raise MkyError(f'relabel(x, {axis}) needs one number for each of {sizes[axis]} agents')
        return x.reshape([sizes[k] if k == axis else 1 for k in kinds])
    if op == 'gather':
        here = [i for i, n in enumerate(x.shape) if n > 1]
        if len(here) != 1:
            raise MkyError('gather(x, i) needs an x that differs over one kind of agent')
        v, i = x.ravel(), np.asarray(xs[1], float)
        ok = (i > -1) & (i <= len(v) - 1)
        low = np.where(ok, np.trunc(i), 0).astype(int)
        part = np.where(ok, i - low, 0)
        return _settled(np.where(ok, v[low] + np.where(part == 0, 0, (v[np.minimum(low + 1, len(v) - 1)] - v[low]) * part), np.nan))
    if op == 'size':
        return float(x.size if at is None else x.shape[at])
    if op in ('runningSum', 'runningProduct'):
        f = np.cumsum if op == 'runningSum' else np.cumprod
        return f(x, axis=at) if at is not None else f(x.ravel()).reshape(x.shape)
    if op == 'index':
        found = np.flatnonzero(x.ravel() > 0.5)
        return np.concatenate([found, np.full(x.size - len(found), np.nan)]).reshape(x.shape)
    how = {'sum': np.nansum, 'product': np.nanprod, 'mean': np.nanmean, 'supremum': np.nanmax, 'infimum': np.nanmin, 'median': np.nanmedian,
           'stdDev': lambda v, **k: np.nanstd(v, ddof=1, **k), 'supIndex': np.nanargmax, 'infIndex': np.nanargmin,
           'any': lambda v, **k: np.any(v > 0.5, **k), 'all': lambda v, **k: np.all(v > 0.5, **k)}.get(op)
    if how is None:
        raise NotImplementedError(op)
    return float(how(x)) if at is None else _settled(np.asarray(how(x, axis=at, keepdims=True), float))


def _ELEMENTWISE(np, kept={}):
    if not kept:
        many = lambda f: lambda *x: functools.reduce(f, x)
        kept.update({n: getattr(np, n) for n in 'sqrt exp sin cos tan sinh cosh tanh abs floor'.split()})
        kept.update(ln=np.log, asin=np.arcsin, acos=np.arccos, atan=np.arctan, frac=lambda x: x - np.floor(x), not_=lambda x: np.less_equal(x, 0.5), pow=np.power,
                    log=lambda x, b: np.log(x) / np.log(b), lt=np.less, le=np.less_equal, eq=np.equal, min=many(np.fmin), max=many(np.fmax),
                    and_=many(lambda x, y: np.greater(x, .5) & np.greater(y, .5)), or_=many(lambda x, y: np.greater(x, .5) | np.greater(y, .5)))
    return kept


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
    if AXES in env:
        if _by_agent(a, env):
            return over_agents(a, env)
        env = {n: v for n, v in env.items() if n != AXES}
    if a[0] == 'sum':
        n = len(a[1])
        return on_series(lambda *v: sum(v[:n]) - sum(v[n:]), *(evaluate(x, env) for x in (*a[1], *a[2])))
    if a[0] == 'prod':
        n = len(a[1])
        return on_series(lambda *v: math.prod(v[:n]) / math.prod(v[n:]), *(evaluate(x, env) for x in (*a[1], *a[2])))
    if a[0] == 'if' or a[:2] == ('fn', 'switch'):
        return chosen(a, env, evaluate)
    if a[0] == 'fn':
        xs = [evaluate(x, env) for x in a[2]]
        if a[1] in ON_SERIES and isinstance(xs[0], dict):
            return ON_SERIES[a[1]](*xs)
        if a[1] not in MATH:
            raise NotImplementedError(a[1])
        return on_series(MATH[a[1]], *xs)
    return value(a, env)


def pack_series(series, along=None):
    """A series in the binary form Minsky keeps in <tensorData>. With `along`, the name of an axis of numbers, Minsky plots it against them as soon as it opens the file."""
    text = lambda s: struct.pack('<Q', len(s.encode())) + s.encode()
    raw = struct.pack(f'<Q{len(series)}d', len(series), *(math.nan if v is None else v for _, v in series))
    raw += struct.pack('<QQ', 0, 1)                                     # every value present; one axis
    raw += text(along or SERIES_AXIS) + struct.pack('<i', 2 if along else 0) + text('') + struct.pack('<Q', len(series)) + b''.join(text(k) for k, _ in series)
    packed = zlib.compress(raw, 9)
    return base64.a85encode(packed + b'\0' * (-len(packed) % 4)).decode().replace('z', '!!!!!').replace(']', '~')


def pack_agents(values, axes):
    """The same for a number for each agent. axes is [(kind, how many)], the first varying fastest. Text labels make Minsky look agents up at once."""
    text = lambda s: struct.pack('<Q', len(s.encode())) + s.encode()
    raw = struct.pack(f'<Q{len(values)}d', len(values), *values) + struct.pack('<QQ', 0, len(axes))
    for kind, n in axes:
        raw += text(kind) + struct.pack('<i', 0) + text('') + struct.pack('<Q', n) + b''.join(text(f'{kind} {i}') for i in range(n))      # Minsky takes two axes with the same labels for one, whatever their names
    packed = zlib.compress(raw, 9)
    return base64.a85encode(packed + b'\0' * (-len(packed) % 4)).decode().replace('z', '!!!!!').replace(']', '~')


def unpack(text):
    """The values in a <tensorData> and its axes as [(name, labels, whether they are numbers)], or None if it holds anything but plain numbers along named axes."""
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
        empty, count = take('QQ')
        if empty or not 0 < count < 9:
            return None
        axes = []
        for _ in range(count):
            name, (kind,) = word(), take('i')
            if kind not in (0, 2):
                return None
            word()
            axes.append((name, [word() for _ in range(take('Q')[0])], kind == 2))
        return (values, axes) if math.prod(len(labels) for _, labels, _ in axes) == n else None
    except (ValueError, struct.error, zlib.error):
        return None


def unpack_series(text):
    """A series by period, or None for anything other than one axis of named periods."""
    found = unpack(text)
    if not found or len(found[1]) != 1 or len({*found[1][0][1]}) < len(found[0]) or unpack_agents(text):
        return None
    return dict(zip(found[1][0][1], (None if v != v else v for v in found[0])))


def unpack_agents(text):
    """What pack_agents packed: ([kinds], {kind: how many}, values with the last kind varying fastest), or None."""
    found = unpack(text)
    if not found or any(labels != [f'{kind} {i}' for i in range(len(labels))] for kind, labels, _ in found[1]):
        return None
    values, kinds = list(found[0]), {k: len(labels) for k, labels, _ in found[1]}
    if len(kinds) > 1:
        import numpy as np
        values = np.array(values).reshape([*kinds.values()], order='F').ravel().tolist()
    return [*kinds], kinds, [int(v) if v == int(v) else v for v in values] if all(map(math.isfinite, values)) else values


# The keys of each part of a spec. unused_keys warns about any other.
_DOC = 'description short_description hover minsky_name unit category source'
KEYS = {k: {*v.split()} for k, v in {
    '': ('name type description author metadata parameters state_variables equations derivatives data_sources '
         'godley_tables minsky_plots chain_config canvas simulation notes unsupported '
         'agents data sample estimates for_each functions scenarios payments expect stress fit ' + ' '.join(ABOUT)),
    'parameters': _DOC + ' default range series along each values',
    'state_variables': _DOC + ' initial each values',
    'equations': _DOC + ' formula initial',
    'function': 'inputs formula description',
    'data': 'file series',
    'sample': 'start end frequency',
    'estimate': 'y x from to forget window after',
    'derivatives': 'state_for formula',
    'data_sources': 'name target ' + _DOC,
    'payment': 'label from to amount using for changes',
    'expect': 'says scenario set until measure minus above below between margin steady within behavior from when',
    'fit': 'free match',
    'match': 'measure value path to from give',
    'when': 'scenario set until measure minus above below between steady within behavior from',
    'godley_tables': 'tables',
    'godley table': 'name display_name account flows asset_columns liability_columns equity_column equity_columns other_columns description hover',
    'godley flow': 'label entries',
    'minsky_plots': 'widgets',
    'plot': 'title ports width height options description hover markers',
    'ports': 'y_left y_right x',
    'plot options': ' '.join(PLOT_OPTIONS),
    'pen': 'variable label color width dash agents labels',
    'chain_config': 'default named_configurations',
    'chain': 'label description chains',
    'canvas': 'tables plots spacing arrange ratio columns bookmarks loops join_loops loop_strength captions start_here controls opens_with sections views tabs boxes',
    'box': 'title equations plot',
    'loop': 'title through says',
    'view': 'title show',
    'tab': 'title plots tables controls notes',
    'section': 'title note equations tables plots',
    'simulation': ' '.join(SIM_DEFAULT),
}.items()}


def unused_keys(spec):
    """Warnings for keys nothing reads: usually a misspelling."""
    out = []

    def look(where, kind, d):
        if isinstance(d, dict):
            for k in d:
                if k not in KEYS[kind] and d[k] is None:
                    out.append(f'{where}{k!r} is the end of a text cut off at a comma; put the whole text in quotes')
                elif k not in KEYS[kind]:
                    near = difflib.get_close_matches(str(k), KEYS[kind], 1)
                    out.append(f"{where}{k!r} is not used" + ('; put it under options' if kind == 'plot' and k in PLOT_OPTIONS else
                                                             f' (did you mean {near[0]}?)' if near else ''))

    for k in spec:
        if str(k).startswith('tensor'):
            raise MkyError(f'{k}: array models are not supported')
    if not isinstance(spec.get('godley_tables') or {}, dict):
        raise MkyError('godley_tables holds a list called tables: {tables: [{name: Bank, asset_columns: [...], flows: [...]}]}')
    instead = {'presets': 'scenarios', 'experiments': 'scenarios', 'plots': 'minsky_plots'}
    look('', '', {k: v for k, v in spec.items() if k not in instead})
    out += [f'{k!r} is not used; write {v} instead' for k, v in instead.items() if k in spec and not (k == 'plots' and v in spec)]
    for section in ('parameters', 'state_variables', 'equations'):
        for n, d in entries(section, spec):
            look(f'{section}.{n}: ', section, d)
    for d in spec.get('data_sources') or []:
        look(f"data source {d.get('name')}: ", 'data_sources', d)
    look('godley_tables: ', 'godley_tables', spec.get('godley_tables'))
    for t in (spec.get('godley_tables') or {}).get('tables') or []:
        if not isinstance(t, dict) or not t.get('name'):
            raise MkyError('each Godley table needs a name: {name: Bank, asset_columns: [...], liability_columns: [...], equity_column: ...}')
        if not isinstance(t.get('flows') or [], list) or not all(isinstance(f, dict) and isinstance(f.get('entries') or {}, dict) for f in t.get('flows') or []):
            raise MkyError(f"Godley table {t['name']}: flows is a list, with entries such as {{label: Wages, entries: {{Dep_F: -Wages, NW_F: -Wages}}}}")
        look(f"Godley table {t.get('name')}: ", 'godley table', t)
        for f in t.get('flows') or []:
            look(f"Godley table {t.get('name')}, flow {f.get('label')}: ", 'godley flow', f)
    for key, kind in (('payments', 'payment'), ('expect', 'expect')):
        for k, d in enumerate(spec.get(key) if isinstance(spec.get(key), list) else [], 1):
            look(f"{key}, {d.get('label') or d.get('says') or k}: " if isinstance(d, dict) else '', kind, d)
            if kind == 'expect' and isinstance(d, dict):
                look(f"expect, {d.get('says') or k}, when: ", 'when', d.get('when'))
    for d in spec.get('derivatives') or []:
        look(f"derivative of {d.get('state_for')}: ", 'derivatives', d)
    look('minsky_plots: ', 'minsky_plots', spec.get('minsky_plots'))
    for w in (spec.get('minsky_plots') or {}).get('widgets') or []:
        look(f"plot {w.get('title')!r}: ", 'ports', w.get('ports'))
        look(f"plot {w.get('title')!r}: ", 'plot', w)
        look(f"plot {w.get('title')!r}: ", 'plot options', w.get('options'))
        for p in [p for k in ('y_left', 'y_right') for p in (w.get('ports') or {}).get(k) or []]:
            look(f"plot {w.get('title')!r}: ", 'pen', p)
    look('chain_config: ', 'chain_config', spec.get('chain_config'))
    for n, c in ((spec.get('chain_config') or {}).get('named_configurations') or {}).items():
        look(f'chain {n}: ', 'chain', c)
    look('canvas: ', 'canvas', spec.get('canvas'))
    for c in (spec.get('canvas') or {}).get('sections') or []:
        look(f"canvas section {c.get('title')!r}: ", 'section', {k: v for k, v in c.items() if k not in ('made', 'rest')})        # both written by lower()
    for key, kind in (('loops', 'loop'), ('views', 'view'), ('tabs', 'tab'), ('boxes', 'box')):
        for c in given if isinstance(given := (spec.get('canvas') or {}).get(key), list) else []:
            look(f"canvas.{key} {c.get('title')!r}: " if isinstance(c, dict) else '', kind, c)
    for n, d in spec['functions'].items() if isinstance(spec.get('functions'), dict) else ():
        look(f'function {n}: ', 'function', d)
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
        return re.sub(r'[ \t\r\n"\']|=(?=&lt;=)', lambda m: f'&#{ord(m.group()):04d};', s)    # Minsky misreads bare quotes, and takes the < of =<= for a tag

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
            out.append(f"{pad}<{e.tag}{attrs}>{esc(text) if text.strip() or e.tag in ('string', 'name') else ''}</{e.tag}>")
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

ROW, GAP_X, GAP_Y, BESIDE = 40, 45, 34, 34              # BESIDE: from a plot to the names of its lines
SPACING = {'compact': 0.75, 'normal': 1, 'wide': 1.4}


def text_width(s):
    return 9 * len(re.sub(r'[\\{}_^]', '', re.sub(r'\\[A-Za-z]+', 'x', s))) + 26


def note_width(line, scale=1):
    """Minsky centres a note on its place, so notes only line up on the left if their widths are exact."""
    try:
        return Text(latex(line) or plain(' '), 12 * scale).width + 4
    except MkyError:                                    # a character or a formula that render cannot measure
        return 7 * scale * len(line)


class Node:
    """An icon in an equation tree. inputs: (port, Node), top to bottom."""

    def __init__(self, kind, width, inputs=(), **data):
        self.kind, self.width, self.inputs, self.data = kind, width, list(inputs), data


def made(node):
    """The equations worked out in a tree, first to last."""
    return [x for _, c in node.inputs for x in made(c)] + (node.data['box']['names'] if node.kind == 'Group' else [node.data['name']] if node.kind in ('def', 'IntOp') else [])


def edge_rows(halves):
    """The heights at which Minsky puts names on the edge of a group, and how far they reach: the first in the middle, then above and below by turns."""
    out, up, down = [], 0, 0
    for k, h in enumerate(halves):
        y = 0 if not k else up - h - 1.5 if k % 2 else down + h + 1.5
        up, down = (y - h - 1.5, down) if k % 2 else (up if k else -h - 1.5, y + h + 1.5)
        out.append(y)
    return out, max(-up, down)


class Block:
    """Things that are placed together: a drawing function and the space it needs."""

    def __init__(self, width, height, draw):
        self.width, self.height, self.draw = width, height, draw


def stack(blocks, gap):
    """Several blocks as one, each below the one before."""
    tops = [sum(b.height + gap for b in blocks[:i]) for i in range(len(blocks))]

    def draw(x, y):
        for b, top in zip(blocks, tops):
            b.draw(x, y + top)
    return Block(max(b.width for b in blocks), tops[-1] + blocks[-1].height, draw)


# What each note the compiler writes is, by which read and edit know it again. In a file it is the hover text, in the words of IN_WORDS
START, ABOUT_MODEL, STEP, OWN_STEP, PLOTS = 'Start here', 'Start here: about', 'Start here: step', 'Start here: to try', 'Start here: plots'
CAPTION, OF_TABLE, OF_PLOT, SETTING = 'What it is: ', 'About table: ', 'About plot: ', 'Setting: '
DASHBOARD, ON_TAB, TAB_NOTE, REMARK = 'Dashboard', 'On this tab: ', 'On this tab: note', 'Remark'
IN_WORDS = {START: 'How to use this model', ABOUT_MODEL: 'What this model is about', STEP: 'How to use this model, step by step', OWN_STEP: 'Something to try',
            PLOTS: 'What the model does over time', 'Section': 'A part of the model', 'Section note': 'What this part of the model does',
            'About this model': 'Who made this model, and when', REMARK: 'A remark by the author', TAB_NOTE: 'On this tab: a remark by the author', ON_TAB + 'title': 'On this tab: what it shows',
            ON_TAB + 'about': 'On this tab: what the model is about', ON_TAB + 'to try': 'On this tab: something to try',
            ON_TAB + 'scenario': 'On this tab: what this scenario changes'}
OPENINGS = {CAPTION: 'How this is worked out: ', OF_TABLE: 'What this table shows: ', OF_PLOT: 'What this plot shows: ', SETTING: 'What this setting does: ',
            ON_TAB + 'setting ': 'On this tab: what this setting does: '}         # the name of the thing follows


def in_words(tag, back=False):
    """The hover text of a note, from what it is; or back again. Files from before there were such texts hold what it is."""
    whole, openings = ({v: k for k, v in x.items()} if back else x for x in (IN_WORDS, OPENINGS))
    return whole.get(tag) or next((new + tag[len(old):] for old, new in openings.items() if tag.startswith(old)), tag)


def notes_of(root):
    return [i for i in (*root.iterfind('items/Item'), *root.iterfind('publicationItems/Item')) if i.findtext('type') == 'Item' and i.findtext('tooltip')]


def put_in_words(root, but=()):
    for i in notes_of(root):
        if i.findtext('id') not in but:
            replace(i, 'tooltip', in_words(i.findtext('tooltip')))


HOVER = 60                                              # letters on a line of hover text: Minsky does not break lines


def folded(text):
    """In lines of a readable length. The space stays where a line is broken, so that plain_text can join them."""
    out = []
    for line in text.split('\n'):
        row = None
        for word in line.split(' '):
            if row and len(row) + len(word) >= HOVER:
                out.append(row + ' ')
                row = None
            row = word if row is None else f'{row} {word}'
        out.append(row)
    return '\n'.join(out)


def hover_text(text):
    """A text as Minsky has to be given it. A letter after _ would be lowered, unless the author writes LaTeX."""
    return folded(text if '\\' in text else text.replace('_', '\\_'))


def plain_text(hover):
    """What hover_text was given."""
    joined = hover.replace(' \n', ' ')
    plain = joined.replace('\\_', '_')
    return joined if '\\' in plain else plain


def own_hover(d):
    return '\n'.join(' '.join(x.split()) for x in str(d.get('hover') or '').strip().split('\n'))


def name_and_meaning(name, about):
    """'Loan rate: Interest rate on loans', or the meaning alone if it opens with the name."""
    return about if about.lower().startswith(name.lower()) else f'{name}: {about}' if about else name


def short_name(hover, about):
    """The name in what name_and_meaning gave."""
    return '' if about and hover == about else hover[:-len(about) - 2] if about and hover.endswith(f': {about}') else hover


def integral_hover(m, n, label):
    """Minsky shows the hover text of an integrator, never that of the stock drawn on it."""
    d = m.info[n]
    return '\n'.join(x for x in (d['hover'], '' if d.get('own') or n in m.added else folded(equation(m, n, label))) if x)


def wrapped(text, width):
    """A text in lines of at most width letters. A range such as (0 to 6) and the last word after 'otherwise' stay on one line."""
    text = re.sub(r'\([-+.\de]+ (?:to|or) [-+.\de]+\)|\botherwise \S+$', lambda x: x[0].replace(' ', '\xa0'), text, flags=re.M)
    return '\n'.join('\n'.join(textwrap.wrap(x, width, break_long_words=False, break_on_hyphens=False)) for x in text.split('\n')).replace('\xa0', ' ')


def in_text(label):
    """A name inside a text. Minsky drops a space that follows a command such as \\omega, unless braces end it."""
    return re.sub(r'^(\\[A-Za-z]+)$', r'{\1}', label)


def with_symbols(m, text, every=False):
    """
    A text with the names of variables as Minsky shows them, or h_min would read as h with a small m, and then in. Unless every, only
    names with a _ in them and Greek letters, since a name such as jobs can be just a word.
    """
    def symbol(w):
        n = w[0]
        label = m.info[n]['label'] if n in m.info else n
        return in_text(label) if every or '_' in n or label.startswith('\\') else n
    return re.sub(r'(?<![\\{\w])[^\W\d]\w*', symbol, text)


def equation(m, n, label):
    """The equation for n, written out; '' if its value comes from data or a table."""
    a = (m.source or {}).get(n) or m.eqs.get(n) or (None if n in m.stocks else m.derivs.get(n))
    if a is None or a[0] == 'data':
        return ''
    name = in_text(label(n))
    left = name if n in m.eqs else f'Change in {name} each period' if m.stepped else f'd {name} / dt'
    shown = lambda x: in_text(label(x)) if x in m.info else x
    return f'{left} = {written(a, shown)}'


def captions(m, formulas=True):
    """Everything the canvas says about the parts of a model, as {hover text of the note: its text}."""
    label = lambda n: m.info[n]['label'] if n in m.info else n
    says = {n: ' '.join((d.get('about') or d['tip']).split()) for n, d in m.info.items() if n not in m.added}
    out = {}
    for n, text in says.items():
        line = equation(m, n, label) if formulas else ''
        if n not in m.params and (text or line):
            out[CAPTION + label(n)] = '\n'.join(x for x in (line, text) if x) if line else f'{label(n)}: {text}'
    for n, p in m.params.items():
        if 'series' not in p:
            lo, hi = slider_ends(p)
            ends = f'{lo:g} or {hi:g}' if p.get('cases') and hi - lo == 1 else f'{lo:g} to {hi:g}'
            out[SETTING + label(n)] = f'{says.get(n) or label(n)} ({ends})'
    out.update({OF_TABLE + t['title']: t['about'] for t in m.tables if t['about']})
    out.update({OF_PLOT + p['title']: p['about'] for p in m.plots if p['about']})
    return {**out, **({ABOUT_MODEL: ' '.join(m.description.split())} if m.description else {})}


class Drawer:
    def __init__(self, model, next_id=0, label=None):
        self.m, self.next_id = model, next_id
        self.items, self.wires, self.described = [], [], set()
        self.links, self.pending, self.filled, self.tables = {}, set(), set(), {}
        self.on_dashboard, self.groups, self.inside = [], [], None
        self.label = label or (lambda n: model.info[n]['label'])
        self.says = captions(model) if model.canvas['captions'] else {}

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

    def opens_each(self, n):
        """The numbers with which each agent opens, as Minsky keeps them, or None if all have the same."""
        m = self.m
        if n not in m.opens_each and 'each' not in m.params.get(n, ()):
            return None
        kinds, values = m.opens_each[n] if n in m.opens_each else (m.params[n]['each'], m.params[n]['values'])
        if len(kinds) > 1:
            import numpy as np
            values = np.array(values).reshape([m.agents[k] for k in kinds]).ravel(order='F').tolist()
        return pack_agents(values, [(k, m.agents[k]) for k in kinds])

    def opening(self, n):
        m = self.m
        v = m.opens_on if n == SCENARIO and m.opens_on is not None else m.params[n]['value'] if n in m.params else m.states[n]
        return self.label(v) if isinstance(v, str) else number(v)

    def variable(self, n, x, y, ports=None, describe=False):
        m = self.m
        if self.inside and n in self.inside['takes']:       # a name of the box's own, which the wire into the box gives its value
            e, ids = self.item('Variable:flow', x, y, 2)
            put(e, 'name', self.own_name(n))
            return e, ids
        kind = ('parameter' if n in m.params else 'stock' if n in m.stocks else 'integral' if n in m.states else 'flow')
        e, ids = self.item(f'Variable:{kind}', x, y, ports or {'parameter': 1, 'stock': 1}.get(kind, 2))
        put(e, 'name', self.label(n))
        if n in m.params and 'series' in m.params[n]:
            if n not in self.filled:
                self.filled.add(n)
                put(e, 'tensorData', pack_series(m.params[n]['series'], m.params[n].get('along')))
        elif each := self.opens_each(n):
            if n not in self.filled:
                self.filled.add(n)
                put(e, 'tensorData', each)
        elif n in m.params:
            put(e, 'init', self.opening(n))
            slider(e, m.params[n])
        elif n in m.states:
            put(e, 'init', self.opening(n))
        if (describe or n not in m.eqs) and n not in self.described:
            self.described.add(n)
            for tag, key in (('detailedText', 'text'), ('tooltip', 'hover')):
                if m.info[n][key]:
                    put(e, tag, m.info[n][key])
            if m.sim['check_units'] and m.info[n]['unit'] and n not in m.eqs:      # Minsky works out the units of flows itself
                put(e, 'units', m.info[n]['unit'])
        return e, ids

    def integrator(self, n, x, y, port):
        e, ports = self.item('IntOp', x, y, [port, self.new_id(), self.new_id()])
        if text := integral_hover(self.m, n, self.label):
            put(e, 'tooltip', text)
        return e, ports

    def hidden(self, n, icon):
        """A stock with no icon of its own. Minsky keeps the texts of a variable with its icons, so it gets one that its table hides."""
        d = self.m.info[n]
        if d['hover'] or d['text'] or d['unit']:
            self.described.discard(n)
            for p in self.variable(n, float(icon.findtext('x')), float(icon.findtext('y')))[1]:
                put(icon.find('ports'), 'int', p)
            for g in self.groups:
                if icon.findtext('id') in [e.text for e in g.iterfind('items/int')]:
                    put(g.find('items'), 'int', self.items[-1].findtext('id'))
                    outer_names(self.items[-1])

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
        if kind == 'if' and self.m.agents and len(self.m.kinds_of(a)) > 0:
            return self.by_agent(a)
        if kind == 'if':
            result = a[2]
            for cond, val in reversed(a[1]):
                result = Node('SwitchIcon', 60, [(1, self.tree(cond)), (2, result if isinstance(result, Node) else self.tree(result)),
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
        if op == 'switch' and self.m.agents and len(self.m.kinds_of(a)) > 0:
            *upto, last = args[1:]
            return self.by_agent(('if', tuple((('fn', 'lt', (args[0], ('num', float(k)))), x) for k, x in enumerate(upto, 1)), last))
        if op == 'switch':
            return Node('SwitchIcon', 28 + switch_size(len(args) - 1), [(k, self.tree(x)) for k, x in enumerate(args, 1)])
        op, _, axis = op.partition(' ')
        if op in DRAW:                                      # a user function: Minsky works these out for single numbers only
            n = number(args[0][1])
            name = f'{op}_{n}(draw_x,draw_y)'
            return Node('UserFunction', text_width(name) + 10, [(1, Node('VarConstant', text_width('0'), init='0')), (2, self.tree(args[1]))], name=name, expression=DRAW[op].format(k=n))
        if op == 'relabel':
            return self.relabelled(self.tree(args[0]), axis)
        if op == 'gather' and self.m.agents:
            node, to = self.binary(op, args[:1], args[1:]), self.m.kinds_of(args[1])
            return self.relabelled(node, to[0]) if to else node
        if self.m.agents and len(args) > 2 and op in MANY_ARG.values():
            return self.tree(functools.reduce(lambda x, y: ('fn', op, (x, y)), args))
        if len(args) == 1:
            return Node(f'Operation:{op}', 44, [(1, self.tree(args[0]))], **{'axis': axis} if axis and len(self.m.kinds_of(args[0])) > 1 else {})
        return self.binary(op, args[:1], args[1:])

    def relabelled(self, node, kind):
        """Minsky lays what gather finds along the axis it looked in. A switch takes the axis of its first case and here always the second, so it moves the numbers to another axis."""
        return Node('SwitchIcon', 28 + switch_size(2), [(1, Node('VarConstant', text_width('1'), init='1')), (2, Node('var', text_width(self.label(kind)), name=kind)), (3, node)])

    def by_agent(self, a):
        """A choice made by every agent. Minsky's switch takes its shape from the first case, and the whole app stops if another has more, so this is written with products."""
        out = a[2]
        for cond, val in reversed(a[1]):
            test = cond if cond[:2] in {('fn', b) for b in BOOLEAN} else ('fn', 'le', (ONE, cond))
            out = total((ratio((test, val), ()), ratio((('fn', 'not_', (test,)), out), ())), ())
        return self.tree(out)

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

    def defined(self, n, beside=()):
        """The tree that calculates n. Equations linked to it are drawn in place, where n first uses them. beside names what a loop wires straight into it."""
        outer, self.pending = self.pending, {a for a, b in self.links.items() if b == n}
        b = self.m.boxed.get(n)
        if b and b is not self.inside:
            inputs = [(k, self.tree(('var', x))) for k, x in enumerate(b['takes'], 1)]
            self.pending = outer
            # Minsky hides a wire from one closed box to another, so an arrow that passes the value on stands between them
            seen = lambda c: c.kind == 'Group' or c.kind == 'var' and c.data['name'] in beside and c.data['name'] in self.m.boxed
            return Node('Group', self.shape(b)[0], [(k, Node('Operation:copy', 34, [(1, c)]) if seen(c) else c) for k, c in inputs], name=n, box=b)
        root = self.tree(self.m.eqs[n] if n in self.m.eqs else self.m.derivs[n])
        self.pending = outer
        integral = n not in self.m.eqs
        return Node('IntOp' if integral else 'def', text_width(self.label(n)) + (45 if integral else 0), [(1, root)], name=n)

    def own_name(self, n):
        """
        What a box calls a name it takes. Minsky makes every item before it puts any in a group, and then no name can be both a flow and
        an integral or a stock, so one of those ends in an empty subscript, which does not show.
        """
        return self.label(n) + ('' if n in self.m.eqs else '_{}')

    def shape(self, b):
        """The width and height of a box, half the width of each name on its left edge with its height, and half that of the one on its right."""
        size = lambda n: (t := Text(latex(self.label(n))), t.width / 2, t.height / 2)[1:]
        takes, gives = [size(n) for n in b['takes']], size(b['gives'])[0]
        rows, reach = edge_rows([h for _, h in takes])
        left = max([10, *(2 * w + 5 for w, _ in takes)])
        right = 2 * gives + 5
        w = max(left + right + FACE[0], 2 * max(left, right) + Text(latex(b['title'], 'regular')).width + 6)       # the title is in the middle of the box, and fits in the plot
        return math.ceil(w), math.ceil(max(FACE[1], 2 * reach + 8)), left, [(half, y) for (half, _), y in zip(takes, rows)], gives

    def box(self, b, x, y, way):
        """
        Draws a box, and returns its ports as icon does. Its equations are inside as one tree, over a plot of what the box gives. The names
        it takes belong to it, so the wires that come in are what they are worth: that is what makes it part of the loop it is on.
        """
        m, names, before = self.m, b['names'], (self.items, self.wires, self.links, self.inside)
        self.items, self.wires, self.inside = [], [], b
        uses = lambda n: names_in(m.eqs[n] if n in m.eqs else m.derivs[n])
        self.links = {n: u for i, n in enumerate(names) if (u := next((u for u in names[i + 1:] if n in uses(u)), None))}
        blocks = [self.block(self.defined(n)) for n in names if n not in self.links]
        w, h, left, takes, half = self.shape(b)
        # Minsky writes the title of a box across the top of its plot, so the plot has a blank title of its own to keep that much room
        title, line = Text(latex(b['title'], 'regular')).height, Text(plain(' '), .05 * h).height
        room = '\n'.join(' ' * math.ceil((1.5 * title - 9) / line)) if b['title'] else ''
        face = b['face'] is not False and self.plot({'title': room, 'about': '', 'hover': '', 'markers': [], 'left': [(b['gives'], '', ())], 'right': [],
                                                     'x': None if b['face'] == 'time' else b['face'], 'options': {'legend': False}, 'size': (300, 200)})
        stack(blocks, 40).draw(0, 0)
        gives = next(i for i in self.items[::-1] if i.findtext('type').startswith('Variable:') and i.findtext('name') == self.label(b['gives']))
        if b['gives'] not in m.eqs:
            gives = self.variable(b['gives'], 0, 0)[0]
        if face:
            face.draw(0, sum(k.height + 40 for k in blocks))
        edges = [self.variable(n, 0, 0)[0] for n in b['takes']]
        inner = [i for i in self.items if i is not gives and i not in edges]
        l, t, r, u = around_all(inner)
        for i in inner:
            replace(i, 'x', round(way * (float(i.findtext('x')) - (l + r) / 2), 1))
            replace(i, 'y', round(float(i.findtext('y')) - (t + u) / 2, 1))
        for i, across, down in ((gives, w / 2 - half - 2.5, 0), *((i, left / 2 - w / 2, v) for i, (_, v) in zip(edges, takes))):
            replace(i, 'x', round(way * across, 1))
            replace(i, 'y', round(way * down, 1))
        own = {self.own_name(n) for n in b['takes']}
        for i in self.items:
            if way < 0 and i.findtext('type') != 'PlotWidget':
                replace(i, 'rotation', 180)
            if i.findtext('name') not in own or not i.findtext('type').startswith('Variable:'):
                outer_names(i)
        shown = next((i.findtext('id') for i in inner if i.findtext('type') == 'PlotWidget'), -1)
        g = ET.Element('Group')
        for k, v in (('id', self.new_id()), ('type', 'Group'), ('x', round(x, 1)), ('y', round(y, 1)), ('scaleFactor', 1), ('rotation', 0 if way > 0 else 180), ('width', w), ('height', h),
                     ('ports', None), ('bookmark', False), ('name', b['title']), ('displayPlot', shown)):
            put(g, k, v)
        id_of, ports = lambda i: i.findtext('id'), lambda i: [p.text for p in i.find('ports')]
        for tag, what in (('items', self.items), ('inVariables', edges), ('outVariables', [gives])):
            fill(g, tag, 'int', map(id_of, what))
        self.groups.append(g)
        items, wires = self.items, self.wires
        self.items, self.wires, self.links, self.inside = before
        self.items += items
        self.wires += wires
        return [ports(gives)[0], *(ports(i)[1] for i in edges)]

    def block(self, root):
        columns, rows = [], [0]
        leaf = lambda c: (c.kind, c.data.get('name'), c.data.get('init')) if c.kind in ('var', 'VarConstant') else None

        def place(node, depth):
            while len(columns) <= depth:
                columns.append(0)
            columns[depth] = max(columns[depth], node.width)
            node.depth = depth
            if node.kind == 'SwitchIcon':               # cases in a row with one value share its icon
                for k in range(2, len(node.inputs)):
                    if leaf(node.inputs[k][1]) and leaf(node.inputs[k][1]) == leaf(node.inputs[k - 1][1]):
                        node.inputs[k] = node.inputs[k][0], node.inputs[k - 1][1]
                short = switch_size(len(node.inputs) - 1) / ROW - len({id(c) for _, c in node.inputs}) + 1
                rows[0] += max(0, short) / 2            # the switch is taller than what is left
            ys = [place(c, depth + 1) for c in {id(c): c for _, c in node.inputs}.values()]
            if node.kind == 'SwitchIcon':
                rows[0] += max(0, short) / 2
                ys = ys[1:]            # level with its cases; the selector comes in from above
            if ys:
                node.y = (ys[0] + ys[-1]) / 2
            else:
                node.y = rows[0] * ROW
                rows[0] += 1
            return node.y
        place(root, 0)
        spare = max(0, self.shape(root.data['box'])[1] + 30 - rows[0] * ROW) / 2 if root.kind == 'Group' else 0
        width = sum(columns) + GAP_X * (len(columns) - 1)
        right = [width - sum(columns[:d]) - GAP_X * d for d in range(len(columns))]

        def draw(x0, y0):
            def emit(node):
                x, y = x0 + right[node.depth] - node.width / 2, y0 + ROW / 2 + spare + node.y
                once = {}
                sources = [(p, once[id(c)] if id(c) in once else once.setdefault(id(c), emit(c))) for p, c in node.inputs]
                ports = self.icon(node, x, y)
                for p, src in sources:
                    self.wire(src, ports[p])
                return ports[0]
            emit(root)
        return Block(width, rows[0] * ROW + 2 * spare, draw)

    def icon(self, node, x, y):
        k, d = node.kind, node.data
        if k == 'Group':
            return self.box(d['box'], x, y, 1)
        if k in ('var', 'def'):
            return self.variable(d['name'], x, y, describe=k == 'def')[1]
        if k == 'IntOp':
            var, vp = self.variable(d['name'], x + 20, y, describe=True)
            e, ports = self.integrator(d['name'], x - (node.width - 45) / 2, y, vp[0])
            put(e, 'intVar', var.findtext('id'))
            return ports
        if k == 'VarConstant':
            e, ports = self.item(k, x, y, 1)
            put(e, 'init', d['init'])
            return ports
        if k == 'SwitchIcon':
            size = switch_size(len(node.inputs) - 1)
            return self.item(k, x, y, 1 + len(node.inputs), size, size)[1]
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
        if 'axis' in d:
            put(e, 'axis', d['axis'])
        if 'expression' in d:
            put(e, 'name', d['name'])
            put(e, 'expression', d['expression'])
        return ports

    # other blocks ---------------------------------------------------------
    def godley(self, t):
        data = godley_cells(self.m, t, self.label)
        w, h = table_size(data, ['noAssetClass'] + [cls for _, cls in t['cols']])

        def draw(x, y):
            e, _ = self.item('GodleyIcon', x + w / 2, y + h / 2, 0, w, h)
            put(e, 'name', t['title'])
            if t['hover']:
                put(e, 'tooltip', t['hover'])
            self.tables[t['title']] = e
            fill_godley(e, data, t)
            for tag, on in (('editorMode', True), ('buttonDisplay', False), ('variableDisplay', False)):
                put(e, tag, on)
        return self.captioned(Block(w + 20, h + 20, draw), [OF_TABLE + t['title']], 14)

    def frame(self, p, size=None):
        """A plot's size, where its legend goes, and the room that needs beside the frame and above it."""
        left, right = p['left'], p['right']
        w, h = size or (p['size'][0], max(p['size'][1], 36 * max(1, len(left), len(right))))
        # The legend goes right of the frame, or above it if there are variables on the right or the plot is on the dashboard, where width is short. Its place is in units of the drawing inside.
        used = 0.071 * (h - 10) if p['title'] else 0
        inner, spot, beside, above = h - 10 - used, (.1, .95), 0, 0
        if {**PLOT_DEFAULTS, **p['options']}['legend'] == 'outside':
            names = [tip or self.m.info[v]['tip'] or v for v, tip, _ in (*left, *right)] + [self.m.info[v]['tip'] or v for v in p['markers']]
            letters, rows = max(map(len, [*names, ' '])), len(names)
            if self.m.menu:                             # render can show every scenario at once, and then names them here
                letters, rows = max(letters, *map(len, self.m.menu)), max(rows, math.ceil((len(self.m.menu) + len(left) + len(right)) / 2))
            if right or self.m.dashboard:
                above = 0.09 * inner * rows + 8
                spot = 0, 1 + (used + above) / inner
            else:
                beside = 14 + 0.06 * (w - 20) + 0.036 * inner * letters
                spot = (w + 4) / (w - 20), 1
        return w, h, spot, beside, above

    def plot(self, p):
        left, right, n = p['left'], p['right'], max(PER_SIDE, len(p['left']), len(p['right']))
        w, h, spot, beside, above = self.frame(p)
        name_width = lambda v: shown_width(self.label(v)) + 4
        lw, rw = (max([name_width(v) for v, *_ in pens] or [0]) for pens in (left, right))
        # Minsky styles lines in the order they are wired, whatever ports they use. Minsky 3.3 goes by port, so the right-hand lines have a second place
        styles = {side * len(left) + i: {'color': hex_colour(PALETTE[(i + side * len(left)) % len(PALETTE)]), **dict(style)}
                  for side, pens in enumerate((left, right)) for i, (_, _, style) in enumerate(pens)}
        by_port = {n + i: styles[len(left) + i] for i in range(len(right))}
        marks = range(len(left) + len(right), len(left) + len(right) + len(p['markers']))           # Minsky styles marker lines after these
        styles = {**by_port, **styles, **{i: {**MARKER, **({'color': by_port[i]['color']} if i in by_port else {})} for i in marks}}
        x_plot, options = lw + BESIDE + w / 2, {**PLOT_DEFAULTS, **p['options']}
        def draw(x0, y0):
            y0 += above
            e, ports = self.item('PlotWidget', x0 + x_plot, y0 + h / 2, 6 + 4 * n, w, h)
            put(e, 'name', p['title'])
            if p['hover']:
                put(e, 'tooltip', p['hover'])
            for k, v in options.items():
                if (k, v) != ('legend', False):         # Minsky shows a legend whenever the tag is present
                    put(e, k, 'boundingBox' if v == 'outside' else v)
            legend = put(e, 'legendGeometry')
            for k, v in (('legendLeft', round(spot[0], 4)), ('legendTop', round(spot[1], 4)), ('legendFontSz', .03)):
                put(legend, k, v)
            if p['markers']:
                fill(e, 'verticalMarkers', 'string', [self.label(v) for v in p['markers']])
            palette = put(e, 'palette')
            for i in range(max(2 * n, *(k + 1 for k in styles))):
                look, style = styles.get(i, {}), put(palette, 'LineStyle')
                rgb = bytes.fromhex(look.get('color', '#000000')[1:])
                colour = put(style, 'colour')
                for k, v in zip('rgba', (*(round(c / 255, 4) for c in rgb), 1)):
                    put(colour, k, v)
                put(style, 'width', look.get('width', 1))
                put(style, 'dashStyle', look.get('dash', 'solid'))
            for side, pens in enumerate((left, right)):
                for i, (v, tip, _) in enumerate(pens):
                    at = x0 + lw - name_width(v) / 2 if side == 0 else x0 + x_plot + w / 2 + BESIDE + name_width(v) / 2
                    self.wire(self.variable(v, at, y0 + h * (i + .5) / n)[1][0], ports[6 + side * n + i],
                              tip or (self.m.legend(v) if self.m.info[v]['hover'] != self.m.info[v]['tip'] else ''))     # or Minsky takes the hover text
            if p['x']:
                src = self.variable(p['x'], x0 + x_plot, y0 + h + 36)[1][0]
                for side, pens in enumerate((left, right)):
                    for i in range(len(pens)):
                        self.wire(src, ports[6 + (2 + side) * n + i])
        block = Block(lw + BESIDE + w + (BESIDE + rw if right else beside), above + h + (56 if p['x'] else 0), draw)
        return self.captioned(block, [OF_PLOT + p['title']], 8)

    def note(self, text, tip='', scale=1):
        text = with_symbols(self.m, text)
        lines = text.split('\n')
        w, h = max(note_width(x, scale) for x in lines), 20 * scale * len(lines)

        def draw(x, y):
            e, _ = self.item('Item', x + w / 2, y + h / 2, 0, w, h)
            replace(e, 'scaleFactor', scale)
            put(e, 'detailedText', text)
            if tip:
                put(e, 'tooltip', tip)
        return Block(w, h, draw)

    def captioned(self, block, keys, gap=8):
        """A block under whatever the canvas has to say about it, side by side where there is room."""
        keys = [k for k in keys if k in self.says]
        if not keys:
            return block
        notes = [self.note(wrapped(self.says[k], 60 if len(keys) > 1 else max(48, int(block.width / 7))), k) for k in keys]
        fit = int((block.width + 30) // (max(b.width for b in notes) + 30))
        placed, right, _ = columns(notes, 0, 0, count=max(1, min(fit, len(notes))), gap=0.3)
        return stack([Block(right, extent(placed)[1], lambda x, y: [b.draw(x + u, y + v) for b, u, v in placed]), block], gap)

    def definition(self, n):
        root = self.defined(n)
        return self.captioned(self.block(root), [CAPTION + self.label(x) for x in made(root)])

    def start_here(self):
        """What the model is, how to read and run it, and what its author suggests trying."""
        m, c, sim = self.m, self.m.canvas, self.m.sim
        wide = 42 if m.dashboard else 90
        since = f"from {sim['time_unit'] or 't ='} {sim['t0']:g}"
        steps = [f"Press Play in the toolbar. The model runs {since}{f' to {sim['tmax']:g}' if math.isfinite(sim['tmax']) else ' until you press it again'}"
                 + (', and the plots fill in as it goes.' if m.plots else '.')]
        titled = [s for s in m.sections if s['title']]
        if len(titled) > 1:
            order = {'wide': 'in order: down each column, then on to the next', 'down': 'from top to bottom', 'across': 'from left to right'}
            steps.append(f"Read the {len(titled)} sections {order[c['arrange']]}."
                         + (' The Bookmarks menu jumps to each one.' if c['bookmarks'] else ''))
        if c['tabs'] and c['tabs'][0]['plots']:
            steps.append(f"The {c['tabs'][0]['title']} tab has the plots{' and the main settings' if c['tabs'][0]['controls'] else ''} {'again, on a page of their own' if m.dashboard else 'on one page'}.")
        if m.params:
            steps.append('A blue box with a dot is a setting. Drag the dot, then press Reset and Play to see what changes.'
                         + (f" The main ones are {'above' if m.dashboard else 'beside'} this note." if c['controls'] else ''))
        if m.menu:
            steps.append(f"The setting {SCENARIO} picks what happens: {m.info[SCENARIO]['about']}. {f'It starts on {m.opens_on}, and' if m.opens_on else 'It'} can {'' if m.opens_on else 'also '}be changed while the model runs.")
        own = [with_symbols(m, x, every=True) for x in c['steps']]
        steps.append('A red box is calculated. A name that appears in several places is the same variable everywhere.')
        if m.tables:
            opening = [row_sum(godley_cells(m, t, self.label), ['noAssetClass'] + [k for _, k in t['cols']], 1) for t in m.tables]
            tiny = [x for x in opening if x != '0' and re.fullmatch(r'-?[\d.]+(e[-+]?\d+)?', x)]
            steps.append('In a table, each column is a balance and each row is something that changes it. A row balances when its last cell is 0.'
                         + (' In the first row, Initial Conditions, that cell can show names instead: what they are worth adds up to 0.' if any(x != '0' and x not in tiny for x in opening) else '')
                         + (f' {tiny[0]} is 0 with a rounding error.' if tiny else ''))
        if m.loops:
            steps.append('A reinforcing loop makes a change grow. A balancing loop works against it.')
        if m.boxes:
            steps.append('A box with a plot on it holds one step of a loop: what it takes on one edge, what it gives on the other. Zoom in on it to see how it is worked out.')
        if not m.eqs and not m.states:                      # only plots of what is in the file
            steps = []
        about = [self.note(wrapped(' '.join(m.description.split()), wide), ABOUT_MODEL)] if m.description else []
        return stack([self.note('Start here', START, 1.4), *about]
                     + [self.note(wrapped(f'{k}. {x}', wide), STEP if k <= len(steps) else OWN_STEP) for k, x in enumerate(steps + own, 1)], 8)

    def controls(self):
        """The parameters worth changing, each with its slider and what it does."""
        names, text = self.m.canvas['controls'], captions(self.m)
        wide = max(text_width(self.label(n)) for n in names)

        def row(n):
            note = self.note(wrapped(text[SETTING + self.label(n)], 31 if self.m.dashboard else 60), SETTING + self.label(n))
            h = max(ROW, note.height)

            def draw(x, y):
                self.variable(n, x + wide / 2, y + h / 2)
                note.draw(x + wide + 12, y + (h - note.height) / 2)
            return Block(wide + 12 + note.width, h, draw)
        return stack([self.note('Main settings', START, 1.4), *map(row, names)], 4)


def dashboard(d, words, settings):
    """
    The settings and the words down the left and every plot beside them, so that at full size a window shows the settings next to
    the first plots. Plots go two across and three down, and then on to the right.
    """
    left = columns(settings + words, 0, 0, count=1)[0]
    x, y = (extent(left)[0] + 0.6 * GAP_X if left else 0), 0
    head = d.note('Plots', PLOTS, 1.4)
    out, y = left + [(head, x, 0)], head.height + 10
    plots = d.on_dashboard = [d.plot(p) for p in d.m.plots]
    for k in range(0, len(plots), 6):
        block = plots[k:k + 6]
        wide, low = [max(b.width for b in block[i::2]) for i in range(min(2, len(block)))], y
        for row in (block[i:i + 2] for i in range(0, len(block), 2)):
            out += [(b, x + i * (wide[0] + 0.6 * GAP_X), low) for i, b in enumerate(row)]
            low += max(b.height for b in row) + 0.5 * GAP_Y
        x += sum(wide) + 0.6 * GAP_X * len(wide)
    return out


def switch_size(cases):
    """Width and height of a switch: Minsky wants 8 for each case."""
    return max(32, 8 * cases)


def slider_ends(p):
    if p.get('cases'):
        return p['range'] or (0, p['cases'] - 1)
    return p['range'] or (min(0, 2 * p['value']), max(0, 2 * p['value']) or 1)


def slider(e, p):
    lo, hi = slider_ends(p)
    s = put(e, 'slider')
    for k, v in (('stepRel', False), ('visible', True), ('min', float(lo)), ('max', float(hi)), ('step', 1.0 if p.get('cases') else (float(hi) - float(lo)) / 100)):
        put(s, k, v)


def godley_cells(m, t, label):
    def cell(k, flow):
        return '' if not k else {1: '', -1: '-'}.get(k, number(k)) + label(flow)

    def opening(v):
        return label(v) if isinstance(v, str) else number(v)
    label_of, label = label, lambda n: label_of(m.read.get(n, n))
    cols = [c for c, _ in t['cols']]
    flows = {}
    for name, flow in t['rows']:
        flows.setdefault(name, []).append(flow)
    rows = [[f'{name} ({label(flow)})'.strip() if len(flows[name]) > 1 else name or label(flow)] + [cell(row.get(c), flow) for c in cols]
            for (name, flow), row in t['rows'].items()]
    return [['Flows / Stock Vars'] + [label(c) for c in cols], ['Initial Conditions'] + [opening(m.states[c]) for c in cols]] + rows


def row_sum(cells, kinds, r):
    """
    What Minsky puts in the last cell of a row of a table: assets less liabilities and equity. It adds up names, not what they are worth,
    so the opening row shows names wherever a balance opens at one.
    """
    signs, sums = [-1 if k in ('liability', 'equity') else 1 for k in kinds], {}
    for cell, s in zip(cells[r][1:], signs[1:]):
        m = re.match(r'\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|[-+])?\s*(.*)', cell, re.S)
        coef, name = m.group(1), m.group(2).strip()
        if not cell.strip():
            coef = 0.0
        else:
            coef = {'-': -1.0, '+': 1.0, None: 1.0}.get(coef) if coef in ('-', '+', None) else float(coef)
        if name or is_opening(cells[r][0]):
            sums[name] = sums.get(name, 0) + s * coef
    out = ''
    for name, k in sorted(sums.items(), key=lambda p: p[0].encode()):
        if k:
            out += '+' if out and k > 0 else ''
            out += '-' if k == -1 else '' if k == 1 else f'{k:g}'
            out += name
    return out or '0'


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


def pack(blocks, limit, gap=1.0):
    """Each block in turn as high as it fits, then as far left, within a width of limit."""
    out, steps, across, down = [], [(0, 0)], 2 * GAP_X * gap, GAP_Y * gap
    for b in blocks:
        best = None
        for i, (x, _) in enumerate(steps):
            if x and x + b.width > limit:
                break
            y = max(v for (u, v), after in zip(steps[i:], [u for u, _ in steps[i + 1:]] + [math.inf]) if u < x + b.width + across)
            if best is None or y < best[1]:
                best = x, y
        x, y = best
        out.append((b, x, y))
        end = x + b.width + across
        level = [v for u, v in steps if u <= end][-1]
        steps = sorted([p for p in steps if p[0] < x or p[0] > end] + [(x, y + b.height + down), (end, level)])
    return out


def beside(body, blocks, limit, gap=1.0, low=False):
    """The body with each block to the right of whatever is level with it, where it adds least to the whole, or least to its height if low."""
    placed, step = list(body), 1.6 * GAP_X * gap
    for b in blocks:
        w, h = extent(placed)
        best = None
        for y in sorted({0, *(v + a.height + GAP_Y * gap for a, _, v in placed)}):
            x = max((u + a.width + step for a, u, v in placed if v < y + b.height + GAP_Y * gap and y < v + a.height + GAP_Y * gap), default=0)
            cost = (x + b.width > limit, max(h, y + b.height) if low else 0, max(w, x + b.width) * max(h, y + b.height), y, x)
            if best is None or cost < best[0]:
                best = cost, x, y
        placed.append((b, *best[1:]))
    return placed


class Section:
    """What one section holds, ready to be laid out at any width."""

    def __init__(self, d, section, links, rings=()):
        m = d.m
        roots, feeds = [n for n in section['equations'] if n not in links], set(links.values())
        joined, single = [d.definition(n) for n in roots if n in feeds], [d.definition(n) for n in roots if n not in feeds]
        by_name = {t['name']: t for t in m.tables}
        self.name, self.c, self.gap, self.rings = section['title'], m.canvas, SPACING[m.canvas['spacing']], list(rings)
        self.trees = sorted(joined, key=lambda b: -b.width * b.height) + single
        self.tables = [d.godley(by_name[n]) for n in section['tables']]
        self.plots = [d.plot(p) for p in m.plots if p['title'] in section['plots']]
        self.title = [d.note(section['title'], 'Section', 1.3)] * bool(section['title']) + [d.note(section['note'], 'Section note')] * bool(section['note'] and section['title'])

    def layout(self, limit, low=False):
        """Everything placed from (0, 0), about limit wide, and as low as that allows if low: tables and plots on the sides asked for, the rest between them."""
        c, gap = self.c, self.gap
        side = max((b.width for b in self.plots), default=0) + 1.6 * GAP_X * gap if c['plots'] == 'right' and self.plots else 0
        room = max(limit - side, max((b.width for b in self.rings + self.trees), default=0))
        if c['columns'] and self.trees:
            body = pack(self.rings, room, 1.2 * gap)
            low = extent(body)[1] + 1.5 * GAP_Y * gap if body else 0
            body += moved(columns(self.trees, 0, 0, 1.3, c['columns'], gap)[0], 0, low)
        else:
            body, ring = pack(self.rings + self.trees, room, gap), max((b.width for b in self.rings), default=0)
            if ring:                                    # an equation off the loops goes below them, unless that takes much more room
                below = pack(self.rings + self.trees, ring, gap)
                body = below if math.prod(extent(below)) < 1.3 * math.prod(extent(body)) else body
        for where, blocks in ((c['plots'], self.plots), (c['tables'], self.tables)):
            if not blocks:
                continue
            if where in ('top', 'bottom') or not body:
                row, h = pack(blocks, limit, gap), extent(body)[1]
                body = row + moved(body, 0, extent(row)[1] + 1.5 * GAP_Y * gap) if where != 'bottom' else body + moved(row, 0, h + 1.5 * GAP_Y * gap if body else 0)
            elif where == 'right':
                body = beside(body, blocks, limit, gap, low)
            else:
                row = columns(blocks, 0, 0, 0.6, None, gap)[0]
                body = row + moved(body, extent(row)[0] + 1.6 * GAP_X * gap, 0)
        title = columns(self.title, 0, 0, count=1, gap=0.2)[0]
        return title + moved(body, 0, extent(title)[1] + 0.6 * GAP_Y if title else 0)


SCREEN = 1.7                                            # width over height, unless canvas.ratio says otherwise
WIDTHS = 700, 900, 1100, 1300, 1500, 1750, 2000, 2300, 2700, 3200, 3800


def newspaper(choices, gap, shape=None):
    """
    Sections down each column and on to the next, nearest to shape (width over height) without wasting room. choices has,
    for each section, the layouts it can take. Returns [(layout, x, y)].
    """
    sizes, between, below = [[extent(x) for x in options] for options in choices], 3 * GAP_X * gap, 2.2 * GAP_Y * gap
    best = None
    for limit in sorted({w for options in sizes for w, _ in options}):
        picks = [min(range(len(options)), key=lambda k: (max(options[k][0], limit), options[k][1], options[k][0])) for options in sizes]
        tall = [sizes[i][k][1] + below for i, k in enumerate(picks)]
        for count in range(1, len(choices) + 1):
            low, high = max(tall), sum(tall)
            for _ in range(30):                         # the lowest height at which count columns hold everything in order
                goal, used, y = (low + high) / 2, 1, 0
                for t in tall:
                    used, y = (used + 1, t) if y + t > goal else (used, y + t)
                low, high = (low, goal) if used <= count else (goal, high)
            groups, y = [[]], 0
            for i, t in enumerate(tall):
                if y + t > high + 1e-6:
                    groups.append([])
                    y = 0
                groups[-1].append(i)
                y += t
            wide, lowest = [max(sizes[i][picks[i]][0] for i in g) for g in groups], {}
            for g, across in zip(groups, wide):         # each as low as the widest in its column allows
                lowest.update({i: min((k for k, x in enumerate(sizes[i]) if x[0] <= across), key=lambda k: (sizes[i][k][1], sizes[i][k][0])) for i in g})
            for chosen in (lowest, dict(enumerate(picks))) if shape else (lowest,):
                deep = [sizes[i][chosen[i]][1] + below for i in range(len(choices))]
                w, h = sum(wide) + between * (len(wide) - 1), max(sum(deep[i] for i in g) for g in groups) - below
                cost = (3 if shape else 1) * abs(math.log(w / h / (shape or SCREEN))) + 0.6 * math.log(w * h)
                if best is None or cost < best[0] - 1e-9:
                    best = cost, groups, wide, chosen, deep
    _, groups, wide, picks, deep = best
    out = {}
    for k, g in enumerate(groups):
        for j, i in enumerate(g):
            out[i] = choices[i][picks[i]], sum(wide[:k]) + between * k, sum(deep[n] for n in g[:j])
    return [out[i] for i in range(len(choices))]


# ── Feedback loops ──────────────────────────────────────────────────────────
# A loop runs left to right along the top and back along the bottom. Icons on the way back are turned
# round, and Minsky keeps their text upright. Port positions here were measured in Minsky 3.34.2.

FACE = 110, 80                                          # the least room for the plot on a box
LANE, BRANCH, REACH, LINK, CORNER = 46, 36, 52, 34, 62    # distance and row height of side inputs, their run-up, gap between icons, end curves
SWAPS = ('Operation:add', 'Operation:multiply', 'Operation:min', 'Operation:max')      # x op y is y op x
LOOP_TIP = 'Feedback loop'
UP, DOWN = '\u25b2', '\u25bc'
TURNS = (.66, .8, .95, 1.1, 1.3, .55)                        # how wide a wire may turn, and where one that does not turn may bend
SWEEPS = ((.5, .5), (.7, .3), (.3, .7), (.8, .18), (.18, .8), (.9, .1), (.1, .9), (.35, .35))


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
        self.half, self.size = 0, switch_size(len(node.inputs) - 1)
        if k in ('var', 'def', 'IntOp'):
            self.half = shown_width(d.label(node.data['name'])) / 2
        elif k == 'VarConstant':
            v = abs(float(node.data['init']))
            self.half = 16 if not v or 0.1 <= v < 1000 else 18 if 1000 <= v < 1e4 else 20 if 0.01 <= v < 0.1 else 24 if 0.001 <= v < 0.01 else 33
        elif k == 'DataOp':
            self.half = 5 * len(node.data['name']) + 14
        if k == 'Group':
            self.w, self.h, self.left, self.takes, self.gives = d.shape(node.data['box'])
            self.half = self.w / 2
        self.back, self.front = (10, 24 + 2 * self.half) if k == 'IntOp' else (self.size / 2 + 10,) * 2 if k == 'SwitchIcon' else (self.half,) * 2 if self.half else (10, 14)
        self.tall = self.size / 2 + 8 if k == 'SwitchIcon' else self.h / 2 + 18 if k == 'Group' else 14

    def out(self):
        """((x, y), direction) of the wire that leaves."""
        k = self.node.kind
        return (self.x + self.way * (22 + 2 * self.half if k == 'IntOp' else self.size / 2 if k == 'SwitchIcon' else self.half or 12), self.y), (self.way, 0)

    def into(self, port):
        k = self.node.kind
        if k == 'Group':
            half, y = self.takes[port - 1]
            return (self.x + self.way * (self.left / 2 - self.half - half + 2), self.y + self.way * y), (self.way, 0)
        if k == 'SwitchIcon':
            half, step = self.size / 2, self.size / (len(self.node.inputs) - 1)
            return ((self.x, self.y - half - 8), (0, 1)) if port == 1 else ((self.x - (half + 8) * self.way, self.y - half + step * (port - 1.5)), (self.way, 0))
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
            e, ports = d.integrator(self.node.data['name'], x, y, vp[0])
            put(e, 'intVar', var.findtext('id'))
        elif self.node.kind == 'Group':
            return d.box(self.node.data['box'], x, y, self.way)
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
            self.icon = icon
        self.boxed = bool(node) and node.kind == 'Group'
        self.reach = REACH + self.back * self.boxed         # how far back from its middle its side inputs end
        self.plans = {way: self.plan(way) for way in (1, -1)}

    def words(self, way):
        return f'- - -  {self.text}  - - - >' if way > 0 else f'< - - -  {self.text}  - - -'

    def plan(self, way):
        """(port the loop enters by, side icons as (node, parent, port, distance back, height), reach back and depth above and below)."""
        port, side = self.port, self.side
        if self.node and self.node.kind in SWAPS and len(side) == 1 and len(self.node.inputs) == 2:
            port, side = (2, [(1, side[0][1])]) if way > 0 else (1, [(2, side[0][1])])       # keeps the middle of the loop clear
        icons, reach, depth = [], {True: 0, False: 0}, dict.fromkeys((True, False), self.icon.tall + 8 if self.boxed else 0)
        level_of = (lambda p: way * self.icon.takes[p - 1][1]) if self.boxed else lambda p: p
        for above in (True, False):
            here = [(p, c) for p, c in side if above == (level_of(p) < level_of(port) if self.boxed or self.node.kind == 'SwitchIcon' else p == 1)]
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
            for p, c in sorted(here, key=lambda x: level_of(x[0])):
                place(c, None, p, 0)
            last = max(s[4] for s in spots)
            icons += [(node, parent, p, self.reach + sum(widths[:level]) + 30 * level, -LANE - BRANCH * (last - row) if above else LANE + BRANCH * row)
                      for node, parent, p, level, row in spots]
            reach[above], depth[above] = self.reach + sum(widths) + 30 * (len(widths) - 1), max(depth[above], LANE + BRANCH * last + 16)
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


def step(m, before, n, elsewhere):
    """What a dashed arrow into n says: how the one before changes a stock in its table, or the loop that works n out."""
    if n not in m.stocks:
        return elsewhere[n]
    return {1: 'adds to', -1: 'takes from', 0: 'changes'}[m.effect(before, n)] + f" {m.info[n]['label']}"


def stops(d, loop, new, elsewhere):
    """
    The icons along a loop. An equation in new is entered where it uses the one before it. The others are worked
    out in a table or on another loop, so a dashed link says what happens there and the last of them follows it.
    """
    loop = d.m.thin(loop, new)
    first = next((i for i, n in enumerate(loop) if n in new and loop[i - 1] not in new), 0)
    loop, out = loop[first:] + loop[:first], []
    for i, n in enumerate(loop):
        before, after = loop[i - 1], loop[(i + 1) % len(loop)]
        if n not in new:
            if before in new or elsewhere[before] != elsewhere[n]:
                out.append(Stop(d, text=step(d.m, before, n, elsewhere)))
            if after in new or elsewhere[after] != elsewhere[n]:
                out.append(Stop(d, Node('var', 0, name=n)))
            continue
        level = [[d.defined(n, {before} & new)]]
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
                if stop.boxed:
                    ends[k] = s + stop.front
                elif reach[k]:
                    ends[k] = s - REACH
                if reach[k]:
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


def called(m, n):
    """A variable in a sentence: its short description, or its symbol as it is written."""
    tip, about = m.info[n]['tip'], m.info[n].get('about', '')
    tip = tip or (about.rstrip('.') if 0 < len(about.split()) <= 4 else '')
    return (tip[:1].lower() + tip[1:] if tip[1:2].islower() else tip) or m.info[n]['label']


def story(d, k, loop, path=None, first=1):
    """The words inside a loop: its name, what kind it is, and what happens round it, or along the path that is its own."""
    m, title = d.m, d.m.of_loop(loop, 'title')
    way = m.moves(loop + loop[:1])
    head = f'Loop {k}' + (f': {title}' if title else '')
    if way[-1]:
        kind = 'Reinforcing: a change feeds on itself' if way[-1] > 0 else 'Balancing: a change is pushed back'
    else:
        i = way.index(0)
        kind = f'Off at the start: {called(m, loop[i % len(loop)])} does not respond to {called(m, loop[i - 1])} yet'
    says = m.of_loop(loop, 'says')
    if not says and way[-1] and path:
        says = ', '.join(f"{called(m, n)} {'up' if w > 0 else 'down'}" for n, w in zip(path, m.moves(path, first)))
        says = says[:1].upper() + says[1:]
    elif not says and way[-1]:
        says = ', '.join(f"{called(m, n)} {'up' if w > 0 else 'down'}" for n, w in zip(loop + loop[:1], way))
        says = says[:1].upper() + says[1:] + ' again' * (way[-1] > 0)
    tip = hover_text(f'{LOOP_TIP}: ' + ' → '.join(called(m, n) for n in loop + loop[:1]))
    lines = [d.note(wrapped(head, 46), tip, 1.3), d.note(wrapped(kind, 56), tip)] + ([d.note(wrapped(says, 56), tip)] if says else [])
    lines += [d.note(wrapped(m.roles[frozenset(loop)], 56), tip)] if frozenset(loop) in m.roles else []
    return stack(lines, 3)


def together(m, f):
    """How the loops of a figure act on each other."""
    (one, two), (a, b) = [x for x, _ in f['loops']], list(f['numbers'])[:2]
    p, q = [m.moves(x + x[:1])[-1] for x in (one, two)]
    middle = f['lanes']['middle']
    out = f'Loops {a} and {b} meet at {called(m, middle[0])}' + (f' and part after {called(m, middle[-1])}. ' if len(middle) > 1 else '. ')
    out += ('Both feed a change, so each speeds up the other.' if p == q == 1 else 'Both push a change back.' if p == q == -1 else
            f'Loop {a if p > 0 else b} feeds a change and loop {b if p > 0 else a} pushes it back, so the stronger one decides where it goes.' if p and q else '')
    if f['side']:
        s = f['side']
        whole = f['lanes'][s['lane']]
        direct = m.moves(whole[whole.index(s['start']):whole.index(s['end']) + 1])[-1]
        inner = m.moves([s['start'], *s['names'], s['end']])[-1]
        out += (f" Loop {f['numbers'][2]} is a second path from {called(m, s['start'])} to {called(m, s['end'])}" +
                (', and it adds to the first.' if direct * inner > 0 else ', and it works against the first.' if direct * inner < 0 else ', and it has no effect at the start.'))
    return out


def overview(d):
    """All the loops at a glance, for the start of the canvas."""
    m = d.m
    lines = []
    for k, (loop, _) in enumerate(m.loops, 1):
        kind = {1: 'reinforcing', -1: 'balancing', 0: 'off at the start'}[m.moves(loop + loop[:1])[-1]]
        named = ' and '.join(called(m, n) for n in loop[:2])
        named = named[:1].upper() + named[1:] if named.split(' and ')[0] != m.info[loop[0]]['label'] else named
        lines.append(wrapped(f"{k}  {m.of_loop(loop, 'title') or named} ({kind})", 42 if m.dashboard else 200))
    key = 'The arrows on a loop show which way each variable moves when the one marked start rises.'
    if m.chosen and m.undrawn:
        key += f" {m.undrawn} other loop{'s run' if m.undrawn > 1 else ' runs'} through this model and {'are' if m.undrawn > 1 else 'is'} not drawn."
    return stack([d.note('What drives this model', LOOP_TIP, 1.3), d.note('\n'.join(lines), LOOP_TIP), d.note(wrapped(key, 42 if m.dashboard else 66), LOOP_TIP)], 8)


def tap(node, name):
    """Turn the first use of a name in a formula into a place where a wire comes in."""
    for _, c in node.inputs:
        if c.kind == 'var' and c.data['name'] == name:
            c.kind = 'tap'
            return True
        if tap(c, name):
            return True
    return False


def lane_stops(d, names, before, after, new, elsewhere, taps):
    """The icons along a lane as stops makes them, each with the name it belongs to."""
    out = []
    for i, n in enumerate(names):
        prev, following = names[i - 1] if i else before, names[i + 1] if i + 1 < len(names) else after
        if n not in new:
            if prev in new or elsewhere[prev] != elsewhere[n]:
                out.append((n, Stop(d, text=step(d.m, prev, n, elsewhere))))
            if following in new or elsewhere[following] != elsewhere[n]:
                out.append((n, Stop(d, Node('var', 0, name=n))))
            continue
        root = d.defined(n, {prev, *taps.get(n, ())})
        level = [[root]]
        while not (level[0][-1].kind == 'var' and level[0][-1].data['name'] == prev):
            path = level.pop(0)
            level += [path + [c] for _, c in path[-1].inputs]
        path = level[0]
        path[-1].kind = 'used'
        for name in taps.get(n, ()):
            if not tap(root, name):
                raise MkyError(f'{n} has no place for a wire from {name}')
        for node, source in list(zip(path, path[1:]))[::-1]:
            k = next(i for i, (_, c) in enumerate(node.inputs) if c is source)
            out.append((n, Stop(d, node, node.inputs[k][0], node.inputs[:k] + node.inputs[k + 1:])))
    return out


def spread(part, way, stretch=None):
    """Places along a lane, how long it is, how far side inputs hang over its start, and its depth above and below."""
    ends, at, lead, deep = {None: -LINK, True: -1e9, False: -1e9}, [], 0, {True: 0, False: 0}
    for k, (_, stop) in enumerate(part):
        _, _, reach, depth = stop.plans[way]
        s = max([ends[None] + LINK + stop.back] + [ends[j] + 22 + reach[j] for j in reach if reach[j]])
        if stretch and k == stretch[1]:
            s = max(s, at[stretch[0]] + stretch[2])
        for j in reach:
            if stop.boxed:
                ends[j] = s + stop.front
            elif reach[j]:
                ends[j] = s - REACH
            if reach[j]:
                lead = max(lead, reach[j] - s)
            deep[j] = max(deep[j], depth[j])
        ends[None] = s + stop.front
        at.append(s)
    return at, ends[None], lead, deep


def figure(d, f, elsewhere):
    m, lanes, side = d.m, f['lanes'], f['side']
    new = {n for _, x in f['loops'] for n in x}
    mid, top, low = lanes['middle'], lanes['top'], lanes['bottom']
    way = dict(zip(mid, m.moves(mid)))
    for lane in (top, low):
        way.update(zip(lane, m.moves([mid[-1], *lane], way[mid[-1]])[1:]))
    start = m.outside(mid[0]) if mid[0] in new else mid[0]
    way = {n: w * (way[start] or 1) for n, w in way.items()}
    mid, top, low = (m.thin(x, new) for x in (mid, top, low))
    lanes = {'middle': mid, 'top': top, 'bottom': low}
    if side:
        way.update(zip(side['names'], m.moves([side['start'], *side['names']], way[side['start']])[1:]))
        side = {**side, 'names': m.thin(side['names'], {*side['names']}), 'end': m.outside(side['end']) if side['end'] in new else side['end']}
    f = {**f, 'lanes': lanes, 'side': side}
    taps = {mid[0]: [low[-1]]}
    if side:
        taps.setdefault(side['end'], []).append(side['names'][-1])
    parts = {'middle': lane_stops(d, mid, top[-1], top[0], new, elsewhere, taps),
             'top': lane_stops(d, top, mid[-1], mid[0], new, elsewhere, taps),
             'bottom': lane_stops(d, low, mid[-1], mid[0], new, elsewhere, taps)}
    ways = {'middle': -1, 'top': 1, 'bottom': 1, 'side': 1}
    for _, stop in parts['bottom']:                     # single inputs hang below, outside the loop
        stop.plans[1] = stop.plan(1 if stop.boxed else -1)     # but a box has its names where Minsky puts them
    members = [x for x, _ in f['loops']] + ([side['loop']] if side else [])
    paths = [None, None] + ([[side['start'], *side['names'], side['end']]] if side else [])
    turned = [x[x.index(mid[0]):] + x[:x.index(mid[0])] for x in members]
    stories = [story(d, k, x, p, way[p[0]] if p else 1) for k, x, p in zip(f['numbers'], turned, paths)]
    stretch, above = {}, False
    if side:
        ways['side'] = turn = ways[side['lane']]
        parts['side'] = lane_stops(d, side['names'], side['start'], None, {*side['names']}, elsewhere, {})
        host = parts[side['lane']]
        i = max(k for k, (n, _) in enumerate(host) if n == side['start'])
        j, v = next((k, v) for k, (n, s) in enumerate(host) if n == side['end'] for node, _, _, _, v in s.plans[turn][1] if node.kind == 'tap' and node.data['name'] == side['names'][-1])
        above = v < 0
        for _, stop in parts['side']:
            stop.plans[turn] = stop.plan(turn if stop.boxed else 1 if above else -1)
        _, used, lead, _ = spread(parts['side'], turn)
        ends = sum(x.back + 60 for x in (host[i][1], host[j][1], parts['side'][-1][1]) if x.boxed)       # a box is wide, and wires turn beside it
        stretch[side['lane']] = i, j, max(used + lead + 190, stories[2].width + 160) + ends
    laid = {k: spread(p, ways[k], stretch.get(k)) for k, p in parts.items()}
    deep = {k: x[3] for k, x in laid.items()}
    extra = {True: 0, False: 0}
    if side:
        extra[above] = deep['side'][True] + deep['side'][False] + 44
    room = lambda lane, under: deep[lane][not under] + (extra[not under] if side and side['lane'] == lane else 0)
    best = None
    sizes = sorted(((t, g) for t in range(0, 401, 40) for g in range(0, 801, 80)), key=lambda x: (x[0] + .6 * x[1], x))
    for apart, tall, grow in ((a, *x) for a in ((0, 60, 120, 180) if side else (0,)) for x in sizes):
        if apart and not best[0][1]:                        # more room beside the inner lane only if its words do not fit without
            break
        width = max(260, *(laid[k][1] + laid[k][2] for k in ('top', 'middle', 'bottom'))) + grow
        ys = {'top': 0.0}
        inner = stories[2].height + 34 + apart if side else 0       # between the inner lane and the one it leaves
        more = lambda *at: max(0, inner - 34) if side and (side['lane'], above) in at else 0
        ys['middle'] = max(2 * CORNER, room('top', True) + room('middle', False) + 44) + tall + more(('top', False), ('middle', True))
        ys['bottom'] = ys['middle'] + max(2 * CORNER, room('middle', True) + room('bottom', False) + 44) + tall + more(('middle', False), ('bottom', True))
        placed, where = [], {}
        for k in ('top', 'middle', 'bottom'):
            at, used, lead, _ = laid[k]
            spare = (width - lead - used) / (len(at) + 1)
            for i, (s, (n, stop)) in enumerate(zip(at, parts[k])):
                s += lead + spare * (i + 1)
                where[k, i] = s
                placed.append((k, n, stop, s if ways[k] > 0 else width - s, ys[k], ways[k]))
        if side:
            k = side['lane']
            i, j, _ = stretch[k]
            at, used, lead, _ = laid['side']
            a, b = where[k, i] + parts[k][i][1].front + 40, where[k, j] - parts[k][j][1].back - REACH - 20
            spare = max(0, b - a - lead - used) / (len(at) + 1)
            y = ys[k] + (-(deep[k][True] + deep['side'][False] + inner) if above else deep[k][False] + deep['side'][True] + inner)
            for q, (s, (n, stop)) in enumerate(zip(at, parts['side'])):
                s += a + lead + spare * (q + 1)
                placed.append(('side', n, stop, s if ways[k] > 0 else width - s, y, ways[k]))
        icons, wires, texts, main = wired(d, f, placed)
        paths, bad = route(icons, wires, texts)
        centres = [(width / 2, (ys['top'] + ys['middle']) / 2), (width / 2, (ys['middle'] + ys['bottom']) / 2)]
        if side:
            xs = [p[3] for p in placed if p[0] == 'side']
            centres.append(((min(xs) + max(xs)) / 2, ys[side['lane']] + (-1 if above else 1) * (deep[side['lane']][above] + inner / 2), True))
        said = told(d, stories, centres, icons, texts, paths)
        if best is None or (bad, said[1]) < best[0]:
            best = (bad, said[1]), [(n, stop, x, y0, t) for _, n, stop, x, y0, t in placed], icons, wires, paths, texts, said[0]
        if not bad and not said[1]:
            break
    if best[0][1]:
        raise MkyError(f"loops {', '.join(map(str, f['numbers']))}: no room for what they say; shorten it")
    return finish(d, best[1:], way, mid[0])


def curves(start, end):
    """The ways a wire could run, as control points: the usual one first, then wider turns or earlier and later bends."""
    ((x0, y0), (c0, s0)), ((x1, y1), (c1, s1)) = start, end
    far, across = math.dist((x0, y0), (x1, y1)), abs((x1 - x0) * s0 - (y1 - y0) * c0)
    if (c0, s0) == (c1, s1):
        ks = [(a * far, b * far) for a, b in SWEEPS]
    elif c0 == -c1:
        ahead = (x1 - x0) * c0
        ks = [(k * across + max(0, ahead), k * across + max(0, -ahead)) for k in TURNS]
    else:
        ks = [(.55 * abs(x1 - x0), .55 * abs(y1 - y0))]
    return [((x0, y0), (x0 + a * c0, y0 + a * s0), (x1 - b * c1, y1 - b * s1), (x1, y1)) for a, b in ks]


def along(curve, ts):
    return [tuple((1 - t) ** 3 * a + 3 * t * (1 - t) ** 2 * b + 3 * t * t * (1 - t) * c + t ** 3 * e for a, b, c, e in zip(*curve)) for t in ts]


def route(icons, wires, texts):
    """The first curve of each wire that touches nothing, or the one that touches least; and how much is touched in all."""
    boxes = [(i, i.box()) for i in icons] + [(None, b) for b in texts]
    bad = sum(touch(p, q, 6) for k, (_, p) in enumerate(boxes) for _, q in boxes[k + 1:])
    out = []
    for a, b, port in wires:
        best = None
        for curve in curves(a.out(), b.into(port)):
            line = along(curve, [t / 80 for t in range(81)])
            us, vs = zip(*line)
            all_of = min(us), min(vs), max(us), max(vs)
            hits = sum(i is not a and i is not b and touch(p, all_of, 4) and any(touch(p, (x, y, x, y), 4) for x, y in line) for i, p in boxes)
            if best is None or hits < best[0]:
                best = hits, curve
            if not hits:
                break
        bad += best[0]
        out.append(best[1])
    return out, bad


def wired(d, f, placed):
    """Every icon, wire and dashed link of a figure."""
    icons, wires, texts, main, taps = [], [], [], {}, {}
    for lane, n, stop, x, y, way in placed:
        if stop.text:
            texts.append((x - stop.back, y - 10, x + stop.back, y + 10))
            main.setdefault(lane, []).append((n, None, None))
            continue
        here, made = Icon(d, stop.node, way, x, y), {}
        for node, parent, port, back, v in stop.plans[way][1]:
            into = made[id(parent)] if parent else here
            if node.kind == 'tap':
                taps[lane, n, node.data['name']] = into, port
                continue
            icon = made[id(node)] = Icon(d, node, way, 0, y + v)
            icon.x = x - way * (back + icon.front)
            wires.append((icon, into, port))
        icons += [here, *made.values()]
        main.setdefault(lane, []).append((n, here, stop.plans[way][0]))
    for row in main.values():
        wires += [(a, b, port) for (_, a, _), (_, b, port) in zip(row, row[1:]) if a and b]
    last = main['middle'][-1][1]
    for lane in ('top', 'bottom'):
        wires.append((last, main[lane][0][1], main[lane][0][2]))
    wires.append((main['top'][-1][1], main['middle'][0][1], main['middle'][0][2]))
    first, low = f['lanes']['middle'][0], f['lanes']['bottom'][-1]
    wires.append((main['bottom'][-1][1], *taps['middle', first, low]))
    if f['side']:
        s = f['side']
        start = [i for n, i, _ in main[s['lane']] if n == s['start']][-1]
        wires.append((start, main['side'][0][1], main['side'][0][2]))
        wires.append((main['side'][-1][1], *taps[s['lane'], s['end'], s['names'][-1]]))
    return icons, wires, texts, main


def told(d, stories, centres, icons, texts, paths):
    """[(story, box)] with each story as near the middle of its loop as it fits, the smallest space first; and how many do not fit."""
    boxes = [i.box() for i in icons] + texts
    lines = []
    for c in paths:
        line = along(c, [t / 60 for t in range(61)])
        us, vs = zip(*line)
        lines.append(((min(us), min(vs), max(us), max(vs)), line))
    out, missing = [], 0
    for note, (cx, cy, *half) in [*zip(stories, centres)][::-1]:
        w, h = note.width / 2, note.height / 2
        spots = sorted(((x, y) for x in range(-700, 701, 20) for y in range(-100, 101, 10)), key=lambda p: (math.hypot(p[0], 3 * p[1]), p))
        if half:                                        # beside its own lane, not further off
            spots = [p for p in spots if abs(p[1]) <= 60 and abs(p[0]) <= 200]
        for dx, dy in spots:
            own = cx + dx - w, cy + dy - h, cx + dx + w, cy + dy + h
            if not any(touch(own, b, 12) for b in boxes) and not any(touch(own, b, 10) and any(touch(own, (x, y, x, y), 10) for x, y in line) for b, line in lines):
                boxes.append(own)
                out.append((note, own))
                break
        else:
            missing += 1
    return out, missing


def finish(d, figure, way, first):
    """The figure as a block for the layout, with a mark by each variable for the way it moves."""
    placed, icons, wires, paths, texts, stories = figure
    boxes = [i.box() for i in icons] + texts + [b for _, b in stories]
    points = [p for c in paths for p in along(c, [t / 60 for t in range(61)])] or [b[:2] for b in boxes]        # a map of a loop has no wires
    marks = []
    for n, stop, x, y, turn in placed:
        if stop.text or stop.node.kind not in ('var', 'def', 'IntOp', 'Group') or stop.node.data['name'] != n or not way.get(n):
            continue
        icon = Icon(d, stop.node, turn)
        half, over = icon.half, 0
        x += turn * (20 + half) if stop.node.kind == 'IntOp' else 0
        if stop.boxed:                                  # over or under the name it gives
            x, half, over = x + turn * (half - icon.gives), icon.gives, icon.tall - 12
        note = d.note((UP if way[n] > 0 else DOWN) + (' start' if n == first else ''), LOOP_TIP + ': which way this moves when the start rises')
        w = note.width / 2
        spots = [(x + dx, y + dy) for dy in (-23 - over, 23 + over) for dx in (0, half / 2, -half / 2)] + [(x + dx, y + dy) for dy in (-30 - over, 30 + over) for dx in (half, -half)]
        cost = lambda p: (sum(touch((p[0] - w, p[1] - 7, p[0] + w, p[1] + 7), b, 1) for b in boxes) + any(touch((p[0] - w, p[1] - 7, p[0] + w, p[1] + 7), (*q, *q), 2) for q in points), spots.index(p))
        u, v = min(spots, key=cost)
        marks.append((note, (u - w, v - 10, u + w, v + 10)))
        boxes.append((u - w, v - 7, u + w, v + 7))
    left, top = min(min(b[0] for b in boxes), min(x for x, _ in points)), min(min(b[1] for b in boxes), min(y for _, y in points))
    right, bottom = max(max(b[2] for b in boxes), max(x for x, _ in points)), max(max(b[3] for b in boxes), max(y for _, y in points))

    def draw(x0, y0):
        dx, dy = x0 - left, y0 - top
        ports = {id(i): i.draw(d, dx, dy) for i in icons}
        for _, stop, x, y, turn in placed:
            if stop.text:
                e, _ = d.item('Item', x + dx, y + dy, 0, 2 * stop.back, 20)
                put(e, 'detailedText', stop.words(turn))
                put(e, 'tooltip', LOOP_TIP + ': how the change is passed on')
        for (a, b, port), c in zip(wires, paths):
            d.wire(ports[id(a)][0], ports[id(b)][port])
            if abs(c[0][1] - c[3][1]) >= 2 or c[1][1] != c[2][1]:       # a level wire needs no handles
                n = 3 if math.dist(c[0], c[3]) < 200 else 7
                fill(d.wires[-1], 'coords', 'float', [round(v, 2) for x, y in along(c, [t / (n + 1) for t in range(n + 2)]) for v in (x + dx, y + dy)])
        for note, own in stories + marks:
            note.draw(own[0] + dx, own[1] + dy)
    return Block(right - left, bottom - top, draw)


def single(d, k, loop, new, elsewhere, within=math.inf):
    """One loop on its own: the racetrack of py, made tall enough for its story, which stays within so far of the middle."""
    m = d.m
    if loop[0] in new and m.outside(loop[0]) != loop[0]:       # it starts with what its box gives, where the mark can be seen
        k = loop.index(m.outside(loop[0]))
        loop = loop[k:] + loop[:k]
    track = stops(d, loop, new, elsewhere)
    names = []                                          # which variable each stop belongs to
    for stop in track:
        n = stop.node.data.get('name') if stop.node and stop.node.kind in ('var', 'def', 'IntOp', 'Group') else None
        names.append(n)
    base, _ = racetrack(d, track)
    best = None
    for tall, wide in sorted(((t, g) for t in range(0, 401, 20) for g in range(0, 801, 80)), key=lambda x: (x[0] + .6 * x[1], x)):
        right = max(x for _, x, _, _ in base) + 1
        placed = [(stop, x * (1 + wide / right), y + (tall if way < 0 else 0), way) for stop, x, y, way in base]
        icons, wires, texts = loop_icons(d, placed)
        paths, bad = route(icons, wires, texts)
        xs, ys = [p[1] for p in placed], [p[2] for p in placed]
        middle = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        said, missing = told(d, [story(d, k, loop)], [middle], icons, texts, paths)
        missing += any(math.dist(middle, ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)) > within or b[1] < min(ys) or b[3] > max(ys) for _, b in said)
        if best is None or (missing, bad) < best[0]:
            best = (missing, bad), [(n, *p) for n, p in zip(names, placed)], icons, wires, paths, texts, said
        if not bad and not missing:
            break
    if best[0][0]:
        raise MkyError(f'loop {k}: no room for what it says; shorten it')
    return finish(d, best[1:], dict(zip(loop, m.moves(loop))), loop[0])


def loop_blocks(d):
    """The loops, joined where they share a stretch, each over the equations worked out on it."""
    m = d.m
    elsewhere = {c: c for c in m.stocks}
    elsewhere.update({n: f'see loop {k}' for k, (_, new) in enumerate(m.loops, 1) for n in new})
    out, taken = {}, {k: f for f in m.figures for k in f['numbers']}
    for k, (loop, new) in enumerate(m.loops, 1):
        f = taken.get(k)
        if f and k != f['numbers'][0]:
            continue
        if f:
            ring = figure(d, f, elsewhere)
            ring = stack([d.note(wrapped(together(m, f), max(60, int(ring.width / 7))), LOOP_TIP), ring], 16)
            names = [n for lane in ('middle', 'top', 'bottom') for n in f['lanes'][lane] if any(n in x for _, x in f['loops'])] + (f['side']['names'] if f['side'] else [])
        else:
            ring, names = single(d, k, loop, new, elsewhere), [n for n in loop if n in new]
        names = m.thin(names, {*names})
        nothing = Block(ring.width, 0, lambda x, y: None)
        below = d.captioned(nothing, [CAPTION + d.label(x) for n in names for x in made(d.defined(n))], 0)
        out.setdefault(m.loop_home(names), []).append(stack([ring, below], 14))
    return out


def canvas(d, links):
    """Everything on the canvas, and the place of what is worth a bookmark, as (title, left, top, width, height)."""
    m = d.m
    on = {n for _, new in m.loops for n in new} | {n for n in m.boxed if m.outside(n) != n}
    d.links = links = {a: m.outside(b) for a, b in links.items() if a not in on and m.outside(b) != a}
    rings = loop_blocks(d)
    gap = SPACING[m.canvas['spacing']]
    byline = ' | '.join(x for x in (m.author, m.about.get('version'), m.about.get('date')) if x)
    head = ([d.note(m.name, hover_text(m.description), 1.6)] if m.name else []) + ([d.note(byline, 'About this model')] if byline else [])
    head += [d.note(n) if '\n' in n or len(n) <= 90 else d.note(wrapped(n, 90), REMARK) for n in m.notes]
    head = columns(head, 0, 0, count=1, gap=0.3)[0]
    words = [stack([d.start_here(), *([overview(d)] if m.loops else [])], 26)] if m.canvas['start_here'] else []
    settings = [d.controls()] if m.canvas['controls'] else []
    front = words + settings
    under = extent(head)[1] + GAP_Y * gap if head else 0
    opening = [head + moved(x, 0, under) for x in ([dashboard(d, words, settings)] if m.dashboard else
                                                   [pack(front, limit, gap) for limit in ((0, math.inf) if len(front) > 1 else (0,))])]
    used = {*m.canvas['controls']} | {n for a in (*m.eqs.values(), *(m.derivs[n] for n in m.derivs if n not in m.stocks)) for n in names_in(a)}
    sections = [Section(d, {**s, 'equations': [n for n in s['equations'] if n not in on]}, links, rings.get(i, ())) for i, s in enumerate(m.sections)]
    shown = {v for p in m.plots for v, *_ in (*p['left'], *p['right'])}
    sections[-1].trees += [d.block(d.tree(('var', n))) for n, p in m.params.items() if n not in used and not ('along' in p and n in shown)]
    sections = [s for s in sections if s.rings or s.trees or s.tables or s.plots]
    if m.canvas['arrange'] == 'wide':
        lows = (False, True) if m.canvas['ratio'] else (False,)
        choices = [opening] * bool(opening[0]) + [[s.layout(w, low) for low in lows for w in WIDTHS] for s in sections]
        spots = newspaper(choices, gap, m.canvas['ratio']) if choices else []
    else:
        spots, x, y = [(opening[-1], 0, 0)] * bool(opening[0]), 0, extent(opening[-1])[1] + 2 * GAP_Y * gap if opening[0] else 0
        for inside in (s.layout(1500) for s in sections):
            spots.append((inside, x, y))
            w, h = extent(inside)
            x, y = (x, y + h + 3 * GAP_Y * gap) if m.canvas['arrange'] == 'down' else (x + w + 4 * GAP_X * gap, y)
    marks = [(DASHBOARD if m.dashboard else 'Start here', *spots[0][1:], *extent(spots[0][0]))] * bool(front or m.dashboard)
    marks += [(s.name, x, y, *extent(inside)) for s, (inside, x, y) in zip(sections, spots[len(spots) - len(sections):]) if s.name]
    placed = [p for inside, x, y in spots for p in moved(inside, x, y)]
    # Plots on the dashboard are written last: Minsky misses a mistake in the units when a plot comes before what it shows
    return sorted(placed, key=lambda p: p[0] in d.on_dashboard), marks


# ── Groups ──────────────────────────────────────────────────────────────────
# A group is a box that Minsky draws folded until the canvas is magnified enough to show what is inside at full size. Places
# inside it are measured from its middle. A name inside belongs to the group, so names are written as :name, which is the model's own.

def outer_names(i):
    """Write the names in an item of a group as those of the whole model."""
    if (i.findtext('type') or '').startswith('Variable:'):
        replace(i, 'name', ':' + i.findtext('name'))
        if i.findtext('init') and not _is_number(i.findtext('init')):
            replace(i, 'init', ':' + i.findtext('init'))
    for e in i.iterfind('verticalMarkers/string'):
        e.text = ':' + e.text
    for r, row in enumerate(i.iterfind('data/vector')):
        for cell in list(row)[1:]:
            sign, k, name = CELL.match(cell.text or '').groups()
            if name:
                cell.text = f'{sign}{k}:{name}'


def group_marks(root):
    """A bookmark for each group, magnified just enough for Minsky to show what is inside."""
    drawn = Picture(root, None)
    # Minsky's own figure for how far a group is shrunk is up to an eighth less than ours, depending on what it has drawn before
    for g in root.iterfind('groups/Group'):
        box = drawn.boxes[g.findtext('id')]
        zoom, e = math.ceil(1.2e4 / box.inner) / 1e4, put(root.find('bookmarks'), 'Bookmark')
        put(e, 'name', f"{len(root.find('bookmarks')) - 1:02d} Inside: {box.title}")
        for k, v in (('x', round(EDGE - (box.x + box.inner * box.content[0]) * zoom, 1)), ('y', round(EDGE - (box.y + box.inner * box.content[1]) * zoom, 1)), ('zoom', zoom)):
            put(e, k, v)


def wires_run_out(root):
    """
    Whether Minsky would stop with 'wiring loop detected'. To check units it walks back from every variable, along wires and from a name to where
    that is worked out, and passes a wire three times at most before it is done with it. Each stock on the way lets it go round once more, so
    loops that share wires and go through several stocks can need a fourth. This is the same walk, now and then stricter than Minsky's.
    """
    kind, owner, into, control, leaves, nodes = {}, {}, {}, {}, set(), [i for i in root.iter('Item') if i.find('ports') is not None]
    ports = {i: [p.text for p in i.iterfind('ports/int')] for i in nodes}
    by_id = {i.findtext('id'): i for i in nodes}
    for i in sorted(nodes, key=lambda i: i.findtext('type') != 'IntOp'):      # a stock owns the port it shares with its integral
        kind[i] = i.findtext('type')
        owner.update(dict.fromkeys(ports[i], i))
        if kind[i] == 'IntOp' and i.findtext('intVar') in by_id:
            control[by_id[i.findtext('intVar')]] = i
    for w in root.iter('Wire'):
        into.setdefault(w.findtext('to'), []).append((w, owner.get(w.findtext('from'))))
        leaves.add(w.findtext('from'))
    variable = {i: (i.findtext('name') or '').lstrip(':') for i in nodes if kind[i].startswith('Variable:')}
    stocks = {i for i in variable if kind[i] in ('Variable:integral', 'Variable:stock')}
    wired = lambda i: into.get(ports[i][1], []) if len(ports[i]) > 1 else []
    home = {}
    for i, n in variable.items():
        if wired(i) or i in control:
            home.setdefault(n, i)
    times, known, passed = collections.Counter(), set(), [0]

    def along(wires):
        for w, source in wires:
            if times[w] > 2:
                yield None                              # Minsky stops here
            times[w] += 1
            yield source
            times[w] -= 1

    def back(i):
        if i in variable:
            if times[i] > passed[0] or variable[i] in known:
                return
            times[i] += 1
            if i in stocks:
                if times[i] == 1 and i in control:
                    passed[0] += 1
                    yield from along(wired(control[i])[:1])
                    passed[0] -= 1
            elif wired(i):
                yield from along(wired(i)[:1])
            elif home.get(variable[i], i) is not i:
                yield home[variable[i]]
            times[i] -= 1
            known.add(variable[i])
        elif kind[i] not in ('GodleyIcon', 'PlotWidget'):
            for p in ports[i][2 if kind[i] == 'SwitchIcon' else 1:]:
                yield from along(into.get(p, []))

    def starts():
        for i in nodes:
            if i in stocks:
                if wired(i) or i in control:
                    yield i
            elif kind[i] == 'PlotWidget':
                for p in ports[i]:
                    yield from along(into.get(p, [])[:1])
            elif ports[i] and ports[i][0] not in leaves and kind[i] != 'GodleyIcon':
                yield i
    way = [starts()]
    while way:
        try:
            i = next(way[-1])
        except StopIteration:
            way.pop()
            continue
        if i is None:
            return True
        way.append(back(i))
    return False


def file_of(spec, files=None, chains=None):
    """(root, said): the XML of a model's file, and what there is to say about its loops. They are drawn each on its own where Minsky would stop at them joined."""
    root, canvas = whole_file(spec, files, chains), spec.get('canvas') or {}
    if not wires_run_out(root):
        return root, None
    if canvas.get('join_loops', True):
        root = whole_file({**spec, 'canvas': {**canvas, 'join_loops': False}}, files, chains)
        if not wires_run_out(root):
            return root, LOOPS_APART
    return root, LOOPS_TOO_MANY


LOOPS_APART = ("canvas.loops: each loop is drawn on its own, because joined they go through so many stocks that Minsky would stop with 'wiring loop detected'. "
               'To see some of them joined, list only the two or three that matter most')
LOOPS_TOO_MANY = "canvas.loops: the loops go through so many stocks that Minsky may stop with 'wiring loop detected'. List fewer of them"


def build(spec, files=None, chains=None):
    """
    Compile a model spec to .mky text. files holds the text of any CSVs the spec names;
    chains names a way of connecting equations to use instead of the spec's own default.
    """
    return write_xml(file_of(spec, files, chains)[0])


def whole_file(spec, files=None, chains=None):
    """Everything in the file of a model, with its loops drawn as the spec says."""
    m = Model(spec, files)
    if m.canvas['loop_strength'] and m.loops:
        by = m.canvas['loop_strength']
        m.roles = {frozenset(x['loop']): x['role'] for x in weigh(spec, files, None if by is True else by)['loops'] if x['role']}
    d = Drawer(m)
    placed, marks = canvas(d, m.connect(chains) if chains is not None else m.beside_loops())
    for block, x, y in placed:
        block.draw(x + 50, y + 50)
    for t in m.tables:
        for n in [c for c, _ in t['cols'] if c not in d.described]:
            d.hidden(n, d.tables[t['title']])

    root = ET.Element('Minsky')
    put(root, 'schemaVersion', 3)
    put(root, 'minskyVersion', '3.4.0')
    put(root, 'author', m.author)
    put(root, 'title', m.name)
    put(root, 'description', about_text(m))
    put(root, 'wires').extend(d.wires)
    put(root, 'items').extend(d.items)
    put(root, 'groups').extend(d.groups)
    put(root, 'lockGroups')
    write_simulation(put(root, 'rungeKutta'), m.sim)
    put(root, 'zoomFactor', 1)
    shelf, held = put(root, 'bookmarks'), {e.text for g in d.groups for e in g.find('items')}
    if m.canvas['bookmarks']:
        bookmark(shelf, WHOLE, around_all([i for i in d.items if i.findtext('id') not in held] + d.groups), 0)
        for title, x, y, w, h in marks:
            # The dashboard keeps full size: Minsky 3.3 shrinks what is on a tab along with the canvas
            bookmark(shelf, re.sub(r'^\d+[.):]? +', '', title), (x + 50, y + 50, x + 50 + w, y + 50 + h), 1 if m.dashboard and title == DASHBOARD else READABLE)
    for tag in ('dimensions', 'conversions'):
        put(root, tag)
    if d.groups:
        d.items.sort(key=lambda i: i.findtext('id') in held)            # a tab shows the copy outside the groups
        if m.canvas['bookmarks']:
            group_marks(root)
    write_tabs(root, [(x['title'], tab_page(d, x, by_name(d.items))) for x in m.canvas['tabs']])
    if m.canvas['views']:
        show_views(root, m)
    check_bookmarks(root)
    put_in_words(root)
    return root


# ── Bookmarks and tabs ──────────────────────────────────────────────────────
# A bookmark is a place on the canvas and a zoom. Minsky lists them by name, so names start with a number. A bookmark cannot
# know the size of the window, so these suit one of WINDOW. A tab is a page of its own that shows items of the canvas again. It is
# laid out in the shape of a screen, at least LANDSCAPE times as wide as tall, and opens zoomed out far enough to show all of it.

WINDOW, EDGE, READABLE, LANDSCAPE, WHOLE = (1400, 850), 30, 0.6, 1.4, 'Whole model'


def bookmark(shelf, title, box, least=READABLE):
    """Add a view of box (left, top, right, bottom), or move the one with this title. It fits the window, but is never zoomed below least."""
    left, top, right, bottom = box[0] - EDGE, box[1] - EDGE, box[2] + EDGE, box[3] + EDGE
    zoom = max(math.floor(1e4 * min(1, WINDOW[0] / (right - left), WINDOW[1] / (bottom - top))) / 1e4, least)
    names = [e.findtext('name') or '' for e in shelf]
    e = next((e for e, n in zip(shelf, names) if untitled(n) == title), None)
    if e is None:
        e = put(shelf, 'Bookmark')
        put(e, 'name', f"{max((int(n[:2]) for n in names if re.match(r'\d\d ', n)), default=-1) + 1:02d} {title}")
    for k, v in (('x', round(-left * zoom, 1)), ('y', round(-top * zoom, 1)), ('zoom', zoom)):
        replace(e, k, v)


def untitled(name):
    """A bookmark's name without its number."""
    return re.sub(r'^\d\d+ ', '', name)


def box_of(i):
    """The room an item takes, with the legend of a plot."""
    x, y, w, h = (float(i.findtext(k) or 0) for k in ('x', 'y', 'width', 'height'))
    w, h = w or text_width(i.findtext('name') or ''), h or ROW
    left, top, right, bottom = x - w / 2, y - h / 2, x + w / 2, y + h / 2
    if i.findtext('type') == 'PlotWidget' and i.findtext('legend') == 'boundingBox':
        u, v = (float(i.findtext(f'legendGeometry/{k}') or 0) for k in ('legendLeft', 'legendTop'))
        right, top = right + .8 * h * (u >= 1), top - max(0, v - 1) * h
    return left, top, right, bottom


def around_all(items):
    a, b, c, d = zip(*map(box_of, items)) if len(items) else ((0,), (0,), (1,), (1,))
    return min(a), min(b), max(c), max(d)


def show_views(root, m, called={}):
    """The bookmarks under canvas.views, each around what it is to show and the captions of that."""
    r = Reader(write_xml(root))
    r.spec()
    named = by_name(r.items, called)
    whose = {as_shown(label): n for (group, label), n in sorted(r.ids.items(), key=lambda x: x[0][0] is None)}      # the model's own before a group's
    notes = {i.findtext('tooltip'): i for i in r.items if i.findtext('type') == 'Item'}
    ends = {id(i) for i in r.defining.values()}

    def tree(i):
        """An equation's icons, back to the names it uses."""
        found, todo = {id(i): i}, [i]
        while todo:
            for p in r.ports(todo.pop())[1:]:
                for w in r.into.get(p, ()):
                    source = r.owner[w.findtext('from')][0]
                    if id(source) not in found:
                        found[id(source)] = source
                        todo += [source] * (id(source) not in ends)
        return [*found.values()]
    for view in m.canvas['views']:
        items = []
        for kind, n in view['show']:
            if kind == 'equation':
                label = m.info[n]['label']
                holder = r.defining[whose[as_shown(label)]]
                box = next((g for g in root.iterfind('groups/Group') if holder.findtext('id') in [e.text for e in g.iterfind('items/int')]), None)
                items += [box] if box is not None else tree(holder) + ([r.by_id[holder.findtext('intVar')]] if holder.findtext('type') == 'IntOp' else [])
                caption = CAPTION + label
            else:
                items += named[kind, as_shown(n)]
                caption = {'plot': OF_PLOT, 'table': OF_TABLE}[kind] + n
            items += [notes[caption]] if caption in notes else []
        bookmark(root.find('bookmarks'), view['title'], around_all(items), 0)


def check_bookmarks(root):
    """When a file is opened, Minsky deletes each bookmark that has the same name as the hover text of an item."""
    tips = {i.findtext('tooltip') for i in root.iterfind('items/Item')} | {in_words(i.findtext('tooltip')) for i in notes_of(root)}
    for e in root.iterfind('bookmarks/Bookmark'):
        if e.findtext('name') in tips:
            raise MkyError(f"bookmark {e.findtext('name')!r} is also the hover text of something in the model, so Minsky would delete it. Rename one of them")


def by_name(items, called={}):
    """Everything a tab or a view can point at: {(kind, name shown): [items]}. called has the names Reader.shown gives."""
    out, kinds = {}, {'PlotWidget': 'plot', 'GodleyIcon': 'table', 'Variable:parameter': 'setting'}
    for i in items:
        if i.findtext('type') in kinds:
            out.setdefault((kinds[i.findtext('type')], as_shown(called.get(i.findtext('id'), i.findtext('name') or ''))), []).append(i)
    return out


def tab_page(d, tab, found):
    """
    Lay a tab out: what it is about, its settings and texts on the left, its plots in a grid beside them, and its tables under those.
    Returns [{key, item, x, y, w, h, legend, zoom}]; notes exist only on the tab, and their key is ('note', hover text, count).
    """
    m, page, seen = d.m, [], {}

    def note(tip, text, width=54, scale=1):
        return d.note(wrapped(text, width), ON_TAB + tip, scale)

    def show(kind, name, w, h, zoom=(1, 1), legend=0):
        """An item of the canvas, drawn again."""
        name = as_shown(name)
        same = found[kind, name]
        item = same[min(seen.get((kind, name), 0), len(same) - 1)]
        seen[kind, name] = seen.get((kind, name), 0) + 1
        w, h = w * zoom[0], h * zoom[1]
        return Block(w, h, lambda x, y: page.append({'key': (kind, name), 'item': item, 'x': x + w / 2, 'y': y + h / 2, 'w': w, 'h': h, 'legend': legend, 'zoom': zoom}))

    says = captions(m)
    wide = max([text_width(m.info[n]['label']) for n in tab['controls']], default=0)

    def setting(n):
        label = m.info[n]['label']
        box, text = show('setting', label, text_width(label), 28), note(f'setting {label}', says[SETTING + label], 42)
        h = max(ROW, text.height)

        def draw(x, y):
            box.draw(x + (wide - box.width) / 2, y + (h - 28) / 2)
            text.draw(x + wide + 12, y + (h - text.height) / 2)
        return Block(wide + 12 + text.width, h, draw)
    head = [note('title', m.name if tab['usual'] and m.name else tab['title'], 90, 1.6)]
    if tab['controls'] and tab['plots']:
        head.append(note('how to use it', 'Drag the dot on a setting, then press Reset and Play in the toolbar. The plots fill in as the model runs.', 200))
    side = []                                           # (block, the gap above it); a column can break before any of them

    def part(title, blocks, gap):
        head = [stack([note(title.lower(), title, scale=1.2), blocks[0]], gap)] if title else blocks[:1]
        side.extend((block, 22 if k == 0 else gap) for k, block in enumerate(head + blocks[1:]))
    if tab['usual'] and m.description:
        part('', [note('about', ' '.join(m.description.split()))], 0)
    if tab['controls']:
        part('Settings', [setting(n) for n in tab['controls']], 4)
    told = next((x['note'] for x in m.sections if x['title'] == 'Scenarios' and x['note'].startswith('0 ')), '') if SCENARIO in tab['controls'] else ''
    if told:
        part('What each scenario does', [note('scenario', ' '.join(x.split())) for x in re.split(r'\n(?=\d+ [^:\n]+: )', told)], 6)
    steps = m.canvas['steps'] if tab['usual'] else []
    if steps:
        part('Things to try', [note('to try', with_symbols(m, x, every=True)) for x in steps], 6)
    for x in tab['notes']:
        part('', [note(TAB_NOTE[len(ON_TAB):], x)], 0)

    def flowed(count):
        """The side in up to so many columns, as short as that allows: placements from (0, 0), and the width and height."""
        sums = [0, *itertools.accumulate(gap + block.height for block, gap in side)]
        for limit in sorted({b - a for a, b in itertools.combinations(sums, 2)}):
            out, x, y, wide_, tall, used = [], 0, 0, 0, 0, 1
            for block, gap in side:
                top = y + gap if y else 0
                if y and top + block.height > limit:
                    x, top, wide_, used = x + wide_ + 40, 0, 0, used + 1
                out.append((block, x, top))
                y, wide_ = top + block.height, max(wide_, block.width)
                tall = max(tall, y)
            if used <= count and tall <= limit:
                return out, x + wide_, tall
        return [], 0, 0

    top = stack(head, 6)
    y0 = EDGE + top.height + 22
    plots, waiting = [], list(m.plots)
    for title in tab['plots']:
        plots.append(waiting.pop(next(k for k, p in enumerate(waiting) if p['title'] == title)) if any(p['title'] == title for p in waiting)
                     else next(p for p in m.plots if p['title'] == title))
    titles = {t['name']: t['title'] for t in m.tables}
    icons = [(titles[n], *(float(found['table', as_shown(titles[n])][0].findtext(k)) for k in ('width', 'height'))) for n in tab['tables']]
    heights = range(400, 170, -10) if plots else [0]
    legends = {high: [d.frame(p, (1.5 * high, high))[3:] for p in plots] for high in heights}

    def grid_of(high, count):
        """The left and top of each frame, high tall and count across, and how wide and tall that makes the grid."""
        if not plots:
            return [], 0, 0
        room = legends[high]
        lefts = [0, *itertools.accumulate(1.5 * high + max(x[0] for x in room[k::count]) + 24 for k in range(count))]
        rows = [max(x[1] for x in room[k:k + count]) for k in range(0, len(plots), count)]
        tops = [0, *itertools.accumulate(high + above + 24 for above in rows)]
        return [(lefts[k % count], tops[k // count] + rows[k // count]) for k in range(len(plots))], lefts[-1] - 24, tops[-1] - 24
    grids = {(high, count): grid_of(high, count) for high in heights for count in range(1, max(1, len(plots)) + 1)}
    sides = [flowed(k) for k in ((1, 2, 3) if side else (0,))]

    def tables_in(x0, under, room):
        """The tables from left to right, none wider than the room."""
        return shelves([show('table', t, w, h, 2 * (min(1, math.floor(100 * room / w) / 100),)) for t, w, h in icons], x0, under, room, .7)

    def fitted(zoom):
        """The ways to lay the page out so that a window zoomed that far shows all of it, as (shape, columns at the side, height of a plot, ...)."""
        across, down = WINDOW[0] / zoom - EDGE, WINDOW[1] / zoom - EDGE
        for k, (_, beside, tall) in enumerate(sides):
            x0 = EDGE + (beside + 40 if beside else 0)
            for (high, count), (_, w, h) in grids.items():
                right, low = max(EDGE + top.width, EDGE + beside, x0 + w), y0 + max(tall, h)
                if right > across or low > down:
                    continue
                if icons:
                    room = max(across - x0, 1)
                    placed, low_ = tables_in(x0, y0 + h + 30 * bool(h), room)
                    right, low = max(right, *(x + b.width for b, x, _ in placed)), max(low, low_)
                    if right > across or low > down:
                        continue
                yield (right - EDGE) / (low - EDGE), k, high, count, across
    ways = [[*fitted(zoom / 100)] for zoom in range(100, 5, -5)]
    wide_enough = next(([x for x in w if x[0] >= LANDSCAPE] for w in ways if any(x[0] >= LANDSCAPE for x in w)), None)
    if wide_enough:
        _, k, high, count, across = max(wide_enough, key=lambda x: (-x[1], x[2], x[0]))
    else:                                               # a single tall thing cannot be made wide
        _, k, high, count, across = max(next(w for w in ways if w))
    left, beside, _ = sides[k]
    x0 = EDGE + (beside + 40 if beside else 0)
    spots, _, tall = grids[high, count]
    draws = [(top, EDGE, EDGE)] + [(block, EDGE + x, y0 + y) for block, x, y in left]
    for p, (x, y), room in zip(plots, spots, legends[high]):
        w, h = d.frame(p)[:2]
        draws.append((show('plot', p['title'], w, h, (1.5 * high / w, high / h), room[0]), x0 + x, y0 + y))
    if icons:
        seen = {k: v for k, v in seen.items() if k[0] != 'table'}
        draws += tables_in(x0, y0 + tall + 30 * bool(tall), max(across - x0, 1))[0]
    canvas_items, d.items = d.items, []
    for block, x, y in draws:
        block.draw(x, y)
    notes, d.items = d.items, canvas_items
    for i in notes:
        tip = i.findtext('tooltip')
        seen[tip] = seen.get(tip, 0) + 1
        page.append({'key': ('note', tip, seen[tip]), 'item': i, 'legend': 0, 'zoom': (1, 1), **{k: float(i.findtext(t)) for k, t in (('x', 'x'), ('y', 'y'), ('w', 'width'), ('h', 'height'))}})
    return page


def zoom_to(right, bottom):
    """The zoom at which a tab that ends there fits the window, as far as it can still be read."""
    return max(math.floor(100 * min(1, WINDOW[0] / (right + EDGE), WINDOW[1] / (bottom + EDGE))) / 100, READABLE)


def write_tabs(root, pages):
    """pages: [(title, what tab_page returned)]."""
    if not pages:
        return
    extra, tabs = (e if (e := root.find(k)) is not None else put(root, k) for k in ('publicationItems', 'publicationTabs'))
    for title, page in pages:
        tab = put(tabs, 'PublicationTab')
        put(tab, 'name', title)
        shelf = put(tab, 'items')
        for thing in page:
            on_tab(extra, shelf, thing)
        zoom = zoom_to(max(t['x'] + t['w'] / 2 + t['legend'] for t in page), max(t['y'] + t['h'] / 2 for t in page))
        for k, v in (('x', 0), ('y', 0), ('zoomFactor', zoom)):
            put(tab, k, v)


def on_tab(extra, shelf, thing):
    if thing['key'][0] == 'note':
        extra.append(thing['item'])
    e = put(shelf, 'PublicationItem')
    for k, v in (('item', thing['item'].findtext('id')), ('x', round(thing['x'], 1)), ('y', round(thing['y'], 1)), ('zoomX', round(thing['zoom'][0], 4)), ('zoomY', round(thing['zoom'][1], 4)),
                 ('rotation', 0), ('editorMode', thing['key'][0] == 'table')):
        put(e, k, v)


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


def loops(spec, files=None, strength=False):
    """
    A model's feedback loops, as [{loop, kind, drawn, apart}]. kind is reinforcing or balancing, judged at the opening
    values. drawn is its number on the canvas, or None. apart is why a drawn one is a ring of its own, or None if it is joined to
    others. The drawn ones come first. With strength, true or a result such as
    'swing Y', the drawn ones also say how much they matter: see weigh.
    """
    m = Model(spec, files)
    found = m.all_loops()
    drawn = m.drawn_loops(found)
    shown = [loop for loop, _ in drawn]
    out = [{'loop': x, 'kind': m.loop_kind(x), 'drawn': k, 'apart': m.apart(drawn, k)} for k, x in enumerate(shown, 1)]
    if m.figures and file_of(spec, files)[1] == LOOPS_APART:
        m.canvas['join_loops'] = False
        drawn = m.drawn_loops(found)
        shown = [loop for loop, _ in drawn]
        out = [{'loop': x, 'kind': m.loop_kind(x), 'drawn': k, 'apart': "Minsky would stop with 'wiring loop detected' if they were joined"} for k, x in enumerate(shown, 1)]
    out += [{'loop': x, 'kind': m.loop_kind(x), 'drawn': None, 'apart': None} for x in found if x not in shown]
    if strength:
        got = weigh(spec, files, None if strength is True else strength)
        for k, (x, y) in enumerate(zip(out, got['loops'])):
            x.update({key: y[key] for key in ('role', 'link', 'takes', 'nudge', 'faster', 'longer')}, share=float(statistics.fmean(v for v in y['share'] if v == v)),
                     leads=[(a, b) for a, b, j in got['lead'] if j == k])
    return out


def off_loops(spec, files=None):
    """The equations that are neither on a drawn loop nor drawn into one, as {name: why}."""
    m = Model(spec, files)
    found = m.all_loops()
    m.loops = m.drawn_loops(found)
    near, links = {n for _, new in m.loops for n in new}, m.beside_loops()
    while more := {a for a, b in links.items() if b in near} - near:
        near |= more
    feeds = {n: [u for u in m.nodes[n]] for n in m.nodes}
    out = {}
    for n in m.nodes:
        if n in near or n in m.added:
            continue
        on = next((x for x in found if n in x), None)
        out[n] = (f"is on the loop {' -> '.join(on + on[:1])}, which can be asked for in canvas.loops" if on else
                  'is only a result: no equation or table uses it' if not feeds[n] and not any(n in names_in(m.rate(c)) for c in m.stocks) else
                  'has an effect, but nothing it affects comes back to it')
    return out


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
KEEP_QUIET = {'Item', 'GodleyIcon', 'PlotWidget', 'IntOp', 'VarConstant', 'SwitchIcon', 'DataOp', 'UserFunction', 'Operation:integrate'}
CELL = re.compile(r'\s*([+-]?)\s*(\d*\.?\d*(?:[eE][+-]?\d+)?)\s*(.*?)\s*$', re.S)


class Reader:
    """Walks wires backwards from every variable to recover its formula. known gives names for the labels that Minsky shows, where there is a choice."""

    def __init__(self, text, known=None):
        self.known = known or {}
        self.root = parse_xml(text)
        for i in notes_of(self.root):
            replace(i, 'tooltip', in_words(i.findtext('tooltip'), back=True))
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
        if name.startswith(':'):
            name = name[1:]
            g = self.parent.get(g)
            while g is not None and (g, name) not in self.local:
                g = self.parent.get(g)
        return self.passed.get((g, name), (g, name))

    def _passed_in(self):
        """The names on the left edge of a group that a wire gives the value of the variable of that name outside: the same one, under two owners."""
        self.passed, self.entries = {}, set()
        for g in self.root.iterfind('groups/Group'):
            for i in (self.by_id.get(e.text) for e in g.iterfind('inVariables/int')):
                name = i.findtext('name') or '' if i is not None else ':'
                wires = self.into.get(self.ports(i)[1], ()) if i is not None and len(self.ports(i)) > 1 else ()
                source = self.owner.get(wires[0].findtext('from'), (None,))[0] if len(wires) == 1 else None
                while source is not None and source.findtext('type') == 'Operation:copy':
                    wires = self.into.get(self.ports(source)[1], ())
                    source = self.owner.get(wires[0].findtext('from'), (None,))[0] if len(wires) == 1 else None
                if name.startswith(':') or source is None or not (source.findtext('type') or '').startswith('Variable:') or self.group.get(source.findtext('id')) == g.findtext('id'):
                    continue
                outer = self.scope(source.findtext('id'), source.findtext('name') or '')
                if name in (outer[1], outer[1] + '_{}'):
                    self.passed[g.findtext('id'), name] = outer
                    self.entries.add(i.findtext('id'))
        self.variables.sort(key=lambda i: (self.group.get(i.findtext('id')), i.findtext('name')) in self.passed)      # what is outside speaks for them

    def _boxes(self):
        """The groups that canvas.boxes can draw: one result, worked out inside from what is wired in and from settings."""
        self.boxes, self.faces, order = [], set(), {i: k for k, i in enumerate(self.items)}
        plots = {i.findtext('id'): i for i in self.items if i.findtext('type') == 'PlotWidget'}
        for g in self.root.iterfind('groups/Group'):
            ids, ins, outs = ([e.text for e in g.iterfind(f'{tag}/int')] for tag in ('items', 'inVariables', 'outVariables'))
            made = sorted((n for n, i in self.defining.items() if i.findtext('id') in ids), key=lambda n: order[self.defining[n]])
            gives = self.var(self.by_id[outs[0]]) if len(outs) == 1 and outs[0] in self.by_id else None
            own = [i for i in self.items if i.findtext('id') in ids]
            if gives not in made or not self.entries >= {*ins} or any(i.findtext('type') in ('GodleyIcon', 'Item') for i in own) or any(self.keys[self.var(i)][0] is not None for i in own if i in self.variables):
                continue
            face, inside = plots.get(g.findtext('displayPlot')), [i for i in own if i.findtext('id') in plots]
            if len(inside) > (face is not None):
                continue
            box = {'title': g.findtext('name') or '', 'equations': [n for n in made if n != gives] + [gives]}
            if face is None:
                box['plot'] = False
            else:
                self.faces.add(face.findtext('id'))
                across = [self.source(*self.owner[w.findtext('from')]) for p in self.ports(face)[6:][len(self.ports(face)[6:]) // 2:] for w in self.into.get(p, ())]
                box['plot'] = across[0][1] if across and across[0][0] == 'var' else 'time'
            self.boxes.append(box)

    def _names(self):
        self.variables = [i for i in self.items if (i.findtext('type') or '').startswith('Variable:')]
        self.local = {(self.group.get(i.findtext('id')), i.findtext('name') or '') for i in self.variables}
        here = {as_shown(name.lstrip(':')) for _, name in self.local}
        self.known = {label: n for label, n in self.known.items() if label in here}
        self._passed_in()
        self.ids, self.copies = {}, {}
        for i in self.variables:
            key = self.scope(i.findtext('id'), i.findtext('name') or '')
            if key not in self.ids:
                base = key[1] if key[0] is None or (None, key[1]) not in self.local else f'{key[1]}_{self.title[key[0]]}'
                self.ids[key] = self._called(key, base)
            self.copies.setdefault(self.ids[key], []).append(i)
        self.keys = {v: k for k, v in self.ids.items()}

    def _called(self, key, base):
        known = self.known.get(as_shown(key[1])) if key[0] is None else None
        return known if known and known not in self.ids.values() else identifier(base, {*self.ids.values(), *self.known.values(), *CONSTANTS, 't', 'time'})

    def var(self, i):
        return self.ids[self.scope(i.findtext('id'), i.findtext('name') or '')]

    def shown(self):
        """What each variable and table is called, by the id of its item: ':x' is x, and a table without a title is Godley1."""
        icons = [i for i in self.items if i.findtext('type') == 'GodleyIcon']
        return {**{i.findtext('id'): self.keys[self.var(i)][1] for i in self.variables},
                **{i.findtext('id'): i.findtext('name') or f'Godley{k}' for k, i in enumerate(icons, 1)}}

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
            if sel == ('num', 1.0) and len(cases) == 2 and cases[0][0] == 'var' and cases[0][1] in self.agents:        # it only moves the second to the axis of the first
                return cases[1] if cases[1][:2] == ('fn', 'gather') else ('fn', f'relabel {cases[0][1]}', (cases[1],))
            return switch(sel, cases)
        if kind == 'UserFunction':
            drawn = re.match(r'(uniform|draw)_(\d+)\(', i.findtext('name') or '')
            if drawn and len(p) == 3 and (i.findtext('expression') or '').startswith('var draw_n'):
                return ('fn', drawn[1], (('num', float(drawn[2])), self.one(p[2], i), ('time',)))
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
        if op == 'copy':
            return self.one(p[1], i)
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
        elif i.findtext('axis') in self.agents and (op in TO_NUMBER or op == 'runningSum'):
            op = f"{op} {i.findtext('axis')}"
        elif i.findtext('axis') or op in ('moment', 'histogram', 'difference', 'differencePlus') and i.findtext('arg') not in (None, '', '1'):
            self.note(f'{op} (item {i.findtext("id")}) uses an axis or argument that formulas cannot express')
        return ('fn', op, tuple(self.one(q, i) for q in p[1:]))

    # the spec ---------------------------------------------------------------
    def spec(self):
        params, states, eqs, derivs, data, extra = {}, {}, {}, [], [], {}
        held = {n: t for n, copies in self.copies.items() for t in [next((c.findtext('tensorData') for c in copies if c.findtext('tensorData')), None)] if t}
        by_agent = {n: found for n, t in held.items() if (found := unpack_agents(t))}
        self.agents = {k: size for _, kinds, _ in by_agent.values() for k, size in kinds.items()}
        self.defining = {}
        self.pens = {}                                  # plot id -> its left, right and x variables, each with its name in the legend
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
                holder = self._lift_data(unguarded(a), data, lambda base: identifier(base, {*self.keys, *extra}), extra)
                eqs[n] = {'formula': show(holder), **info}
        for n, copies in self.copies.items():
            info = self._info(n, copies)
            init = self.opening.get(n) or next((c.findtext('init') for c in copies if c.findtext('init')), '0')
            wired = next((c for c in copies if c.findtext('id') not in self.entries and len(self.ports(c)) > 1 and self.into.get(self.ports(c)[1])), None)
            if n in integrals or n in columns_:
                states[n] = {'each': by_agent[n][0], 'values': by_agent[n][2], **info} if n in by_agent else {'initial': self._initial(init, copies[0]), **info}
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
                        unguarded(self.one(p[1], op)), data, lambda base: identifier(base, {*self.keys, *extra}), extra))})
            elif wired is not None:
                self.defining[n] = wired
                define(n, self.one(self.ports(wired)[1], wired), info)
            else:
                if not _is_number(init):
                    self.note(f'{n} starts from {init!r}, read as 0')
                if n in by_agent:
                    if n not in self.agents or by_agent[n][2] != [*range(self.agents[n])]:          # the numbers of a kind come with it
                        params[n] = {'each': by_agent[n][0], 'values': by_agent[n][2], **info}
                    continue
                series = unpack_series(held[n]) if n in held else None
                if n in held and series is None:
                    self.note(f'{n} holds array data')
                if self.lone_stock(n):
                    self.note(f'{self.keys[n][1]} is a stock that no Godley table or integrator changes, so Minsky will not run the model; '
                              'its name may be misspelled')
                params[n] = {'series': series, **({'along': axis[0]} if (axis := unpack(held[n])[1][0])[2] else {}), **info} if series else {'default': float(init) if _is_number(init) else 0.0, **self._range(copies), **info}
        for n, v in list(states.items()):
            if isinstance(v.get('initial'), str) and v['initial'] not in params:
                self.note(f"{n} starts from {v['initial']}, which is not a parameter; read as 0")
                v['initial'] = 0.0
        self._boxes()
        plots = self._plots(eqs, define)
        chains = self._chains()
        for i in self.items:
            kind = i.findtext('type') or ''
            if kind not in KEEP_QUIET and not kind.startswith(('Variable:', 'Operation:')):
                self.note(f'{kind} (item {i.findtext("id")})')
        for i in self.variables:
            n = self.var(i)
            if (i.findtext('tensorData') or i.findtext('url')) and 'series' not in params.get(n, {}) and n not in by_agent:
                self.note(f'{n} holds array data')
        notes = [(self.by_names(i.findtext('detailedText')), i.findtext('tooltip') or '') for i in self.items
                 if i.findtext('type') == 'Item' and i.findtext('detailedText')]
        ours = {tip: ' '.join(text.split()) for text, tip in notes}
        notes = [n for n in notes if n[1] not in ('About this model', 'Section', 'Section note', START)
                 and not n[1].startswith((LOOP_TIP, START + ':', CAPTION, OF_TABLE, OF_PLOT, SETTING))]
        for kind, things, name in ((OF_TABLE, tables, lambda t: t.get('display_name', t['name'])), (OF_PLOT, plots, lambda p: p['title'])):
            for x in things:
                if kind + name(x) in ours:
                    x['description'] = ours[kind + name(x)]
        icons = [i for i in self.items if i.findtext('type') == 'GodleyIcon']
        for x, i in (*zip(tables, icons), *zip(plots, map(self.by_id.get, self.plot_ids))):
            hover = plain_text(i.findtext('tooltip') or '')
            if hover and hover != x.get('description'):
                x['hover'] = hover
        title = self.root.findtext('title') or (notes[0][0].split('\n')[0] if notes else 'Minsky model')
        out = {'name': title, 'type': 'continuous'}
        text, facts = split_facts(self.root.findtext('description') or '', None)
        if notes and notes[0][0] == title:
            text = text or plain_text(notes.pop(0)[1])
            notes = [n for n in notes if n[0] != title]
        notes = [' '.join(n[0].split()) if n[1] == REMARK else n[0] for n in notes]
        if text:
            out['description'] = text
        if self.root.findtext('author'):
            out['author'] = self.root.findtext('author')
        out.update({k: facts.pop(k) for k in ABOUT if k in facts})
        time_unit = facts.pop('time_unit', None)
        if facts:
            out['metadata'] = facts
        if self.agents:
            out['agents'] = self.agents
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
        steps = [re.sub(r'^\d+\. ', '', ' '.join(self.by_names(i.findtext('detailedText')).split())) for i in self.items if i.findtext('tooltip') == OWN_STEP]
        controls = [self.ids[None, tip[len(SETTING):]] for tip in ours if tip.startswith(SETTING) and (None, tip[len(SETTING):]) in self.ids]
        beside = bool(plots) and bool({START, 'Section'} & {*ours}) and PLOTS not in ours            # one of ours with its plots in the sections
        layout = {**({'plots': 'right'} if beside else {}), **({'start_here': steps} if steps else {}), **({'controls': controls} if controls else {}), **self._sections(tables, [] if PLOTS in ours else plots)}
        tabs = self._tabs(tables, params)
        usual = [{'title': DASHBOARD, 'plots': [p['title'] for p in plots], 'tables': [], 'controls': controls, 'notes': notes}]
        plain_ = lambda x: [{k: v if k == 'title' else sorted(' '.join(n.split()) for n in v) for k, v in t.items()} for t in x]
        if tabs and plain_(tabs) != plain_(usual):
            layout['tabs'] = [{k: v for k, v in t.items() if v} for t in tabs]
        if self.boxes:
            layout['boxes'] = self.boxes
        if layout:
            out['canvas'] = layout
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
        hover, text = (next((c.findtext(tag) for c in copies if c.findtext(tag)), '') for tag in ('tooltip', 'detailedText'))
        hover, (text, facts) = plain_text(hover), split_facts(text, (*FACTS, 'called'))
        about, name = ' '.join(text.split()), facts.pop('called', None)
        short = short_name(hover, about) if name is None else '' if name == '-' else name
        own = '' if name is None or hover in (short, name_and_meaning(short, about)) else hover
        out.update({k: v for k, v in (('short_description', short), ('hover', own), *facts.items(), ('description', text)) if v})
        unit = next((c.findtext('units') for c in copies if c.findtext('units')), None)
        if unit and self.kind_of(copies) != 'flow':
            out.setdefault('unit', unit)
        return out

    def by_names(self, text):
        """The reverse of with_symbols: a text with the names a formula would use."""
        shown = {in_text(label): n for (scope, label), n in self.ids.items() if scope is None and re.search(r'[\\_]', label)}
        any_of = '|'.join(re.escape(x) for x in sorted(shown, key=len, reverse=True))
        return re.sub(rf'(?<![\\{{\w])(?:{any_of})(?!\w)', lambda w: shown[w[0]], text) if shown else text

    def _tabs(self, tables, params):
        """What each tab shows, of the things that canvas.tabs can ask for. A plot with nothing wired to it is left out."""
        icons = [i.findtext('id') for i in self.items if i.findtext('type') == 'GodleyIcon']
        own, out = {i.findtext('id'): i for i in self.root.iterfind('publicationItems/Item')}, []
        for e in self.root.iterfind('publicationTabs/PublicationTab'):
            tab = {'title': e.findtext('name') or 'Tab', 'plots': [], 'tables': [], 'controls': [], 'notes': []}
            for k in (x.findtext('item') for x in e.iterfind('items/PublicationItem')):
                i = own[k] if k in own else self.by_id.get(k)
                tip = i.findtext('tooltip') or '' if i is not None else ''
                if k in own and i.findtext('detailedText') and (tip == TAB_NOTE or not tip.startswith(ON_TAB)):
                    text = self.by_names(i.findtext('detailedText'))
                    tab['notes'].append(' '.join(text.split()) if tip else text)
                elif k in self.plot_ids:
                    tab['plots'].append(i.findtext('name') or '')
                elif k in icons:
                    tab['tables'].append(tables[icons.index(k)]['name'])
                elif i in self.variables and 'default' in params.get(self.var(i), {}) and self.var(i) not in tab['controls']:
                    tab['controls'].append(self.var(i))
            if any(v for k, v in tab.items() if k != 'title') and tab['title'] not in [t['title'] for t in out]:
                out.append(tab)
        return out

    def _sections(self, tables, plots):
        """Which titled section each thing sits in, judged by where it is."""
        whole = {g.findtext('id'): g for g in self.root.iterfind('groups/Group')}

        def at(i):
            i = whole.get(self.group.get(i.findtext('id')), i)
            return float(i.findtext('x') or 0), float(i.findtext('y') or 0)
        texts = [i for i in self.items if i.findtext('type') == 'Item']
        heads = [i for i in texts if i.findtext('tooltip') == 'Section']
        if not heads:
            return {}
        starts = [(at(i)[0] - float(i.findtext('width') or 0) / 2, at(i)[1]) for i in heads]
        lefts, tops = {round(x) for x, _ in starts}, {round(y) for _, y in starts}
        out = [{'title': self.by_names(i.findtext('detailedText'))} for i in heads]

        def home(i):
            """The lowest heading above it in the column it is in. An icon's own left edge can lie a little outside the column."""
            x, y = at(i)
            column = max((u for u, _ in starts if u <= x + 1), default=None)
            inside = [k for k, (u, v) in enumerate(starts) if column is not None and abs(u - column) < 1 and v <= y + 1]
            return out[max(inside, key=lambda k: starts[k][1])] if inside else {}
        for i in texts:
            if i.findtext('tooltip') == 'Section note':
                home(i)['note'] = self.by_names(i.findtext('detailedText'))
        icons = [i for i in self.items if i.findtext('type') == 'GodleyIcon']
        for kind, things in (('tables', [(t['name'], i) for t, i in zip(tables, icons)]), ('equations', self.defining.items()),
                             ('plots', [(w['title'], self.by_id[k]) for w, k in zip(plots, self.plot_ids)])):
            for n, i in things:
                home(i).setdefault(kind, []).append(n)
        arrange = 'down' if len(lefts) == 1 else 'across' if len(tops) == 1 else None
        return {**({'arrange': arrange} if arrange and len(heads) > 1 else {}), 'sections': [s for s in out if s['title'] != 'Other']}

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
                    self.ids[key] = self._called(key, key[1])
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

            styles, drawn = i.find('palette'), []
            self.pens[i.findtext('id')] = drawn

            def pens(ports, first=None):
                got = []
                drawn.append([])
                for q in ports:
                    for w in self.into.get(q, ()):
                        if w.findtext('from') not in self.owner:
                            continue
                        a = self.source(*self.owner[w.findtext('from')])
                        if a[0] != 'var':
                            v = identifier('plotted', {*self.keys, *eqs})
                            define(v, a, {})
                            self.keys[v] = (None, v)
                            a = ('var', v)
                        item, named = self.owner[w.findtext('from')][0], w.findtext('tooltip')
                        if a[1] in self.copies and named == (self._info(a[1], self.copies[a[1]]).get('short_description') or self.keys[a[1]][1]):
                            named = None                # what the plot calls it by itself
                        shared = next((tip for i in (item, *self.copies.get(a[1], ())) if (tip := i.findtext('tooltip'))), None)      # by all its copies
                        drawn[-1].append((a[1], w.findtext('tooltip') or shared or plain_name(item.findtext('name') or '')))
                        got.append({'variable': a[1], **({'label': named} if named else {}),
                                    **({} if first is None else pen_style(styles, first + len(got)))})
                return got
            left = pens(p[6:6 + n], 0)
            right, xs = pens(p[6 + n:6 + 2 * n], len(left)), pens(p[6 + 2 * n:])
            if any(self.into.get(q) for q in p[:6]):
                self.note(f"plot '{title}' has wired axis limits")
            if len({x['variable'] for x in xs}) > 1:
                self.note(f"plot '{title}' uses several x variables; the first is kept")
            marks = [self.ids[None, e.text] for e in i.iterfind('verticalMarkers/string') if (None, e.text) in self.ids]
            dated = any((None, display(n)) in self.ids for n in (STARTS, ENDS))
            options = {}
            for k in PLOT_OPTIONS:
                v = i.findtext(k) if k != 'legend' else None
                if v and v not in ('NaN', 'nan', 'false', 'automatic'):
                    options[k] = True if v == 'true' else float(v) if _is_number(v) else v
            if i.findtext('grid') == 'false':
                options['grid'] = False
            if {STARTS, ENDS} & {*marks} and options.get('xmin') == float(self.root.findtext('rungeKutta/t0') or 0):
                del options['xmin']                     # what a plot with these gets by itself
            legend = {'true': 'left', 'false': False, 'boundingBox': 'outside'}.get(i.findtext('legend') or 'false', i.findtext('legend'))
            if legend != (False if titled_by(title, [name for side in drawn[:2] for _, name in side], marks) else 'outside'):
                options['legend'] = legend
            if i.findtext('id') in self.faces:
                continue
            if not left and not right:
                self.note(f"plot '{title}' has nothing wired to it")
                continue
            out.append({'title': title, 'width': float(i.findtext('width') or 300), 'height': float(i.findtext('height') or 200),
                        'ports': {'y_left': left, 'y_right': right, 'x': xs[0]['variable'] if xs else None},
                        **({'markers': marks} if marks or dated and not xs else {}), **({'options': options} if options else {}), '_id': i.findtext('id')})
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
    new = Model(spec, files)
    r = Reader(text, {as_shown(d['label']): n for n, d in new.info.items()})
    old = Model(r.spec())
    new.boxed = {}                                      # what is drawn again is written out
    root = r.root
    # an edit leaves the notes of older files as they are
    before_words = {i.findtext('id') for i in notes_of(parse_xml(text)) if in_words(i.findtext('tooltip')) != i.findtext('tooltip')}
    kinds = lambda m, n: ('p' if n in m.params else 's' if n in m.stocks else 'i' if n in m.states else 'f' if n in m.eqs else '')

    def meant(m, n):
        """What is worked out, without an axis that goes without saying because there is no other."""
        def plain(a):
            if not isinstance(a, tuple) or not a or a[0] == 'data':
                return a
            op, _, axis = a[1].partition(' ') if a[0] == 'fn' else ('', '', '')
            short = axis and op in {*TO_NUMBER, 'runningSum', 'runningProduct'} and m.kinds_of(a[2][0]) == (axis,)
            return tuple(op if short and k == 1 else plain(x) for k, x in enumerate(a))
        return ordered(plain(m.eqs.get(n) or m.derivs.get(n)))

    def label(n):
        if n in r.keys and r.keys[n][0] is not None:
            raise MkyError(f"{n} is private to group '{r.title[r.keys[n][0]]}'; its formula has to be edited inside the group")
        return new.info[n]['label'] if n in new.info else n
    everything = [n for n in dict.fromkeys([*old.info, *new.info])]
    changed = [n for n in everything if kinds(old, n) in ('i', 'f', '') and kinds(new, n) in ('i', 'f')
               and (kinds(old, n) != kinds(new, n) or meant(new, n) != meant(old, n))]
    retyped = [n for n in everything if kinds(old, n) and kinds(new, n) and kinds(old, n) != kinds(new, n)]
    if retyped:
        raise MkyError(f"{', '.join(retyped)}: an edit cannot turn one kind of variable into another; rename it or rebuild the file")
    renamed = [n for n in new.info if n in old.info and as_shown(new.info[n]['label']) != as_shown(old.info[n]['label'])]
    if renamed:
        raise MkyError(f"{', '.join(renamed)}: an edit cannot change the name Minsky shows; keep minsky_name as read gives it, or rebuild the file")
    gone, called = [n for n in old.info if not kinds(new, n)], r.shown()

    ids = [int(e.text) for e in root.iter() if e.tag in ('id', 'int') and (e.text or '').lstrip('-').isdigit()]
    d = Drawer(new, max(ids, default=-1) + 1, label)
    d.described = set(old.info)
    d.filled = {n for n in old.params if 'series' in old.params[n]}
    held = lambda copies, tag: next((t for i in copies if (t := i.findtext(tag))), '')
    told = {(n, tag): held(copies, tag) for n, copies in r.copies.items() for tag in ('tooltip', 'detailedText', 'units')}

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

    was, words, now = captions(old, False), captions(new, False), captions(new)
    ours = {tip: i for i in r.items if i.findtext('type') == 'Item' and (tip := i.findtext('tooltip') or '').startswith((ABOUT_MODEL, CAPTION, OF_TABLE, OF_PLOT, SETTING))}
    full = lambda p: {**p, 'hover': '', 'options': {**PLOT_DEFAULTS, **p['options']}}
    redrawn = {CAPTION + label(n) for n in changed} | {OF_PLOT + p['title'] for p in old.plots if full(p) not in [full(x) for x in new.plots]}
    for tip, i in ours.items():
        if tip in redrawn or tip not in now:
            r.items.remove(i)
        elif was.get(tip) != words.get(tip):
            replace(i, 'detailedText', wrapped(with_symbols(new, now[tip]), max(48, *map(len, i.findtext('detailedText').split('\n')))))
    if not any(tip.startswith((CAPTION, OF_TABLE, OF_PLOT)) for tip in ours):
        d.says = {}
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
                if before != after and not (n in new.params and 'series' in after) and not d.opens_each(n):
                    replace(i, 'init', d.opening(n))
                    if n in new.params and tuple(slider_ends(before)) != tuple(slider_ends(after)):
                        for s in i.findall('slider'):
                            i.remove(s)
                        slider(i, after)
            if new.sim['check_units'] and n not in new.eqs and old.info[n]['unit'] != new.info[n]['unit']:
                for i in r.copies.get(n, []):
                    replace(i, 'units', new.info[n]['unit'])

    icons = [i for i in r.items if i.findtext('type') == 'GodleyIcon']
    old_tables = {t['title']: (t, i) for t, i in zip(old.tables, icons)}      # a .mky keeps only the displayed title
    fresh = []
    for t in new.tables:
        if t['title'] not in old_tables:
            fresh.append(d.godley(t))
        else:
            was, icon = old_tables[t['title']]
            if was['hover'] != t['hover']:
                replace(icon, 'tooltip', t['hover'])
            opening = lambda m, x: [m.states[c] for c, _ in x['cols']]
            if (was['cols'], was['rows'], opening(old, was)) != (t['cols'], t['rows'], opening(new, t)):
                inner = lambda n: (r.keys[n][1] if n in r.keys and r.keys[n][0] == r.group.get(icon.findtext('id')) else label(n))
                fill_godley(icon, godley_cells(new, t, inner), t)
            if t['about'] and OF_TABLE + t['title'] not in ours:
                note = d.note(wrapped(t['about'], 90), OF_TABLE + t['title'])
                corner = [float(icon.findtext(k)) - float(icon.findtext(side)) / 2 for k, side in (('x', 'width'), ('y', 'height'))]
                note.draw(corner[0], corner[1] - note.height - 4)
    for name, (_, icon) in old_tables.items():
        if name not in {t['title'] for t in new.tables}:
            r.items.remove(icon)
            for i in [r.owner[p][0] for p in r.ports(icon) if p in r.owner]:                 # what it hid would come into view
                if i in list(r.items) and not any(w.findtext(end) in r.ports(i) for w in r.wires for end in ('from', 'to')):
                    r.items.remove(i)

    keep = list(zip(old.plots, r.plot_ids))
    for p in new.plots:
        match = next((k for k in keep if full(k[0]) == full(p)), None)
        if match:
            keep.remove(match)
            icon = r.by_id[match[1]]
            if match[0]['hover'] != p['hover']:
                replace(icon, 'tooltip', p['hover'])
            ports = r.ports(icon)
            lines = [w for q in ports[6:6 + (len(ports) - 6) // 4 * 2] for w in r.into.get(q, ()) if w.findtext('from') in r.owner]
            for w, (n, name, _) in zip(lines, (*p['left'], *p['right'])):
                shown = w.findtext('tooltip')
                if shown != (name or new.legend(n)) and (shown or old.info[n]['hover'] != new.info[n]['hover']):
                    replace(w, 'tooltip', name or new.legend(n))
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
    # one copy of each variable carries its texts and unit; if that copy was removed above, another takes them over
    kept, wired, drawn = set(r.items), {w.findtext('to') for w in r.wires}, {}
    for i in d.items:
        if (i.findtext('type') or '').startswith('Variable:'):
            drawn.setdefault(i.findtext('name'), []).append(i)
    for n in new.info:
        copies = [i for i in r.copies.get(n, []) if i in kept] + drawn.get(new.info[n]['label'], []) if n in old.info else []
        if not copies:
            continue
        for tag, key in (('tooltip', 'hover'), ('detailedText', 'text'), ('units', None)):
            want = new.info[n][key] if key and old.info[n][key] != new.info[n][key] else told.get((n, tag), '')
            if key is None and (n in new.eqs or new.sim['check_units'] and old.info[n]['unit'] != new.info[n]['unit']):
                continue
            if held(copies, tag) != want:
                having = [i for i in copies if i.findtext(tag)]
                defines = [i for i in copies if len(r.ports(i)) > 1 and r.ports(i)[1] in wired]
                for i in (having or defines or copies)[:1] if want else having:
                    replace(i, tag, want)
    for n in new.derivs:
        if n in old.info and n not in changed and old.info[n]['hover'] != new.info[n]['hover']:
            for op in r.integrators.get(n, ()):
                replace(op, 'tooltip', integral_hover(new, n, label))
    drawn_on = {**{title: icon for title, (_, icon) in old_tables.items()}, **d.tables}
    d.groups = [*root.iter('Group')]
    count, seen = len(d.items), {i.findtext('name') for i in r.items if (i.findtext('type') or '').startswith('Variable:')}
    for t in new.tables:
        for n, _ in t['cols']:
            texts = lambda m: [m.info[n][k] for k in ('hover', 'text', 'unit')]
            copies = [i for i in r.copies.get(n, ()) if i.findtext('type')]
            if new.info[n]['label'] not in seen and not any(i in kept for i in copies) and (n not in old.info or copies or texts(old) != texts(new)):
                seen.add(new.info[n]['label'])
                d.hidden(n, drawn_on[t['title']])
    r.items.extend(d.items[count:])
    for n, p in new.params.items():                     # one copy of each series carries its data
        if 'series' in p and n in old.info:
            copies = [i for i in r.items if (i.findtext('type') or '') == 'Variable:parameter' and i.findtext('name') == d.label(n)]
            held = [i for i in copies if i.findtext('tensorData')]
            if copies and (not held or p['series'] != old.params[n].get('series')):
                replace((held or copies)[0], 'tensorData', pack_series(p['series'], p.get('along')))
    for n in [*new.params, *new.states]:                # and one copy carries the numbers of each agent
        want, had = d.opens_each(n), n in old.opens_each or 'each' in old.params.get(n, ())
        if n in old.info and (want or had):
            copies = [i for i in r.items if i in r.copies.get(n, ()) or i in d.items and i.findtext('name') == d.label(n) and (i.findtext('type') or '').startswith('Variable:')]
            held = [i for i in copies if i.findtext('tensorData')]
            for i in copies:
                for e in [e for tag in ('init', 'slider') if want for e in i.findall(tag)] + [e for e in i.findall('tensorData') if not want or i is not (held or copies)[0]]:
                    i.remove(e)
            if want and copies and (held or copies)[0].findtext('tensorData') != want:
                replace((held or copies)[0], 'tensorData', want)
    for tag, f in (('author', lambda m: m.author), ('title', lambda m: m.name), ('description', about_text)):
        if f(new) != f(old):
            replace(root, tag, f(new))
    if [i.findtext('id') for i in r.items] != [*r.by_id]:                                   # something was drawn or removed
        for e in root.iterfind('bookmarks/Bookmark'):
            if untitled(e.findtext('name') or '') == WHOLE:
                bookmark(root.find('bookmarks'), WHOLE, around_all(r.items), 0)
    edit_tabs(r, d, old, called)
    if new.canvas['views']:
        if root.find('bookmarks') is None:
            put(root, 'bookmarks')
        show_views(root, new, called)
        check_bookmarks(root)
    there = {i.findtext('id') for i in r.items}
    for g in root.iter('Group'):                        # what was removed is no longer in its box or on its edges
        for tag in ('items', 'inVariables', 'outVariables'):
            for e in [e for e in g.findall(f'{tag}/int') if e.text not in there]:
                g.find(tag).remove(e)
    if new.sim != old.sim:
        e = root.find('rungeKutta')
        write_simulation(e if e is not None else put(root, 'rungeKutta'), new.sim)
    put_in_words(root, before_words)
    return write_xml(root)


def edit_tabs(r, d, old, called):
    """
    Bring a file's tabs up to date: what is no longer asked for goes, what is new comes in at the bottom, and the rest stays where
    it is. A file without tabs gets only those that canvas.tabs lists.
    """
    root, new = r.root, d.m
    tabs = [e for e in root.iterfind('publicationTabs/PublicationTab') if e.find('items') is not None and len(e.find('items'))]
    if not tabs and not isinstance((new.spec.get('canvas') or {}).get('tabs'), list):
        return
    if root.find('publicationItems') is None:
        put(root, 'publicationItems')
    extra = root.find('publicationItems')
    before, now = by_name(r.by_id.values(), called), by_name(r.items, called)
    was = {t['title']: tab_page(Drawer(old), t, before) for t in old.canvas['tabs']}
    want = {t['title']: tab_page(d, t, now) for t in new.canvas['tabs']}
    for e in tabs:
        title, shelf = e.findtext('name'), e.find('items')
        if title in was and title not in want:
            root.find('publicationTabs').remove(e)
            continue
        own, seen, here = {i.findtext('id'): i for i in extra}, {}, {}
        for x in list(shelf):
            i = own[x.findtext('item')] if x.findtext('item') in own else r.by_id.get(x.findtext('item'))
            if i is None:
                continue
            key = ('note', i.findtext('tooltip')) if x.findtext('item') in own else next((k for k, same in before.items() if i in same), None)
            seen[key] = seen.get(key, 0) + 1
            if key and key[0] == 'note':
                key = *key, seen[key]
            elif i not in list(r.items):                # drawn again elsewhere, or gone
                if key in now:
                    replace(x, 'item', now[key][min(seen[key], len(now[key])) - 1].findtext('id'))
                else:
                    shelf.remove(x)
                    continue
            here[key] = x
        old_page, page = ({t['key']: t for t in pages.get(title, ())} for pages in (was, want))
        for key in old_page.keys() - page.keys():
            if key in here:
                shelf.remove(here[key])
                if key[0] == 'note':
                    extra.remove(own[here[key].findtext('item')])
        words = lambda t: t['item'].findtext('detailedText')
        for key in page.keys() & old_page.keys() & here.keys():
            if key[0] == 'note' and words(page[key]) != words(old_page[key]):
                i, thing = own[here[key].findtext('item')], page[key]
                for k, side in (('x', 'w'), ('y', 'h')):            # its top left corner stays
                    tag = {'w': 'width', 'h': 'height'}[side]
                    replace(here[key], k, round(float(here[key].findtext(k)) + (thing[side] - float(i.findtext(tag) or 0)) / 2, 1))
                    replace(i, tag, thing[side])
                replace(i, 'detailedText', words(thing))
        fresh = [t for t in want.get(title, ()) if t['key'] not in here and t['key'] not in old_page]
        if fresh:
            at = {**{i.findtext('id'): i for i in r.items}, **own}
            right, low = EDGE, EDGE
            for x in shelf:
                box, (u, v), (cx, cy) = at[x.findtext('item')], (float(x.findtext(k) or 1) for k in ('zoomX', 'zoomY')), (float(x.findtext(k) or 0) for k in 'xy')
                w, h, over = float(box.findtext('width') or 0), float(box.findtext('height') or 0), box_of(box)[2] - float(box.findtext('x') or 0)
                right, low = max(right, cx + u * w / 2 + v * (over - w / 2) * bool(w)), max(low, cy + v * h / 2)
            blocks = [Block(t['w'] + t['legend'], t['h'], lambda x, y, t=t: on_tab(extra, shelf, {**t, 'x': x + t['w'] / 2, 'y': y + t['h'] / 2}))
                      for t in fresh]
            placed, end = shelves(blocks, EDGE, low + 24, max(WINDOW[0], right) - 2 * EDGE, .4)
            if right < LANDSCAPE * end:                 # beside the rest if the page would become too tall
                placed, _ = shelves(blocks, right + 24, EDGE, 0, .4)
            for block, x, y in placed:
                block.draw(x, y)
                right, low = max(right, x + block.width), max(low, y + block.height)
            for k, v in (('x', 0), ('y', 0), ('zoomFactor', zoom_to(right, low))):
                replace(e, k, v)
    write_tabs(root, [(title, page) for title, page in want.items() if title not in [e.findtext('name') for e in tabs]])


# ── Running ─────────────────────────────────────────────────────────────────

def unused_parameters(spec, known):
    """Warnings for parameters that no formula, table, estimate, plot or scenario's value mentions."""
    skip = {'description', 'short_description', 'hover', 'label', 'says', 'note', 'title', 'unit', 'source', 'category', 'minsky_name', 'latex'}

    def words(x):
        if isinstance(x, dict):
            return {w for k, v in x.items() if k not in skip for w in (*words(v), *words(k))}
        if isinstance(x, (list, tuple)):
            return {w for v in x for w in words(v)}
        return {*re.findall(r'[^\W\d]\w*', x)} if isinstance(x, str) else set()
    given = spec.get('scenarios') if isinstance(spec.get('scenarios'), dict) else {}     # a scenario's formulas count; the parameter it sets does not
    kinds = spec.get('agents')                          # the formulas behind what agents open with
    opens = {n for a in (*kinds.rules.values(), *(a for a, *_ in kinds.before.values())) for n in names_in(a)} if isinstance(kinds, Kinds) else set()
    used = opens | words([[d for _, d in entries(k, spec)] for k in ('state_variables', 'equations')]
                 + [spec.get(k) for k in ('derivatives', 'godley_tables', 'payments', 'data', 'estimates', 'minsky_plots')]
                 + [v for c in given.values() if isinstance(c, dict) for k, v in c.items() if k != 'description'])
    return [f'parameter {n} is not used by anything' for n, _ in entries('parameters', spec) if n in known and n not in used]


TIMES = {w for x in ('year', 'yr', 'quarter', 'month', 'week', 'day', 'hour', 'second', 'period') for w in (x, x + 's')}
MONEY = {'usd': '$', 'dollar': '$', 'dollars': '$', 'eur': '€', 'euro': '€', 'euros': '€', 'gbp': '£', 'jpy': '¥', 'yen': '¥'}


def dimensions(unit):
    """A declared unit as {base: power}, with every length of time as 'time' and every size of money as its sign; None if it cannot be read."""
    text = re.sub(r'\s+per\s+', '/', re.sub(r'\s+of\s.*', '', str(unit or '').strip()))         # years of output; $ per year
    if text.lower() in PURE:
        return {} if text else None
    out = {}
    for k, side in enumerate(text.split('/')):
        words = side.split()
        for word in words:
            m = re.fullmatch(r'(1|[^\W\d]\w*|[$€£¥]\w*)(?:\^(-?\d+))?', word)
            if not m:
                return None
            name, low = m[1], m[1].lower()
            base = 'time' if low in TIMES else name[0] if name[0] in '$€£¥' else MONEY.get(low)
            if name == '1':
                continue
            if base is None and len(words) > 1:         # words rather than a unit, such as constant prices
                return None
            base = base or (low[:-1] if low.endswith('s') and len(low) > 3 else low)
            out[base] = out.get(base, 0) + (-1 if k else 1) * int(m[2] or 1)
    return {b: n for b, n in out.items() if n}


class Units:
    """
    Works out the unit of every variable from those declared and from the formulas, and finds formulas that contradict them.
    Each base, such as $ or time, is solved apart: the powers in a formula then obey linear equations. A number typed in a
    formula can have any unit, except that 1 in a sum is a pure number.
    """

    def __init__(self, spec):
        self.spec, self.steps = spec, spec.get('type') in ('discrete', 'stepped')
        self.declared = {n: d.get('unit') for k in ('parameters', 'state_variables', 'equations') for n, d in entries(k, spec)}
        self.given = {n: dimensions(u) for n, u in self.declared.items()}
        bases = dict.fromkeys(['$', *(b for d in self.given.values() for b in d or {})])
        self.formulas, self.clash, self.met = self._formulas(), {}, {}
        timed = not self.steps and (self.tables or 'time' in bases)     # with neither, the variables are pure numbers, as in a pendulum
        self.bases = [b for b in bases if b != 'time'] + ['time'] * bool(timed)
        self.solved = {b: self._solve(b) for b in self.bases}

    def _formulas(self):
        """(where, what is on the left, formula): the left is a variable, 'rate' of one, or money per unit of time."""
        names, out = {n for k in ('parameters', 'state_variables', 'equations') for n, _ in entries(k, self.spec)}, []

        def read(text):
            return Parser(text, names).parse()
        block = self.spec.get('godley_tables') or {}
        self.tables = block.get('tables') or []
        for t in self.tables:
            for f in t.get('flows') or []:
                for c, text in (f.get('entries') or {}).items():
                    out.append((f"Godley table {t['name']}, {f.get('label') or 'a flow'}", ('rate', c), read(text)))
        for d in self.spec.get('derivatives') or []:
            n = d.get('state_for')
            out.append((f'derivative of {n}', ('rate', n), read(d['formula'])))
        for n, d in entries('equations', self.spec):
            out.append((f'equation {n}', ('var', n), read(d['formula'])))
        for n, d in entries('state_variables', self.spec):
            v = d.get('initial')
            if isinstance(v, str) and not _is_number(v):
                out.append((f'initial value of {n}', ('var', n), read(v)))
        return out

    def _solve(self, base):
        solved, count, time = {}, itertools.count(1), base == 'time'

        def reduced(x):
            c, terms = x
            while hit := next((n for n in terms if n in solved), None):
                k, (c2, more) = terms[hit], solved[hit]
                terms = {n: v for n in {**terms, **more} if n != hit and (v := terms.get(n, 0) + k * more.get(n, 0))}
                c += k * c2
            return c, terms

        def times_(x, k):
            return x[0] * k, {n: v * k for n, v in x[1].items()}

        def add(x, y):
            return x[0] + y[0], {n: v for n in {**x[1], **y[1]} if (v := x[1].get(n, 0) + y[1].get(n, 0))}

        def same(x, y):
            c, terms = reduced(add(x, times_(y, Fraction(-1))))
            if not terms:
                return c == 0
            n = next(iter(terms))
            solved[n] = times_((c, {k: v for k, v in terms.items() if k != n}), Fraction(-1) / terms[n])
            return True

        def pure(c=0):
            return Fraction(c), {}

        def free():
            return Fraction(0), {next(count): Fraction(1)}

        def of(n):
            return Fraction(0), {n: Fraction(1)}

        def agree(where, items, one=False):
            first = None
            for a in items:
                x = pure() if one and not time and a[0] == 'num' and abs(a[1]) == 1 else unit(where, a)
                if x is None:
                    continue
                if first is None:
                    first = a, x
                    continue
                key = where, first[0], a
                self.met.setdefault(key, {})[base] = first[1], x
                if not same(first[1], x):
                    self.clash.setdefault(key, set()).add(base)
            return first and first[1]

        def unit(where, a):
            """The unit of a formula, or None for a plain number, which fits anywhere."""
            kind = a[0]
            if kind in ('num', 'const'):
                return None
            if kind == 'time':
                return pure(time)
            if kind in ('var', 'lag', 'observed'):
                return of(a[1]) if isinstance(a[1], str) else unit(where, a[1])
            if kind == 'delta':
                return unit(where, a[1])
            if kind == 'sum':
                return agree(where, (*a[1], *a[2]), True)
            if kind == 'prod':
                out = pure()
                for side, k in ((a[1], 1), (a[2], -1)):
                    for y in side:
                        u = pure() if y[0] == 'const' or (y[0] == 'num' and abs(y[1]) == 1) else unit(where, y) or free()
                        out = add(out, times_(u, Fraction(k)))
                return out
            if kind == 'if':
                for c, _ in a[1]:
                    unit(where, c)
                return agree(where, (*(v for _, v in a[1]), a[2]))
            if kind != 'fn':
                return free()
            op, args = a[1], a[2]
            if op == 'switch':
                unit(where, args[0])
                return agree(where, args[1:])
            if op in ('min', 'max'):
                return agree(where, args)
            if op in ('lt', 'le', 'eq'):
                agree(where, args)
                return pure()
            found = [unit(where, x) for x in args]
            if op in ('and_', 'or_', 'not_'):
                return pure()
            if op in ('abs', 'sum', 'mean'):
                return found[0]
            if op == 'sqrt' and found[0]:
                return times_(found[0], Fraction(1, 2))
            if op == 'pow' and found[0] and args[1][0] == 'num':
                return times_(found[0], Fraction(args[1][1]).limit_denominator(100))
            if op == 'differentiate' and found[0]:
                return add(found[0], pure(-time))
            return free()

        for n, d in self.given.items():
            if d is not None and not (time and not d and str(self.declared[n]).lower() not in ('1', 'dimensionless')):
                same(of(n), pure(d.get(base, 0)))       # a fraction or percent may also be meant per year
        for t in self.tables:
            own = [c for c, _ in columns_of(t)]
            for c in own[1:]:
                if not same(of(own[0]), of(c)):
                    key = f"Godley table {t['name']}", ('var', own[0]), ('var', c)
                    self.met.setdefault(key, {})[base] = of(own[0]), of(c)
                    self.clash.setdefault(key, set()).add(base)
            if own and reduced(of(own[0]))[1]:
                same(of(own[0]), pure(base == '$'))
        for where, left, a in self.formulas:
            x = unit(where, a)
            if x is None:
                continue
            y = add(of(left[1]), pure(-(time and left[0] == 'rate')))
            key = where, left, a
            self.met.setdefault(key, {})[base] = y, x
            if not same(y, x):
                self.clash.setdefault(key, set()).add(base)
        return reduced

    def text(self, powers):
        """{base: power} as people write it: $/year."""
        clock = str((self.spec.get('simulation') or {}).get('time_unit') or 'year').rstrip('s')
        up, down = [], []
        for b, n in powers.items():
            if n:
                (up if n > 0 else down).append((clock if b == 'time' else b) + (f'^{abs(n)}' if abs(n) != 1 else ''))
        return ' '.join(up or ['1'] * bool(down)) + ('/' + ' '.join(down) if down else '') or 'a pure number'

    def problems(self, most=6):
        out = []
        for (where, a, b), bases in self.clash.items():
            sides = []
            for k in (0, 1):
                found = {base: self.solved[base](x[k]) for base, x in self.met[where, a, b].items()}
                sides.append(None if any(terms for _, terms in found.values()) else self.text({base: c for base, (c, _) in found.items()}))
            left = f"{'the change in ' * (a[0] == 'rate')}{a[1]}" if a[0] in ('var', 'rate') else brief(a)
            if None in sides:
                gap = {}
                for base in bases:
                    x, y = (self.solved[base](v) for v in self.met[where, a, b][base])
                    gap[base] = x[0] - y[0]
                told = f'the units of {left} and {brief(b)} differ by {self.text(gap)}'
            else:
                told = f'{left} is in {sides[0]}, but {brief(b)} is in {sides[1]}'
            out.append(f'units: {where}: {told}')
        for n, _ in entries('parameters', self.spec):
            powers = {}
            for base in self.bases if self.declared.get(n) is None else ():
                c, terms = self.solved[base]((Fraction(0), {n: Fraction(1)}))
                if not terms:
                    powers[base] = c
            if any(base in '$€£¥' and k not in (0, 1) for base, k in powers.items()):
                at = [where for where, _, a in self.formulas if n in names_in(a)]
                out.append(f"units: parameter {n} works out in {self.text(powers)} in {' and '.join(at[:2])}, so its size depends on how much money there is. "
                           'Use a ratio there, or give it that unit if it is meant')
        return out[:most] + [f'units: {len(out) - most} more like these'] * (len(out) > most)


class Runner:
    """A model ready to solve repeatedly with different settings."""

    def __init__(self, spec, files=None):
        if not isinstance(spec, dict):
            raise MkyError('this needs a model spec, the content of a model.yml as a dict; for the text of a .mky, pass read(text)')
        if spec.get('unsupported'):
            raise MkyError('this spec leaves out parts of its .mky file, so its results could differ from Minsky: '
                           + '; '.join(spec['unsupported']) + ". Delete 'unsupported' from the spec to run it anyway")
        self.m = m = Model(spec, files)
        if 't' in m.info:
            raise MkyError('results are listed against t, so the model cannot have a variable called t; rename it')
        self.names, self.keep = list(m.states), set()           # keep: names whose numbers for every agent run reports too
        rates = {n: m.rate(n) for n in self.names}
        plain = {n: self._without_diff(a) for n, a in m.eqs.items()}
        self.rates = [self._without_diff(a) for a in rates.values()]
        m.eqs = plain
        m._order()                                      # a rate of change can bring in further variables
        for n, a in (*m.eqs.items(), *zip(self.names, self.rates)):
            odd = sorted({op for op in _functions(a) if op not in MATH and op not in ON_SERIES and op not in DRAW and op != 'switch'})
            if odd and not m.agents:
                raise MkyError(f"{n} uses {', '.join(odd)}, an array operation that run does not cover")
        self.fixed = set()                              # worked out once: estimates, and anything else that never changes
        for n in m.order:
            if not mentions(m.eqs[n], ('time', 'data')) and all(x in m.params or x in self.fixed for x in names_in(m.eqs[n])):
                self.fixed.add(n)
        self.constant, self.varying = [n for n in m.order if n in self.fixed], [n for n in m.order if n not in self.fixed]
        needed = m._needed(self.rates)
        self.moving = [n for n in needed if n not in self.fixed]                     # worked out at every solver step
        self.idle = {*m.order} - {*needed}              # no stock depends on these, so one without a value stops nothing
        self.compile()

    def compile(self):
        """Turn the formulas into Python, which has to be done again when one of them is changed."""
        m = self.m
        if not m.whole and not m.stepped:
            self.still = still = [*(n for n, p in m.params.items() if 'series' not in p), *self.constant]
            self._rates_of = as_python({n: m.eqs[n] for n in self.moving}, self.names, self.rates, still)
            self._rest_of = as_python({n: m.eqs[n] for n in self.varying}, self.names, [('var', n) for n in self.varying], still)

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
        if op == 'switch':
            return fn(op, x[0], *map(d, x[1:]))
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
        """The settings as numbers, or the reason they cannot be used."""
        names, bases = self.m.menu, self.m.bases
        for n in settings:
            if bases.get(n) in settings:
                raise MkyError(f'{n} and {bases[n]} are the same setting; give one of them')
        settings = {bases.get(n, n): v for n, v in settings.items()}
        if names and SCENARIO in settings:
            v = settings[SCENARIO]
            settings[SCENARIO] = v = names.index(v) if v in names else float(v) if _is_number(v) else v
            if v not in range(len(names)):
                raise MkyError(f"there is no scenario {v!r}; this model has {', '.join(f'{k} {n}' for k, n in enumerate(names))}")
        for n in settings:
            if n in self.m.eqs:
                raise MkyError(f'{n} is calculated by the model, so it cannot be set; set a parameter it depends on')
            if 'series' in self.m.params.get(n, {}):
                raise MkyError(f'{n} holds a whole series, so it cannot be set to a number')
            if n in self.m.agents:
                raise MkyError(f'{n} numbers the agents, so it cannot be set; change how many there are under agents')
            if n not in self.m.params and n not in self.m.states:
                near = difflib.get_close_matches(str(n), [*self.m.params, *self.m.states], 1)
                raise MkyError(f'{n} is not a parameter or stock' + (f' (did you mean {near[0]}?)' if near else ''))
            if not _is_number(settings[n]) or not math.isfinite(float(settings[n])):
                raise MkyError(f'{n} is set to {settings[n]!r}, which is not a number')
        return settings

    def opening(self, settings):
        settings = self.check_names(settings)
        start = self.m.start()
        env = {n: v if isinstance(v, dict) or n in self.m.whole and n not in settings else float(settings.get(n, v)) for n, v in start.items() if n in self.m.params or n == AXES}
        if self.m.agents:
            import numpy as np
            env.update({n: np.full(start[n].shape, float(settings[n])) for n in settings if n in self.m.whole and n in self.m.params})
        for n, v in self.m.states.items():
            env[n] = (float(settings[n]) if n not in self.m.whole else 0 * start[n] + float(settings[n])) if n in settings else env[v] if isinstance(v, str) else start[n] if n in self.m.whole else v
        env[None] = float(self.m.sim['t0'])
        self.follow(env, settings)
        before = self.m.opening_gaps(self.m.start())
        for name, gap in self.m.opening_gaps(env).items():
            if name not in before:
                raise MkyError(f'these settings leave the opening balances of table {name} out by {gap:g}; set another of its stocks too')
        return env

    def follow(self, env, settings):
        """Work out again every opening value that depends on others and is not set itself: net worths, and formulas under initial."""
        start = self.m.start()
        for n, a in getattr(self.m.agents, 'rules', {}).items():
            a = substitute(a, lambda x: ('var', self.m.bases.get(x, x)))
            if n not in settings and any(_differs(env[x], start[x]) for x in names_in(a)):
                env[n] = 0 * start[n] + over_agents(a, env)
        for _ in range(len(self.m.openings) + 1):       # a formula can use a net worth, and a net worth a formula
            self.net_worth(env, settings)
            for n, a in self.m.openings.items():
                v = self.m.states[n]                    # a name only if its number was too long for a table
                if n not in settings and v not in settings and any(_differs(env[x], start[x]) for x in names_in(a)):
                    try:
                        env[n] = value(a, env)
                    except (ArithmeticError, ValueError, TypeError) as e:
                        raise MkyError(f'the opening value of {n} cannot be calculated with these settings ({e}): {brief(a)}') from None
                    if isinstance(v, str):
                        env[v] = env[n]

    def net_worth(self, env, settings):
        """Each net worth that follows from its table, where another column of it opens at a different value and it is not set itself."""
        start = self.m.start()
        for n in self.m.worked_out:
            t = next(t for t in self.m.tables if n in dict(t['cols']))
            if n not in settings and any(env[c] != start[c] for c, _ in t['cols'] if c != n):
                env[n] = -SIDE[dict(t['cols'])[n]] * math.fsum(SIDE[k] * env[c] for c, k in t['cols'] if c != n)

    # solving --------------------------------------------------------------
    def _fill(self, env, names, idle=()):
        for n in names:
            try:
                env[n] = self.m.calculate(n, env)
            except (ArithmeticError, ValueError, TypeError) as e:
                if n in idle:
                    env[n] = math.nan
                    continue
                raise (TooLarge if isinstance(e, OverflowError) else MkyError)(f'{n} cannot be calculated at t = {env[None]:g} ({e}): {brief(self.m.eqs[n])}') from None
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

        def each(*values):
            """The values of each agent, or of the economy, where the first and the last differ."""
            if not self.m.whole:
                return [values] if values[0] != values[-1] else []
            import numpy as np
            return {row for row in zip(*(x.ravel().tolist() for x in np.broadcast_arrays(*values))) if row[0] != row[-1]}

        def look(a):
            if a[0] == 'data':
                found.update(t for t, _ in a[2])
            pairs = ()
            if a[0] == 'fn' and a[1] in ('lt', 'le', 'eq', 'min', 'max'):
                pairs = itertools.combinations(a[2], 2)
            elif a[:2] == ('fn', 'abs'):
                pairs = ((a[2][0], ('num', 0.0)),)
            elif a[:2] == ('fn', 'switch'):
                pairs = [(a[2][0], ('num', float(k))) for k in range(1, len(a[2]) - 1)]
            elif a[0] == 'if':
                pairs = [(c, ONE) for c, _ in a[1] if c[:2] not in {('fn', b) for b in BOOLEAN}]
            if a[:2] == ('fn', 'gather') and steady(a[2][1]):              # a series bends at every one of its periods
                for i0, i1 in each(at(a[2][1], start), at(a[2][1], end)):
                    found.update(start + (i - i0) * (end - start) / (i1 - i0) for i in range(math.ceil(min(i0, i1)), math.floor(max(i0, i1)) + 1))
            for x, y in pairs:
                if steady(x) and steady(y):
                    gap, mid = total((x,), (y,)), (start + end) / 2
                    try:
                        g0, g1, g2 = at(gap, start), at(gap, mid), at(gap, end)
                    except MkyError:
                        continue
                    found.update(start - a * (end - start) / (c - a) for a, b, c in each(g0, g1, g2) if abs(a - 2 * b + c) <= 1e-9 * (abs(a) + abs(c)))      # a straight line in t
            for x in parts(a):
                look(x)
        for a in (*(self.m.eqs[n] for n in self.moving), *self.rates):
            look(a)
        return sorted(t for t in found if start < t < end)

    def _steps(self, env, start, end, settings):
        """As Minsky does it: report the period, then add each flow to its stock once."""
        size = float(self.m.sim['step_max'])
        times, rows = [start + i * size for i in range(round((end - start) / size) + 1)], []
        for t in times:
            env[None] = t
            try:
                self._fill(env, self.varying, self.idle)
            except TooLarge:
                raise self._unbounded(settings, end, t, {'t': times[:len(rows)], **{n: [row[n] for row in rows] for n in (rows or [()])[0]}}) from None
            for c in self.m.solved:
                for n in c['by']:
                    if abs(env[f'{n}_gap']) > 1e-6 * max(1.0, abs(env[n])) if n not in self.m.whole else (abs(env[f'{n}_gap']) > 1e-6 * (1 + abs(env[n]))).any():
                        raise MkyError(f"no solution found at t = {t:g} for {', '.join(c['circle'])}, which depend on each other")
            rows.append({n: env[n] for n in self.m.info if not isinstance(env[n], dict) and (n not in self.m.whole or n in self.keep)})
            try:
                env.update([(n, env[n] + evaluate(a, env)) for n, a in zip(self.names, self.rates)])
            except (ArithmeticError, ValueError, TypeError) as e:
                raise MkyError(f'the stocks cannot be updated at t = {t:g} ({e})') from None
        return {'t': times, **{n: [row[n] for row in rows] for n in rows[0]}}

    def _in_line(self, values, like=None):
        """The stocks as one row of numbers, with those of a kind of agent one after another."""
        if not self.m.whole:
            return [values[n] for n in self.names]
        import numpy as np
        return [v for n in self.names for v in np.broadcast_to(values[n], np.shape((like or values)[n])).ravel().tolist()]

    def _by_name(self, y, like):
        """The stocks by name, from one row of numbers."""
        if not self.m.whole:
            return dict(zip(self.names, y))
        import numpy as np
        out, at = {}, 0
        for n in self.names:
            size = np.size(like[n])
            out[n] = np.reshape(y[at:at + size], np.shape(like[n])) if n in self.m.whole else y[at]
            at += size
        return out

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
            return self._steps(env, start, end, settings or {})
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
        y, rows, stops, tiny = self._in_line(env), [], [start, *self._turns(env, start, end), end], 1e-12 * (end - start)
        calls = [0]
        quick, rest = (f([env[n] for n in self.still]) for f in (self._rates_of, self._rest_of)) if not self.m.whole else (None, None)
        for a, b in zip(stops, stops[1:]):
            def slope(t, y, a=a, b=b):
                calls[0] += 1
                if calls[0] > 500000:
                    raise MkyError(f'gave up at about t = {t:g} after 500,000 steps: something there changes too fast or keeps flipping')
                at, y = min(max(t, a + tiny), b - tiny), y.tolist()
                if quick:
                    try:
                        return quick(at, y)
                    except (ArithmeticError, ValueError, TypeError):
                        pass                            # what is wrong, and whether it matters, is found formula by formula
                e = {**env, **self._by_name(y, env), None: at}
                self._fill(e, self.moving)
                try:
                    return self._in_line({n: evaluate(x, e) for n, x in zip(self.names, self.rates)}, env) if self.m.whole else [value(x, e) for x in self.rates]
                except (ArithmeticError, ValueError, TypeError) as err:
                    raise MkyError(f'the stocks cannot be updated at t = {t:g} ({err})') from None
            wanted = [t for t in times if a <= t < b or t == b == end]
            if self.names and b - a > 4 * tiny:
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore')     # the outcome is checked below
                    try:
                        s = solve_ivp(slope, (a, b), y, method='RK45' if self.m.whole else 'Radau',      # Minsky's own way, and thousands of stocks are too many for the other
                                      t_eval=[*wanted, b][:len(wanted) + (b != end)],
                                      rtol=1e-8, atol=1e-10, max_step=(end - start) / 200)
                    except (ValueError, TooLarge):  # scipy refuses a slope that has become infinite
                        s = None
                if s is None or s.status < 0 or len(s.t) < len(wanted) or any(not math.isfinite(v) for v in s.y.ravel().tolist()):
                    good = [(t, v) for t, v in zip(s.t.tolist(), s.y.T.tolist()) if all(map(math.isfinite, v))] if s and len(s.t) else []      # with no point at all, these are lists
                    raise self._stopped(settings or {}, end, env, [*zip(times, rows), (a, y), *good], slope, b, (end - start) / 200)
                rows += s.y.T.tolist()[:len(wanted)]
                y = s.y[:, -1].tolist()
            else:
                rows += [y] * len(wanted)
        out = {'t': times, **{n: [] for n in self.m.info if n not in self.m.whole or n in self.keep}}
        for t, y in zip(times, rows):
            e = {**env, **self._by_name(y, env), None: t}
            try:
                e.update(zip(self.varying, rest(t, y))) if rest else self._fill(e, self.varying, self.idle)
            except (ArithmeticError, ValueError, TypeError):
                self._fill(e, self.varying, self.idle)
            for n in out.keys() - {'t'}:
                out[n].append(e[n])
        return out

    # when a run stops ------------------------------------------------------
    def _stopped(self, settings, end, env, points, slope, b, step):
        """Follow the solver, one step at a time, from the last point it reported to where it fails."""
        from scipy.integrate import Radau
        (t, y), late = points[-1], []
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            try:
                solver = Radau(slope, t, y, b, rtol=1e-8, atol=1e-10, max_step=step)
                while solver.status == 'running' and all(math.isfinite(v) for v in solver.y.tolist()):
                    late.append((solver.t, solver.y.tolist()))
                    solver.step()
            except (ValueError, ArithmeticError, MkyError):
                pass
        late = late[1::max(1, len(late) // 200)] + late[-1:]
        path = {'t': [], **{n: [] for n in self.m.info if n not in self.m.whole}}
        for t, y in dict([*points, *late]).items():
            try:
                e = self._fill({**env, **self._by_name(y, env), None: t}, self.varying, self.idle)
            except MkyError:
                break
            for n in path:
                path[n].append(e[None if n == 't' else n])
        return self._unbounded(settings, end, t, path)

    def _unbounded(self, settings, end, when, path):
        """The error for a run that stopped, with what grew without limit and the loop that drives it."""
        text = f'the solution cannot be followed past about t = {when:.4g}: '
        half = bisect.bisect_left(path['t'], (path['t'][0] + path['t'][-1]) / 2) if path['t'] else 0
        usual = {n: max(map(abs, v[:half + 1])) or 1 for n, v in path.items() if n != 't' and v and v[-1] == v[-1]}
        gone = {n: next(i for i, v in enumerate(path[n]) if abs(v) > 100 * u) for n, u in usual.items() if abs(path[n][-1]) > 100 * u}
        if not gone:
            return Unbounded(text + 'something there changes too fast', self, settings, end, path)
        eqs, stocks = self.m.eqs, self.m.states
        gone = {n: i for n, i in gone.items() if n not in self.m.added} or gone
        source = [n for n in gone if n in eqs and not any(x in gone for x in names_in(eqs[n]))]            # it grows although nothing it depends on does
        n = min(source or [n for n in gone if n in stocks] or gone, key=gone.get)
        zero = [x for x in dict.fromkeys(_divisors(eqs[n]) if n in source else ()) if x in usual and abs(path[x][-1]) < 0.01 * usual[x]]
        text += f'{n} grows without limit' + f", because {' and '.join(zero)}, which it is divided by, goes to 0" * bool(zero)
        loop = self._driver(n, gone, {**{k: v[gone[n]] for k, v in path.items() if k != 't'}, None: path['t'][gone[n]]})
        alone = 'It feeds itself directly' if n in stocks and n in names_in(self.m.rate(n)) else 'It is on no feedback loop'
        return Unbounded(f"{text}. {f'It is on the loop {loop}' if loop else alone}", self, settings, end, path, n)

    def _driver(self, n, gone, env, feeds=True):
        """
        The loop through n at the time n ran away: one the author named, then the one of which most ran away. feeds looks first among those
        that feed themselves then; swings can come from a loop of either kind.
        """
        m, kept = self.m, self.m.opening
        m.opening = {**m.start(), **env}
        found = [x for x in (*(x for x, _ in m.chosen_loops()), *m.all_loops()) if n in x]
        found = feeds and [x for x in found if m.loop_kind(x) == 'reinforcing'] or found
        m.opening = kept
        if not found:
            return ''
        loop = max(found, key=lambda x: (bool(m.of_loop(x, 'title')), sum(v in gone for v in x) / len(x), -len(x)))
        k, title = loop.index(n), m.of_loop(loop, 'title')
        return f"'{title}': " * bool(title) + ' -> '.join(v for v in loop[k:] + loop[:k + 1] if v not in m.added)

    def way_out(self, settings, end, most=150):
        """The settings closest to these with which a run gets to end, one changed at a time. Tries at most this many quick runs."""
        m, tried, found = self.m, [0], {}
        used = {x for a in (*self.rates, *(m.eqs[n] for n in m._needed(self.rates))) for x in names_in(a)}
        own = {n: float(settings.get(n, p['value'])) for n, p in m.params.items() if n in used and n not in m.whole and n not in m.selectors and n != SCENARIO and 'series' not in p}
        ends = {n: m.params[n]['range'] or sorted((0, 2 * v)) for n, v in own.items()}

        def holds(n, v):
            tried[0] += 1
            return self._reaches({**settings, n: v}, end)
        for share in (0.05, 0.1, 0.2, 0.4, 0.8):
            for n, v in own.items():
                for way in (-1, 1):
                    to = min(max(v + way * share * abs(v), ends[n][0]), ends[n][1])
                    if n not in found and v and (to - v) * way > 1e-9 * abs(v) and tried[0] < most and holds(n, to):
                        bad = v
                        for _ in range(5):
                            mid = (bad + to) / 2
                            bad, to = (bad, mid) if holds(n, mid) else (mid, to)
                        near = float(f'{to:.3g}')               # rounded away from the settings that fail
                        found[n] = near if (near - to) * way >= 0 else float(f'{to + way * 10 ** (math.floor(math.log10(abs(to) or 1)) - 2):.3g}')
            if len(found) >= 3 or tried[0] >= most:
                break
        best = []
        for n, v in sorted(found.items(), key=lambda x: abs(x[1] / own[x[0]] - 1)):
            try:
                self.run({**settings, n: v}, end)
                best.append(f'{n} at {v:g} instead of {own[n]:g}')
            except MkyError:
                pass
        if not best:
            return f'No single setting was found that gets it to t = {end:g}, out of {tried[0]} tries'
        return f"It gets to t = {end:g} with {', or '.join(best[:3])}"

    def _reaches(self, settings, end):
        """Whether a run gets to end, with less care for accuracy."""
        try:
            env = self._fill(self.opening(settings), self.constant, self.idle)
            if self.m.stepped:
                return all(math.isfinite(v[-1]) for v in self.run(settings, end).values())
            from scipy.integrate import RK45

            quick = self._rates_of([env[n] for n in self.still]) if not self.m.whole else None

            def slope(t, y):
                if quick:
                    try:
                        return quick(t, y.tolist())
                    except (ArithmeticError, ValueError, TypeError):
                        pass
                e = self._fill({**env, **self._by_name(y.tolist(), env), None: t}, self.moving)
                return self._in_line({n: evaluate(x, e) for n, x in zip(self.names, self.rates)}, env)
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                solver = RK45(slope, env[None], self._in_line(env), end, rtol=1e-4, atol=1e-6, max_step=(end - env[None]) / 50)
                while solver.status == 'running' and solver.nfev < 5000 and (solver.step_size or 1) > 1e-7 * (end - env[None]):
                    solver.step()
            return solver.status == 'finished' and all(map(math.isfinite, solver.y.tolist()))
        except (MkyError, ValueError, ArithmeticError):
            return False


def _differs(x, y):
    import numpy as np
    return not np.array_equal(x, y)


def _divisors(a):
    return [n for x in (a[2] if a[0] == 'prod' else ()) for n in names_in(x)] + [n for x in parts(a) for n in _divisors(x)]


def _functions(a):
    return ([a[1]] if a[0] == 'fn' else []) + [op for x in parts(a) for op in _functions(x)]


def run(spec, set=None, until=None, every=None, files=None):
    """
    Solve a model without Minsky. Returns {'t': [...], name: [...]} for every parameter, stock and equation.
    set changes parameters or opening stocks for this run; until defaults to simulation.tmax; every is the gap
    between reported times, a 200th of the run if left out. It does not affect accuracy. A discrete model is
    reported once per period, and its stocks, as in Minsky, at their opening balance.
    """
    try:
        return Runner(spec, files).run(set, until, every)
    except Unbounded as e:
        raise e.explained() from None


def compare(spec, scenarios=None, set=None, until=None, every=None, files=None, progress=None):
    """
    Run a model once for each of its scenarios, or for the ones named. Returns {scenario: what run returns}, which
    render can draw as one picture. set, until and every apply to every run. progress(done, total) is called after each.
    """
    runner = Runner(spec, files)
    if not runner.m.menu:
        raise MkyError('this model names no scenarios; add a scenarios section, or call run once for each case')
    if SCENARIO in (set or {}):
        raise MkyError('compare sets the scenario itself; name the ones to run instead')
    names, out = runner.m.menu if scenarios is None else [scenarios] if isinstance(scenarios, str) else list(scenarios), {}
    for n in names:
        runner.check_names({**(set or {}), SCENARIO: n})
    for i, n in enumerate(names, 1):
        try:
            out[n] = runner.run({**(set or {}), SCENARIO: n}, until, every)
        except MkyError as e:
            raise MkyError(f'scenario {n!r}: {e.explained() if isinstance(e, Unbounded) else e}') from None
        if progress:
            progress(i, len(names))
    return out


def estimates(spec, files=None):
    """
    Every estimate in a model: {name: {observations, R2, DW, coefficients: {name: {value, se, t}}}}, worked out
    without Minsky by the same formulas that go into the .mky. One that moves is given as it stands in the last period, without R2 and DW.
    """
    r = Runner(spec, files)
    env = r._fill(r.opening({}), r.constant)
    if any('forget' in fit for fit in r.m.fits.values()):
        last = {n: v[-1] for n, v in r.run().items()}
        for e, fit in r.m.fits.items():
            if 'forget' in fit:
                env.update({**last, e + '_n': fit['window'] or last[e + '_n'], e + '_R2': math.nan, e + '_DW': math.nan}, **{b + '_t': last[b] / last[b + '_se'] for b in fit['x']})
    return {e: {'observations': int(env[e + '_n']), 'R2': env[e + '_R2'], 'DW': env[e + '_DW'],
                'coefficients': {b: {'value': env[b], 'se': env[b + '_se'], 't': env[b + '_t']} for b in fit['x']}} for e, fit in r.m.fits.items()}


def verify(spec, files=None, progress=None):
    """
    Everything that can be checked about a model before it is handed over: {errors, warnings, net_worth, behavior, expect, untested, ok}.
    net_worth holds the opening values worked out from the tables. expect has one entry for each expectation in the spec:
    what it says, the value found, what was wanted and whether it holds. holds is None if the run is too short to show a behavior,
    if the condition under when is not met or if the value is within its margin. ok can still be true then, so untested lists every
    one of them. Every scenario is run, and an account that opens at 0 or more and goes below it is a warning. behavior has what each
    variable does in each scenario, as the function behavior gives it, and what runs away unclaimed is a warning. progress(done, total)
    is called after each scenario and expectation.
    """
    out = {'errors': [], 'warnings': [], 'net_worth': {}, 'behavior': {}, 'expect': [], 'untested': [], 'ok': False}
    try:
        said = file_of(spec, files)[1]
        m = Model(spec, files)
        out['errors'], out['warnings'] = list(m.unbalanced), [w for w in m.warnings if w not in m.unbalanced] + [said] * bool(said)
        env = m.start()
        out['net_worth'] = {n: env[n] for n in m.worked_out if n in env}
        runner, seen = Runner(spec, files), {}
    except MkyError as e:
        out['errors'] = e.problems
        return out

    stopped = {}
    cases, accounts = m.menu or [None], [c for t in m.tables for c, cls in t['cols'] if cls != 'equity']
    for i, case in enumerate(cases, 1):
        try:
            out['behavior'][case or 'the run'] = did = _behaviors(runner, case, seen)
            r = _case(runner, {}, case, seen)
            out['warnings'] += _unclaimed(m, case, did)
        except Unbounded as e:
            stopped[case] = e
            continue
        except MkyError as e:
            out['errors'].append(f'scenario {case!r}: {e}' if case else str(e))
            continue
        for n in dict.fromkeys(accounts):
            low = min(r[n])
            if r[n][0] >= 0 and low < -1e-6 * max(1, *map(abs, r[n])):
                since = next(t for t, v in zip(r['t'], r[n]) if v < 0)
                out['warnings'].append(f"{case + ': ' if case else ''}{n} falls below 0 at t = {since:.6g} and reaches {low:.4g}")
        if progress:
            progress(i, len(cases) + len(m.expected))
    for i, x in enumerate(m.expected, 1):
        row = _judge(runner, x, seen)
        row.setdefault('verdict', 'no result' if 'error' in row else 'supported' if row['holds'] else 'contradicted')
        out['expect'].append(row)
        if row['holds'] is None:
            out['untested'].append(f"expectation {i}{f' ({said})' if (said := row['says']) else ''} {'is TOO CLOSE to call' if row['why'] == 'about the same' else 'was NOT TESTED'}, although it does not count as a failure: {row['evidence']}")
        if row['holds'] and row.get('stopped') and not x.get('set') and (x.get('scenario') or cases[0]) in stopped:
            out['warnings'].append(f"{row['scenario'] + ': ' if row['scenario'] else ''}the run stops, as expectation {i} says it does: {stopped.pop(x.get('scenario') or cases[0])}")
        if progress:
            progress(len(cases) + i, len(cases) + len(m.expected))
    out['warnings'] += _hidden_lines(m, [r for r in seen.values() if isinstance(r, dict)][:len(cases)])
    out['errors'] += [f'scenario {case!r}: {e.explained()}' if case else str(e.explained()) for case, e in stopped.items()]
    out['warnings'] += out['untested']
    out['ok'] = not out['errors'] and all(x['holds'] is not False for x in out['expect'])
    return out


def _hidden_lines(m, runs):
    """A warning for each two lines of a plot against time that lie on top of each other whenever either of them moves."""
    out = []
    for p in m.plots:
        if p['x']:
            continue
        lines, apart, moved = [(side, line[0]) for side in ('left', 'right') for line in p[side]], set(), set()
        for r in runs:
            drawn = {}
            for side, first, last in (('left', 'ymin', 'ymax'), ('right', 'y1min', 'y1max')):
                paths = {(s, n): r[n] for s, n in lines if s == side and n in r and all(map(math.isfinite, r[n]))}
                low, high = (p['options'].get(k, how((v for x in paths.values() for v in x), default=0)) for k, how in ((first, min), (last, max)))
                size = high - low
                for key, x in paths.items():
                    drawn[key] = [(v - low) / size for v in x] if size > 1e-9 * max(abs(high), abs(low)) else [0.5] * len(x)
            for a, b in itertools.combinations(drawn, 2):
                if max(max(drawn[k]) - min(drawn[k]) for k in (a, b)) > 0.05:
                    moved.add((a, b))
                    if max(abs(u - v) for u, v in zip(drawn[a], drawn[b])) > 0.015:
                        apart.add((a, b))
        out += [f"plot '{p['title']}': {a} and {b} lie on top of each other, so only one of them can be seen. Leave one out, or draw them in separate plots"
                for (s, a), (z, b) in itertools.combinations(lines, 2) if ((s, a), (z, b)) in moved - apart]
    return out


def _case(runner, x, scenario, seen, given=None, until=None, plain=False, every=None):
    """The run an expectation looks at. Its own set and until come before the ones given; plain leaves its set out."""
    m, until = runner.m, until if x.get('until') is None else x['until']
    named = lambda d: {m.bases.get(n, n): v for n, v in (d or {}).items()}
    change = {**named(given), **({} if plain else named(x.get('set'))), **({SCENARIO: scenario or m.menu[0]} if m.menu else {})}
    key = (*sorted(change.items(), key=str), until, every)
    if key not in seen:
        try:
            seen[key] = runner.run(change, until, every)
        except Unbounded as e:
            seen[key] = e
    if isinstance(seen[key], Unbounded):
        raise seen[key]
    return seen[key]


def _condition(x):
    """The condition of an expectation, which looks at the same run where it does not name another."""
    return {**{k: x[k] for k in ('scenario', 'set', 'until') if x.get(k) is not None}, **x['when']}


def _asked(runner, x):
    """What an expectation looks at, and what it wants of it."""
    if x.get('behavior') is not None:
        return f"behavior of {', '.join(x['behavior'])}", ', '.join(dict.fromkeys(x['behavior'].values()))
    if x.get('steady') is not None:
        return f"steady {', '.join(x['steady'] if isinstance(x['steady'], list) else [x['steady']])}", f"within {float(x.get('within', 0.001)):g}"
    what, less = x['measure'], x.get('minus')
    if less is not None:
        what = f"{what} less that of {less}{' without the settings' * _alone(runner, x)}"
    how = next(k for k in ('above', 'below', 'between') if x.get(k) is not None)
    wanted = f'between {x[how][0]:g} and {x[how][1]:g}' if how == 'between' else f'{how} {x[how]:g}'
    return what, wanted + (f" by more than {x['margin']:g}" if x.get('margin') is not None else '')


def _alone(runner, x):
    """Whether minus names the scenario of the claim itself, so that the difference is what its settings do."""
    menu = runner.m.menu
    return bool(x.get('set')) and x['minus'] == (x.get('scenario') or (menu[0] if menu else ''))


def _judge(runner, x, seen, given=None, until=None):
    """
    Whether one expectation holds, with the settings given. holds is None where it counts for neither side, and why says which it is:
    too short to tell, about the same or condition not met.
    """
    menu = runner.m.menu
    row = {'says': str(x.get('says') or ''), 'scenario': x.get('scenario') or (menu[0] if menu else ''), 'value': math.nan}
    if x.get('when') is None:
        return {**row, **_judged(runner, x, seen, given, until)}
    first = _judged(runner, _condition(x), seen, given, until)
    if first['holds'] and 'error' not in first:
        return {**row, **_judged(runner, x, seen, given, until)}
    what, wanted = _asked(runner, x)
    row.update(what=what, wanted=wanted, value='not judged', holds=None)
    if 'error' in first:
        return {**row, 'value': math.nan, 'holds': False, 'error': f"its condition has no result: {first['error']}"}
    if first['holds'] is None:
        return {**row, 'why': first['why'], 'verdict': first['why'], 'run_to': first['run_to'], 'evidence': f"its condition is {first['evidence']}"}
    found = first['value'] if isinstance(first['value'], str) else f"{first['value']:.6g}"
    return {**row, 'why': 'condition not met', 'verdict': 'condition not met', 'evidence': f"its condition does not hold here: {first['what']} is {found}, wanted {first['wanted']}"}


def _judged(runner, x, seen, given, until):
    """The verdict on a claim, or on the condition for one."""
    if x.get('behavior') is not None:
        return _behaves(runner, x, seen, given, until)
    what, wanted = _asked(runner, x)
    try:
        if x.get('steady') is not None:
            names, most = x['steady'] if isinstance(x['steady'], list) else [x['steady']], float(x.get('within', 0.001))
            try:
                r, stop = _case(runner, x, x.get('scenario'), seen, given, until), None
                far = {n: max(abs(v - r[n][0]) for v in r[n]) / (abs(r[n][0]) or 1) if all(v == v for v in r[n]) else math.nan for n in names}
            except Unbounded as e:                      # one that left its place before the run stopped has left it
                r, stop = {n: [v for v in e.path[n] if math.isfinite(v)] for n in names}, e
                far = {n: max(abs(v - r[n][0]) for v in r[n]) / (abs(r[n][0]) or 1) for n in names if r[n]}
                if not far or max(far.values()) <= most:
                    raise
            worst = max(far, key=lambda n: math.inf if far[n] != far[n] else far[n])
            return {'what': what, 'wanted': wanted, 'value': far[worst], 'holds': far[worst] <= most, 'worst': worst, **({'evidence': str(stop)} if stop else {})}
        low, high, stop = _reach(runner, x, x.get('scenario'), seen, given, until)
        if x.get('minus') is not None:
            least, most, other = _reach(runner, x, x['minus'], seen, given, until, _alone(runner, x))
            stop = stop or other
            low, high = low - most, high - least
            if stop:
                low, high = -math.inf if low != low else low, math.inf if high != high else high
        holds = _verdict(x, low, high)
        if holds is None:
            raise stop
        row = {'what': what, 'wanted': wanted, 'value': low if math.isfinite(low) or not math.isfinite(high) else high, 'holds': holds, **({'evidence': str(stop)} if stop else {})}
        if holds == 'close':
            row.update(holds=None, why='about the same', verdict='about the same', evidence=f"within {x['margin']:g} of the limit, so it counts for neither side")
        return row
    except MkyError as e:
        return {'what': x.get('measure') or 'steady', 'wanted': 'a result', 'holds': False, 'error': str(e)}


def _verdict(x, low, high):
    """Whether a value from low to high is what x wants: True, False, 'close' for one within the margin, or None if it can be either."""
    how, margin = next(k for k in ('above', 'below', 'between') if x.get(k) is not None), float(x.get('margin') or 0)
    a, b = {'above': (x[how], math.inf), 'below': (-math.inf, x[how])}.get(how) or sorted(x[how])
    if not low < high:                                  # one value
        if margin and min(abs(low - a), abs(low - b)) <= margin:
            return 'close'
        return low > a if how == 'above' else low < b if how == 'below' else a <= low <= b
    if low > a + margin if how == 'above' else high < b - margin if how == 'below' else a + margin <= low and high <= b - margin:
        return True
    if high < a - margin or low > b + margin or not margin and (how == 'above' and high <= a or how == 'below' and low >= b):
        return False
    return None


def _reach(runner, x, scenario, seen, given, until, plain=False):
    """
    The least and the most that the measure of x can be in a scenario, and the stop if it grew without limit. A run that did
    already settles some: a peak above a limit stays above it, whatever would have come next.
    """
    try:
        v = measure(_case(runner, x, scenario, seen, given, until, plain), x['measure'])
        return v, v, None
    except Unbounded as stop:
        e = stop
    t = e.path['t']
    kind, n, a, b = measured(x['measure'])
    a, b = (e.path[y][0] if isinstance(y, str) else y for y in (a, b))
    v = [y for s, y in zip(t, e.path[n]) if math.isfinite(y) and (a is None or s >= a)]
    if not v:
        return -math.inf, math.inf, e
    away = math.copysign(math.inf, v[-1])
    low, high = {'first': (v[0], v[0]), 'max': (max(v), math.inf), 'min': (-math.inf, min(v)), 'swing': (max(v) - min(v), math.inf)}.get(kind, (-math.inf, math.inf))
    if (kind == 'first' if b is None and a is not None else b is not None and b <= t[-1]) and all(map(math.isfinite, e.path[n])):       # over before the run stopped
        low = high = measure(e.path, x['measure'])
    elif n == e.source and kind in ('last', 'change', 'growth', 'swing') or n == e.source and kind == ('max' if away > 0 else 'min'):
        low = high = math.inf if kind == 'swing' else away * (-1 if kind == 'growth' and v[0] < 0 else 1)
    return low, high, e


def _behaves(runner, x, seen, given, until):
    """Whether variables take the shapes claimed: holds is None if the run is too short to tell."""
    claims, smooth, rows = x['behavior'], not runner.m.stepped, []
    row = dict(zip(('what', 'wanted'), _asked(runner, x)))
    for n, claim in claims.items():
        every = None
        while True:
            try:
                r, stop = _case(runner, x, x.get('scenario'), seen, given, until, every=every), None
            except Unbounded as e:
                r, stop = e.path, e
            except MkyError as e:
                return {**row, 'holds': False, 'error': str(e)}
            t, start = r['t'], _judged_from(x, r)
            try:
                got, _ = _follow(r, n, start, stop, smooth, every is None)
            except MkyError as e:
                return {**row, 'holds': False, 'error': str(e)}
            if every or not got['every']:
                break
            every = max(got['every'], (t[-1] - t[0]) / 4000)
        fits, own = {*SHAPES[claim]}, got['found']
        holds = bool(own & fits) if own else True if got['open'] and got['open'] <= fits else None if got['open'] & fits else False
        name = claim if holds else 'too short to tell' if holds is None else ' or '.join(sorted(own or got['open'])) or 'the run stops'
        why = f"{n} {got['why']}"
        if stop:
            why = str(stop) if stop.source == n else f'{why}; {stop}'
        if holds is None:
            why = f"too short to tell: by t = {t[-1]:g}, {why}. Run to about t = {got['until']:g}: write until: {got['until']:g} in this entry" + ', or from: with an earlier time to judge it from' * (start > t[0])
        rows.append({'holds': holds, 'value': name, 'worst': n, 'evidence': why, 'run_to': got['until'] if holds is None else None, 'stopped': bool(stop)})
    worst = min(rows, key=lambda y: {False: 0, None: 1, True: 2}[y['holds']])
    late = [y['run_to'] for y in rows if y['run_to']]
    return {**row, **worst, **({'why': 'too short to tell'} if worst['holds'] is None else {}), 'run_to': max(late) if worst['holds'] is None else None, 'evidence': '; '.join(y['evidence'] for y in rows if y['holds'] is worst['holds']),
            'verdict': {True: 'supported', False: 'contradicted', None: 'too short to tell'}[worst['holds']], 'stopped': any(y['stopped'] for y in rows)}


def _follow(r, n, start, stop, smooth, coarse=True):
    """What a variable of a run does from a time on, as shape says it, and the path it was judged by: (times, values)."""
    t, v = r['t'], r[n]
    k = max(0, bisect.bisect_left(t, start - 1e-9) - 1)              # with the last value before it
    short = len(t) - k < 3 and not stop
    end = next((i for i in range(k, len(v)) if not math.isfinite(v[i])), len(v))
    if end < len(v) and not (end - k > 8 and abs(v[end - 1]) > 1e6 * max(map(abs, v[k:(k + end) // 2]))):
        raise MkyError(f'{n} has no value at some times')
    path = t[k:end], v[k:end]
    if short or end - k < 3:
        return {'found': set(), 'open': ANY if short else set(), 'why': 'has hardly begun', 'until': float(f'{start + max(1, start - t[0]):.3g}'), 'every': None}, path
    return shape(*path, smooth, bool(stop) or end < len(v), coarse), path


def _behaviors(runner, scenario, seen, given=None, until=None, names=None):
    """What behavior returns, for one scenario."""
    m, smooth, out = runner.m, not runner.m.stepped, {}

    def look(every=None):
        try:
            return _case(runner, {}, scenario, seen, given, until, every=every), None
        except Unbounded as e:
            return e.path, e
    (r, stop), fine, paths, finer = look(), None, {}, []
    start = _judged_from({}, r)
    if names is None:
        names = [n for n in dict.fromkeys([*m.states, *_plotted(m)]) if n in r and n not in m.added]
    for n in names:
        if n not in r or n == 't':
            raise MkyError(f'{n} is not in the model{near(n, [x for x in r if x != "t"])}')
        try:
            paths[n] = _follow(r, n, start, stop, smooth)
            finer += [paths[n][0]['every']] if paths[n][0]['every'] else []
        except MkyError as e:
            out[n] = {'shape': 'no value', 'evidence': str(e)}
    if finer:                                           # some move too fast for the usual times, so they are all judged on one finer run
        fine, stop = look(max(min(finer), (r['t'][-1] - r['t'][0]) / 4000))
        paths.update({n: _follow(fine, n, start, stop, smooth, False) for n, (got, _) in paths.items() if got['every']})
    wild = {n for n, (got, _) in paths.items() if got['found'] & WILD}
    for n in names:
        if n in out:
            continue
        got, (t, v) = paths[n]
        out[n] = {'shape': ' or '.join(sorted(got['found'])) or 'too short to tell', 'evidence': f"{n} {got['why']}", 'first': v[0], 'last': v[-1], 'low': min(v), 'high': max(v),
                  'turns': turns(t, v, PAST * (max(v) - min(v)), smooth) if max(v) - min(v) > 1e-6 * max(map(abs, v)) else []}
        if not got['found']:
            out[n]['run_to'] = got['until']
        if n in wild:
            full = fine if fine and paths[n][1][0] is t and len(t) > len(r['t']) else r
            half = next((w for w, y in zip(t, v) if abs(y - v[0]) >= (max(v) - min(v)) / 2), t[-1])
            i = bisect.bisect_left(full['t'], half)
            loop = runner._driver(n, wild, {**{k: y[i] for k, y in full.items() if k != 't'}, None: full['t'][i]}, 'runs away' in got['found'])
            if got['found'] == {'growing swings'} and not stop and (why := _mild(t, v, smooth)):
                out[n]['mild'] = why
            out[n]['loop'] = loop or ('it feeds itself directly' if n in m.states and n in names_in(m.rate(n)) else 'on no feedback loop')
    return out


def _mild(t, v, smooth):
    """Why swings that grow are nothing to warn of, if so: they are too small to matter, or keep their size as a share of a level that grows."""
    low, high = min(v), max(v)
    if high - low < 1e-4 * max(abs(low), abs(high)):
        return f'they span only {(high - low) / max(abs(low), abs(high)):.1g} of its size, so it is at rest for all to see, but on a knife edge: what is off by a rounding error drifts away'
    if low <= 0:
        return ''
    logs = [math.log(x) for x in v]
    mt, mx = statistics.fmean(t), statistics.fmean(logs)
    pace = sum((a - mt) * (b - mx) for a, b in zip(t, logs)) / sum((a - mt) ** 2 for a in t)
    if pace * (t[-1] - t[0]) < 1:                       # the level has not even grown by a factor of e
        return ''
    got = shape(t, [b - pace * a for a, b in zip(t, logs)], smooth, coarse=False)
    return 'its level grows, and as a share of that they do not get wider' if not (got['found'] or got['open']) & WILD else ''


def _plotted(m):
    return dict.fromkeys(v for p in m.plots for v, *_ in (*p['left'], *p['right']))


def _unclaimed(m, scenario, found):
    """A warning for what runs away or swings wider and wider in a scenario although no claim about that scenario speaks of it."""
    said = {n: c for x in m.expected if x.get('behavior') is not None and not x.get('set') and (x.get('scenario') or (m.menu or [None])[0]) == scenario for n, c in x['behavior'].items()}
    out, plotted = [], _plotted(m)
    for kind, does, covers in (('runs away', 'runs away', {'runs away'}), ('growing swings', 'swings wider and wider', {*WILD, 'steady swings', 'irregular'})):
        odd = [n for n, x in found.items() if x['shape'] == kind and not x.get('mild') and n not in said]
        if odd and not covers & {*said.values()}:
            n = next((n for n in odd if n in plotted and n not in m.states), next((n for n in odd if n in plotted), odd[0]))
            more = [x for x in odd if x != n]
            out.append(f"{f'{scenario}: ' if scenario else ''}{n} {does}, and nothing under expect says so{' (the same goes for ' * bool(more)}{', '.join(more)}{')' * bool(more)}. {found[n]['evidence']}. "
                       + (f"It is on the loop {found[n]['loop']}" if '->' in found[n]['loop'] else f"It is {found[n]['loop']}" if found[n]['loop'].startswith('on') else 'It feeds itself directly')
                       + f". Ask what would stop it in life. If it is right, claim it: behavior: {{{n}: {kind}}}")
    return out


def behavior(spec, set=None, until=None, names=None, files=None):
    """
    Run a model once and say what each stock and plotted variable does, or each one named: {name: {shape, evidence, first, last, low, high, turns}}.
    shape is one of the words that behavior under expect takes, 'at rest', or 'too short to tell', which adds run_to. turns lists the highs
    and lows as (time, value). What runs away or swings wider also has loop, the loop it is on, and swings that
    widen without harm have mild, the reason. A path is judged from when the scenario last
    acts. A run that stops because something grew without limit is judged up to there.
    """
    runner = Runner(spec, files)
    given = runner.check_names(dict(set or {}))
    pick = given.pop(SCENARIO, None)
    return _behaviors(runner, runner.m.menu[int(pick)] if pick is not None else None, {}, given, until, [names] if isinstance(names, str) else names)


def _judged_from(x, r):
    """The time a behavior is judged from: the one given, or else when the scenario last acts, which is its end if the run goes past that."""
    if x.get('from') is not None:
        return float(x['from']) if _is_number(x['from']) else r[x['from']][0]
    t0, t1 = r['t'][0], r['t'][-1]
    return next((r[n][0] for n in (ENDS, STARTS) if n in r and t0 < r[n][0] < t1), t0)


def _apart(a, b):
    """How well one setting separates two groups: 1 if a single limit does it, 0 if they are spread alike."""
    a, b = sorted(a), sorted(b)
    return max(abs(bisect.bisect_right(a, v) / len(a) - bisect.bisect_right(b, v) / len(b)) for v in a + b)


def _longer(runner, x, seen, given, until):
    """One expectation with these settings, run longer and longer, up to seven times, while it is too short to tell."""
    for _ in range(8):
        row = _judge(runner, x, seen, given, until)
        if row['holds'] is not None or not row.get('run_to'):
            break
        x = {**x, 'until': row['run_to'], **({'when': {**x['when'], 'until': row['run_to']}} if (x.get('when') or {}).get('until') is not None else {})}
    return row


class _Trials:
    """The work of stress in pieces that do not depend on each other, so that several processes can share them."""

    def __init__(self, spec, files, picked, fixed, until):
        self.runner, self.fixed, self.until = Runner(spec, files), fixed, until
        self.claims = [self.runner.m.expected[k - 1] for k in picked]

    def case(self, tick, given):
        """Every claim with one set of random settings."""
        seen, rows = {}, []
        for x in self.claims:
            row = _judge(self.runner, x, seen, {**self.fixed, **given}, self.until)
            if 'error' not in row and row['value'] != row['value']:
                row['error'] = 'no value at some times'
            rows.append({'settings': given, 'error': row['error']} if 'error' in row else
                        {'settings': given, 'value': row['value'], 'holds': row['holds'], **({'why': row['why']} if row['holds'] is None else {})})
            tick()
        return rows

    def fits(self, tick, given, targets, seeds):
        """What each target of fit measures in every one of these runs: its value and the one wanted, or the squared distance of two paths and their length."""
        rows = []
        for seed in seeds:
            try:
                result = self.runner.run({**self.fixed, **given, **({'seed': seed} if seed is not None else {})}, self.until)
                row = []
                for x in targets:
                    if 'path' in x:
                        pairs = [(a, b) for when, a, b in zip(result['t'], result[x['path']], result[x['to']]) if when >= x.get('from', -math.inf) and b == b]
                        row.append((math.fsum((a - b) ** 2 for a, b in pairs), len(pairs)))
                    else:
                        row.append((measure(result, x['measure']), float(x['value']) if _is_number(x['value']) else measure(result, x['value'])))
                if not all(math.isfinite(v) for pair in row for v in pair):
                    row = None
            except MkyError:
                row = None
            tick()
            if row is None:
                return None
            rows.append(row)
        return rows

    def sweeps(self, tick, settings, measures, every):
        try:
            result = self.runner.run(settings, self.until, every)
            out = {w: measure(result, w) for w in measures}
        except MkyError as e:
            out = {'error': str(e)}
        tick()
        return out

    def holds(self, k, n, v, seen, more=None):
        row = _longer(self.runner, self.claims[k], seen, {**self.fixed, **(more or {}), n: v}, self.until)
        return None if 'error' in row else row['holds']

    def at(self, tick, n, v, claims, more=None):
        """Whether each of these claims holds with one setting at v, those in more as given, and the rest at the model's own values."""
        seen, out = {}, {}
        for k in claims:
            out[k] = self.holds(k, n, v, seen, more)
            tick()
        return out

    def between(self, tick, k, n, good, bad, more=None):
        """The closest two values of a setting between which a claim tips from holding to breaking."""
        lost = None                                     # the values between them at which it counts for neither side
        for i in range(HALVINGS):
            side = i % 2 if lost else 0
            v = (good + bad) / 2 if lost is None else (good + lost[0]) / 2 if side == 0 else (bad + lost[1]) / 2
            h = self.holds(k, n, v, {}, more)
            if h is None:
                lost = [v, v] if lost is None else [v, lost[1]] if side == 0 else [lost[0], v]
            elif h:
                good = v
            else:
                bad = v
            tick()
        return {'held': good, 'broken': bad}

    def lasts(self, tick, k, n, tip, more, near):
        """Whether a behavior still tips within near of these two values when the run is four times as long. How long any other claim looks is part of it."""
        x, sim = self.claims[k], self.runner.m.sim
        if x.get('behavior') is None:
            return True
        end = x.get('until') or self.until or sim['tmax']
        x, given = {**x, 'until': sim['t0'] + 4 * (end - sim['t0'])}, {**self.fixed, **more}
        out = math.copysign(near, tip['held'] - tip['broken'])
        return [_longer(self.runner, x, {}, {**given, n: v}, None)['holds'] for v in (tip['held'] + out, tip['broken'] - out)] == [True, False]


GRID, HALVINGS = 9, 12


class _Workers:
    """
    Does the pieces of _Trials in order, here or in processes of their own. The numbers are the same either way.
    What only the processes need is imported where they are used, because a sandbox may refuse it.
    """

    def __init__(self, count, setup, tick):
        self.tick, self.children, self.here = tick, [], None
        if count == 1:
            self.here = _Trials(*setup)
            return
        import pickle
        import subprocess
        start = f'import sys; sys.path.insert(0, {str(Path(__file__).resolve().parent)!r}); import {Path(__file__).stem} as m; m._work()'
        for _ in range(count):
            child = subprocess.Popen([sys.executable, '-c', start], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            self.children.append(child)
            pickle.dump(setup, child.stdin)
            child.stdin.flush()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        for child in self.children:
            child.kill()
            child.wait()
            for pipe in (child.stdin, child.stdout):
                try:
                    pipe.close()
                except OSError:                         # what was still to be sent to a child that has gone
                    pass

    def do(self, pieces):
        """The result of each piece, (method, *arguments), in the order given."""
        if self.here:
            return [getattr(self.here, how)(self.tick, *rest) for how, *rest in pieces]
        import pickle
        import queue
        import threading
        todo, told, out = queue.SimpleQueue(), queue.SimpleQueue(), [None] * len(pieces)
        for piece in enumerate(pieces):
            todo.put(piece)

        def serve(child):
            try:
                while True:
                    i, piece = todo.get_nowait()
                    pickle.dump(piece, child.stdin)
                    child.stdin.flush()
                    while (said := pickle.load(child.stdout))[0] == 'tick':
                        told.put(('tick', None, None))
                    told.put((said[0], i, said[1]))
            except queue.Empty:
                pass
            except (EOFError, OSError, pickle.UnpicklingError):
                told.put(('failed', None, 'one of the processes that share the work stopped before it was done; the reason is printed above, if it gave one'))
        for child in self.children:
            threading.Thread(target=serve, args=(child,), daemon=True).start()
        left = len(pieces)
        while left:
            kind, i, what = told.get()
            if kind == 'tick':
                self.tick()
            elif kind == 'failed':
                raise MkyError(what)
            else:
                out[i], left = what, left - 1
        return out


def _work():
    """What each process of _Workers runs: it reads pieces of work and writes back what they give, until it is stopped."""
    import pickle
    import traceback
    read, write, sys.stdout = sys.stdin.buffer, sys.stdout.buffer, sys.stderr

    def say(*what):
        pickle.dump(what, write)
        write.flush()
    try:
        trials = _Trials(*pickle.load(read))
        while True:
            how, *rest = pickle.load(read)
            say('done', getattr(trials, how)(lambda: say('tick'), *rest))
    except (EOFError, BrokenPipeError, KeyboardInterrupt):      # the one who asked has gone
        pass
    except Exception:
        say('failed', traceback.format_exc())


def _ends(n, ends):
    """The lowest and highest value of a setting that stress varies."""
    if not isinstance(ends, (list, tuple)) or len(ends) != 2 or not all(_is_number(v) and math.isfinite(float(v)) for v in ends) or not float(ends[0]) < float(ends[1]):
        raise MkyError(f'{n} is varied over {ends!r}; write its lowest and highest value, such as (0.01, 0.12)')
    return float(ends[0]), float(ends[1])


def stress(spec, vary=None, cases=300, only=None, set=None, seed=1, until=None, files=None, progress=None, workers=1):
    """
    Try to break what the spec expects. vary is {name: (low, high)}, or the
    stress section of the spec if left out; each case draws every one of them at random, evenly
    between its ends, and tests each expectation, or those whose numbers are in only, counted from 1. set holds other
    settings fixed. Returns one dict per expectation: how many cases held, broke or count for neither side, the lowest, middle and
    highest value, the broken case closest to the model's own values, the settings that separate the two groups, the values at which
    three of them tip it with the others at the model's own, and every case. No broken case is evidence, not proof. progress(done, total)
    is called after each test. workers is how many processes share the work; the numbers are the same with any.
    """
    runner, fixed = Runner(spec, files), dict(set or {})
    m = runner.m
    if not m.expected:
        raise MkyError('nothing to test: list the results this model must show under expect')
    picked = [*range(1, len(m.expected) + 1)] if only is None else [only] if isinstance(only, int) else [*only]
    for k in picked:
        if k not in range(1, len(m.expected) + 1):
            raise MkyError(f'there is no expectation {k}; they are numbered 1 to {len(m.expected)}, in the order of expect')
    expected = [m.expected[k - 1] for k in picked]
    vary = m.ranges if vary is None else vary
    if not isinstance(vary, dict) or not vary:
        raise MkyError("say what to vary and between which values, such as {'r_L': (0.01, 0.12)}, here or under stress in the model.yml")
    ends = {n: _ends(n, v) for n, v in vary.items()}
    for n in ends:
        if {n, m.bases.get(n, n)} & {x for f in fixed for x in (f, m.bases.get(f, f))}:
            raise MkyError(f'{n} is both varied and set')
    if SCENARIO in {**vary, **fixed}:
        raise MkyError('each expectation names its own scenario, so the scenario cannot be varied or set')
    if not isinstance(cases, int) or cases < 1:
        raise MkyError(f'cases is {cases!r}; write a whole number of 1 or more')
    if not isinstance(workers, int) or workers < 1:
        raise MkyError(f'workers is {workers!r}; write how many processes share the work, such as 4')
    draw = random.Random(seed)
    drawn = [{n: draw.uniform(*e) for n, e in ends.items()} for _ in range(cases)]
    runner.opening({**fixed, **drawn[0]})               # a wrong name stops it before it starts
    own = m.start()
    own.update({n: own[b] for n, b in m.bases.items()})
    done, due = 0, cases * len(expected)

    def tick(count=1):
        nonlocal done
        for _ in range(count):
            done += 1
            if progress:
                progress(done, due)
    with _Workers(min(workers, cases), (spec, files, picked, fixed, until), tick) as crew:
        tests = [*zip(*crew.do([('case', c) for c in drawn]))]
        groups = [{n: [[r['settings'][n] for r in rows if r.get('holds') is y] for y in (False, True)] for n in ends} for rows in tests]
        apart = [{n: _apart(*g) for n, g in by.items() if all(g)} for by in groups]
        ranked = [sorted(far, key=far.get, reverse=True) for far in apart]
        due += sum(len(order[:3]) for order in ranked) * (GRID + HALVINGS)
        # one piece for each value of a setting, so that claims about the same scenario share its run
        grid = [(n, low + (high - low) * i / (GRID - 1), [k for k, order in enumerate(ranked) if n in order[:3]]) for n, (low, high) in ends.items() for i in range(GRID)]
        grid = [piece for piece in grid if piece[2]]
        found, near = {}, {}
        for (n, v, _), got in zip(grid, crew.do([('at', *piece) for piece in grid])):
            for k, h in got.items():
                if h is not None:
                    found.setdefault((k, n), []).append((v, h))
        for k, order in enumerate(ranked):
            for n in order[:3]:
                at = found.get((k, n), [])
                flips = [(a, b) if x else (b, a) for (a, x), (b, y) in zip(at, at[1:]) if x != y]
                if flips:                               # the one nearest to the model's own value
                    near[k, n] = min(flips, key=lambda f: abs(sum(f) / 2 - float(fixed.get(n, own[n]))))
                else:
                    tick(HALVINGS)
        tips = dict(zip(near, crew.do([('between', *key, *pair) for key, pair in near.items()])))
    out = []
    for k, (number, x, rows) in enumerate(zip(picked, expected, tests)):
        held, broken = ([r for r in rows if r.get('holds') is y] for y in (True, False))
        neither = {key: sum(r.get('why') == why for r in rows) for key, why in (('untested', 'too short to tell'), ('close', 'about the same'), ('aside', 'condition not met'))}
        values = [r['value'] for r in rows if 'value' in r and not isinstance(r['value'], str)]
        what, wanted = _asked(runner, x)
        out.append({
            'number': number, 'says': str(x.get('says') or ''), 'scenario': x.get('scenario') or (m.menu[0] if m.menu else ''), 'what': what, 'wanted': wanted,
            'held': len(held), 'broken': len(broken), **neither, 'unsolved': sum('error' in r for r in rows),
            'spread': (min(values), statistics.median(values), max(values)) if values else None,
            'closest': min(broken, key=lambda r: sum(((r['settings'][n] - own[n]) / (b - a)) ** 2 for n, (a, b) in ends.items()), default=None),
            'separates': {n: {'apart': apart[k][n], **{y: (min(g), statistics.median(g), max(g)) for y, g in zip(('broken', 'held'), groups[k][n])}} for n in ranked[k]},
            'tips': {n: tips[k, n] for n in ranked[k][:3] if (k, n) in tips},
            'cases': [*rows]})
    return out


def tipping(spec, vary, claim=1, along=None, set=None, until=None, files=None, progress=None, workers=1):
    """
    Find the value of a setting at which a claim tips from holding to breaking. vary is {name: (low, high)}; with several, each is searched
    on its own. claim is the number of an expectation, counted from 1, or one written out, such as {'behavior': {'b_Y': 'runs away'}}.
    along is {name: [values]}: the search is repeated for every combination of them. set holds other settings fixed. Returns one dict per
    search: {setting, along, tips, seen}. tips lists each {held, broken, lasts}: two values close together between which the claim tips, and
    whether a behavior still does there, to a thousandth of the range, if the run is four times as long. seen has the evenly spaced values tried first, as (value, holds). progress(done, total) is called after each test. workers is how many
    processes share the work; the numbers are the same with any.
    """
    if isinstance(claim, dict):
        spec = {**spec, 'expect': [*(spec.get('expect') or []), claim]}
        claim = len(spec['expect'])
    runner, fixed, along = Runner(spec, files), dict(set or {}), dict(along or {})
    m = runner.m
    if not m.expected:
        raise MkyError('there is no claim to test: list one under expect, or give it as claim')
    if isinstance(claim, bool) or claim not in range(1, len(m.expected) + 1):
        raise MkyError(f'there is no expectation {claim}; they are numbered 1 to {len(m.expected)}, in the order of expect')
    if not isinstance(vary, dict) or not vary:
        raise MkyError("say what to vary and between which values, such as {'r_L': (0.01, 0.12)}")
    if not isinstance(workers, int) or workers < 1:
        raise MkyError(f'workers is {workers!r}; write how many processes share the work, such as 4')
    ends, x = {n: _ends(n, v) for n, v in vary.items()}, m.expected[claim - 1]
    for n, values in along.items():
        if not isinstance(values, (list, tuple)) or not values or not all(_is_number(v) for v in values):
            raise MkyError(f'{n} under along is {values!r}; write a list of numbers')
    groups = [('varied', ends), ('under along', along), ('set', fixed)]
    for i, (how, one) in enumerate(groups):
        for other, two in groups[i + 1:]:
            if both := {m.bases.get(n, n) for n in one} & {m.bases.get(n, n) for n in two}:
                raise MkyError(f"{', '.join(n for n in one if m.bases.get(n, n) in both)} is both {how} and {other}")
    if SCENARIO in {**ends, **along, **fixed}:
        raise MkyError('the claim names its own scenario, so the scenario cannot be varied or set')
    chosen = ((spec.get('scenarios') or {}).get(x.get('scenario') or (m.menu or [None])[0]) or {})
    for n in (*ends, *along):
        if n in (x.get('set') or {}):
            raise MkyError(f'the claim sets {n} itself, so varying it changes nothing; take it out of set in the claim')
        if n in chosen and x.get('minus') is None and x.get('when') is None and chosen.get('from') is None and chosen.get('until') is None and n not in names_in(parse(str(chosen[n]))):
            raise MkyError(f'the scenario of the claim gives {n} a value of its own, so varying it changes nothing; let the scenario read a second parameter, such as {n}: {n}_new, and vary that')
    cases = [dict(zip(along, c)) for c in itertools.product(*along.values())]
    runner.opening({**fixed, **cases[0], **{n: low for n, (low, _) in ends.items()}})      # a wrong name stops it before it starts
    searches = [(n, c) for c in cases for n in ends]
    done, due = 0, len(searches) * GRID

    def tick():
        nonlocal done
        done += 1
        if progress:
            progress(done, due)
    with _Workers(min(workers, due), (spec, files, [claim], fixed, until), tick) as crew:
        values = {n: [low + (high - low) * i / (GRID - 1) for i in range(GRID)] for n, (low, high) in ends.items()}
        got = iter(crew.do([('at', n, v, [0], c) for n, c in searches for v in values[n]]))
        seen = [[(v, next(got)[0]) for v in values[n]] for n, _ in searches]
        flips = []
        for i, tried in enumerate(seen):
            known = [(v, h) for v, h in tried if h is not None]
            flips += [(i, *((a, b) if h else (b, a))) for (a, h), (b, k) in zip(known, known[1:]) if h != k]
        due += len(flips) * HALVINGS
        found = crew.do([('between', 0, searches[i][0], good, bad, searches[i][1]) for i, good, bad in flips])
        last = crew.do([('lasts', 0, searches[i][0], tip, searches[i][1], (ends[searches[i][0]][1] - ends[searches[i][0]][0]) / 1000) for (i, *_), tip in zip(flips, found)])
        found = [{**tip, 'lasts': y} for tip, y in zip(found, last)]
    return [{'setting': n, 'along': c, 'tips': [f for (j, *_), f in zip(flips, found) if j == i], 'seen': seen[i]} for i, (n, c) in enumerate(searches)]


def fit(spec, free=None, match=None, cases=200, rounds=6, seeds=3, set=None, seed=1, until=None, files=None, progress=None, workers=1):
    """
    Find the settings that match what is known, and how sure that makes us of each. free is {name: (low, high)}; match is a list of
    {'measure': 'mean jobless', 'value': 0.06, 'give': 0.01}, where give is how far from the value it may be, and of {'path': 'infl', 'to': 'infl_data'},
    which compares two variables at every time, with misses as large as give or, without it, as large as they turn out. Left out, both come
    from the fit section of the spec. A model with random numbers runs with several seeds, and what luck does to a measure in one history is added to give.

    The first round draws cases at random, evenly over the ranges. Each later one draws near those that matched best so far, and every case
    counts in the end by its match and by how rarely its place was drawn (adaptive importance sampling: Cornuet, Marin, Mira and Robert 2012).
    Then the method is tested on its own runs: each of up to 100 of them plays the part of the data, and its settings are looked for.
    """
    import numpy as np
    from scipy.special import ndtr, ndtri
    m, fixed = Runner(spec, files).m, dict(set or {})
    free = m.fit['free'] if free is None else {n: _ends(n, v) for n, v in free.items()}
    match = m.fit['match'] if match is None else [m.target(x) for x in match]
    if not free or not match:
        raise MkyError('say which settings to find, with their ranges, and what they must match, under free and match in the fit section')
    for n in free:
        if n not in m.params and n not in m.states and n not in m.bases:
            raise MkyError(f'{n} is not a parameter or opening stock{near(n, [*m.params, *m.states])}')
        if {n, m.bases.get(n, n)} & {*fixed}:
            raise MkyError(f'{n} is both free and set')
    for name, v, least in (('cases', cases, 20), ('rounds', rounds, 1), ('seeds', seeds, 1), ('workers', workers, 1)):
        if not isinstance(v, int) or v < least:
            raise MkyError(f'{name} is {v!r}; write a whole number of {least} or more')
    chance = 'seed' in m.params and 'seed' not in fixed and 'seed' not in free
    runs = [*range(seeds)] if chance else [None]
    names, k = [*free], len(free)
    low, high = (np.array([free[n][i] for n in names]) for i in (0, 1))
    draw = np.random.default_rng(seed)
    points, drawn, found, done = np.empty((0, k)), [], [], 0

    def tick():
        nonlocal done
        done += 1
        if progress:
            progress(done, cases * rounds * len(runs))

    def density(x, centres, weights, wide):
        """How likely a round was to draw each x: part evenly, and part near the cases that matched, never outside the ranges."""
        near_ = np.zeros(len(x))
        inside = np.prod(ndtr((1 - centres) / wide) - ndtr(-centres / wide), axis=1)
        for c, w, i in zip(centres, weights, inside):
            near_ += w / i * np.exp(-0.5 * (((x - c) / wide) ** 2).sum(1))
        return 0.1 + 0.9 * near_ / np.prod(wide * math.sqrt(2 * math.pi))

    def usual(row):
        """Settle the number of every measure in a case over its seeds."""
        return np.mean(row, axis=0)

    def logs():
        """How well each case matches, as the log of a likelihood. What luck does is taken from the quarter of the cases that match best."""
        first = likely([r for r in found if r is not None])
        edge = np.quantile(first[np.isfinite(first)], 0.75) if np.isfinite(first).any() else 0.0
        return likely([r for r, v in zip(found, first) if v >= edge and r is not None])

    def likely(good):
        out = np.zeros(len(found))
        for j, x in enumerate(match):
            if 'path' in x:
                one = np.array([[math.nan] * 2 if r is None else usual(r)[j] for r in found])
                out += -one[:, 0] / (2 * float(x['give']) ** 2) if float(x.get('give') or 0) else -one[:, 1] / 2 * np.log(np.maximum(one[:, 0], 1e-300))
            else:
                luck = np.mean([np.var([r[i][j][0] for i in range(len(runs))], ddof=1) for r in good]) if len(runs) > 1 and good else 0.0
                exact = float(x.get('give') or 0) ** 2 + luck * (1 + 1 / len(runs))
                spread[j] = (math.sqrt(exact), math.sqrt(luck))
                if not exact:
                    raise MkyError(f"fit: {x['measure']} comes out the same in every run, so say how far from the value it may be, with give")
                out += np.array([math.nan if r is None else -0.5 * (usual(r)[j][0] - usual(r)[j][1]) ** 2 / exact for r in found])
        return np.where(np.isfinite(out), out, -np.inf)

    def shares(log, heat):
        finite = np.where(np.isfinite(log), heat * log, -np.inf) - np.log(np.mean(drawn, axis=0))
        w = np.exp(finite - finite.max())
        return w / w.sum()
    spread, mixes = {}, []
    with _Workers(min(workers, cases), (spec, files, [], fixed, until), tick) as crew:
        for turn in range(rounds):
            if not turn:
                new = (np.array([draw.permutation(cases) for _ in names]).T + draw.random((cases, k))) / cases          # one in every slice of each range
            else:
                log = logs()
                if not np.isfinite(log).any():
                    raise MkyError('no case gave a result; the model has no solution with these ranges')
                heat, enough = 1.0, max(2 * k, cases / 4)
                if 1 / (shares(log, 1.0) ** 2).sum() < enough:            # too few match for now, so ask for less at first
                    a, b = 0.0, 1.0
                    for _ in range(40):
                        heat = (a + b) / 2
                        a, b = (heat, b) if 1 / (shares(log, heat) ** 2).sum() >= enough else (a, heat)
                    heat = a
                w = shares(log, heat)
                middle = (w[:, None] * points).sum(0)
                size = np.sqrt((w[:, None] * (points - middle) ** 2).sum(0))
                wide = np.maximum(1.1 * size * (1 / (w ** 2).sum()) ** (-1 / (k + 4)), 1e-4)
                some = w > 1e-6 * w.max()
                mixes.append((points[some], w[some] / w[some].sum(), wide))
                centre = points[draw.choice(len(points), cases, p=w)]
                a, b = ndtr(-centre / wide), ndtr((1 - centre) / wide)
                new = np.clip(centre + wide * ndtri(a + (b - a) * draw.random((cases, k))), 0, 1)
                new = np.where(draw.random((cases, 1)) < 0.1, draw.random((cases, k)), new)
            drawn = [np.ones(len(points) + cases)] + [np.concatenate([old, density(new, *mix)]) if i < len(mixes) - 1 else density(np.vstack([points, new]), *mix)
                                                      for i, (old, mix) in enumerate(zip([*drawn[1:], None], mixes))]
            points = np.vstack([points, new])
            found += crew.do([('fits', dict(zip(names, map(float, low + (high - low) * x))), match, [int(v) for v in draw.integers(1, 10 ** 6, len(runs))] if chance else runs) for x in new])
    log = logs()
    if not np.isfinite(log).any():
        raise MkyError('no case gave a result; the model has no solution with these ranges')
    w, place = shares(log, 1.0), low + (high - low) * points

    def told(w):
        """The middle and the range of each setting that hold 68% of the weight."""
        out = []
        for i in range(k):
            order = np.argsort(place[:, i])
            out.append(np.interp([0.16, 0.5, 0.84], np.cumsum(w[order]) - w[order] / 2, place[order, i]))
        return np.array(out)
    ends, best = told(w), int(np.argmax(log))
    middle = (w[:, None] * points).sum(0)
    size = np.sqrt((w[:, None] * (points - middle) ** 2).sum(0))
    own = m.start()
    own.update({n: own[b] for n, b in m.bases.items()})
    tie = ((points - middle) * w[:, None]).T @ (points - middle) / np.maximum(np.outer(size, size), 1e-300)
    trial = {}
    if all('measure' in x for x in match):
        others = max(1, len(runs) - 1)
        exact = np.array([math.sqrt(float(x.get('give') or 0) ** 2 + spread[j][1] ** 2 * (1 + 1 / others)) for j, x in enumerate(match)])
        every = np.array([[[math.nan] * len(match)] * len(runs) if r is None else np.array(r)[:, :, 0] for r in found])
        picked = draw.choice(len(points), 100, p=w)
        inside, looked = [], []
        for i in picked:
            own_luck = int(draw.integers(len(runs)))        # the history of one seed plays the data, and the cases are judged by their other seeds
            rest = [s for s in range(len(runs)) if s != own_luck or len(runs) == 1]
            gap = -0.5 * (((every[:, rest].mean(1) - every[i, own_luck]) / exact) ** 2).sum(1)
            gap[i] = -np.inf
            there = told(shares(np.where(np.isfinite(gap), gap, -np.inf), 1.0))
            inside.append((there[:, 0] <= place[i]) & (place[i] <= there[:, 2]))
            looked.append(there[:, 1])
        trial = {n: float(np.mean([x[i] for x in inside])) for i, n in enumerate(names)}
    return {
        'settings': {n: {'own': float(fixed.get(n, own[n])), 'low': float(ends[i][0]), 'middle': float(ends[i][1]), 'high': float(ends[i][2]), 'best': float(place[best, i]),
                         'left': float(min(1.0, size[i] * math.sqrt(12))), 'range': free[n], **({'found': trial[n]} if trial else {})} for i, n in enumerate(names)},
        'matches': [{'what': f"{x['path']} against {x['to']}" if 'path' in x else str(x['measure']),
                     **({'miss': math.sqrt(usual(found[best])[j][0] / max(1, usual(found[best])[j][1]))} if 'path' in x else
                        {'wanted': float(usual(found[best])[j][1]), 'got': float(usual(found[best])[j][0]), 'give': float(spread[j][0]), 'luck': float(spread[j][1])})} for j, x in enumerate(match)],
        'together': sorted(({'pair': (names[i], names[j]), 'tie': float(tie[i, j])} for i in range(k) for j in range(i)), key=lambda x: -abs(x['tie'])),
        'count': float(1 / (w ** 2).sum()), 'failed': sum(r is None for r in found),
        'cases': [{'settings': dict(zip(names, map(float, x))), 'weight': float(v), 'values': None if r is None else [float(usual(r)[j][0]) for j in range(len(match))]} for x, v, r in zip(place, w, found)]}


def baseline(spec, steady, free, targets=None, set=None, files=None):
    """
    Work out a baseline at rest. free lists the parameters and opening stocks that may change; the others stay as they are. They are
    solved for so that nothing in steady moves at the start, and everything in targets, {name: value}, opens at its value. Both take names
    and formulas such as 'Dep / Y'; in an economy that grows, steady holds ratios and rates. set changes settings first, such as a shock to 0. Returns {values, drift, spec}: what to
    write for each free name, the largest move of each steady variable over the whole run as a share of its opening value, and the changed spec.
    """
    runner = Runner(spec, files)
    m, targets = runner.m, dict(targets or {})
    steady, free = ([x] if isinstance(x, str) else list(x) for x in (steady, free))
    if m.stepped:
        raise MkyError('baseline needs a model in continuous time')
    if not steady or not free:
        raise MkyError("say what must hold still and what may change, such as steady=['debt_ratio', 'emp'], free=['payout', 'inv_0']")

    def known(n):
        if n not in m.info or n in m.whole:
            raise MkyError(f'{n} is not a variable of the model{near(n, m.info)}')
        return ('var', n)
    asked = {n: substitute(parse(n), known) for n in (*steady, *targets)}
    for n, v in targets.items():
        if not _is_number(v) or not math.isfinite(float(v)):
            raise MkyError(f'the target of {n} is {v!r}; write a number')
    inside = {n: m.bases.get(n, n) for n in free}
    for n in free:
        if n in m.worked_out:
            raise MkyError(f'{n} is worked out from the rest of its table, so it cannot be free; free another of its stocks')
        if n in (set or {}):
            raise MkyError(f'{n} is both free and set')
    begin = runner.opening({**(set or {}), **({SCENARIO: 0} if m.menu else {})})
    runner.check_names({k: begin.get(k, 0) for k in inside.values()})
    if len(free) > len(steady) + len(targets):
        raise MkyError(f'{len(free)} settings are free, but only {len(steady) + len(targets)} things are asked of them; free fewer, or add to steady or targets')
    slopes = {n: runner._without_diff(runner._slope(asked[n])) for n in steady}

    def opened(values):
        env = {**begin, **dict(zip(inside.values(), map(float, values)))}
        fixed = {*inside.values(), *(set or {})}
        env.update({n: env[v] for n, v in m.states.items() if isinstance(v, str) and n not in fixed})
        runner.follow(env, fixed)
        return runner._fill(runner._fill(env, runner.constant, runner.idle), runner.varying, runner.idle)

    def gaps(values):
        env = opened(values)
        return [*(evaluate(a, env) / (abs(evaluate(asked[n], env)) or 1) for n, a in slopes.items()), *((evaluate(asked[n], env) - float(v)) / (abs(float(v)) or 1) for n, v in targets.items())]
    from scipy.optimize import least_squares
    import numpy
    first = [begin[k] for k in inside.values()]
    size = [abs(v) or 1 for v in first]
    try:
        found = least_squares(gaps, first, x_scale=size, xtol=1e-14, ftol=1e-14, gtol=1e-14, max_nfev=500)
    except ValueError as e:
        raise MkyError(f'no baseline found from these opening values: {e}') from None
    left = dict(zip([*(f'{n} still moves by {{:.2g}} of its size per unit of time' for n in steady), *(f'{n} is off its target by {{:.2%}}' for n in targets)], map(abs, found.fun.tolist())))
    if max(left.values()) > 1e-7:
        raise MkyError('no baseline found with these free. At the closest, ' + ', '.join(k.format(v) for k, v in sorted(left.items(), key=lambda x: -x[1])[:3] if v > 1e-7) + '. Free something that acts on it, or ask for less')
    _, sizes, ways = numpy.linalg.svd(found.jac * size)
    if sizes[-1] < 1e-7 * sizes[0]:
        loose = [n for n, v in zip(free, ways[-1]) if abs(v) > 0.05]
        raise MkyError(f"many baselines fit: {' and '.join(loose)} can still change without anything asked for changing. Take one out of free, or add a target")
    values = {n: float(f'{v:.10g}') for n, v in zip(free, found.x)}
    new = {**spec}
    for section, main in (('parameters', 'default'), ('state_variables', 'initial')):
        given = {**{n: v for n, v in (set or {}).items() if n != SCENARIO}, **values}
        given = {n[:-5] if n in m.bases.values() else n: v for n, v in given.items()}
        new[section] = {n: {**d, main: given[n]} if n in given else d for n, d in entries(section, spec)}
    result = Runner(new, files).run()
    paths = {n: [evaluate(asked[n], {k: v[i] for k, v in result.items()}) for i in range(len(result['t']))] for n in steady}
    return {'values': values, 'drift': {n: max(abs(v - x[0]) for v in x) / (abs(x[0]) or 1) for n, x in paths.items()}, 'spec': new}


MEASURES = {
    'first': lambda t, x: x[0], 'last': lambda t, x: x[-1], 'min': lambda t, x: min(x), 'max': lambda t, x: max(x),
    'change': lambda t, x: x[-1] - x[0], 'growth': lambda t, x: x[-1] / x[0] - 1,
    'mean': lambda t, x: sum((b - a) * (p + q) / 2 for a, b, p, q in zip(t, t[1:], x, x[1:])) / (t[-1] - t[0]),
    'swing': lambda t, x: max(x) - min(x), 'when_min': lambda t, x: t[x.index(min(x))], 'when_max': lambda t, x: t[x.index(max(x))],
    'sd': lambda t, x: statistics.pstdev(x), 'persistence': lambda t, x: _with_next(x)}


def _with_next(x):
    """How closely each value follows the one before it, from -1 to 1."""
    middle = statistics.fmean(x)
    spread = math.fsum((v - middle) ** 2 for v in x)
    return math.fsum((a - middle) * (b - middle) for a, b in zip(x, x[1:])) / spread if spread else 0.0


def measured(what, known=None, params=(), start=-math.inf, end=math.inf):
    """
    A measure taken apart: 'swing Y from 60 to 80' is swing, Y, 60 and 80, and 'at 10 Y' is at, Y, 10 and 10. A time is a number or
    the name of a parameter. What is known in advance is checked: the variables, the parameters, and when the run starts and ends.
    """
    found = re.fullmatch(r'(?:at\s+(\S+)|(\w+))\s+(\w+)(?:\s+from\s+(\S+))?(?:\s+to\s+(\S+))?', str(what).strip())
    if not found or not found[1] and found[2] not in MEASURES or found[1] and (found[4] or found[5]):
        raise MkyError(f"cannot measure {what!r}; write one of {', '.join(MEASURES)} and a variable, or 'at 10 Y'. For part of a run, add its times: 'swing Y from 60 to 80'")
    at, kind, of, a, b = found.groups()
    if known is not None and of not in known:
        raise MkyError(f'measure {what!r}: {of} is not in the model{near(of, known)}')
    times = [at, at] if at else [a, b]
    for i, x in enumerate(times):
        if x is not None and _is_number(x):
            times[i] = x = float(x)
            if not start <= x <= end:
                raise MkyError(f'measure {what!r}: the run covers t = {start:g} to {end:g}')
        elif x is not None and x not in params:
            raise MkyError(f'measure {what!r}: {x} is not a time; write a number or the name of a parameter{near(x, params)}')
    if not at and all(isinstance(x, float) for x in times) and times[0] >= times[1]:
        raise MkyError(f'measure {what!r} ends before it starts')
    return 'at' if at else kind, of, *times


def value_at(t, x, when):
    """The value at a time, on the straight line between the two reported times round it."""
    i = next(i for i, v in enumerate(t) if v >= when)
    return x[i] if t[i] == when else x[i - 1] + (x[i] - x[i - 1]) * (when - t[i - 1]) / (t[i] - t[i - 1])


def measure(result, what):
    """One number from a run: 'min emp', 'last Y', 'when_max debt', 'at 10 Y' for the value at t = 10, or 'swing Y from 60' for what comes after t = 60."""
    t = result['t']
    kind, of, *times = measured(what, result, result)
    a, b = (end if x is None else x if isinstance(x, float) else result[x][0] for x, end in zip(times, (t[0], t[-1])))
    if not t[0] <= a <= b <= t[-1] or a == b and kind != 'at' and times != [None, None]:
        raise MkyError(f'measure {what!r}: it looks at t = {a:g} to {b:g}, and the run covers t = {t[0]:g} to {t[-1]:g}')
    x = result[of]
    if kind == 'at':
        return value_at(t, x, a)
    if times != [None, None]:
        inside = [i for i, v in enumerate(t) if a < v < b]
        t, x = [a, *(t[i] for i in inside), b], [value_at(t, x, a), *(x[i] for i in inside), value_at(t, x, b)]
    if any(v != v for v in x) and kind not in ('first', 'last'):
        return math.nan
    try:
        return MEASURES[kind](t, x)
    except ZeroDivisionError:
        raise MkyError(f'measure {what!r}: {of} starts at 0') from None


# ── How a variable behaves ──────────────────────────────────────────────────

WAYS = ('settles straight', 'overshoots', 'shrinking swings')
SHAPES = {'settles': (*WAYS, 'at rest'), **{s: (s,) for s in (*WAYS, 'steady swings', 'irregular', 'steady growth', 'runs away', 'growing swings')}}
ANY = {s for kinds in SHAPES.values() for s in kinds} - {'at rest'}
CLOSE = 0.05                # at rest when what is still to come is at most this share of the whole movement
PAST = 0.01                 # passes its resting place when it goes this share of the whole movement beyond it
EVEN = 0.03                 # speeds in two quarters of a path that differ by less than this are the same
WILD = {'runs away', 'growing swings'}                  # goes beyond every limit, sooner or later
LEVEL = 0.01                # swings that change by less than this from one to the next are the same size


def _value_at(t, x, when):
    i = min(max(bisect.bisect_left(t, when), 1), len(t) - 1)
    return x[i - 1] + (x[i] - x[i - 1]) * (when - t[i - 1]) / (t[i] - t[i - 1])


def turns(t, x, least, smooth=True):
    """The highs and lows of a path as [(time, value)], leaving out moves smaller than least. smooth finds a peak between two reported times."""
    out, way, k = [], 0, 0
    for i in range(1, len(x)):
        if not way:
            if abs(x[i] - x[0]) > least:
                way, k = 1 if x[i] > x[0] else -1, i
        elif (x[i] - x[k]) * way > 0:
            k = i
        elif (x[k] - x[i]) * way > least:
            out.append(k)
            way, k = -way, i
    if not smooth:
        return [(t[k], x[k]) for k in out]
    fine = []
    for k in out:                                       # the top of the parabola through three points
        a, b, u, v = t[k - 1] - t[k], t[k + 1] - t[k], x[k - 1] - x[k], x[k + 1] - x[k]
        bend = (u / a - v / b) / (a - b)
        slope = u / a - bend * a
        off = min(max(-slope / (2 * bend), a / 2), b / 2) if bend else 0.0
        fine.append((t[k] + off, x[k] + slope * off + bend * off * off))
    return fine


def _quarters(t, x):
    """How far a path moves in each quarter of its time, towards where it ends."""
    ends = [_value_at(t, x, t[0] + (t[-1] - t[0]) * k / 4) for k in range(5)]
    way = 1 if ends[-1] >= ends[0] else -1
    return way, [(b - a) * way for a, b in zip(ends, ends[1:])]


def _to_come(t, x, size):
    """(how far a path that keeps slowing down still has to go, the time it takes to come close), or None if it does not keep slowing down."""
    way, d = _quarters(t, x)
    if max(map(abs, d[2:])) <= 1e-4 * size:
        return 0.0, t[-1]
    if min(d[1:]) <= 0 or not (d[2] < (1 - EVEN) * d[1] and d[3] < (1 - EVEN) * d[2]):
        return None
    keep = max(d[2] / d[1], d[3] / d[2])
    left = d[3] * keep / (1 - keep)
    wait = max(0.0, math.log(max(left, 1e-300) / (CLOSE * size)) / -math.log(keep)) * (t[-1] - t[0]) / 4
    return way * left, t[-1] + wait


def _per_time(share, long):
    """A move given as a share of the size it ends at, as a rate of growth."""
    return (-math.log1p(-share) if share < 0.999 else share) / long


def _fed_itself(t, x, rate):
    """Whether a pace that is now constant rose to that because the variable itself had grown: x = 100 + exp(t), but not x = 100 exp(t)."""
    size = [*itertools.accumulate((abs(x[0]) + abs(v - x[0]) for v in x), max)]
    paces = [_per_time(abs(b - a) / (s or 1), v - u) for a, b, s, u, v in zip(x, x[1:], size[1:], t, t[1:])]
    first = next((i for i, s in enumerate(size) if s >= (1 + PAST) * size[0] and i), 1)
    half = next((s for s, p in zip(size[1:], paces) if p >= rate / 2), size[0])
    return statistics.fmean(paces[:first]) <= rate / 2 and half >= 1.1 * size[0] > 0


def _growth(t, x, whole):
    """(the shapes a path that no longer turns can have, why) from its speed, and from its pace: the speed as a share of its size."""
    _, d = _quarters(t, x)
    long = (t[-1] - t[0]) / 4
    if min(d[1:]) <= 0:
        return ANY, 'does not move one way for long enough'
    pace = [_per_time(max(v, 0) / (abs(x[0]) + abs(sum(d[:k + 1])) or 1), long) for k, v in enumerate(d)]
    up = [math.log(b / a) for a, b in zip(d[1:], d[2:])]
    rises, slowest = [b / a for a, b in zip(pace[1:], pace[2:])], min(p for p in pace if p > 0)
    if max(map(abs, up)) <= EVEN and d[0] <= 2 * d[-1]:
        return {'steady growth'}, f'moves {d[-1] / long:.3g} per unit of time, at an even speed'
    if max(up) < -EVEN or d[0] > 2 * d[-1]:
        return ANY, 'is slowing down but still has far to go'
    if min(up) > EVEN and min(rises) > 0.95 and max(rises) > 1.05:
        told = f'its pace has gone from {slowest:.2g} to {pace[-1]:.2g} of its size per unit of time'
        sure = up[1] >= 0.7 * up[0] and pace[-1] >= 2 * slowest
        return ({'runs away'}, f'speeds up: {told}') if sure else (ANY, f'is speeding up, but not yet by much: {told}')
    if min(up) > EVEN and max(rises) <= 1.05 and _fed_itself(*whole, pace[-1]):
        return {'runs away'}, f'has sped up from near rest to {pace[-1]:.2g} of its size per unit of time'
    if min(up) > EVEN and pace[-1] > 1.05 * pace[0] and rises[-1] > 1.01:
        return ANY, 'is speeding up, but its pace does not yet show whether that goes on'
    if min(pace) >= 0.8 * max(pace):
        return {'steady growth'}, f'grows by about {pace[-1]:.2g} of its size per unit of time, without speeding up'
    return ANY, 'has no even pace yet'


def shape(t, x, smooth=True, stopped=False, coarse=True):
    """
    What a path does in the long run, judged from its numbers: {found, open, why, until, every}. found holds the shapes it has shown.
    If that cannot be told yet, found is empty, open holds the shapes still possible and until says how long to run. every is
    given when the path should be reported more finely before it is judged, unless coarse is false. stopped: the run ended there because
    something grew without limit. A shape counts only if the path without the last fifth of its movement does not show another one.
    """
    now = _shape(t, x, smooth, stopped, coarse)
    if stopped or not now['found'] or now['found'] == {'at rest'}:
        return now
    first = next(i for i, v in enumerate(x) if abs(v - x[0]) > PAST * (max(x) - min(x)))
    cut = first + (len(t) - first) * 4 // 5
    before = _shape(t[:cut], x[:cut], smooth, coarse=False) if cut - first > 8 else now
    if not before['found'] or before['found'] & {*now['found'], 'at rest'}:
        return now
    until, both = t[-1] + (t[-1] - t[0]) / 2, now['found'] | before['found']
    return {'found': set(), 'open': both, 'until': float(f'{until:.3g}') if smooth else math.ceil(until), 'every': None,
            'why': f"is on the edge between {' and '.join(sorted(both))}: until t = {t[cut - 1]:.4g} it {before['why']}, and now it {now['why']}"}


def _shape(t, x, smooth=True, stopped=False, coarse=True):
    """What shape says of a path, without looking back."""
    def told(shapes, why, until=None, every=None):
        sure = len(shapes) == 1 or stopped
        if until is not None:
            until = min(max(until, end + 0.1 * (end - whole[0][0])), end + 2 * (end - whole[0][0]))
            unit = 10 ** (math.floor(math.log10(abs(until) or 1)) - 1)
            until = float(f'{math.ceil(until / unit - 1e-9) * unit:.6g}') if smooth else math.ceil(max(until, end + 1))
        return {'found': {*shapes} if sure else set(), 'open': set() if sure else {*shapes}, 'why': why, 'until': None if sure else until, 'every': every}

    whole, end = (t, x), t[-1]
    if stopped:
        half = next(i for i, v in enumerate(t) if v >= (t[0] + t[-1]) / 2)
        usual = max(map(abs, x[:half + 1]))
        gone = next((i for i, v in enumerate(x) if abs(v) > 10 * usual), None)
        if abs(x[-1]) > 100 * usual:
            before = shape(t[:gone + 1], x[:gone + 1], smooth, coarse=False) if gone > 8 else {'found': (), 'open': (), 'why': ''}
            swung = 'growing swings' in before['found']
            return told({'runs away'} | ({'growing swings'} if swung else set()), 'grows without limit' + f" after swinging: {before['why']}" * swung)
        now = shape(t, x, smooth, coarse=False)
        return told(now['found'] & {'runs away', 'growing swings'}, now['why'])
    span, top = max(x) - min(x), max(map(abs, x))
    if span <= 1e-6 * top:
        return told({'at rest'}, 'does not move')
    first = next(i for i, v in enumerate(x) if abs(v - x[0]) > PAST * span) - 1
    t, x = t[first:], x[first:]
    if smooth and coarse and len(t) < 20:
        return told(ANY, 'moves too fast to be judged', end, (end - t[0]) / 40)
    if len(t) < 9:
        return told(ANY, f'has moved for only {len(t) - 1} {"steps" if smooth else "periods"}', t[-1] + 12 * (t[-1] - t[-2]))
    now = x[-1]
    for fine in (smooth, True):
        ends = turns(t, x, max(1e-4 * span, 1e-7 * top), fine)
        marks = [(t[0], x[0]), *ends]
        sizes = [abs(b - a) for (_, a), (_, b) in zip(marks, marks[1:])]      # the first is only from the start to the first turn
        swings, gaps = sizes[1:], [b - a for (a, _), (b, _) in zip(ends, ends[1:])] or [max(u - t[0], end - u) for u, _ in ends]
        gap = statistics.median(gaps) if gaps else 0
        if smooth or gap < 4:                           # with four periods to a swing, its peak can be found between two of them
            break
    if smooth and coarse and len(ends) > 1 and gap < 12 * (t[2] - t[1]):
        return told(ANY, 'swings too fast to be judged', end, gap / 24)
    last = bisect.bisect_left(t, marks[-1][0])
    tail = ([marks[-1][0]] + t[last + 1:], [marks[-1][1]] + x[last + 1:]) if ends else (t, x)
    moved = abs(now - marks[-1][1])

    # at rest, or as good as
    calm = _to_come(*tail, span) if len(tail[0]) > 8 else None
    left, rest, unsure = (abs(calm[0]), now + calm[0], 0.3) if calm else (math.inf, now, 1)       # unsure: how far rest can be out, as a share of left
    if left > CLOSE * span and len(swings) > 1 and moved <= 1.05 * sizes[-1]:
        keep = max(b / a for a, b in list(zip(sizes, sizes[1:]))[-2:])
        if keep < 1 - EVEN and keep * sizes[-1] <= CLOSE * span:
            left, rest, unsure = keep * sizes[-1], marks[-1][1] + (marks[-2][1] - marks[-1][1]) * keep / (1 + keep), 1
    if left <= CLOSE * span:
        def way(at):
            sides = [1 if v > at else -1 for _, v in marks if abs(v - at) > PAST * span]
            return WAYS[min(sum(a != b for a, b in zip(sides, sides[1:])), 2)]
        ways = {way(rest + k * unsure * left) for k in (-1, 0, 1)}
        there = max((u for u, v in zip(t, x) if abs(v - rest) > CLOSE * span), default=t[0])
        fine = (there - t[0]) / 80 if smooth and coarse and there - t[0] < 40 * (t[2] - t[1]) else None
        how = ('without passing it', 'after passing it once', 'after passing it more than once')[WAYS.index(*ways)] if len(ways) == 1 else 'but how it gets there cannot be told yet'
        return told(ways, f'comes to rest near {rest:.4g} {how}', end + max(gap, (end - t[0]) / 2), fine)

    # swings that carry a trend are judged by the trend
    count = max(min(len(swings), 4), -(-len(swings) // 2))          # the later half, at least four
    turning = ANY if abs(now - x[0]) >= span / 2 else ANY - {'steady growth', 'runs away'}
    if len(swings) >= 5:
        middle = [((a + c) / 2, (b + d) / 2) for (a, b), (c, d) in zip(ends, ends[1:])]
        if abs(middle[-1][1] - middle[-count][1]) > max(swings[-count:]) and abs(middle[-1][1] - middle[0][1]) > 2 * max(swings):
            got, why = _growth(*zip(*middle), whole)
            return told(got, f'{why}, with swings round that', end + 4 * gap)
    if not ends or moved > 3 * max(sizes[-4:]) or len(ends) > 1 and end - ends[-1][0] > 3 * gap:
        got, why = _growth(*tail, whole)
        before = [v for _, v in marks]
        if ends and max(now - max(before), min(before) - now) < max(before) - min(before):
            got, why = ANY, 'has turned, and has not gone far beyond where it was before'
        return told(got, why, calm[1] * 1.05 if calm else end + (end - tail[0][0]))
    if len(swings) < 4:
        return told(turning if len(swings) > 1 else ANY, f"has turned only {('once', 'twice', '3 times', '4 times')[len(swings)]}", ends[-1][0] + 1.1 * (4 - len(swings)) * gap)

    # swings about a level
    rough = 0.002 if smooth else 0.0 if gap == 1 else 0.01 if gap >= 4 else 1 - math.cos(math.pi / 2 / gap)     # how far a peak can be out
    logs = [math.log(v) for v in swings[-count:]]
    steps, change = [b - a for a, b in zip(logs, logs[1:])], logs[-1] - logs[0]
    each = math.exp(change / (count - 1)) - 1
    size = max(swings[-count:])
    many = f"makes {len(swings)} swings, the last {count} "
    for p in range(1, max(2, count // 3 + 1)):          # swings that repeat after every one, two or more highs
        same = zip(ends[-count - 1:], ends[2 * p - count - 1:])
        drift = logs[-1] - logs[-1 - 2 * p * ((count - 1) // (2 * p))]
        apart = max(abs(b - a) for (_, a), (_, b) in same) / size
        if apart <= 0.02 + 2 * rough and abs(drift) <= min(LEVEL * (count - 1), 0.1) + 2 * rough:
            if apart > 0.04:                            # as far as whole periods can show
                return told({'steady swings', 'irregular'}, f'{many}about the same size, but with too few periods in each to tell more', end + 2 * len(swings) * gap)
            return told({'steady swings'}, f'{many}' + (f'of the same size, about {swings[-1]:.3g}' if p == 1 else f'in a pattern that repeats after every {2 * p}'))
    for way, name, word in ((1, 'growing swings', 'larger'), (-1, 'shrinking swings', 'smaller')):
        if min(s * way for s in steps) > -2 * rough and change * way > LEVEL * (count - 1) + 2 * rough:
            if steps[-1] * way < 0.5 * steps[0] * way:
                return told({name, 'steady swings'}, f'{many}each {word} than the one before, but by less and less', end + 4 * gap)
            return told({name}, f'{many}each about {abs(each):.1%} {word} than the one before')
    if len(swings) < 12:
        return told(turning, f'makes {len(swings)} swings of uneven size', end + (13 - len(swings)) * gap)
    middle = (t[0] + end) / 2
    one, two = (max(v) - min(v) for v in ([v for u, v in zip(t, x) if u <= middle], [v for u, v in zip(t, x) if u >= middle]))
    if two > 2 * one or two < one / 2:
        return told({'growing swings' if two > one else 'shrinking swings'}, f'makes {len(swings)} swings of uneven size, that reach {two / one:.2g} times as far in the second half')
    if two > 1.25 * one or two < 0.8 * one:
        return told({'irregular', 'growing swings' if two > one else 'shrinking swings'}, f'makes {len(swings)} swings of uneven size, whose reach still changes', end + (end - t[0]))
    return told({'irregular'}, f'makes {len(swings)} swings of uneven size between {min(x):.4g} and {max(x):.4g}, with no pattern that repeats')


def sweep(spec, vary, measures=None, until=None, every=None, files=None, progress=None, seeds=None, workers=1):
    """
    Run a model once per case. vary is {name: [values]} for every combination, or a list of {name: value} for
    exact cases. Returns one dict per case: its settings, then its measures (see measure), or 'error' and the
    reason if that case has no solution. seeds runs every case with seed 1 up to this number: each measure is then the average, and
    'sd of' it says how far one run is from another by luck alone. progress(done, total) is called after each run. workers is how many
    processes share the work.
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
        measured(w, ['t', *m.info], m.dates(), m.sim['t0'], m.sim['tmax'] if until is None else until)
    for name, v in (('seeds', 1 if seeds is None else seeds), ('workers', workers)):
        if not isinstance(v, int) or v < 1:
            raise MkyError(f'{name} is {v!r}; write a whole number of 1 or more')
    if seeds and ('seed' not in m.params or any('seed' in c for c in cases)):
        raise MkyError('seeds repeats each case with other random numbers, ' + ('so seed cannot be varied as well' if 'seed' in m.params else 'and this model has none'))
    runs, done = [{**c, 'seed': k} for c in cases for k in range(1, seeds + 1)] if seeds else cases, 0

    def tick():
        nonlocal done
        done += 1
        if progress:
            progress(done, len(runs))
    with _Workers(min(workers, len(runs)) or 1, (spec, files, [], {}, until), tick) as crew:
        found = crew.do([('sweeps', c, measures, every) for c in runs])
    if not seeds:
        return [{**c, **row} for c, row in zip(cases, found)]
    out = []
    for i, c in enumerate(cases):
        rows = found[i * seeds:(i + 1) * seeds]
        bad = next((row for row in rows if 'error' in row), None)
        out.append({**c, **(bad or {k: v for w in measures for k, v in ((w, statistics.fmean(row[w] for row in rows)), (f'sd of {w}', statistics.stdev(row[w] for row in rows) if seeds > 1 else 0.0))})})
    return out


def distribution(spec, names, at=None, set=None, only=None, until=None, files=None):
    """
    The number of every agent for each of these names: {which run and when: {name: [one for each agent]}}. at lists the times, the start and
    the end if left out. only names scenarios to run, all of them if it is an empty list. A stock has its opening balance in a discrete model.
    """
    runner, names = Runner(spec, files), [names] if isinstance(names, str) else list(names)
    m = runner.m
    agents = [n for n in m.info if n in m.whole and 'series' not in m.params.get(n, {})]
    for n in names:
        if n not in agents:
            raise MkyError(f'{n} has no number for each agent{near(n, agents)}')
    runner.keep = {*names}
    if only is not None and not m.menu:
        raise MkyError('this model names no scenarios')
    out = {}
    for who in [None] if only is None else only or m.menu:
        result = runner.run({**(set or {}), **({SCENARIO: who} if who else {})}, until)
        t = result['t']
        for when in [t[0], t[-1]] if at is None else at:
            if not t[0] <= when <= t[-1]:
                raise MkyError(f'{when:g} is outside the run, which goes from {t[0]:g} to {t[-1]:g}')
            k = bisect.bisect_right(t, when + 1e-9) - 1
            out[', '.join([who] * bool(who) + [f'{m.sim.get("time_unit") or "t"} {t[k]:g}'])] = {n: result[n][k].ravel().tolist() for n in names}
    return out


def inequality(values):
    """What a distribution looks like in a few numbers. The shares and the Gini are left out if someone has less than nothing."""
    import numpy as np
    x = np.sort(np.asarray(values, float))
    n, total_ = len(x), x.sum()
    out = {'mean': x.mean(), **{f'{100 * p:g}% have less than': np.quantile(x, p) for p in (.1, .5, .9, .99)}, 'most': x[-1]}
    if x[0] >= 0 and total_ > 0:
        out.update({'top 10% hold': x[n - max(1, round(n / 10)):].sum() / total_, 'top 1% hold': x[n - max(1, round(n / 100)):].sum() / total_,
                    'gini': 2 * (np.arange(1, n + 1) * x).sum() / (n * total_) - (n + 1) / n})
    return {k: float(v) for k, v in out.items()}


def plotted(plots, name='Curves', description=''):
    """
    A .mky with plots of numbers you already have, such as a distribution or a sweep. Minsky draws them when it opens the file; there is nothing to
    run. plots is a list of {'title': ..., 'lines': {label: (xs, ys)}}, with xlabel, ylabel and description if you like. Returns the text.
    """
    params, widgets = {}, []
    for i, p in enumerate(plots, 1):
        pens = []
        for k, (label, line) in enumerate(p['lines'].items(), 1):
            xs, ys, style = (*line, {})[:3]
            points = {number(float(x)): float(y) for x, y in zip(xs, ys) if y is not None and math.isfinite(y)}
            if len(points) < 2:
                raise MkyError(f"{p['title']}: the line {label!r} needs two points or more")
            n = f'line_{i}_{k}'
            params[n] = {'series': points, 'along': p.get('xlabel') or 'x', 'short_description': label}
            pens.append({'variable': n, 'label': label, **style})
        if not 0 < len(pens) <= PER_SIDE:
            raise MkyError(f"{p['title']} has {len(pens)} lines; a plot takes 1 to {PER_SIDE}")
        widgets.append({'title': p['title'], 'ports': {'y_left': pens}, 'options': {'legend': 'outside', **{k: p[k] for k in ('xlabel', 'ylabel') if p.get(k)}},
                        **({'description': p['description']} if p.get('description') else {})})
    return build({'name': name, 'type': 'continuous', **({'description': description} if description else {}), 'parameters': params, 'minsky_plots': {'widgets': widgets},
                  'canvas': {'start_here': ['The plots show results worked out before. There is nothing to run.', 'To see one large, double-click it.']}})


def distribution_curves(found, name='Distribution'):
    """What distribution returns, as plots for Minsky: how many agents have how much, and what share of the whole the poorest hold."""
    import numpy as np
    plots = []
    for n in next(iter(found.values())):
        rows = {who: np.sort(np.asarray(x[n], float)) for who, x in found.items()}
        every = np.concatenate([*rows.values()])
        low, high = every.min(), np.quantile(every, .99)
        if high <= low:
            high = low + 1
        edges = np.linspace(low, high, 31)
        plots.append({'title': f'How {n} is spread', 'xlabel': n, 'ylabel': 'share of agents', 'description': 'Agents in each of 30 equal steps. The top 1% of all are further right.',
                      'lines': {who: ((edges[1:] + edges[:-1]) / 2, np.histogram(x, edges)[0] / len(x)) for who, x in rows.items()}})
        at = np.linspace(0, 1, 101)
        if every.min() >= 0 and all(x.sum() > 0 for x in rows.values()):
            plots.append({'title': f'Who holds {n}', 'xlabel': 'share of agents, poorest first', 'ylabel': 'share of the whole', 'description': 'The more a line sags, the less equal. A straight line means that all have the same.',
                          'lines': {who: (at, np.interp(at, np.linspace(0, 1, len(x) + 1), np.concatenate([[0], np.cumsum(x) / x.sum()]))) for who, x in rows.items()}})
        else:
            plots.append({'title': f'{n} from low to high', 'xlabel': 'share of agents', 'ylabel': n, 'description': 'The value that each share of the agents do not go above.',
                          'lines': {who: (at, np.quantile(x, at)) for who, x in rows.items()}})
    return plotted(plots, name)


def sweep_curves(rows, vary, name='Sweep'):
    """What sweep returns, as plots for Minsky: one for each measure, along the first setting varied, with a line for each combination of the others.
    If there are no others, dotted lines show how far luck alone moves a run, one standard deviation either way."""
    across, *others = vary
    good = [row for row in rows if 'error' not in row and _is_number(row[across])]
    shown = [w for w in (good[0] if good else {}) if w not in vary and not w.startswith('sd of ')]
    plots = []
    for w in shown:
        groups = {}
        for row in good:
            groups.setdefault(', '.join(f'{k} {row[k]:g}' if _is_number(row[k]) else str(row[k]) for k in others), []).append(row)
        lines = {}
        for (label, part), colour in zip(groups.items(), itertools.cycle(PALETTE)):
            part, colour = sorted(part, key=lambda row: float(row[across])), hex_colour(colour)
            xs = [row[across] for row in part]
            lines[label or w] = xs, [row[w] for row in part], {'color': colour}
            if f'sd of {w}' in part[0] and len(groups) == 1:
                for sign, word in ((1, 'plus'), (-1, 'minus')):
                    lines[f'{label or w}, {word} one sd'] = xs, [row[w] + sign * row[f'sd of {w}'] for row in part], {'color': colour, 'dash': 'dot'}
        pieces = [dict(list(lines.items())[k:k + PER_SIDE]) for k in range(0, len(lines), PER_SIDE)]
        plots += [{'title': w + (f' ({k} of {len(pieces)})' if len(pieces) > 1 else ''), 'xlabel': across, 'ylabel': w, 'lines': piece} for k, piece in enumerate(pieces, 1)]
    if not plots:
        raise MkyError('no case gave a result to draw')
    return plotted(plots, name)


# ── Weighing loops ──────────────────────────────────────────────────────────
# Three measures of how much a loop matters. Cut: hold one of its links still and run again. Follow: multiply the effects round it
# at each moment, as in Loops that Matter (Schoenberg, Davidsen and Eberlein 2020, with the flows of the 2023 revision). Modes: how
# the growth rate and the swings of the model, made linear at each moment, move when the loop is a little stronger.

def cycles(feeds, most=20000):
    """Every loop of a graph {name: the names it feeds}, once each, starting from its earliest name."""
    place, out = {n: i for i, n in enumerate(feeds)}, []
    comes = {n: [a for a in feeds if n in feeds[a]] for n in feeds}
    for group in _groups(feeds):
        for s in sorted(group, key=place.get):
            back, todo = {s}, [s]                       # what can still get back to s
            while todo:
                for a in comes[todo.pop()]:
                    if a in group and place[a] > place[s] and a not in back:
                        back.add(a)
                        todo.append(a)
            path, ways = [s], [iter(feeds[s])]
            while ways:
                b = next(ways[-1], None)
                if b is None:
                    ways.pop()
                    path.pop()
                elif b == s:
                    out.append([*path])
                    if len(out) > most:
                        raise MkyError(f'this model has more than {most:,} loops, too many to weigh one by one')
                elif b in back and b not in path:
                    path.append(b)
                    ways.append(iter(feeds[b]))
    return out


def links_of(loop):
    """The links of a loop."""
    return [*zip(loop, loop[1:] + loop[:1])]


class Weigher:
    """The loops drawn for a model, ready to be weighed with different settings."""

    def __init__(self, spec, files=None, result=None):
        self.r = r = Runner(spec, files)
        self.m = m = r.m
        if m.stepped:
            raise MkyError('loops can be weighed in continuous time only')
        if not m.loops:
            raise MkyError('there are no loops to weigh')
        self.body = {**dict(zip(r.names, r.rates)), **{n: m.eqs[n] for n in r.moving}}
        self.links = [(a, b) for b, f in self.body.items() for a in dict.fromkeys(names_in(f)) if a in self.body]
        self.every = cycles({n: [b for a, b in self.links if a == n] for n in self.body})
        rounds = [{*links_of(x)} for x in self.every]
        self.drawn = [next(i for i, x in enumerate(rounds) if x == {*links_of(loop)}) for loop, _ in m.loops]
        self.cuts, self.family = [], []
        for i in self.drawn:                            # the link that takes fewest others with it, drawn ones above all, and then the ones most like it
            with_it = {link: [j for j, x in enumerate(rounds) if link in x] for link in links_of(self.every[i])}
            alike = lambda k: sum(len(rounds[i] & rounds[j]) for j in with_it[k])
            link = min(with_it, key=lambda k: (sum(j in self.drawn for j in with_it[k]), len(with_it[k]), -alike(k)))
            self.cuts.append(link)
            self.family.append(with_it[link])
        group = next(g for g in _groups({n: [b for a, b in self.links if a == n] for n in self.body}) if self.every[self.drawn[0]][0] in g)
        self.core = [n for n in self.body if n in group]
        if result is None:
            x = next((x for x in m.expected if x.get('measure')), None)
            if x is None:
                raise MkyError("say which result the loops are weighed by, such as 'swing Y'")
            result = 'swing ' + measured(x['measure'])[1]
        self.result = result

    def size(self, run):
        """The result the loops are weighed by."""
        return measure(run, self.result)

    def held(self, links, run, trend, settings=None, until=None, keep=0.0, level=None):
        """
        A run with only a share of each link kept: the rest of its input stays at its opening value, or another level, or on its trend.
        What is reported is worked out from the stocks by the model's own equations, since a held link would hide what happens.
        """
        import copy
        r = copy.copy(self.r)
        r.m, r.rates = copy.copy(self.m), [*self.r.rates]
        r.m.eqs = dict(self.m.eqs)
        for a, b in links:
            path = ('num', (level or {}).get(a, run[a][0]))
            if trend.get(a):
                path = ('prod', (path, ('fn', 'exp', (('prod', (('num', trend[a]), ('sum', (('time',),), (('num', run['t'][0]),))), ()),))), ())
            path = ('sum', (path, ('prod', (('num', keep), ('sum', (('var', a),), (path,))), ())), ()) if keep else path
            swap = lambda n, a=a, path=path: path if n == a else ('var', n)
            if b in r.m.eqs:
                r.m.eqs[b] = substitute(r.m.eqs[b], swap)
            else:
                k = self.r.names.index(b)
                r.rates[k] = substitute(r.rates[k], swap)
        r.compile()
        out = r.run(settings, until)
        still = {n: v[0] for n, v in out.items() if n in self.m.params or n in self.r.fixed}
        for i, t in enumerate(out['t']):
            e = self.r._fill({**still, **{n: out[n][i] for n in self.r.names}, None: t}, self.r.varying, self.r.idle)
            for n in self.r.varying:
                out[n][i] = e[n]
        return out

    def moments(self, run):
        """At each time of a run: the effect along each link, how fast each stock moves, and how fast that changes."""
        import numpy as np
        r, still = self.r, {n: v[0] for n, v in run.items() if n in self.m.params or n in self.r.fixed}
        effects, speed, turn = [np.empty((len(run['t']), k)) for k in (len(self.links), len(r.names), len(r.names))]
        for i, t in enumerate(run['t']):
            env = {**still, **{n: run[n][i] for n in self.body}, None: t}
            for j, (a, b) in enumerate(self.links):
                h, f = 1e-6 * max(1, abs(env[a])), self.body[b]
                effects[i, j] = (evaluate(f, {**env, a: env[a] + h}) - evaluate(f, {**env, a: env[a] - h})) / (2 * h)
            speed[i] = [evaluate(f, env) for f in r.rates]
            h, ends = 1e-6, []
            for k in (h, -h):
                e = {**env, **{n: env[n] + k * v for n, v in zip(r.names, speed[i])}, None: t + k}
                r._fill(e, r.moving)
                ends.append(np.array([evaluate(f, e) for f in r.rates]))
            turn[i] = (ends[0] - ends[1]) / (2 * h)
        return effects, speed, turn

    def spread(self, effects, names):
        """How each variable moves with each stock, through everything between them, at one time."""
        import numpy as np
        out = {n: np.eye(len(names))[k] for k, n in enumerate(names)}
        into = {}
        for (a, b), v in zip(self.links, effects):
            into.setdefault(b, []).append((a, v))
        for n in self.r.moving:
            out[n] = sum((v * out[a] for a, v in into.get(n, ()) if a in out), np.zeros(len(names)))
        return out, np.array([sum((v * out[a] for a, v in into.get(n, ()) if a in out), np.zeros(len(names))) for n in names])

    def trend(self, run, effects, speed):
        """
        The steady growth of each variable where something outside the loops grows by itself, such as the labour force; {} if nothing does.
        A model can grow steadily if its equations still hold when its stocks are scaled up together. Its effects show which scalings do that.
        """
        import numpy as np
        names, t = self.r.names, run['t']
        x, outside = np.array([run[n] for n in names]).T, [k for k, n in enumerate(names) if n not in self.core]
        if (x <= 0).any() or not outside:
            return {}
        rows = []
        for i in (int(k) for k in np.linspace(0, len(t) - 1, 7)):
            _, whole = self.spread(effects[i], names)
            rows.append((whole * x[i] - np.diag(speed[i])) / x[i][:, None])
        _, sizes, ways = np.linalg.svd(np.vstack(rows))
        ways = ways[sizes < 1e-6 * max(1, sizes[0])]
        if not len(ways):
            return {}
        pace = np.linalg.lstsq(ways[:, outside].T, np.log(x[-1] / x[0])[outside] / (t[-1] - t[0]), rcond=None)[0] @ ways
        through, _ = self.spread(effects[0], names)
        out = {**dict(zip(names, pace)), **{n: through[n] @ (pace * x[0]) / run[n][0] for n in self.r.moving if run[n][0]}}
        return {n: float(v) for n, v in out.items() if abs(v) > 1e-9}

    def follow(self, run, effects, speed, turn, trend):
        """
        The gain of every loop, its share of all that moves the model, and its own speed, at each time. Round a loop the steps between
        stocks cancel, so its score is its gain times, for each stock on it, how fast that moves over how fast that changes.
        """
        import numpy as np
        place, stocks = {k: j for j, k in enumerate(self.links)}, self.r.names
        gains = np.array([np.prod(effects[:, [place[k] for k in links_of(x)]], axis=1) for x in self.every])
        g, x = np.array([trend.get(n, 0) for n in stocks]), np.array([run[n] for n in stocks]).T
        v, a = abs(speed - g * x), abs(turn - 2 * g * speed + g * g * x)                    # as seen by somebody who grows along
        on = [[n in loop for n in stocks] for loop in self.every]
        moving = np.array([any(on[i][k] for i in range(len(on))) and v[:, k].max() > 1e-9 * abs(x[:, k]).max() for k in range(len(stocks))])
        scores = np.array([abs(gain) * np.prod(np.where(own, v, np.where(moving, a, 1)), axis=1) for gain, own in zip(gains, on)])
        with np.errstate(invalid='ignore', divide='ignore'):
            shares = scores / scores.sum(axis=0)
        return gains, shares, np.array([abs(gain) ** (1 / sum(own)) for gain, own in zip(gains, on)])

    def modes(self, effects, gains, trend):
        """
        At each time, the fastest growing swing of the model made linear there, or its fastest growth if it does not swing, as a complex
        number: growth a year and radians a year. And how it moves for each drawn loop, and each family, per unit of extra strength.
        """
        import numpy as np
        core, stocks = self.core, [n for n in self.core if n in self.m.states]
        place = {n: k for k, n in enumerate(core)}
        links = [(j, place[a], place[b]) for j, (a, b) in enumerate(self.links) if a in place and b in place]
        rest = {i: [place[n] for n in core if n not in self.every[i]] for i in {*self.drawn, *(j for f in self.family for j in f)}}
        root, own = np.empty(len(effects), complex), np.zeros((len(self.every), len(effects)), complex)
        for i, e in enumerate(effects):
            _, whole = self.spread(e, stocks)
            roots = np.linalg.eigvals(whole - np.diag([trend.get(n, 0) for n in stocks]))
            pick = max(range(len(roots)), key=lambda k: (abs(roots[k].imag) > 1e-6, roots[k].real, roots[k].imag))
            root[i] = z = roots[pick]
            table = np.zeros((len(core), len(core)), complex)
            for j, a, b in links:
                table[b, a] -= e[j]
            for n in core:
                table[place[n], place[n]] += z + trend.get(n, 0) if n in self.m.states else 1
            slope = np.prod([z - other for k, other in enumerate(roots) if k != pick])
            for j, k in rest.items():
                own[j, i] = gains[j, i] * np.linalg.det(table[np.ix_(k, k)]) / slope
        return root, own

    def weigh(self, settings=None, until=None, pairs=True):
        """Every measure for one set of settings; see weigh."""
        import numpy as np
        run = self.r.run(settings, until)
        effects, speed, turn = self.moments(run)
        trend = self.trend(run, effects, speed)
        t, full = run['t'], self.size(run)

        def without(links, keep=0.0):
            try:
                cut = self.held(links, run, trend, settings, until, keep)
            except MkyError:                            # nothing holds the model back any more
                return None, math.inf
            return cut, self.size(cut)
        out = {'result': self.result, 'value': full, 't': t, 'run': run, 'trend': trend, 'loops': [], 'pairs': [], 'every': self.every}
        gains, shares, speeds = self.follow(run, effects, speed, turn, trend)
        root, own = self.modes(effects, gains, trend)
        swings = np.median(abs(root.imag) > 1e-6) > 0.5
        on = (abs(root.imag) > 1e-6) == swings
        w = root.imag[on]
        out.update(root=root, shares=shares, gains=gains, own=own, swings=bool(swings), growth=float(np.median(root.real[on])),
                   period=float(np.median(2 * math.pi / w)) if swings else None)
        for k, i in enumerate(self.drawn):
            loop, link, family = self.every[i], self.cuts[k], self.family[k]
            path, alone = without([link])
            mode = own[family].sum(axis=0)
            out['loops'].append({
                'loop': loop, 'title': self.m.of_loop(loop, 'title') or ' -> '.join(loop), 'link': link, 'also': [self.every[j] for j in family if j != i],
                'without': alone, 'takes': 1 - alone / full if full else math.nan,
                'nudge': without([link], 1.1)[1] / full - 1 if full else math.nan,
                'gain': gains[i], 'share': shares[family].sum(axis=0), 'own_share': shares[i], 'speed': speeds[i],
                'mode': mode, 'own_mode': own[i], 'cut_run': path,
                'faster': float(np.median(mode.real[on])) / 10, 'longer': float(np.median(-2 * math.pi * mode.imag[on] / w ** 2)) / 10 if swings else None})
        for a, b in itertools.combinations(range(len(self.drawn)), 2) if pairs else ():
            one, two = (out['loops'][k]['without'] for k in (a, b))
            _, neither = without([self.cuts[a], self.cuts[b]])
            out['pairs'].append({'loops': (a, b), 'neither': neither, 'first': two, 'second': one, 'both': full, 'extra': full - one - two + neither})
        out['lead'] = leads(t, [x['share'] for x in out['loops']])
        for x in out['loops']:
            x['role'] = self.role(out, x)
        return out

    def role(self, out, x):
        """What a loop does, in a sentence for the canvas."""
        what, of = measured(out['result'])[:2]
        n, more = called(self.m, of), x['nudge']
        moves, up, down, as_ = ('moves', 'further', 'less', 'far') if what == 'swing' else ('ends', 'higher', 'lower', 'high')
        said = '' if more != more else '10% stronger, and ' + ('nothing holds the model back' if more > 20 else f'{n} {moves} about as {as_}' if abs(more) < 0.02 else f'{n} {moves} {abs(more):.0%} {up if more > 0 else down}') + '. '
        every = out['loops']
        if not out['swings']:
            return said.strip()
        does = ['makes each swing larger than the last' if out['growth'] > 0 else 'keeps the swings going'] * (x['faster'] == max(y['faster'] for y in every) and x['faster'] > 0.0005)
        does += ['sets how long a swing takes'] * (abs(x['longer']) == max(abs(y['longer']) for y in every))
        does += ['calms the swings'] * (x['faster'] < -0.0005)
        return (said + (f"It {' and '.join(does)}." if does else '')).strip()


def leads(t, shares, least=0.02):
    """Which of several shares is largest when, as [(from, to, number)]. A lead shorter than a fiftieth of the run is passed over."""
    import numpy as np
    top = [int(np.argmax(x)) if np.isfinite(x).all() else None for x in np.array(shares).T]
    spells = [[t[0], t[0], top[0]]]
    for a, k in zip(t, top):
        if k != spells[-1][2]:
            spells[-1][1] = a
            spells.append([a, a, k])
    spells[-1][1] = t[-1]
    out = []
    for a, b, k in spells:
        if out and (k == out[-1][2] or b - a < least * (t[-1] - t[0]) or k is None):
            out[-1][1] = b
        else:
            out.append([a, b, k])
    return [tuple(x) for x in out if x[2] is not None]


def weigh(spec, files=None, result=None, set=None, until=None):
    """
    How much each drawn loop matters, by three measures. result is what the loops are weighed by, 'swing P' or any measure; without it, the
    swing of the variable in the first expectation. Cutting a loop gives without, the result when one link of it is held still, and takes,
    the share of the result that goes with it. nudge is how much larger the result is with the loop 10% stronger. share is its part, at each time, of all that moves the model, together with the loops cut
    with it, and lead says which is largest when. mode is how the model's own growth (real part) and swings (imaginary part) at each time
    move for each unit of extra strength; faster is what a loop 10% stronger adds to growth a year, and longer what it adds to the time
    a swing takes.
    """
    return Weigher(spec, files, result).weigh(set, until)


# ── Drawing the canvas ──────────────────────────────────────────────────────
# The same shapes, sizes and positions as Minsky 3.34 with its default font, Helvetica 12. Minsky sizes a box by
# the width of its text, so FONT holds the width Minsky gives every character. The letter shapes are Arimo's
# (SIL Open Font License 1.1), which has the same widths.

BLACK, RED, BLUE = (0, 0, 0), (1, 0, 0), (0, 0, 1)
ASSET_COLOURS = {'noAssetClass': BLACK, 'asset': BLACK, 'liability': RED, 'equity': (.6, .5, 0)}


class Font:
    """widths[style, script depth][char] -> (advance, ascent, descent); kerning[style, script depth][pair]; shapes[style][char] -> outline."""

    def __init__(self):
        data, at = zlib.decompress(base64.b85decode(FONT)), 0

        def var():
            nonlocal at
            n = shift = 0
            while True:
                b = data[at]
                at += 1
                n |= (b & 127) << shift
                shift += 7
                if b < 128:
                    return n // 2 if n % 2 == 0 else -(n + 1) // 2
        var()
        size = var()
        chars, at = data[at:at + size].decode(), at + size
        self.widths, self.kerning, self.shapes = {}, {}, {}
        for style in ('regular', 'italic', 'bold'):
            for depth in range(3):
                self.widths[style, depth] = {c: (var(), var(), var()) for c in chars}
                pairs = self.kerning[style, depth] = {}
                for _ in range(var()):
                    pair = data[at:at + 2].decode()
                    at += 2
                    pairs[pair] = var()
            shapes = self.shapes[style] = {}
            for c in chars:
                count, x, y, path = var(), 0, 0, []
                for _ in range(max(count, 0)):
                    op = data[at]
                    at += 1
                    points = []
                    for _ in range(2 if op == 2 else 1):
                        x += var()
                        y += var()
                        points.append((x / 512, -y / 512))
                    path.append(('MLQ'[op], *points))
                shapes[c] = path if count >= 0 else None
            for depth in range(3):                                      # Minsky draws both arrows with one font, the same size
                self.widths[style, depth]['▲'] = self.widths[style, depth]['▼']
            ys = [y for _, *points in shapes['▼'] for _, y in points]
            shapes['▲'] = [(op, *((x, min(ys) + max(ys) - y) for x, y in points)) for op, *points in shapes['▼']]


class Text:
    """One line of text, measured as Minsky measures it. runs: (text, style, how deep in scripts, rise)."""
    font = None

    def __init__(self, runs, size=12.0):
        if Text.font is None:
            Text.font = Font()
        f, x, up, down, self.glyphs = Text.font, 0, 13, 4, []
        first = True
        for text, style, depth, rise in runs:
            widths, pairs = f.widths[style, depth], f.kerning[style, depth]
            for i, c in enumerate(text):
                if c not in widths:
                    raise MkyError(f'cannot draw the character {c!r} in {text!r}: its width in Minsky is not known')
                w, a, d = widths[c]
                up, down = (a + rise, d - rise) if first else (max(up, a + rise), max(down, d - rise))
                first = False
                self.glyphs.append((c, style, x, rise, 16 / 1.2 ** depth, w))
                x += w + pairs.get(text[i:i + 2], 0)
        self.scale = size / 12
        self.width, self.height, self.base = x * self.scale, (up + down) * self.scale, up * self.scale


def plain(text, style='regular'):
    return [(text, style, 0, 0)] if text else []


def raised(text, by=5000 / 1024, style='regular'):
    return [(text, style, 1, by)]


def latex(text, style='italic'):
    """Minsky's reading of LaTeX in names, as runs of text. A script after a command, as in x_\\tau, lasts until the next } or the end."""
    runs, stack, i = [], [], 0                          # stack: (what was opened, whether closing it closes the one outside too)

    def add(s):
        tags = [t for t, _ in stack if t]
        scripts = [t for t in tags if t in '_^']
        if len(scripts) > 2:
            raise MkyError(f'render does not cover scripts three deep, as in {text!r}')
        run = 'bold' if 'b' in tags else style, len(scripts), {'_': -2000, '^': 5000}[scripts[-1]] / 1024 if scripts else 0
        if runs and runs[-1][1:] == run:
            runs[-1] = (runs[-1][0] + s, *run)
        elif s:
            runs.append((s, *run))

    def opening(tag):
        """Whatever follows _, ^, { or a command that takes an argument."""
        nonlocal i
        c = text[i:i + 1]
        if tag == '{':
            stack.append(('', False))
        elif c == '{':
            i += 1
            if tag != 'rm':                             # Minsky skips this brace but not the one that closes it
                stack.append((tag, False))
        elif c == '\\':
            stack.append(('' if tag == 'rm' else tag, True))
            command()
        elif c:
            i += 1
            stack.append(('' if tag == 'rm' else tag, False))
            add(c)
            stack.pop()

    def command():
        nonlocal i
        i += 1
        m = re.match(r"[`'^\"~=.][^{]|[`'^\"~=.uvHtcdb]\{[^}]*\}|[#$%&_{}]", text[i:])
        token = (m or re.match(r'[A-Za-z]*', text[i:])).group()
        i += len(token)
        if not m and text[i:i + 1].isspace():
            i += 1
        if token in SYMBOLS:
            add(SYMBOLS[token])
        elif token in ('mathit', 'mathcal'):
            opening('i')
        elif token in ('mathrm', 'mathsf'):
            opening('rm')
        elif token == 'mathbf':
            opening('b')
        elif token in ('mathtt', 'verb'):
            raise MkyError(f'render does not cover \\{token}, as in {text!r}')
        elif token == 'sqrt':
            if text[i:i + 1] == '[':
                end = text.find(']', i) if ']' in text[i:] else len(text)
                stack.append(('^', False))
                add(text[i + 1:end])
                stack.pop()
                i = end + 1
            add(SYMBOLS['surd'])
            if text[i:i + 1] == '{':
                opening('')
        else:
            add('\\' + token)
    while i < len(text):
        c = text[i]
        if c == '\\':
            command()
        elif c in '_^{':
            i += 1
            opening(c)
        elif c == '}':
            i += 1
            while stack:
                stack.pop()
                if not (stack and stack[-1][1]):
                    break
        else:
            i += 1
            add(c)
    return runs


def shown_name(name):
    return '' if name == ':_' else name.removeprefix(':')


def exponent(v):
    """(power of ten, power shown): Minsky shows powers in threes."""
    sci = math.floor(math.log(abs(v)) / math.log(10)) if v else 0
    return sci, 0 if sci == 3 else 3 * (sci // 3) if sci >= 0 else 3 * (-(-(sci + 1) // 3) - 1)


def mantissa(v, sci, eng, digits=3):
    d = max(digits, 3)
    width, places = {-3: (d + 4, d + 1), -2: (d + 3, d), -1: (d + 2, d - 1), 0: (d + 2, d - 1), 1: (d + 2, d - 2),
                     2: (d + 2, d - 3), 3: (d + 2, d - 3)}[sci - eng]
    return f'{v * 10.0 ** -eng:{width}.{places}f}'


def times_ten(eng):
    return plain('×10') + raised(str(eng)) if eng else []


# A matrix (a, b, c, d, e, f) takes (x, y) to (ax + cy + e, bx + dy + f).

class Canvas:
    """Records shapes: ('fill' or 'stroke', path, colour, opacity, width, dashes, clip) and glyphs, in canvas units."""

    def __init__(self):
        self.shapes, self.m, self.clip, self.saved = [], (1, 0, 0, 1, 0, 0), None, []

    def save(self):
        self.saved.append((self.m, self.clip))

    def restore(self):
        self.m, self.clip = self.saved.pop()

    def then(self, a, b, c, d, e, f):
        A, B, C, D, E, F = self.m
        self.m = (A * a + C * b, B * a + D * b, A * c + C * d, B * c + D * d, A * e + C * f + E, B * e + D * f + F)

    def translate(self, x, y):
        self.then(1, 0, 0, 1, x, y)

    def scale(self, x, y=None):
        self.then(x, 0, 0, x if y is None else y, 0, 0)

    def rotate(self, degrees):
        if degrees:
            s, c = math.sin(math.radians(degrees)), math.cos(math.radians(degrees))
            self.then(c, s, -s, c, 0, 0)

    def at(self, x, y):
        a, b, c, d, e, f = self.m
        return a * x + c * y + e, b * x + d * y + f

    def path(self, *steps):
        """steps: ('M' | 'L' | 'Q' | 'C', point, ...) or ('Z',)"""
        return [(s[0], *(self.at(*p) for p in s[1:])) for s in steps]

    def fill(self, steps, colour=BLACK, opacity=1):
        self.shapes.append(('fill', self.path(*steps), colour, opacity, 0, None, self.clip))

    def stroke(self, steps, colour=BLACK, width=1.0, dashes=None, opacity=1, scaled=True):
        k = math.sqrt(abs(self.m[0] * self.m[3] - self.m[1] * self.m[2])) if scaled else 1
        self.shapes.append(('stroke', self.path(*steps), colour, opacity, width * k, [d * k for d in dashes] if dashes else None, self.clip))

    def clip_to(self, x, y, w, h):
        (x0, y0), (x1, y1) = self.at(x, y), self.at(x + w, y + h)
        box = min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
        old = self.clip
        self.clip = box if old is None else (max(box[0], old[0]), max(box[1], old[1]), min(box[2], old[2]), min(box[3], old[3]))

    def text(self, text, x, y, colour=BLACK, angle=0):
        """x, y: the top left corner."""
        self.save()
        self.translate(x, y)
        self.rotate(angle)
        self.scale(text.scale)
        self.translate(0, text.base / text.scale)
        for c, style, gx, rise, size, w in text.glyphs:
            if c != ' ':
                a, b, cc, d, _, _ = self.m
                self.shapes.append(('glyph', (c, style, (a * size, b * size, cc * size, d * size), *self.at(gx, -rise), w), colour, 1, 0, None, self.clip))
        self.restore()

    def ink(self):
        """Left, top, right and bottom of everything drawn."""
        boxes = []
        for kind, what, _, _, width, _, clip in self.shapes:
            if kind == 'glyph':
                path = glyph_path(what)
                points = [p for s in path for p in s[1:]]
            else:
                points = [p for s in flat(what) for p in s]
            if points:
                pad = width / 2
                box = (min(p[0] for p in points) - pad, min(p[1] for p in points) - pad, max(p[0] for p in points) + pad, max(p[1] for p in points) + pad)
                if clip:
                    box = max(box[0], clip[0]), max(box[1], clip[1]), min(box[2], clip[2]), min(box[3], clip[3])
                if box[0] <= box[2] and box[1] <= box[3]:
                    boxes.append(box)
        if not boxes:
            raise MkyError('there is nothing on this canvas to draw')
        a, b, c, d = zip(*boxes)
        return min(a), min(b), max(c), max(d)

    def whole(self):
        a, b, c, d = self.ink()
        return math.floor(a), math.floor(b), math.ceil(c), math.ceil(d)


def outline(c, style, width):
    """A letter's shape at size 1. One without a shape is an empty box as wide as Minsky's letter."""
    path = Text.font.shapes[style][c]
    if path is None:
        r, t = width / 16 - .06, .07
        path = [('M', (.06, 0)), ('L', (.06, -.7)), ('L', (r, -.7)), ('L', (r, 0)),
                ('M', (.06 + t, -t)), ('L', (r - t, -t)), ('L', (r - t, -.7 + t)), ('L', (.06 + t, -.7 + t))]
    return path


def glyph_path(glyph):
    c, style, (a, b, cc, d), x, y, w = glyph
    return [(s[0], *((a * u + cc * v + x, b * u + d * v + y) for u, v in s[1:])) for s in outline(c, style, w)]


def flat(path):
    """Lists of points, one per line; a closed one ends where it began."""
    out, line = [], []
    for op, *p in path:
        if op == 'M':
            line = [p[0]]
            out.append(line)
        elif op == 'L':
            line.append(p[0])
        elif op == 'Z':
            line.append(line[0])
            line = [line[0]]
            out.append(line)
        else:
            ends = [line[-1], *p]
            length = sum(math.dist(a, b) for a, b in zip(ends, ends[1:]))
            n = max(2, min(40, math.ceil(math.sqrt(length) * 1.2)))
            for i in range(1, n + 1):
                t, q = i / n, ends
                while len(q) > 1:
                    q = [(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t) for a, b in zip(q, q[1:])]
                line.append(q[0])
    return [x for x in out if len(x) > 1]


def polygon(*points):
    return [('M', points[0]), *(('L', p) for p in points[1:]), ('Z',)]


def lines(*ends):
    return [step for a, b in ends for step in (('M', a), ('L', b))]


def box(x, y, w, h):
    return polygon((x, y), (x + w, y), (x + w, y + h), (x, y + h))


def circle(x, y, r):
    k = .5522847498 * r
    return [('M', (x + r, y)), ('C', (x + r, y + k), (x + k, y + r), (x, y + r)), ('C', (x - k, y + r), (x - r, y + k), (x - r, y)),
            ('C', (x - r, y - k), (x - k, y - r), (x, y - r)), ('C', (x + k, y - r), (x + r, y - k), (x + r, y)), ('Z',)]


def triangle(cv, x, y, colour=BLACK, angle=0):
    cv.save()
    cv.translate(x, y)
    cv.rotate(angle)
    cv.fill(polygon((10, 0), (0, -3), (0, 3)), colour)
    cv.restore()


def upside_down(rotation):
    return 90 < abs(math.fmod(rotation, 360)) < 270


# Icons: (text, size, x, y). Strings with a raised part are runs.
TEXT_ICONS = {
    'time': ('t', 12, -4, -10), 'euler': ('e', 12, -4, -10), 'pi': ('π', 12, -4, -10), 'zero': ('0', 12, -4, -10), 'one': ('1', 12, -4, -10),
    'inf': ('∞', 9, -4, -8), 'percent': ('%', 9, -4, -8), 'copy': ('→', 10, -4, -10), 'sqrt': ('√\u0331x', 12, -7, -10), 'exp': ('eˣ', 12, -7, -10),
    'pow': ('xʸ', 12, -6, -10), 'le': ('x≤y', 8, -9, -6), 'lt': ('x<y', 8, -9, -6), 'eq': ('x=y', 8, -9, -6), 'min': ('min', 9, -10, -10),
    'max': ('max', 9, -10, -10), 'not_': ('¬', 12, -6, -10), 'ln': (' ln', 12, -9, -10), 'log': ('log', 9, -8, -10), 'sin': ('sin', 9, -8, -10),
    'cos': ('cos', 9, -8, -10), 'tan': ('tan', 9, -8, -10), 'asin': ('sin⁻¹', 7, -10, -8), 'acos': ('cos⁻¹', 7, -10, -8),
    'atan': ('tan⁻¹', 7, -10, -8), 'sinh': ('sinh', 8, -9, -9), 'cosh': ('cosh', 8, -11, -9), 'tanh': ('tanh', 8, -9, -9), 'abs': ('|x|', 9, -6, -9),
    'frac': ('frac', 8, -8, -9), 'Gamma': ('Γ', 12, -6, -10), 'fact': ('x!', 12, -3, -10), 'sum': ('∑', 7, -4, -7), 'product': ('∏', 7, -4, -7),
    'infimum': ('inf', 9, -9, -10), 'supremum': ('sup', 9, -9, -10), 'infIndex': ('infi', 9, -9, -10), 'supIndex': ('supi', 9, -10, -10),
    'any': ('any', 10, -9, -10), 'all': ('all', 10, -9, -10), 'size': ('nᵢ', 10, -9, -10), 'shape': ('{nᵢ}', 10, -9, -10), 'mean': ('<x>', 10, -8, -10),
    'stdDev': ('σ', 10, -3, -10), 'correlation': ('ρ', 12, -3, -10), 'runningSum': ('∑+', 7, -7, -7), 'runningAv': ('av+', 7, -7, -7),
    'runningProduct': ('∏×', 7, -6, -7), 'difference': ('Δ⁻', 7, -4, -7), 'differencePlus': ('Δ⁺', 7, -4, -7), 'innerProduct': ('·', 14, -4, -10),
    'index': ('idx', 10, -9, -10), 'gather': ('x[i]', 8, -7, -8), 'covariance': ('<ΔxΔy>', 5, -16, -5), 'moment': ('<Δxᵏ>', 7, -12, -8), 'median': ('x', 10, -3, -10), 'polygamma': ('ψ', 12, -7, -10)}
PORT_MARKS = {'add': '++', 'subtract': '+-', 'multiply': '**', 'divide': '*/', 'pow': 'xy', 'le': 'xy', 'lt': 'xy', 'eq': 'xy', 'log': 'xb', 'gather': 'xi', 'polygamma': 'xn'}
STROKES = {'+': lines(((0, -5), (0, 5)), ((-5, 0), (5, 0))), '-': lines(((-5, 0), (5, 0))), '*': lines(((-5, -5), (5, 5)), ((-5, 5), (5, -5))),
           '/': lines(((-5, 0), (5, 0))) + circle(0, 3, 1) + circle(0, -3, 1)}
LINE_ICONS = {'and_': [('M', (-4, 3)), ('L', (-1, -3)), ('L', (2, 3))], 'or_': [('M', (-4, -3)), ('L', (-1, 3)), ('L', (2, -3))],
              'linearRegression': lines(((-7, 7), (7, -7))) + circle(-4, 0, .2) + circle(3, 3, .2) + circle(4, -6, .2),
              'meld': [('M', (-4, -5)), ('L', (0, -5)), ('L', (2, 0)), ('L', (0, 5)), ('L', (-4, 5)), *lines(((-4, 0), (6, 0)))],
              'merge': lines(((-4, -3), (4, -3)), ((-4, 3), (4, 3)), ((4, -7), (4, 7))),
              'outerProduct': lines(((4.243, 4.243), (-4.243, -4.243)), ((-4.243, 4.243), (4.243, -4.243))) + circle(0, 0, 6),
              'add': STROKES['+'], 'subtract': STROKES['-'], 'multiply': STROKES['*'], 'divide': STROKES['/']}


def table_size(cells, kinds):
    """The width and height at which Minsky, which fits a table to its icon, writes its text as large as a note."""
    picture, trial = object.__new__(Picture), Canvas()
    picture.values = None
    picture.table(trial, *by_class(cells, kinds))
    left, top, right, bottom = trial.whole()
    return math.ceil(right - left) + 26, math.ceil(bottom - top) + 35           # the edge all round, the title, and room for a sum that is not 0


class Picture:
    """A .mky file drawn as Minsky draws it: its canvas, or one of its tabs. ports: id -> (x, y)."""

    def __init__(self, root, values, lines=None, runs=(), marks=None, tab=None, zoom=1.0, group=None):
        """zoom is how far the canvas is magnified: a group shows what is inside once that would be at full size. group draws one opened on its own."""
        self.values, self.lines, self.runs, self.marks, self.cv, self.ports = values, lines, runs, marks, Canvas(), {}
        self.items = [{c.tag: c for c in e} for e in root.iterfind('items/Item')]
        if root.findtext('schemaVersion') == '2' or any(i['type'].text in ('IntOp', 'SwitchIcon') and 'width' not in i for i in self.items):
            raise MkyError('this file is from an older Minsky and does not say how large its icons are; open and save it once in Minsky 3')
        self.whole = {e.findtext('id'): e for e in root.iterfind('items/Item')}
        by_id = {self.word(i, 'id'): i for i in self.items}
        held = {self.word(i, 'intVar') for i in self.items if i['type'].text == 'IntOp' and 'intVar' in i}
        self.bounds, self.set_by, self.boxes, self.home = {}, set(), {}, {}
        self.thin = 1 / max(1, zoom)                    # wires stay as thin when the canvas is magnified
        self.ends = ends = {e.findtext('to') for e in root.iterfind('wires/Wire')}
        for i in self.items:
            kind, n = i['type'].text, self.word(i, 'name')
            if kind.startswith('Variable:') and 'slider' in i:
                self.bounds[plain_name(n)] = i['slider']
            if kind == 'Variable:flow' and len(self.port_ids(i)) > 1 and self.port_ids(i)[1] in ends:
                self.set_by.add(plain_name(n))
        if tab is not None:
            self.page(root, tab, by_id)
            return
        inside = {p for i in self.items if i['type'].text == 'GodleyIcon' for p in self.port_ids(i)}      # a table's own variables, which it hides
        shown = [i for i in self.items if self.word(i, 'id') not in held and not (i['type'].text.startswith('Variable:') and inside & {*self.port_ids(i)})]
        self.boxes = {e.findtext('id'): Box(self, e, by_id, shown, zoom) for e in root.iterfind('groups/Group')}
        self.home = {n: b for b in self.boxes.values() for n in b.items}
        if group is not None:
            self.alone(self.boxes[group], root, by_id, shown)
            return
        for i in shown:
            box = self.home.get(self.word(i, 'id'))
            if box is None or box.open and self.word(i, 'id') not in box.edges:
                self.draw(i, by_id)
        for b in self.boxes.values():
            b.draw(self, by_id)
        whose = {p: self.home.get(self.word(i, 'id')) for i in self.items for p in self.port_ids(i)}
        for w in root.iterfind('wires/Wire'):
            if any(b is None or b.open for b in (whose.get(w.findtext(k)) for k in ('from', 'to'))):      # one end can be seen
                self.wire(w)

    def alone(self, box, root, by_id, shown):
        """A group as Minsky opens it in the canvas: at full size, between the names on its edges."""
        a, _, b, _ = box.content
        box.x, box.y, box.inner, box.w = 0, 0, 1, 0
        for i in shown:
            if self.word(i, 'id') in box.items and self.word(i, 'id') not in box.edges:
                self.draw(i, by_id)
        left, right = (box.left, box.right)[::box.way]
        for names, x in ((left, a - box.margins[::box.way][0]), (right, b + box.margins[::box.way][1])):
            box.edge(self, names, x, 1)
        for w in root.iterfind('wires/Wire'):
            if {w.findtext('from'), w.findtext('to')} <= box.ports:
                self.wire(w)

    def spot(self, i):
        """Where an item stands on the canvas, and how large it is drawn."""
        x, y, box = self.num(i, 'x'), self.num(i, 'y'), self.home.get(self.word(i, 'id'))
        return (x, y, 1) if box is None else (box.x + box.inner * x, box.y + box.inner * y, box.inner)

    def page(self, root, tab, by_id):
        """A tab: items of the canvas and notes of its own, each at the place and size it has there."""
        by_id = {**by_id, **{e.findtext('id'): {c.tag: c for c in e} for e in root.iterfind('publicationItems/Item')}}
        for e in tab.iterfind('items/PublicationItem'):
            if e.findtext('item') not in by_id:
                raise MkyError(f"tab '{tab.findtext('name')}' shows item {e.findtext('item')}, which is not in the file")
            i, own = by_id[e.findtext('item')], ET.Element('Item')
            for k, v in (('x', e.findtext('x')), ('y', e.findtext('y')), ('rotation', e.findtext('rotation')), ('editorMode', e.findtext('editorMode')),
                         ('width', self.num(i, 'width') * float(e.findtext('zoomX') or 1)), ('height', self.num(i, 'height') * float(e.findtext('zoomY') or 1))):
                put(own, k, v)
            self.draw({**i, **{c.tag: c for c in own}}, by_id)

    @staticmethod
    def word(i, tag, default=''):
        return (i[tag].text or '') if tag in i else default

    def num(self, i, tag, default=0.0):
        return float(self.word(i, tag) or default)

    def port_ids(self, i):
        return [p.text for p in i['ports']] if 'ports' in i else []

    def place(self, i, points):
        """points: port positions relative to the item, before it is turned."""
        (x, y, z), turn = self.spot(i), math.radians(self.num(i, 'rotation'))
        s, c = z * math.sin(turn), z * math.cos(turn)
        for p, (u, v) in zip(self.port_ids(i), points):
            self.ports[p] = x + u * c - v * s, y + v * c + u * s

    def draw(self, i, by_id):
        kind, cv = i['type'].text, self.cv
        how = {'Item': self.note, 'IntOp': self.integral, 'SwitchIcon': self.switch, 'GodleyIcon': self.godley, 'PlotWidget': self.plot,
               'DataOp': self.data, 'UserFunction': self.data, 'VarConstant': self.variable}.get(kind)
        if how is None and kind.startswith('Variable:'):
            how = self.variable
        if how is None and kind.startswith('Operation:') and kind[10:] in {*TEXT_ICONS, *LINE_ICONS, 'differentiate', 'floor'}:
            how = self.operation
        if how is None:
            raise MkyError(f'render does not cover {kind}')
        x, y, z = self.spot(i)
        cv.save()
        cv.translate(x, y)
        cv.scale(z)
        how(i, by_id) if kind == 'IntOp' else how(i)
        cv.restore()

    # items ----------------------------------------------------------------
    def note(self, i):
        turn = self.num(i, 'rotation')
        turn += 180 if upside_down(turn) else 0
        text = self.word(i, 'detailedText')
        size = 12 * self.num(i, 'scaleFactor', 1)
        rows = [Text(latex(row) or plain(' '), size) for row in text.split('\n')]
        w, h = max(r.width for r in rows) / 2 + 2, sum(r.height for r in rows) / 2 + 4
        self.cv.save()
        self.cv.rotate(turn)
        y = -h + 2
        for r in rows:
            self.cv.text(r, -w + 1, y)
            y += r.height
        self.cv.restore()

    def variable(self, i, ports=True):
        cv, kind, name = self.cv, i['type'].text.split(':')[-1], self.word(i, 'name')
        turn = self.num(i, 'rotation')
        over = upside_down(turn)
        if kind == 'VarConstant':
            v = float(self.word(i, 'init') or 0)
            sci, eng = exponent(v)
            eng = 0 if eng == -3 else eng
            text, v = Text(plain(mantissa(v, sci, eng)) + times_ten(eng)), None
            w, h = text.width / 2, text.height / 2
        else:
            text, v = Text(latex(shown_name(name))), self.values and self.values(name)
            w, h = text.width / 2 + 12, text.height / 2 + 4
        w, h = max(w, self.num(i, 'width') / 2), max(h, self.num(i, 'height') / 2)
        flow = kind in ('flow', 'tempFlow')
        slides = v is not None and v == v and (kind == 'parameter' or kind == 'flow' and plain_name(name) not in self.set_by)
        cv.save()
        cv.rotate(turn + (180 if over else 0))
        cv.text(text, -w + 1, -h + 2, BLUE if kind != 'VarConstant' and self.word(i, 'id') in self.home and not name.startswith(':') else BLACK)
        if v is not None:
            digits = 3
            if slides:
                lo, hi, step = self.slider(name, v)
                digits = int(1 + math.log10(v / step)) if v > 0 and step > 0 else 3
            if math.isfinite(v):
                sci, eng = exponent(v)
                shown = mantissa(v, sci, eng, digits)
            else:
                eng, shown = 0, '???' if v != v else '∞' if v > 0 else '-∞'
            value = Text(plain(shown), 6)
            cv.text(value, w - value.width - 2, -h + 2)
            if eng:
                power = Text(times_ten(eng), 6)
                cv.text(power, w - power.width - 2, 0)
        cv.restore()
        cv.save()
        cv.rotate(turn)
        cv.stroke(polygon((-w, -h), *([(-w + 2, 0)] if flow else []), (-w, h), (w, h), (w + 2, 0), (w, -h)),
                  BLUE if kind in ('VarConstant', 'parameter') else RED)
        if slides:
            x = w * (v - (lo + hi) / 2) / (hi - lo)
            if math.isfinite(x):                        # an infinite setting has no place on its slider
                cv.fill(circle(-x if over else x, h if over else -h, 3))
        cv.restore()
        if ports:
            self.place(i, [(w, 0), (-w + 2, 0)])

    def slider(self, name, v):
        s = self.bounds.get(plain_name(name))
        lo, hi, step = (float(s.findtext(k)) for k in ('min', 'max', 'step')) if s is not None else (-math.inf, math.inf, 0)
        if not math.isfinite(hi) or hi < v:
            hi = abs(10 * v) if v else 1.0
        if not math.isfinite(lo) or lo >= v:
            lo = -abs(10 * v) if v else -1.0
        return lo, hi, step if math.isfinite(step) and hi - lo <= 1e4 * step else (hi - lo) / 1e4

    def mark(self, x, y, turn, what):
        cv = self.cv
        cv.save()
        cv.rotate(turn)
        cv.translate(.7 * x, .6 * (-y if upside_down(turn) else y))
        cv.scale(.5)
        cv.rotate(-turn)
        if what in STROKES:
            cv.stroke(STROKES[what])
        else:
            cv.text(Text(plain(what)), -10, -10)
        cv.restore()

    def operation(self, i):
        cv, op, turn = self.cv, i['type'].text[10:], self.num(i, 'rotation')
        iw, ih, count = self.num(i, 'width'), self.num(i, 'height'), len(self.port_ids(i))
        cv.save()
        cv.scale(max(1, min(iw / 24, ih / 24)))
        if op in TEXT_ICONS:
            s, size, x, y = TEXT_ICONS[op]
            cv.save()
            cv.scale({'covariance': .7, 'moment': .85}.get(op, 1), 1)
            cv.text(Text(plain(s), size), x, y)
            if op == 'median':
                cv.text(Text(plain('~'), 10), -4, -15)
            elif op == 'polygamma':
                cv.text(Text(plain('(0)'), 5), 3, -10)
            cv.restore()
        elif op in LINE_ICONS:
            cv.stroke(LINE_ICONS[op])
        elif op == 'differentiate':
            cv.text(Text(plain('d'), 8), -7, -12)
            cv.stroke(lines(((-7, 0), (2, 0))), width=.5)
            cv.text(Text(plain('dt'), 8), -7, 0)
        else:                                           # floor
            x = Text(plain('x'), 7)
            cv.text(x, -5, -5)
            low, right = -4 + x.height - 2, -3 + x.width
            cv.stroke([('M', (-7, -4)), ('L', (-7, low)), ('L', (-6, low)), ('M', (right, -4)), ('L', (right, low)), ('L', (right - 1, low))])
        for what, y in zip(PORT_MARKS.get(op, ''), (-12, 12)):
            self.mark(-8, y, turn, what)
        cv.restore()
        left, r, h = -max(8, iw / 2), max(12, iw / 2), max(12, ih / 2)
        cv.save()
        cv.rotate(turn)
        cv.stroke(polygon((-r, -h), (-r, h), (r, h), (r + 2, 0), (r, -h)), BLUE)
        cv.restore()
        self.place(i, self.inputs(left, h, count, turn, (r, 0)))

    @staticmethod
    def inputs(left, h, count, turn, out):
        y = 0 if count < 3 else -h + 3
        y = -y if upside_down(turn) else y
        return [out, (left, y), (left, -y)]

    def data(self, i):
        name = self.word(i, 'name')
        turn, iw, ih = self.num(i, 'rotation'), self.num(i, 'width'), self.num(i, 'height')
        if not name:
            raise MkyError('render does not cover a data block without a name')
        over = upside_down(turn)
        text = Text(latex(name), 10 * max(1, min(iw / 24, ih / 24)))
        w, h = text.width / 2 + 2, text.height / 2 + 4
        cv = self.cv
        cv.save()
        cv.rotate(turn + (180 if over else 0))
        cv.text(text, -w + 1, -h + 2)
        cv.restore()
        cv.save()
        cv.rotate(turn)
        cv.stroke(polygon((-w, -h), (-w, h), (w, h), (w + 2, 0), (w, -h)), BLUE)
        cv.restore()
        self.place(i, self.inputs(-w, h, len(self.port_ids(i)), turn, (w + 2, 0)))

    def integral(self, i, by_id):
        cv, turn = self.cv, self.num(i, 'rotation')
        iw, ih, count = self.num(i, 'width'), self.num(i, 'height'), len(self.port_ids(i))
        left, r, h = -max(8, iw), max(12, iw), max(12, ih)
        cv.save()
        cv.rotate(turn + (180 if upside_down(turn) else 0))
        cv.scale(max(1, min(iw / 24, ih / 24)))
        cv.text(Text(plain('∫dt')), -12, -9)
        cv.restore()
        self.mark(left, h, turn, '0')
        self.mark(left, -h, turn, 'f')
        cv.save()
        cv.rotate(turn)
        cv.stroke(polygon((left, h), (left, -h), (r, 0)), BLUE)
        out = r
        var = by_id.get(self.word(i, 'intVar'))
        if var is not None:
            cv.stroke(lines(((r, 0), (r + 10, 0))))
            text = Text(latex(shown_name(self.word(var, 'name'))))
            half = max(text.width / 2 + 12, self.num(var, 'width') / 2)
            at = r + 10 + int(half)                     # Minsky cuts this to a whole number
            cv.translate(at, 0)
            cv.rotate(-turn)
            turned = {**var}
            turned['rotation'] = i['rotation']
            self.variable(turned, ports=False)
            out = at + half
        cv.restore()
        self.place(i, self.inputs(left, h, count, turn, (out, 0)))

    def switch(self, i):
        cv, w, h = self.cv, self.num(i, 'width'), self.num(i, 'height')
        cases = len(self.port_ids(i)) - 2
        back = upside_down(self.num(i, 'rotation'))
        cv.stroke(box(-w / 2, -h / 2, w, h))
        s = -1 if back else 1
        half, step = s * w / 2, h / cases
        turn = 180 if back else 0
        triangle(cv, half, 0, BLACK, turn)
        triangle(cv, 0, -h / 2 - 8, BLACK, 90)
        ys = [-h / 2 + step * (k + .5) for k in range(cases)]
        for k, y in enumerate(ys):
            triangle(cv, -half - 8 * s, y, PALETTE[k % len(PALETTE)], turn)
        chosen = self.values.switch(self.port_ids(i)[1], self.whole[self.word(i, 'id')]) if self.values else 0
        chosen = min(max(int(chosen), 0), cases - 1)
        cv.stroke(lines(((half, 0), (-.9 * half, .9 * (-w / 2 + step * (chosen + .5))))))
        x, y, z = self.spot(i)
        for p, (u, v) in zip(self.port_ids(i), [(half, 0), (0, -h / 2 - 8), *((-half - 8 * s, y) for y in ys)]):
            self.ports[p] = x + z * u, y + z * v

    # Godley tables --------------------------------------------------------
    def godley(self, i):
        if self.word(i, 'editorMode') != 'true':
            raise MkyError(f"render covers Godley tables shown as tables; turn on editor mode for {self.word(i, 'name') or 'this one'}")
        if self.word(i, 'buttonDisplay') == 'true' or self.word(i, 'variableDisplay') == 'true':
            raise MkyError(f"render does not cover the buttons or variables of a Godley table; hide them on {self.word(i, 'name') or 'this one'}")
        cv, z = self.cv, self.num(i, 'scaleFactor', 1)
        w, h, title = self.num(i, 'width') * z, self.num(i, 'height') * z, self.word(i, 'name')
        head, b = 15 if title else 0, 10 * z
        cv.stroke(box(-w / 2, -h / 2, w, h) + box(-w / 2 - b, -h / 2 - b, w + 2 * b, h + 2 * b))
        cells = [[c.text or '' for c in row] for row in i['data']]
        kinds = [c.text for c in i['assetClasses']] if 'assetClasses' in i else []
        cells, kinds = by_class(cells, kinds)
        trial = Canvas()
        self.table(trial, cells, kinds)
        x0, y0, x1, y1 = trial.whole()
        cv.save()
        cv.clip_to(-w / 2, -h / 2, w, h)
        cv.translate(-w / 2 + b, -h / 2 + b + head)
        cv.scale(min((w - 2 * b) / (x1 - x0), (h - 2 * b - head) / (y1 - y0)))
        self.table(cv, cells, kinds)
        cv.restore()
        if title:
            text = Text(latex(title, 'bold'), 15)
            cv.text(text, -text.width / 2, -h / 2)

    def table(self, cv, cells, kinds):
        top, arrow = 20, Text(plain('▼'))
        corner = Text(plain('Flows ↓ / Stock Vars →'))
        row_height = corner.height + 2
        tall = len(cells) * row_height
        x = boundary = 0
        kind = 'noAssetClass'
        line = lambda x: cv.stroke(lines(((x, top), (x, top + tall))), width=.5)

        def label(x):
            text = Text(plain(kind[:1].upper() + kind[1:]))
            x = max(x, text.width + boundary + 3)
            cv.text(text, (x + boundary - text.width) / 2, 0, ASSET_COLOURS[kind])
            return x
        for c in range(len(cells[0])):
            this = kinds[c] if c < len(kinds) else 'noAssetClass'
            if this != kind:
                if kind != 'noAssetClass':
                    x = label(x)
                boundary, kind = x, this
                line(x + 3)
            line(x)
            if c > 1:
                cv.text(arrow, x - 16, top)
            y, width = top, 60
            for r, row in enumerate(cells):
                first, s = is_opening(row[0]), row[c]
                text = Text(plain(s) if first else latex(s)) if r or c else corner
                colour = RED if r and c and not first and s.strip().startswith('-') else BLACK
                width = max(width, text.width + (0 if r else 16))
                cv.text(text, x + 3, y, colour)
                y += row_height
            x += width + 5
        cv.text(arrow, x - 16, top)
        x = label(x)
        line(x)
        line(x + 3)
        x += 3
        cv.text(Text(plain('A-L-E')), x, 0)
        width, y = Text(plain('A-L-E')).width, top
        for r in range(len(cells)):
            text = Text(latex(self.row_sum(cells, kinds, r)))
            width = max(width, text.width)
            cv.text(text, x, y)
            y += row_height
        x += width
        for r in range(len(cells) + 1):
            cv.stroke(lines(((0, top + r * row_height), (x, top + r * row_height))), width=.5)
        line(x)

    def row_sum(self, cells, kinds, r):
        signs = [-1 if k in ('liability', 'equity') else 1 for k in kinds]
        if r == 0:
            terms = [s * (self.values and self.values(n.strip()) or 0) for n, s in zip(cells[0][1:], signs[1:]) if n.strip()]
            total_ = sum(terms)
            return f'{0 if total_ < 1e-4 * sum(map(abs, terms)) else total_:g}'
        return row_sum(cells, kinds, r)

    # plots ----------------------------------------------------------------
    def plot(self, i):
        cv, w, h = self.cv, self.num(i, 'width'), self.num(i, 'height')
        names = {k: self.word(i, k) for k in ('name', 'xlabel', 'ylabel', 'y1label')}
        n = (len(self.port_ids(i)) - 6) // 4
        for tag in ('logx', 'logy', 'subgrid'):
            if self.word(i, tag) == 'true':
                raise MkyError(f"render does not cover {tag} on a plot")
        if any(names.values()):
            cv.stroke(box(-w / 2 + 10, -h / 2, w - 20, h - 10))
        styles = []
        for s in i['palette'] if 'palette' in i else []:
            styles.append(tuple(float(s.findtext(f'colour/{k}')) for k in 'rgb'))
        colours = styles or PALETTE
        deg = 180
        ends = [(-.46, .49, -.4), (.45, .49, -.6), (-.49, .47, -.2), (-.49, -.49, .2), (.48, .47, 1.2), (.48, -.49, .8)]
        points = []
        for k, (x, y, turn) in enumerate(ends):
            points.append((x * w, y * h))
            triangle(cv, x * w, y * h, colours[k // 2 % len(colours)], turn * deg)
        dy, dx = h / n, w / (2 * n + 1)
        for k in range(2 * n):
            x, y = (-w / 2, w / 2)[k // n], (dy - h) / 2 + k % n * dy
            points.append((x, y))
            triangle(cv, x, y, colours[k % len(colours)], (0, 180)[k // n])
        for k in range(2 * n):
            x = dx - w / 2 + k * dx
            points.append((x, h / 2))
            triangle(cv, x, h / 2, colours[k % len(colours)], -90)
        x, y, z = self.spot(i)
        for p, (u, v) in zip(self.port_ids(i), points):
            self.ports[p] = x + z * u, y + z * v
        cv.save()
        cv.translate(-w / 2 + 10, -h / 2)
        self.axes(i, w - 20, h - 10, names, self.pens(i) if self.lines else None)
        cv.restore()

    def pens(self, i):
        """Each line of a plot after a run: which side, its points, its look and its name."""
        title = self.word(i, 'name')
        if math.isfinite(float(self.word(i, 'y1min') or 'nan')):
            raise MkyError(f"render does not cover y1min on plot '{title}' after a run")
        out, shared = [], self.word(i, 'plotType') or 'line'
        looks = list(i['palette']) if 'palette' in i else []
        for k, (side, xs, ys, name, *which) in enumerate(self.lines(self.word(i, 'id'))):
            run, k = which or (None, k)
            look = looks[k % len(looks)] if looks else None
            get = lambda tag, usual: (look.findtext(tag) if look is not None else None) or usual
            kind = get('plotType', 'automatic')
            kind = shared if kind == 'automatic' else kind
            kind = 'line' if kind == 'automatic' else kind
            if kind not in ('line', 'scatter', 'line_scatter'):
                raise MkyError(f"render does not cover a {kind} plot after a run ('{title}')")
            colour, dashes = self.look(look, k)
            out.append({'side': side, 'x': xs, 'y': ys, 'name': name, 'kind': kind, 'colour': colour, 'width': float(get('width', 1)),
                        'dashes': dashes, 'of': (run, k)})
            if run is not None:                         # several runs: the colour says which run, the dashes which variable
                out[-1].update(colour=PALETTE[run], dashes=[None, [5, 2], [2, 3], [5, 2, 2, 2]][k] if k < 4 else [3 * k, 2])
        return out

    def limits(self, i, pens):
        """The ends of the x, left and right axes; None for a side with no lines once the model has run."""
        out = []
        for lo, hi, points, usual in (('xmin', 'xmax', 'x', (-1.2, 1.6)), ('ymin', 'ymax', 0, (-1.2, 1.2)), ('y1min', 'y1max', 1, (-1.2, 1.2))):
            if pens is not None:
                seen = [v for p in pens if points == 'x' or p['side'] == points for v in p['x' if points == 'x' else 'y'] if math.isfinite(v)]
                if not seen:
                    out.append(None)
                    continue
                usual = around(min(seen), max(seen), points == 'x')
            ends = tuple(float(self.word(i, k)) if self.word(i, k) and math.isfinite(float(self.word(i, k))) else v for k, v in zip((lo, hi), usual))
            if ends[0] >= ends[1]:
                raise MkyError(f"render does not cover a plot whose {lo} is not below its {hi}" + (' before it runs' if pens is None else ''))
            out.append(ends)
        return out

    def axes(self, i, w, h, names, pens):
        """A plot. Before the model runs (pens is None) it has no lines, and axes just wider than -1 to 1 unless the model sets them."""
        cv, grid, percent = self.cv, self.word(i, 'grid') == 'true', self.word(i, 'ypercent') == 'true'
        n = (len(self.port_ids(i)) - 6) // 4
        if names['name']:
            rows, used = [Text(latex(x) or plain(' '), .05 * h) for x in names['name'].split('\n')], 0
            for text in rows:
                cv.text(text, (w - max(t.width for t in rows)) / 2, used)
                used += text.height
            used = min(used, h / 2)
            cv.translate(0, used)
            h -= used
        limits = self.limits(i, pens)
        if limits[0] is None or limits[1:] == [None, None]:
            text = Text(plain('no data'))
            cv.text(text, (w - text.width) / 2, (h - text.height) / 2)
            return
        size = .6 * .06 * h / 1.06
        if names['xlabel']:
            text = Text(latex(names['xlabel'], 'regular'), size)
            cv.text(text, w / 2 - text.width / 2, h / 2 + .48 * h - text.height)
        if names['ylabel']:
            text = Text(latex(names['ylabel'], 'regular'), size)
            cv.text(text, text.height / 2, h / 2 + text.width / 2, angle=-90)
        if names['y1label']:
            text = Text(latex(names['y1label'], 'regular'), size)
            cv.text(text, w - 1.5 * text.height, h / 2 + text.width / 2, angle=-90)
        cv.save()
        full, room = (w, h), .1 * h / 1.06
        left, right, low = (room if names[k] else 0 for k in ('ylabel', 'y1label', 'xlabel'))
        w, h = w - left - right, h - low
        cv.translate(left, 0)
        cv.clip_to(0, 0, w, h)
        cv.stroke(box(0, 0, w, h))
        (x0, x1), *sides = limits
        across, up = (lambda x: (x - x0) / (x1 - x0) * w), [s and (lambda y, a=s[0], b=s[1]: h - (y - a) / (b - a) * h) for s in sides]
        size = lambda runs: Text(runs, .024 * h)
        grey = lambda a, b: cv.stroke(lines((a, b)), (.5, .5, .5), opacity=.5) if grid else None
        if sides[0]:
            marks, times = axis(*sides[0], percent)
            if times:
                cv.text(size(times), .01 * w, 0)
            for t, label in marks:
                y = up[0](t)
                if h - y < .04 * h:
                    continue
                cv.stroke(lines(((0, y), (.04 * w, y))))
                cv.text(size(plain(label)), 0, y)
                grey((0, y), (w, y))
        if sides[1] and (pens is not None or any(p in self.ends for p in self.port_ids(i)[6:6 + 2 * n])):
            marks, times = axis(*sides[1], percent)
            inward = lambda text: w - text.width / text.height * .04 * w - .05 * w
            if times:
                cv.text(size(times), inward(size(plain('XXXXX'))), 0)
            for t, label in marks:
                y, text = up[1](t), size(plain(label))
                if h - y < .04 * h:
                    continue
                cv.stroke(lines(((w, y), (.95 * w, y))))
                cv.text(text, inward(text), y)
                if not sides[0]:
                    grey((0, y), (w, y))
        for p in pens or []:
            if up[p['side']]:
                self.line(p, x0, x1, sides[p['side']], across, up[p['side']], w, h if sides[0] else 0)
        upright = self.markers(i, pens, x0, x1) if pens is not None else []
        for p in upright:
            x = across(p['x'])
            cv.stroke(lines(((x, .9999 * h), (x, .0001 * h))), p['colour'], p['width'], p['dashes'])
        # Minsky leaves the marks off the time axis of a plot with nothing on the left, and flattens the squares that end its lines
        marks, times = axis(x0, x1)
        if not sides[0]:
            for t, _ in marks:
                grey((across(t), h), (across(t), 0))
            marks, times = [], []
        if times:
            cv.text(size(times), .85 * w, .88 * h)
        for t, label in marks:
            x, text = across(t), size(plain(label))
            if x < 0:
                continue
            cv.stroke(lines(((x, h), (x, .96 * h))))
            cv.fill(box(x, .92 * h, text.width, text.height), (1, 1, 1), .4)
            cv.text(text, x, .92 * h)
            grey((x, h), (x, 0))
        cv.restore()
        if pens and (self.runs or self.word(i, 'legend', 'false') != 'false'):
            self.legend(i, pens + upright * (not self.runs), *full)

    def markers(self, i, pens, x0, x1):
        """The upright lines within the axis, each at the last value of a variable; of several runs, the lines of all."""
        looks, k, out = list(i['palette']) if 'palette' in i else [], len({p['of'][1] for p in pens}), []
        for name in i['verticalMarkers'] if 'verticalMarkers' in i else []:
            for x, said in self.marks(name.text or ''):
                if x0 <= x <= x1 and not (self.runs and any(x == p['x'] for p in out)):
                    look = looks[(k + len(out)) % len(looks)] if looks and not self.runs else None
                    colour, dashes = self.look(look, k + len(out)) if look is not None else ((.55, .55, .55), [5, 2])
                    out.append({'x': x, 'name': said, 'colour': colour, 'width': float((look.findtext('width') if look is not None else None) or 1), 'dashes': dashes})
        return out

    @staticmethod
    def look(style, k):
        """The colour and dashes of a line."""
        colour = tuple(float(style.findtext(f'colour/{c}')) for c in 'rgb') if style is not None else PALETTE[k % len(PALETTE)]
        return colour, {'dash': [5, 2], 'dot': [2, 3], 'dashDot': [5, 2, 2, 2]}.get(style.findtext('dashStyle') if style is not None else None)

    def line(self, p, x0, x1, ends, across, up, w, h):
        cv = self.cv
        points = [(across(x), up(y), x0 <= x <= x1 and ends[0] <= y <= ends[1]) if math.isfinite(x) and math.isfinite(y) else None
                  for x, y in zip(p['x'], p['y'])]
        if p['kind'] != 'scatter' and len(points) > 1:
            path, pen = [], None
            for a, b in zip(points, points[1:]):
                if a and b and a[2] and b[2]:
                    path += ([] if pen is a else [('M', a[:2])]) + [('L', b[:2])]
                    pen = b
            if points[-1]:
                x, y, _ = points[-1]
                path += polygon((x, y), (x + .01 * w, y), (x + .01 * w, y - .01 * h), (x, y - .01 * h))
            if path:
                cv.stroke(path, p['colour'], p['width'], p['dashes'])
        if p['kind'] != 'line':
            for q in points:
                if q and q[2]:
                    cv.fill(circle(*q[:2], 1.5 * p['width']), p['colour'])

    def legend(self, i, pens, w, h):
        """Drawn over everything else, and free to reach past the frame."""
        where, at = self.word(i, 'legend'), i.get('legendGeometry')
        get = lambda tag, usual: float((at.findtext(tag) if at is not None else None) or usual)
        x, y = {'left': (.1, .95), 'right': (.9, .95)}.get(where) or (get('legendLeft', .1), get('legendTop', .95))
        x, y, size = x * w, h - y * h, 2 * get('legendFontSz', .03) * h
        if self.runs:
            kinds = [{**p, 'colour': BLACK} for p in pens if p['of'][0] == 0]
            pens = [{**kinds[0], 'colour': PALETTE[r], 'dashes': None, 'name': n} for r, n in enumerate(self.runs)] + (kinds if len(kinds) > 1 else [])
        rows = [(p, Text(latex(p['name'], 'regular' if self.runs else 'italic'), size)) for p in pens if p['name']]
        if not rows:
            return
        deep = math.ceil(len(rows) / 2) if self.runs and get('legendTop', .95) > 1.001 else len(rows)       # above the frame there is room for two columns
        wide = max(t.width for _, t in rows) + .06 * w
        frame = box(x, y, wide * math.ceil(len(rows) / deep), 1.5 * size * deep)
        self.cv.stroke(frame)
        self.cv.fill(frame, (1, 1, 1), .7)
        for k, (p, text) in enumerate(rows):
            u, v = x + k // deep * wide, y + k % deep * 1.5 * size
            self.cv.stroke(lines(((u, v + .8 * size), (u + .05 * w, v + .8 * size))), p['colour'], p['width'], p['dashes'])
            self.cv.text(text, u + .06 * w, v, p['colour'])

    # wires ----------------------------------------------------------------
    def wire(self, e):
        ends = [self.ports.get(e.findtext(k)) for k in ('from', 'to')]
        if None in ends:
            raise MkyError(f"wire {e.findtext('id')} is not attached to anything drawn")
        (x0, y0), (x1, y1) = ends
        saved = [float(v.text) for v in e.iterfind('coords/float')]
        kept = list(zip(saved[::2], saved[1::2]))
        size = math.dist(kept[0], kept[-1]) if len(kept) > 2 else 0
        k = math.dist(*ends) / size if size else 0          # the bends keep their shape when an end has moved
        knots = [(x0, y0), *((x0 + k * (u - kept[0][0]), y0 + k * (v - kept[0][1])) for u, v in kept[1:-1] if k), (x1, y1)]
        path = [('M', knots[0])]
        if len(knots) == 2:
            path.append(('L', knots[1]))
        else:
            path += curve(knots)
        self.cv.stroke(path, width=self.thin)
        turn = math.degrees(math.atan2(knots[-1][1] - knots[-2][1], knots[-1][0] - knots[-2][0]))
        self.cv.save()
        self.cv.translate(x1, y1)
        self.cv.rotate(turn)
        self.cv.scale(self.thin)
        self.cv.fill(polygon((0, 0), (-5, -3), (-3, 0), (-5, 3)))
        self.cv.restore()


class Box:
    """A group: what is inside it, the names on its edges, and how far that is shrunk to fit."""

    def __init__(self, picture, e, by_id, shown, zoom):
        ids = lambda tag: [x.text for x in e.iterfind(f'{tag}/int')]
        self.x, self.y, self.w, self.h = (float(e.findtext(k) or 0) for k in ('x', 'y', 'width', 'height'))
        self.title, self.items, self.zoom = e.findtext('name') or '', {*ids('items')}, zoom
        turn = float(e.findtext('rotation') or 0) % 360
        if turn not in (0, 180):
            raise MkyError(f'render does not cover a group turned by {turn:g} degrees ({self.title})')
        self.way = -1 if turn else 1                    # turned right round, with its names and its plot kept upright
        if any(n not in by_id for n in self.items):
            raise MkyError(f'render does not cover a group inside a group ({self.title})')
        self.left, self.right = ([by_id[n] for n in ids(tag)] for tag in ('inVariables', 'outVariables'))
        self.edges, self.face = {*ids('inVariables'), *ids('outVariables')}, by_id.get(e.findtext('displayPlot'))
        self.items |= self.edges
        self.ports = {p for n in self.items for p in picture.port_ids(by_id[n])}
        final, picture.cv = picture.cv, Canvas()        # drawn once out of sight, to know how much room it takes
        for i in shown:
            if picture.word(i, 'id') in self.items and picture.word(i, 'id') not in self.edges:
                picture.draw(i, by_id)
        self.content, picture.cv = picture.cv.ink(), final
        a, b, c, d = self.content
        self.margins = [max([10, *(2 * self.half(picture, i)[0] + 5 for i in names)]) for names in (self.left, self.right)]
        self.inner = min(1, (self.w - sum(self.margins)) / (c - a), self.h / (d - b))
        self.open = zoom * self.inner > 1
        self.scale = (zoom * self.inner if self.open else min(zoom, 1)) / zoom      # of the names on the edges
        self.margins = [max(10 / zoom, m * self.scale) for m in self.margins]

    @staticmethod
    def half(picture, i):
        text = Text(latex(shown_name(picture.word(i, 'name'))))
        return max(text.width / 2, picture.num(i, 'width') / 2), max(text.height / 2, picture.num(i, 'height') / 2), text

    def edge(self, picture, names, x, scale):
        """The names on an edge: the first in the middle, then above and below by turns. No values, as they would not fit."""
        cv, sizes = picture.cv, [self.half(picture, i) for i in names]
        for i, (w, h, text), y in zip(names, sizes, edge_rows([h for _, h, _ in sizes])[0]):
            y *= self.way
            cv.save()
            cv.translate(self.x + x, self.y + y * scale)
            cv.scale(scale)
            cv.text(text, -w + 1, -h + 2, BLACK if picture.word(i, 'name').startswith(':') else BLUE)
            kind = i['type'].text.split(':')[-1]
            cv.stroke(polygon(*((self.way * u, v) for u, v in ((-w, -h), *([(-w + 2, 0)] if kind in ('flow', 'tempFlow') else []), (-w, h), (w, h), (w + 2, 0), (w, -h)))), BLUE if kind == 'parameter' else RED)
            cv.restore()
            for p, u in zip(picture.port_ids(i), (w, -w + 2)):
                picture.ports[p] = self.x + x + self.way * u * scale, self.y + y * scale

    def draw(self, picture, by_id):
        cv, w, h, (l, r) = picture.cv, self.w, self.h, self.margins
        cv.save()
        cv.translate(self.x, self.y)
        cv.scale(self.way)
        cyan, m = (0, 1, 1), 10 * self.scale
        for x, side, names in ((-w / 2, 1, self.left), (w / 2, -1, self.right)):
            wide, y = l if side > 0 else r, self.notch(picture, names)
            tip = (wide - 4, wide) if side > 0 else (wide + 2, wide - 2)
            cv.fill(polygon((x, -h / 2), (x, y - m), (x + side * tip[0], y - m), (x + side * tip[1], y), (x + side * tip[0], y + m), (x, y + m),
                            (x, h / 2), (x + side * wide, h / 2), (x + side * wide, -h / 2)), cyan, .5)
        for y in (-h / 2 - 10, h / 2):
            cv.fill(box(-w / 2, y, w, 10), cyan, .5)
        cv.stroke(box(-w / 2 + l, -h / 2, w - l - r, h), width=1 / self.zoom)
        if not self.open:
            cv.save()
            cv.clip_to(-w / 2 + l, -h / 2, w - l - r, h)
            if self.way < 0:
                cv.translate(w / 2 - r, h / 2)
                cv.scale(-1)
            else:
                cv.translate(-w / 2 + l, -h / 2)
            cv.scale((w - l - r) / w, 1)
            if self.face is None:
                group_face(cv, w, h)
            else:
                names = {k: picture.word(self.face, k) for k in ('name', 'xlabel', 'ylabel', 'y1label')}
                picture.axes(self.face, w, h, names, picture.pens(self.face) if picture.lines else None)
            cv.restore()
        cv.restore()
        for names, x in ((self.left, self.way * (l / 2 - w / 2)), (self.right, self.way * (w / 2 - r / 2))):
            self.edge(picture, names, x, self.scale)
        if self.title:
            text = Text(latex(self.title, 'regular'))
            cv.save()
            cv.translate(self.x, self.y)
            cv.text(text, -text.width / 2 - 1, text.height / 2 - 7 - h / 2, (.75, .75, .75) if self.open else BLACK)
            cv.restore()

    def notch(self, picture, names):
        """Where the edge has a gap for one more name."""
        tall = [2 * self.half(picture, i)[1] * self.scale + 3 for i in names]
        if not tall:
            return 0
        up, down = -tall[0] / 2, -tall[0] / 2
        for k, t in enumerate(tall):
            up, down = (up - t, down) if k % 2 else (up, down + t)
        return up - tall[-1] / 2 if len(tall) % 2 else down + tall[-1] / 2


def group_face(cv, w, h):
    """The picture Minsky puts on a folded group that has no plot to show."""
    k = min(w / 425, h / 300)
    cv.translate((w - 425 * k) / 2, (h - 300 * k) / 2)
    cv.scale(k)
    cv.translate(-8, -10)
    pale, x, y, r, c = (.812, .906, .898), 28.3, 28.3, 43.2, 23.9
    X, Y = 410, 287.6
    cv.fill([('M', (x + r, y)), ('C', (x + r - c, y), (x, y + r - c), (x, y + r)), ('L', (x, Y - r)), ('C', (x, Y - r + c), (x + r - c, Y), (x + r, Y)), ('L', (X - r, Y)),
             ('C', (X - r + c, Y), (X, Y - r + c), (X, Y - r)), ('L', (X, y + r)), ('C', (X, y + r - c), (X - r + c, y), (X - r, y)), ('Z',)], (.906, .953, .949))
    for shape, colour, width in ((((140.2, 88.6), (82.9, 122), (82.3, 53.5)), BLUE, 2.9), (((345.5, 165.2), (288.1, 198.1), (287.5, 129.6)), BLUE, 1.4),
                                 (((75.1, 219.1), (126.4, 219.1), (143.5, 238.9), (126.4, 258.7), (75.1, 258.7), (92.2, 238.9)), RED, 1.4)):
        cv.fill(polygon(*shape), pale)
        cv.stroke(polygon(*shape), colour, width)
    for ends in (((140.2, 87.2), (247.6, 87.2), (247.6, 129.6), (272.1, 129.6)), ((143.5, 238.9), (223.1, 238.9), (223.1, 195.7), (272.2, 195.7)),
                 ((345.1, 165.1), (378.3, 165.1)), ((54.6, 64.3), (68.6, 64.3)), ((52.8, 111.1), (66.9, 111.1))):
        cv.stroke(lines(*zip(ends, ends[1:])), width=1.4)
    for u, v in ((287.6, 129.6), (287.6, 195.7), (84.1, 64.3), (82.3, 111.1)):
        cv.fill(polygon((u, v), (u - 16.2, v - 5.4), (u - 16.2, v + 5.4)))
    for u, v in ((383, 165.2), (49.9, 64.4), (48.1, 111.2)):
        cv.fill(circle(u, v, 5.4))


def around(lo, hi, is_x):
    """The axis Minsky gives values from lo to hi."""
    gap, size = hi - lo, abs(lo) + abs(hi)
    if is_x:
        lo, hi = (lo - .1 * gap, hi + .3 * gap) if gap > 0 else (-1.0, 1.0)
    elif size < 1e-300:
        lo, hi = -1.0, 1.0
    elif gap >= 1e-4 * size:
        lo, hi = lo - .1 * gap, hi + .1 * gap
    else:
        lo, hi = (2 * lo, 0.0) if hi < 0 else (0.0, 2 * hi)
    step, first = spacing(lo, hi)
    return (first if hi - first > 100 * step else lo), hi                   # or a line at rest but for rounding would get marks without end


def axis(lo, hi, percent=False):
    """The marks on an axis as (value, label), and what the labels are in units of, if not 1."""
    at = ticks(lo, hi)
    if len(at) < 2:
        return [(t, f'{t:g}') for t in at], []
    power = math.floor(math.log10(at[1] - at[0]) + 1e-9)
    unit = 10.0 ** power
    if abs(power) < 3:
        whole = [unit * math.floor(t / unit + .5) for t in at]
        return [(t, f'{100 * v:g}%' if percent else f'{v:g}') for t, v in zip(at, whole)], []
    return [(t, str(math.floor(t / unit + .5))) for t in at], plain(f'×{unit:g}') if abs(power) == 3 else times_ten(power)


def spacing(lo, hi, most=10):
    """How far apart Minsky's marks on an axis are, and where they begin."""
    gap = hi - lo
    scale = 10.0 ** max(int(math.log10(gap)), int(.25 * math.log10(max(abs(lo), abs(hi)))))
    step = scale
    while gap < 3 * step:
        step *= .1
    step *= 10 if gap > 5 * most * step else 5 if gap > 2 * most * step else 2 if gap > most * step else 1
    return step, scale * int(lo / scale)


def ticks(lo, hi):
    """Where Minsky marks an axis."""
    step, t = spacing(lo, hi)
    out = []
    while t < hi:
        out.append(step * math.floor(t / step + .5))
        t += step
    return out


def curve(knots):
    """The smooth curve Minsky draws through a wire's handles."""
    n = len(knots) - 1
    up, first = [0.0] * n, [None] * n
    for i in range(n):
        low, mid = (0, 2) if i == 0 else (1, 4) if i < n - 1 else (2, 7)
        k, k1 = knots[i], knots[i + 1]
        goal = [a + 2 * b if i == 0 else 8 * a + b if i == n - 1 else 2 * (2 * a + b) for a, b in zip(k, k1)]
        div = mid - low * (up[i - 1] if i else 0)
        up[i] = 1 / div
        first[i] = [(g - (low * p if i else 0)) / div for g, p in zip(goal, first[i - 1] if i else goal)]
    for i in range(n - 2, -1, -1):
        first[i] = [a - up[i] * b for a, b in zip(first[i], first[i + 1])]
    second = [[2 * k - a for k, a in zip(knots[i + 1], first[i + 1])] for i in range(n - 1)]
    second.append([(k + a) / 2 for k, a in zip(knots[n], first[n - 1])])
    return [('C', tuple(first[i]), tuple(second[i]), knots[i + 1]) for i in range(n)]


def by_class(cells, kinds):
    """Minsky sorts a table's columns into assets, liabilities and equity, and adds an empty one where a class has none."""
    order = ('asset', 'liability', 'equity')
    found = {k: [] for k in order}
    for c in range(1, len(cells[0])):
        if cells[0][c]:
            k = kinds[c] if c < len(kinds) else 'asset'
            found[k if k in found else 'asset'].append([row[c] for row in cells])
    columns_ = [(k, col) for k in order for col in found[k] or [[''] * len(cells)]]
    return [[row[0], *(col[r] for _, col in columns_)] for r, row in enumerate(cells)], ['noAssetClass', *(k for k, _ in columns_)]


def is_opening(name):
    return re.sub(r'\s', '', name).lower() in ('initialconditions', 'initialcondition')


def plain_name(name):
    return name.lstrip(':')


# Output ---------------------------------------------------------------------

def to_svg(cv, page, scale=1.0):
    x0, y0, w, h = page
    short = lambda v: f'{v:.2f}'.rstrip('0').rstrip('.').replace('-0', '0') if abs(v) < .005 else f'{v:.2f}'.rstrip('0').rstrip('.')
    spell = lambda path: ''.join(s[0] + ' '.join(f'{short(x - x0)} {short(y - y0)}' for x, y in s[1:]) for s in path)
    shade = lambda c: '#' + ''.join(f'{round(255 * v):02x}' for v in c)
    glyphs, clips, body = {}, {}, []
    for kind, what, colour, opacity, width, dashes, clip in cv.shapes:
        extra = f' fill-opacity="{opacity:g}"' if kind == 'fill' and opacity < 1 else f' stroke-opacity="{opacity:g}"' if opacity < 1 else ''
        if clip:
            extra += f' clip-path="url(#c{clips.setdefault(clip, len(clips))})"'
        if kind == 'glyph':
            c, style, m, x, y, wide = what
            k = glyphs.setdefault((c, style, tuple(round(v, 4) for v in m), wide), len(glyphs))
            use = f'<use href="#g{k}" x="{short(x - x0)}" y="{short(y - y0)}" fill="{shade(colour)}"/>'
            body.append(f'<g{extra}>{use}</g>' if clip else use)
        elif kind == 'fill':
            body.append(f'<path d="{spell(what)}" fill="{shade(colour)}"{extra}/>')
        else:
            if dashes:
                extra += f' stroke-dasharray="{" ".join(map(short, dashes))}"'
            body.append(f'<path d="{spell(what)}" fill="none" stroke="{shade(colour)}" stroke-width="{short(width)}"{extra}/>')
    defs = [f'<path id="g{k}" d="' + ''.join(s[0] + ' '.join(f'{u:.2f} {v:.2f}' for u, v in s[1:]) for s in glyph_path((c, style, m, 0, 0, wide))) + '"/>'
            for (c, style, m, wide), k in glyphs.items()]
    defs += [f'<clipPath id="c{k}"><path d="{spell(box(a, b, c - a, d - b))}"/></clipPath>' for (a, b, c, d), k in clips.items()]
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w * scale:g}" height="{h * scale:g}" viewBox="0 0 {w} {h}">\n'
            f'<rect width="{w}" height="{h}" fill="#fff"/>\n<defs>\n' + '\n'.join(defs) + '\n</defs>\n' + '\n'.join(body) + '\n</svg>\n')


def coverage(loops, np):
    """How much of each pixel some closed shapes cover: (left, top, array of 0 to 1)."""
    a = np.array([p for q in loops for p in q[:-1]], float)
    b = np.array([p for q in loops for p in q[1:]], float)
    x0, y0 = np.floor(np.minimum(a.min(0), b.min(0))).astype(int)
    x1, y1 = np.ceil(np.maximum(a.max(0), b.max(0))).astype(int)
    a, b = a - (x0, y0), b - (x0, y0)

    def split(a, b, axis):
        """Cut every edge where it crosses a pixel boundary."""
        lo, hi = np.minimum(a[:, axis], b[:, axis]), np.maximum(a[:, axis], b[:, axis])
        first = np.floor(lo) + 1
        cuts = np.maximum(np.ceil(hi) - first, 0).astype(int)
        of = np.repeat(np.arange(len(a)), cuts + 1)
        k = np.arange(len(of)) - np.repeat(np.cumsum(cuts + 1) - cuts - 1, cuts + 1)
        run = np.where(hi > lo, hi - lo, 1)
        t0 = np.where(k == 0, 0, (first[of] + k - 1 - lo[of]) / run[of])
        t1 = np.where(k == cuts[of], 1, (first[of] + k - lo[of]) / run[of])
        up = a[of, axis] > b[of, axis]
        t0, t1 = np.where(up, 1 - t1, t0), np.where(up, 1 - t0, t1)
        d = b - a
        return a[of] + d[of] * t0[:, None], a[of] + d[of] * t1[:, None]
    keep = a[:, 1] != b[:, 1]
    a, b = a[keep], b[keep]
    shape = (y1 - y0 + 1, x1 - x0 + 2)
    if not len(a):
        return x0, y0, np.zeros(shape)
    p, q = split(*split(a, b, 1), 0)
    dy = q[:, 1] - p[:, 1]
    row = np.clip(np.floor((p[:, 1] + q[:, 1]) / 2).astype(int), 0, shape[0] - 1)
    mid = (p[:, 0] + q[:, 0]) / 2
    col = np.clip(np.floor(mid).astype(int), 0, shape[1] - 2)
    part = mid - col
    size = shape[0] * shape[1]
    flat_ = np.bincount(row * shape[1] + col, dy * (1 - part), size) + np.bincount(row * shape[1] + col + 1, dy * part, size)
    return x0, y0, np.minimum(np.abs(np.cumsum(flat_.reshape(shape), 1)), 1)


def outline_stroke(path, width, dashes):
    """The area a line covers, as closed shapes that all turn the same way."""
    out, r = [], width / 2
    for points in flat(path):
        closed = len(points) > 2 and points[0] == points[-1]
        points = [p for i, p in enumerate(points) if i == 0 or p != points[i - 1]]
        if len(points) < 2:
            continue
        pieces = [(points, closed)]
        if dashes:
            pieces, line, on, left, k = [], [points[0]], True, dashes[0], 0
            for a, b in zip(points, points[1:]):
                gone, size = 0, math.dist(a, b)
                while size - gone > left:
                    gone += left
                    p = a[0] + (b[0] - a[0]) * gone / size, a[1] + (b[1] - a[1]) * gone / size
                    if on:
                        pieces.append((line + [p], False))
                    line, on, k = [p], not on, (k + 1) % len(dashes)
                    left = dashes[k]
                left -= size - gone
                line.append(b)
            if on and len(line) > 1:
                pieces.append((line, False))
        for points, closed in pieces:
            sides = []
            for a, b in zip(points, points[1:]):
                size = math.dist(a, b)
                if size:
                    nx, ny = (a[1] - b[1]) / size * r, (b[0] - a[0]) / size * r
                    sides.append((a, b, nx, ny))
                    out.append([(a[0] + nx, a[1] + ny), (a[0] - nx, a[1] - ny), (b[0] - nx, b[1] - ny), (b[0] + nx, b[1] + ny), (a[0] + nx, a[1] + ny)])
            for (_, p, ax, ay), (_, _, bx, by) in zip(sides, sides[1:] + (sides[:1] if closed else [])):
                turn = ax * by - ay * bx
                if abs(turn) < 1e-9 * r * r:
                    continue
                s = -1 if turn > 0 else 1
                u, v = (p[0] + s * ax, p[1] + s * ay), (p[0] + s * bx, p[1] + s * by)
                dot = r * r + ax * bx + ay * by
                tip = (p[0] + s * (ax + bx) * r * r / dot, p[1] + s * (ay + by) * r * r / dot) if dot > .02 * r * r else None
                ring = [p, u, *([tip] if tip else []), v, p]
                out.append(ring if s < 0 else ring[::-1])
    return out


def to_png(cv, page, scale=1.0, progress=None):
    import numpy as np
    x0, y0, w, h = page
    w, h = math.ceil(w * scale), math.ceil(h * scale)
    if w * h > 2e8:
        raise MkyError(f'the picture would be {w} x {h} pixels; use a smaller scale, or an area of the canvas')
    ink, masks = np.full((h, w, 3), 255, np.uint8), {}
    move = lambda points: [((x - x0) * scale, (y - y0) * scale) for x, y in points]

    def paint(left, top, mask, colour, opacity, clip):
        lo_x, lo_y, hi_x, hi_y = 0, 0, w, h
        if clip:
            lo_x, lo_y = max(lo_x, round((clip[0] - x0) * scale)), max(lo_y, round((clip[1] - y0) * scale))
            hi_x, hi_y = min(hi_x, round((clip[2] - x0) * scale)), min(hi_y, round((clip[3] - y0) * scale))
        a, b = max(left, lo_x), max(top, lo_y)
        c, d = min(left + mask.shape[1], hi_x), min(top + mask.shape[0], hi_y)
        if a < c and b < d:
            m = (mask[b - top:d - top, a - left:c - left] * opacity)[..., None].astype(np.float32)
            under = ink[b:d, a:c]
            ink[b:d, a:c] = under + (255 * np.array(colour, np.float32) - under) * m + .5
    for k, (kind, what, colour, opacity, width, dashes, clip) in enumerate(cv.shapes):
        if progress and k % 500 == 0:
            progress(k, len(cv.shapes))
        if kind == 'glyph':
            c, style, m, x, y, wide = what
            (x, y), = move([(x, y)])
            if not (-99 * scale < x < w + 99 * scale and -99 * scale < y < h + 99 * scale):
                continue
            left, top = math.floor(x), math.floor(y)
            sub = round((x - left) * 4) / 4, round((y - top) * 4) / 4
            key = c, style, tuple(round(v, 3) for v in m), sub
            if key not in masks:
                at = glyph_path((c, style, tuple(v * scale for v in m), *sub, wide))
                loops = [q + q[:1] for q in flat(at)]
                masks[key] = coverage(loops, np)
            a, b, mask = masks[key]
            paint(left + a, top + b, mask, colour, opacity, clip)
            continue
        path = [(s[0], *move(s[1:])) for s in what]
        points = [p for s in path for p in s[1:]]
        if max(p[0] for p in points) < -9 or max(p[1] for p in points) < -9 or min(p[0] for p in points) > w + 9 or min(p[1] for p in points) > h + 9:
            continue
        loops = [q + q[:1] for q in flat(path)] if kind == 'fill' else outline_stroke(path, width * scale, [d * scale for d in dashes] if dashes else None)
        if loops:
            paint(*coverage(loops, np), colour, opacity, clip)
    raw = np.empty((h, w * 3 + 1), np.uint8)
    raw[:, 0] = 0
    raw[:, 1:] = ink.reshape(h, -1)
    chunk = lambda tag, data: struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw.tobytes(), 6)) + chunk(b'IEND', b''))


class Shown:
    """What Minsky shows on a model: its opening values or, given the result of a run, its last ones and the lines in its plots."""

    def __init__(self, source, text, files=None, result=None):
        self.reader = Reader(text)
        r = Runner(self.reader.spec(), files)
        self.m = r.m
        everything = {*r.m.order}                       # one without a value is shown as ???
        self.env, self.series = r.opening({}), None
        if result is None:
            r._fill(r._fill(self.env, r.constant, everything), r.varying, everything)
            return
        whose = {n: n for n in result if n != 't'}      # .mky text is read the same way each time, but a spec can use other names
        if isinstance(source, dict):
            labels = {n: (None, d['label']) for n, d in Model(source, files).info.items()}
            whose = {n: self.reader.ids[labels[n]] for n in result if labels.get(n) in self.reader.ids}
        self.series = {'t': result.get('t'), **{own: result[n] for n, own in whose.items()}}
        missing = [n for n in (*r.m.params, *r.m.states) if n not in self.series and n not in r.m.whole and not isinstance(self.env[n], dict)]
        if not self.series['t'] or missing:
            raise MkyError('result does not come from a run of this model' + (f": it has no {', '.join(missing[:5])}" if missing else ''))
        last = {n: v[-1] for n, v in self.series.items() if n != 't'}
        self.env.update({n: last[n] for n in (*r.m.params, *r.m.states) if n in last})
        self.env[None] = self.series['t'][-1]
        r._fill(r._fill(self.env, r.constant, everything), r.varying, everything)
        self.env.update(last)

    def lines(self, plot):
        """The lines of a plot, in the order Minsky counts them: (0 left or 1 right, x, y, name)."""
        left, right, xs = self.reader.pens[plot]
        for n, _ in (*left, *right, *xs):
            if n not in (self.series or ()) and not self.along(n):
                raise MkyError(f"render cannot fill in a plot of {n}, which holds a whole series or is not in the result")
        x = self.series[xs[0][0] if xs else 't'] if self.series else None
        return [(side, *((list(map(float, self.env[n])), [*self.env[n].values()]) if self.along(n) else (x, self.series[n])), name) for side, group in enumerate((left, right)) for n, name in group]

    def along(self, n):
        return 'along' in self.m.params.get(n, {})

    def at_once(self):
        """Whether every plot shows numbers that are in the file, which Minsky draws without a run."""
        pens = [n for left, right, _ in self.reader.pens.values() for n, _ in (*left, *right)]
        return bool(pens) and all(map(self.along, pens))

    def marks(self, name):
        """Where a marker with this variable's name goes, and what the legend calls it. Minsky ignores one that is not in the model."""
        n = self.reader.ids.get((None, name))
        if n is None or self(name) is None:
            return []
        return [(self(name), next((t for i in self.reader.copies[n] if (t := i.findtext('tooltip'))), name))]

    def __call__(self, name):
        v = self.env.get(self.reader.ids.get((None, plain_name(name)), ''))
        return None if v is None or isinstance(v, dict) or getattr(v, 'ndim', 0) else float(v)

    def switch(self, port, item):
        """Which case a switch is set to."""
        v = evaluate(self.reader.one(port, item), self.env)
        return 0 if isinstance(v, dict) or v != v else v


def render(source, kind='png', files=None, scale=1.0, area=None, values=True, progress=None, result=None, tab=None, view=None, group=None):
    """
    Draw a model as Minsky shows it once loaded: every box, port, wire, table and plot where Minsky puts it, at the size Minsky
    gives it. source is a spec or .mky text. Returns the bytes of a PNG, which needs numpy, or the text of an SVG.
    area (left, top, width, height) draws part of the canvas, in the units of x and y in the .mky. values=False leaves out
    the numbers on variables, and so can draw a model that run cannot solve. result is what run returned for the same source:
    the plots are then filled in, and variables show their last values, as in Minsky when a run has stopped. result can also
    hold several runs, as compare returns them: {name: run}. Plots then show them all, and variables show no values.
    tab draws one of the file's tabs instead of the canvas, by its title, at the zoom it opens with. view draws what one of its bookmarks shows, by its name
    with or without the number. group draws one of its groups opened on its own, by its name.
    """
    if kind not in ('png', 'svg'):
        raise MkyError(f"render makes png or svg, not {kind!r}")
    if not (_is_number(scale) and 0 < float(scale) < math.inf):
        raise MkyError('scale must be more than 0')
    if (area is not None) + (tab is not None) + (view is not None) + (group is not None) > 1:
        raise MkyError('draw an area, a tab, a view or a group, one at a time')
    text = build(source, files) if isinstance(source, dict) else source
    root, page, scale, more = parse_xml(text), None, float(scale), {}
    if group is not None:
        more['group'] = picked('group', group, {e.findtext('name') or '': e for e in root.iterfind('groups/Group')}).findtext('id')
    if tab is not None:
        tabs = [e for e in root.iterfind('publicationTabs/PublicationTab') if e.find('items') is not None and len(e.find('items'))]
        page = picked('tab', tab, {e.findtext('name') or '': e for e in tabs})
        scale *= float(page.findtext('zoomFactor') or 1)
    if view is not None:
        spots = {e.findtext('name') or '': e for e in root.iterfind('bookmarks/Bookmark')}
        spot = picked('view', view, {**{untitled(n): e for n, e in spots.items()}, **spots}, spots)
        x, y, zoom = (float(spot.findtext(k)) for k in ('x', 'y', 'zoom'))
        area, scale = (-x / zoom, -y / zoom, WINDOW[0] / zoom, WINDOW[1] / zoom), scale * zoom
        more['zoom'] = zoom
    if result and 't' not in result and all(isinstance(r, dict) and 't' in r for r in result.values()):
        if len(result) > len(PALETTE):
            raise MkyError(f'render can tell {len(PALETTE)} runs apart, not {len(result)}; leave some out')
        each = [Shown(source, text, files, r) for r in result.values()]
        cv = Picture(root, None, lambda plot: [(*x, r, k) for r, f in enumerate(each) for k, x in enumerate(f.lines(plot))], list(result),
                     lambda name: [x for f in each for x in f.marks(name)], page, **more).cv
    else:
        shown = Shown(source, text, files, result) if values or result is not None else None
        cv = Picture(root, shown if values else None, shown.lines if result is not None or shown and shown.at_once() else None, (), shown.marks if result is not None else None, page, **more).cv
    if area is None:
        left, top, right, bottom = cv.whole()
        area = left, top, right - left, bottom - top
    if len(area) != 4 or min(area[2:]) <= 0:
        raise MkyError('area is left, top, width and height, and the last two must be more than 0')
    return to_svg(cv, area, scale) if kind == 'svg' else to_png(cv, area, scale, progress)


def picked(what, name, things, names=None):
    if name not in things:
        listed = ', '.join(map(repr, names or things))
        raise MkyError(f'there is no {what} {name!r}; this file has {listed}' if listed else f'there is no {what} {name!r}, because this file has none')
    return things[name]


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


def save(content, path):
    path = Path(path).expanduser()
    path.write_bytes(content) if isinstance(content, bytes) else path.write_text(content, encoding='utf-8')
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
        if not _is_number(v) and (n.strip() != SCENARIO or not v):
            raise MkyError(f'cannot read setting {x!r}; write name=number')
        out[n.strip()] = float(v) if _is_number(v) else v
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
        elif v and n.strip() == SCENARIO:
            out[SCENARIO] = [y.strip() for y in v.split(',')]
        else:
            raise MkyError(f'cannot read {x!r}; write name=1,2,4 or name=from:to:count')
    return out


def ranges(texts):
    """['hike=0:0.05', 'tau=1:4'] -> {'hike': (0.0, 0.05), 'tau': (1.0, 4.0)}"""
    out = {}
    for x in texts or []:
        n, _, v = x.partition('=')
        ends = v.split(':')
        if len(ends) != 2 or not all(map(_is_number, ends)):
            raise MkyError(f'cannot read {x!r}; write name=lowest:highest')
        out[n.strip()] = tuple(map(float, ends))
    return out


def wanted(items):
    """['mean jobless=0.06:0.01', 'infl~infl_data'] as the match list of fit."""
    out = []
    for x in items or []:
        if '~' in x:
            a, b = x.split('~', 1)
            out.append({'path': a.strip(), 'to': b.strip()})
            continue
        what, _, v = x.partition('=')
        v, _, give = v.partition(':')
        if not v or give and not _is_number(give):
            raise MkyError(f'cannot read {x!r}; write "mean jobless=0.06:0.01" for a value and how far from it is fine, or "infl~infl_data" for two paths')
        out.append({'measure': what.strip(), 'value': float(v) if _is_number(v) else v.strip(), **({'give': float(give)} if give else {})})
    return out or None


def table(names, rows):
    cells = [[str(n) for n in names]] + [[f'{v:.6g}' if isinstance(v, (int, float)) else str(v) for v in row] for row in rows]
    wide = [max(len(row[i]) for row in cells) for i in range(len(names))]
    for row in cells:
        print('  '.join(c.rjust(w) for c, w in zip(row, wide)))


def save_csv(names, rows, path):
    text = io.StringIO()
    csv.writer(text, lineterminator='\n').writerows([names, *rows])
    save(text.getvalue(), path)


def tell(found):
    """Print what behavior returns: a line for each variable, with the first and the last of its turning points."""
    for n, x in found.items():
        print(f"{n}: {x['shape']}" + (f", {x['first']:.5g} to {x['last']:.5g}, between {x['low']:.5g} and {x['high']:.5g}" if 'first' in x else ''))
        print(f"    {x['evidence']}" + f". Run to about t = {x.get('run_to') or 0:g} to tell" * bool(x.get('run_to')) + f". Nothing to worry about: {x.get('mild')}" * ('mild' in x) + f". Loop: {x.get('loop')}" * ('loop' in x))
        points = [f't = {t:.4g}: {v:.5g}' for t, v in x.get('turns', ())]
        if points:
            print('    turns at ' + ', '.join(points if len(points) <= 8 else [*points[:4], f'... {len(points) - 8} more ...', *points[-4:]]))


def tips_in_words(f):
    """What one search of tipping found, from the low end of the range to the high end."""
    known, low, high = [h for _, h in f['seen'] if h is not None], f['seen'][0][0], f['seen'][-1][0]
    if not known:
        return f'cannot be told anywhere from {low:.5g} to {high:.5g}'
    if not f['tips']:
        return f"{'holds' if known[0] else 'breaks'} all the way from {low:.5g} to {high:.5g}" + f', where it can be told ({len(known)} of {len(f["seen"])} values)' * (len(known) < len(f['seen']))
    parts = []
    for t in f['tips']:
        (low, one), (high, two) = sorted([(t['held'], 'holds'), (t['broken'], 'breaks')])
        parts.append(f'{one} up to {low:.5g}, {two} from {high:.5g}' + ', but not in a longer run' * (not t['lasts']))
    return '; then '.join(parts)


def act(command, source, changes=None, out=None, chains=None, every=None, set=None, until=None, show=None, vary=None, measure=None, steady=None, free=None, target=None,
        scale=1.0, area=None, values=True, filled=False, only=None, tab=None, view=None, group=None, cases=300, seed=1, workers=1, claim=1, along=None, match=None, rounds=6, seeds=None, at=None):
    source, last = str(source), [time.monotonic()]

    def counted(done, of):
        if time.monotonic() - last[0] > 3 and done < of:
            last[0] = time.monotonic()
            print(f"  {done} of {of} {'tests' if command in ('stress', 'tipping') else 'runs'}", flush=True)
    if command == 'build':
        spec = load_yaml(source)
        files = csv_files(spec)
        warn(spec, files)
        root, said = file_of(spec, files, chains)
        if said:
            print(f'warning: {said}')
        save(write_xml(root), out or str(Path(source).with_suffix('.mky')))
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
            if x['apart'] and len(found) > 1:
                print(f"{'':5}a ring of its own: {x['apart']}")
        print(f'{len(found)} loops. A number means it is drawn.' if found else 'no feedback loops')
        apart = off_loops(*load(source))
        print(f'\n{len(apart)} equations are not on or beside a drawn loop:' if apart else '\nEvery equation is on or beside a drawn loop.')
        for n, why in apart.items():
            print(f'  {n:16}{why}')
    elif command == 'check':
        warn(*load(source))
        print('compiles')
    elif command == 'verify':
        found = verify(*load(source), progress=counted)
        for w in found['warnings']:
            print(f'warning: {w}')
        if found['errors']:
            raise MkyError(*found['errors'])
        print('compiles')
        if found['net_worth']:
            print('opening net worth: ' + ', '.join(f'{n} {v:.6g}' for n, v in found['net_worth'].items()))
        for x in found['expect']:
            if 'evidence' in x:
                print(f"{ {True: 'holds ', False: 'FAILS ', None: 'TOO CLOSE' if x.get('why') == 'about the same' else 'NOT TESTED'}[x['holds']]} {x['scenario'] + ': ' if x['scenario'] else ''}{x['what']} is {x['value'] if isinstance(x['value'], str) else f"{x['value']:.6g}"}, wanted {x['wanted']}"
                      + (f"  ({x['says']})" if x['says'] else '') + f"\n         {x['evidence']}")
                continue
            print(f"{'holds ' if x['holds'] else 'FAILS '} {x['scenario'] + ': ' if x['scenario'] else ''}{x['what']} is {x['value']:.6g}"
                  f"{' at ' + x['worst'] if x.get('worst') and not x['holds'] else ''}, wanted {x['wanted']}"
                  + (f"  ({x['says']})" if x['says'] else '') + (f": {x['error']}" if x.get('error') else ''))
        print('\nWhat each variable does, from the start or from when the scenario last acts:')
        for case, did in found['behavior'].items():
            print(f'  {case}')
            for kind in dict.fromkeys(sorted((x['shape'] for x in did.values()), key=lambda k: (k == 'at rest', k == 'too short to tell', k not in WILD))):
                print(textwrap.fill(', '.join(n + (f" {x['first']:.4g} to {x['last']:.4g}" if 'first' in x and kind != 'at rest' else '') for n, x in did.items() if x['shape'] == kind), 150,
                                    initial_indent=f'    {kind:20}', subsequent_indent=' ' * 24))
        print('Does each make sense, and which loop is behind it? `run` shows the turning points, and "Run it, read it, explain it" in GUIDE.md says what to ask.\n')
        if not found['expect']:
            print('no expectations: list the results this model must show under expect')
        if not found['ok']:
            raise MkyError(f"{sum(x['holds'] is False for x in found['expect'])} of {len(found['expect'])} expectations do not hold"
                           + f", and {len(found['untested'])} could not be tested" * bool(found['untested']))
        if found['untested']:
            why = [x['why'] for x in found['expect'] if x['holds'] is None]
            print(f"\nNOT TESTED: {len(why)} of {len(found['expect'])} expectations. Nothing failed, but these were not shown to hold."
                  + ' Make the runs that are too short longer, as said above.' * ('too short to tell' in why)
                  + " A claim whose condition is not met at the model's own values needs stress, or settings of its own under set." * ('condition not met' in why))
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
        try:
            result = run(spec, settings(set), until, every, files)
        except MkyError:                                # a run that stopped still shows what led there
            tell(behavior(spec, settings(set), until, show or None, files))
            raise
        plots = Model(spec, files).plots
        shown = show or list(dict.fromkeys(v for p in plots for v, *_ in (*p['left'], *p['right']))) or [n for n in result if n != 't']
        for n in shown:
            if n not in result:
                raise MkyError(f'{n} is not in the model')
        rows = list(zip(*(result[n] for n in ['t', *shown])))
        table(['t', *shown], [rows[round(i * (len(rows) - 1) / 10)] for i in range(11)] if len(rows) > 11 else rows)
        print()
        tell(behavior(spec, settings(set), until, show or None, files))
        gaps = [n for n, v in result.items() if any(x != x for x in v)]
        if gaps:
            print(f"no value at some times (nan), such as a division by zero: {', '.join(gaps)}")
        if out:
            save_csv(list(result), zip(*result.values()), out)
    elif command == 'render':
        out = out or str(Path(source).with_suffix('.png'))
        is_mky = source.endswith('.mky')
        spec = load_mky(source) if is_mky else load_yaml(source)

        def drawing(done, of):
            if time.monotonic() - last[0] > 3:
                last[0] = time.monotonic()
                print(f'  {done:,} of {of:,} shapes drawn', flush=True)
        files, result = None if is_mky else csv_files(spec), None
        if only is not None:
            result = compare(read(spec) if is_mky else spec, only or None, settings(set), until, files=files, progress=counted)
        elif filled:
            result = run(read(spec) if is_mky else spec, settings(set), until, files=files)
        elif set or until is not None:
            raise MkyError('--set and --until change a run, so add --run')
        made = render(spec, Path(out).suffix.lower()[1:], files, scale, area, values, drawing, result, tab, view, group)
        save(made, out)
    elif command == 'sweep':
        spec, files = load(source)
        cases = grid(vary)
        if not cases:
            raise MkyError('say what to vary, such as --vary hike=0:0.05:6')
        rows = sweep(spec, cases, measure, until, every, files, counted, seeds, workers)
        names = list(dict.fromkeys(k for row in rows for k in row))
        table(names, [[row.get(n, '') for n in names] for row in rows])
        if out and out.endswith('.mky'):
            save(sweep_curves(rows, list(cases), f"Sweep of {spec.get('name') or Path(source).stem}"), out)
        elif out:
            save_csv(names, [[row.get(n, '') for n in names] for row in rows], out)
    elif command == 'distribution':
        spec, files = load(source)
        found = distribution(spec, show, [float(x) for x in at] if at else None, settings(set), only, until, files)
        for n in show:
            rows = {who: inequality(x[n]) for who, x in found.items()}
            print(f'\n{n}, over {len(next(iter(found.values()))[n]):,} agents')
            table(['', *found], [[k, *(row.get(k, '') for row in rows.values())] for k in dict.fromkeys(k for row in rows.values() for k in row)])
        if out and out.endswith('.mky'):
            save(distribution_curves(found, f"Distributions in {spec.get('name') or Path(source).stem}"), out)
        elif out:
            save_csv(['agent', *(f'{n}, {who}' for who in found for n in show)], [list(x) for x in itertools.zip_longest(range(max(len(x[n]) for x in found.values() for n in show)), *(x[n] for x in found.values() for n in show), fillvalue='')], out)
    elif command == 'stress':
        spec, files = load(source)
        found = stress(spec, ranges(vary) or None, cases, [int(k) for k in only] if only else None, settings(set), seed, until, files, counted, workers)
        claim = [f"{x['scenario'] + ': ' if x['scenario'] else ''}{x['what']} {x['wanted']}" + (f"  ({x['says']})" if x['says'] else '') for x in found]
        shown = [('held', 'held'), ('broken', 'broken'), *((k, name) for k, name in (('untested', 'too short'), ('close', 'too close'), ('aside', 'set aside'), ('unsolved', 'no result')) if any(x[k] for x in found))]
        print(f'{cases} random cases, seed {seed}\n\n{"":>3}' + ''.join(f'{name:>{len(name) + 3}}' for _, name in shown) + f"{'lowest':>11}{'middle':>11}{'highest':>11}")
        for x, words in zip(found, claim):
            print(f"{x['number']:>3}" + ''.join(f'{x[k]:>{len(name) + 3}}' for k, name in shown) + ''.join(f'{v:>11.4g}' if x['spread'] else f"{'':>11}" for v in x['spread'] or range(3)) + f'  {words}')
        for x, words in zip(found, claim):
            if x['broken']:
                near = x['closest']
                print(f"\n{x['number']}  {words}\n   Broken closest to the model's own values: {near['value'] if isinstance(near['value'], str) else format(near['value'], '.6g')} with " + ', '.join(f'{n}={v:.4g}' for n, v in near['settings'].items()))
            if x['separates']:
                table(['setting', 'apart', *(f'{k} {w}' for k in ('broken', 'held') for w in ('min', 'median', 'max'))],
                      [[n, round(s['apart'], 2), *s['broken'], *s['held']] for n, s in x['separates'].items()])
            for n, s in x['tips'].items():
                print(f"   It tips between {n} = {s['held']:.5g}, where it holds, and {s['broken']:.5g}, where it breaks, with everything else at the model's own values.")
        if any(x['untested'] for x in found):
            print('\nCases that were too short to tell count for neither side. A larger --until, or until in the expectation, settles more of them.')
        print('\nA result that never broke has held in these cases and ranges. That is not a proof.')
        if out:
            names = list(found[0]['cases'][0]['settings'])
            save_csv(['expectation', 'says', *names, 'value', 'outcome'], [[x['number'], x['says'], *(c['settings'][n] for n in names), c.get('value', ''),
                     c.get('error') or {True: 'held', False: 'broken', None: c.get('why')}[c['holds']]] for x in found for c in x['cases']], out)
    elif command == 'fit':
        spec, files = load(source)
        found = fit(spec, ranges(free) or None, wanted(match), cases, rounds, seeds or 3, settings(set), seed, until, files, counted, workers)
        print(f"{len(found['cases'])} cases, of which {found['count']:.0f} carry the weight" + (f", and {found['failed']} had no result" if found['failed'] else '') + '\n')
        rows = found['settings'].items()
        table(['setting', 'now', 'found', 'from', 'to', 'best case', 'doubt left', *(['found again'] if all('found' in x for _, x in rows) else [])],
              [[n, x['own'], x['middle'], x['low'], x['high'], x['best'], f"{x['left']:.0%}", *([f"{x['found']:.0%}"] if 'found' in x else [])] for n, x in rows])
        print('\nfrom and to hold 68% of the weight. Doubt left is the spread that remains, as a share of the range given: near 100% means that nothing asked for tells us about it.')
        if all('found' in x for _, x in rows):
            print('Found again: made-up histories whose setting came out between from and to when it was looked for the same way. It should be near 68%.')
        loose = [n for n, x in rows if x['left'] > 0.8]
        if loose:
            print(f"What is matched says little about {', '.join(loose)}. Match something else that depends on it, or leave it fixed.")
        for x in found['together'][:3]:
            if abs(x['tie']) > 0.7:
                print(f"{' and '.join(x['pair'])} move {'together' if x['tie'] > 0 else 'against each other'} ({x['tie']:.2f}): the match tells more about the two combined than about each.")
        print()
        table(['match', 'wanted', 'best case', 'give', 'of it luck'], [[x['what'], x.get('wanted', ''), x.get('got', ''), x.get('give', ''), x.get('luck', '')] if 'got' in x else [x['what'], '', f"misses {x['miss']:.4g}", '', ''] for x in found['matches']])
        far = [x['what'] for x in found['matches'] if 'got' in x and abs(x['got'] - x['wanted']) > 2 * x['give']]
        if far:
            print(f"No case comes close to {', '.join(far)}. The model cannot do all of this at once with these ranges.")
        if found['count'] < 30:
            print('Few cases carry the weight, so the ranges are rough. Use more --rounds or --cases.')
        print('\nBest case: --set ' + ' '.join(f"{n}={x['best']:.5g}" for n, x in rows))
        if out:
            names = [n for n, _ in rows]
            save_csv([*names, 'weight', *(x['what'] for x in found['matches'])], [[*(c['settings'][n] for n in names), c['weight'], *(c['values'] or [''] * len(found['matches']))] for c in found['cases']], out)
    elif command == 'tipping':
        spec, files = load(source)
        found = tipping(spec, ranges(vary), claim, grid(along), settings(set), until, files, counted, workers)
        what, sought = _asked(runner := Runner(spec, files), x := runner.m.expected[claim - 1])
        print(f"Claim {claim}: {x['scenario'] + ': ' if x.get('scenario') else ''}{what} {sought}" + (f"  ({x['says']})" if x.get('says') else '') + '\n')
        table([*(found[0]['along']), 'setting', 'the claim'], [[*f['along'].values(), f['setting'], tips_in_words(f)] for f in found])
        print('\nEverything else is at the values given. Two tips closer together than an eighth of the range can be missed.')
        if not all(t['lasts'] for f in found for t in f['tips']):
            print('Where it says so, the run is too short to place the tip: four times as long, the behavior is the same on both sides. Give a longer until.')
        if out:
            save_csv([*(found[0]['along']), 'setting', 'held', 'broken', 'lasts'], [[*f['along'].values(), f['setting'], t['held'], t['broken'], t['lasts']] for f in found for t in f['tips'] or [dict.fromkeys(('held', 'broken', 'lasts'), '')]], out)
    elif command == 'baseline':
        spec, files = load(source)
        found = baseline(spec, steady, free, settings(target), settings(set), files)
        table(['setting', 'value'], [[n, format(v, '.10g')] for n, v in found['values'].items()])
        print()
        table(['steady', 'largest move over the run'], [[n, f'{v:.2g}'] for n, v in found['drift'].items()])
        if max(found['drift'].values()) > 0.001:
            print('\nThese hold still at the start but not for long: something behind them moves. Add it to steady.')
        if out:
            save(dump_yaml(found['spec']), out)
    elif command == 'compare':
        spec, files = load(source)
        runs = compare(spec, only or None, settings(set), until, every, files, counted)
        first = next(iter(runs.values()))
        for n in show or []:
            if n not in first:
                raise MkyError(f'{n} is not in the model')
        plots = Model(spec, files).plots
        what = measure or [f'last {n}' for n in dict.fromkeys(v for p in plots for v, *_ in (*p['left'], *p['right'])) if n in first]
        if what:
            table(['scenario', *what], [[n, *(globals()['measure'](r, w) for w in what)] for n, r in runs.items()])
        for n in show or []:
            print(f'\n{n}')
            rows = list(zip(first['t'], *(r[n] for r in runs.values())))
            table(['t', *runs], [rows[round(i * (len(rows) - 1) / 10)] for i in range(11)] if len(rows) > 11 else rows)
        if out:
            names = [n for n in first if n != SCENARIO]                 # its number; the first column has its name
            save_csv(['scenario', *names], [[n, *row] for n, r in runs.items() for row in zip(*(r[x] for x in names))], out)


MENU = (('build', 'Build a .mky from a model.yml'), ('read', 'Read a .mky into a model.yml'),
        ('edit', 'Apply a changed model.yml to a .mky'), ('check', 'Check a model.yml or .mky'),
        ('layouts', 'List the ways a model.yml can be connected, and optionally build each'),
        ('loops', 'List the feedback loops of a model.yml or .mky'),
        ('estimates', 'Show the coefficients a model.yml estimates'), ('render', 'Draw the canvas of a model.yml or .mky as Minsky shows it'),
        ('run', 'Run a model.yml or .mky without Minsky'), ('sweep', 'Run it over many parameter values'),
        ('distribution', 'Show how something is spread over the agents of a model.yml or .mky'),
        ('compare', 'Run each scenario of a model.yml and set them side by side'),
        ('verify', 'Check a model.yml, and that it shows the results it expects'),
        ('stress', 'Try to break the results a model.yml expects, with random settings'),
        ('tipping', 'Find the value of a setting at which an expected result stops holding'),
        ('fit', 'Find the settings that match data, and how sure that makes us of them'),
        ('baseline', 'Work out the settings at which a model starts at rest'))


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
        if command in ('run', 'compare'):
            more['set'] = shlex.split(input('Change settings, such as hike=0.02 tau=3 (Enter for none): '))
            more['show'] = input('Variables to show (Enter for the plotted ones): ').replace(',', ' ').split()
        if command == 'compare':
            more['only'] = [x.strip() for x in input('Scenarios, separated by commas (Enter for all): ').split(',') if x.strip()]
        if command == 'sweep':
            more['vary'] = shlex.split(input('Vary, such as hike=0:0.05:6 tau=1,2,4: '))
            luck, workers = input('Seeds for each case, in a model with random numbers (Enter to run each once): ').strip(), input('Processes to share the work (Enter for 1): ').strip()
            if any(x and not x.isdecimal() for x in (luck, workers)):
                print('Those must be numbers.')
                continue
            more.update(seeds=int(luck) if luck else None, workers=int(workers or 1))
        if command == 'stress':
            more['vary'] = shlex.split(input('Vary between, such as hike=0:0.05 tau=1:4 (Enter for those in the model.yml): '))
            more['set'] = shlex.split(input('Keep fixed, such as rule=1 (Enter for none): '))
            more['only'] = input('Expectations to test, by number (Enter for all): ').replace(',', ' ').split() or None
            if not all(k.isdecimal() for k in more['only'] or []):
                print('Those must be numbers.')
                continue
            count, seed, until = input('Cases (Enter for 300): ').strip(), input('Seed (Enter for 1): ').strip(), input('Stop at (Enter for the model\'s own): ').strip()
            workers = input('Processes to share the work (Enter for 1): ').strip()
            if any(x and not x.isdecimal() for x in (count, seed, workers)) or until and not _is_number(until):
                print('Those must be numbers.')
                continue
            more.update(cases=int(count or 300), seed=int(seed or 1), until=float(until) if until else None, workers=int(workers or 1))
        if command == 'tipping':
            more['vary'] = shlex.split(input('Look for the tip between, such as hike=0:0.05: '))
            more['along'] = shlex.split(input('Repeat for, such as tau=1,2,4 (Enter for the model\'s own values): '))
            more['set'] = shlex.split(input('Keep fixed, such as rule=1 (Enter for none): '))
            number, until, workers = input('Expectation, by number (Enter for 1): ').strip(), input('Stop at (Enter for the model\'s own): ').strip(), input('Processes to share the work (Enter for 1): ').strip()
            if any(x and not x.isdecimal() for x in (number, workers)) or until and not _is_number(until):
                print('Those must be numbers.')
                continue
            more.update(claim=int(number or 1), until=float(until) if until else None, workers=int(workers or 1))
        if command == 'fit':
            more['free'] = shlex.split(input('Settings to find, such as learn=0.1:1 (Enter for those in the model.yml): '))
            more['match'] = [x.strip() for x in input('What to match, such as mean jobless=0.06:0.01, infl~infl_data (Enter for what the model.yml says): ').split(',') if x.strip()]
            more['set'] = shlex.split(input('Keep fixed, such as rule=1 (Enter for none): '))
            count, turns_, luck, workers = (input(f'{x}: ').strip() for x in ('Cases in each round (Enter for 200)', 'Rounds (Enter for 6)', 'Seeds for each case (Enter for 3)', 'Processes to share the work (Enter for 1)'))
            if any(x and not x.isdecimal() for x in (count, turns_, luck, workers)):
                print('Those must be numbers.')
                continue
            more.update(cases=int(count or 200), rounds=int(turns_ or 6), seeds=int(luck or 3), workers=int(workers or 1))
        if command == 'distribution':
            more['show'] = shlex.split(input('Variables with a number for each agent, such as wealth: '))
            more['at'] = shlex.split(input('When to look, such as 0 50 100 (Enter for the start and the end): '))
            more['set'] = shlex.split(input('Change settings, such as tax=0.02 (Enter for none): '))
            if not more['show'] or not all(map(_is_number, more['at'])):
                print('Name one variable or more, and give times as numbers.')
                continue
            if source.endswith(('.yml', '.yaml')) and Path(source).expanduser().is_file() and 'scenarios' in load_yaml(source):
                named = input('Scenarios to run (all for every one, Enter for the model as it is): ').strip()
                more['only'] = [] if named == 'all' else shlex.split(named) or None
        if command == 'baseline':
            more['steady'] = shlex.split(input('What must hold still, such as emp "Loans / Y": '))
            more['free'] = input('Parameters and opening stocks that may change: ').replace(',', ' ').split()
            more['target'] = shlex.split(input('Values to reach, such as emp=0.95 (Enter for none): '))
            more['set'] = shlex.split(input('Set first, such as hike=0 (Enter for none): '))
        if command in ('sweep', 'compare'):
            more['measure'] = [x.strip() for x in input('Measure, such as min emp, last Y (Enter for the plotted ones): ').split(',') if x.strip()] or None
        if command == 'render':
            size, part = input('Scale (Enter for 1): ').strip(), []
            print('  1  The whole canvas\n  2  A tab\n  3  What a bookmark shows\n  4  An area of the canvas\n  5  A group, opened')
            which = input('Draw (Enter for 1): ').strip() or '1'
            if which == '2':
                more['tab'] = input(f'Tab (Enter for {DASHBOARD}): ').strip() or DASHBOARD
            elif which == '3':
                more['view'] = input(f'Bookmark, with or without its number (Enter for {WHOLE}): ').strip() or WHOLE
            elif which == '4':
                part = input('Area, as left top width height: ').replace(',', ' ').split()
            elif which == '5':
                more['group'] = input('Group, by its name: ').strip()
            elif which != '1':
                print('Pick a number from the list.')
                continue
            if size and not _is_number(size) or part and (len(part) != 4 or not all(map(_is_number, part))):
                print('Those must be numbers.')
                continue
            more.update(scale=float(size or 1), area=[float(x) for x in part] or None, values=input('Show values on variables? Y/n: ').strip().lower() != 'n',
                        filled=input('Run it first, so that the plots fill in? y/N: ').strip().lower() == 'y')
            if more['filled'] and source.endswith(('.yml', '.yaml')) and Path(source).expanduser().is_file() and 'scenarios' in load_yaml(source):
                more['only'] = [] if input('Draw every scenario together? y/N: ').strip().lower() == 'y' else None
            if more['filled']:
                more['set'] = shlex.split(input('Change settings, such as hike=0.02 tau=3 (Enter for none): '))
                until = input('Stop at (Enter for the model\'s own): ').strip()
                if until and not _is_number(until):
                    print('That must be a number.')
                    continue
                more['until'] = float(until) if until else None
        if command in ('run', 'sweep', 'compare'):
            until, gap = input('Stop at (Enter for the model\'s own): ').strip(), input('Time between results (Enter for a 200th of the run): ').strip()
            if any(x and not _is_number(x) for x in (until, gap)):
                print('Those must be numbers.')
                continue
            more.update(until=float(until) if until else None, every=float(gap) if gap else None)
        ask = {'check': None, 'loops': None, 'estimates': 'Save as CSV (Enter to skip): ', 'layouts': 'Folder to build them in (Enter to only list): ', 'run': 'Save all results as CSV (Enter to skip): ',
               'sweep': 'Save as .csv, or as .mky for Minsky to draw (Enter to skip): ', 'distribution': 'Save as .csv, or as .mky for Minsky to draw (Enter to skip): ', 'stress': 'Save every case as CSV (Enter to skip): ', 'tipping': 'Save as CSV (Enter to skip): ', 'fit': 'Save every case as CSV (Enter to skip): ', 'compare': 'Save all results as CSV (Enter to skip): ', 'baseline': 'Save the changed model.yml as (Enter to skip): ', 'render': 'Save as .png or .svg (Enter for a .png beside the model): '}.get(command, 'Save as (Enter for the default): ')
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
        if name in ('run', 'compare'):
            p.add_argument('--set', nargs='+', metavar='NAME=NUMBER', help='parameters or opening stocks to change; run also takes scenario=NAME')
            p.add_argument('--show', nargs='+', metavar='NAME', help={'run': 'variables to print; the plotted ones if left out'}.get(name, 'variables to print over time'))
        if name == 'compare':
            p.add_argument('--only', nargs='+', metavar='SCENARIO', help='the scenarios to run; all of them if left out')
        if name == 'sweep':
            p.add_argument('--vary', nargs='+', required=True, metavar='NAME=VALUES', help='name=1,2,4 or name=from:to:count')
            p.add_argument('--seeds', type=int, help='run each case with this many seeds and give the average and its spread')
            p.add_argument('--workers', type=int, default=1, help='how many processes share the work; 1 if left out, and the numbers are the same with any')
        if name == 'distribution':
            p.add_argument('--show', nargs='+', required=True, metavar='NAME', help='variables with a number for each agent')
            p.add_argument('--at', nargs='+', type=float, metavar='TIME', help='when to look; the start and the end if left out')
            p.add_argument('--set', nargs='+', metavar='NAME=NUMBER', help='parameters or opening stocks to change')
            p.add_argument('--only', nargs='*', metavar='SCENARIO', help='the scenarios to run, all of them if none is named; the model as it is if left out')
            p.add_argument('--until', type=float, help='stop time; the model\'s own if left out')
        if name == 'stress':
            p.add_argument('--vary', nargs='+', metavar='NAME=LOW:HIGH', help='settings to draw at random, each between two values; those under stress in the model.yml if left out')
            p.add_argument('--set', nargs='+', metavar='NAME=NUMBER', help='parameters or opening stocks to keep at another value')
            p.add_argument('--only', nargs='+', type=int, metavar='NUMBER', help='the expectations to test, counted from 1; all of them if left out')
            p.add_argument('--cases', type=int, default=300, help='how many to draw; 300 if left out')
            p.add_argument('--seed', type=int, default=1, help='another seed draws other cases')
            p.add_argument('--until', type=float, help='stop time for expectations that give none; the model\'s own if left out')
            p.add_argument('--workers', type=int, default=1, help='how many processes share the work; 1 if left out, and the numbers are the same with any')
        if name == 'tipping':
            p.add_argument('--vary', nargs='+', required=True, metavar='NAME=LOW:HIGH', help='the setting to search, between two values; several are searched one by one')
            p.add_argument('--claim', type=int, default=1, metavar='NUMBER', help='the expectation that tips, counted from 1; the first if left out')
            p.add_argument('--along', nargs='+', metavar='NAME=VALUES', help='repeat the search for name=1,2,4 or name=from:to:count')
            p.add_argument('--set', nargs='+', metavar='NAME=NUMBER', help='parameters or opening stocks to keep at another value')
            p.add_argument('--until', type=float, help='stop time if the expectation gives none; the model\'s own if left out')
            p.add_argument('--workers', type=int, default=1, help='how many processes share the work; 1 if left out, and the numbers are the same with any')
        if name == 'fit':
            p.add_argument('--free', nargs='+', metavar='NAME=LOW:HIGH', help='settings to find, each with its range; those under fit in the model.yml if left out')
            p.add_argument('--match', nargs='+', metavar='"mean NAME=VALUE:GIVE"', help='what to match; "NAME~OTHER" compares two variables at every time')
            p.add_argument('--set', nargs='+', metavar='NAME=NUMBER', help='parameters or opening stocks to keep at another value')
            p.add_argument('--cases', type=int, default=200, help='how many to draw in each round; 200 if left out')
            p.add_argument('--rounds', type=int, default=6, help='how often to look closer; 6 if left out')
            p.add_argument('--seeds', type=int, default=3, help='runs of each case with other random numbers; 3 if left out')
            p.add_argument('--seed', type=int, default=1, help='another seed draws other cases')
            p.add_argument('--until', type=float, help='stop time; the model\'s own if left out')
            p.add_argument('--workers', type=int, default=1, help='how many processes share the work; 1 if left out, and the numbers are the same with any')
        if name == 'baseline':
            p.add_argument('--steady', nargs='+', required=True, metavar='NAME', help='what must hold still, such as emp "Loans / Y"; ratios and rates if the economy grows')
            p.add_argument('--free', nargs='+', required=True, metavar='NAME', help='parameters and opening stocks that may change')
            p.add_argument('--target', nargs='+', metavar='NAME=NUMBER', help='values that variables must open at')
            p.add_argument('--set', nargs='+', metavar='NAME=NUMBER', help='settings to change first, such as a shock to 0')
        if name in ('sweep', 'compare'):
            p.add_argument('--measure', action='append', metavar='"min NAME"', help='repeat for more; the last value of each plotted variable if left out')
        if name == 'render':
            p.add_argument('--scale', type=float, default=1.0, help='2 is twice the size')
            p.add_argument('--area', type=float, nargs=4, metavar=('LEFT', 'TOP', 'WIDTH', 'HEIGHT'), help='draw only this part of the canvas')
            p.add_argument('--tab', nargs='?', const=DASHBOARD, metavar='TITLE', help=f'draw a tab instead of the canvas; {DASHBOARD} if no title is given')
            p.add_argument('--view', metavar='BOOKMARK', help='draw what a bookmark shows, by its name with or without the number')
            p.add_argument('--group', metavar='NAME', help='draw what is inside a group')
            p.add_argument('--no-values', dest='values', action='store_false', help='leave out the numbers on variables')
            p.add_argument('--run', dest='filled', action='store_true', help='run the model first, so that the plots fill in')
            p.add_argument('--set', nargs='+', metavar='NAME=NUMBER', help='with --run: parameters or opening stocks to change')
            p.add_argument('--until', type=float, help='with --run: stop time; the model\'s own if left out')
            p.add_argument('--compare', dest='only', nargs='*', metavar='SCENARIO', help='run every scenario, or the ones named, and draw them together')
        if name in ('run', 'sweep', 'compare'):
            p.add_argument('--until', type=float, help='stop time; the model\'s own if left out')
            p.add_argument('--every', type=float, help='time between results; a 200th of the run if left out')
        if name not in ('check', 'verify', 'loops'):
            p.add_argument('-o', '--out', help={'layouts': 'folder to build each one in', 'run': 'CSV file for every variable',
                                                'sweep': 'CSV file, or a .mky in which Minsky draws the results', 'distribution': 'CSV file of every agent, or a .mky in which Minsky draws the distributions', 'stress': 'CSV file for every case', 'tipping': 'CSV file', 'fit': 'CSV file for every case', 'compare': 'CSV file for every variable', 'baseline': 'changed model.yml', 'estimates': 'CSV file', 'render': '.png or .svg file to write'}.get(name, 'file to write'))
    a = ap.parse_args()
    try:
        act(**vars(a))
    except (MkyError, OSError) as e:
        sys.exit(f'error: {e}')


# ── Data for drawing ────────────────────────────────────────────────────────
# FONT packs, for each character, the width and height Minsky gives it in Helvetica 12 and the outline of the same letter in Arimo.
# SYMBOLS is the LaTeX that Minsky reads in names. The outlines are used under this licence:
#
# Copyright 2026 The Arimo Project Authors (https://github.com/googlefonts/arimo)
#
# This Font Software is licensed under the SIL Open Font License, Version 1.1.
# This license is copied below, and is also available with a FAQ at:
# https://openfontlicense.org
#
#
# -----------------------------------------------------------
# SIL OPEN FONT LICENSE Version 1.1 - 26 February 2007
# -----------------------------------------------------------
#
# PREAMBLE
# The goals of the Open Font License (OFL) are to stimulate worldwide
# development of collaborative font projects, to support the font creation
# efforts of academic and linguistic communities, and to provide a free and
# open framework in which fonts may be shared and improved in partnership
# with others.
#
# The OFL allows the licensed fonts to be used, studied, modified and
# redistributed freely as long as they are not sold by themselves. The
# fonts, including any derivative works, can be bundled, embedded,
# redistributed and/or sold with any software provided that any reserved
# names are not used by derivative works. The fonts and derivatives,
# however, cannot be released under any other type of license. The
# requirement for fonts to remain under this license does not apply
# to any document created using the fonts or their derivatives.
#
# DEFINITIONS
# "Font Software" refers to the set of files released by the Copyright
# Holder(s) under this license and clearly marked as such. This may
# include source files, build scripts and documentation.
#
# "Reserved Font Name" refers to any names specified as such after the
# copyright statement(s).
#
# "Original Version" refers to the collection of Font Software components as
# distributed by the Copyright Holder(s).
#
# "Modified Version" refers to any derivative made by adding to, deleting,
# or substituting -- in part or in whole -- any of the components of the
# Original Version, by changing formats or by porting the Font Software to a
# new environment.
#
# "Author" refers to any designer, engineer, programmer, technical
# writer or other person who contributed to the Font Software.
#
# PERMISSION & CONDITIONS
# Permission is hereby granted, free of charge, to any person obtaining
# a copy of the Font Software, to use, study, copy, merge, embed, modify,
# redistribute, and sell modified and unmodified copies of the Font
# Software, subject to the following conditions:
#
# 1) Neither the Font Software nor any of its individual components,
# in Original or Modified Versions, may be sold by itself.
#
# 2) Original or Modified Versions of the Font Software may be bundled,
# redistributed and/or sold with any software, provided that each copy
# contains the above copyright notice and this license. These can be
# included either as stand-alone text files, human-readable headers or
# in the appropriate machine-readable metadata fields within text or
# binary files as long as those fields can be easily viewed by the user.
#
# 3) No Modified Version of the Font Software may use the Reserved Font
# Name(s) unless explicit written permission is granted by the corresponding
# Copyright Holder. This restriction only applies to the primary font name as
# presented to the users.
#
# 4) The name(s) of the Copyright Holder(s) or the Author(s) of the Font
# Software shall not be used to promote, endorse or advertise any
# Modified Version, except to acknowledge the contribution(s) of the
# Copyright Holder(s) and the Author(s) or with their explicit written
# permission.
#
# 5) The Font Software, modified or unmodified, in part or in whole,
# must be distributed entirely under this license, and must not be
# distributed under any other license. The requirement for fonts to
# remain under this license does not apply to any document created
# using the Font Software.
#
# TERMINATION
# This license becomes null and void if any of the above conditions are
# not met.
#
# DISCLAIMER
# THE FONT SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
# EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO ANY WARRANTIES OF
# MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT
# OF COPYRIGHT, PATENT, TRADEMARK, OR OTHER RIGHT. IN NO EVENT SHALL THE
# COPYRIGHT HOLDER BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY,
# INCLUDING ANY GENERAL, SPECIAL, INDIRECT, INCIDENTAL, OR CONSEQUENTIAL
# DAMAGES, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
# FROM, OUT OF THE USE OR INABILITY TO USE THE FONT SOFTWARE OR FROM
# OTHER DEALINGS IN THE FONT SOFTWARE.

SYMBOLS = (
    '# # $ $ % % & & _ _ { { } } euro € alpha α beta β gamma γ delta δ epsilon ∈ varepsilon ε zeta ζ eta η theta θ vartheta ϑ iota ι ka'
    'ppa κ lambda λ mu μ nu ν xi ξ pi π varpi ϖ rho ρ varrho ϱ sigma σ varsigma ς tau τ upsilon υ phi φ varphi ϕ chi χ psi ψ omega ω Ga'
    'mma Γ Delta Δ Theta Θ Lambda Λ Xi Ξ Pi Π Sigma Σ Upsilon Υ Phi Φ Psi Ψ Omega Ω dag † ddag ‡ S § P ¶ copyright © pounds £ ldots … c'
    'dots ⋯ vdots ⋮ ddots ⋱ pm ± mp ∓ times × div ÷ ast ∗ star ⋆ circ ∘ bullet • cdot · cap ∩ cup ∪ uplus ⊎ sqcap ⊓ sqcup ⊔ vee ∨ wedge'
    ' ∧ setminus ∖ wr ≀ diamond ⋄ bigtriangleup △ bigtriangledown ▽ triangleleft ◃ triangleright ▹ lhd ◁ rhd ▷ oplus ⊕ ominus ⊖ otimes '
    '⊗ oslash ⊘ odot ⊙ bigcirc ◯ dagger † ddagger ‡ amalg ∐ leq ≤ prec ≺ preceq ≼ ll ≪ subset ⊂ subseteq ⊆ sqsubset ⊏ sqsubseteq ⊑ in ∈'
    ' vdash ⊢ geq ≥ succ ≻ succeq ≽ gg ≫ supset ⊃ supseteq ⊇ sqsupset ⊐ sqsupseteq ⊒ ni ∋ dashv ⊣ equiv ≡ sim ∼ simeq ≃ asymp ≍ approx '
    '≈ cong ≅ neq ≠ doteq ≐ notin ∉ models ⊧ perp ⊥ mid ∣ parallel ∥ bowtie ⋈ Join ⋈ smile ⌣ frown ⌢ propto ∝ leftarrow ← Leftarrow ⇐ r'
    'ightarrow → Rightarrow ⇒ leftrightarrow ↔ Leftrightarrow ⇔ mapsto ↦ hookleftarrow ↩ leftharpoonup ↼ leftharpoondown ↽ rightlefthar'
    'poons ⇌ longleftarrow ← Longleftarrow ⇐ longrightarrow → Longrightarrow ⇒ longleftrightarrow ↔ Longleftrightarrow ⇔ lfloor ⌊ rfloo'
    'r ⌋ lceil ⌈ rceil ⌉ langle ⟨ rangle ⟩ longmapsto ↦ hookrightarrow ↪ rightharpoonup ⇀ rightharpoondown ⇁ leadsto ↝ uparrow ↑ Uparro'
    'w ⇑ downarrow ↓ Downarrow ⇓ updownarrow ↕ Updownarrow ⇕ nearrow ↗ searrow ↘ swarrow ↙ nwarrow ↖ aleph ℵ imath ı ell ℓ wp ℘ Re ℜ Im'
    ' ℑ mho ℧ prime ′ emptyset ∅ nabla ∇ surd √ top ⊤ bot ⊥ angle ∠ forall ∀ exists ∃ neg ¬ flat ♭ natural ♮ sharp ♯ backslash \\ partia'
    'l ∂ infty ∞ Box □ Diamond ◇ triangle ▵ clubsuit ♣ diamondsuit ♢ heartsuit ♥ spadesuit ♠ sum ∑ prod ∏ coprod ∐ int ∫ oint ∮ bigcap '
    '⋂ bigcup ⋃ bigvee ⋁ bigwedge ⋀ `a à `{a} à `A À `{A} À `e è `{e} è `E È `{E} È `i ì `{i} ì `I Ì `{I} Ì `n ǹ `{n} ǹ `N Ǹ `{N} Ǹ `o '
    'ò `{o} ò `O Ò `{O} Ò `u ù `{u} ù `U Ù `{U} Ù `w ẁ `{w} ẁ `W Ẁ `{W} Ẁ `y ỳ `{y} ỳ `Y Ỳ `{Y} Ỳ \'a á \'{a} á \'A Á \'{A} Á \'c ć \'{c} ć \''
    'C Ć \'{C} Ć \'e é \'{e} é \'E É \'{E} É \'g ǵ \'{g} ǵ \'G Ǵ \'{G} Ǵ \'i í \'{i} í \'I Í \'{I} Í \'k ḱ \'{k} ḱ \'K Ḱ \'{K} Ḱ \'l ĺ \'{l} ĺ \'L Ĺ \'{L} Ĺ'
    ' \'m ḿ \'{m} ḿ \'M Ḿ \'{M} Ḿ \'n ń \'{n} ń \'N Ń \'{N} Ń \'o ó \'{o} ó \'O Ó \'{O} Ó \'p ṕ \'{p} ṕ \'P Ṕ \'{P} Ṕ \'r ŕ \'{r} ŕ \'R Ŕ \'{R} Ŕ \'s ś \'{s}'
    ' ś \'S Ś \'{S} Ś \'u ú \'{u} ú \'U Ú \'{U} Ú \'w ẃ \'{w} ẃ \'W Ẃ \'{W} Ẃ \'y ý \'{y} ý \'Y Ý \'{Y} Ý \'z ź \'{z} ź \'Z Ź \'{Z} Ź ^a â ^{a} â ^A Â ^{'
    'A} Â ^c ĉ ^{c} ĉ ^C Ĉ ^{C} Ĉ ^e ê ^{e} ê ^E Ê ^{E} Ê ^g ĝ ^{g} ĝ ^G Ĝ ^{G} Ĝ ^h ĥ ^{h} ĥ ^H Ĥ ^{H} Ĥ ^i î ^{i} î ^I Î ^{I} Î ^j ĵ '
    '^{j} ĵ ^J Ĵ ^{J} Ĵ ^o ô ^{o} ô ^O Ô ^{O} Ô ^s ŝ ^{s} ŝ ^S Ŝ ^{S} Ŝ ^u û ^{u} û ^U Û ^{U} Û ^w ŵ ^{w} ŵ ^W Ŵ ^{W} Ŵ ^y ŷ ^{y} ŷ ^Y '
    'Ŷ ^{Y} Ŷ ^z ẑ ^{z} ẑ ^Z Ẑ ^{Z} Ẑ "a ä "{a} ä "A Ä "{A} Ä "e ë "{e} ë "E Ë "{E} Ë "h ḧ "{h} ḧ "H Ḧ "{H} Ḧ "i ï "{i} ï "I Ï "{I} Ï "'
    'o ö "{o} ö "O Ö "{O} Ö "t ẗ "{t} ẗ "u ü "{u} ü "U Ü "{U} Ü "w ẅ "{w} ẅ "W Ẅ "{W} Ẅ "x ẍ "{x} ẍ "X Ẍ "{X} Ẍ "y ÿ "{y} ÿ "Y Ÿ "{Y} Ÿ'
    ' ~a ã ~{a} ã ~A Ã ~{A} Ã ~e ẽ ~{e} ẽ ~E Ẽ ~{E} Ẽ ~i ĩ ~{i} ĩ ~I Ĩ ~{I} Ĩ ~n ñ ~{n} ñ ~N Ñ ~{N} Ñ ~o õ ~{o} õ ~O Õ ~{O} Õ ~u ũ ~{u}'
    ' ũ ~U Ũ ~{U} Ũ ~v ṽ ~{v} ṽ ~V Ṽ ~{V} Ṽ ~y ỹ ~{Y} Ỹ =a ā ={a} ā =A Ā ={A} Ā =e ē ={e} ē =E Ē ={E} Ē =g ḡ ={g} ḡ =G Ḡ ={G} Ḡ =i ī ={'
    'i} ī =I Ī ={I} Ī =o ō ={o} ō =O Ō ={O} Ō =u ū ={u} ū =U Ū ={U} Ū =y ȳ ={y} ȳ =Y Ȳ ={Y} Ȳ .a ȧ .{a} ȧ .A Ȧ .{A} Ȧ .b ḃ .{b} ḃ .B Ḃ '
    '.{B} Ḃ .c ċ .{c} ċ .C Ċ .{C} Ċ .d ḋ .{d} ḋ .D Ḋ .{D} Ḋ .e ė .{e} ė .E ̇E .{E} Ė .f ḟ .{f} ḟ .F Ḟ .{F} Ḟ .g ġ .{g} ġ .G Ġ .{G} Ġ .h'
    ' ḣ̇ .{h} ḣ̇ .H Ḣ̇ .{H} Ḣ̇ .i i .{i} i .I I .{I} I .m ṁ .{m} ṁ .M Ṁ .{M} Ṁ .n ṅ .{n} ṅ .N Ṅ .{N} Ṅ .o ȯ .{o} ȯ .O Ȯ .{O} Ȯ .p ṗ .{p'
    '} ṗ .P Ṗ .{P} Ṗ .r ṙ .{r} ṙ .R Ṙ .{R} Ṙ .s ṡ .{s} ṡ .S Ṡ .{S} Ṡ .t ṫ .{t} ṫ .T Ṫ .{T} Ṫ .w ẇ .{w} ẇ .W Ẇ .{W} Ẇ .x ẋ .{x} ẋ .X Ẋ .'
    '{X} Ẋ .y ẏ .{y} ẏ .Y Ẏ .{Y} Ẏ .z ż .{z} ż .Z Ż .{Z} Ż u{a} ă u{A} Ă u{e} ĕ u{E} Ĕ u{g} ğ u{G} Ğ u{i} ĭ u{I} Ĭ u{o} ŏ u{O} Ŏ u{u} ŭ'
    ' u{U} Ŭ v{a} ǎ v{A} Ǎ v{c} č v{C} Č v{d} ď v{D} Ď v{e} ě v{E} Ě v{g} ǧ v{G} Ǧ v{h} ȟ v{H} Ȟ v{i} ǐ v{I} Ǐ v{j} ǰ v{J} ǰ v{k} ǩ v{K'
    '} Ǩ v{n} ň v{N} Ň v{o} ǒ v{O} Ǒ v{r} ř v{R} Ř v{s} š v{S} Š v{t} ť v{T} Ť v{u} ǔ v{U} Ǔ v{z} ž v{Z} Ž H{u} ű H{U} Ű H{o} ő H{O} Ő '
    'c{c} ç c{C} Ç c{e} ȩ c{E} Ȩ c{g} ģ c{G} Ģ c{k} ķ c{K} Ķ c{l} ļ c{L} Ļ c{n} ņ c{N} Ņ c{r} ŗ c{R} Ŗ c{s} ş c{S} Ş c{t} ţ c{T} Ţ oe œ'
    ' OE Œ ae æ AE Æ aa å AA Å o ø O Ø l ł L Ł ss ß th þ TH Þ dh ð DH Ð').split()
SYMBOLS = dict(zip(SYMBOLS[::2], SYMBOLS[1::2]))
FONT = (
    'c-qvx34B}Cl`wwJd9o~TvMkB6ENiu8S+eAP-|aZDojoMR!C4?7tYzQA(w2r05@!KI62cZBY#}UV4UmMTG`0)V(xgKv?X>--SkvkB>%UWIhv_hUl=+`?WjpecK&COvFE`Im'
    '@7;HobI*Ryz4w=fwHB{0H_x9RC<ulM!;zxmlG3vBipr|$n%cVhhQ_Amme#gu?bBy;bau_0HG9t7dGi;XvT#xNsXdEN>s_*R+49rRSh4cVRcD=j&bjBE|BVYSyy)UfF1_sX'
    'E3Uk1_0`v0d)+s`_3i5qJ#gs3Lk}H#_|PMV_8fZj(B4Cj9eVuG6NjEW^wgoJ4?T0}*+b7Adj8P9LoXb9@z6_$_8&TM=-{E35502e)kCix`d<H<{u}z&_TSjQuK%X~_5B<A'
    '`}#NbZ|dLNzoq}?{#*KQ?cdseTmQEH?fpCYZ|~pPe@FkF{de`>-G5L2uKs)b@9V$6e|P@_{SWp()c<h*BmH~&AMM}U|5*Ry{ZI5i+5g@Cr~04nf2RN0{^$Ci@88$|LjQ~X'
    'FZJ*5KhS@$|K<Ky`d{sTt^a!iYX)u@SUYgz!1{p=1APM<2R03C9@sK)^S~_ww+?I@*gmjh;P!!?19uGEJ#f#!u7P_8?i;v&VE4cS0}l>7H1P1iBLjN}9vgUk;E91J2fjP-'
    '?7+T(7Y1G&cxm9kz`=o+2VNPxVQ}r>jf3k3ZyH=bxM8qwaLeG$gSQOcI=FT4w!v+K+Xr_H-afc<@Q%Sd2k#oZd+?sYU4!=y-Zyyv;O@Z(1|J-JXz<~|M+Wx}J~sIH;1h#S'
    '4t{s=nZaiV_YJ-<_~PJ8g9io=4!%72%HXSmuf1{e8@If1>l<6&xb2N?Z)|^K#~XXzc=V0EZ#?$KGjHsB<Apc&zj5Hr``*0&%{^~E`sUs@AA9quH=lm<xi_Ex;r<^z^wx&A'
    'o;|$%@Q%ZG9=_-BeTR1+e(3NchxZ)bd-$=#&mMm6@bicF9e&~Pi-%u2y#Mfl!v_z)eE5~auO5Ew$eJTJ99eth#v|*F+;n99kqt-sj%++~+mYLk>^$=9kr#$uxOM1-2Z#2r'
    '9om26(Ed$B`!^5mzi(*&{X_eA5AA<oXg|MtXlVa4L;If{+W*?n{_hPPSTl6shM@!Nh7Q~`bYREOf!l`;>>N69$IyX0hYs8|bYS<;fd_^TJU(>biJ=3p3>|oN=-`^6gEtHv'
    'Tsw5|#-W4jhYoHSI=E@*;O3!&w+tP;b?D&Mp@X*#9eicz;HyI~KR5L9^FuH1AA0#fbj|kYnjO(KcShIT6<xC{y5`>Kn%&Vg4@B2I7+td`y5_m)4F{t)yc}KoWOUta(RJIS'
    '>+X!M+ZA2+Xms5R(e+!S>u-y$-xgiJJ-U8Jbp7qo^*f{M?})CyGrIn+==yu3>-R+0KNem8cy#?M(e<xJH>`<nxFNb>OLW85=!V;(8@5F^Y>#f(5#4Zmv~NwcZ*8>i#%SM7'
    '(Y_7QzP@PR#%SN>Xy2{TzOB)|+oFBjqJ7(=eLJIlcSQT{jP~6f?YlSHcVDz`ceL-JXx}5zzDJ{dd!v1iMf)C)_B|2pdn(%ZN_69z=*AnP8*hqk?2B%^Il6IcbmQ*m#s{Js'
    'AC7K(B)akO=*B0a8xKY|z8u}inO}`=S{vPTV|3H{=%x+PO}9ih-5TArHM;4x=%#JaP1~cJc0@Pb9^JGvy6KMSraPmX?uu@DFuLiX=%$CGn;wa7dNjIuO?2}O(ame4n{SM6'
    'UKicGKDxOty7{T-=BJ~ZpN($mi*DH%-LfgVWpi}PgV8MyMRz_B-T8cU=L^xDFGhF16y13sy7QIj&R3&%+z`Fv#^@azqIWzUy=!;$t_P!cJrup`k?39Djo$TC^sc9)_wS9~'
    '|CqsH;FRhxm{oE*3^s>B?=U2*6nkz^_pzMj<EDvuysAJ>c9r<XI&#lBP3j3}bHrsBmy>VYBZXK;s)&7SRt<|)WQuD;d}B=N>KNOq<dNsG5AEt2OUWbsjW0aD<Ybk96k_%`'
    'KqZePa~#}8-#SK;b)-A-$ve{7(PW5A_Q{fY!jn-bO&l6$9EjrKbNpc)SCnbw8XGm+NE=MYxZ1|%9QW06u11woRWghnO4~>?3}dhM&rz&b;gWr15J#`Jkxq@f#_-LmnsKZ$'
    '-6K7X<sWyo#esU_x3-Z^P5NpatVT0)0+p;2h{ZZWL5`81*0^yrjyy4p9bZ%2{b=Lk5zOi}*u4g)S8hxS8v3zqvrgzmthJ7~G-<z*$AUU`9|LLpb=;uDW1uMxCA=f>i6_HU'
    '^*r`OAM1|IV9rhDtKBx-JFoZX)$P`q-N}6K%}tG6t!@J+ugc(bC-Z&m>UHZl@x6QG$`9>soglwF(Q#89xv35*K^FtUFuU_giWMs;l$&Z(Ig>eOZmL}+n@TcLssvRdm#-6O'
    '^H=U<v-)Is9Mvn%6Kj}Cx}(Wv7<s6YO_Ec})D0(9ek@5dYzCW3v7FvmziiTLhK74=X|b=&3Q%(ImHZ|JD}LgLLCiZ0tBEOA$W|;X)7rYVwjQl*F}C$;ZC7KP7ds-@QH&jJ'
    '+MI4}PLDQcG0y4L7DTiK#oB^4ZDBVq?7@YLabYiZN3gpHyNj{A9=jW`yG`p}sdcZ?y3f|S&)2#y(Yi0k?klwJtFZfOt@~Q+iC|9=_7r1JJ@zzUPn*`WQtLTe>p35LF41}}'
    '$DXUO=UQCchP@H3w+MTSwcdK{ZNT0(t#_r?d$!hlzSet*)_bYedzsdImDal&S4VJlF<u?PtBdj42wq!^-ZnJY44fFEMwJ+fW}88;9>$)VM($(Dc-$1rV;V{P#Hk82kBpUB'
    'J&)bTN;9jgEiS{joP6ULDI~rzsUtN`Y(wluuTt#BHd&t0oYt|g^dr3(SGay8gLMRArjd>$$93N@(sx4~7>y%1Yg2E{6Ov=3v!f{<?AFPWX~L6HC`}w1`!NRV_`_;C#&dJr'
    ')q3o!d2G(l`IS)(ZmNP?^4Lb|M?N>kJ&9edpQBjE2%HULug7YnX=F5$k6WfSF8{czIS$klzcnAb@e^TXj>BqD$uxmjOd}Lz8~GXEnADLchRMcvT;oR@Bjq^sR)^m1(DRK^'
    'K|?pTZKeqwG>^r3+cElO7z=8197yA@;|68Y!HRvTk7Hl4hso-B?1?Vc9kapYPUfrCtO|GN9S;5I)o#}r?JNxS4wg3RY8qA+B!k_qlt*=S*ma!v-ac{_`Olx*<SIY8<L+cm'
    'X1mT7Hz+oT-X_45LZsO&f>cfe=M)Jk$*hv}LjC0Oxe&7|Tt2ib@Vb+S=~2B>Z5TEbVozd8`Wt6M$WJq?0LiM^Dyi~gNt$6cnB$To)-SWX6_|`IE%udB0ZQ)qh8wA1#ZPR*'
    '5YxwCH8I5sS&wbqcvQNIXw^E3S*W5CsyOFboa4o#qIEG#RIR&M>#o<j8?^2=>|TjVoMQJSN|0WSN{VVd#af&QRWdW8EiS^v#oFR}T-+ccbn!}Dd^Rq=1Q%b9i?13dQ8gt|'
    'vG;83y##wN#oo)1W$EP+yu6qts<ygVyE>v>U94Rj(XK7lSfc99dQJwjK2;^FS#LD!b?S*><asPZENAL*)5JVBRUjvmO0j#hx{u{Fs%z|tIqvP~SH_W6#gcv`C94k&leHms'
    'qf;q%V;-BwFgB-Y?5k0L7$z&(pz<5yzBR<<H^jZtk9}euNyf>NEw0z&da56Ro_TB<g_~(Cc#V?{jrACVb^Kv99{0I14tkSbjbn2f$By`<*VwnoDjDJsPd_r0#<9aOI>Zwj'
    'FtKo(f`ch;5M$S4H8M5|#*v(pcGEi2)6`>MW9>IjXq#~?e#RF&5mxa<fl9_WsxgkGns`hb{WducwI+`5xMq(wMvArR%{IN&CO0uW*Nq*0<Ae?x$Kt$svVM&NzJBCB2GaQJ'
    '@xg11<2JfD_BBe;wh=^%;fc|tPh}xs(wj^QN;bXCcJyks>Qb#N{q#2b@YOi-)+TQa#*wSds^i4>){!eeG+A{FXOle92{#i-XfRrJ@jx&ucp69G$yJzCP6Ow(i?kd~GE%Ap'
    'sgVohwy6el3sco6!(*pjsWuF^HuhvVnTG2cP9{lKd#u?isq$k<nqeBw6H7MLFSAK{%}uqAEiLv{ssfbUE3l--z{M>e3#*AKR>(XNsH?H<+F?=J(S~!nMUF0r;DTZ$K8ubm'
    'K`$Q_qMF#Dmy6)+ji8c?BLB`gpU%0EMx>zFl`)GFOz=9so`5O;t>H|-l#ex7@hcs|DqIN&XYpH-x4%N10hsh_gryMos}*+RTZo|_Ayxqf`F0h5RgIVOkNt?>RzEf&V1!>)'
    '1BN-{i^D%_V?WR1JXLrFV8Kg>>rnl=8DsBiR8DvdtJPNlF7kPVC9sZ?=>lC-F*QZfd$8L~sSQCF1zlYl!beChLzbR0^%(}r(5L9B%#rCQOD@zB%&Cn~ZR9-e-!yFGs@kX('
    '3o|H^;qZ~uXRN}->6BFJa*)f>z?uFJQgM<uiM&bXM5@oW=aVfT8VF8lD5Hk5OA-)H!3KaE@f{t3%V?ogi#?4TX|-txZzJ7^2@I}x=nW#sO|w#(Ez3w*#!fTB|3&K31)LOc'
    'L-{-yz#k;geF#z^Tu{(J1$A?Q=0ia}71YDU1eXS@DNwr*V4E%hf2@5k0p|i9)?QD5_vz>S&1se(Wdw_WiojApmI7Ezu-IBa)=)7}1gwQ*ErcF;TX!or<@|y=3P}ZXp`exu'
    'YNdiJ15!aZ&_W2*P@oPjftf(CM9M9UD|acuB5P=Dx!pbBKgf;fD6FJNbx(lOy(xv1QV4#6S&>324syA3pg5n3^BLmcOLtM4D=&w#EWQl#WfWyl_1VkLrP^-yb=Z|ju5Zr1'
    'h)T<9f&5@MAhc6XQWz)<c_zv?xx6&D{Q{s1pstb{Dq$JiqJ6@>@@Ls8+ZF;Uf$VI`%7!pOjkleqIo($BnoTw`+Q9*N|DaJ>qw2S-maZy;RRj%zJPP`zNqv4J`Hc>{0k+~8'
    'w0AIG{S>KXdciCzm}OZ=mW8l_;7sd6vUUf%sBl*EbUY1c`MKe%D0~HMW_T<$pF-ACf-@;NyLE;G^!$BuM{pJe=g3zJVHv>|3|~p%)yvPr9-!8C&Rf`NUBq9(83ZdWr;ue)'
    'sFMn2wzRw9FnvPUkcTtZBF_B|Hu&-MZ{cS2qkTHlO%*2WK%5SkuwBTg5^Zh#GS3b_p=Su;XDHMS?;`ht|90U!^5++bv-r=?G4`|5%)G!sP?eZRNj{4Yn}F>8R4=7^!HZ$e'
    'aWSp{1MH>!T;zQGZ~16}fj_z!;UdK_E;hg}`dtG42;Wb@`HZ9ZK|&#8?Rz{zPh-<kYFU0Y(6!LCj2cddXBbK^V&f93U$zE;u7~=i)VLI$7cN6^PI@b)wffxTb5{XXL7t0z'
    'Iq5Bw)&l1etTMHbsU_D%xvol}1>o<XKo@L78}#YsAk4-C8n<T-?vqB|r^Ea4GK3!7gUl)U$$#i7VSOy)KT5_{veyTS$sY;&sn8$vlGSK7k=bN2lGkg_C2KB32x@&^@_8G8'
    '>ZCRKo`f1)YM|tv=2B{`JQL^}P+vjyWkMz)CYX$Ze7;!nJmm9Kgs85_mruU@^t?vcqC3QWU)fYaO;wi(GPjgcQ)$ZSxGb5>-|k~zOou=&1#@8<L4A>z!roH=E4ZQauvDmt'
    'TNw00JvYfCO=<&bkS681xJkVRGDwq}%VSL{lO{1oXwM5#eyEd~6VklIND)QC(C&x*+HOR+A8`>E&$mA!{@a0v=$9Iv&bR-h;aU7=20W{E;Ku^ayLmKiVCM_jDJ3g0g_6<|'
    'l1kwg-S4<pm$bD|Tgz2IE1{uKSoA{am9Zj_P5$h9pji-%P%r{>2&NSjQYbhBC=Wa-<VkU5<6=PD$AsHtP-f$++?KT8Ak`P2CLpQIq4FGO897U!t(t)-)m_xkMhz{@5w3!!'
    ')2L+$?B$31aoP%+cGfk58RdCYo@edEMd_5&vsl<3(^RMvHXzxHBX%mbGpjih>YJ#x0nUY`8o|80AmtY_P+K5Bj|%dkg{i_Ue9xOj-mF5PY2c4Aw!j<*qtQn?s#=uaLisJ3'
    'B~-LDb17x^!b)7uNZeuUB2$-l0l8-tcT@4gX{Y1=BZZi6YtX@67~s~P(NIGzRaXFA0xi|lQVC}fOb?b)u(&aqQGsfVz6kk>p^;#rLbY>%&V$A>YAl0O2%3Ch@`dYCWL&4G'
    '1d7OC#G`f5TRckF+`!-8$dcu1W^;ZI<$9W#(SX-Yxo&6$b3e%-<Wjzu2Vn-}`zSvTnh0k4^C*xvO9soIOMX8~PNu6raqbte?F?#Lc`eW>P?k$&{>(YpV<hL|WrCIwW`$j}'
    '9?23e$)S=QCY2^Aa#M*ryOOf2p^M<+=2mKMy%=aUG%lvb#qeE(GfpGuE~un}$`+tD$PZIq7-kd9^@k}CZUqX0*G#!)E7PSH3Poqx#q#-V#dFSqGoNR{f3Es*o@4ag8S34N'
    '8+6CxXy-9UGs45VyO{*$;-9s*`R_US7wsn~==X&75}Nq!U%C95{FXnM1%J{02ao=gkMAS?@sB9P`IPn|;&(OHRCtL0q8-6<*r8j;O{mE#psa$XFc!FIMj5u_sf-=PCNG)1'
    '4jVaa4l_Azb}KooMh6)k5Ma{I=Yh%X1Zsy+9)<D}8gQwejAyo1Q)~5wK$k*m6}48ta^~RoYofDBm(RK$_9uSKBemQ$lX7M=-zh6#sFp#tjdE<l#SD<l7fMDA$kSBjp%Pb('
    's2ib53YWtYMzY)v@^;k+slKoS=t3y$MIE4d0nP)g`x{cmd?+HwN=~8V6srtQuAg#qt&L=DmJwc3&_VgrI|DQ`a0bxTu)K<vS5>T{inHOH%=7}C6r4G$fMyk(Dfl(ZO0&$Y'
    '<2q}oGkj_$Ey`LfAN7_}Z)wSCRB{?zNw5i9ucYS7FK(raTUno^Yv8mZ>IoMwqS8~~0(hF3Xv-BRWKmH81s-P3nKhJEBML`@-A8s`IZy!nHu77YezH0l35>aVFB!bRDD@&s'
    'Dm>-KC^)oRG~NpV?<Ur>7^3qJBRqhQYm}Ii;-eH_5;LiPMO@Eh-1~c^M01jtQoJdFYWPt11E%KX?G@BsaV_AzLg-x98Up$jG>51;1gA2&<}ta3TGFUHshD|i3DfEZ9N+<~'
    'FR)X-o#piX!eoDgxEqD00&WU8p%H>FbDnQ8wcxYz{%?r;`Tc216y!o{A#ByA(+);SRs`l1P<ZLwBAQ!ru1J^J5t>_Eu#iFv;Zo5i7f|7Xc@dfuQCKu5OtZrN#n|hjtmYao'
    'Re4$Wy8_x~Qrm2}fqQhSw~gE_wRu#ZHwXOiT*B|UC6|QeQ+WQ|FwG914Y*;rufOLevB*8Mmsa$`LrmF><!iCCgJw+Mz^#`5@Td-Vp>XC}Kh@`Yo5|Y>r`cgm!aSkDCv>rr'
    'cFNzm_<~T`5aOLNfpCZX`A@XMK4hwcdr9FuXa7)B*|*D|n+W^V&r;aQFzJ9sD>d5ueuV4sAC=OAk4t<1j8s#1ii_rZxS1Ehe1TGU1WHfhvSqYv#U2z+)m1=U1wjT;Hn|$B'
    'oK)eMD{4$zC$-Fkn;1kl;q<xGG5Z>@bIX3fEgKwd*$V#i7~v;U<Kv`$#t;jBKn8eC6wQ$buP3<Sx0pnWp{kgwiqlWW(~V@P^LohZVU4>Iynb@}VLHNt8s3CT9r&I6`FF<u'
    'vuhf-J7=gC+`=umc}xp_L--E8M`D^iLC?yMn>D-|@D6&1QsGXWf_=Ys^n*XMhO`&oWxnz=O{oU_{CdEH_-`7ex(q%__E0+MjCwm6Y;v)Zfid#;8eSLcp?vc$w=2NBi~{7R'
    'lyC~O;k=|Qd;x!>VLRYU_@0L0EeyYW$|uN!d?(lW4%hk9(K@-opU|&#lyDXlA{^FORaV8b$@pLN3+AjIosW$QU;zCw;kS&KmxWKE&?$_V^TX#0^3RRX{76U*>*b96g~P}{'
    'FLJT)ws~P%5GtHch4bMuSjpJB4%=o?+pMdF3Gw(c3Ear-TkIYtfm+`JpzEM@7EPPOY{}0=|3~g*TTU6dN~*G{DrYv}k7Z158-@Q~5{}hcL#<VCwjzl>WZJ-&CEM+UuPbU`'
    '&6DZ4t8us+t9-M`H@l^TT1pnDkhLi{hjMe6i8;Zo7t6IMg^i+_P!^$*LeE*WO4nIRGa~s5D1QN5IKH2kN<Zg?gWS(k;G+LUKZA@^4>M9dG}@`RNC;zEg>-5;!Th2MDyo{F'
    'hHv82gckvi@x#P}$#yWaJ}-s5Y_bkXhi@doS<zux)n>-k1)s#U;n@{5yJ|DP`X7YQbBL!~S;Mb%QKgHOzhzMArE)Jcvn`!&qjXzND!EMg1}aD{NoEZxFO~9Bvr^f<PB*b3'
    'nC51lEJAe2^m6JbU#nzBb3V1^IeKw<I;Gc!9TXBOUIaxs6wZMf#w2qlnKQj<<W4&?lM0gpNfb=-r;|0&%p;IuOy{?$Ih5>zd=vbh{-P5qQSji~_haOENU^P4_!A}3snF)7'
    '7H?i7`RbvYp%zo9Ut)YYqr8l5T-KRZKxHLWSHhVH&mDceD6fg~n%X?n=Idoudrtxb{9chqt5`aSd}57!0N)o%WHL-v7cYynWPh?958($|Jy-UMhS$EV;bnkFF!ssy-{UU|'
    'lEai7=8Mj(ceDJ9U2M1p-_&p!;B_x(WUNXpqU0h&9vR$*Tr%VuoWv;=um6Fv296-Ng$us+b&V3NNdZa>q*RlZo#>$iS7J6LWNT@5_yz4F{5d{PcrM@;`V--Q;oBrGp8?!1'
    'Xum`KcpraEEKdJScs`h6oi>bT%NZ7Ydn@hI@Ed^d;t}G@PvjFTyd7g$&+3#l`;_*$4mWCQ0RAd}+F1wtuFeEIh|OVWVSAJx9!$iy<Zp}c4mhAUzydZ^-x@Ymf5fJ$3En||'
    '1P2mhU$o+t@||9N&}sx7*S;S=AUsDH;roPal--4|5MN$qUOu4P$hEcMPo-7UQlXEcj3P-`1o#MU;a5g(`z-hgbNEvrR7eHN2<omDr_^;iypH?rW_>)zNjc62vFLIvlx;~U'
    '!sQ0C?ci|*ItMCCsImxp5&n&7rXblu$rd+|5lmcF4P|KQ8f8F+D14a?%5q?>sCmAoqHHS4ZUL4zI|)~6Y}qJ_D<g|CvY~(=Y|kQlRs^UV0yYZRY(cUGps<;Zx~<HOHe*>Q'
    'mCRTr`h0<nLbj}O?hkS2G6*b?PMD6G=(OAtCxHVZ2!GWHI>Ar5o#`qYX0jeh_R2yV1?|n!nbH|lI)e*`<(%nqS1Gy5+ks|-uY!CPa2dh*-ZJu6%n{?yT~6+DxID;%n#7h;'
    'Ll-r4F=rBH+So;nU6+dYsy0m3VdG3(nn;PoIS$HkREc5ZDIrghly^aH1?5&u2Py@xle~6AEiOr<go>Pe%E=E~D4bab^(<Y1P!C38?cYpj29tC)t0I&|1(|F^oDC%%R5Bez'
    'a@~TZ9aP?R7Em(;v#2oBUdB%mn-ShaTq5cU3#l+=6XZ}D{5uIaFLRfXyJQ;BJjku2+-mW`UFa((U-@iN_gySZ%HWa!ckdI?C<A2_Eb9Vlgj`l&?WulTkV$3Vc>;xbH+4}{'
    '2RDOYJvMhybJuERTXj-nC)~>IPJyM<DY1u5+Ppyfuz8gq#@T*m>Az-C`zsB5xs`l7TcP|MzA~4cmFp$1cbaI;4$d`$vUKT;NRXaE>FH2}P$pCfEnTpUc!*hL$)$?iv{qcg'
    'DoeiCLT*dB3|nrHa)V5l&?7L+t_WvSIGeG16%<XQqG_t(w_rKLa5|f{^-!2ig*o;Twpj_1!A4}|f51t6WLh?yif|8e$jfT#sHWyJU=T(5=b52;DyVG|;Caf(!@wiB$X!D2'
    'vJNqLgSAvx3oC+fA2P>sR|oABbhL{0Tv$YfMQl33zY#7KpBRr$SGJe3bCvDNuqp_%u?OEHaZLbohtv4a_ffDulOPk*1-ms9mn@v)R0Yc(Sn?0t+k15C*DjrR+*{XyM9POO'
    'rq~Wvn)JXI15hp)&15t~B{F+cnDZOPoY^iPxqJ<**6n7F$qhl(PA*P}>xhPbWZo%5@hki{Wc~YjVWX^BeZ)oXR<-_X!tfW<`N2VEG6!OPVUq@mkvWbNld+pgH;JS(kRg|J'
    '?jgDB*<cFTs|C0H+2qeMR>`<HYXyGdHt7a`5nJeNZ43N*hv7HR;-*Y@jc_oJxF%r!Xr1bH=J4wp@Woz7KBHlY%wU*yRKqONFt4<r(B62g5uB67Bj|2Y4xA#!c9`oQW@NWw'
    'Q#&=yxLW*0M_I@gY@E(4<T^3b>Ss`WJKW4Xi81g}CQ47a^2X;Wo^*lmkSg+5%~D=RCf-W8w0;7Y{5FJ67sjj8r1L+GjoI1+f<j@BPD~YSCg3hHx3&;jn3Hn9?BxPk8)N2K'
    'P})Y!3~wE7hw#SIcG39q%Et4?Y2a17@ydFLY@u;1DU*Vk&I*E5rXjMCnV6%I)Q)Mabz>ehApA=VQGbm{3uJ(EDhjeFKeHvC)3HWlAozx_GM-6Qz(r%3S+y{;3xhnKck_7O'
    '6&ugpnsnJq;Kp1vo|)2b3#1UFK@veCB#2-zmYW@9cG!~1mYfS@2D8ktP`b_|sNyPN1si%>nNjUzP|d9?pt{hx(n4lDHQw|tTwtWskUx|BmR4arUK@F>P)Oj-v{I(E%t&=6'
    'pMiX-8G6bvr0B_GwKyol2|;Fdl>w>_GQgHVrH86L#u<1DOAx=u%()aIyD})p0(s2DO&Mg$C{Cf)wAu`+&9G-Mr!(e|DF^cXESq!`PAL+9b&i{|z0ip82f`-BS*HOyu2U0F'
    '*D9B4i<&O`8IM?gYC0Ly-O}k?eGqnO%g9qxkV&B|=0d$t5TQ^6&Ouf>6<?4~PI2UrBd1YDKcHNZJaYSEuODT2mrxFYi;|R|iO|L@6ie;!iMC6J|A5Sym`U`Dr;KgA)xROq'
    'B^q3;NT!ytA*Z*I-m16C#e~<r$9Cs?^eJl%e^ZLw9r6`dv+O_lt8{%9>9ce>q_?vTsAoeE&-_psxu^e`$dILz*OJGscaYAhx8e#`pH36CDb|MNpAu=d1S?-O8(~U9HZ%Ez'
    'OgpThe@5Jn{|80EeqFSdmxR$V-1^vv$8~I3h#K}1vORH#%~*zI5LU1x%7biXtkcPicA!G=yD8V}T!=rzyH#f|e~c*AV=5qHh<lvsPt7GGU+}!ANYw8m+%C!pr?GMCNwbhE'
    '?6XjwCCn=4TUrN;L3}{;%jx(O?a*Q#p6M}X1FM{Ln^w#1mWd+p1;`fw{$d{^YkfB3g0qHXo}rc;ZgM!G9^plqHOmc9ZlD!p?uHS<BNJVg9I|8sv)X4lLrJ!evVGws@$N>F'
    '96oaRpd|LH%9>5qoCu&-zBRy8irv4OC~7IZmRJiW)_%Qerp`%L2UN3-!Jm~oyyWml4B}c2CFkU_tb@|nt7@hQi!%(|4nf%IB0F>QDL0=x4li(qI>9<uttiz@li4oHc0nD&'
    '^ZaT?p3H7Arnf^b?9p}*D+_Fu<t67Esl^r+-61E5TuGiRR@texkQtW)yoqE&dm`BryeVW#a3_*G$tJbdbBks($+_f{5SW-b?b40<I6>w>Q$N;3SxNnGtsEXFX5*~WImqiU'
    'RO6BaO6)8tqLOfDBElkU;g7m$WpYIau^zRCTf0V7j>@hxlf_ZnD!wJ^NGuLfBxGz?+G9l2@MCC?&9GOu3n_7SxPZb1oq+#G`ShvSZe_JOC`8|-?3Y$$(TSRPW@R~*S2Bm`'
    'f^rX)yUbO%IERwFIcCZ+=Lv($$)TJaMgdXUhV2w(gftN}WED|nNxlU?Kp9QtFxE$=!}NEV5p)D=v8)^`E0Jx=+F*z9zWM?zEyc<TEGeO2gE&EF6x3j88J1OWUaBi-mwwd*'
    'v7!PiD*0QP2kwA*TwH<KLspMBgS;65QU1JU@|w-c@y?7gVDVChSFy!>U>(L|Ay0<ILm3{(FNQbiPR5KoP;q^}eKlr8y@qPWL;Y$NuO<`lKNFrQMpQrHD>$I&`lk#=^%k1&'
    'd#K!fuPZp1hB5mlO=0$W4Hh0?T(~jzbDg#V_R#MVs0XTj%)3)taDEac1f-GX8d2gr8RSvCJIlztJKZ4$erp<aWE5H`kZE&~Ek{hCGFLvi^2<`FHp}55yGNYdGiyRDX3hsX'
    'cUa7H-~tm{#<>>CwR8!n#ieW$&^Xhrlx}qy$z_~vrIof&fWkqEI*54v<PKCCsl*f`wg|!W${<w+&Jp$XF6P#LpM!jk#a61(JlW*Qh7dQF1&z_-Od)4lYr3fZjN5jInBYlz'
    'je)ULj8<3%Vwx^hfLPW8(S#@u;mVRlRI+GM2`wsF33LXWT270~OS-A38%`%!QQA$V-QA_sUA{slzPih(yQFjxl`euafF&1nhq@@#)mcb0Bd3agq%%aFq3}#9m?^VOrxtcn'
    'VP{vEx(Zm7_rR<mbwvtg-iH<2ms#auT`NTXP_yVqfqBS6($x?WrN0hnIaJhAMJ=2|a87wGl~=D2zf9@5Sd&iaxj80sne#<y^A(V<0On7JwfF;KS?Y0;#|@PPtC{R@Nz70V'
    'W-!3bAz>_*bh4yr`8ZQghRUFu0`6%-X#o!fT#QX{4^v={K7|Y^CLleq#;pTAqfiB9C1%L<qs2-VGixVIUwJc^16Zq>&b)5&x*>?*#TiI-n3+MAbnp-~u{sP}b=?SQ;--8I'
    'Uqs3DIODULT~6mm2N-c*!r>f`4(He_ITorMk8qAucv$yQ%#Ga{o1TA6L`m1OFMS|4Y9ZDmP%+Nk8s5!t=}_SGKovoSFn&)c5ifokrRA&kGWH2q^=Fw_)e3=f-rgbRF9pG7'
    'BdZPk26#=kPLFIl4vK%II0C<>SJ=QQVD@40C`M8sEX8MKy0zqzMfvZ7YR=DVWnC_)<^hH96pMlaVD1coYzJjK@?{XSvne|p#E~pgD%-DYSBD5&zZYJkcf>6p3xxQ=*g%LM'
    '!~!7(M*<-LHgn$2*c4w^AsnK&`F9OIA%=Z9nfzX{jjIDxnrm~C%_%y)H^a>2pD)<Rc#>(+JlLiqePuA0g5FjUX#v+T_-3BbPOhv>#@Y0g6w1j;%&dji=@#Y#b@?)L)d|!I'
    '`A#ZuCf4F~0~y*E3NgVf<{K<kTq>-}DbTQ+$z}$x)NWz~_6^r=$&lLhq^}ORDd--l-Jb(xtZQb9dQqeliek-?&5(j{Dtv^$O~8k6GhzvspNto7mEf#$=wRaoK1dkVJ7+jW'
    '1!<HbWeU6y7LMwjcW@8#k~7GV!6G~rj5^U0(zP^=(lAAWh_dXIWy4D42q?>A6C<lcsRhZDot$o!2^lBsq+6J~-KNJnF7Z8$(YB<RN{U&0Lw9*8m6rC%)EtQaL6DO(*6^Qg'
    'dIM_+Z}BKypyq)u^uk~8+XO|vOv=k-Y3E{71EHMkXqH(=Vc6#MWJ*tFn594hu#Kr9<}Q;kHA@*4quoMw3;1k|I6onYO1qsD+{Nj!kMQhvWHJAZ>DbJ_-zPt7`F)JcOT!fu'
    'E?X?r7A}|RRH4&IIYr8QgvKHz6e)w1D!6JM+o+kj6=Eu6`6$yT6W*ORAKCNDfvUltOLjkW`B~@hP~>D}?y(=4l`sndlkl0n%t8=6aGUl59zV-;c<%G`0)D5lcK(tmS4<`Q'
    'CBSS8{woh-FSc=pC2TqHpW2u@J|{MLQOkd7;A*xz6OxiLC@DQX3s<oUvqiFQW1e6F6JN;O^}lYzyLc0$M4ci(76L|p?&Rc`A&M09@(jw#(0q#gstaXyR1tuGl>C+tlV4^='
    'N)lyfC1sui`^CdPQt3gdbj?ZYIQ*P~G14yZ%n;HpI7-^daio352x+?&*Ni7^)ia;;EHeW=*e;|U6w+>1p(xz5QPR%L4v!`6a`>2b9S!M(pW%&+sP*<BIf9K5<YGF?VVXp*'
    'VNtq^&7Q1G%FfKTu=359EK6E8r7IV4O_2G&uR|n3Au~0<p%IrcX|HOlpq8o&WCpdRl3J=^S>&Y5r^Ax1;=L5|zDFX=#Cd*_O5TcpK`!(n#X3^)!b`d6%9B&{BW#&UnO9yT'
    'QyZ6FEj_3LyofD9z$<2SoSa(btwZq}B~ylhFP2ofB&P%AKuS8Lr6stK?JdJRhm(y>7MnJ(rI0PrnnLCjb0V1&jX-uV8OdnUxv`j;-|Xxh%JPJv^yIYf7JLs!)l#@jsi?xB'
    'md!ai<zFWzl_x!i(sOdsDJR{d#E6NqO&Lx~cM93~O%5_U9VT*`a)G?8o|7}flr4T5pHdv0tn+19b3`;`Sjb|59D;0fCRt@Z#R*m`nXTXq!rRi|l|NRo&A*Ta|2h_#pyIfO'
    'kS!TyswfliKM}Xa0ukPqKir*v$65F%;Rx>$&W2fEP>=?!5D&EoKc5Ic&#>@w#0kHQVd0kqi9iV={JbN=uM}-D;pac0pbYpB4<?MK*b^*bAMMhQr_9KS6=8TPVVD5V86m)m'
    'qXZZ{vBF-YP5SYOtnRJjBRAl>uJL`JnCCUN5yp4VIU(0ojq-B!gbtu|z&;`SD|jbP+Q!QGP@PlehT=kX21w2J%u&MZ8TwptJO6_C!<bpFq~U+za2QYha2OBknWs(r-^Xvj'
    'eYBTiT+L!&?95Ef80Bhd>69W|tw^|<b8@a`N;C;qGaAVh&(+vYf%-2aG=xRL!`gV1_;OnEo%K4ri?OawVco@-GGa~pQW|o<cBeKTw^=$~FpS&XUrM8%XQH1Pyleha`g7Tb'
    '+NACwJ3L7b5<biSu&ffF!RHX4=0D;(d`2EVrG8Z4cljURvTa{cF%ph+k#u2^bfJj5@J(1$iw&LP<2>scTD$`G;P`%g3%YBtu}fU;tFETP5?c$|T3|l>la70IMfpsO5)1mK'
    'NN;?v;3IJ$U0T+KL-d43&EX~SJu5z$Q8jSpHoc%<oy<iHQ|HO8U=4n#A5V7GC$)wLaJ~LG%4YdVt?U+zPA&@FpDSjE$!wzRD})bqA24>cNcdb?RZd*^+;)r)U;H+{sY19U'
    ';<*M^!5Jul>j5eVEE<lZyFV63HxCK}6bwMeEO=A5gLBO;DWIazslafkvLh}eM_N$gx>zYJ2D^<MR#At%nGUiz%A8c>%oMX+%^Mo+WVAc%<hG|;$*5L51blY#*lT1S)>lAz'
    '1#k+&-!$d#UdyuV^7>k;ufI|NT3bN11<+2Am*%20Pfj-FWTm7qJHbT4L`WpakV(HZYdYD|?CG?u36}PJtzv^9f1M`bO(lR24Tm?K17EW)SXnYYB2KTOIH%X?U#~vgPal&s'
    '{>nZzBYNoulu;3tv0L$hMVEfP`s4aof&-LEtBhM&$T=#G)6%sZW!%nD)2K0VoJ6)H5yweN92;d~QN*z^CXSP4X0g%a3d54G8E(F(P0DXqf4#av5}zfudPYvR*y=v9N7+`-'
    'F{Q`b>L#aCY;~{1L9wmw$S{wy)h%MH=YYjR8KbtkSz7J}vz4rDtM|a$`qfmT;^OW{s91xPKZAuzg=;3n;1yQzdJ;cC9bOXy*7R%#1FK2q33J5f#lSklK&i88{Ztz`OZ1rX'
    '8C2hKxk#VJPO2XcsuS~H7PFL4prk|M*8H)^Jdg?hqtSLvkRPJFkTxIwl^(+wkQ`YmmOloh09k`#7!~6g8nv;oAYU4TG(8*gx~4qR5ze||#7i*am@e{+WY4IJ9F>=#5-=mq'
    'MP5FoVT$laWTkbin2~vjDXsHiV$*HHWJvwgR+@h2@!5Fw)K<SsVtgjE8?5k(ioLi;r=r+)>EN1<31Q6>Gwo-UZK7;-PRJ+Tj$~ZTy*?|x*B5jvn{bhR!UqTO!O8s{jogPM'
    'x&m5SsbLyiLvUSVE48++mTCG@7gb%@QjfP|n>g|>E~Ol+%StY*&&--C1v4TZyc1hxmhap!b<dBiqR836<Z+`47;OJ0z@7LpLv@8OLU|Fjd_GUDQ#^x5#9u`IaF?3#R<T$s'
    '7Q(|L5sgbnA{t>hqOk`g<ZU#fkt`B&=Z(cwHV;QM21g<qd&fjHHmCtBl4|F|TX^3T3Chx`43>nNw`l_UOl^(YJK97{tew&-U!pf@1h2<av%>3HQ(Aq~o5QG)nVd0<8gUZ@'
    'f*M7ms8Ki;HB7@31PV2b!>ExsGh0w21eH_T?1ZN#S9$C(KnK-yoOl(Nz=QOCJUT(o?D`2DonoklC&#t$3}`6FvIcp*>_Q54h|^^YHV?P-ET}EQ;!2q<J#`fY+u&-rQM?ds'
    'sUg-A?j-Wb3iY`o?S?%f_?uHo@y~b{QEs?HI*?mQe(pde+@~!gS4}9B3bI(ISPY?vC}|TzH|;rUB{s8*z=Y6E)^1oBCvkgYp_^!B`tYpRO)$2musU5|!bFm3oVxlRrBAdG'
    '>37~Jy;L2QezjBBS6QYr$z)aK6vmS>8tqS<2;pi_0dT_s;|CKbUqLfTl=!iN&ta=ta55S{J{x?;jvud`$__tH+Y%=w?%>Ip6WoCBB5orUIC&ev!mpQ=^gsBP7T5aflLHf2'
    'hpaFZ`6-;6REv$w^0OW3<V;uF_prU?FeN*%o+W=>k&lXeZLs3&1+}X_Ch1><!i7m4(h);}BZHilVljIhR&tv4LFsl%XE;RRP&>o*3z~r4hI{lALky<ept}?QGzs5s{-S#Q'
    '817FPp5HkuZtikqey4Hj0q_J0Ge3^rRsKc6BDha4E55`v+*3OB9WVUg=mN7ZY`k~lGkUz_Y6*?F>KYmNO28{;$oj_%JNW(!81D!14+(e)kMh|(xIE@O^wNe?MQOOWhwp2r'
    'X1@wpv_&U9mulmBF11R}XMI)HkiuUzS$-8taZyr^B@63-ipwFQHoxh{Gr@ae@esLd^l?(EcxpWohCk4l%1)@IkK<DbCnozEr?xj+#g-T+tehF-u$0P7l+#L%@xtl^$L1IK'
    'xPFucO!3gXhI_Qpx=t`a=P>QjABS|N*vqz$c55RH<EnUuLBkAV`WL@x3_Ln4H;)mtwCroN#u}ccA0FTH(eWh!nBmJf5cX41Zep#Xy=<9e5N1#ej&aN&>}!Y9zfK_Ej6WpS'
    'nVGc|6(%ayq8HYp^x$FEVhF14br!`~OYN6129bS7+0%lr6L^>Z;wZ11_9XzW`XQM)O39{_980E1aGTv|rBoZ(lo(&YV*IqP6Fk3%>o{{H)lI2Rt6lK2qzsBM0<xj*N{F1$'
    '7FzHx^rCj0c*({o+w%ePeoe=zxOhUK<{E4y3y42<G-^8|Ib$?xTN{oub2!Nvi!-xMh}w=hWyeNshgdZlKSy$X<J7o+O%pn`_?CFDi)lhjddIwXPx!vPk+DTF<`FGz3}beh'
    '4DpP)jY}9`L#Zl3cps}(jl;YzUacC#``W-TzJ&6>f73PS9F4@9On?`{l}{$H=u=y`PAVE<{{QGl_5?w<_8FUj6rS)NZ*0{(&+QE-#dDF=aa^SEg!dSM3x7_Z#hdJtZ!ZUT'
    '<E{zuan|vBmW+f<U!WW*$#~)Acpl@x<Rw0b-^I`Bqhmr1D+cwkE+ifEBPYnR&Mky9L-Jr&A;NECeCP?nHP|I>`OZug|NmRT^|^MC_554aj?Mf*V=h9U7IWqjHu`1z<OUx?'
    'KL!7efax{bPHnu8srCz)c-%>kPcolY{CD)^V|-rsSp(Pn1@!DGwHkXA7x<lhLOV+Tj(+xOVtgpmXPm!8nLe#wKo_5(Ju&;|+({iK)lmJV1TEjB{XxSWF*&iFm4hjrX1s^)'
    'j(4_C|5AGV|0L{OIVg@{lS~kO^-~Iz?fB*i`X@TR6u501UPEx!rRwmAG~s}7z2bmpjyz(i(m18Sx_@|jKgRl`O5um98OeC@Rwdr~p@a}M!iO4A24*8=LmtriFt?EAD)=lA'
    'tKedR&pd%o;f11hIgp&P<=UIEg=Du4J5fH2Ei?O%;bmrf)mykp_g5WdvaUzzvX1MU(8Tsbrvl(jIBh1i&R#9*oe9W9MwrHObHue0D4P`*wubXEhXdy}A~Y<crllK4-7GPP'
    'ZNlabYVEoP=oW<fUTR(v+f*|yCJuh1S;YrgNxsVY0>S(W%BzC&8G`;Q3J3%j3It`Q96rEzWS<=6meFR*W}!#jHI-Ah+bGQckm8h%;dz-U+pdZ`^214FW&IR(@HYI}XUfw0'
    'DeSTCzbRJzu|((!Xq>|C*L_OIaV|DaVaMOZ9~@t@c7Gjrx`jJ%Z^C#jbIw<J7dGfTteY6Tx$J8R{C-Wso{s5b=>AHN!%f;DZKAnbbu_l~yszb$yoBGQld!mY#aDXlzP&xZ'
    'k1j|*+Q+W3yQfUrN4te=+{dpc(Ovyq!f`~%SDWVQeyBUv?AC=MgG!ITaXB2o_Y+P6a!)@gJ7I#pA5X#_KK{?>^S9U1ag6fHlhc(e|G-*VD9I&SnVN<#Jvt4)0=iD>Qq6_y'
    '^&^hvi3^&KI-18UXts)@*_txO{i_x<N5s*b6<g3eZ_2hNh43fZF@o8Z%Q|6PFuNVB;<C2IyR2hdnv8W>hoSJKg7zl-g+9(tQ95-1*+{I$9CcFEp44s-W5@~3hc-`LM{mGS'
    'w3y>zWcG46icdKnMxywX2R|I5qL4U3P9`jF9bQEp?>(5rq0l;Y5V(0b_<5W+VGY8>r}Mu2lO5njeEoPcUtM4Pe!*}%{t}O?YX&~wD)oQW8jmxN(>Rp@(%O^y<F5bme!f#L'
    ';FU@C(D8o0?Tg`4yl>1dfH7B=^K;hx%lHT+=jW_)8}2?DxfuMMHT`-xhUnbMbhK&+e$Kkr(cQ7=!Bvy0OO+>USFk<!2_8qK{F*H|uU&h59dqK2M!&#)$Lqfn?!z72*6p!<'
    '=y&MgEjd^Ccu`tk&i*yMTXo0L6sLAYne`{yaZ&Z;ZY{D0Kh+<ntBq494BhLFAJF?{#OIB~IUfUmzgF>isc#=2k0K`?Tkvb#tve1kj+}T{!B22KW5HFb#ML8hY*!^tS0x4*'
    '-Y0s53j7K8B_5ZnG=2%VwSJP7BHdpngfhQ7$qdKe6W6ds&J7#4aa!%v9}xqGa4$_*V|jwnXxUF4Lqc3AlrV+CXfM)hno!KylTl11oTNo|rE6$ZSNoc+uxsnnjjqS3J+X-O'
    'hv`R?Z>MRR+z&O@DK_ed>X_Qd_D}Iu?IieYznu7wL8Snmsz{(`YNJ2Se)niNujBJsg>PtMq8Ll3(hPKe8o$KG5A`c33o^K-Vz$yvvNf&UMs}OE9&ckFB>u;F|A>^FZOCT('
    'SuPHPoeXw^9lPE|IojlA{2P&Hk;g+GPZ;dXn73)T>Ryzst=HlY5Wl$}<@lLp+Yy)SK<ohg_DgcY&LCnt7$EX`!YJVwpbsBFX_)vvx5=?m`|v|<+<)js*yDhr9Vcu_P!`y~'
    'Gi6Z+uBDH4%yD2N{aJ?(YjPyQQyL{Xk{p!iWOF{jiaJUvNXnrkS4wvEq`M9>4i=B%;H8t}V7Tyqea0!AAC$Pfhoo-{9PlK4pyBuNeN9;E?%_i>cMHSh-`~d%H0Fp&Zc36%'
    'f+f*H37NweJN#NFFq@0_3R{^6QSE6Ge)5QbW)A#C`##Cr@2R&YhTsPb!S_cY_=@hRNclkLfS<%n;=6Q86S+k;alDB>Mfov&?C}Qv^E){!37YUfaRYt6V>D;MM+vg~-fUk3'
    'dFtwX)Zm#9Sim1#rarqILqbb+xzynGG?J%YnEW*zt<*71TvL8oysgZKrI-t}mQ}Gf>S%+j)b4!CN{T65%;cOUJe1_Tf*vTA4gA^M{hMsCu)Mg0N=sM^aB_~n5@w4TQB*`l'
    'VOU-Xztk9e;b$?Gk#AK~8l)*cW!ubRO9Peg74fl{ZJYA4;j$i%MOr?jNu{SjX*rdb!)ask&-B%iuc5(14Ziu%44=|l2`rJi@~JC7*h#?|u##X^)gr1o_1rpg@ISeLI@)+H'
    'J|Y-$DV<hY+Cjx#u#Di!hE}R;R(qf~G*MlPY#g(+cm@@BE@7qXlGqpX`14qNj|2H~Zf#W$RrSDGtY`%~DA?5%pjm;lpdR*UtI5+Ic2U^XFn*z6bq7^<ohRy7#77aIy+L%k'
    ')Ove84+N$A(n~0<D5ZpwiqJze-#C{{v+WfOLrQTc`6<!Q9OPcQn~S={Sw_yXX(EIQ>#49lbp@q;BfpyRD;wgL4>rTYx*y5}UR@nE)LaC#6xxeL=cF9SVr_@@580_vc*DC1'
    '1gmRnskZuZIgO;UNTmBI1mC$RM6=QgE2yx7b*vk;RpiYqOrgS*pgL0|NPz%MBbcSm%aIKMI;hp?%$1nyMuKvelU&X!*>KTQK)!rf<cEVi7%8r#0!j)chAA<WP{8O)`qI>D'
    'O0G6F<BwUK%Sc~$gh-!Z$P|~Ng*c^?&ZIY!-mFeIOSa?cw?%&|XL0i<*(x%phFmpOE~=6Z!!CoCY1Gmx$IlP2ak2pKmq=u2#6QVkwy9It=j!l2=7&^W;|-HLYz$Fq7|PUX'
    'rnOnslvUl-O1++v1}dt9xolzwN+>AXg>6IGC#(^Ei?tMiLRM65PCr(bQGq%`I;%}cp`?&Xf<kiD{s0C1^?Ct&mCoZQmzU)_Oe+skd9Yg+jh1FnahA6TTf&s(cbUi|$LJJ6'
    'RwiXx<Uo{gFp~nA5|h?0JDDU>L6RktESd5y<jf*Rb}_Uv3w%wsRX2zxW=|tWS|wi+or&a3w5O0eO*Ti*5)~_5OD8QoF_V%k>Dk!iq*Rj}|7`^$L2lSYiTX@EW$Hb8%1@R%'
    'Lz;n7^l8cDvZi|}-3z6R^Bvby*SEH+y{idZ5T6i3YZ|_;L?7MCU~Rja+OCFEgYc2|duC=Y$Kv&$WK*F_ZPM8ur@W7`44N&KV%Qim^x34#ncN--!`VStr~4E0zgMwgDK#v='
    '4CoT5TR{z{!$JPyBl?3f<!YBw?Q+fo|AH?Pb%LjjJZ;*|N*^G+1wGTqGp!vU;s4VyKIcv+PFt0TB-)7H8I;>O4NPzrlcy;$mlAU!7n#JBb@~`L)|V;=@0l&*4*1*^J3aR%'
    'I<}Qu$Q+IBG~ekgMAHKqMy|l60s#{+V;beAvNr7pS@W7^%O_jDqm3E=0VQS5-AycU6U>xgPB4*X*35*7EWHv%jwNPliFgw}CiX}<JR|Fvb+IMPRze#aMGO{KgD;CbnH4|<'
    '!1(4erMneZNMSRKwPOnpN30v~#f*K4n7AKVYRE~V#pEv*SJ1xk8?&%J0Kd@o^6!Ss8I(06G@HV+8#={;RA&{ktl5P}G@5o=Za3xj$eA!5*_Cq2ki7)jPlL!aJZ?)Go2jw!'
    'Vv{sywm#&iuwPE$s`UHG?{7^-(BXG9%u~qr3aJCu&Q2-wP>DJm#AnSSYi4c=`O`WQ<ec^SiHah#Wzjj5$Z%Q6m}yHRd&;y7vL)CO$ev(LB5#^}86yuA@<_^La58zcOdyYx'
    'W0Hqi$Rig@8)2U=iRvKRN!d<Wdh!RtH-tX&m`f$hr-ZpFos={)y+IhCd3x#`N}XevMfzEiH%OU~tx+~+YQ#gCARIMS@6eG$$I@||PN|kx@l}>?<fUd%a)tva8IoCF<v&7w'
    '`AHtxTu8T;bIi?YqMU{@AC>r8B;2jQOa&%SKn-^~q{R-4l^ttDq5i8TyRLOmbH_J?yVtXlmFI0IZ#$d{E17W53pG-xz7yz1=79ZN#=S^RU!jExEfICtV72JzXUS6RKgv=L'
    'V-6W}axD^3kts)sRi-;#<Zua;Gg((m%+4wh{*!zZ!1gQ?Wt-<)sVLQBB#+Tzq>$4Rp^ONt>QHTMC2O;{ki3zIog#9EEt`pHJlb9#)-+H_Iiqw4d@izBEO{(YQ$j3dfbH8m'
    'b${gsUE9`1E$x?yLfO(mEgiDK3jd!qi)MAn!7saFiaU$3nIxyM1RKmXWUhfaB@@<Q(|IzDy%efysG<f|5gfstC`M$kl!B$OtdPb0ueG=Vv}j4g1L%|iWF6$eSQU5R$OtCO'
    '2s+1&V1{PVC>_~+u7j+jSmcK_y8HN}+pu9a)y=#@G?t2LDyw8=4}KV<#~<_iPIo@J^QKA5yp`mxl-=|S6U!;FG$lf5ku;~M8;&~T3^KJtT`l}kcQ=2v0h?x0%gk%J#Xmwk'
    'mCJey=~`Wb3L+LrU0FMeYG<8k!qj$ZN%7Q>rwW!5oX-ZazibYhWe;*GD+1LNtegi_3qcPBeYOU&Ho+;dT;63?lBK#pPSJszP!wERpyT}hYPJSoD_z5O#gCNI`)g!{chQqb'
    '8U8dorP&gbDbbL~HikY4C=HSnk8~z`#h|h!ku}MhLsplg3Olxo?XyK0X)ocg2;ai(8Z*rx+^IFv5@0?O@Iw#6p%}P?wO!j#MGY0)AcTL2b)1!^n~)kRsi7LKW34`x_xqgp'
    'RDT}%^Molzbu6V?;h^@OgcCW#<P23xubsu@E{5}1hZa@0vB8L`tP`b_7Eoz{y@ec2a#YlJDrQi{jO8K%3%r!?&5+4gN}o|6Cy2Gkre|dxRMDXhyPW4}CVO*fkV=Eh08?jB'
    'Lz?Knb+UKixy~YT7S+l^H)kQaBjQ!O9=l;7?A5V(S;C6?MZTrvTUu8_btN-p2dVsAu1~1Ro?1$&#Vi}Z=@QpRhDI5QSt*#(Mb(ag+Jh%cok2v9#Y$;P7_x=KW{@?*FN7Bi'
    'lEYz*kTsHAOUboRPpfE#ojUEZ$6}#U|Lg&>1q!VcvDPZBawc)Q6|ofHJKVH0UCpddWSJ>TL|+ADXHj+*RImVP^iiYdLa2rhQBE*>8|iFg*>tLy4&P!HRX&|6r=4R&coT5}'
    '55*fu7bcarQDqx^hxN3qI?Ajo@lcU(Mk2yLBCP%`Gq%%n$|<L`iABg=8a1an%gHIe{}*IKxW$eNa+EcuA?(l?yxC=xT?VIiK#;}O;RH3~SS4c0SVP7JIjiYAWiozeh>wrQ'
    'uRu<g<nhaxp^k}alJTn;9lvU0Eg7pF<y-`Os@<beJvd9rT`IOiV|pW{HD>wc=s?QKPivs`2B>4}#aTk`lKL^@`b_Nb!KVe?+^n#M%4MSx-44derHaefcv$ycBwRjhrm)o&'
    'AZoA{kTuV5q0*dh$bouJX4q)b$e(D+BvYm?jPqGRNKVqT)@LC~VzYqRSH9Q~MJ6gSivI4%2v9~Kv7Qp^p+~G3$3n6%tj(or|1zNKp|PDB+hOyF7pIhbrKiY_y?JGnS0U>M'
    '&h=Ntwkqoef4Qt5xG)!XvCS(Hg_l9ybZU^JB89=SG2hyCxi~fy%x^;3Qbu{mSVw#XmFE63KV&;1Oo31r;Cci*T*#=-><b%YnV(LDa}5$cD5t4$mfP_mWJUj<)M1C;euizR'
    'OW)MQ)|L>kW@u(*5dIbm2>X;3oDX$B5HDYQ1+`aP3$b};HtW}rc&wU3)Et6S37Yc4<O{W=QFl^t5k*R11~*`UhoZi~PWkqkzy^m*V4$3dN^>CKrhpR~A^0-q`PO&&ome37'
    'H{?c&QX7<$&X}FtgO4YSdeS;3oJ`K>W}}cTt6b0xlGL_xth8Y|YBCQ;MmbH*0TGtvy2*E+t1Ps|)|{OKr8B5>h8j4|bh+#?S03AAu44QibJM}C_L#dIT4Jl|7sniZQ?ofw'
    'KW^2<E!qF7?8UPi<6MtUwgB&o9sW7&_ZfEPY}aCXe_w2g&v)^cy11=Y_OX6|@GC8LV!Nh}@o81Z_%yQ-txm?9rVhU3T&zRu(&cEZ^bAT*hax#NQBK`!fvR0voHP83pY*yJ'
    'H^qB7zgF8pC|BCi5J2yVO%UCT&mA4k(y5yddJFe!qin!`;&Zz1h!bVpLMi`=PvoAne!}9BR@kfP;Af*#gV)PR(Ep}Us>|S`WRLi1jCwm6Y;s}6o;lp_HRXI`ILbHg@@NHs'
    'rBi_XtX8DtQBqz~7QTSL(Xd@=eow=&P;)-Xaj-0oc4#{$td(By8FPwBB(RLlDW;1L!CmjSQNUiUtk`VwXBn#m#hkHKxV1_=6;U7zXOCHhJI~^#Ot%W+_At*6!~D@Y)$7dR'
    '*EQgay@q|-WGk#2zYM@VM-Lw5S#!R!5Iaau9&M)o@0fi4t2(u7xS+}}VAlCLjB9x*D-VC<TH5459OVlfJrL)%QQF;0>L{EVSuA(9l8Sw-pbVdbb9?L@oCUHVj`e{qnDOa^'
    '1&<T8g7__CN4K9{o4`h&r~^(+6~;**tK%}jB1`0wq`Q;tL>p7$M)sSXDN5Y2_L~J6r3ul7k&_RD4Y(zK3!kq@@8`Z7Kk!qxB=TuotHo_aIdv-_PkT#?+u`Z!xb)}W@x`OT'
    's9j&_l|IknPmU@Q_Rm=2@*g6gk1CNTWkpNxo}<COjj%^fP`+2DM>+TX!_%b$_`V1ymQ2a&;!X8ZvOn35hwuZ9EtSTpI(P3AjqUD#7>*fNzGGH+R{w@bmuL`odukcWM>Pwi'
    'x5~wY*S*Iy);KjwP&&Q>G5g<mi^d*zcMfxgFFsCx&TnzT;SXO0@a)5<w26x97Z0B&@pm*)^PBb+fY5?hjtY^+F99;Gzo$`q#>>joKEj`irNIr@LVqIsFML~q8kpy77xBMC'
    '{dgaLOw9WJECvZYgdZK{SYB8||BSd@q9&MSs*~Mc5-!Q`=wkyI*Rg1og%~d(3)Dkw6ft9iRliF((b%C|X+Oq^`6-MXdIt|Cp72Tv>r)BGS<3Ty7gDrr(;av1O7n>Y+^wUh'
    '5~k*W^Ep!+gBO)ee#glW)$r`mGkMg`drmjm$M3v1=1d+XLrRCw<jHo0;B%g``QO+z{#4T`J;vgn@kRZFnAzIT*Vg}gRQ|_cB~Z&4fz>3-RMmcnB5%hoQ&od3usXU-bqag@'
    '5k9H^jANI$*~xS4ZgPJ1u}iYLc4UYRuwS=_gr;5+>X>eTHHO&l|4EeJW>(!_<1VdKI$jq+xxr7#0h?ELWy<oUcqqjOE)zVAAF)MSktD{w#Uop=6i<g{wbuAdJQMuzB#kMi'
    ')DYletX^!6D+aCx$+Ge|HF@C~lA4MV^SP$Xyy2Q!RZT0nCU^upV+~1^hBS?PEvNc?sA1AeI>FbJ{W^Ra(-0QoGyEsz6%>R?ds&VmHnOo1f!Ap@8eUe>Mh1TSykuU0`!EHK'
    '4<n{MJp5=OKT5+y&cRY8k@N3U-}6f&raXk0`j9+IMVRk^*XSLYLe21y#pAJ%$C3|}4<0!fEW=9{FZc<9RyUcwUNgDP0r9MQGstVPy2$K;0y})DXEM7;f%0Pb7g4$=`(a?g'
    '&RlOUixTFF-gV5Kw&8m`wpWVWg>t+c<i4D*SE&0k_52D0yhw8JPZ{1WOt*X%{E}L!9Ncm$t-csfPoVU<RUxX86K;Qn;9>!G>i^H(n*dl=Rp-Kcedo^eJkLYjd+Xl1HP7?d'
    ')pOHb^uX9iGm2nP8Pq7^j7Sg(A|V8kAR&loaEt?S`f-SlC`O+#hN#c@`y9~l{C&jXUu)m0>Z-1yg#>6rb2xSGIs5Fh_u6}}VehrRttd1l4W(p7m~4DfE;!_;OLlh)O%NL`'
    'xvTIky>2j2$573)oldvH+)T%iZo%*iN2}S-r0;Mog5zR-Lz&quB)hnH*ul1;U0Lb7@_15qgoo>_Y6q(I1$CObmL4-PF~eErx%M;#Z795;Ifkx@K827<Sdp+dgGjV^wS#z6'
    'ySPNEuR$RXx%?RH=**(G=#-HDEh)^Vih9$?pz?je;Px_E5gOM!DQ0A1DbtYktrtKI*_UA7E3W5`Py{YdB7|5-p8^iaww`tR;r2@fte$h=I!7Ej>e}NynMOKW&!Qun^&;)g'
    'i(|{yA?mG@H$X4FhG4OP6~b>)l?N}|!oGxUfJzF^oyjt?m3}d$vQ=bTv(#{!{Z@F*L6*lQgls+=d=`&QSRosLxi;k5CS(CLRYt0!c#NE0*^SEX`7)_jKy~}lY~m%9YQBj_'
    '*MK_*cP7r`PC4Un$JMA{$Du2inn7w#?Y)ep<yB_XE71z#HD@>M-D(nQFxHPuwbX_}wb6#XyY{qWPy3KejyKY1&&Gxk8I&)dT-=Gu_Q@J1YrDm47O%5*wZKC@l0qcarUj`R'
    '9=G`W4bGZj*ky8{oCzZn?ULo{_BLj8fp&!29er^0h;vtuvx?->R&k~1j-or-TS0H7cMzTZwQ+c&ecKU9d&2O9ZEh4s#qVaiSV6wtFW&x@6l$?(6VayXV@rSLQshURO}HDX'
    '0d>Z}68e@74k_24bAz-6n+P^515}$r$Ei}CnlBGuJ{3kPn9}B9fW?C<e1KHU2a}2IUXzKNG7!t8V6oXO+^&4`xLka)ICLkRL@E#pAQE!1ik!0LV98mUFg4YPOiWH7JXVv9'
    'r#qxY!cIipEFRoJS=vrkYsh3hvMwq=!`U*@#r_)kxeNMy5d=cY2bD>t(Ai^;z#dQ$s930gNGX+|M2zWJ3ZUdGC{(#_D1}o+r1GvhagS?GHF9WXdZdgj1KXpr_jH<T9Fw4l'
    'hL0R^>J4LGWxSK^^N5uPRlp9PorN=TH~*u+D175Nkv*vl`TX=YdKt~X5{{;t;*sMNPv)QpK@TfdVU;wHG~5RBQ5Y3_1<sng2zSvPh1Z)-BAd)7kxwRr=pRZd!J4qbZ;z+d'
    't;XvNOcjP4tP3pikmZ{D1FA%_clNe!5$)M1^3iY+;i5{D^r<i<nQ}%^ym0L}TWxK_mQrOA<pmkiM+WwDdtW$$G9?L7a<i49b=bRvA6|k(ogMS&*dkseFBuuf*rfIZADP0~'
    'gm`YA*0G4rg#%rrUfg<PC%+Ciw+`Yc1LqG8oQ#2!#S`bO$~-DtwiL0Ye2(f-_s|!KDqqmyGL44_zWu%ee5FVPkx13Y)cZUMqy8>^5NInzdJyTcOp)uwqC41M1oNP~0(;Ue'
    'BQ~5wIGNA0(D@08<JBAS1EAvfcEWI*!!U=<*$@l2UlB6-%p@_do7}dAX%@m_X=<Brne=2jFEb{j>LK+bde}goZwYVNHr2K$Q2}jRwoQtA*d%8m(8MfcIZre5n{**PC3#G3'
    'T`ZCcVoPyyt9&Cfl_}8AB+o`j-Gn_T@Eyrw>tuPJSf42`Y@L!%OmPmR9y3^1$vuT)US+7`elzz}D)2iTzc`!xTTtIN9x+(mu#Uny>K%o5INE`&Z<BRm>{hit)O*w^P)oU8'
    '$nEK?qNjaI^uk;eg}ARK6S|6(GCqkL*^#WE7*0x$P1}*Rhy4`ThM`Q$3uPWX^XfIE&U-bi4T*BfXn~Q>BOLY@;VnDsu-3)zWjK;YBwv*QU0`0^7MVh9%CWaqWFMPs;`;yp'
    'ShSvevy~nd#qS+fZRI{>Va4@k^IJ$Pqc6#W0s16vHn_*##HM&3-C<HIQ3ZE`P4U0RYYdyZ)ATDG-5XIp6Hxb??y<0e{C<ldBD_^5!^K7%6W<4V`TrD+{Ig~z;C<%1Sw0O0'
    '>j>71aUQ32ne&{!mXM#W7f~zLMKh=kpx&nrLXCu&={HIVHlK93ReKTDVs0L}nMMhXQkQrDir;s?I$8ZIc*ISmb4cbYA{OFB#LF@}JDA8LQEV4i)l3eVOln4boL+@l)&FWF'
    'CR15vsBO|rsS*;}k#itkLb9!<GzAOllO!Q&za#4A8eJvgH8qCR*gy__g(;bBmr2%qW)!J$Cd%4`hr5T+Ika0GO*&aL4XQIayTCUH;tv5ooZK?okaA`ua)FgI`VLFu{f#CX'
    '&AqaROvFxVE219V^sK^%(`v94aC&mB1NHhzts>5;8;xHBc~x|v>?nFL9jR$;#*U=57#H<=sC|cmPlX5pBV-_A4p}i2Oj(h!Mx+WuUGk-Lm|sa-Yf6bv2IuE$<u@Ct$Qr*q'
    'v}dE@EI8EIA$&e#Mb0|lg~JG$5i-Z*<dc=`k*4IA59=aSxR_P-DBVl6{ZF)q%Z}?wmVwnaajl@kA0qk>(m!u!4!Yw8?Gm&7ZA90|-K`|9C})0<=sMxATVvb-?>5PO-2u0$'
    'Ul{MFC;b^wH<&)HJNVBHW~l01`i1_xliq8vDSof<m%1-&Hnk{;KMqd$IZm;I?lZW^@0AmagJ1AXrT*tJJ^v~G^Qj-2zRzX;o{7FEW9s`RRr-X9?L--rCLMSq|14_n0~UJ7'
    '!ltglLstF`sO#}V6Kq*m60S7&)<nLi1B;WsECP9%!tY!TyTVS@eHhp+-c+?}6xHyInM{6q3zyXtU?sLafkrGMT9kygSWrK6pSbX6bI59c`9_4*ghEdh&1$BAR4!0JpkQmK'
    'C3U+gAUXYIE2pL{;Xuk3aKY#DvEGsKw6R^Q+K6IEj&`I`Pu8`K6Toa$?O`1%kb^Ii3Lp{6$!6+3aoBxk56mvZ0dq*a`>LEIl*#yzTeg6L$oK==0^%yx^4(|;+1Q#kg~Z*g'
    'P(i6IE@)*otNhutzhzdXRnmo|D;h#H!pzk)?yA65*6zGHCvxr)dzI};C+v-I1JSMnFQxhf$~|t0JXHlA_k{uqg+6V{Cs9hXJ`)%dqdwJ;z;Es6?$dk5XIZHab|Tu*&#J+2'
    'y2i#kGi86#S(kXYdx<sl_qUcDZznptLyX8H4N_0=kNV1wJH^G2WU}XO+C%ET*3Wm6ez;pF{J(2|EN6HdsrL|PBoFnAd`-55jSpAC7SKm3VT&YemW0irkJf#gzHX%q9QW9m'
    'CZ{vxBc>0&2(4UmN}s;N$r5W49FvkSGAo&cRzA^sH=qmF`jBr;8P*oYr_YJ?rE;v?Z@n1P=hop^sqfm%*XHcd=~pQhTSF+v$`M#Yx7DYKl_RuLowY}9rLwDsZOswe><DbQ'
    'vr46nO_N$fqP6rnezP8vm2c(TYPHBp8GKK2j;v34%v;Afd-UPbhi!dRMplYpTYru{g=}-WFU3|GarGQosnjv&R(}iWVmw)%nU$Kh(jRk<tReNrcOxs6+Vs&ev|3HfhtfxA'
    '!(a)mjG)BI&(NB7^sL;mt#4o7n(NiVukB!=oGq5KrE+rN)6}r6FI#9sEn1~btT{HVmt#GtTh}d;u00>qC~JG5Z%voTt<Y!fFm&nrtvi-hbt1Mv!NuoTWVv>^+|hF;V+v#('
    'e4Q(}TIW#4#z#&kNM#&+-8$zoCO-H&vvTH}v5ZMNzuYl#Q4<AMLUJ&*h_KA=a&ok?l`d3pMRZCBr!2T)`iSU5T1w}jzsUKUgxdU8#u3o3EVrY6#A#Xu(}(Hk5wWe@)JH^)'
    'l;mkzK6L)ALy8fxMfA~1nQPT6BDH2}WY*`_dMls_CD%Dg@6)v6JBb#>a?7;Zc(gLPp1Qk@=_O-&zcGD)rVkm@m(z5P78<nBq=ji?$C9yQzp>*0?KouYX&8H&#-3?o?-K3Z'
    'PkRs0-b1w1prsC4YSPjOEsfIBw6S!Sv2?bvbdIrffw6Rnv2-ady~J3087*CIEL}<a8??WJ_BUz&2<;!G{nN(&vyA=c82c}v{g)W~FQxr2qy1OXfoVF_Fb;Llp{8+Ygbt0;'
    'p=smLS;nDrj6)X~hb}P=z1TSPN5-L-8HX;T%Nlf9lP+)2<xRS>L02{@H%+#PjSr@%M;}bZK*VOzH(U38E7z^VbKIkq#<z0tos`Znu+mlmeZO_x$}OPJku?d9Ny!(9l}y$a'
    '#<lXrjb&(ESoG1lh-{W-HDzf1Bg;xHj>+7zk|4A~G2co>9BZm?TdBKk4H-QveKw+>1~wdtmCCLjYsntk?C@>4vr46nO%r>P#yWnp`kv%|V9h!7<mbTpluz+3k8WI-rki7Z'
    'AuTJfd)C}(okLF{+r$c;ZR^iZR!HAUYdVgbXJ}3OW6ps!q~7>$;K>WWkye2<y;|wRw_&jORz^@{<>%VMxK{4iHf!Hw3cp$y$tPh6B`mRog)cms8m9GS^KGbLV11vDJW0K5'
    '>q#A0L(;Y9V;W`C#%jH2S;M|sHy!$Z>yD{aoq)}kaqu}5(3vMJiG*eK9E+JeF&2iF1WOxz_AM(5k{}k-%A-CfVkSQLI<|5a`OmLM<SakA;u!}YftV?>rcojZOGJn%nMko&'
    '1nHDEPAL*nj(|R-7WyaW&zS^t=JH}plQ-j79*_EwF2k~+(7Mw)q`qrx2>BUc6~Lj3tq+}l>yTmuY=JdLqE)YeJQbR(&#m>AM-xh}`GO0nX~lOU%M`P;XtnWZW%34^UZSJY'
    'RYa??&}5-XTBy>FD``iLj*8X;EK!Z6rm-|)ER7mV)3kIJX>m$RmuNwHIcX_s>~9)tM5vaT4dXxu9cUT{M(Dt(h|mLP(SdX5z$J9xQabRmV<f7fB`O^{hYnprhh9vF{)kwX'
    'UfQ5bn=Da{%bLdJ4de2rab?4}vT3kHwFE4D*a8-pK0*PDCtxw@JGPbktpu%<uHzmX(?oQJeE9Uyx(?{;R!WaPx9$YiJY9Xuvr?+oVOcpG`bFDjWoTWP^wGKqtWRTGpVGJf'
    '(JDb~o8@fN>1}J?wXI2STl2`W{!U=!@N9NO*3|l#np#$<7g&F+(#^M?yq?XPCiEnYb^K=a9QVFw4fQrXd)BA)tZ(s6&#iYI`mn9(c$Sr>^sH}=)h6CpfQ^|)G#z|v8nJbL'
    'vO>06!LyQb(`trRYU+CObF2J;4Q2DJ@1JY4-AJpoSt)&Z){Gj@`cbpCr>(y0SktvOw(l{;UM-Ad8?gi;mQX}4TK(L#zV$sDD(G3?=L4J7>lor&R<2tlU3)%0c|B{mjcE=0'
    'S{>1mm5$WvCmx^0#X`Vm@%c2BB9=(x=s6TJxk4=cERopq*|YLAB2R6em2)Iy;)Ab4D`&px3z?YCKDlEOZYGk@<_VeB5+R`J=~<yCf5N9z+BjuQq~+=%Ev0jiFLH)lHeFyY'
    'p-aEA+;;krF2izZTX&WZ-}1MX51$;NSgY9j(D}CxDTZ%3P3ws0dIfw^Yc6VNeQvF{T$)gFt;ynQk&8>do>m)=Rwlbdpk7APS1yavg=yNcByx05gZ4DF`0RLc33}<O5H-XO'
    'y;KC}p$2KWDDv;z3vlj5SdoHaSGFul<x@9^1N)2quR&WC?SH~h!GAJQ@N8KN4jtjA20!ipC!%>pxo=C%2lcjoWxh>Q>V5$)u78PSv90~f8fjGxNC;B(BSf#(KV<2o!H<TN'
    'PWYkap98I*5~JBKu}PH=Q!A3WpWaGpO`hsKG(ZnfE6cwjwMX4-dW4`(o$bYZ|Emr1?iNpG-(H+!>20F7;od`g18@!Nsq;BAb^VI4JyeXL7-=~=HKB$I?Z~x{L@*NBrpPrz'
    'BZ}O!*kx~)(JZ@0X?qmWr87NL|0lwcc(W7Dx|&u03RyMGM#6}MXM$9Hn6QN^X_S+ySG@u6<%iXH4DrNxh&uj_u*W2!${96uL|u>1n=z$wWfUp`YEZY<VAk$sS#KPJ`wmE;'
    'RJI*Ojf1o;wur9l1w}@Ue$Ff)8($TiwY^IHsi_lr74{<N_U7RXTeGlcjXca*@xwTCLYC`N1^7a)0$c@K3AP>y#W-bDsfUfP)7m1`tQ}H>^qL}!t9(21ts+ELi=g_El~0D{'
    'llHKE{U`O(vi_u}1Xsz@23u1Hu8gX4)nlfA1d2P0qbQD+D+mP>cEs#4S$#>^$UG|xc@joFIsw1iZ%5GXw<7J#nvpl>6;4<EJs9kfQ2M@56`^WZ4$a)&9IPoL10y9tOZ$fe'
    ';`tQ41Y1O-DC;r9l{#v*^J?&#y=J)O6c|kPBhg#xM5Z9H6J2df>h-uu19Env%~SHA;L`g+ctTtkajnWlBM67eI_^hsb=9bv{~v~|%DB+xDkM;B3T(wha0>hK`69AKS?298'
    '<Wa~DDVus!9N}cRY|(?qqwY0+V8*-f8&conuJRc=|Lp>yffwGW;X~9%XvZytZMV>Mbg@sJ{WZcJ_${d)$O>+JKjQm)w@G-`MQ<1E4XD4R?e8FLeJ2l?7iH8F__f}Hck9(e'
    'yI)PiB|77k^cE^nWRBiI{basTLm!$o=0_hzrunsEOnnFULxaz4ZGq2yjr5A*Bl72)MB4;<g<3zi1k_EGfW6aOhPRk3ikD-i6v#nl>%`SDbTPevtNlrQ1TrfBFTdp5V^g=&'
    '#T0&#aFoc!HuX4uV5Wb@&&=YW_b47SkEx#uCf#YOZyY`2>P1kmE?<uF<y*$FW&9k02kV_e?~KG?k2xmbm<Wv^Fp_AXIyY9rNNJB!m%qh~ZK|sep@=UBU(Qp7tIg4Xt=-fP'
    'OI3Q~u5=aYwtiU;OuLbFMw5uf{WS#Z?q0Zi&AqVps}4bns321wP!aWgV+VP+(?<=i#SZ!aSLXbiP0WEVp};BhablLM=*oXLji_&NLicw12TtgkLaJFPq0m-JArXoNkO**}'
    'iuqz5lp>iJa*<d<Hjd80laXR|Wiv=;v`<|niCWq}O8fYw{SysLG|v#1zeW^Y;aCNUvVeW`$2;N8Ceui!>#|+Rd<|PW>t%G5!^H`8E3PweifW2af;hHyr4vXex+T)8CK!9('
    'K{{YV>a>|A<|Oyi)IcW&>S{OFyR#FWod=u(<ul_fRZyy^QK)eV=<gg(Vlcj4I8=88XE);))7}_7gAEyO6Eg6sZK$?MXxmURgK}<K3A}`7SDU)qxSc5b7aB4t!<U}}-(R3x'
    'jBgp-SLoFLX^4ZecV3-$hXJS8>xbLx_R`PkouD6aS^91OOaX-C6zJkMIgETa7iToNTfl{e+c8`X?xj5u_y(&<RFfmJ^JY^#7sPL4EMG#tG%St}qut_7`+_Gx*K<R0dwqh7'
    'GW;)uM1+TP$yF6{4E1BAS3Imvtxe9TYhmXqcV^I;iw+<@Anw6ev|onmW!t8(ICX|Z9(EPcRSeA1K0ln*WCUq(Q8-BrZ^hu2_-hH7Ml*({#QzRSQ#PWpI$|~96WjBX$WIOz'
    'F<jiD)GNNtBYL_}L7_Gza5Ca+l87`BYKSMuNV<SzVNjt{mBXk6!xco!YOt!l#WXry!O`dIf~SkqN1Cw)VvRx<3OzmIhq|zbUc(jk?4U>ak8=wKrz;&OcZTB#CWCSKlm0lo'
    'aj%@5am4$B!w3#LC%36b@kKKZtC0?j)CJRTzTS;`=N8>X2E3UvQrfNMy!lZcsIQRiUWa=yto>znG<wkNI~Wq=td3B$gm{~HI3Aqo!Bo$Sm5TliFsIr|C=~=<rz@L6J~ghx'
    '3-T!E#jCTokVGLprc`}ie41*^&(&6_!BQ4&Sq<0JY@pGuwsEH`OQ)MubLv5Z#Z9)m7Dp}KE8V`HKu4nGVaa6Nk()wcin+#EX;HjQnrU<;WBrKrO4i-hL0AX9z3}!1YsijQ'
    'DyURCg6Qyfi-_thptIzkqg^q$>X|T7oTs31EMj0=>J6kkcae0sHtul!lD^)LP94uWp35Vb9gtS7#<0|<uJEbHC6Fk1j#jhIRj$7=D0rU!aehKQvF;hY#<Ygzjw+-|A>nb$'
    'EcbjKKOXgf=@#uu@^j;>%dRC4Ygd!^8XqQ~`he+|#yY>0->vaWk(X~1SCfCx-X-@MA0ql|<0IPd<QK;Opcxhs%${cid9f#)U`A9EM%3xf!<&zCuki-mEW3kFgq?g!`@?Po'
    'y>2%TWUCieH~D$oF%u4C;0k$s@C7ti<WZ6E1zZSuTn=$SO~4UTIjEju3dP*8cwcoC(NScEcv1+t7tArs>N;1ceg9@6zgABJM_#EOvOdAW@$}?Yq__9h&|R4nx7v6F$(Y2b'
    '+Qb*!rW^vLkst5OqB}h({wei7)U=1(-rNFmiz8Kxv@a-Jtg45|#6;aAC?kWvAq01eOo%$1a5zJv=P+;26+&YOO$akMrLutX+?F<MX*)}TX-@CQsr~(DqxT$fZa%BJ1#Mfm'
    'Rj{pcMB!FaH_%>63}Q=tUl=DxPnI_hb>UD~=RtHI6d%rOXzHbyxb)&FTs(D+j`%&;frIttJ~U5KFI4Y?!34_Ykk9oC1e69)3J)VZC<A6RCjNIl+MzbW(k9i0K*A-0#*%|2'
    'qhdLAp8%s@{`Y#{*1L@sF!~J=5y#{#e}y~DJq8T3VTIXlwzH`F1n5o7C3|lKj1Yxj1SrtMI-T&U7w#Oy&cU}ZGk6aqj%*qB=X^C*!&qI$)1S~^Q4$NzwhG#6YFNEXdevRp'
    '6TeYFBPZUt&1?+$*sR1zDs{noOd8?meAUy2E-k?ZDk)S_TO|fuHPoZ5`O{(@lc(>lVR!8UQ4VHHm@eh#P@ECQ^UA&>7<j>H12|*orQ#mDtpnRSVkgl7=5|BfIrQeXi`<y6'
    'W4>PAjpA-~9@N<b!x$JoEIehZgsD=`Vu96^2hCiN9Yt&_SLack6$G)%yAPoEz**fmv-?U#zoS;YRs7#gtg?x_<hCldwN)2U-KGvhT|7B~@iB=uR51;0?A=L!VOl2EwS3_g'
    '=Px#P{*|;)Vr}EC{HOE(P)L195Oexlh&ej_6Ov#jy_5fRzaDg*{@KIjwBwzm_U*#HT^iNrRRb?T-wO^8;PAjJ6<(|s>R70x_R*Ql>PNa$=wxc*OtqzkEw!?^;tK`N8ym*R'
    '@I@lZCqkGAb+u8fg^lBDVdHfEe{AZE?u=u1@^r4uCj|#){BuW3$3lGguOJ?=G;$9l8uN|Puh?9i`aEoG{csw6hhMmcU&wJ5b{>grv2}Mj57Lqkj^R`msdS%seaBo#`Ly4c'
    'YlwE;WYF8BD7)w}alrfE2EvyN4`Q(YER|3X(Dk6+KUr6l*>8Xrrs&JK83GCNfACSzO?bUQmniz*^e|k^19u7aKVuwy>B^s*23X~NlZnoLqe;*-^n=S3o$+r5U^m5Kidt&$'
    'B$!uuQmzEui0>O>AGIoWvZ7NSHsEO5*Z?Y7GH_?zaX917AnZZAm)-`}b;eoc`IZ5)7$ulX)(Mc?h{A}Pvl;a;ebb;*zhSI?nr-82@GmCVx=bZlN|u;>K;S&|_g<vv&G@zn'
    '=9)IejA);F#9&5!hMFm2u2`BxX<8isy`K8dLjPH(_Tu#ZmkEy0d==xR{0y>F!U3<~0n>Nnund^Xlrna5g4sGc(;61YJ1!7wtOj1t*N=hzbES(fu+&YldXei1jKMb{gZTXZ'
    '0rU@@tqSTMW-558Ksn6yszU-kE$~>AX-p<r`4Zcr_id{!rBeUeLa#Wix_G=-)h<B<6NI?!irz<RhAmcY7|azhBNb|s3K>_{Peo-PTmSoJFLA>*8k3!Odc>m4Sjak!vPAoD'
    '*Sqwz+mB$<#5!wtgyr&<T^c#<iUFzd8B*gbmTS!Hprch||7wi~`q8&q<7O(iT;ssH8duq7yAw3{?xWrB0}!=vD2}dZYDHL{-am-`{tLWpi2XGLRQ<|3p<+9@Y7MS<o2Woq'
    'hsiLb`#KY;`?Wj}AK;Pw3N_!rY{P#Fof3j)lJ%8l`ZVEdeFedi;P(pd5WJzh4}M$PfwZIU!oFB7hFT(AK)59SloN$^6dF@8OvMh0kejJ+|L|?4lbIv*)dWRii&)y7X(obH'
    'Jt?@a{*)UYYsQX@z1@i(XTgn<GvY>jG*U#YD789oXFp4TzmQ3!dyQY1=<*gM!^`>d=dI!TY0cwG>LISm%hdE3X2;ZpP!UrGrkp82JFeE7GVOl10ego`Cd@X<Xq5Lzml*27'
    'NKfcoT54_FwC}?Pl5eDav)DKPMq=~q2|;0akI@od?-0tfJ@JB{88D?SSw5MvtR%70;mi3lbO#<Y`qZPwgN8(aYd)~06<OZ)DSo4j8c<iA2zB{N2(-B}^c?|gIfb8pP(SZr'
    'Jr=zPv^zvmu?3hD{nn5G;BN>H1ZP)#kVWSlRY6tdL9p9ffw$&O$CN;wy@T!-Ap7@eu&9UdI9M`%8B*XkNeK5(C4~Dzfu{NgumJoC0_si1(QY-um!A@hPfmY}M3vr*hb4VT'
    '-P@8W?_)B17U??EJtq2%7+9^iXZI|<)%0GIPkoly=yy)imq<XAK4zsa@&*5Xi2(0?)M8UNl7MTmNzMcBz++~gx?ha+kJ3l267I%UExlCH?esB=yyBYjsNd4HW_l<6EyRfb'
    '2t5WN#YgC8pp#hN`n7R@RI%mAUvjBm(|1ioc2QT~DuJ^m3DrHwgWF(pCKy0CB$luZHqq5=qN~*=>rvF>lcELI+j$%dZ2D<4U6^TJPoS3qjxLEWYQ{rIMmjW-ND%3;yG{pu'
    'h%5@;V&SkrF7;H<Q&F=}d3y&H|CV5msvwl#VTZ#S5?6GOiOhrW${s9U<rT;38wC_f$J}XPPgbU?p+o_Rf~}2Q6LdCVnDSQS?S9sD-S#k?VU^y+lK5^DcBw|EARL|~=0rEl'
    '-QEsl&m8Q)V8_WC)GUE=!mDxR$u8L9e!~rNl9hilr3IGIX3Gg~K^wjNml|uJ_BE2UeokwR3PMe(tI9=+uxS*ZXGz|965LT|7WS+)FA;H-Ws9RYBo6SUHuyrm3_Ll9gua^E'
    'U}=-Nt%+y`(OfrkupiMF`Xpw!l!}bdjwnXoCHO)D%Q=AVAsw1j+K<xyu`0&e_iL)w(Ni;Rr2|eFUGW6si4H*kV!M*<rPE=KQ&cuNhzbtgMQoNmq-A}*iF%jX3w3VpFfxaS'
    '8W?Ksmnn|6INIXA4yl_-;Ok5wQ;4cx)fj|V{vQ@`MRO8Hl7eDMsDx`k5R8hQl^`nNQKb?K%r1KNz?X8B;A*q9$&?S95);`HvSKukt9%jBsJ{dL4tqcBy%Mf69!n#Z?onOp'
    'DhZP}{DKfan=7J_pV3gs0^1d7r-dwv)5B>Drgw|<92~;nkf4zsDeXmR*Hi;j5+iZ08tRp)12*@1o!#m`Fh}?DNJL4BQ9w4QjoS{{)YZSc!D`00S=P6p4bNyn8@e>Kp=$z;'
    '0g1v*<vhrEdL&pRW+vw>%*xDKxZZOIdgC3lgjRUHY=GIj$*$oJ-IE8^=UL2RpJH9NGvl73y&?E^9+7Qv*xIhP`Icacm?Clt2|QW49t|QIOiM&XMZ{)D4?21TZoFaZfvv~a'
    'gs&MYq0pnJF{bn;3Q4plT^$le1eZyWWlXZu03b7B)(UyI(C$Ao5WRA|ALG3*Qfl@(wp(6tuATy^qR|#xKx|G7_th5a5G0_qKUje~E-`pzbBz@nm2apA1vRib(jGy3WJEOd'
    'Ho+8D^8)=B1O>UTO@2<psZD$u65_{wd+#BMyD0{d563HrSM2>X`aYfJdTJs0mH$pSff0u_YL5HZ;^y044JYB-ull|~bitqL4H_@J)s$oY#ZUb!Pyd0rBI2rSA;%m%<WO+P'
    'ery@#i@+1IHR+|T{n%c{nwxiLK96E{nAOzl=;I^|Xl*GDeSt;D8T0_%L9%A@X8fDD(*F%aqP?CwrL9%4KcW9+UU_XseUZD>#K)QP6Dk4K<_{qls0sFUy%V)=_ih?}udeFS'
    'J)(>{<^<|W5&1!0BMc)bfsWj(MzoFCBRH+Tm!LY+F0hP!djG-|0%y5Xt<ZMe2mOJ%e6ZGudMAHy_<cNF?h+BlR}#-9pEgBU1vatix%v0orA4c&E!x&<QDc3JPH~IcR$H_p'
    'Em~Y@(JpnfEG?+%;5>r!#ZHu4`$^0yoTY|GFgT{p1<oz(LTS%L6%*A{6fTtcy@5e>mO51lismZ>|FV)tGAt9p6?+Hlox&Qn=E}%bbl9?vg^!gGD|trX8^Y9Hbt5Y?qpEV0'
    'k#p^=P*xH~?w*BnHhQ^~{#93-1*F`yeDd*se0VfHtRy(JO2G5^8p}Lg_wY3m<ec>BNVkN?0j1`CEb>y*AX<^hy0VOuGRzeT16gJH6T<QXA<rtyXMSjEvHY;G{9d)~>G0zK'
    'b7XEyA5476>Vr9G6_5k_Aky!k^g9XsfASp~NUrg1BHyBrq`a0n_oz|`g;1jUpXAVO>W6rQZ9ZF6g1@qHWaHr)!gc!~^}kbhxV^Wth2~=}#0OK^WAX^8UBZu?`^bn3rz_0l'
    'QpmNCND|f&^?BnqCj9R4I>zg47oDtnGw4o*r)XOWzIrK$LU5$DeaRV6IaV~{k&|MWjATQ|hP)c$tN^ubqzxn03uR8DCySn}Ym!cK!r7J%ARXw{6%(ul2_6bM+;F({*7J*D'
    'Oa*gc<br`D0!dYFSJ!Zp)D+9oXiS2?6D<EH9@02vo+;Vds!!vTMKw;DQ{$9Peg-fn1(7lAa>5~tY9TR!?9=FW7FCb>B~C+auoguvJSgJ1+=gOFYzCLool;ZEM-!jd_WI=C'
    'K>|6`Q2P$bBBEf$M7YfoRmT90-KT+zPI`|aY?Fm?+MH)Q70M*JwE75KDRsZ;RujD+EqJ3-Tl-k_{0jsw(+%Z@AMhebh!Y#pu9zzZSHu-zBk)n~CBMcE2K^1a&5-G-I={?c'
    '4E==1cpOn6%6}X&M@*mS9{PpWpF=<A%#)DdY88gb=7{ifUx}apN|*SxQWnn6|80<Q1*}1{7iO>39aFzz6`wvKm`KcR9~Vrd*9s=mVMT}kL4Y_~kVyZpKq6f$kVt2$rm|_Q'
    'm9&L?bBGxpJx`xQDOVaJSBzeGlZKHV`YXT`G=+h%oMbN^)-261SzzIl$wp(B(p_|)#$Wm<mk)zyWy{Eyd1#mY9jw;hV=R!n1w`bU<BHyB&^w{81&GKwOFzfkj43ufxj2I='
    'pW`tk5&Jnyic;4RH-+fN?E)1as!9LBMW)E5RQM3Vv&dRNTib$?r9kdRS;b~gG|EHIIZDO%6Re#qv9kFNQASa)%0?e?QH<Q=m1P`JRm04q1urof@WSV>DvC)~HuXu7Rq6{?'
    '4Mh4y>y)~MZ?MSE$#SUJm09NO$+xnqCBTcS5(y&aZx_P^FQo7vQSpNW_m*-Q#o`tv5Us2c<)kMjVu;0DV^sJ6u|&&BY+TbNLppB@ClE}C^&lNNb2~}54goQ?CREDHMsc95'
    'x8-t871RU9jcCP^7F)5Yby1*L^GVwC(bd@0gvywaG8fq9^~S7-SzW}8#3h1pq>I#c9?TL;YOk}^do6C$6ZL26iTd>C^m6IR|6y>C8dEppS`xiF#d>vUgmy)d+^NAKwj1Q#'
    'Cj;Ae5L+D;*@sFmRe8qXC^3IztCbm5vzb6wVg|BsGa*(qrtEDMlxn8QRkb^rsOwD;@~px6EAWd1V;aXnNin8h%ewc3y2W%W!M~k9-C1EZ^Pj~&+<~rGrix4(n=@=Uo~~)l'
    'Lp8-k4xK;Lg`uu9L^5|}(Uo=d((Wjnxug$CUr`prvjU62y(jr6L|<;1l44rAx4=G_ts`CQ2x~<1K8+R`@pR3py&|g@szcP>Lw$YJ)y-UULGUC;D%90QeZAD#iR!4DhMKPp'
    'QeQXq_HtSbS7v1gjQ*<p?(O4uQ5jMTY8Pi$38WFq>IluMj@1kx7m)bPoOnF61#|G{G}L5S@7*JOI4EJ7s@PQb;btNhV6rBdx>*>3X0)Fqz1aIHF?uHijh-#m?`Wp*%Flp)'
    'MW5ABYwy56LqBwm>leM-Wg3gg;9DL9uWh06zRplfpD~eoee35NjQ#3Y#={bK&eATQpY>v<CVJ1YLMS*zi))3@q8KBkm^iLTxT@9VbRizvoxr=ONAC{!Cdy#CA@k*nERV*j'
    '7fBp<m&hZBmPgi>JnB?<BafTiJa$uIxa=t>63#X!PD{4ddk57|#0Zai{BQ+xUZ!i08&j+oqAejpDJFAGfw%{8&wK>KMlp$eT-AK)$M_`c&!-A81E(orx69Z2)i2E7<qDtG'
    'xeuND_H|-k=UHM|p4@|dJ)KMFSQ6=axN8YrOG{l?>NzYEZcE)*>g?Kwu6^oE#g?U7sx6|nZEHKWw4W@<Eqe00z7>_Nq9&c(z6I@D7VB87EJ?+;wPUfpeG%=8YQOp*zD_t@'
    '^$wwTh&4iWZqE>U1`f;GO4oTb$mUalJ9b)j5t~%`3i1`b8eXdLP@52Kth!5f<4KR!1c-fD?NL9%L&8V=%w0SxMr=p1HJYtu{m6PNvMi(bag)ZHYKpfC+XAO(J=Ou$H!cnc'
    'Q9r_7Yo4ZU@C-3^tEnlyBTyWrq^vhtNx+Ag)yCh<9M{USgT(q%@tACV<1vx77k+C{sh`pL(p*k>yb0}6<3q|5h#?STQD8~XJYk%Ye#C>STv9(a_LAY08JpMAhlp4;|1y0{'
    'Zwg}gc>sTu)CC_V=EoaS>=ON*Q~WLS!4~GipF@0F#9!pEbOicoC%m2CY}CY6j3zbGFWo|V%RN~u7R;UAcv|4ntaS1Fv^UP#cau6z_8TcheF%$`lmYq<nQ=f>MIs1AREb5J'
    'fJvxf`kc&UjWpC%#>Y*}cUCa8@_x-(SR>2_`~`6>YZDADafr!@#;dU~m_Ox$p)3MfRZ;z1$u?2)5*mFg9!Fe@*P?76A8*sUm?e-%v09-4yJWXm?V0oW^`1GOZ+Yf?ZpAZ4'
    'skf}b0~k=gTR?2Tdt#vwJRX+|9#_PJkcSoVnQF*~P{0v@D<D`k34egaWL8w`xJ(6D(=={@XQY}!HKXnQQW~YSUI(>DVfJf;STCRK+>hhlVi?`YXb^F~Gf0neY3zd|Yz<y('
    'k}WBFWCzz&NU+6XJYc-Oq<n|pi~8+Z8fP7JK)#chkhy_Ea=HK4lS#yr{aObpnIlm|qACwHS}&qrZ0)G!e<{t_U@AuZi1;;XhTbYx8Xyr4AnaqgpJqk()A+ub`|T>o=v8b*'
    'vsfHbuL@J~6WSWTfgUr9!9M+U$lf44^xTT=xdVGN;!_veo1VQia=+fzXy@AuHeqG=fg;z=q+%vfUy62ZnRtaeQX8p&m_XT%auk)QRx-kZ`RfcY?@g%>;X0NOZ?kBW@<$E9'
    'p=zSDDN`;>J+f)&e%Y*A<DyAl=7fUNdV|HLejszk;TLL0s*7^!c4CQ1dW#{^+B^Ak<>+?VoXD+DCUP_oqmV*V1sn*t1cFI?Vf4n$R@oA{?;!Q5h<Z@wlb!t<c#W0)3ze?!'
    'AI+0zhAx{E^<&G=Sk?U^eI6|{qEeOB?~J8@z`>pd`Wj0jq^cEE%Ysamw&vkI&|61$eV<YTEb%&2G7P`hnT9)U&cd3P5(|Z6Dr7;x;&CD1W0TdD5s$@!Of+-}zI33XO6pqE'
    'uZg+O2T2$cv)ix8UNx^3#sr7(rq>DU`gh81o`xHJPb<xodRQuI-=w0h8M<Ol3@olF8!?Z8K4JQlnRY6A(Da~LS^k%a{D-7He5dFcaen!6x*3vl|DQrA<Q!C6uK|w?86JMO'
    'm#$>xNI++Dcd!}yk*EIQPsxY3FMs%-WTns1*BZz!muGb#vvoGtwla_%AsNUq@7jSJ_nUcuX#taI4djvKf!xUh*(y8saY>zCuN!V>+{*)!&5zbV4lWO5=im|b@bW<JQi%u>'
    't%2-a9>~SkK(=OSlABKka+_@Iv0)$&E)V3`+JW351Nk+2AWz9ajvZ$pXO()`^dovk+hj(4+PH0vo6UJ&GK+g#44sj970If&EA<EtRw0&v&leD)huFAq@hRhr_z>~A1lZEz'
    'gU!drhs=yr{7Km-R6Z7G*66P@dw2Vt2)dnigoDmFoKcyp>E?!LOApDIX_U|`1SV*SwbQd^J22aMo@%r<uwUz^ak0$)wN}r?Ph;nbpN1iR8XsKir$Hej1PT}db;k8tnAa7('
    'oi1)Ix;#TUKR~}AdfzI7^y}!w8hiB_$vgE$qSvtE!dbK3buDSI-h-D*O*$2wxiI$(5$AP;xMJZS_32&~7AQEGOm{nr)U6QNk;@>HX%~Z#yJpNA@gm}l$mEgFhd{uVW6lY0'
    'zxJIAyIG&hs;+0IX!rBr69xKY?%6BKw7%Z)jQH=UH;}lAWW7oFlRWT~-n_<W66?;Jf;S}-b0r^l`c#V5NncJNXHs6Uo}eLT@>+?>1ew`{(gFn=48k8&Nmfr~*IdCO%&0&J'
    'p^!?otB0h-Z=t`}p#hIdk-uuvek?yn%kSk8XlKl?LHoVX8(Lm2-{U`3uFyZzHu^CS*ttg`YS8QpcRY7KK<YR2TC^l=WD^PNUN2!os}gop!LF>bLc<ca=O7KR2zy%2Kk9LO'
    '%)C5w-^N219=##a)63)Y#;ukOW3=%!Gx-=EH`A-<MO8UE7*DxetcVU7jMb-^-=~dhESuVip^Y9w>Wal<X|P$UpUPI%?`v)P!ezW#*E6+A!o{mMXDn)&vBWlc=MmYnxi$Q_'
    'ycej|>mK#nmVel`B6b}04|_@HA#@))vm2+2f7sh(rRK8`iRIfNi+f}DL;H%|d^}&V*Glxu_gWJxOu8><KbZfbYmoX1?!+_B@1{<;!;zZ1M$5R4HJ#)Spj01Vp0%M*E}r;u'
    'MLzqavQ-b~gD1X-=fA4eP2;|x>~tCw<XKUu-0q@m&>Gp1$si{X>8Ul{G^CMx#kJU>yQ#n5yQZ7Yo%mYaN#9z}M^<=XOnn@8fF<?&iMspf1N<L%ocl@UNbi%I_sNfeUcUKW'
    'S(JDmC+nS351GGZLf;maTgL0DSE_M(FHV(e{IS|TK_~5$Dc!5-Rp{L&^MmU=-tbDbYm%1s&|#%sW1POZ_uG7=gJfqm^fwQ&@=af7jbSF*r1u-|G0;~(ZBw_nu4lo|i@$w?'
    'MR@d4HTGQftbFKBJiaP0R|oCTv+<>y=*yPlj>EoZ<EyvgyPM12%u{kUQ-84{Xpbrs=c+b!E8R$xd^@dmzm5Je-Kn?9oax4l4yW0Y??<tJGO7JQ)n{l2eVP-Tp=6`xHu3u$'
    't4Ih3OUm~WbIK2xZjrUw{yO^WXNfOI#fF+K>Y&sjGEM>eG_zVdpt0fg%yi0|fHzUjp_r2^9T(UZNFkKcZajeq0ui}aN=t-JuPiB4DyUVwC(&8IF=Pq($kisqE}I#`%)mu@'
    '!>S4fYHA#6`_5i;X5HdvBg<AnUl2B@M_|HPF<h8d^GDQI4FesD<!Z3y$);?8c(NG^74c;2h>tIOvenmkvfa?~WV5Y$vc)5v;#MIG6=7$c4lR4K4HeFi+0J#IY~{Zt80$UR'
    'Jj!Px>sn8?Z>)N<#af<h;x-nFEqk(gv?tr>swbP@?F_>nR%vxFzG^J{>%B$%^|V-h-qrHAc*L|iGYAL0N>2=4^n9!4V-igCdfKOlt%I%6*1k3S-$>HLT=mnJUitj%zz-R$'
    'M#Nd$^@M#0d%~hd_`RIOu6J6Ai5ihfX>B**7B#|+h&v=d10DoCHoeJ;zjsBAh<elN{O22$eueu?n;JK-qvu;ye~SA}&)k$pTKU&bc?5!)HB%l()K86HGadXS?xdL_a`~|p'
    'cbZtFL33H;r~A|BO>Y;UoK{fb6zY?Md1U>%=w%7>ECx^v$)Zw0<lAXF{EaJ5SFF(Y;CXt_SRt)fyFJGiM+z7bx91nDzTKGEbFtP6deNudQlpfHku|*PdzjOEI&0t5bOGs{'
    '-ilF2So(LXHyiJhnD|JzMdLoz9zi3PYD22c)=rKloo8SxRh-xvSGyOVeeYpqec>}Q2{ZQG`}wNZiE^)wdcJE(dLjz)L)>Z5N0+ysT^4p1vt{($m*iXYWAU`wr)^^gUAI9V'
    'ow_u20*dub+2n8YnJFznkNN|vBMZkUN9U@IiT;ruq87o|tvjYRBwV<jG&x2UnKmQG=}WN<?|fAphBqth4)qb-Y({6Jvp@$G0(vVhXUNOidJkFq>Et{{<`c6>%*%TE1=&N$'
    '9vZJ<w0`CaAxC5`YL`UCE{riZDeadf?2;EHcOVM;NVp5(o^+1hNQ2}WQ@g&z{8p8dhzI>yc=PrOtYvAn=}f-G_ztS(96T{s0gi&D1WQ4*@PxQe#*!YSeMPnZId>gaR|$+u'
    'Yc|XiJ-&XBQn6M2AR^NYT0d~;o%Yu22V?5iO&yZw#UXic1jFKxY!Zj$LdzlfGzoMa>c`M#4#~k<%bm-)-XXb9WyHy8#Ua@<WSUa7Yq6n2p0L97UAHNpIYFg4`5!m%n)A7j'
    't>HCGC#q<btAS*z3$CcBahd7bOhx4`m{?U&*L6W}s|!YDrYo(cPE=(YKg6ahRx$Nue9T1Zkan**McskFqoZyr>Q4MM|2$PcJZ(Z9SwwkA?FG&)tu5hR)t9G&Z2v%8_o1y<'
    '{Ih!9gNR=_KZ^O$OC)Ngw?vgr&PTn0zRx_OXi3s__!y8)^a_`+<q==4kNEhjkK+xTE@w{ATk%mK7w;2i#A;49IGRIb274!-d;e)wk`3^VQ5Q}`Ij*8NnKusOg%eN`>%*os'
    'BUoFnN7ic#Gbf-_ul%lQQ~5jc+<1tq?-(DkZsOInZDVW-ImMyLDX}SbiBfSIR;qkW`#tGM(Dm_!=IGOiMQKGI3L2PGe0uEN;_>k`!cZojBVs*l++f|bwW`m|diw43O&wkP'
    'cJZv9I{Z9~Yvs{(i|J_f2A&z3g{~qIGX+!%YKXX}At^%6-7X_iM?U&eayvfSnMG%IT)p`DM%M4rLx%Y7x1&-uW{4{yRH!F{NQgH(tF9qrLcVsn9o^n3-ushk=sEO$7`n;4'
    'iI2~-Z|+}%yUm+ePE*fe)nD{e({a~l#-0N*T>MyT+IEfLJGZ5}wzi-?b*b+;q{!@5X7V1;5wHilo`c%oP4}#X+y?ePmrXx(ySRW{E*KrBUm>mERCNBl?Ck!^1s;meMay50'
    'JI(ZFE`=20(3`XeYmcHAoXmWNUbUZw)W9>1PNaT-tFTh<Q?HN#-=*l>dHLeYrQS<_&>{TlSH|Ne*lXT2yvb-(K+;BfYz@()eM|HLm3!K5N>^J}M4oGE=mbnheH%Z*QK8#>'
    'n&rO*_n4oacwIaJb$pm^#(D`T8+o@Rpe`s&z}&I~jIT(*r`wd@#~Uo<*PJVG@I<uawYbYzh876yf4cs6KQQjHtYJqc&5q7J%8pLN1n%pM+YOe^Z`2;0r@l!$;jd>;3nv7W'
    'j7hQVR>30E)DqiAw724l>+nU-FKi6;E&7FV+^O`_mljV<Q(Snpg?o(VKeWt$WSLd?4=c8ts`t;Yrg@ldGlT-d+h|3*KR$08S0g8;vF@So9A%M*pJxqmJMJ~DBD>6-7y`GS'
    '3VYp~gg3pcoAj;GP0oLw5&Q=HlI7h=G8^FNgRLP5Y^hjGI{IL@wWIMgp(E9)zc!BRwmtP+AOx|sevcuJ@GU1ADaH9Mi_qRGMPn1^@oU*qc&1&h8|sl`)&j3u{mL`9l;zu`'
    'HeV4ld{ra$Z79cASpFQ<nKPT@Ffi1T3AI(7G$A@^bu*o`BP*)jvELXOThCL6R%c9Bc&eT;8C%0sZO1O2_B}(uqw0y@r)~&#)xGB5GkdN6oqlI|+Hg|s|0&c{we5q(aX3-?'
    'e+r{Yb^R-jlWFWpkXF@4upFPV)<-_H5%5ZVzvXxO!et^}O_%Bbk0;6YHu@WawN;#Wl;6QnpJQ!tHhy6COO{pz{8EA8brm?wU%Hld(f6TNzSegw=%ku(`n{}Re;?v&JN(z6'
    'n`u#!ypy)Z)ZGFUG5#6NQ2Mx`W{Z-3u0T89q(LR8zXqBsk$ZRhe?7G0ZsP`H10g542=_ztv;&Iv-ebU`eTX+Ks#DN7x~SeB8QPqG3cEga-J<#d0glNpFRDi?&VDvoA22rh'
    'Q#SwW6}*8yVLDC^n|bc5df}fQZyfdf*Q@*y<5q)5*ZOIw)#;cqwy>V_I{z5=FPnYKvr^o|U5buqv+tE+_KltRIEy<3wP{sI4V@r}I8}ON&E(Ct6HgY`%h${X4XsMvme5?5'
    'ykqNTgH90P&b<2R&j{@}@$_B#G0}UN19xZ+e6cWKwyNCpm#ursMK5kefSn++majADgX>rGxrFy}2|v7^U!Sk$)F)+P))*G6XS#sdQgH@FO|l8k5Ih5k9t<2lqYtMITqc@o'
    'j1@^rC~7n4L#@!=e_amj{cJ0+_jAjEy}!~DRK4G{$XZqcNFV~b@GcXANQx&+UWhPXLq{^(DUnFS(gc%G=M3~?sQ-vsQrDY)O#*nAgqkggU+vuTa$8$0ru}M*vxCXjRM%@s'
    '^&dvDqd$sX@qRg5yk7=KG<n6hWY<J{i@b}nt3_8d)`_-eUjjV>M53p|hE}J;zG0lQj_^@I+NwD_VC~R^&y<m20?BqJtKK7~z3PmxwggS9lW3!o!SW<p-?IiAuC6hjFgAqg'
    '^gIg)imLQk+UO%P^z7B_Zu+{xs-6Ey#O}beQO7^U>&-27az!~@qfQ=Xk@u|C_BP{nCO!3g_GT);h#Gk|syp@|9bd-p{cnUyuWnou(YLyUz3_(x{HbD}Hyt~QE>frbcOvtf'
    'exD({>ko|NufERod%Qx={qID7TN&+79R@128Xs{K21>_Aobm_OO8-KCPfuPkw{mWdZ?!S-<G<Blx);B-9MAImLmNx&pEey|VsssUZxHoo#=Fc<0%PXf5Z|+||LSHw3S+kI'
    'nTJqT*77sb153Y$2D`7ulRKRZv8aFMYxZe;%-r&r@F$mNy?WNndM!R15$NBdH&~X#GS|<DYjlV1mAUFn`v!D}hze|m?jUp3`%i%TZ{yd-Gw!?Jcy?m`ziA=&q(-7~O^uuY'
    'QoZymrlYF@BhN-1ucA#CoAtuNy2a*bYkFgnImL5NhvKh|r#-VV_H2;r)5J>gv6B@t6(ILI^*udVaUzIReUrI0PqB7JLeHdZn7vp$5t})w3$Heg>lnK5oMPCkv0LzamY3R|'
    '8n(x~arN<0_hz0WU;QuQD(mlw4$VEaU9Z$vj7=7pa!(CgpKa^g%o`UoQcv;I|G3uaEcFyWc@1tqx(7}5seVZu#EzpbR@I&Sapyd}yY=zM<>P<0@#AkWZZRKUkL!D89REK{'
    'zoz3&Yh3hv^Yg#Oc-XY+%`5J5rWMMnWp}yF!0LWM576=2HML=F{1^0DTIV&4HQ%|4<U@Y|2xOn9U()gXjOR|&6#1TOjN`Y`vw{TmfLMFS@$Wnl5qG!J>&$<U{++k2Cl*%v'
    '&I+-fZ|<Fs<1W+j;{clfIX94pap!TTmYe@MN094qwQ#YQ>1;2PZX?;w>TKsY+lK1?8g1(8;)%fbWUemiHsb;7@%!V%iRq7bZ=7B}R~>ntb;2ib&n75Y&w$&?J-8po;=4{f'
    '_fQaz&<C&q>+ESeDekz>bUe=V9Qi2Xlj1b;GF^%d<4<(KXGDYB^KDuU1$*8FyWW9+JnAky_B5k49-tSYsZwmy>v_}8auSu~yx>JeP2}ievne1#IV4c>0@yE0!e(VC7_Ae@'
    'iTg~fOR%;SEPUE?0wO$K{xdv7h)XA2-`w^%tv2Tga|fzluOom?l?b53Q!~i_RJ?6hC+-HGBkTLi#&0c09hcfw^$Zr*L5uWVmwdFKVlgCQnIYQpgx+AG?H>pxuYAW1C!drZ'
    '+zIUD2+_^5Fg_=HzW;`cQuIdQjXIqO%Y0|lomMgRX}ZCnSN}Q5R&RHS^>W~2B$L@wZzsCqMxq5pe@-7JI^%P)tB*|$Jg7rL4@g_u)b(`MQ3AQtujp|TUH<Q;Rfhdpv68nZ'
    ')DKPC`2LC5(F^ojJYkX;%irPWCc2Z8?7Po^wQ7`LZc`3!QLpS!;*E}NzV-YuV7o6=TbdXyrKhCp?tf-?mRINhoV)IBdbhO2o|yVJ9y9pI&x}>(&5d}|GV?z3G1lp0Mh-@f'
    'tK!WH7*p1pjH&x&lXT`_e`b>P26d;w0>r(Y{?ZUga`k}mcaW!_(ocO%#K)M3KRZgq2l>I9m+jJ*KW0j(yG+{aR<aB1XBl}1xPjTC_w1m@Tkbz^=06Y8_gJ(K(|hpxr?{2*'
    'HuWGb!cH}u!f+<rhxCAKFtb#eKxtwwhq(fG?>&MjBmLZaD#ZkwVl0iJWUd#vUfFbJUwItG$@wg1^E}*lE7?+zhg{@Rb>SlSRUA<RJs9Yd0Np+H2I`INit<W*PBtwsC|Z0>'
    ')>F8}`g_seE8(=e8+A15JJf(;2~X|+NEBE2BQ@TG@ji*46&<JXLlV`X<KJZGMCD~I>o!&wQ;PQ9X-H8|dbc4<79*+}Ks6Al3Rl=cO@525!Os661Ya~cjB>Hxi$VVu7PX2h'
    'U#A`F<I?+@s%l4@wdBQIzBG=~q}s=&iccas-Q9_Nu_KPo_;3*I+%QP7=|->8;^{BBxS<#0<!uvtF|kLz6lyNsM7*mrhK|^zD4C;qj282g$V;zQC*=l_8(yqY^b-1$)*KV}'
    'PM69M>*h@Z{h4wD<wkG-!67vU)#qx$)#S=F_bxTC)I6W1)IDshFsp0NqCM*v7TwI`vB}Oft`Hm%SAgpachFyizbH67HE$W-ij}2H9$Ba?_$n$hq+w=TeE20y*xpdvWU8Fi'
    '<c_WNEDt2sRClX-59+!B8a5V`T^`nu8<7I0UU0RfoW`&!mJyA6b*OMRtlh$(UvY-u1^0}gZzOjviK?<U*+8;=P|c}d;RojBFzpWMNo8jq&TKG>U^MPV+?zLJ#9gSPr15~a'
    'Wc!gF98F?4eUd`As(DcJBxTDdvUWq+?VYf9`wt19x`w{Ot@va5CKt>)FJ5Wc_mJL0D&=o?qv0-zcGF-c&`^7zM#=?LxRsev;U<cx*D)CzNr@NlRw;E25*R+G#&*!@N<yz+'
    'PUqaD_g5YHA1u_In(epdn7weNWXJbRAVVLcugdm?6Y8hNtGKx*^O!82B*MNsfzE{P7HR_O(#1Vk+;byU>5uOra*feX#a(Zj*)I<g;ptAz*tv(ji!d-B8%AVU4fCKYPO6{K'
    'Joc)t5p<2n;Og@>;cb?CFdLLWj%2ceXx3h2n?l-QvQ$Q)DDF!S(FnIlHN<*Zp+JpZbaeIx(H&-m=_J)zMQ6KAbBs0H(Wox!PEhy6Q;6!#9q0P0=xaMeyzbhAXoM4Wnynz1'
    'NqUg<X#C7{7|Ez8O}p=uttsc(+ABLzv-_o4TU)NNau{yo_WvdJ!5(#oxq~M2)Xkzh<p{yTS|wB@EUSF;0n7)A8AJp21e`I6Odl)EA-6EI2XlMQKZBNbupmTOg-M_2Ph~sF'
    '8F~<UJ$CnY)XK#oip6vu@pL$jV3Gym{5b-w)6pJAz&YW^h*!sGyMk~9Wg01L4vwg6O*b2BOq%oFX%eP(;Z3F|HECANr(M?=vU{_*TFP#yCQ-G0<N^5<v^8ahRT|YQa$7d%'
    'RsJV2sRq=KWrTc)+u(bgWY9hj=a%3!g0snPRJIHjF__;fo(LTi=$sP3`4QI~Tyv2bgk}<5*mJGm4=7_&P)0kD&W48(9t`ed=C9z{rG}su!zDxuy-NM@PlSy$hcGZxxQ*x?'
    'oWi|b4MM%0dvQp;e1V5&B+D`nRtNdOS_$i(2~&oa?$Rqf`~J$1{bj@JH(bB)Rz0!M{X07D6vhCvv8xQY!?G}|J4D#(rgzhC^d7;V#g7cK_P|`VCSXmNT`+sx7C0?l#cGz{'
    'OwJiN*se#+<dcp3B3{JYzA}7e*EF5~QJJY_Rm0qbwM$M7a~mriMg&HyRmeA@UYz1)aSp;h7`~uo=sl{prW^kh*lLzean2FpW9>~;o1Q&1_JH1%PNwt>F(i$kAtwroSq=|O'
    '1ycwJLEB^b(QFjia9ym*v=7OEGbN*ntjf@*92@mZX!I1S$hC(us7?fi5Yik!Wz7kmq(krCmAB?$&AW@>@!gGdcjquVN4M^jPae`cJ};@OaGQx6ibq($o3o=}?_ugpW1oFm'
    '5a9DQ<m<94W7NT{${(^L<Q$X!uVaM8Wv12ttwA<y*9^-@$`ODqpogVie4h<qcc|EgVw)6lp)rC&b1a9k+%5+x6DA$y63QjniL<X!LVIb+C%2dVMwpqMZctf|(~rwI9mku='
    '+gn39t-7bwFO74dY9&D-4w*>y+?)kd*Fcc`5*!hZAsiE*pol3&Gmk(vY7w9<d+TJcTPv`aty$FHMZGT(o?Y0HIf&R?XaRu**A&^RJaEfql+8{nxfbBDBuq$|Sa-NVtjtMz'
    'iK6LmKz4|C_o+v4w}}<Tk#UTT%3RffqJWr8)-hS%E>fuCLphLd6DedL7f3IWKZk#5AaOO#%wTRtfOKa?1eHHSl>T!<EL#nt8m`K$P_=|qBv3`D>R{2{B^-7~zKVQxR86VE'
    'ojmB9jvjsxY9iE3l~5fR$Y3ZpC4I5Yk2Y_rNVEN@^s#{M7dtYYjEXa=yBqFqad1kyxTV8-zuATx8EeRjklAHzvAfNhyH~idC=jd7ZMQ^ih&u8%oD?cb+0;~zdYnmp)-rG@'
    'w^t7vrjACa4Q;!2RI#IavC>G#Oib3Twt$Gxwp;K6&&qB^e#>+Xla&KXS!VDt?JdEbC^$nEg)7zMc4W)$et3JO{Ij_V+jk?XUENLJHh2JW!xhbLtB7isC1pZF8t#tPx86ZV'
    'TdviIY|E4NYkQGbX5ChMQOXpNUQ|*)G(N(n-kH;#nCw0vOjUM=>=NsuU~8w5yYzq`{U8Krm8sUBh$A83g{P>lgXlV_?%>8+@GpwK6&P1Lp)N0;Imfwj_gPSFov3!JLs0YK'
    'tq5)@_hRSSe?dG7zC;4pSp70#9Q73HiD(a^JtBZl%Pg{-8);&svCBoiX^grnMO4ac&IHFrADT~9kSUKDG;{~Enu{7;Xf$^)x1W~%0rLoF-Ls<ob1xHD{Yat#U&d91tKHHL'
    'Tf1y1c;Tq(QLn=l6wXqzOdqA!YmR(B*iPuZmtZehBd|uS4wxNQ9={f=%td(Fu$e&B(*oaiB4GE#;fec(squD#!{hM4;d8i{hd!cp^#7oL0$ojSH<+<D)#Dh$j4Jui<_YBx'
    'DYzzNo^XZN`cKYxBi}h1#%T0(MddHF$n!;#&4ksxf*fh9uIvdq`eAO2ioo{_7NRIb7ZqLhT@#Dg1$CbxX?r7Sgwj=+94HhJi}>2%lY!>wlG?xW)C|QI(D(my_ay*!R8`vd'
    'oT|5P_4a+=m)`d!o$jR5>2$VE(&-QaB!Lh>S;HoXiintj45A{SA|fIpA|f(?h{(7gD*7{yzoQQ0@FOClj)VS;I*#M~=iGX)^E%yx;2+Wsp{RbZUe&F8&%O67_nz||i_FgG'
    'X+uv3$31L}Z^7iIzB2Zd*Yna?I)&+!X@VJfd{vp)N|LOV^`hL1)n1ufH#3cy4b)G=?bCKJuEKXhJo`CdSUysA-h4d2Jy*j_Mccru+B2M`0}W~6K7j)(5R)H)HK$>9s4s~<'
    '>E*o4LHbTMAv&q862#9LL1#?(P*_byR8;Al=ca*d3fllDu{%<esdK#;@UxUiI@pqSMCrs48$r#1nj^)vXfI(R6l=v;EzpmFUi&caR+oja#}_SNxWL-LF#Q_JN!74dX0q<X'
    ')&X%UXOOS*(yDEhIB$Zngh`E`h*n6AZ)24&8pUXwb%i{qjP(~BShA6f6bH~GNBAb{!lwXNYeckiKchw+mzu`Z^k5AKD>FtYJO;3t46v^NPCH6nSn3j6QEcUo*fP+9LoM4B'
    ';T*+YbEbfS2=$_;WNzifT4I;`Hin3=V24S<6iMsGQsuq4A`J^q9)0<oZCd=ma5Lz=+E-r9PL|mWrZdV4y;rMqy;^O@aw{)}O~s}$Hr+YOdkpq*c*-ER{s#mGhQwMFJJVal'
    '4`C-+ia8!w#KAo!YdcyyIeTTvkU&Gq65_poOqYXQ80;X1=ICLD))NS0AX<}4i4`o=XjEkGmCa9o26$W$Z|RWtl*FvCYn<)1g2tM?7oF2uFKWG>9Qq2O2u^Oe5*S9dw+nmQ'
    '#3?AYXSZT{+Zc<cQ#c)V-iLW#xWoz!4Ftc@i>lj7qaj+bVa_qdI(*KA8Jp8jB0?0Yn-J`zSefLK5~)_O3~?)V5nBrQE9kG0OnO}T9x?0DcnYH_IateCQuoQS^q0xxvq+PV'
    'p(qpSelEXOpdsh0ps!+=)M>4d(l6JA-U;lm+tG;~oorH$%kZ57saNg&A?y!La2h2^^NZPT?%<TRuJxo@(jXjzFYt;jE6*S`=)Oc8W6@y|5oiAaA^c8Y2hBYPR9-3LVBpDd'
    'c<Vk+So?X>DdD0Y%9XDZ?<0l$06d|9ZHVu;4~xuS1FZfpWJvJIKjENwQGJ@Y$Q#%9;rhO7=*^$N`tr=>$b=s*<8W21LGf<*Bt&t-Rw!bjEC$3!NtD1Hz&^gU4AxS-ywsWu'
    'VLC+b{WuA{Gd`ihL$dQa3)r6H{PDfT7#3q|1pEzq_T$wmul4iF<#DsbGf9XvL4tOWy=&+oJ3Fc4f^Ovzoo~V(wJ0uB+=_!$A`=6U3Sy&(W^)S7ybgcqZ`DHpNKHXT5R(9;'
    'rNFQd;Z=2*(V#7fmLzGO)VIYZn9)&&8P$B+9L%U%K%)*b8f2K!4k1qd)xkC3%F#zoli51!zCP>zvSHFb2-hEUF^Y)?;1-0Q4<Fp*`h&iN_W}CTK{EJS`Bm(EK&>}WJFZ*&'
    'fb<{O@sBJ;;UxOFme*f7xuJaot-WM6cw!RFp_5IZ5UKquk#pCh!qEl><P(2NN+b-Ir32`A1FKC!ode3!W|s&G=PG>K*bL?R`r6C=9xox!wJ!B)H#xhmRp&PTx{t|@=I`Np'
    'Wo~X2{yb-gM;N|#VcN1k%fsO+{MEv;R?w8#ufi$sQs?%<FQTdOGX>G2hEWX~%jk^QS$nca$Q*f2fy<#zSyC#Ge@Y?hm<wpm858J8I>KlR+q`J;T3qlR{Gq}^VaJciL^tv-'
    'Mb0!r(nblQ5+r&0l=3Vt@NwKAzR8J4AE5y?!im%iZXbF*WlqFXZNqYhV<QZGT2h^N*sZPB@x?dSbAttTAL`_cf!g_4T2TpMDMF^kii3Tfq}ki(=6Nr4d#e1xavN6L=!FBH'
    'LGg2V&ag1lZDa|__dGs{Jid5K>A0!CP_n)C`GebDh5vuQi-+-#I5&+4kG;diZ{UH0yP>V(E``ML1!6@Pj(4$Px+dL)>8|B*nJAFBuYj)i%uRR^`#%Ve0Xx>UlfqKs#DRmw'
    '6c$q?g+4<p_+k7l9FoIvuQ+KTDmpdHgu=wA=r+enw5<$Y%oTs@6$Uob?e&w!esLN)B`HkcB2ow!TlJ<_fs)>)H$PZJSJ;+kZk$I$k+Z<R3aE5(FI<6(x#1jL@;$}6Ohey0'
    '{&hgM-Yao#?zF#lvD!B?S8B+q*4H91yX|q9n=~8#C&e?~(+n=S;x8<Canlp(9LRL&6=L+h1<yA8o;=5Oz6KF_SHWGzIiT1<@dw_y|AeCN@88Iy^<)7j{~K}WxG_m5HHlh^'
    '!SzyF0&XMCPP{`R!5!V`x>0ejdb0|j<p`8BNRZ0)edzpWB<YO2X@qV>7kUB1Kr-4MvWL(fum_0EJcDA@(TAoRU6Qz;>w)_AkR-$-$2QjIf~TPFrzlgy$SN!iF|NkDlm$Ze'
    '7*pd1ysf<ed}Me@=y5}{l`?pYN5%KB&cU?VlwcQ}8(E=yCz3`-^YsaQ3E`7u9q~){li>%yA{Cl-#!unjAv^^CisHiW9c0icGP!;X@J0A1x#Rf~nNsi$xQaapVAtPq0`l+5'
    'c&vY+8qp}ckwvNSJ#Uz+!x6f-y&bPV=tO#~yxU&FhfQ-8J<<TH2k<4sVI$*8M;PAq96YbSLZZJ{>u>r;yw@<t@wGXQ??8vkkv_=r>kQVlfa7a*j^D*dc0s>O`sK|mfy3#3'
    'vfgz`5!U=pk`!JJsOAi=E|L^ghDxP|q!Oh@Lmb?YgZX;3x}=yBT@00aglWzH1t#lm=ylG1x;R!@oL;~Oj0=3vdylNz{|+NeF(-GuQ}6oloNTQ&z-8w`(4}k*x%3cpttkZE'
    'UGI9oBPli?qjvuZ?>>kF;G9zo>fPPatf@pqWRdQ!r)Qq0shGuM>K(}Q_Cb{=pIKaG*1!LkiNAYDW<08bcQ=#OIZ5`ir+`{6mf=Y3c+#ClchZp5XrBIFMN6A2i|%|l%`Sn%'
    '<Mt8mBj3ry26N&$Y%a#i;zTRdi%Gka=uR8r;u7N3yP1W~d(()(WaCXK@k^vPnOb<SC>zb{ZzAQ9-sIUu{VhHRtM!Vw^3g^`<j=lc63O&e_>uybJg72jI{6_|(#S;DHUr0U'
    'haO?`5W2nqa6dS~wW%g<#fu>N1?d*hO20nHH&4TTH1un?1Nd&QU)oHU91x>BNbFSU{s-jqB=4Qj@-YDS$M}*RTpJ_eapX;yyqDTc%_4<6FEB6Sq^f(|DfFgzd#=PQ!YSz!'
    'T@Y9hDL1Cvo+SF>q8JiS8_x#sSxl$E+2SXpZ~M<;x*q%@e=&=vnHjDpnbRR4btR4A7g%=t&*$%<3)oY_+6nvQ=XSx@_pvjcnX^Br^nu-o=#EKovqGk7pP<U7z0o3u^WHId'
    'f!>r{2LHf&IY9}T2`>HOa`x!}(s6NXriz)CVNQOSiI7<qXy?o?%iafM;xH2&$ANKi8LvmBMkT;vNR6QyL6!XuQX_n+bOlU};N-~Zh?_Z}p*!y+JIjr>)_4fxp(+`e2jE4O'
    'sOV3!!(1G^X3U)2I*jcj-E1mEOc=4WdNE@2n9yUg0tQTWhAi%`fzJtcHyO`uN$kqn*t=zQ3|GdoGRw7BXx|`%Q>Z5NEt3%u2{xV+HB8jlVXxmZgO<%~H(PxHv^yg{4Ef~A'
    'W94G2Nt+uTZuV|9IZs9VsiZ}TD*H&Lqj8!#?3tNNx-jlY^J>qUe(0)#%L5l&4QMo?SSN16ZyK;9IBj>B{eG4Omtk;aTOW4xjin)YKGKYdqlnubXt!y+pYID{Am-_X9C3#A'
    'Nt%m(zXko4C~xzU(G`vHHnEI;G)qcbYv?w)4e|uW90trDBWh;N%p4T88RlY{5g|yZ1%)e!j-X??T>Br)lm;<Tadx8CEe6Tvw0O{_dBsKIO1#{F)nbr_N!cd%6qlpu3-w^4'
    'lq+DSR4d@-4bv5zuJp5mZ!M0MB>P47u?y+e?0PJ&U0%lJWfGHHL|cXZ87EM524d8*0`p;w%xH&n8(3*Tg<UK~KH<kiu$>q8D+P?jJiKLT?dB~@ver9oC5+Cj;WhM*Aa(@1'
    'ir7``>ch64@-lP=yVqhM?)0P6Z+2j2hzUKGEn>RbBOQcdSPlhSG1$s`!^f}Khv`9ED>`ayzMj-OgWWU7^$Yulsly81R`j+Od!amvEjze5Wi5?bI_AfiH^x<WdeEtf%zYq2'
    '8mcPNe=2pgCzObx(QGC`V5F1NZl{ycDhKIujCp(>4EXFZw8zXTG^UKLsJ1fEH+V<TKU^+gvCzVzz;7c}#NkDUbPS4?%9uz}!$`=npAgBCc($huZW^MR7C?`WT^ke87`Am<'
    '0%-BDOJK;C!9Xq+fk=qxnDbyx%dme!!HYS6EQ_(Uy$YTPwvN_P*qZ3%ItFZ535rd?W3e1!&##&W)-ZJWaZ7Po8&bh0nsgouY8>PMG!4%44579x#gZwO0L=~WfeT^PWxU@p'
    'N;AurKugL?#)7lTs##RQsNzs~DOD-*)=b%vMMu^VM3*Zb#bh)c#dI|4#h!i|>0aSBq1zIU6Wh8{!O=`VBhOFLl$Hy{A_p8qG}Xb9KN-Yy(4R#=NpIjW<%cLyPRXtyF=OFu'
    'Ss5f{ZWOa4ydSk6CQrht6AnNP%Mb>Pf=$5N<Z{Oy#47#g;Kli68*$ktaXyOOy?xl<cQP-PjpT4RlUae8QTCqLoE*gD;OY_t&V~2t0NJOqS4b2w&gN8ayimnL)z^c*9`+PE'
    'tz{#&ZQ4@BE!ERRx3~qq39$Yf($biI0!WJTQeMnX-I|MqFcGR~aK__OOTGjC2C+4h>cm8+ZxmAJvO$tO3tfG|GP<JPFuKFhD2BtuG+YJ$3T*rQEj*8ybohz5ZgxY7x~o3%'
    '82%nGkxncJ;*HCvRuc_<IGG!rVonoZ9#6xI9EU}B{v4iCFin?0<Zx=VFv)(ih1FBbL1b|`6#?R36_UnOrh!;YJQE+~GDg=-W<hvyb$0n0en(<7k%52XGHX6@15RUxu5b}+'
    'mgiTo4_JO;%_zTOlu7{cq5?IMI)Z9mu870FGj${l_-{OXbr$(IA)Z#gr;t`}8bZ^MYY1Hf!4_Qe9(Wh9Z+^KOtDWq)GLzbXsp;+#c2-6ORzxa@nXp#oU__Atq=CC9*^TM$'
    '<ve=jj%m;ho+<24^z(ju_bTjMCEgC=w6~$DMpHYQkisRMM!(<9Dv?ck*Hlpq1kxBtmw0k#h%XmHD=;)}UZ+=ABh}$W6~x~gc^6aMZh~h>I}{%?@lvWF%a=oBZUhi(;amJe'
    'KRn7_XMe*d(G9opH9cJBc6_@+R`XveW^untR{2~OV}6ZC+^gPYgx|qujnE@kXypF57^cxE;L;x=d>_7QfN}AV;ZBmoecmd1tJyGSgTxn36=Meglgr9^tma$TnWfsx5e_uN'
    '2H9t&mWyC6RAc3%l*LLmwF)P$rU`(PqSA$x9<f#Y1QCPm4HHilnM~0v={D>M)fY))BwORqtyBtQiP#G92)va{ufDfoWO*V<jJ3es6UkvL$1=4yn!|8`luZ7Y5s$*<)YSh5'
    'R<y+B$PP)v7#r?QVK?yrTp_xX*qcraVQd)@r1{2O9sStWzfn5#lZfgQJE=I&Pk`7O*$bri7(q;7%$8sWFL43D3o44)S}WGreyoXr1;iQ*I%T&9<LHlzJ`n#xH*GDqV6|nF'
    'Ud0vS7UhqKX_2*J)|z+XSfDJm9t%cI*)a7F4pycle>Pykkg;L6H(|n<Da5t!Z|9f9{d9NSR3`O+>>n!1-c(eYi;7#4K_KznUt8B)RL&MMVMwZC1`qq947Td!#Z4Hsl&OX#'
    '@eC>Cu=d@+n&7(Y04^r_Ou@}GEOtEr@Sh;R-b&MA-FpEh1+0A!z}0+p4Sbq&PW%nPwLEFogv9OYoho0K<8Dg)M)@qf?AL&Juli*<u79l%4;6diH}WqpCVUFS-O9)15SE;2'
    'l5c(l>CUgw9qWL-7U?!Ri4FAF*MQ?`=MVTJ{HKW*)aR(qKT+W)Je8hPMed6#e2_oiq{0VOy%UXM^ZiD6!YJTl%GZtZQm?oUX+)Tl_9)upu_Q*)oh>-ITuY)SEu(9bNiwFY'
    '>@C-^3vr{bh`w?uh$a6D1E_AehU%(%NYAZAuoeoiBE``}My&4K!afqo6p{@_S{26*1u~r_Y%L`+7)#0IA7)NBeyi%?l0L4N)M}1cF=qCV)@j#BMkSmDbml|>AcWDOmN-_U'
    'RknYU9$Z=CaGruEg<2x!!H6%#I&EhdEt<iJ2D@TKgHL$KI-*;AiG+r!x^?8mgxeEGPn?@rPIq9%XJ*F`pENy+n9Fn2O`grnWV~*2#YNPPQG3vb!2t18b(y`0_Ixakk$B36'
    'DaW9tB<@8UT5A3p2HUq?0M!x9cREsNOYv?>ZzhA8OgFQET$Ei<htM;eOJF7@`34!_F^3jLEy}xZRc{*xTY6Su%Rs!0@v4mIvQ;^7^KRGx;<Iu^R@@43N(+c-*i!@X2l`TN'
    'd?7=VOf>OscCDBOagYA>10a9gC~y3a<}dXEZvpWMpn~{E`5=7;bHr?on6-%6Bac|b9EzCri*(rKMg6N;9-hM<`crdXeGzj?7C3hV<i$|qEgt!Su0)z{IOI<HkdSBninURn'
    'xi{)Bnmb$N2VYZ#&9Ys-ro-NJr(OrWG)?|wZn~klb>_y!P~!&uS!>h%%@jC<jFHCSn@<z{NHrQecbJ=w&|-&Y!Ie2GE$o`uf-BAC`xZMqFLTAy^!CG_^(uK5JBJ!{SoG{{'
    'I?PR7X>AnlYjmHvaXx&3p~h%TG`g?({Bo6?dyDhs%S<#i(<g^e^EuQ+>P1WN9QLPXS_PVl67ujZm@K}=42m?qHusvdX=-?yu50rrk=9fJy?kHF97&lIDgL0(5##*Y`Wjtx'
    'Nc|&n;6)mY#n-6nT!roPNv(g@N!olqq*JuTI?E&bSErBG#MA8Zx;_)@)ee|F89SXrfqLswDRXG<oKQUpD>XKivFm4F!c0d>-VjSz>9c;OJL#a$b7#63NvQN{Iw$BWeaP79'
    '2qaW}?(0>JNP6nUa(n3pd8d`$m9dAK4(=&g0+mmN(7_a-rxI3=d_-@f{uAA!SBwt*ihfW_^^5f*z(<T)Co4%uOqQ=7T#bM^AP@acy<J2rZX-Q4zcl?Rk0ca-mITx!t>{Wb'
    'r&y{^tA&SN$aT=sp^VKaW3$TGHW=Hkj9mm{7sJ>kFqVRe8cejp#F(;fMp-wjtlI|bwkzu{f$5qu-KtEFDVt|u^ETMLU74xDObg7k!pxvDGo;LnDKop3nNyURQ<a%>l$m`n'
    'bG|Zjp)zwZ%v_?()?l^;W?Nx)5N3y9c1)Swt<0XP%$}pn?t|G2mDx*R+Zb%G!S)u|-U{0XVfzqlA5*sPR<@t2Y(E3GpQCI)SJ{4^vi(A3`$fv$GjQ*jcu@^5YK2Q`a7inq'
    '#=smf(_s&oo$?4tiW=obI*8I*<FkG^4}0kMXiZ0?(M$T_kr(yPdTBm+CD3%kA$NLYA)dw+bJJU#jY71h^IQeyDr}bRYOa;F=}x^4b4{?$Z}=gt)6c#}30k8e)~4n+*UjAY'
    'YoKvx^J$_Vkw#<Zj%Kp^7CRP}Ge@O`T@!kl&RW=IbBFU~uFO&F70-H=oQs|3>c8mO-gKDfccrgU4fFi-;S2ONMq{MWea+{WtK?ky_QRIxYr5aL7@^EBUqk0%e`=<cr>Q6*'
    '4{gC@(Hb)-(D>S18GF;za5i0cE>`*GPShgCK*Sh{80mvPM~w4pyJ#2aV?NY4&s9%rs<3rFsrAp1rWp}gFp9L7=`8)hg>1^&bY0b};W29oE1i8FS-5PPZ|)pYogosu#z?}d'
    'pLKB^kvD`wQg4!Hx|0t2Ja=ZvPmc%q9HOr*i%8;GJs~yF)F}Z;PrX>KHr*rdG}E2({<(wOB0o_1RES3w&JTuU?<A~x8}*;)9=&3$T*xc>!R?JS9UeYHT&7w-Wcm8RFZGx`'
    'O^4ntq7}E1B=G#w^rxIUxpcZwB_*xsN}x_LqfV=ZhhE6JV>2Lyt5O%PELoL_nljO<OpL+0S&(A2Nv5(ug_)W%)2hr2!psoNjKOS8nQc{AQl10bYRa}2*w(6S8-#5`Bq^0`'
    'yJ6d@u#JA&2iq=$ZI_VjRJOM&2L&gKOxS)N?5n}PR?sEo#WlG2puAL!9;4Y~w0ewodH6g=&12Lr>W97Y)hG}9VUM{-^uy^f24sPAhf^M&##`)-i~1E$(`Wro{e!RZ)!C?t'
    'x#^Aii{{Se#+`E&HqI}>*?7v_c*HZm3C5-ynp<aVT-2I=(wbUro=<^8$mnSt&iORak3dtao9nM1T7y2#hrL0oL&)n~tZRG=t~8hLT<oyF%oV-WM{?HYKh=Dm>+3_#`Xkn+'
    '!#KYywMHSv`Dd-^aqVRa4>U%&dH(t3D(P(eYF(`Sxxwjq`4Y4yQhOHEZSGgkVuc?<D`!(tLLSbhS>v2PYdrIx($ChWp=EEnZeOhO^ExqL^aPB70DsWOxjMhLI-xuZ>hEdL'
    '$G2d3I~Ndt?z3<HgPy~7P;)B+i?J!QysppddbKs9omjkP)HGSRY??NA_NjIs2{vOOR6jcd^?T^>`S`1TraS4N&vR!cluso(d-#gV9nEsitoc+=W41C`Bt4xCdeSR2d8e7)'
    '6=GR9cW_%|2~<86LWf;em}+R3kJP!4{E6<-D@KQYML(#e&Op<l@!{h#)%qdJ*AK3SR=-C->h03F)l8H5rRh)Eb#m!+qe|-JqMFaA)xtwBWSZpVLFveL=bV6q=~gKhTXfN='
    '8=5e)8)i;{nNy)*Xo55}m6=PVm8qMU=Pa-$>B_k*5w~Ah7lc9+Uu7)wbAF+)Q_l1+6_I&Rh48xo-VFjG`#}>gGIrha{|1gt%3Y3Pt$<~7-$unF@F+m>iva5dlpd9T#1uQ7'
    '=kAoarDBrf!)jj!jyWy=Ex-q<;0k@+pnu&gc&B2wfb=JT9bLs5xP*S0D^R=(rsOjjD(^-R)8c0Jmw@7oReiW>;IBaj$o8>cDsB@4t=QLUn1(CC$C<|c81mNy6uu0&*3(wN'
    'WXP34m-KTQN!2jXIugN=&;}V1+YjIv!)ei-$Iha06}%my=$Kwk_4+K}8-nc;Y;2|YHXdNtV9kY^tJMLi+X34+Xe1sMMe#U%64@OifI(l274n}092B__W<sK}M_h-G8*rT{'
    '6|t0OFo2??4Gn2q9BomDAD8VoP2g&guVB8y;h{Bq4J+S-+dzou*9;txaH}f)qs2SamFN`?6S_<m7rMN*ELyULEE@9cNU&ON0)!&y)T|M-M~pdi_A=tZM4J##C|?1b5~Vzr'
    'iX4GnbaZePqG(}!D_MnAob-gMu#T%x;VRrtRiK-_!X;nnpjR?HSXRk1rb+#kIT4EKue9<jweI>W_llbg-$nFy<@+!@P%fj#6=J81m~`MUgZorWTe5=sZuua(9WDzxOb!Ev'
    'EsXVQs7ippcI;{AJ?idI4MUao47R2wBWMa45~y%)QZYN&js4ww1a)66jkPp~zO?w$7|fQV=yzq^n00q~F)-xGqAwdsV<r=8rS6aPi+=@<RW4eSm~)1#7_!^V7}A^`wEMW^'
    'kjsf~XOsbif>8`dMVr|6Ifbg8uw%*|&@f&Jw_~u?+mFklL3(3Slu?u!<Rw}WW<65?Po6i*>EaakE6*G79rzz0{+Wi#*J1KTkX!L<ZwB!s)#L#fzX5RcCb%5V*2MO|2fPYt'
    '(!D@8&w7tX@A2tLVEl&79|7@sy8jEX@&kY?KLl?%D<N)BE>~d35UhSHta%HZI1DGf0p6T|%pQ1C7g+X7A43z(?F+gga|*mU9umLDn-Rpf0L~Nqe)u}?WS$F8fc|x#kUz?='
    '=Xk_DkV4y#zlz?Ld=YjCEEFOYj8x1ypotQ@3E(=QMn8m)BZtzw0|kUGHH)tT{Sv)V=P7iTS^O5CH^4{nKMXwA@4!D8hQ-hENdulNI)|`xfW27yyeDGzQ?O<WuHAYb4}*?D'
    'Y#SDDVrZigw2t~l&@&Qg$I`@L4hIX<LY((A6^BKp7o7o)w$Ip0Xs(#)R8mu@rr7Cd(3?OnyV+Gm*pK0$w+k&{QyDE~Qx#1uG@_LvBNg{(Ve~{ZA|S3%FJS+~e^dknE`WQe'
    '0mnb7z!%|-)H3)g?1TMu>HKf0gW@-eyz>`yr{`p@gNJbrJm?FBd>9DiVwi~xSFjL~u6j-<Mj~2_AzD%>a$XI+z9QEv8pN>I(FX5?7{-ntt>9>F4~N6Id$HXc%40<CD7H~2'
    'I2f4DA1)@bm|RxIv6f;Q^J#x_L>$0d6q@F_1QueVmy7qIH&B$J=0S`G9aSnmgpuP{u>1F3>Hgh<gDs4-w6U!PJK8px7<*~ll9OAQ%TWxayD-@?5XGVBT6THp^5FR;+hsI+'
    'JZNN28}at@o@at;9pi1<)@TUB0b<NOGzj(;Xy9K55Pmmj$)G_%pTESYmwVxP{H6jA)3xnimnj##r-^sKlM33r63@-;hrfrvM))$_(R~$iylV)JWSF*-V7ds?%f^y8mfp$('
    'WT=KiHODMmOHDJkam19ny&iR#DX@E2cQA&*M2kedXo0_?689cZ;7&z)pfX5D_2Ym(Ps)iYC$Y56qI&>4``9ObQ+8;DxEd|Q9orJvkqGx=aFF+muY$_iSUGcQ7^j9$U{I&-'
    'GIp1(8>y9EG~~P<bbHbQ`$TmB%LDH7F_J5Vu)@*C{i5K<QZP`)K$*LAZI<y+m*sI;cD)dro?#%OP#h!4R_3k|4@NxB3_3FmkJcWHU@$@*niWwuMqREXy5gc(62AoYix;S!'
    'kXeVBb?p-v%1IRM7;lxQa+t`ZGVt#xNAs1cbRF{s{fx0F@iX0ibo*Ui^he!M^oCtw>{uIJjnUPvjZ@-Tb_+dO4AM}kGE&tl4ts7{%`hR@>rNCgQDh&M)7A{(nq_aNTAan;'
    't3%SiXsWdx+dCQ1jRbQbSi)e5N9J+kojBfkkr45ZBesi30%HmGcdYmW==YWDC_%(`J5W>uB+uzFQ9T6*L^6xXEHnDHSdf@)J42gga+u07JZ5{C24AF&(~~HVBPR1C0`l%I'
    'Mz<-3uo&>SGAzv?RVy=!xslNfj^x&{gGpx`JL8cqjP$S@WuIj^T9)~T&^r`w!Duy|#B8$c!m6uH;11DO!Je99npgl0xFRDdd2@^rQ5wWjzwcb(yN>}u83Qwx=P2=X5tCI8'
    'z%GZv7z$T-2R{+O&XSnb#I1NGDPGsq6|V!NH~kJFTK^t90Fi}vbpJ%r*|EPR+suxQIy*if*|AeRrrrx6&V#qBU!}jd0bC(HP0oXlC?6&L?lJXxmAE_o%&ean-up-*oTYy~'
    'o1eY{>C0E>iG6UZLXUrhPxR#q^>1N?c!~M;r0Dizw?9_Im~><E%Mf&n8*Ma!(d(5!hFvtG95xd=ECxC`NRcqP6hFL!hJ>+1tkCLnYNSF0JQ(s6LYNDXcnxTL&1uva-qVL7'
    '#a<J>E}l_YcA+Fj`3}<c61yhaaiaZfA=<v8LXbq<dvx{nGVzG%4<tKxB-dbat;BI!&Vwo#;6PAPQLK!$Y1RQ3!(DA@>_~S>M5j(Hck{sAoRWBI73?ofvZq@{=CSatWBqmD'
    'zW}{k*!3f5x9G0WC6UWvE)y8Uz##h%AD17;{EF2DT%Fq~@M5upp{TodW7jF-5)`{jYp}FtGLMt_T>`HMaXoB+#1L+2+vvrOeqw9qi|y^Wy}jdj>^NRr#E|AA`*3vM*`s*w'
    '$kkNmOT}?5czm^W3$||(Zxmlas$F|LhVfJjw=<i>eA3&8{sEpU10nXyX_ww*0ZjNpCG^CsDYU1I2{a~zFD0JgL`J(mrxS2LtNtwW-t;Adyb!$~M9-}X8eBHUZSdydw66h)'
    'K><nPSB4x31MmrBr?}hj1J==HSn-GH=YK{$Q4-vajI%IW#1&<hHrK#MAx(0oP{u-042jPvq;<SkLLiaeTnI3aC^7h@Z;V6bggEi13M-`e22o;|2A;#MX@*EzD<P6<;!*YI'
    'q_+%U*N!c1xTWPB#+X@|!&SNL3e1kPlipjq_h9eIjQZXCCV~6JR0mFVM0S!u$fBdWn8I>ufU&~I#;{!WFGK$_4td{NYr{&*wDh4%VRx!9nh`HDHqqH)T^cu}ODnM;v57A1'
    '*p6*GPVB-HyU3*aXuaVg^=*~ZDbi3!h}p1DZfcZ0dv|rUV^=3>_uE8BJg@F!6znfH!pZJZB`Ws&6^Zf%zeoA?cl0Owd7|?V7-XR9?Wp$^KkzF>-tj}aqx?gF@5l!_#cxP*'
    'y&uGuY23O&Tt^*qS@+4<y=zxD?&^IjWAkk2!gXDd9dHd4(a~RK5-el)(4jmI<&!Hhxr)IGwzYR*d&ewu+HN~`I&%RC?1N9z%YCPFY(8{-2yuPSdOxoB@1*8D!!bpS!7*1q'
    '8sX4$Bf>*;bN@{ol32&R_-pzwcn_MzJ*+TG2=m56De)p$s1y6zv9H~GI$TAHk-aYxC8l3u=RThuJ$8El?E!PEL<MKaEs}2RqqqAP3i{6<>cXL(H;Rb(J`=3t?T1uo>`MsK'
    '9Pjo=kc!B^<L3}wfNK;Qn*u%ykD*;Wp!dvQt4+_H_ieS81nwgWZ2JPI8LW?Ro(;9XQcz7}non6`Y-YwmHEUEVDUXjs9i*KfnR!@2bBeT7D?^>dSGx1)&RZA{#bASP!;La3'
    'we5onnkJQYR63Oq8kQM~q^BzG1ik%Hdixif-p;f25%|1{=5CH>i5UYh`>-NG(IlZi3k+xW03(bra#d1sck9skCyR+JPG$?sv9O#w`^{aaV$Z23_TbK*izQA|j#yZhnHh7%'
    'i+cBB_udnD4qYmQ=|UPSeR(Vf!(|Lt9bM??Vll9z)`G1(XEuxe0v19fonjSdHyfn=#2TyZSZ&`TGJ@gpi7Slv;dr0eO{!432h)9wiV@!`7_|*Leg|`%CN}?XWXXmbL?MQy'
    '1g9zKOvW%784@f_RxIA2E=vbS-w9i{;+AdiAnnZB77CKYmMDlhBLsJ2+Sb9TCCJ|FYPIdfA#*i?)kv~{%chw19?dqFX!0JQv3L!#x>g@J$n2p%h=Zi0VyuNZ_7+CB7}(*U'
    'hJOs<V?62(5XalckX8-tzBL)aWN1J_z(MhU!GyS*<~ym`tJ-l@tK(#%RfJ|tE{wVG1bgq+B3KDAP^8bGp-FSu(P3xA347IwJ0h~t!9ra@8_v}*$A}XvA~OQtBqpmkS=Ba?'
    '4w6PoEg!=yQ5}aw){ogBBfSOfE_AvgHnf|hvu(kG(|*RB^#+2ZzS-kwPx5_l+%kY$7;=I%5al~6oKO6bNx=zdIhc$%%hQtm<-}9e9O~EAgSdKFoY|DgZSo35&cwCvQ`otj'
    'EblJ%h>VUh^=k#J6tv@HDmT7K=5o6Rwv6GXl{AzB;x~-g@ODOQ_yp6HzTCuI=qogJvov+-h@w4W^&#)t!R7c{rCU6wJfP5k{2LCaCwqZIei?P*MtY{m&h6~su2noGd4hXM'
    'VFFGtpnXa~%!@po=s%-JE|WM@WYzpwVR1*s5LJWyhaER4C<>y0z$aJH5=UFy<PFi77Vws<k!bT*2rN>cz!y1I{3(>HW9R+?;G6JEke<qO!Qviqn{q2c-$!(o*MBPq;oqvi'
    '@(Li%{7Yuhw}J49`^nG^o)4c>B{zRcc}{_E>1M(o>CN6#;qR26Dw?<o&j<HTnReh|c-SO;o!uu&W9ohIp9W&!5}Zr7?6>{FpplTI3lGBQP4Xe%F6k|OJ^axiAM%{!6p!NX'
    'RpPaz@17@!eLkjejp)Odcu~?Uu2Z*y$m{<81-tk?KBI!-f;9p@KxKg%VD5IDcvMlaLqvTT_AyMWnY21=WHuTr2Wg@X@#<E2F0;{SD~`5vW}{s)vyq3iOP7W&Ey;Fr(2YU2'
    'DNFoBL(k-J0f!4GGw@=29^13Lbmp}ULH09%N{|D=yqW>+20N!VV$k6A=r!rk@<MzP?;wer_Ic6gl_5>31bQ?QSk8bk2KH9Q&x{Md34;cg1zk3ai}YgQ-yrU04B+X5pgUcr'
    'HZ(DO;~esi4&PX;qx~puaG=6q){2Q?txfcY;WF#^jYb{6@meBn`F~TrT@t`i@iNFytU^4YH8w27&~98#)-hRujwCwLye!hjFrZx#QXS*%99f=7k(RDUg=Ns1QB#cU8Y1)B'
    '&3G>@#M=(wEXOEBFc#A~iFF0B=Q9#-`z$fkj{`FP{N&Os7G_tJa7Bp-dy*Jz!~QnoR?-Bh>aG3|dP7CF*Wy`>=fgYD5NDV=KNI`H<H)f4D&40e_H|1=Ds=*;P8e**!S>DU'
    '*<T7{A*gk5<Aha$sv8qf`7X%$dhxGSRH90pksITzdoVt5yTn{?Df_X^(2XOzNWPRN&>6B)D^tb{su^Ap9QLz4*TPjJ6V&f_Fm$Y;%={;hqQ@6SAL%9S;(qv*jLK)s=Rg!g'
    'QEA4<d>9F66}U8u*^PZk?2B&~c!n4n#32cYeR^&K<~FRT;EKv|Jly(wu)l{zVux)&d<#$F)D$3Myq3XGHbvI)(`ig59m{KCKi0JY)_{(q&l_pJoy3NUeGsj^p#+9fB`21g'
    '{alrb3EbPs)H4V)p=lAUM?(@!RbG;JpLiUJtG@?ci_Kt9#x_Z#h|IF()4YlyL%+2tG=>;j(T5URG1&yIm}h%RhgRH-A|n^$j5H!sWO<}cV64r`%pA0$vrR%PS{Yg~K&44&'
    '#VZ*ly$Fsqu;t^d(5>vil^t&pB1?LaIAxZ@PYM~bx_pC-f6psDQC{h3WB2}`3&So~8f`(7TqjSXk`=+4c!}{4bKR{p?n8qdD>ny^W&=`;!o*=19*s#ke3yiLBlB}~EmMbM'
    'r`=wT`ZW|KAR^y%E%QAdT*YsI9++(KD?yDETDtB%O=`G-)5YFzfXo8RkDPw9nwtCl8mUH$FA}5VJ~e}97g?o7p`S8B^DyL3E1dnXK8G*<M-?5bt9dNvSCeY{1fym%j69cf'
    'U862rKB>U;1`-hO1-KO$Ve#*P=HoYXt>eVsgIRz7yWyvXxhF|~Vqm>TB`90~MS{4Z!<pp8$uz?PI95ufo^RjWK-Sw2i=odIbZEV9fo~Pg^RYBiiD4zu%Lu;<p!K-8k%#G>'
    'H6GslPS?SA7H!L!(4FE(jF!?MIlo=?8Dorpm*dDSu7a2Opo|K)Ncgh<?;dU!Psuc7U7S3u#aqPUrnO~UQ$10xZw=ydPD3X4lr~^#-DC}?DkllNNR0I0FsC7V53wn6>1n+D'
    'lZ?}hppocGo5~D8PV8cg4DwjAn_)5nW(*iLC#GUFiamqs)MoJ{={?KmI6S9*s3Rf9(b8q<k|$aHOJ7nEot!_yDd<EJ3+d2U(xOlp(ap_W<5qN%bTTGjXjn80ms8?955fYA'
    ')Kdz*Ia|eim3f4N5#$^|tk)(iO|qa{#8Rk9Sr8#vU{0wSUTBZ$vcMZFi>W%FCbgHQ|17cngM3=r(wQLU{JtKpm(i!nytZ~~hH92W3JemF*bt`fN`DHF{vY}R%DGhe0f29V'
    'gxl>Xdv%^Yx{D!uYYdNlyiO1@-Q>xNVvrcOKT+j`2k9g;?jpMKa@k)hj=nH4?h2`1cPKQh(u@XI<ot$724?jaN!oKZ5~lVv!@)@qI45d#YHO;db18`j$3!0ID8N`NW4FXi'
    'gW@ISPP)8}6F{`QnOCa^ayXFju7k@w9Q@<Ln5&m9aR!15`8D*~S7|t8&-<_%@=9=q8j9)B8je&hkO0tG>`dF&z*`(>%1Bs|Do2gW{6`!Q?Xogvna6}a(}WAhU4<~Fyv{f}'
    'qat4skAR6m*AkeP7DT~ZfzGRtL*6_mao(<p%O##f@NEnULh9YAWZPdO;m}+<9Gczc6Qo_{%;4IAMO&BX6o0}KFyGY@#%geY!E}oS&gC)At81DLGN^h;9UFaIH~WV^foNOK'
    'n=Q-NF@H<=Fy#rPFd&ioNh@V0w}lg>c%`5=<fSqrR3^8NC3*nOG4TS!oqdMkmRO13MqkJ>gxsf*^X16YRE&GVsdB<#4WTo^sAn-}i1g%piJx4qJb`c{d|hXVX?mQ&O3nXB'
    'k246OJXu5LI{ef1@Cd>U%*elhdj2aBq(4T@%<Gdz53$)Fp$sAY9ehYPXZ+tpfPJJ%$$ef+Fht7HV?f&Om-M7Ve}tQm6yYmT>g2PZ0(!~a`X>3WIj_R?@P1jhR#E$V-fGU9'
    'd3VXDgjkb|1uzjxbOSZ#jO$ccLgsgXDh&d}ph~AOH{Z)SgH+W>#8XumCs}X>hh}j@zK##7*tLaJh;%yZ!n~`6Oo2y~y{zzmig&X1z<u~Vgnwk|v_~QhyHA17l6^5MzRW7Y'
    'kQ_yF&7L)^#0Tm18tc*pxl-H4;3#+j2F``dU4YKX3Ij2dMshOQ6emKSCz(Hp{-C7~;vWFCv}Kc2l{Sk^{bAv}0AXg7#C#z6afTgde#%LZL{zh(W{U|ZQJr?0#j`B*1eqDU'
    '79t)tjgm}!-oQJ8am>Vd1Hn%^B)>#)@UY8=c)`At>ai2g1OGYffPjv*)hw2?WLxZ(b3ukF2SOMKSo<MyGmxQ>VQ7kWD=XGnYmoHR2>TP*(FrM1^wG{4RpqL3#N{Lz7A1{<'
    'i^>pLub@Xn-ild!-i|9nGFmlm<7ibsh&PZPv_V21*sx^DIWS=G8PKC>3UP8L^Gc3ZJqwe1v}%<M=R1%FEaTS89RV75aZ&&-5U}wV3fp_b;=On~kR~3B@MdGT)WpME2g*25'
    '-ev&T7FH0o<8X_;+KVl{yf)fxEug(WP{TkgvG!c9)rYOVVU_a*ZWiF$h!eI-3)WiH)x-*IsI+@IAxfT^Dk<tNFB=U>TN`l-U0ZjcIR7{?BJNZl0Q7DjXu*M&EdqWj_x`A8'
    'vL#{}Yd2?j-N7(l%ylA{1Nu(yZO8uhlX)SyyNKOI>uPv&5KT3&2fdyw4;$XE^4oeK{0_O#!AM~&7aYsb(h(=yJ=x}kCxIc65+O_k?49Fciskrlq7%l(VZ%CDF@~LqVOBjm'
    '<FH~Jrq{#Dm6+(@g_ogt8;p;^#*Hwx0z2YzjiVz0D_6n#X&4{Jcqfr}9~BpO2GQx4AXhO7cjaXN0pc_vmV+@z2pu8j&+J4H6*8HogYirR83bR&iy(L*@Bc&SBFVs<Q*fsa'
    'c3%I+#_~DO>)deNCy}h;yL49ZpF~9YD`~}iuWO@x(y@jik$5KjJ43<IO!zH|E8#0@^MzS)v-%y5Yo|Vo=EuA^nq`NS9V^>#Rg1oH*O$S8oM{T)<Uw;e=Ej6us%;q`=49gF'
    'kd2i>zZHY_^&b2PWH@c%>H8srYh*C(X3of3c`K)J?9XCvT3rd3*wB!PY8Z8vIWMCaL*aJvVo}V3F-ygQ$NO8eSj&nY@o&VogxBdnyDMNppJmvA{c3_iiFmhMGdVexmldO)'
    'H6HAOxDFnwiCdJf8o>WXcD4wdDb5o7`3xFqXU>Y>7@nmD?{3?IZCkdq;nudDywta)6SsD@%wWrmOv%zdgY7dj?Kso9i?@1aI&h|~eG9g45j#a6$)3&S2`o;mF5#-mCN^qT'
    '6>(L*yc(;kIMd^%%4#gFnkeH$aWgMKO_p$?QklTgq}VJziNq{-i>`j`k>>B-?r!YvB~|eX5bfu|MlaeDjJ(NXyGP;yq&b1|SS*i;yd-^W5~hO~T~>`^H991w#rN=O4y1Pz'
    'm$8cw2x)jlt5H?~^3s(chS3P?4TF^wRuU(03RpDem^W35yy)Ptq046Q!&WO=YXwFvm|#A`n5#hs4Ps`?92dfGA#q9q75K!-+Bid!3Q8Bc4S6BH1ZR>Ybk3;-PAh6=J1I7r'
    'F$CrWkRetCFAseY&537}<A8MZ^9Ag@AHbZ0+u#9UCo$65KgNrg?}E<~`)|JER=(p+0u=oYJMohP3JB8P&!GYReSr6Hr2Dxi9Gh-lg{9R^-CV(mQlp!HjU6C9BvHG>O^QtB'
    'L3T$H3rSuZZVQqL5HH%`4W9t^=-PHOi0LaxFN}FLbUV|66O4#UV6txTc{GtQi$~QfjUZa!YrFu~S`)V_cdIC>5<P~OUA-;b*;yZE1O6NX1=s39^0^#YU%ncrea<nAP9Tec'
    'tSF0()W%GZ8F!W?P>>XvAa7!(8Sp8Xspkz2g+wkTp2KGm#3w-#`mVZz(Am02(A^StUwo?WAas@xzXsk({%_eCy(0HCf_)gB0iO@;c8x@&)n`YaJ>bNc)1#qJlR2MQTX5Q}'
    'XtTN)bVnbQVc6(FXD78F6ByxT22Rx!W=%cmpt(YZ6uRBSO>G97K|lFzG{U?#i$m^#*j5ixb?;Xp!H#Agel6Rw0Smv!d+<F$*hKZ}%<z8m3dV)X_%Y+>rQB>d%m6i<p$$_8'
    'j~jhn4yf-a$FZ7R%_+wmC&Te%ZiQ*!J8cpMm)fW~d6g(Y+{s~$a>iP_xKjC%0lq+59xK=+%rCo6LPqq9o4^m*FX~psd*MahW*;Ekl{6HWZgz<+qpTAoN|-3w*U1%J76ohm'
    '137J?g*%N?ztUth?Zz%!nTG-oCQTGT1b9iyUk#Jg56TJewWHf^3Xs(l6A$sKtN2fY^w@kxVbH5q>}ci1w3*I!>};PE@Gwg6%;jS4#y=X&q`}^%K)mkHmADB~;xQ=Gppj^m'
    'oJ*>$9K~{UJ7@ipX{X3~bPl2q0^Agj89i3Hm*2zdO)>+y0ib=BhJ8Rhfi!Jw%itPD<Q!r6LQcNByNh$2?j2<HVBnJ^(w~GMATQ>Yuvp^7T;9OeCVMN`%{tUN23{#;*>5RM'
    'wxeTx581VC8--}Slb7L1;k4N-UNpJcoR%O}n?`sm(Qan=D?8eqW-=}UY6#T`kItNnk-6g{$EmjfK0+*raY0lc+|G>Y#QR8D^|0c#>vJG}0a;S->5dDjvzzWv8+VKzStG?2'
    '>YWH5QFTOVcK#Hd|DiH+=?<A1n|BMeDN+c2z)-q!zqgy@|7x-O$AB)s#fBD}$pqVWvJDqHd*;u6>*smjkmqs8M^n=7WIzqM=}M|j#OZU=JT}kGV>!Rv_4(zH^NUQs&J4}t'
    '&<M}3R2VZso?mgB^zU+`*QL*66Iys42W?&(x@|UBeID--_tocdLf`9c%wr4B<KV&fP``ENcpl3{Eve>t91NH1^VsJ`&)hsN^E`gDupOMoc3X%ocACeYL+7!0N_`TJUVrc|'
    'C28-`ChdLAHw-kUy8_tdi<U56;tj)qk&_NtNtT9)i;{s%CSRaCfdMB8S*O)#M5mLePX?$@u7DZxt~grU4i`Gyj1cQChB57xpKJ^?D}jg^)I3S%PsraXSsoEBWN)YEy%;}n'
    '6)Ayj=ZM<TaRm|QJ_Nj5vx?m}E&^kK1pUz}`g@!Y>2Kje-U?DRs{Un6g6^YKdg&#a<ZESORt;|Eou++cwh|Kux%aef-S|;@(XKmzEQ2tE=}PQ%KSRm!sCL-0q!6HQx&inS'
    'V{n&<D^!Pu4G5=`y5F9Gae?lYq%?XNb}?v+iuR*M;v0~0J>MunKF^XEpR7@zz3wQz;3nXVi)mLB-SMakqwXv_HO4&{)!Yem$@Bp^PYg9i-HCZ}temhp;?m-r6M%R;=iPF9'
    '(CrILNL}J5Zr-qp`dl>ABNBs_CXPo$Dr6W@l`p0$e~9YwELZsj=>jR;lhUMga{gy(A-krsTz-lE2G5hOaJl;#^yXZ+m$!)TMTnEGcG@~|f3vsIrk3;mTyLW@#L6)&HhCLW'
    'n!SyBQ@K&`HFzH`6tde`$T}7ivOZnN_SH9aOe|zOXJLY**sJn0;*3m&rYWojNE3gxW!$e^ZiFw<R9!2l>VBH4SF*R(t1IO?{Jx<+C#jGR*5~A&zk>RH@YZ#uS6Sji%I^&a'
    '$2aM?-uh?XBA!U%R#<l^FI)7!>yhOBmvqL2dTWU>#TL7D?|wLZi$aS%bpS~fUu;@-9;r{-AW8Y<`~)Yz7`_XSz&{PL4+7k$<NSVx-E5AA_mOxQA7w1@=+R(*Zhuf`f1^w7'
    '(<IJ)01llqOJAuM;bvSo3n!PnUb)}Af~Y-i>HG7J`9iv3Le3kdxlCt$l*Z;psjqpIx>m-UM(OyHx9SI+U4o|bSq(nYV1FU;816@!uOuwjPm|QUkMnfh3%r|rFMXmDe_2l-'
    'Kg(Y}4X|<JsQ8ZIc@;<2i1Q9@#W`Y4D-0~-jikM2<EjnfvO`*e7m4XEUWDBv#Q(*2!s5*u@)hA}{4HWRvr34&;X%?JI$b&V2mCk0Qg~$1_O`z^4rJm9xWUMCd}Y%df34p2'
    'IR4SNP}S{!jox-0eAmbma_hkf$);=5gzSEe-uwW*WL#9RC63gSO}vxG>H<;~#ABSngCkq#94`4;QvNPuFZ%I5oap0h$ZN8FnC@8~$7S(tLVTQ5zPhVvf?ZA7w}jm-W4f#9'
    'q<Bna{dG%U8}@YUkhtAuEE?lZ$ee^FcgTPteXEX)w}A9Zi#UAf@TEhT3^^j`2=TR)7DG==I<sma^h9{)AmY~0%V??tyj`74I>uo4f9bA0d#+G1bkRgVj`v=~F-N_5>@M<h'
    '`li)ASWP?F&SMiV9Py*kWHq7LV7K6Ci`ca1_2wlfZepLO1>S(Kzjj`(JftqNhIr=duA$$DYgKsjPN@ty;a0dsDg!5dn0SwadwI*Q%U*YFz8ddQ>N>D<z7A}wYZn{l>%b0~'
    '9q3RU*f9`Hqc<M3Vc3=wr@!vV^jo}5U37bol-So>Tc5<cR1{gx^c0P|o7Y7=t{A6Pq(){qonS2C!I&o3MG~ZUx;;_U;vy~AMM5(1Kx19REuB%L9yfa2`nrgR*F|D`#1-m6'
    'U)4|)1MI6>5RtmC>SbBX&-tpZ5p6N-hy?pFT#N@X8O+--YZ+oORZL*iXG@_g!5hRUjkn`?J4Z+F5_JNPE<YS?TL*AraBtn|bx=CJhLtcv*bo=ru6w>ByOxCy^?VgS!%q^C'
    'v(z%pE4Qx_A@pe)Z^D}sV6VYO=}GLyqF=O49s~De;d|Rr*$){$_HM*NW}Jh067_OelA1h$*DAWqTQeu~4gi@=$G$3ez;k$bsWiF-wR#eNj|UkduU^$Z`^0{B4Qg^U7Pr9o'
    'LOp4b`wrlvFh_KCPSJ=hymQa>aCnl07Cv(|-U(devl=YCQR8*un|Q#0L&F^j8UN|Acx>pgX*MzwdO7vr>L|7^^DW1~a*i84ExsPJJJxjI+Kw|Cez=329BFUo1QvQn5;&UJ'
    '%sam+3ua6nc9L{u(2)rysAYYi9WN$-3dD@EVf4FXS~61-O-Xh&>x#uO7H{R?Y|{Bd9*r1w%$!4Oj^l+BjsV&`K`Z*LX)(JL{>b7ta4Xi=A{N&cJR5RHt}TRZ7$j|Bc!|86'
    'g;<>1EKzMPYjB)-TK4!-RcBx^uCt4#m{Ol&GfUQOSK?9ESVxztG5d5jx_~K##E<cNDv0xWFJD|B9>K3e6I8+@__y@+LiyuGBVx86dj`d>Lu)uK`ooaOFt*9qdTi|yTZw%Y'
    'H#RkHmFNmVJk7aTZw1D-3aUYP7WN|s1Jy;_LwxiC6dKs!pWwd%L+%2*$jA)j^)`(xi9fa&zH*V+yd|p3{qQGs5%pnWX=-EsUc;<a=Sxd{DsS4gVrlAiH@u+ofIn-#Q586I'
    '@R)g=i)WO3OpCDHsYN1SEMTjjZ1oeA|CjDTCF4;KG{PJGdU&JbRYbh37R4d<)QF-bZpt4T`1s1fE+eA5K`|dwOse+@rdX^Sv=F?pPO%(O3>{3YAdyRLq8J+aq{2jlV!THB'
    'HKth4mLyXw@4~FBO^9cen@sg}Qs3F)jR)6BOGjy6{t-?j<=z4xBOOMY+4Z`!ub;yMD!1?BvVFZriE5$SfrwBoVYwtGffP`YXV4;lfosMPPCjRiFMHRv<*_5bk%Y+WZs7v%'
    'Q8*=90jni3%6@T7hAc;N_;U>w60jHevVUV+5j%<-MgK8`Z4vwS8y0SYb{~sXfjjWZ#T-FLk7esu{a8J?*ZRTw)=qt|buBv_3?B<hob)3p4Yw|khGaXgWog)bENK$HyeR~?'
    '{aCdBKDe$aD)^WVfW5aE;6`dIgDsq@XE9$V;P|x+Yjwdom=(ul0NjQ*8Q??kVOfn+sQ*=2joF=CjW_Lr8PR)`;g!Vq@nMAbbIZ?fZutpoNwLsdKJyojDj@DrA6L=9-g1s;'
    'It{A?4tAPr46*1t9WE28SLyw9oARvTppfrhf)%X$IJ}@PhCMT_ud@DsfU69zPTo!~K^t!ZvXxhh@<E9>%@UE(hx{^&;Gq(+jU?i$?aJ@r9}FC{DS6o5rRd5R;e*OSF8XR+'
    '`yNwnFzS<&_`zuhBtMvvlT&9)GfT4U`z%K~G`Q66TN*5*iAzl^4Y-=PyzZj$@;*~%zTPl9h&lgUIlK)$xkSD3rYnqx@}ZEQrguqB?>ZlvuJfU`{3g=-UvHgrA6%_44Hnb;'
    'C6^;ZICdzP8(gCPdK`XhWNs<duf4locb#z)-l~GX!HZWc5tS!)pegN&qbr(B^O|sfr!gmWmA#~^oc_8a`k&x(l?C7>0_;<0t;mg|P>7>B`#Mb3+Mj`kDcU}$9^O5C^cVpd'
    'iAUjHrMW8m^{Tw<U{z|1d8*$6!x-khs;DMWN*aE%Hix6xZ??(1n<MF^->l|D`#itdAp6Z)qN28NU-5eA)?agQJHo$UJEHEM8=Jo!VRxd&uUS#wj&Spq7;i^ti?!!B)Mp13'
    'R&8NTe#=-(-iA({SgefA{j3g_m{Gp0uwX8!3k%i-7rbSr`&IK=^MX>kj~243_~k1)jMiwn-)pGb{Ef}53z}{IExW}3g?AhZekF|XO5j(OKO5Io^wQin=qxH-XHn(`i@KBw'
    '{xeavMDCxkQEpP2Y4gery&RmZxEB`-lkqJA(j~6N`xkL@jlFEqH^D!^Vc2nKv3JD3Wu!+OFGHS~cm(#rA9OvQ-`Dygz?vkBgsBva{}|`k+nq4Q3)G*0wIK$lKv?xteK7SB'
    '&s&)W-<dF;fr)2z2H5jHgvkPU-&i?15hk}N_bUr2HL@go_s`&6$|Bwstw*P&2jFAsVLEKZk~DeO`wutAI*(4v?^C|19Bx&M4Yj3c{0r=!`~fx~&u=y$kK4&>PGmsxYTHr='
    'f!qgwg637ACEA3aezs}DX==%-61ojuos^zjD#DHZ8OuxSmYlw4-h%KMxR|47j2i5_jHfr*W!}a`p}|G+;*!x7u2qQ5=$kdfs;?lKSg)jiZWE{J`ndR}A~3EH6F5<<%-~oi'
    'JBryA;sg}4u??7*9vsB};pr4^NSwgxtw)fmqzOnV@FPVAqI|m^g?x`5h5Tt=8v6pkvmAwdzWAJaF6m?eL?3!oIQ}UGUB)19AzK8#O|0C4!Kf>bt}HjM%wad1Dpjmir^SqT'
    '{K)-#-z)~!VLIRE#vbn~-cMLQpTbjh3Xh1I3v2ESvBg}w2irY^^E`KXZS7~uNe$Ac<LK8(Z)uQzStN~-bhm_rNMI)B8D^?a2u8kpc~{@=*AO>d98g|T7HVIeuL&Zg$UQvI'
    '&GJ&+Ii>%#Y~Qu;6Xh^!Y42;(&<F9IhQlbH!>?tFe~(wIhhJ45d~F)t{vDXNZmhp|b|<Lyb>q$dvq1XAS2+N2!Q7bmi^4S(srwd-kvjf=7^(LkT-tw`MV}3SS!DkJ?0<#b'
    '{JsCfx*(Fo9EWfC^ze-$L+&+@Hf%>4zA-@~?=PyKc%6dU<y#y<#Kw?g8n??Q16G^cWfBq_-c&~r`JXnU9>w>X4!`sN7dE46kE@4nJ5EWfv9ayg{t8J`#QT-ssfR<0vB@#)'
    ';W1ok8p92=n1g*i^%{Uh3tRfAjKkb3QDJ4n<KyMU|7*~?U*YWr-AkjPXEk|gT*?N`YZ5#EO}NT9hf%=;?v;^L>TB(b07(V?`da(!(s(70zoZ<xp8sk?TvpIfnhSB^_59jv'
    'MEBe9Y2!gx(!r%6*!A#T_2BZ!;A_-W-sgT*iy~7?Lk-tUycgYA5)t+Nkx;V_s@xx$;U$p{eMw~aHKN&<;ZMe<m5y_z;w-*8Z>8f+a;0O5h_&HQYV$hB<-DGuSJ4j-)-6<H'
    '{kmL_S*j#h;)M4qhxc8bIQD@4;<y*^@J=a(BZe;d621}|*otEplyN^^X*zuHS?b7=hKakCKN%Koz@&~W&wzLmUs9Xb+b(Scq#oJJAI0Aq4!T0bj_{=~LbFS7=?LF-k8-{7'
    '@OozH2;cuB+;2GizQNIgx%@fYkB9D@%-4}#e;6azDNok*>+_qJXPWfuMX~yB!zbYIq*^3O`ZoOTD=Y;qJ^tD+X&k<i^W_pP!e0T0_rRQe%|NgoW25n~j`B+sN%#o7*Km02'
    'aH*V958Bx;H;!I^PO1BqJJrJv(AGcSKjjDbgnD?6)B0!os636=84fS3Y9cC?jaTW9BOX$|Y&ty48(E?Odds4#*n3`ggYvt0{bDQON6De)e*6v|ii5i}?lf26y|^&m{Lk{V'
    'yc~Y?3RCTvxmxa5o_GakmZKHr`zE4<zY#R@`U~>C6~C$;)Z&L<Wk|~PG&Xnvk^_o3V?bXyjOFll_AHIc#3q^&kvjlZUZLc+cL@Zc2;}@HsK}hW^c51loQqKK_Mw<wf+&{F'
    '|BgpxDR}8!mCn2Y54!CynWvJyInXI`#Mb?%X}%v^qU$|&mi&{-6{dqO$rUlZix^Va2=;LjXI7b4!-oM+s2x_ngfctDrvXVmyE%QLn`S1ukj4o>_XTj=y#S{R_-A;Jg6^op'
    'k1oH>g8m>wxLA@RM2zW=2<N;@<~O<<$Y9#}0C1VZm%yG&`O%LNePGX5_y)7M4W2O^>`}8gcOz5ivz#7o#x8Ec@2Kp&Ds>h)WB<g~_IVL;h2dQGn7PJ4kDUw8;ZrK}Kk;k)'
    'nhH<T(_=qIG<7N|R1(692AeyHuDCn7^dtC!2Z4DEuN4ROg-F4BM1h~d7ZjP&{Q&cE?!`-qk8_&`9wA$x04anF#AtlFI48F&84~w#?s_WcLn@ae?o>XC{Pkms{Q8jcDf#tF'
    '@>fmVfR7U$i8OQK@cU|A{BiD)eUGaVag)v)KR`c3-U`>@p8!71sZ0WA!fzze;h(6^H*n`UR>Hr*Kfw_vm!F~voP;YyR|30Y@otQEiwO=O9>>!7R0h}O&ZJ>3liuyu6WI}u'
    'pA@}O?2X5|Fww&T_WWgQvD~vNimReKWJX2rDQp{oXOFlUPKTJl8PVR0o!#7HBgqWLb3Fp$Li~)^0#gD;pWx_Y+$P#Ou&qn%K(Q>5#aOmm^oo0_Wu@;^!vtO^mUrXwUXF0i'
    'kWt35y_{sP_(MQbn5DpJyq@S3F!e`WiCFWWNR*)ZR$>_PX`HFTT!GpPdQ5Q3&j8&!^L?1_Ssupa;hh5V5};(Ac$`P#plG*Yr>zjgk#uGNGeayF`y3rKsN!WzmOHZ8m0T0V'
    '3iS}i&@Ollj=Jd!RO8gGfG4H8$FX~yQHLtF6xuSu0JgMl5jZBg;@B09_h7V-%N&cfVWgus4atuHJSayWTq*(508?NG>X~c_^A&F=`n!1}Y;$516Qi9K?5<4&a5A)+MAv<I'
    'hl&%Tmd0ArKE#@^(P<5!J!F+Z0(P0R*A?_;(VHfI>@KoHTG5tlEUgkdA<@YRSyje8F&CMKqHR>PgRW(?tZs{ATa;|+O`@fngRoCRQ8Txrx!qGkjkB6f?AgyR-pTpx(&+U%'
    '$UMj!TI!L~XH2mWE45>xJ$3?cvcL&{0sV!l7#9bW=M8v*=x@Qns#uMpOck@G{eJWY<*sa0!G1@kin+2_hGI>!3*&tQQ5=Y`m$=SOEIOkept)e^K(JUk(9+@BCOOvu_>KWv'
    'e@Vuh5VljvkYJeUHNQiQc@q{)*<u`jUm&hfV6CaU7{h#mlP{c%*U{KHlZKi%fZjk^#K?q>;mY%iZ{{h5g){rlhSP4)bJ`X@Og!I<NhIbS=aU1?5oZdWDNhM*=Y{N>*sJ|o'
    '^-Rq7t&HPXl0^J!(G$b2NW2r{?fmX@C#G<6>RKqkn{Nj2O~Y-}9><CBAn?FM8#@zPIMLtbWWZtXYF`I>x<n6(6I;gqUw2;uWm#38yZ`UpvF?2Dx%ZwsojcD{Roz=d*WA@Z'
    'RacL6H#Vk$ZU{UK0R@LFgGO5<21viGtUMGj{Q#j82@r#d#${S%nXHa6#ASRLd~X?(6-^c<CILgtq>}&N)pQlwA?QNzr52p(bML9W_u2d3|NnpcpVU9I2ES7^hG+~WBSA0J'
    'La0%0VKJGHBcF_<5KDQ>Jg0KfvL#!DT^?04>Pb4x5T;_HW|j)Hv>RjnsTii>yJa^{bTHKtcCgT@pjF%F5oFK~rm{#CB;VflnFeNRuTfZ2qbZE1vJ-TyiIANNA{8#OUaHm1'
    'knGGI!a03Ma7Y#1D7&Q+jIQ*QGb37W+^+60Ze(pZBtk0^qP?R?+ny*qQ5A$TQ(+{-`%TOSSpm*RL$)L`<q<4bR#95ra}aBXZ@QAw2`T&<5mpgm^@(AJHWYuEcU0&y8f#<A'
    'ShJ31Gbd$ilSQQRksRtfWD2W|I85(!2>X(S45A@V1fH0RL$zbg8Fkiim$3;)TyyvO5#m+fG5&KLvE?_`Yhi1&71l>iDtxZ`tXxRox_~dZp^JA1phVwOKEuse{6bJhvM%s8'
    '`6yHJS9mF=d^_M>iEl-0TWSpTm8mkOin|mpR{aHZm(&eVGpt7Vx0}mIET>1Y@1zi`iXCOuCO?Hx%GX7p?VV?g$(sF6)#E>i*ofF=rH-+xGO7wQC`>2bMxPK?up)JO-?Uws'
    '>QP$dEo$aO4#Md%qA<cT4Yn&y2Y=Pj-1VYgGenb4rq!o;2T<_=($jJ6DTn@g?46*?ucUie25G7KHTo;z<{yEUdY65PCe>Md18@e!IWflz70LTzj931c^tyfl-(e-*gkeeV'
    'Q6mU%As}T>Q-T4KZt@*x)zEUl67D?C*axLZv<XwH)n5AB4(SHYRp&IE(?$bEgVG?2Ms(&jD8F*eNC`l=`>et8rT@K!0Nq9An(EN1l(B8JP-_KOwV;*n_dj3=UX<GC0<B}p'
    'sU;$lfs(TYT>+jsWo}SRqMWKr`PrBsvGw|YP$5I8!3Y!>*1j2)PP&A2h2>XaGCV|hQq6EP&YDif=}C#lN<YM6X^a;&UeC9YZ#VmB_6JkC(^sz--agEb>pc$U^x+V~k+d6G'
    '@3cXYV>ssPM=*$`^1LBriBlsH_(P=tOn1qLnUHoz@Fx*Y%8o6E%J3#7EoU;Gl6@LB{ZXkfmk{5ZDDTs)VH`5cHI!>I&ZW|jhrLw6QtcAIyz`=~YNMQ0qfn!b5*melEa4oC'
    '#x#2i>H3^iy>UOo8#i(kKk4gc(9bC*>H8hGGU4}o0z@rVk|BN_F(*rhoWTn}rSdlN1?kpy*)(~FSWg)Dg(v_cWH9m^u=w_k@nq#LZXeTmKsr~MlQ4(jX+)>}3*=u$T@{@u'
    'I(<$N0zp^Sfi%+)ecYkTV!uJr)ZO4Vm2as28V@>fty-AJ!n}GNE1LP;DDIkXV!pXo@`V(mC`OY7sc+}qLiPW%Uf|%$ZyHFyi*_zy=h9EH)_Mi5R=M{RB^lF3Q<5n<P?DTx'
    '6`tIL&S~Z-!BdjV&C96@lBKp<QZ;djY6VB(?^&ZrbnF^NXJ%~7*}7C_D~3)iU8ns!P@kNVlYuR}5lIDd2;|)vxO2kXis2ai0V{yCuM>dnF8E-31&aoPaRfE6Zbz!{#Wj|Q'
    '$7uH`tn4~lW=hWXP54}K7vi3>2S+Vl^J+~kjjP)kpfJpv#=OSIJFNv+OXEF^_f{>eCXOpQ4ehYAjkh|4C`NbdBFE)zsP0&)Vn_7~rNYN?4}bRzzvo<Nn#u~-sEMsiq=7Dc'
    'T`^|QrWpwq$5o5<%ugD;a8)PD&cL~aOP^b~Pp|iNo18N7${8WyvO+^H<(Hb^35QTo#F-N+N@~z)Be$7~D(a-v$Sz;DZ46ucM-{KvR1brWNZN|4Ml%ns@A@tGN@$_zI(0J%'
    'Gu{#1v$lrHn!1DE;y`?-E?5y=l$U)=^|I~igo6p_u<8vkI-!n0U6ENqX4ga)hjvTl>H6>MVwR2166Vph(a)yFks6A&aCu=TN;?-?Sn6CFB=-@teZ?wr#n1qefhb8^tTGbC'
    '9wWn(fO*yUIELc~lroO6q>5x1Ao{k@;5MM)C@_EyC$fkp`~~=JR|Bq^2!q%5m8|7e6e&`1g5J%@QuE#q;U0s^H^H5DnsA!VAbgh3zh3i^g{GTa$I%M*<Z#rAzzQ+jjn>Wm'
    '<nOZr?l<9&Iy@{0h$NoiS^87aXztYIGkWT@afxK}3&IXYZA5MVoG$4mdj9NhvT#3A9-!QxPhvj#<3!cpBYj#b6ZGc{m(TDl7kC#BZ-&MzQ}5#iDT`5OkWL|;8j=7iaXZ+l'
    'zGOVcPuHU<-g5;F@NJk;e+|KkrvXn(*-+OW%~JX}mc65S^z!L3r2FFUeo=8hiWki`G27m+Ft4fwlnbGqq9y0Hb@S*K7qu9kMt@Sh2I|t<KGgQC_ORMJK0>ae_&G|J-$(E^'
    '<;>^$Ro#0H*;;swtQ++CZu}Zad0f0yopO8?NZmMg2!o3k>sS=Va<O6-S}&*}??I0#J`*N9rm~<sh6iqsPdI7BiI6koCi5zcT9e`gWa-l~rcOzt=uWv)@TNqBCBt3>-TJ(&'
    'RzTWJ)L_-3J=W<*dZMK!FqOzPkk>^o7wl1FN5|6`rkBK>wAW^6Eu`D^%}c$q*fr|?^cwi*<dm`_N$wN6l5sqRcv6(lW+{%aFYAQmuBbWni-uQ@SaqTG8ZYDZp4mBUnGuk8'
    'ytN0NJ$pLX)4B>&`6THzEq{V=gKusM)4C?ivHEVbckOOtZ~F>EMUP|XXz)uUqD;^Bh)xa7eDhYi#-+Fm)_m$Iq#~?O#B$y$yk+r5UE!@_Rfom_b<%Z`P~A0K#g^)dc((FH'
    'R|}!-+On{<&r6%%CYFx#07&z;g~=J3*M0)O;L_-KtAafx8L@U%cd@QEkg#v2u7ux4(Dqbhf3=u(I4f{h0%7`h)~hq|WRs=0$fv&QGJ}drUa5j?BD=w)5!^}P!<sZghlDhE'
    '-P*!rk_GiDIiYlRWOZgnhVaiM#*rA;Wr-VE?3;eAVj0B~HaDfNX0%Y<kMizqO>AplEF!a;KwFAat2_fgmxzRDgprZyEE$YGdtzv*1Q;lVGvfa`OK(@KZ+TsCJCY0*kyGRr'
    'urSD?ZY3K?Hr(6QL&hh;gGt%QWG6%rR*Q(o0&>vfuFElA9}IpZm-kRochx$Gn!&8_o|+Uv@3qu@>#i6-qobatF*T{)%;YrE!bl@pL1X7?1FJO_B#f)%xwlC5gL)3ljBi%g'
    '!4o$Qv25s~=yGw4W#dT4W>i|;Pq!PCc{dRw{wq&9h?|*u7&IKxYp#{@u=lc*rpv!Z;!nExD23HS^ch2JK>U1gP3`=jL@VEh+^v3xMeQTbFES(fiM<opJ0&MYe||3SnFu+&'
    'RV~%A+?2fNKTq$YBDQ;LP1NdYR(;rbg0u>EiK<wrB?Q?wa$#i5tzx`U>axEwSap`gYglNcMIiNx7K+wxMZZE~F?-Chkyq+f>Jfv5$)+r-19u<pu}~Me^;D`yG_N|BuvHGg'
    'Bcd1i$P0!XUXYuAiA@_GPl5Ff7Hl_tbKQohv$lrTv$n<r1!h|vMkm=hrDm^?EU;Zf;sH4TbGN@cH|w~v83^m#tXWS9BVvYgm4sPIZq`V)tC(&7DmG4STQ7BTxvxuUz4OiQ'
    '`B6_K_Y3r%P5w<;^+mBz4>nt<|K89CP5&3`rHntPZ6m7v<fgnbLv<_8nG@xMOZeaW`SZ(ZpCbPZMkXyAR-q9@BRDNKj+UDuuVz(Ds*yqhCEz?~W5}ye2%(TOPwqBdE2@;5'
    '{<5)=An}#T6Lbr{?An|K_rIH+`15$u*su%~eh|Cq$Qj4RIt^bg6X_{@Y!i9ZesB+qv-ptXLe=7aP_K&nCB^Hf=nXpOc<{N>uTm@Z4DXcR+GKbaYi#E>1CAn!aw%iP)Ud}B'
    '<}p5D&{=*!JD|y*9R9e$w8Bc`NXtLU8X!ZaNYxvIH|F%wABbvujiNqNf_v2%g)weeaLzmHFzQA`Js}Re-{bbMkC$K30!vX(Pmr}8lCzDxLR+zxU#teUX;OI3oIlbV*{%<G'
    '6;Xt-DK7={X`NrYHd9NWl3+ReHWhpW8Vju~T4~k?x6ATZ^z!GuW9L_X;p5zAN3507XK16(x^GcdUi}gMzY8VGU3g`u@hLoNY{<g3AKmG@S?G1s?s!SOK7I!u*!1=@uZX|L'
    'yYSIXrq`Z&&|o3{Rw>@NeM*esyNeSjPA%rJn7ddp0Vx{$XWEo_>5uVTHAktnC=ho%pG7{sUd>UR!RZUs$G!XlY3Kt+lDUyH2k*c;&=)<Xo1Sq<lyDG^pbDM~6_#VT+hsxw'
    '3V|ZB_z}bVeWaydROL3RZ4sRTR;Ku(&vL!rS8jUsn3Q$8kW0`@JcoZt_iVD!|JZ+vxx4N@Y-l~BKg@vjQ~3K$o2>W42~OX3mNqugzW>i+IX_3=a&3%$`9~{mbJr&~`5RgP'
    'RdnKS%2qk=el`BX2t{O6xoNgojTXOwcNom!-!BBoHv(>Few(>>ndK+{m*H(NV#1T~1nC66X{e(weFDEF^`zsJgMI_Q?9k&lvTi+~%C9q`cOoW!Ct@X55kiVaECg*o6J<7N'
    '(J7WXsy}?mg9Dddxu~Yc=uhzcI@01!`SJ%c-9vXh=S+F$Mk%gWaANKk=a>s5ZhQHs<}Un_ae-_tbFbXoJVe}ad_x<1`RC+*x@QvvE2z&KihkyHFps+p+MDS!cnS=yKM#Ed'
    'f5YDreU`pXyn_`zj6Y;ZNq+}*_19e+uTfAZ@i;L!`xFs_efpMA<ZW~d^qjovVX24n$oi4~)AX~FU+~@febw4uJAV+5yl+cu=XI5r(If8`<KylPjpD_Imz}^LIbS&b@x_Lh'
    'oubb=UO2Yz`*oIm0=GM#7kvJloOoXF`MC_NX_3ksa$-~P`Saz(;a9*}_KT9Oe{*%k*bAhRl@~cLUCi&PY<E7D?2E5n{|~h1`Lf{6>SZj%^&}p1N%t$ytHwC_qDTKUO^aj}'
    '-<+2$4e!C1@Adx;r(G|3RYQ-u&vBLk|JC%bymi9=!=rBZoYfHNS+_8~sJd0^TBqJY+AYOA&hR(UL!wuz(WMI2YO0B3-CY$o&cATLHydvw)~z<_sKUX+;Wb)RWZg`nKvmS2'
    'jqhq|&XlHVjq^>V>dvaVlfV5hJ1nTL8`9x?yo-3ZT-6;O4DXQ+)9W3ouhB6XQ5UiH1xIA5Z{jZudeZ|AVNl0UJ6IqDB=Og2{*^dGT1pLmi|8Q=@|1K~=3hst50Vr%Ykf#u'
    'P(#8IALOSy?<ETJ{|~P>ARndqiE9-#`T39Ozo!rKulC){5AQzr(KTuH1$=>pTs_8XQY<otiZ$g#v}mGe#!85l#L25=7GM@iCJJUlJO~RhlwxKcW?nTd^)1(3M43C+QLxP#'
    '^N0C&?#}i3lY4QW+w{Fhy;q_~_r4QSl&x?JEcFciiy@`;wo1KnIb`zBi8FNKIwp82zsIlPoAs!_5pxT}yLUsLSXIAde93{X%B2vCNLtsNyQxn$L%T#k!qA}B$5U}?{X<z;'
    'Rfd{R<dDeJB*@ST!wR!*aZ?O~JH@7h8`ab@rk2$$Bq2P!UJFW)qsEXUVr1lxcpKJkrnM!kExl2jV5{g=9lPo6aX591N3g0cRVV2w2Ty2Rj%U0%ig{4FvNwm(g`u#+v>Rz}'
    'FNU;_;ZoE+LP)s%;&VFekQpR@gmHR5k3rcdnO#=0*p@BJkxwS3!oSA~l5#N0nzsZ979``K-GSYaBEQq#!|)yy<N1i0V2qJAVVU|89g$|+d0zy9i0D1;;MMS7Ew;e6uLxf;'
    'lS3}w&ZC>phmZ>t1z7Kzra_xRQF`O;1Q#=lJ?a^J)`>OobZwOd%x}p}AU84J#(ewwCPj{jyHy-27i9PvutX-M6R@oGoMd~?UtHAwQ86@QV+z}JSZGb09Mi6}OtN+f@gw5Y'
    '_Vb8S7+cg8b?FOLK23;TI@7~+@3>OlLrAJf2$6`pPQ~{VMx!MgB|F?ev?dO&mM;unFsXh@-GUQNwCl+_Qca(@r>aG$DQg0Dqf$eu(W&9!z5^{BXibazPA7*}-r9o1lz78l'
    'T;7ZN?!_h+oBI_GseTK6?U*^9$Rd$tQnFMyz;7#7;i+v-7+&#lsoHVa$x$(Zv}(v^qb-=Nks(IL#rbO7*Ffg*E^*TwOJXcJsAEtcOrbx~oJTM@+>Jy|y8(Fu;`=-SwY6MF'
    'u|1(ZZnJ1w$sUqDaYFd9<=3M)<Le>N5yXD^<Y5dCUox%y|C<-A7V9C_t4~sM3EiXGxi?%yxR{M28_UYjgHZ&-s`Md}{ors&l|=_Hb=0!6aCtl~UU$9({eHf<Ml_KwA{#ZM'
    'NSNzp#R6OfR}YS!*hu%q77(9n)=;l?6)#ZShh!iSLm(!qN~Y0-o#z(|$K^JjuOe5TV7g%v4Tlqmn&R4IXR_#zdlT?RwPTxELZXsQQ`+KrtVB@>>sY5+43&7cjBL^0rf3?y'
    'rA`4odtAnt@S&Ad7m*xHFrPwDb;2}~qCp&o>hpbY!*1SmQ7^(?<t5^6aAR~9;rW8(chA}sjxf)96YY2_MtWj0n)cc77Ggoff^8k>WFTV%3^}JZ>fSnh%|ID}av+IND3?J#'
    'Q_P^4$;2=*oe^0XaU<eQ<<u$T76VJA=@G_5tKtk~A`(><5|iv2?}?PkCs9ns%ZQg%j)bP-l;N2(%FDd@yx>K&vAa}XKvUaV-?n@Z%ZJ}Z4Kyhurvd>*uhWMqXP8yy?<E||'
    '4R&Cl&A1nhb}`yNC<o|68$;WkM0Qf`fm+IpBQ-izqSAe&O<JtM{<OqEvBHo+9T-p5ny54rV=xD50Ci1wFZz35-NcdljcTaQNYvfd53e7+9sE42;f-(sK|5%{s<2LyHXC93'
    'iO1JL&K-0o&?==Huo~eRDqN?rVfjr6ba{&gQZey7&!mt`ja6CM`Zj6q{Sii9LQ5e8LfVrqw#8JB<6j7N(Owh}wZ*j+o=6j`m8CVRDC8D%MS4nN&f2E>8%7T(@<*%<Fz>Fd'
    'QkXgU%G#ocg+*?H)ZZD@R@|oZG>|LhmZXiPU8`kMF|3pqcS#@il3k*IkTyFe>m3J};VjwG#ID8a4hpdV-MMQ?x>({CNIhjxM-^VgFi%K|+!yGx@M2!zS-kLYF7UIHHKVhP'
    'q_=t(;hqmoATq^ku=19-OQb=29POcmP#m!Lz+UUsFj`v>o?c+y77te?>{2B(?Y=5Cid1h(d}%Xo<a`ky14oQzXQTw)a0SB^@c?=Uy_4Xs#Vy1WDJ{`5h{Sw(1aj^&+*KWg'
    '7tJ7=v2`@#5LO{Lj^L<gdVRQI=H+J{r0#ZU?5*x_(+Ma4{$Fm5Rn>c4WT{7;SCG1q{!EHdA7BmqJqA4><<!(3`j~w7I{G#b{8oI5)pk4$k9yp3(%2|pE&W8*HyjVSnDjp4'
    '5-j+$jOtj4BXw94@M}K-dV(HwvQB$Oh(!(JO~jk!B+ALI<OZI7Gm2a488mZa;v3V}4oe52CKC-LS``ZwOFL(@GH7H<i&%Q&m16wq4bU4?ht$7=we9J60!cF`?pw(Wk{Rv3'
    'm5?OG4bieK-dUD4u0BVXV^;Nl9Eol^1uIpO_0f_^yqr4mEaKUs(vw$Gk4y1d^(@hV-{k}ke9fLic5Ya}WNAs)Ld;{bn4N_^uU7PfW9J?`J~oZ9>HXq3&}T6<rH*lPe#Rd$'
    'm2@zo@baQuw;s{4N2x1GJ?enEbW;2tkBb4m<Rx`IQhu#h#FB`mRF~8T`Jq=2#xNK=wm!sVb=vqhIRPq<pgd9yVyo4b8PJ{r#U!a~G1)q(xxWuJZ;hp+FKr<0j0#Vi?nx)P'
    'xIFD{DuG>0W73qT9mQgT*QTtS^5x^w)O6>7j*9W2;j8$Nc1N8E8?26njo?Om`B+AJZ}JEm>s3s)zFpMU<r5^uq19^z;nCsKME^vZejZ`!TE1Cp;9K9ZuE{fTi6!Hr2Z-s8'
    'Z?Cu1X~%;+XS?WWVJ2(p8wM-u|JiLqJ>rm+yOEwXKER(dlRn{iM3-E@*I<@=pYh9(n`h<e8|3LT;G19PCtlBh^d#|PeBrU3a6HWD<Zm}UO)vf@te$jyl?VM52Yp4h%2yq#'
    '@(BmMSN?sMLx;%8k4qh7wEP*Dq6duMb?J{L)i2^n2RwOy2L4<&k92Xoi`B(&9?_!c<^6mf`FvY^LB@^)`^`GcW+RD4eA!8k2>m>d)e&V~x0Oc6N{BM0)=0U~K6XfAs`CZ$'
    'J!j2ILZK3+@dkPgyM$~ZT0*qsY0+Uun^9@$SJqqVdD0`udZK=W{b5!=?4UTGsv41n%xpJ@cBU<GC?CbPhC0BiRJ4Gwt#i2*Bs6q91#j3Hgwt<~z-daHbAul-Z99xYR415c'
    'uw+M~IYe{vip}B}TBe6pT!$&vwNf3Gs@lS;VkD19J{Mt1t4h3f#*d6YX(E}(58;^i*Tr6wLpoRRp%9qyHq@gMkkpBHkQ_boMrtphIvyy%S5PJ9G0!3KmXe$<IaX_;a}~)X'
    '-VxNJPiDd?gfrU1Jl03DJFx@ZEx9Ig?MNAsvae0F#1LkQiY(FljNF*sUe~7ZCG`3p^`7CI?ztQL9->i(%(oGJfLNM+RNv;`NA&tpMgw%?7<HdMf77Sjy}H3P3;gSupu7Jl'
    'f47Hv-(VW~4?BiI%>')


if __name__ == '__main__':
    main()
