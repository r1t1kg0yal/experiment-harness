# Writing model.yml

`model.yml` describes an economic model: its parameters, stocks, equations, balance sheets and plots. `mky.py`
compiles it to a `.mky` file that opens and runs in Minsky. You never write positions, wires, ports or ids, and the
same `model.yml` always gives the same file.

**This guide and `mky.py` are all you need,** and you never have to open `mky.py`.

| Sections | Read them |
|---|---|
| 1 to 7 | Always: what a model is made of and what it must show. **The core is "Run it, read it, explain it", before section 3** |
| 8 and 9 | Always, if people will look at the canvas |
| 10 | As an example to start from: two complete models |
| 11 to 13 | To look something up: patterns, limits, messages |
| 14 to 16 | Always: a steady start, running the model, and what to check at the end |
| 17 | **Only for `type: discrete`, data or estimated coefficients. Skip it otherwise** |
| 18 | **Only for models of many agents, each with numbers of its own, and for finding settings that match data. Skip it otherwise** |

```
model.yml ──> build() ──> model.mky ──> opens and runs in Minsky
    │          │
    │          └── stops with every reason it finds if the model is wrong
    │
    ├──────> verify() ──> what is wrong, what each variable does, and whether the results are the ones you expect (section 3)
    │
    ├──────> stress() ──> how often those results fail with random settings, and where (section 3)
    │
    ├──────> tipping() ─> the value of a setting at which a result stops holding (section 3)
    │
    ├──────> render() ──> a picture of the canvas, without Minsky (section 9)
    │
    ├──────> fit() ────> the settings that match data, and how sure that makes us of them (section 18)
    │
    └──────> run(), behavior(), sweep(), compare() ──> results as numbers and in words, without Minsky (section 15)
```

## 1. Compiling

```python
import sys
from pathlib import Path
import yaml

sys.path.insert(0, 'path/to/folder')                 # the folder that holds mky.py
import mky

spec = yaml.safe_load(Path('model.yml').read_text(encoding='utf-8'))      # or build the dict directly

report = mky.verify(spec)                            # checks it, runs every scenario, compares with what you expect
for problem in report['errors'] + report['warnings']:
    print(problem)
for x in report['expect']:
    print({True: 'holds', False: 'FAILS', None: 'NOT TESTED'}[x['holds']], x['what'], x['value'], x['wanted'], x['says'], x.get('why') or x.get('error', ''))
for case, did in report['behavior'].items():         # what each variable does: does it make sense, and which loop is behind it?
    for n, x in did.items():
        print(case, n, x['shape'], x.get('first'), x.get('last'), x.get('loop', ''))

if report['ok']:
    Path('model.mky').write_text(mky.build(spec), encoding='utf-8')       # build returns the whole file as text
    Path('model.png').write_bytes(mky.render(spec, result=mky.run(spec)))      # render returns the bytes of a PNG, here with the plots filled in
```

**`verify` does not raise an error when the model is wrong.** It puts the reasons in `report['errors']`, books that do
not balance among them. `ok` is true when there are no errors and no expectation fails. Read two more things: the
`warnings`, and `untested`, which lists claims that were never tested. It must be empty before you say that the model
shows what it claims. Every other function raises `mky.MkyError`, whose text gives every reason.

`mky.py` needs only the standard library and never touches the disk when called this way. PyYAML turns YAML text into a
dict, scipy runs models in continuous time, numpy makes a PNG and everything with agents, and `fit` needs both.

From a terminal, `python mky.py verify model.yml` is the check to run before handing a model over. Without arguments
`mky.py` opens a menu. Section 15 lists every command; each does the same as the function of that name.

### Every function

`spec` is the content of a `model.yml` as a dict, and `mky_text` the content of a `.mky`. The `spec` you pass is never changed.

| Call | Returns | Section |
|---|---|---|
| `check(spec)` | A list of warnings. Quicker than `verify`, because it runs nothing | 13 |
| `verify(spec)` | `{errors, warnings, net_worth, behavior, expect, untested, ok}`, described below | 3 |
| `build(spec, chains=None)` | The `.mky`, as text | 8 |
| `read(mky_text)` | A spec | 1 |
| `edit(mky_text, spec)` | The changed `.mky`, as text | 1 |
| `lower(spec)` | A spec with lags, data, estimates and scenarios written out as plain equations | 1 |
| `run(spec, set=None, until=None, every=None)` | `{'t': [...], 'Y': [...], ...}`: the times, then every parameter, stock and equation | 15 |
| `behavior(spec, set=None, until=None, names=None)` | `{name: {shape, evidence, first, last, low, high, turns}}`: what each variable does | 15 |
| `sweep(spec, vary, measures=None, until=None, every=None, seeds=None, workers=1)` | A list with one dict per case: its settings, then its measures, or `error` | 15 |
| `sweep_curves(rows, vary, name='Sweep')` | What `sweep` returned, as the text of a `.mky` in which Minsky draws it | 15 |
| `plotted(plots, name='Curves', description='')` | The same for any curves of your own | 15 |
| `stress(spec, vary=None, cases=300, only=None, set=None, seed=1, until=None, workers=1)` | A list with one dict per expectation: how often it held and broke, and where | 3 |
| `tipping(spec, vary, claim=1, along=None, set=None, until=None, workers=1)` | A list with one dict per search: the values of a setting at which a claim tips | 3 |
| `fit(spec, free=None, match=None, cases=200, rounds=6, seeds=3, set=None, seed=1, until=None, workers=1)` | `{settings, matches, together, count, failed, cases}`: the settings that match what is known | 18 |
| `distribution(spec, names, at=None, set=None, only=None, until=None)` | `{when: {name: [one number for each agent]}}` | 18 |
| `inequality(values)` | `{mean, ..., gini}`: a distribution in a few numbers | 18 |
| `distribution_curves(found, name='Distribution')` | What `distribution` returned, as the text of a `.mky` in which Minsky draws it | 18 |
| `baseline(spec, steady, free, targets=None, set=None)` | `{values, drift, spec}`: the settings at which a model starts at rest | 14 |
| `compare(spec, scenarios=None, set=None, until=None, every=None)` | `{scenario: what run returns}` | 15 |
| `measure(result, 'min Y')` | One number from what `run` returned | 15 |
| `estimates(spec)` | `{name: {observations, R2, DW, coefficients: {b_1: {value, se, t}}}}` | 17 |
| `loops(spec, strength=False)` | A list of `{loop, kind, drawn, apart}`; with `strength`, also how much each drawn loop matters | 9 |
| `off_loops(spec)` | `{equation: why it is on no loop}` | 9 |
| `choices(spec)` | `{equation: [the equations it can be joined into]}` | 8 |
| `layouts(spec, every=False)` | A list of `{name, trees, longest, chains}` | 8 |
| `render(source, kind='png', scale=1.0, area=None, values=True, result=None, tab=None, view=None, group=None)` | The bytes of a PNG, or the text of an SVG. `source` is a spec or `.mky` text | 9 |

- **`files`:** every function that takes a `spec` also takes `files={'us.csv': text}`, for a model that names CSV files.
- **A `.mky`:** `read` it first. Only `render` takes the text of one as it is.
- **`progress`:** `verify`, `sweep`, `stress`, `tipping`, `fit`, `compare` and `render` take a function of your own, called as `progress(done, total)`.

What `verify` returns:

| Key | Holds |
|---|---|
| `errors` | Why the model cannot be compiled or run, and every table that does not balance. If it does not compile, the other keys stay empty |
| `warnings` | What looks wrong |
| `net_worth` | The opening net worth it worked out, as `{E_B: 5.0}` |
| `behavior` | `{scenario: what behavior returns}`, or `{'the run': ...}` in a model without scenarios (section 15) |
| `expect` | One dict per expectation, described below |
| `untested` | Each expectation that was not tested, and why: the run is too short, its condition is not met, or it is too close to call. They are among the `warnings` too |
| `ok` | True if there are no errors and no expectation fails. `untested` ones do not make it false |

Each dict under `expect` has `says`, `scenario`, `what` was measured, its `value`, what was `wanted`, and whether it `holds`:
`True`, `False`, or `None` if it was not tested. `verdict` says it in words: `supported`, `contradicted`, `too short to tell` or
`no result`. If the run failed, `error` says why. `worst` names the variable that moved most under `steady`, or the one a `behavior`
verdict is about. A `behavior` also has `evidence`, the numbers behind the verdict; `run_to`, the time to run to if it was too short;
and `stopped`, true if the run ended because something grew without limit.

### Changing an existing .mky

```python
spec = mky.read(mky_text)
spec['parameters']['r_L']['default'] = 0.08
mky_text = mky.edit(mky_text, spec)  # everything you did not change stays where it is
```

- **Keep the original `model.yml`.** `edit` accepts it too, and a `.mky` does not hold everything: scenarios come back as ordinary
  equations and a setting, so `run(spec, {'scenario': 1})` works but names and `compare` do not. `expect`, `stress` and some
  choices under `canvas`, such as `views` and what `loops` says, are not in it at all. `ok` then says nothing about the results.
- Tables come back with rows written by hand (section 6), `equity_columns` as a list, `other_columns` for columns that are neither
  asset, liability nor equity, and under their `display_name`. Connections come back under the name `as_drawn`.
- A discrete or estimated model comes back written out, as `type: stepped`: every lag and estimate is an equation of its own, data
  are under a parameter's `series`, and a stock's name means its opening balance. `mky.lower(spec, files)` shows the same form.
- `read` lists what this format cannot express under `unsupported`. `edit` leaves those parts of the file alone; `build` would lose them.
- `read` also reports a stock that nothing changes, which stops the model in Minsky and is usually a misspelled name. Use the right
  name in every formula, delete the wrong one and call `edit`.

## 2. A small model

The Goodwin cycle: employment pushes up the wage share, which squeezes profit and investment. Section 10 has models with balance sheets.

```yaml
name: Goodwin cycle
type: continuous

parameters:
  v:       {default: 3, range: [1, 6], description: Capital to output ratio}
  delta:   {default: 0.05, range: [0, 0.2], description: Depreciation}
  alpha:   {default: 0.02, range: [0, 0.1], description: Productivity growth}
  beta:    {default: 0.01, range: [0, 0.1], description: Population growth}
  slope:   {default: 0.5, range: [0, 2], description: Wage response to employment}
  target:  {default: 0.9, range: [0.5, 1], description: Employment rate with steady wages}

state_variables:
  omega:  {initial: 0.75, description: Wage share}
  lambda: {initial: 0.88, description: Employment rate}

equations:
  pi_s:   {formula: 1 - omega, description: Profit share}
  g:      {formula: pi_s / v - delta, description: Growth of capital and output}
  g_wage: {formula: alpha + slope * (lambda - target), description: Real wage growth}

derivatives:
  - {state_for: omega,  formula: omega * (g_wage - alpha)}
  - {state_for: lambda, formula: lambda * (g - alpha - beta)}

minsky_plots:
  widgets:
    - title: Wage share and employment
      ports: {y_left: [{variable: omega, label: Wage share}, {variable: lambda, label: Employment}]}
    - title: The cycle
      ports: {y_left: [{variable: omega, label: Wage share}], x: lambda}

simulation: {tmax: 200}
```

| | `continuous` | `discrete` |
|---|---|---|
| Time | Flows without a break | Moves one period at a time |
| A flow | An amount per year | An amount per period |
| The past | Through stocks that adjust gradually | Lags: `C(-1)` is last period's `C` |
| Use it for | Cycles, growth, adjustment | Textbook models written with lags, and estimated models |

Every model is made of three kinds of variable. Each name is defined once, in one section.

| Kind | Section | What it is | In Minsky |
|---|---|---|---|
| Parameter | `parameters` | A fixed number the user can change with a slider | Parameter |
| Stock | `state_variables` | Accumulates over time; has an opening value | Integral, or a Godley column |
| Flow | `equations` | Calculated at every instant from the others | Flow variable |

A stock changes in exactly one of two ways:

- **It is a column in a Godley table.** The payments through it are its rate of change (section 6). Do not write a derivative for it.
- **It is not in any table.** Give it an entry in `derivatives`.

## Decide before you write

The format accepts a wrong model as readily as a right one. These six decisions settle most of what a model will say. Make them
first, and put those a reader could dispute in `description` or `notes`.

```
question ──→ time ──→ delays ──→ where each stock goes ──→ what gives way ──→ how it could be wrong
```

### 1. The question, and what would answer it

Write one sentence that the model could show to be false, such as "a higher policy rate lowers inflation". Name the variable that
shows it and over how many years. Leave out every sector, asset and price the answer does not depend on. If two people disagree, write
down what each expects to see: the model is finished when it says under what conditions each is right.

### 2. Continuous or discrete time

**Use `continuous` unless you have a reason not to.** People pay, borrow and set prices at different times and speeds, and data that come
once a quarter do not mean that people act once a quarter.

| Use `discrete` for | Because |
|---|---|
| Repeating a published model written with lags | Its results depend on its periods |
| Equations estimated on data with lags | The coefficients belong to that frequency |
| Things that do happen together on a date | Such as an annual budget or a yearly wage round |

In a discrete model **the length of the period is an assumption about behavior:** `H(-1)` says that nobody reacts to a change until the
next period. Never change the length without converting the coefficients: spending 40% of wealth in a year is 1 - 0.6^(1/4) = 12% in a quarter.

### 3. Delays

Give each process its own delay, in units of time, with a name such as `tau_price`.

| What happens | Write |
|---|---|
| A stock is drawn down: spending, repaying, scrapping | A flow `S / tau`. It fades as the stock empties, so the stock cannot go below 0. A constant outflow can |
| People see or react to something gradually | A stock that follows it: `{state_for: x_seen, formula: (x - x_seen) / tau}` |
| Nothing at first, then most of it at once: building, delivery | Two or three such stocks in a row, sharing the total delay |

- After `tau`, 63% of a change has come through; after three times `tau`, 95%. It is an average delay and not a date.
- One stock reacts at once: 28% is through after a third of `tau`. Three in a row, each with a third of the delay, let only 8% through by then.
- Prefer `S / tau` to `rate * S`: "10 years to repay" can be checked against life and 0.1 cannot.
- **Spending `Dep / tau` fixes how fast money turns over:** `1 / tau` is its velocity. If the question is about velocity, saving or
  hoarding, `tau` must respond to something.
- Spending what comes in, `Cons: Wages`, and spending out of what is held, `Cons: Dep_H / tau`, are different theories. The first has no
  buffer, so it never runs short and never saves.
- If you add a delay only to break an algebraic loop, halve and double it. The conclusion should not move.

### 4. Where each stock goes

```
Does somebody owe it, or does it change through a payment?
├─ yes ─→ a column in two tables: deposits, loans, bonds, reserves
└─ no ──→ Is it something owned, valued in money?
          ├─ yes ─→ a column in its owner's table only: machines, houses, inventories
          └─ no ──→ derivatives, outside the tables: price level, expected inflation, employment, productivity,
                    quantities of goods, and anything seen or reacted to with a delay
```

- **Tables hold money amounts.** Keep quantities and prices outside, and let them meet in the payment: `Cons: P * c`.
- A change in the price of something owned is no payment. Give it a line of its own with `changes` (section 6).
- A ratio, a rate or a flow is not a stock. Calculate it in `equations`, unless people react to it with a delay.
- If money leaves a table and you cannot say who gets it, a sector is missing.

### 5. What gives way

Balanced books allow many economies. What you hold fixed and what you let adjust chooses between them:

| When | It can be taken up by |
|---|---|
| Spending exceeds what is produced | Output, prices, inventories, or some buyers going without |
| A sector spends more than it receives | Its deposits, new borrowing, sales of what it owns, or less spending |
| Claims on income add up to more than income | Prices, profits, or the wages of whoever is weaker |

For each, name the one that adjusts and what stops it. A model in which prices rise freely and nothing reacts will show inflation, and one
with a fixed turnover of money will not. **In both cases the answer was put in, not found.** To find out instead:

1. Look for the equation in which the two sides of the question differ, and for a second condition that neither side mentions, such as how
   fully spending follows expected prices.
2. Write each side's version, and choose between them with `Switch` (section 5) or a parameter that runs from one to the other.
3. Keep everything else the same, and report where the answer changes.

### 6. How it could be wrong

Write the claims under `expect` (section 3) before you tune anything. Include cases whose answer you know without the model: with the shock
at 0 nothing moves, with no lending the stock of money does not grow. Then try to break them with `stress`, which draws settings from the whole
range you find believable:

```python
for x in mky.stress(spec, {'r_L': (0.01, 0.12), 'tau_repay': (3, 25), 'omega': (0.5, 0.75)}):
    print(x['held'], 'held,', x['broken'], 'broke,', x['unsolved'], 'had no result:', x['says'] or x['what'])
```

- If some cases break a claim, look at what separates them. That is the condition the claim needs, and often the most useful result.
- If none do, it held in those cases and ranges, which is no proof. Say how many cases and which ranges, and how many had no result.
- Run it again with a longer `until`. Some claims only need more time.
- Balanced books rule out money from nowhere. They do not make the behavior true.

## Run it, read it, explain it

**A model that compiles and balances has shown nothing yet.** What it says is in its paths. Run it after every change, and explain what you see
before you make the next one:

```
predict ──→ run ──→ read ──→ explain ──→ does it make sense? ──→ yes: claim it under expect, and go on
   ↑                                              │
   └───── correct the model, or what you ─────────┘ no
          thought it would do
```

1. **Predict.** `mky.loops(spec)` lists what reinforces and what balances. Before you run, write down what each main variable should do, and which
   loop should win.
2. **Run** every scenario, then other settings. `verify` does the first and `behavior` the second:

   ```python
   for case, did in mky.verify(spec)['behavior'].items():
       for n, x in did.items():
           print(case, n, x['shape'], x.get('first'), x.get('last'), x['evidence'], x.get('loop', ''))

   for r in (0.01, 0.05, 0.1, 0.15):                       # where does the behavior change?
       x = mky.behavior(spec, {'r_L': r})['debt_ratio']
       print(r, x['shape'], x['last'], x['turns'][:4])     # turns: each high and low, as (time, value)
   ```

3. **Read** the paths and not only where they end: the order in which things turn, how large each move is, and how long it takes.
4. **Explain** each behavior by a loop, then test that explanation: set the parameter that drives the loop to 0 and run again. If the behavior is still
   there, something else causes it.
5. **Tell the user** what each main variable does, which loop is behind it and whether that makes sense, also where it does not: "Debt runs away
   because higher yields raise the interest bill. With that response at 0 it settles. Nothing in the model stops it, where in life there would be a default."

| You see | Ask |
|---|---|
| `runs away` | Which reinforcing loop feeds it? What would stop it in life, such as default, a limit on lending or a change of policy, and is that missing? |
| `growing swings` | Which loop overshoots, and which delay makes it? What would bound the swings, such as full employment or prices that cannot fall below 0? |
| `steady swings` | Does it last over three times the length? Is it the model's own cycle, or does something outside push it? |
| `settles`, `overshoots`, `shrinking swings` | Which balancing loop wins? Is the resting place the one you expect, and can it exist, such as employment below 1? |
| `steady growth` | Does everything grow at the rate you put in? Do ratios such as debt to output stay put? |
| `at rest` | Is that the baseline you meant, or is the shock off or a loop cut by a switch? |
| `too short to tell` | Run it to the time under `run_to` |
| A share above 1, or a price, a stock of goods or a bank's capital below 0 | Which equation lets it, and what would people do before it came to that? |
| The opposite of what you predicted | Is a sign wrong, or is the model right and your reasoning wrong? Follow the loop one step at a time |

- **An explosion or a cycle is no mistake in itself, and a calm path is no proof.** Both need a reason. Do not tune one away before you have it.
- **A run can stop just before it goes wrong.** Try two or three times the length. If the model is only meant for the first 20 years, say so.
- `verify` warns about whatever runs away or swings wider and wider in a scenario for which no `behavior` under `expect` says so. It leaves out
  swings that are too small to see, and those that grow only because the level does, as prices do in a growing economy. For a cycle in such an
  economy, plot and claim the ratio, such as price to income.
- **The numbers are those of Minsky.** With `order: 4`, Minsky uses a Runge-Kutta method that chooses its own steps, up to `step_max`, and allows an error
  of 1% (`rtol`). `run` solves the same equations more strictly. Along the whole path of every stock in ten models the two were at most 1% of its size apart,
  and 0.001% once `rtol` and `atol` were 1e-8 in Minsky. So do not write a solver of your own to copy Minsky's steps. If a path in Minsky looks
  different, lower `rtol` and `atol` under `simulation`.

## 3. Sections

Only `name` and `type` are expected in every model. The order of sections decides only the order in which things are drawn.

### About the model

```yaml
name: Credit economy
type: continuous
description: Lending creates deposits; a credit slowdown at year 20 cuts output.
author: Macro research
version: "1.0"
date: "2026-01-15"
reference: Godley and Lavoie (2007), Monetary Economics
category: Stock-flow consistent
metadata:                            # any other facts, one line of text each
  calibration: Stylised, annual
  status: Draft
```

`name`, `author` and `description` fill Minsky's own fields. The rest is kept as `key: value` lines under the description. The name and a
line with the author, version and date head the canvas.

### parameters

```yaml
parameters:
  alpha:
    default: 0.6                     # required
    range: [0, 1]                    # slider limits; default is 0 to twice the value
    unit: 1/year                     # optional
    category: Households             # optional
    source: National accounts        # optional: where the number comes from
    short_description: Propensity to consume       # its name in legends, on hover and in what is written on loops
    description: Share of income spent each year   # what it means, on hover and when the item is opened
```

### state_variables

```yaml
state_variables:
  K: {initial: 300, unit: $, description: Capital stock}
  L: {initial: L_0}                  # a parameter's name also works
```

`initial` is a number, the name of one parameter, `data` for the last observed value before the start, or a formula of parameters and of other
stocks' initial values, such as `L_0 + B_0` or `-B`. Without it the stock starts at 0. **Leave it out for the net worth of a Godley
table,** which is worked out from the rest of the table.

Use a formula for stocks that must open together, such as deposits that match loans. Then `run`, `sweep`, `expect`, `stress` and `baseline`
can change `L_0` alone and the others follow; one that you set yourself keeps your value. Minsky cannot do this: moving the slider of `L_0`
there moves only stocks whose `initial` is `L_0` itself. `check` warns if such a parameter is under `controls`.

`unit`, `category`, `source`, `short_description` and `description` work on every parameter, stock and equation. **Hovering** over anything in
Minsky shows them:

```
┌─────────────────────────────────────────┐
│ Loan rate: Interest rate on loans       │   short_description: description
│ d r_L / dt = (r_P + spread - r_L) / tau │   and, on an integral, how the stock changes
└─────────────────────────────────────────┘
```

- **Give every parameter, stock and equation both descriptions.** A parameter needs them most: on the canvas it is only a symbol and a number.
- A Godley table and a plot show their `description`.
- `hover: "Any text"` on any of these is shown instead. If it hides the `short_description`, the help text keeps that on a line that starts
  with `Called:`, so that `read` can find it. `Called: -` means there is none.
- `x^2` is raised and `_` is shown as it is. In a text with a LaTeX command, such as `\omega`, a letter after `_` is lowered.
- A variable listed under `markers` shows only its `short_description`, because Minsky uses its hover text as its name in the legend.
- Minsky 3.32 and later show nothing when you hover over a tab. The dashboard on the canvas does show it.

**The compiler checks units by itself.** It starts from the units you give and from the tables, whose columns are money (`$`) and whose payments
are money per unit of time, and works out the rest. It warns when two things that are added, compared or set equal cannot have the same unit, and
when a parameter has to undo an amount of money:

```
r_L: r_P + spread * Loans      spread works out in 1/$ year: the interest rate would rise with the size of
                               the economy. Write spread * debt_ratio
Y: Cons + Inv + K              Cons is in $/year, but K is in $: a flow plus a stock
```

A missing unit is no error; the check only knows less. Give those of rates (`1/year`), times (`year`) and pure numbers (`share`, `ratio`,
`percent` or `index`). Write units as `$/year` or `kg m^2/s`: words separated by spaces, `^` for powers, and at most one `/`. A number typed
into a formula can have any unit, except that `1` in a sum is a pure number. Discrete models are checked for money but not for time.

**Minsky's own unit check is off by default.** `check_units: true` under `simulation` turns it on. One missing or inconsistent unit then shows an
error, though the model still runs. Plain numbers have no unit there, so `t - 5` fails but `t - t_shock` with `t_shock` in years passes. Leave it
off in discrete models and in models with scenarios.

### equations

```yaml
equations:
  Y: {formula: K / v, description: Output}
  C: alpha * Y                       # short form, when there is nothing else to say
```

Break long formulas into named steps, short enough to read in one line, and give each a description: every equation is written out on the
canvas with its `description` under it. Named steps also give feedback loops more to run through (section 9).

### derivatives

```yaml
derivatives:
  - {state_for: K, formula: I - delta * K}
```

`state_for` names the stock; `formula` is its change per unit of time, or per period in a discrete model.

### simulation

```yaml
simulation:
  t0: 0              # start time
  tmax: 100          # stop time; default is never
  time_unit: year
  step_max: 0.01     # largest step
  step_min: 0        # smallest step
  n_steps: 1         # steps between screen updates
  rtol: 0.01         # relative tolerance
  atol: 0.001        # absolute tolerance
  order: 4           # 1, 2 or 4
  implicit: false    # true for stiff models
  check_units: false # true makes Minsky check units; see state_variables above
```

The values shown are the defaults, apart from `tmax` and `time_unit`. **Always give `tmax`, unless data set it.** A discrete model uses only
`t0`, `tmax` and `time_unit`. Order 1 needs `implicit: true`; without it Minsky adds each flow once per step, which is what `type: discrete` is for.

**Let Play run for 30 seconds to a minute**, so the user can think through each behavior as it appears: set `tmax` in the hundreds, not at 10 or 20, or lower `step_max` if a run that long would squeeze the main event into a corner of the plots.

**A model that runs away needs a shorter run.** Beside a blowup Minsky's steps shrink to almost nothing and Play seems to hang. `run` says at what time that
is: end `tmax` a little before it, and lower `step_max` to make up for the length. Long runs of such a model are also slow to calculate, so in claims
give an `until` only as long as it takes to tell.

### notes

```yaml
notes:
  - Calibrated to annual data.       # each one is a text box at the top of the canvas
```

The model's `name` is also shown there, and its `description` opens the Start here panel. Use `notes` for what neither says.

### scenarios

Named versions of the model, chosen with one setting. Each changes one parameter or several, for the whole run or for a period of it:

```yaml
scenarios:
  baseline: {}                                       # the first one is the model as written
  rate rise: {r_bar: r_bar + 0.03, from: 5}          # from year 5 on
  credit crunch: {crunch: 0.15, from: 5, until: 8, description: "Banks fund 15% less for three years"}
  crunch with rate cuts: {crunch: 0.15, rule: 1, from: 5, until: 8}
```

The compiler writes the switches. The canvas gets a setting called `scenario`, first under Main settings, and a last section, Scenarios, that
says what each one does and shows how:

```
scenario ─┬─→ scenario_from ──┬─→ scenario_now ──┬──→ r_bar ───→ the rest of the model,
 (slider) └─→ scenario_until ─┘   0 outside      ├──→ crunch ──→ which you write as if there
                 │                those dates    └──→ rule ────→ were no scenarios
                 └─→ dashed lines in the plots
```

- A scenario sets parameters. To change an equation or a stock, give it a parameter to depend on. To change behavior and not only a number,
  set the parameter of a `Switch` (section 5), as `rule` does above.
- A value is a number or a formula of parameters and `t`, in which every name means its baseline value. So `r_bar + 0.03` is 3 points above the
  baseline, and `"r_bar + 0.03 * Min(Max(t - 5, 0) / 2, 1)"` climbs there over two years from year 5.
- `from` and `until` are optional: a time, or a parameter if the reader should be able to move it. The scenario holds from the first up to, but
  not including, the second. All its changes share them. If one must end sooner, write that into its value.
- Every plot against time gets a dashed grey line where the chosen scenario starts and one where it ends (section 7).
- The file opens on the first scenario. If nothing happens in that one, whoever presses Play sees flat lines: `opens_with: rate rise` under
  `canvas` makes the file open on another. `run`, `verify` and the rest are not affected.
- A parameter that scenarios change is shown as calculated, and its slider in Minsky is called `r_bar_base`: it sets the baseline. In your file
  and in every call it stays `r_bar`. Setting it in `run`, `sweep`, `expect` or `stress` sets the baseline, so a scenario that gives `r_bar` a
  value of its own is not affected. If the reader should be able to move that value, let the scenario read a second parameter, `cut: cut_size`.
- A parameter that gives a stock its opening value cannot be changed by a scenario, because a stock opens before anything acts on it.
  Give the change a parameter of its own. If mortgages open at `ltv * Value`, keep `ltv` for that, add `ltv_cut` with default 0, write
  `(ltv - ltv_cut) * Value` in the equations, and let the scenario set `ltv_cut: 0.2`.
- The names `scenario`, `scenario_now`, `scenario_from` and `scenario_until` are taken, and so are `from`, `until` and `description`.

Section 15 shows how to run scenarios side by side. Section 10 ends with a complete model that has four.

### expect

The results the model must show. Write them when you decide what the model is for, before you tune it:

```yaml
expect:
  - {scenario: baseline, steady: [Y, debt_ratio], says: Nothing moves until something happens}
  - {scenario: credit crunch, measure: min Y, between: [93, 95], says: Output falls about 6%}
  - {scenario: credit crunch, measure: last Y, minus: baseline, above: -1, says: Output comes back}
  - {measure: change debt_ratio, set: {hike: 0.05}, until: 40, below: 0, says: A larger hike cuts debt}
  - {scenario: credit crunch, behavior: {Y: settles}, until: 72, says: "Output comes to rest again, with no lasting cycle"}
```

`mky.verify(spec)` runs them, and `python mky.py verify model.yml` prints them and fails if one does not hold:

```
holds  baseline: steady Y, debt_ratio is 0, wanted within 0.001  (Nothing moves until something happens)
FAILS  credit crunch: min Y is 96.1, wanted between 93 and 95  (Output falls about 6%)
```

| Key | Meaning |
|---|---|
| `measure` | One number from the run, such as `min Y` or `at 30 Loans`, or from part of it: `swing Y from 60`. Section 15 lists them |
| `above`, `below`, `between` | What it must be. Use one |
| `minus` | A scenario whose value of the same measure is taken off: `max Y, minus: boom` is how much higher or lower the peak is than in the boom. `set` applies to both runs, unless both are the same scenario: then the difference is what the settings do |
| `margin` | How near to the limit counts as about the same. `below: 0, margin: 0.5` holds under -0.5, fails over 0.5, and in between it is too close to call |
| `steady` | In place of `measure`: variables that must stay where they open |
| `within` | With `steady`: the largest move allowed, as a share of the opening value; 0.001 if left out |
| `behavior` | In place of `measure`: variables and the shape each of them takes, described below |
| `from` | With `behavior`: the time to judge from, a number or a parameter. For a `measure` it goes into the text: `max Y from 60` |
| `when` | A condition: the claim is judged only where it holds, described below |
| `scenario`, `set`, `until` | The run to look at: a scenario, settings to change and a stop time. The first scenario and the model's own `tmax` if left out |
| `says` | The claim in words. Write the one your description or `start_here` makes |

- Expect the direction and rough size that the argument needs, not the exact number of today. Then the model can be recalibrated, and an
  expectation that fails means the story has changed.
- With `minus`, `min Y` compares the two lowest points, whenever they come. If the baseline grows, measure a ratio such as `Y / Y_trend`, or a
  fixed date such as `at 25 Y`.
- **A policy often causes a slump before it calms anything.** Claim the two apart: `min gap` for the slump, and `swing gap from 60, minus: baseline`
  for how calm things are later.
- `verify` also runs every scenario and warns about each account that opens at 0 or more and falls below it, such as deposits that run out.

### Claims with a condition

Many claims are about some cases only: a rescue works **where there is something to rescue**. Write that part under `when`, which takes
`measure`, `steady` or `behavior` with the keys that go with them:

```yaml
expect:
  - scenario: rescue
    measure: max r_avg
    minus: long scare
    below: 0
    margin: 0.005
    when: {scenario: long scare, measure: max r_avg, above: 0.1}
    says: Where the scare ends in a crisis, the rescue keeps the interest rate lower
```

- `scenario`, `set` and `until` are those of the claim if `when` does not give its own.
- **Where the condition is not met, the claim counts for neither side.** If that is so at the model's own values, `verify` says `NOT TESTED`:
  test it with `stress`, or give it settings under `set` at which the condition holds.
- **To compare two policies, name one as `scenario` and the other in `minus`.** Both then run with the same settings in each case, and a
  `margin` keeps a tie from counting as a win.
- **Measure the variable that runs away,** and its `max` rather than its `last`. In a debt crisis that can be the interest rate, while the run
  stops before the debt ratio has moved much. Then `last b_Y` has no result in just the cases the claim is about.
- Choose the condition from the argument, before you see which cases break. One added to remove the broken cases proves nothing.

### How a variable behaves

`behavior` says what a variable does in the long run, such as `behavior: {emp: growing swings}`. A loop that is drawn need not make a cycle. If you
say that it does, claim it here.

| Ends up | Shape | What the path shows |
|---|---|---|
| At rest | `settles` | Any of the three below, or no movement at all |
| | `settles straight` | Comes to rest without passing its resting place |
| | `overshoots` | Passes it once, then comes back to it |
| | `shrinking swings` | Passes it more than once, or each swing is smaller than the last |
| Within limits, never at rest | `steady swings` | Swings of the same size, or a pattern that repeats |
| | `irregular` | At least 20 swings of uneven size, with no pattern that repeats |
| Beyond every limit | `steady growth` | Rises or falls at an even speed or by an even percentage, maybe with swings round that |
| | `runs away` | Its rate of growth rises as it grows, or the run stops because it grows without limit |
| | `growing swings` | Each swing is larger than the last |

`verify` prints the numbers behind each verdict:

```
holds   behavior of emp is growing swings, wanted growing swings  (Each round of the cycle is larger than the last)
         emp makes 9 swings, the last 5 each about 14.1% larger than the one before
FAILS   behavior of emp is growing swings, wanted settles
         emp makes 9 swings, the last 5 each about 14.1% larger than the one before
NOT TESTED behavior of emp is too short to tell, wanted growing swings
         too short to tell: by t = 15, emp has turned only twice. Run to about t = 31: write until: 31 in this entry
```

- **`NOT TESTED` is not a pass.** Give the entry the `until` it names, and run `verify` again. It can ask for more than once.
- **Say which variable.** In an economy that grows, output has `steady growth` while the debt ratio `settles`. The same crisis can be `runs away`
  for the interest rate and not for debt.
- A path is judged from the start of the run. With a scenario, it is judged from when that ends, or from when it starts if it does not end
  during the run. `from` sets another time.
- **A growth rate that stays the same is `steady growth`,** however high. `runs away` needs a rate that rises.
- `runs away` also holds if the run stops because that variable grew without limit. The stop is then a warning and not an error. A path that
  swings wider until it blows up counts as both `growing swings` and `runs away`.
- A change of less than 1% of the whole movement is not a swing, and what is still to come may be 5% of it when a path counts as at rest.
- A verdict is about the run it saw. A path can look settled and break away later, and swings can grow until something collapses, so try the claim
  at two or three times the length. A cycle of two variables without a delay or a limit sits on a knife edge: a small change turns it.
- A discrete model with cycles of three or four periods needs many of them, because its true peaks fall between two periods.

### Trying to break what you expect

`stress` tests each expectation at many settings, drawn at random and evenly between the two ends you give. Ranges you find believable are part
of the argument, so keep them in the model, next to `expect`:

```yaml
stress: {r_L: [0.01, 0.12], omega: [0.5, 0.75]}      # parameters or opening stocks, each with its lowest and highest value
```

`mky.stress(spec)` and `python mky.py stress model.yml` use them. Ranges given in the call or with `--vary` replace all of them:

```python
found = mky.stress(spec, {'r_L': (0.01, 0.12), 'omega': (0.5, 0.75)}, cases=200)
```

    python mky.py stress model.yml --vary r_L=0.01:0.12 omega=0.5:0.75 --cases 200 -o cases.csv

It returns one dict per expectation:

| Key | Holds |
|---|---|
| `number`, `says`, `scenario`, `what`, `wanted` | Which expectation it is, counted from 1 in the order of `expect`, and what it asks for |
| `held`, `broken` | How many cases went each way |
| `untested`, `close`, `aside`, `unsolved` | How many count for neither side: too short to tell a behavior, within the `margin`, `when` not met, and no solution or no value that settles it |
| `spread` | The lowest, middle and highest value of the measure where the claim was judged. `inf` or `-inf` is a run that grew without limit. `None` for a `behavior` |
| `closest` | The broken case closest to the model's own values, or `None` |
| `separates` | `{setting: {apart, broken, held}}`, the setting that best tells broken cases from the others first. `apart` is 1 if a single limit on it separates them completely and near 0 if it makes no difference. `broken` and `held` give the lowest, middle and highest value in each group |
| `tips` | `{setting: {held, broken}}`: two values close together, or on either side of the `margin`, between which the claim tips with everything else at the model's own values. Worked out for the three settings that separate best, if they tip it alone |
| `cases` | Every case: its `settings`, then its `value` and whether it `holds`, with `why` if that is `None`, or an `error` |

- **Choose which to test** with `only=[2, 5]`. A `steady` baseline or an exact number breaks as soon as the settings move. Claims that give a
  direction or a limit are the ones worth testing.
- **What an expectation sets itself stays as it is,** and so does what its scenario changes. `set={'rule': 1}` keeps another setting fixed: to
  compare versions behind a `Switch`, run `stress` once for each. `until` applies to expectations that give none.
- **A run that grows without limit counts where it settles the matter.** `last b_Y, below: 2` is broken once `b_Y` has run away, and
  `last b_Y, minus: no rescue, below: 0` holds if only the run without the rescue does so. If it settles nothing, the case has no result.
- With few broken or few held cases, a setting can look `apart` by chance. Draw more, or use another `seed`.
- **It can take minutes,** most of all with a long `until`: start with 50 cases. `workers=8` shares the work among eight processes, with the
  same numbers. Give as many as the machine has cores to spare, and leave it out in
  a sandbox that does not let a script start processes.

### Finding where a result tips

`tipping` finds the value of a setting at which a claim stops holding, such as how long a scare must last to become a crisis. `along` repeats the search
for other values of a second setting:

```python
found = mky.tipping(spec, {'len_scare': (0.5, 12)}, {'scenario': 'scare', 'behavior': {'b_Y': 'runs away'}}, along={'b_0': [0.7, 0.8, 0.9]}, until=200)
found[0]      # {'setting': 'len_scare', 'along': {'b_0': 0.7}, 'tips': [{'held': 8.961, 'broken': 8.9607, 'lasts': True}], 'seen': [(0.5, False), ...]}
```

    python mky.py tipping model.yml --claim 2 --vary len_scare=0.5:12 --along b_0=0.7:0.9:3 --until 200

The claim is an entry as under `expect`, or the number of one that is there. It returns one dict per search:

| Key | Holds |
|---|---|
| `setting`, `along` | What was searched, and the values of the other settings |
| `tips` | Each `{held, broken, lasts}`: two values close together between which the claim tips. Empty if it never does |
| `seen` | The nine evenly spaced values tried first, each with whether the claim held, `None` if it could not be told |

- **`lasts` is False if the run is too short to place the tip.** Close to one everything is slow, and a path that will come back can still look as if it
  runs away. Each behavior is therefore judged again with a run four times as long, which must give the same tip to a thousandth of the range. Give a longer `until`, in the claim if it has one, until `lasts` is True.
- Two tips closer together than an eighth of the range can be missed. Narrow the range to look more closely.
- Report the tip with what it depends on: "a scare of over 5.1 years, or 2.2 if debt starts at 0.9".

## 4. Names

- Letters, digits and `_`, not starting with a digit. Names are case sensitive.
- `t` and `time` mean simulation time, and `pi`, `euler`, `zero`, `one` and `inf` are constants, unless you define them. A profit share
  called `pi` is fine if you define it; if you forget to, the formula silently uses 3.14159.
- The first underscore starts a subscript, and Greek words become letters: `r_L` is r with subscript L, `lambda_S` the letter lambda with
  subscript S, `w_real_0` w with subscript real_0.
- To show something else, set `minsky_name` on the variable. It can contain spaces and `^` for superscripts: `minsky_name: "Bond_T^B"`.
  Formulas still use the plain name.

The compiler makes some names of its own and stops if you have used one:

| Made for | Names, for a variable `Y`, estimate `cons` or coefficient `b_1` |
|---|---|
| Lags and closing balances | `Y_lag1`, `Y_lag2`, `Y_end` |
| Data | `Y_obs`, `Y_data` |
| Equations that depend on each other in a discrete model | `Y_gap`, `Y_at0`, `C_per_Y`, and names that start with `Y_1`, `Y_2`, `Y_3` or `Y_4` |
| Estimates | `cons_R2`, `cons_DW`, `cons_n`, `cons_residual`, other names that start with `cons_`, `b_1_se`, `b_1_t`, `use_residuals` |
| Scenarios | `scenario`, `scenario_now`, `scenario_from`, `scenario_until`, `r_bar_base` |

So call the data for `Y` something like `Y_actual`, not `Y_data`.

## 5. Formulas

| Write | For |
|---|---|
| `+ - * /`, `( )`, `x**2` or `x^2` | Arithmetic and powers |
| `< <= > >= == !=`, `and` `or` `not` | Comparisons and logic; the result is 1 or 0 |
| `Min(a, b, ...)` `Max(a, b, ...)` | Smallest, largest |
| `Piecewise((value, condition), ..., (otherwise, True))` | The first condition that holds. Must end with `True` |
| `Switch(setting, a, b, c, ...)` | Choosing by a number: `a` at 0, `b` at 1, `c` at 2 |
| `exp(x)` `ln(x)` `sqrt(x)` `abs(x)` `floor(x)` | The usual functions |
| `log(x)` `log(x, 10)` | Natural log; log to a given base |
| `sin cos tan asin acos atan sinh cosh tanh` | Trigonometry, in radians |
| `frac(x)` `fact(x)` `Gamma(x)` | Part after the decimal point, factorial, gamma function |
| `Diff(x)` | Rate of change of x; continuous time only |
| `t` | Current time |
| `x(-1)` `x(-2)` | x one or two periods earlier; discrete only |
| `d(x)` `dlog(x)` | Change in x, and in its log, since last period; discrete only |
| `observed(x)` `fitted(name)` | The data for x, and what an estimated equation gives, in the current period (section 17) |

SymPy's names work too: `Abs`, `And`, `Or`, `Not`, `Eq`, `Ne`, `Lt`, `Le`, `Gt`, `Ge`. Minsky's array functions, such as `gather` or
`runningSum`, can turn up in a file you `read`. Leave them as they are, and do not write them yourself.

```yaml
equations:
  tax_rate: {formula: "Piecewise((0.2, t < 10), (0.3, True))"}
  phillips: {formula: "Piecewise((0, u > 0.1), (0.02 * (0.1 - u), True))"}
```

### Functions

A formula that several equations share is written once, under `functions`, and called by name:

```yaml
functions:
  response:
    inputs: [x, x_n, slope]
    formula: slope * (x - x_n)
    description: Rises in a straight line as x goes above its normal value
equations:
  g_w: {formula: "g_a + response(emp, emp_n, phi)", short_description: Wage growth}
  inv_share: {formula: "k_0 + response(pi_s, pi_n, k_1)", short_description: Investment share}
```

Each call is written out with its own inputs, so the canvas and `read` show the full formula. An input can be a name, a number or a formula.
A function can call another, and use names of the model. Its own name must not be that of a variable or a built-in function.

### Conditions and switches

**Use `Switch` to let the reader choose between versions of a model**, such as policy rules, with one setting:

```yaml
parameters:
  rule: {default: 1, description: "0 fixed rate, 1 responds to inflation, 2 also to jobs"}
equations:
  r_P: {formula: "Switch(rule, r_fixed, r_infl, r_both)", description: Policy rate}
```

- For named cases that change several things at once, or that start and end at a date, write `scenarios` (section 3).
- The slider of a parameter that only chooses moves by whole numbers. Say in its `description` what each number means, list it under
  `canvas.controls`, and compare the cases with `sweep`. The setting is rounded down, and outside the cases it gives the first or the last.
- A number works as a condition too, and holds from 1 up: `Piecewise((a, use_rule), (b, True))` is the same as `Switch(use_rule, b, a)`.
  Inside `and`, `or` and `not` it holds above 0.5.
- **Minsky works out every case, also those not chosen, and one without a value spoils the result.** `Piecewise((a / b, b > 0), (0, True))` works,
  because the division is inside the case and the condition is about `b`: the compiler then keeps `b` from being 0 there. If the division has an
  equation of its own, or the condition is about something else, write `a / Max(b, 0.0001)`.
- In continuous time do not use `==` on anything that moves: write `t >= 5 and t < 6`. With parameters, or in a discrete model, it is fine.

### Quoting

**Put a formula in double quotes whenever it contains a comma**, and always inside `{ }`: YAML cuts `{formula: Max(a, b)}` off at the comma. The
same goes for any text with a comma inside `{ }`, for text with a colon followed by a space, for anything with `{ }` in it and for a bare `"-"`.
Quotes are never wrong. Avoid `yes`, `no`, `on`, `off`, `true` and `false` as names: YAML turns them into booleans.

### Repeating equations

`for_each` writes anything containing the tag once per label:

```yaml
for_each: {c: [DEU, FRA]}

equations:
  "Y_{c}": {formula: "C_{c} + G_{c}", description: "Output, {c}"}
  Y_all: Y_DEU + Y_FRA
```

It works in every section, also in tables, rows, plots and lists of names. Each country or sector gets its own equations and table, because
Minsky's tables hold single numbers.

**`Sum(q, ...)` adds up over the labels of `q`, and `{label: value}` gives each label a value of its own:**

```yaml
for_each: {q: [low, middle, top]}

parameters:
  "c_{q}": {default: {low: 0.95, middle: 0.85, top: 0.6}, short_description: "Spending share, {q}"}
equations:
  Cons: {formula: "Sum(q, C_{q})", description: Spending of all classes}
  "share_{q}": {formula: "W_{q} / Sum(q, W_{q})", description: "Share of all wealth, {q}"}
```

- The first thing in `Sum` is the name from `for_each`. What follows can be any formula with its tag in it, such as `Sum(q, r_{q} * W_{q})`.
- The sum is written out, so the canvas and `read` show `C_low + C_middle + C_top`.
- A `{label: value}` must have every label. It works for anything inside a repeated entry: `default`, `initial`, `range`, `description` or a whole `formula`.

## 6. Godley tables

One table per sector says what it owns and owes. One list of payments says what moves between them. Each payment is written once, and the
compiler enters it in every table it touches:

```yaml
godley_tables:
  tables:
    - name: Bank
      display_name: Private Banks    # optional title
      description: Banks create deposits when they lend.    # optional, shown above the table and on hover
      asset_columns:     [Loans]
      liability_columns: [Dep_F, Dep_H]
      equity_column:     E_B         # net worth
    - name: Firms
      account: Dep_F                 # what its payments go through
      asset_columns:     [K, Dep_F]
      liability_columns: [Loans]
      equity_column:     E_F
    - name: Households
      account: Dep_H
      asset_columns: [Dep_H]
      equity_column: E_H

payments:
  - {label: Lending,      from: Bank,  to: Firms,      amount: Lend,  for: Loans}
  - {label: Repayment,    from: Firms, to: Bank,       amount: Repay, for: Loans}
  - {label: Interest,     from: Firms, to: Bank,       amount: Int_L}
  - {label: Wages,        from: Firms, to: Households, amount: Wages}
  - {label: Investment,   from: Firms, to: Firms,      amount: Inv,   for: K}
  - {label: Depreciation, changes: {K: -Depr}}
```

Each column is a stock, seen from that sector's side. **One sector's asset is another's liability**: `Loans` is an asset of the Bank and a
liability of the Firms, under the same name in both. A stock may appear in at most two tables, once as each.

```
{label: Wages, from: Firms, to: Households, amount: Wages}

   Firms                    Bank                           Households
   Dep_F  -Wages            Dep_F  -Wages                  Dep_H  +Wages
   E_F    -Wages            Dep_H  +Wages                  E_H    +Wages
   it paid, and got         holds both accounts,           it was paid
   nothing it can keep      so nothing is lost or gained
```

### payments

| Key | Meaning |
|---|---|
| `label` | The name of the row |
| `from`, `to` | The sectors that pay and are paid, by table `name`. The same one twice means a payment inside the sector |
| `amount` | Usually the name of an equation; any formula works |
| `for` | What the payer gets, if it is something that is kept: a loan, a bond, a machine. Leave it out for wages, interest, taxes, dividends and consumption |
| `using` | The account it goes through, if not the usual one: `using: Res`, or `using: {Firms: Cash}` for one of the two |
| `changes` | Stocks that change besides, or instead: `{K: -Depr}` |

**`account`** is the asset or liability a sector pays from and is paid into: deposits for firms and households, reserves for banks and the
government. A debt works too: firms that live on an overdraft can have `account: Loans`. A bank needs none for dealing with its own depositors,
because the payment only changes what it owes them.

**`for` covers everything that is lent, repaid, bought or sold.** The payer gets the thing and the other side gives it. For a debt, that
means the payer is owed more, or owes less:

| | `from` | `to` | `for` |
|---|---|---|---|
| A bank lends to firms | Bank | Firms | Loans |
| Firms repay | Firms | Bank | Loans |
| Households buy government bonds | Households | Government | Bonds |
| The government buys them back | Government | Households | Bonds |
| Firms buy machines from each other | Firms | Firms | K |
| Households buy newly built houses | Households | Firms | Houses |
| Households buy houses that firms had in stock | Households | Firms | {Households: Houses, Firms: Unsold} |

**Net worth takes whatever is left.** Without `for`, the payer is poorer and the payee richer by the amount. With it, neither is, unless only one
of the two has that stock in its table: a new house is wealth for the household that buys it, and the price is income for the firm.

**`changes`** is for what is not a payment: wear of machines is `{K: -Depr}`, a gain in their price `{K: Reval}`, a loan written off
`{Loans: -Default}`. The stock changes in every table that holds it, and net worth takes the rest. Write how the stock changes, never flipping a
sign because it is a liability. It can be added to a payment, for what happens at the same moment.

**Taxes and public spending pass through the banks.** If the government's account is reserves, `Res`, a tax paid from `Dep_H` lowers both the
deposits and the reserves in the banks' table, and it balances by itself. If a payment would leave a third sector richer or poorer, the compiler
stops and says by how much.

**Opening net worth is worked out:** opening assets less opening liabilities. Give an `initial` to the other columns and leave it out for net
worth. A run that sets another opening stock works it out again.

Minsky ends each row of a table with a check that adds up names, not what they are worth. A stock that opens at a parameter,
`initial: Debt_0`, therefore leaves a formula such as `60-Debt_0` at the end of Initial Conditions. That is no mistake, and Start here says so.
Write the number instead unless the opening stock is something to vary.

A government that only owes has liabilities and a negative net worth. A sector whose net worth never changes, such as a bank that pays out all its
profit, can do without an `equity_column`.

**Name the amounts.** `0.5 * W` or `W - T` works as an `amount`, but naming the flow in `equations` gives a clearer table.

### Rows written by hand

A table can also have `flows`, which say what a transaction does to each column. They come after the rows from `payments`, or replace them.
`read` gives tables back in this form:

```yaml
godley_tables:
  tables:
    - name: Bank
      asset_columns:     [{name: Loans}]
      liability_columns: [{name: Dep_F}, {name: Dep_H}]
      equity_column:     {name: E_B}
      flows:
        - {label: Lending,  entries: {Loans: Lend,  Dep_F: Lend}}
        - {label: Interest, entries: {Dep_F: -Int_L, E_B: Int_L}}
```

Under each column, write how the transaction changes it, for assets and liabilities alike. Every row must balance, and a stock in two tables
needs the same entries in both:

```
                 Assets       =   Liabilities      +   Equity
Lending          Loans  +Lend     Dep_F  +Lend                       both sides grow
Interest                          Dep_F  -Int_L        E_B  +Int_L   one falls, one rises
Repayment        Loans  -Repay    Dep_F  -Repay                      both sides shrink
```

## 7. Plots

```yaml
minsky_plots:
  widgets:
    - title: Credit and output
      description: Output turns down two years after lending does.    # optional, shown above the plot and on hover
      ports:
        y_left:  [{variable: Loans, label: Loans}, {variable: Y, label: Output}]
        y_right: [{variable: r_L, label: Interest rate}]
    - title: The wage cycle
      ports:
        y_left: [{variable: omega, label: Wage share}]
        x: lambda                    # leave out x to plot against time
      options: {xlabel: Employment rate, ylabel: Wage share}
```

- `label` is the legend text. Without it, the legend shows the variable's `short_description`, or its symbol.
- A line can also have `color: "#1f77b4"` (in quotes), `width` and `dash` (`solid`, `dash`, `dot`, `dashDot`).
- `legend` is `outside` (the default), `left`, `right` or `false`. `left` and `right` are inside the frame, where the legend can cover the lines. A plot
  of one line whose title contains the name of that line has none.
- A variable with a number for each agent needs `agents`, the numbers of those to draw: `{variable: cap, label: Bank, agents: [0, 1, 2, 3]}`. `labels` gives
  each a name of its own (section 18).
- `markers: [t_shock]` draws an upright dashed line where the horizontal axis equals that parameter or variable. Scenarios with dates are marked by
  themselves; `markers: false` leaves the lines out.
- `width` and `height` are in pixels; the defaults are 300 and 200.
- `options` accepts `plotType` (`line`, `bar`, `scatter`, `line_scatter`), `grid`, `subgrid`, `legend`, `logx`, `logy`, `ypercent`, `xlabel`,
  `ylabel`, `y1label`, and limits `xmin`, `xmax`, `ymin`, `ymax`, `y1max`. The `y1` ones are for the right-hand axis. It has no `y1min`, because
  Minsky hides the lines when that is set.
- A plot needs something on the left. Put series of very different size on opposite axes, at most four lines on each.

The same file opens in Minsky 3.3 and in later versions, with the same results. In 3.3, legends show the names of variables and not each `label`,
`markers` are not drawn, and saving the file loses the time unit and the author, version, category and date. Plots on a tab shrink there when the
canvas is zoomed out; the `01 Dashboard` bookmark or Reset Zoom puts them right.

### One variable against another

A plot against time shows when things happen. A plot with `x` shows how two variables move together, and is often the clearest picture of a loop:

| Shape | The model |
|---|---|
| A spiral that winds inward | Overshoots, then settles |
| A ring, traced again and again | Keeps cycling, each swing like the last |
| A spiral that winds outward | Swings more each time, and in the end blows up |
| A line that heads off one way | Runs away without turning, or moves to a new resting place if it stops |
| One line, traced back and forth | Has a fixed rule between the two, not a cycle |

| Use it for | `x` | `y_left` |
|---|---|---|
| A balancing loop that may overshoot | What moves first, such as the employment rate | What answers later, such as the profit share |
| A reinforcing loop, to see whether it runs away | The stock that builds up, such as debt to output | What it feeds, such as the interest rate |
| A rule in the model, to check that it does what you meant | What the rule looks at | What it sets |

- Take both variables from one loop, about half a loop apart. Two neighbours often move together and give a line, not a ring.
- Use ratios and rates. Levels that grow only climb to the upper right.
- Name both axes with `xlabel` and `ylabel`, and keep a plot against time beside it.
- One or two lines are enough. Leave `plotType` at `line`: with `scatter` the order of the points is lost.

## 8. Connecting equations

By default every equation is its own tree, and where one equation uses another, the name is repeated. `chain_config` joins trees instead, so the
reader can follow cause to effect along the wires. It changes the drawing, never the results.

```
Separate                          Y joined into Wages

velocity ─┐                       velocity ─┐
          ├─ x ── Y                         ├─ x ── Y ─┐
Dep_F ────┘                       Dep_F ────┘          ├─ x ── Wages
                                            omega ─────┘
omega ─┐
       ├─ x ── Wages
Y ─────┘
```

**Each equation can be joined into one other equation that uses it, or none.** Any combination of those choices works, as long as it does not form
a circle. Name an automatic style:

```yaml
chain_config:
  default: balanced
```

| Style | What it joins |
|---|---|
| `planar` | Nothing; the default |
| `balanced` | A compromise between few trees and short chains |
| `min_trees` | As much as possible; gives long chains |
| `depth_1`, `depth_2`, ... | As much as possible with at most that many links in a row |
| `way_0`, `way_1`, ... | One exact combination out of all of them |

Or write the connections yourself, under names of your own:

```yaml
chain_config:
  default: money_circuit
  named_configurations:
    money_circuit:
      label: Credit to spending
      description: Follows new lending through to its effect on debt.
      chains:
        - [g_L, Lend]                  # g_L is drawn into Lend
        - [Y, debt_ratio]
```

`[A, B, C]` joins A into B and B into C. In every pair, the formula of the second must use the first. A stock that is in no Godley table can be part
of a chain. Godley stocks and parameters cannot, and in a discrete model neither can links inside a circle that the compiler solves.

`mky.choices(spec)` gives the equations each one can be joined into. `mky.layouts(spec)` lists the styles as `{name, trees, longest, chains}`: the
number of trees, the links in the longest chain, and the chains themselves, ready to copy. `every=True` lists every combination, for a small model.
`mky.build(spec, chains=name)` uses another style without editing the model.

**Choosing.** Up to about 10 equations, use `balanced`. For larger models, use sections (below) with `balanced`, or write the two or three chains
that carry the argument. Use `planar` when readers will look up equations one at a time.

## 9. Arranging the canvas

```yaml
canvas:
  tables: top            # top, left, right or bottom; default top
  plots: dashboard       # all beside Start here; or right, left, bottom or top to draw them in their sections
  spacing: normal        # compact, normal or wide
  arrange: wide          # wide fits a screen; down or across puts sections in one line
  ratio: 1.7             # width over height to aim for, such as 1, 1.7 or "16:9"
  columns: 3             # columns of equations; chosen for you if left out
  bookmarks: true        # bookmarks for the whole model, the dashboard and each section
  loops:                 # these and no others; true, the default, chooses them for you; false draws none
    - title: Spending circuit
      through: [Dep_F, Y, Wages, Dep_H, Cons]
      says: What firms pay out, households spend, and it comes back to firms.
  join_loops: true       # loops that share a stretch in one figure; false draws each on its own
  boxes: [debt_ratio]    # equations drawn as one box with a plot on it; leave it out unless the user asks for boxes
  captions: true         # each equation written out, and what it, each table and each plot is
  start_here:            # things to try, added to the Start here panel; false leaves it out
    - Set g_slump to 0.12, the same as g_boom, then Reset and Play. Output keeps growing.
  controls: [g_slump, r_L]    # the settings that matter most, beside the panel
  # opens_with: rate rise     # in a model with scenarios: the one the file opens on, the first if left out
  sections:
    - title: Credit
      note: Lending drives firms' deposits and so output.
      tables: [Bank, Firms]
      equations: [g_L, Lend, Repay, Int_L, debt_ratio]
    - title: Households
      tables: [Households]
      equations: [Y, Wages, Cons]
```

Everything is optional. Without `canvas`, the dashboard comes first, then tables, then equations.

- **Dashboard.** The canvas opens on it: `controls` and Start here on the left, and every plot beside them, two across, in the order of
  `minsky_plots`. The first four usually show at full size, so put the plots that matter most first. `plots: right` (or `left`, `bottom`, `top`)
  draws each plot in its section instead.
- **Shape.** With `arrange: wide`, sections run down each column and then on to the next, in the order you list them. `ratio` asks for another
  shape, from 0.2 to 5: 0.7 for a printed page, `"16:9"` for a slide. It comes close only when there are enough sections to move around. `down` puts
  all sections in one column and `across` in one row.
- **Sections.** Each is a headed area with its own tables and equations, and has a bookmark. List tables by `name` and equations by name, each in one
  section only. A section lists `plots` by `title` only if they are not on the dashboard. Anything left out goes in a last section called Other.
- **Stocks.** A stock in a table is drawn there and is not listed. Any other stock is listed under `equations`.
- **Chains.** The automatic styles join equations only within a section. Chains you write yourself can cross sections.
- **Size.** About one section for every 5 to 10 equations reads well; split one that grows past 12.

### Words on the canvas

Someone who opens the file has not read your `model.yml`. Four things explain it to them:

- **Start here** is on the dashboard: the model's `description`, how to run it, how to read it, and the steps you give under `start_here`. Make each
  step one change and what it shows, and run it first to be sure that it does.
- **Main settings** stands above it if you list parameters under `controls`: each with its slider, `description` and range. Choose the three to six
  that drive the story.
- **The loops** are listed under Start here and explained where they are drawn. These words matter most: the loops are why the model moves as it does.
- **Captions** stand above each equation, table and plot, and together below a loop:

  ```
  Int_L = r_L × Loans          written for you from the formula
  Interest on loans            its description, or its short_description if there is none
  ```

In any of these texts, write a name as in a formula, `h_min` or `eta`, and the canvas shows it as it is on the boxes. A name without `_`, such as
`jobs`, is taken for a word, except under `start_here`.

### Bookmarks and tabs

```
canvas ───────────────────────────────┐      Dashboard tab ───────────────────┐
│ 01 Dashboard     03 Households      │      │ what it is about   ┌────┐┌────┐ │
│ ┌───────────┐    ┌───────────┐      │      │ settings           │plot││plot│ │
│ │           │    │           │      │  ──→ │ scenarios          └────┘└────┘ │
│ └───────────┘    └───────────┘      │      │ things to try      ┌────┐┌────┐ │
│ 02 Credit        00 Whole model     │      │ your notes         │plot││plot│ │
└─────────────────────────────────────┘      └────────────────────┴────┴┴────┴─┘
 a bookmark goes to a place and a zoom        a page of its own that shows the same items again
```

- **The Dashboard tab** is the dashboard on a page of its own, whenever the model has a plot, with what each scenario does and the `notes` as
  well. Its settings work: drag one, then Reset and Play.
- **Bookmarks**, in Minsky's Bookmarks menu, are `00 Whole model`, `01 Dashboard` (`01 Start here` if no plots are on it), then the sections in order.

You can add to both:

```yaml
canvas:
  views:                                         # more bookmarks, after the sections
    - {title: Credit to spending, show: [Lend, Firms, Y, Debt to output]}
  tabs:                                          # these replace the Dashboard; false for no tabs
    - {title: Dashboard, plots: [Loans and output, Debt to output], controls: [g_slump, r_L]}
    - title: Bank
      tables: [Bank]
      plots: [Debt to output]
      notes: ["Every loan makes a deposit, so both sides of the bank grow together."]
```

- `show` takes equations, stocks, tables by `name` and plots by `title`. The view is zoomed until all of them fit, so name things that are near
  each other.
- A tab takes `plots`, `tables`, `controls` and `notes`. The description and the steps to try are only on the usual Dashboard. What each scenario does
  comes with `scenario` in `controls`.
- All of it is made for a window of 1400 by 850. About six plots fit a page at full size. From about 10, split the page into tabs by question, such as
  `Banks` and `Jobs`. A page with only one tall thing on it is taller than wide: put a plot beside it.

### Feedback loops

Feedback is what makes a model move by itself, so it is drawn as loops: along the top, round the end and back along the bottom, with curved wires.
Other inputs join from the side. It changes the drawing, never the results. `build` draws three things:

1. **A loop** on its own, as a ring.
2. **Two loops that share a stretch** as one figure, with the shared stretch through the middle.
3. **A second path** inside such a figure: another way from one variable on a lane to a later one, through up to four equations of its own. It is a
   loop too, and has its own number.

```
        Loops 1 and 2 meet at debt to output and part after bond yield. Both feed a change, ...

                    ┌──→ Cuts ──→ G ──┐
                    │     Loop 3      ↓
          ┌──→ Int ─┴──────────────→ Def ──→ B ──┐
          │      Loop 1: The interest snowball   │
          ├── r_B ←────────────────── b_Y ←──────┤
          │      Loop 2: The doom loop           │
          └──→ Cap ──→ r_L ──→ Y_d ──→ Y ────────┘
```

If you list loops, only those are drawn. If you list none, the one with most equations is drawn, then any that adds an integral, two equations, or
one that goes out and back through a single table. Each equation is drawn once.

**Put as much of the model on loops as is true of it:**

1. List the loops before you arrange the canvas. Give the two to four that carry the argument under `loops`, and any other that the reader has to
   see close: equations on no loop you list are drawn on their own.
   - `through` names the stocks and equations in order, each one used by the next and the last by the first. A stock in a table uses the amounts of
     the payments that change it, so write `[Cons, Dep_F]` if `Cons` is what is paid in, not a total such as `Y`.
   - `title` says what happens, in three to six words, such as `Interest squeezes investment`.
   - `says` is one or two sentences, under about 30 words, on why a change comes back round and when it matters. Say what people do ("banks charge
     more, so firms invest less"), not which way each symbol goes; the arrows show that. If it does not fit in the loop, `build` stops and tells you.
   - A pair that shares a stretch and pulls in opposite directions, such as borrowing that lifts spending and interest that cuts it, shows an
     argument best.
2. Put the equations of a loop in the same section. A loop goes in the section that lists most of its equations and takes the others there with it,
   whatever section lists them. Add a plot of two of its variables against each other (section 7).
3. Go through `mky.off_loops(spec)`, which gives the equations that are neither on nor beside a drawn loop, as `{name: why}`. One that is
   `only a result` may be a missing link: if debt to income is only reported, should lending respond to it? One with `nothing it affects comes back` is
   an outside force, such as a policy rate; should it respond to the economy? If it `is on the loop ...`, ask for that loop under `loops`. Ignore the
   names that scenarios add.
4. Add a link only if you believe it. A ratio that is only plotted and a rate that is truly set from outside belong off the loops. Check with `run`
   what each new link does.

**What is written on a loop:**

| Words | Where they come from |
|---|---|
| `Loop 2: The doom loop` | Your `title` |
| `Reinforcing: a change feeds on itself`, or `Balancing: a change is pushed back` | Worked out at the opening values |
| `Off at the start: policy rate does not respond to capacity use yet` | The same, for a loop that a switch or a limit holds still at first |
| What happens round the loop | Your `says`. Without it, each step in turn: `Output up, wages up, ...`, and a warning if you listed the loop |
| ▲ or ▼ by each variable | Which way it moves when the one marked `start` rises |
| The sentence above two joined loops | Where they meet and part, and whether they work together or against each other |

These sentences call a variable by its `short_description`, so give every variable on a loop one of two to four words, such as `Loan rate`.

- A dashed arrow stands for a step that has no wire to draw. `- - - adds to Loans - - - >` is a payment that a Godley table adds to a stock,
  `takes from Loans` one that it takes out, and `see loop 2` a step worked out on that loop.
- Short equations that a loop uses are joined into it from the side, as are the connections in a `chain_config`. With `default: planar` written out,
  nothing is joined.
- Equations solved together within a period of a discrete model can be on a loop only if they are linear and are solved for one variable.
- After changing a formula, or what a loop `says`, `build` again. `edit` gives the right results but draws the new equation below, which leaves a gap.

**`join_loops: false` draws every loop as a ring of its own**, with the same words. Where two loops share a stretch, the later one shows it as a
dashed arrow. Keep the default if the argument is how loops act on each other. Use `false` if each loop is a story of its own, or a joined figure is
too crowded. It applies to the whole canvas; `render` both if you are unsure.

A loop that cannot be joined is a ring of its own, which is no mistake. The rules are:

- **Two loops** join if they have one unbroken stretch of equations in common, and each comes to it and leaves it by an equation of its own. A
  balance that a table works out does not count: there is no wire to draw through it. The two with most equations are joined first.
- **A third** joins two others only as a second path. It leaves a lane at one variable and comes back at a later one on the same lane, through one to four
  equations not drawn elsewhere, and no table balance. Each figure has room for one.
- To see a certain pair joined, list only those two and the loops that share nothing with them. Do not add equations for the sake of the drawing.

`mky.loops(spec)` lists the loops found, drawn or not, as `{loop, kind, drawn, apart}`: the names in order; `reinforcing`, `balancing` or `no effect
at the start`; its number on the canvas, or `None`; and why it is a ring of its own, or `None`. It holds the shortest loop through each link, not
every possible one. `python mky.py loops model.yml` prints this and `off_loops`.

`mky.loops(spec, strength=True)` also weighs the drawn loops in the first scenario, in continuous time only, and `canvas: {loop_strength: true}` writes
the outcome beside each. Both judge a loop by the variable of the first expectation, or by a result you name, such as `'swing Y'`. With thousands of
loops it takes half a minute or more, and its answer is less reliable.

### Boxes on a loop

**Leave `boxes` out unless the user asks for them:** written out, every step can be read and every slider reached at once. A box draws a step of a
loop as one item, wired into the loop: on its left edge what it takes, on its right edge what it gives, and on its face a plot of one against the
other. Zoom in on it, or pick it in the Bookmarks menu, and it opens to show the equation and its settings.

```yaml
canvas:
  boxes:
    - r_B                                                  # one equation; its short_description is the title
    - {title: Austerity, equations: [Cuts, G]}             # several, the last one being what the box gives
    - {title: Weak banks lend dearly, equations: [Cap, r_L], plot: false}
```

- **Box a response, not a balance:** how wages respond to jobs, how lending responds to collateral. If an equation holds a level as well, such as
  `Inv: (k_0 + k_1 * (pi_s - pi_n)) * Y`, split it: give `inv_share` its own equation and box that one. A response used in several places can be written
  once under `functions` (section 5), and each use can be a box.
- **Box what a loop runs through.** A loop that enters a box has to leave it by its last equation. A box on no drawn loop is an island, so it gets a warning.
- Leave out of boxes what the argument turns on, and anything the reader should change: its slider is inside the box, though `controls` shows it too.
- `plot` is what goes on the horizontal axis: one of the names the box takes, or `time`. Left out, it is the name the loop comes in by. `false` puts
  no plot on the box.
- Where one box feeds another, a small arrow stands between them and passes the value on unchanged.
- One to three boxes in a figure are enough. An equation can be in one box only. Stocks of Godley tables and equations solved together cannot be in one.
- Results are the same with and without boxes. `render --group TITLE` draws one opened. After `edit`, a rewritten equation stands written out below
  the model.

### Looking at the canvas

`render` draws the canvas as Minsky shows it when the file is opened: every box, port, wire, table and plot frame in the same place and at the same
size. Look at it before handing over a `.mky`.

```python
png = mky.render(spec)                                   # or .mky text; bytes, nothing is written to disk
part = mky.render(spec, area=(0, 1200, 1400, 900))       # left, top, width, height, as x and y in the .mky
page = mky.render(spec, tab='Dashboard')                 # a tab, at the zoom it opens with
view = mky.render(spec, view='Households')               # what a bookmark shows, by its name with or without the number
inside = mky.render(spec, group='Austerity')             # what is inside a box
svg = mky.render(spec, 'svg')                            # text; needs no numpy
```

- Look at the whole canvas first, with a `scale` such as 0.4 if it is large. Then go through it a `view` or an `area` at a time, and look at each tab.
  The canvas starts at about 40 from the left and 50 from the top, and at `scale` 1 a unit is a pixel.
- Check that no boxes, titles or wires run over each other, that text is large enough to read at `scale` 1, and that each section reads from left to right.
- Fix a problem in `model.yml`: split a section or a tab, change `columns` or `spacing`, or join fewer equations (section 8).
- Variables show their opening values, or their last ones after a run. `values=False` leaves the numbers out, which also works for a model that cannot
  be run yet.
- Plots are empty, as they are in Minsky before a run. To fill them in, pass the result of a run of the same source:

  ```python
  png = mky.render(spec, result=mky.run(spec, {'g_slump': 0.02}))
  ```

  The `.mky` file itself never holds results: whoever opens it presses Play. After a run, `render` refuses bar plots.
- To see several runs in the same plots, pass them together, up to eight: `result=mky.compare(spec)` for the scenarios, or
  `result={'low': run_1, 'high': run_2}`. Colour then says which run a line belongs to, and dashes which variable. Minsky itself shows one run at a time.
- A few things in files made by hand are refused with the reason: groups inside groups, sheets, ravels, tables shown as icons, log axes, and files older
  than Minsky 3.

From a terminal: `python mky.py render model.yml -o model.png --scale 0.4`. `--tab` draws the Dashboard, `--tab Bank` another tab, `--view Households` a
bookmark and `--area 0 1200 1400 900` any other part. `--run` fills in the plots, with `--set g_slump=0.02` and `--until 40` if you want them. `--compare`
runs every scenario and draws them together, `--compare baseline "credit crunch"` only those. A name ending in `.svg` gives an SVG.

## 10. Two complete models

### Credit and output

Banks lend to firms, firms pay wages, households spend. Lending slows at year 20.

```yaml
name: Credit economy
type: continuous
description: Lending creates deposits; a credit slowdown at year 20 cuts output.
author: Macro research
version: "1.0"
category: Stock-flow consistent
metadata: {calibration: "Stylised, annual rates"}

parameters:
  r_L:       {default: 0.05, range: [0, 0.2], unit: 1/year, description: Interest rate on loans}
  g_boom:    {default: 0.12, range: [0, 0.3], description: New lending before the slowdown per unit of loans}
  g_slump:   {default: 0.06, range: [0, 0.3], description: New lending after the slowdown per unit of loans}
  t_slump:   {default: 20, range: [0, 60], description: Year of the slowdown}
  tau_repay: {default: 10, range: [1, 30], unit: year, description: Years to repay a loan}
  velocity:  {default: 1, range: [0.1, 5], description: Output per unit of firms' deposits}
  omega:     {default: 0.6, range: [0, 1], description: Wage share of output}
  tau_H:     {default: 1, range: [0.1, 5], description: Years for households to spend their deposits}
  tau_B:     {default: 1, range: [0.1, 5], description: Years for banks to spend their equity}

state_variables:
  Loans: {initial: 100, description: Bank loans to firms}
  Dep_F: {initial: 60, description: Firms' deposits}
  Dep_H: {initial: 35, description: Households' deposits}
  E_B:   {description: Bank equity}
  E_F:   {description: Firm equity}
  E_H:   {description: Household equity}

equations:
  Y:       {formula: velocity * Dep_F, description: Output}
  Wages:   {formula: omega * Y}
  Cons:    {formula: Dep_H / tau_H, description: Household spending}
  Int_L:   {formula: r_L * Loans, description: Interest on loans}
  Spend_B: {formula: E_B / tau_B, description: Bank spending}
  g_L:     {formula: "Piecewise((g_boom, t < t_slump), (g_slump, True))"}
  Lend:    {formula: g_L * Loans, description: New loans}
  Repay:   {formula: Loans / tau_repay, description: Loan repayments}
  debt_ratio: {formula: Loans / Y, description: Debt to output}

godley_tables:
  tables:
    - name: Bank
      display_name: Private Banks
      asset_columns:     [Loans]
      liability_columns: [Dep_F, Dep_H]
      equity_column:     E_B
    - name: Firms
      account: Dep_F
      asset_columns:     [Dep_F]
      liability_columns: [Loans]
      equity_column:     E_F
    - name: Households
      account: Dep_H
      asset_columns: [Dep_H]
      equity_column: E_H

payments:
  - {label: Lending,       from: Bank,       to: Firms,      amount: Lend,  for: Loans}
  - {label: Repayment,     from: Firms,      to: Bank,       amount: Repay, for: Loans}
  - {label: Interest,      from: Firms,      to: Bank,       amount: Int_L}
  - {label: Wages,         from: Firms,      to: Households, amount: Wages}
  - {label: Consumption,   from: Households, to: Firms,      amount: Cons}
  - {label: Bank spending, from: Bank,       to: Firms,      amount: Spend_B}

expect:
  - {measure: when_max Y, between: [19, 21], says: Output turns when lending slows}
  - {measure: last Y, below: 30, says: Output ends at less than half of where it started}
  - {set: {g_slump: 0.12}, measure: change Y, above: 0, says: Without the slowdown output keeps growing}
minsky_plots:
  widgets:
    - title: Loans and output
      ports:
        y_left: [{variable: Loans, label: Loans}, {variable: Y, label: Output}]
    - title: Debt to output
      ports:
        y_left: [{variable: debt_ratio, label: Debt / output}]

chain_config: {default: balanced}

canvas:
  sections:
    - title: Balance sheets
      tables: [Bank, Firms, Households]
    - title: Credit
      note: Loans create firms' deposits; the slowdown at t_slump works through here.
      equations: [g_L, Lend, Repay, Int_L, Spend_B]
    - title: Output and spending
      equations: [Y, Wages, Cons, debt_ratio]

simulation: {t0: 0, tmax: 60, time_unit: year, step_max: 0.002}
```

### With scenarios

Four scenarios, a policy rule chosen with `Switch`, capital bought with borrowed money, named loops and an expectation for each claim:

```yaml
name: Rate rise, credit crunch and the central bank
type: continuous
description: >-
  Firms borrow from banks to invest, and households spend out of income and deposits. Output is steady at
  100 until something happens in year 5. Pick what happens with the setting called scenario.
author: AI agent (stand-in)
version: "1.0"
date: "2026-12-27"
category: Stock-flow consistent
metadata: {calibration: "Stylised, annual rates, output of 100 at the start", status: Illustrative}

parameters:
  r_bar:   {default: 0.03, range: [0, 0.1], short_description: Normal policy rate, description: Policy rate when output is normal}
  rule:    {default: 0, short_description: Policy rule, description: "0 the policy rate is fixed, 1 it follows output"}
  crunch:  {default: 0, range: [0, 0.6], short_description: Size of the crunch, description: Share of planned investment that banks will not fund}
  phi:     {default: 0.6, range: [0, 2], short_description: Policy response, description: How far the policy rate follows output}
  spread:  {default: 0.02, range: [0, 0.06], short_description: Loan spread, description: Margin of the loan rate over the policy rate}
  r_norm:  {default: 0.05, range: [0, 0.1], short_description: Normal loan rate, description: Loan rate at which firms only replace worn-out capital}
  delta:   {default: 0.05, range: [0, 0.1], short_description: Depreciation rate, description: Share of capital that wears out each year}
  v:       {default: 3, range: [2, 5], short_description: Normal capital to output, description: Capital per unit of output at normal use}
  b_use:   {default: 0.1, range: [0, 0.2], short_description: Response to capacity use, description: Rise in the investment rate when capacity use goes from normal to twice normal}
  b_rate:  {default: 0.2, range: [0, 2], short_description: Response to the loan rate, description: Fall in the investment rate for each unit rise in the loan rate}
  tau_inv: {default: 1, range: [0.25, 4], short_description: Investment lag, description: Years for investment plans to be carried out}
  c_basic: {default: 37.4, range: [20, 60], short_description: Basic spending, description: Household spending that does not depend on income}
  c_inc:   {default: 0.5, range: [0, 0.9], short_description: Spending out of income, description: Share of income that households spend}
  c_dep:   {default: 0.03, range: [0, 0.1], short_description: Spending out of deposits, description: Share of deposits that households spend each year}
  tau_inc: {default: 0.5, range: [0.1, 3], short_description: Income lag, description: Years for households to get used to a new income}
  omega:   {default: 0.65, range: [0.4, 0.8], short_description: Wage share, description: Wages as a share of output}

state_variables:
  K:       {initial: 300, short_description: Capital, description: What firms own}
  Loans:   {initial: 170, short_description: Loans, description: What firms owe to banks}
  Dep:     {initial: 170, short_description: Deposits, description: What households have in the bank}
  E_F:     {short_description: Firms' net worth, description: Capital of firms less their loans}
  E_H:     {short_description: Household net worth, description: All of it is deposits}
  inv_rate: {initial: 0.05, short_description: Investment rate, description: New capital each year as a share of capital}
  YD_e:    {initial: 85, short_description: Usual income, description: Income households are used to}

equations:
  r_P:        {formula: "Switch(rule, r_bar, Max(r_bar + phi * (use - 1), 0))", short_description: Policy rate, description: Interest rate the central bank sets}
  r_L:        {formula: r_P + spread, short_description: Loan rate, description: Interest rate firms pay on loans}
  use:        {formula: v * Y / K, short_description: Capacity use, description: Output compared with normal capacity. 1 is normal}
  inv_plan:   {formula: delta + b_use * (use - 1) - b_rate * (r_L - r_norm), short_description: Planned investment, description: Investment that firms plan}
  inv_target: {formula: (1 - crunch) * inv_plan, short_description: Funded investment, description: Investment that banks will fund}
  Inv:        {formula: inv_rate * K, short_description: Investment, description: Spending on new capital}
  Depr:       {formula: delta * K, short_description: Capital worn out, description: Value that capital loses each year}
  Y:          {formula: Cons + Inv, short_description: Output, description: What is produced in a year. Spending decides it}
  Wages:      {formula: omega * Y, short_description: Wages, description: What firms pay to workers}
  Int:        {formula: r_L * Loans, short_description: Interest, description: What firms pay on loans. Banks pass it on to depositors}
  Prof:       {formula: Y - Wages - Int - Depr, short_description: Profit, description: "What is left of output, all paid to households"}
  YD:         {formula: Wages + Int + Prof, short_description: Income of households, description: "Wages, interest and profit"}
  Cons:       {formula: c_basic + c_inc * YD_e + c_dep * Dep, short_description: Household spending, description: "Basic spending, and a part of usual income and deposits"}
  debt_ratio: {formula: Loans / Y, short_description: Debt to output, description: Loans of firms in years of output}

derivatives:
  - {state_for: inv_rate, formula: (inv_target - inv_rate) / tau_inv}
  - {state_for: YD_e, formula: (YD - YD_e) / tau_inc}

godley_tables:
  tables:
    - name: Banks
      description: Firms pay with money they borrow, and what they earn from households repays it.
      asset_columns:     [Loans]
      liability_columns: [Dep]
    - name: Firms
      description: Firms own the capital and owe the loans.
      account: Loans
      asset_columns:     [K]
      liability_columns: [Loans]
      equity_column:     E_F
    - name: Households
      description: Households own the deposits and owe nothing.
      account: Dep
      asset_columns: [Dep]
      equity_column: E_H

payments:
  - {label: Wages,        from: Firms,      to: Households, amount: Wages}
  - {label: Interest,     from: Firms,      to: Households, amount: Int}
  - {label: Profit,       from: Firms,      to: Households, amount: Prof}
  - {label: Consumption,  from: Households, to: Firms,      amount: Cons}
  - {label: Investment,   from: Firms,      to: Firms,      amount: Inv, for: K}
  - {label: Depreciation, changes: {K: -Depr}}

scenarios:
  baseline:                 {}
  rate rise:                {r_bar: r_bar + 0.03, from: 5, description: The central bank adds 3 points to its rate in year 5 and keeps it there}
  credit crunch:            {crunch: 0.15, from: 5, until: 8, description: "From year 5 to year 8, banks do not fund 15% of planned investment"}
  crunch with rate cuts:    {crunch: 0.15, rule: 1, from: 5, until: 8, description: "The same crunch, but the policy rate follows output while it lasts"}

expect:
  - {scenario: baseline, steady: [Y, K, Loans, debt_ratio], says: Nothing moves until something happens}
  - {scenario: rate rise, measure: last Y, minus: baseline, below: -2, says: A lasting rate rise lowers output for good}
  - {scenario: credit crunch, measure: min Y, between: [93, 95], says: Output falls about 6% while the crunch lasts}
  - {scenario: credit crunch, measure: last Y, minus: baseline, between: [-1, 1], says: Output recovers after the crunch}
  - {scenario: credit crunch, behavior: {Y: settles}, until: 72, says: "Output comes to rest again, with no lasting cycle"}
  - {scenario: crunch with rate cuts, measure: min Y, minus: credit crunch, above: 1, says: Rate cuts soften the crunch}

minsky_plots:
  widgets:
    - title: Output
      description: Steady at 100 until year 5. The scenario decides what happens then.
      ports: {y_left: [{variable: Y, label: Output}]}
    - title: Policy rate
      description: Scenario 1 raises it by 3 points for good. In scenario 3 it falls with output until year 8.
      ports: {y_left: [{variable: r_P, label: Policy rate}]}
    - title: Investment and spending
      description: "After a shock investment falls furthest, and household spending follows."
      ports: {y_left: [{variable: Inv, label: Investment}], y_right: [{variable: Cons, label: Household spending}]}
    - title: Debt of firms to output
      description: "It rises at first in a slump, because output falls faster than debt."
      ports: {y_left: [{variable: debt_ratio, label: Debt / output}]}

canvas:
  loops:
    - {title: Spending circuit, through: [YD_e, Cons, Y, Wages, YD],
       says: "What households spend is what firms earn and pay out again, so a fall in spending keeps going."}
    - {title: Busy firms invest more, through: [Y, use, inv_plan, inv_target, inv_rate, Inv],
       says: "When output falls, capacity stands idle, firms invest less, and output falls again."}
    - {title: The central bank leans against it, through: [Y, use, r_P, r_L, inv_plan, inv_target, inv_rate, Inv],
       says: "In scenario 3 the policy rate falls with output, and cheaper loans hold investment up."}
  controls: [scenario, r_bar, phi, b_rate]
  start_here:
    - "Set scenario to 2, then Reset and Play. Output falls about 6% while the crunch lasts, and recovers after it."
    - "Set scenario to 3. Output falls about 4% instead, because the policy rate falls with output."
  sections:
    - title: Who owes whom
      tables: [Banks, Firms, Households]
    - title: Rates and investment
      equations: [r_P, r_L, use, inv_plan, inv_target, inv_rate, Inv, Depr]
    - title: Output and income
      equations: [Y, Wages, Int, Prof, YD, YD_e, Cons, debt_ratio]

simulation: {t0: 0, tmax: 40, time_unit: year, step_max: 0.002}
```

## 11. Common patterns

| Want | Write |
|---|---|
| A shock at time 10 | `"Piecewise((before, t < 10), (after, True))"`, with `before` and `after` as parameters |
| A temporary shock | `"Piecewise((base + shock, t >= 10 and t < 12), (base, True))"` |
| Several named cases | `scenarios`; see section 3 |
| A result that must survive recalibration | `expect`, tested with `stress`; see section 3 |
| Loans written off | A payment with only `changes: {Loans: -Default}`; see section 6 |
| A choice of rule or closure | `"Switch(rule, a, b, c)"`, with `rule` a parameter; see section 5 |
| A gradual path | A `data_sources` entry with a few points |
| Slow adjustment to a target | Make it a stock: `{state_for: x, formula: (x_target - x) / tau}` |
| A lagged value | `x(-1)` in a discrete model; in continuous time the same slow adjustment, with `tau` as the average lag |
| Growth at rate g | `{state_for: x, formula: g * x}` |
| A constant used in a table | Name it in `equations`: `G: {formula: G_0}` |
| Protection from dividing by zero | `"a / Max(b, 0.0001)"` |

## 12. What does not compile

- **Lags in continuous time.** `H(-1)` has no meaning there. Use `type: discrete`, or rewrite `H = H(-1) + S` as a stock with derivative `S`.
- **Algebraic loops in continuous time.** If A needs B and B needs A at the same instant, neither can be calculated. Turn the one that is slowest in
  reality into a stock that adjusts to its target. A discrete model solves them.
- **Arrays of your own.** Many agents of one kind are written with `agents` (section 18), and a short list of countries, sectors or classes with `for_each`
  and `Sum` (section 5).

## 13. Messages

The compiler reports every error it finds in one message, and `MkyError.problems` holds them as a list. Fix them all, then compile again: some
mistakes, such as an algebraic loop, can only be looked for once the names are right. Most messages say what to do. These need more:

| Message | Meaning and fix |
|---|---|
| `algebraic loop: A -> B -> A` | See section 12 |
| `no single answer exists` | Equations only restate each other, such as `A: B` and `B: A`. One of them needs other content |
| `formula ends early` | Usually an unquoted comma |
| `defined more than once` | One name is in two sections. Keep one |
| `has no derivative and is in no Godley table` | The stock never changes. Add a derivative, or make it a parameter |
| `is a column of Godley table ..., so it must be a state variable` | The column is an equation, a parameter or nothing yet. Define it under `state_variables` |
| `changes differently in ... and ...` | A stock has two definitions that disagree. The message ends with the flows that are in one and not the other. Use `payments`, which cannot disagree, and drop its derivative |
| `passes through X and changes its net worth` | A third sector would gain or lose. The two accounts are not both held there: check `account` and `using`, or name what else moves under `changes` |
| `changes the net worth of X ... no equity_column` | Give that table an `equity_column`, or use `for` if the payer gets something it keeps |
| `is not an identity between series that do` | An estimate or `observed()` needs the history of something the data do not give. Add a column |
| `changes nothing: what is paid with is also what is bought` | `for` names the account the payment goes through |
| `the solution cannot be followed past about t = N` | The run stopped because something grew without limit. See section 15 |
| `no baseline found`, `many baselines fit` | See section 14 |
| `expectations do not hold` | The model compiles but does not show what you said it would. Find out why before changing either |
| `is TOO CLOSE to call` | The value is within the `margin`. Say so in your answer, or claim something the model shows more clearly |
| `canvas.loops ... there is no link from A to B` | The formula of B does not use A. Correct the order under `through`, or name the step between them |
| `too many equations lead from the stocks of agents to this total` | Only in continuous time with tables. Use `type: discrete`, or let part of the way there be a stock that adjusts |
| `each loop is drawn on its own` | Minsky follows wires back to check units and gives up after the third time round, which joined loops through several stocks can need. Nothing is wrong with the model. List the two or three loops that matter most, and they may fit in one figure |
| `canvas.loops ... is left out` | Its equations are already drawn on the loops the message names. Move it up the list or drop it. If it has an equation of its own, `join_loops: false` draws it too |
| `canvas section ... is not drawn` | Loops carry all its equations to other sections. Leave the section out, or list most of a loop's equations in it, which puts the loop there |
| `is not one of the model's` | A canvas section names something that does not exist, or a stock drawn in its table |
| `is also the hover text of` | Minsky deletes a bookmark that has the same name as the hover text of an item. Change the title, or the `short_description`, `description` or `hover` it comes from |
| `lie on top of each other` | One line of that plot follows from the other. Draw only one, or set it against something that moves differently |
| `can only use parameters and t` | A scenario's value depends on something the model calculates. Put a parameter in that equation and let the scenario set it |
| `would both be shown as` | Two names look the same in Minsky. Rename one or set `minsky_name` |
| `render does not cover` | The drawing has something `render` cannot draw. The file itself may be fine; look at it in Minsky |

Two mean that the books do not balance. The file can still be built and Minsky runs it, but `verify` lists them under `errors` and its `ok` is false:

| Message | Fix |
|---|---|
| `row ... does not balance` | Check the signs against section 6, or write the row as a payment. |
| `opening balances are out by N` | Leave out the `initial` of net worth, or correct another by N. |

Warnings do not stop it, but each one means something is probably wrong:

| Warning | Fix |
|---|---|
| `units: ... is in A, but ... is in B` | Two things are added, compared or set equal that cannot be. Correct the formula, or the `unit` if that is wrong |
| `units: parameter ... works out in 1/$` | It multiplies an amount of money where a ratio is meant. If it is meant, give the parameter that unit |
| `parameter ... is not used by anything` | A forgotten term in a formula, or a parameter to delete |
| `the run stops, as expectation N says it does` | You claimed `runs away`, and it does. Shorten `tmax` if the plots should be filled in |
| `... falls below 0 at t = N` | Deposits, loans or another account ran out in that scenario. Usually something keeps spending what it does not have |
| `... runs away, and nothing under expect says so`, `... swings wider and wider, and ...` | Explain it by its loop first. Then claim it, or add what would stop it |
| `chooses between cases 0 to N, but is ...` | The setting is not one of the cases, so it is rounded or held at the last |
| `... is not used` | A key that is misspelled or does not exist. It has no effect until corrected |
| `could not confirm that every definition of X agrees` | X appears twice in a form that cannot be compared. Check it by eye |

## 14. Starting close to steady state

A shock is easiest to read when nothing else is moving.

1. Choose the steady growth rate, the main stocks relative to output, and the interest rates.
2. Work out the parameters from them, so that every stock grows at that rate. For example, new lending = repayments + growth rate x loans.
   `baseline` does this for you.
3. Put the shock in its own parameter and set it to 0. Ratios such as debt to output should stay flat: write
   `{scenario: baseline, steady: [debt_ratio, emp]}` under `expect`, and `verify` checks it each time.
4. Turn the shock on. Whatever moves now is the result.

You say what must hold still, what must have a certain value, and which settings may change to get there:

```python
found = mky.baseline(spec, steady=['debt_ratio', 'Dep_H / Y'], free=['alpha', 'g_L'], targets={'Y': 100}, set={'shock': 0})
found['values']        # {'alpha': 0.0542, 'g_L': 0.03}: write these into model.yml
found['drift']         # {'debt_ratio': 4e-10, ...}: the largest move over the whole run, as a share of the opening value
```

    python mky.py baseline model.yml --steady debt_ratio "Dep_H / Y" --free alpha g_L --target Y=100 --set shock=0 -o steady.yml

- **`steady`** takes variables and formulas of them. If nothing grows, list the stocks. If the economy grows, list ratios and rates: every stock over
  output, employment, the wage share and the like.
- **`free`** takes parameters and opening stocks. Choose those whose values you would otherwise make up, such as a payout ratio, and not those you
  know, such as an interest rate. Free no more settings than there are things under `steady` and `targets`.
- `spec` holds the changed model, with what is under `set` written in too. A model with scenarios is solved for its first one. It works in continuous
  time only.
- **Look at `drift`.** What holds still at the start can move later, if something behind it moves. Then add that to `steady`.
- **Look at the values.** The method knows nothing of economics, so it can return a negative saving rate.
- `no baseline found` means that what you ask cannot all be true, or lies too far from your own values. `many baselines fit` means that some of the free
  settings do not matter for it or can offset each other: take one out of `free`, or give a target that tells them apart.

## 15. Running and experimenting

`run` solves the model in Python. Minsky is not needed.

```python
base = mky.run(spec)                              # to simulation.tmax
slump = mky.run(spec, {'g_slump': 0.02})          # the same model with one setting changed
print(base['t'][-1], base['debt_ratio'][-1], slump['debt_ratio'][-1])
gap = [b - a for a, b in zip(base['Y'], slump['Y'])]      # effect of the change at each time
```

The result holds a list of times under `t`, and a list of the same length for every parameter, stock and equation.

- Settings can be parameters or opening stocks. To change a calculated variable, change a parameter it depends on. Net worth and opening values
  written as formulas follow what you set. If a table then no longer balances, the message says by how much: set another of its stocks too.
- `mky.behavior(spec, {'g_slump': 0.02})` says what the variables do in such a run, as described below.
- `until=40` stops at t = 40. It is required if the model has no `tmax`.
- `every=0.25` sets the time between results; the default is a 200th of the run. It does not affect accuracy, but a peak between two reported times is
  missed. Leave it out for a discrete model.
- A discrete model is stepped exactly as Minsky does it. In continuous time the solver keeps its own error far below what a plot can show, and ignores
  `step_max`, `order`, `rtol` and the other solver settings, which are Minsky's.

### What the variables do

`behavior` makes one run and returns a dict for each stock and plotted variable, or for those under `names`:

| Key | Holds |
|---|---|
| `shape` | One of the shapes in section 3, `at rest` if it does not move, `too short to tell`, or `no value` if it cannot be calculated at some times |
| `evidence` | The numbers behind it, in words |
| `first`, `last`, `low`, `high` | Where the path starts and ends, and its lowest and highest value |
| `turns` | Its highs and lows, as `(time, value)`, without moves under 1% of the whole |
| `loop` | For what `runs away` or has `growing swings`: the loop it is on, one of yours if there is one. It is where to look first and no proof |
| `run_to` | If it is too short to tell: the time to run to |
| `mild` | If swings grow but there is nothing to warn of: why. Either they are tiny, a rounding error that drifts away from a resting point on a knife edge, or the level itself grows and they keep their size as a share of it |

- With a scenario, `set={'scenario': 'dear loans'}`, a path is judged from when that last acts.
- **It also works where `run` raises an error** because something grew without limit: each variable is then judged up to there.
- `python mky.py run model.yml` prints it below the numbers, and `verify` in short for every scenario.

### Sweeps

`sweep` runs the model once per case and returns one dict per case: its settings, then the measures you asked for.

```python
rows = mky.sweep(spec, {'g_slump': [0.02, 0.06, 0.1], 'omega': [0.5, 0.7]},      # all 6 combinations
                 ['last debt_ratio', 'min Y', 'when_min Y', 'at 30 Loans'])
rows = mky.sweep(spec, [{'g_slump': 0.02, 'r_L': 0.03}, {'g_slump': 0.06, 'r_L': 0.05}],  # exactly these 2
                 ['last debt_ratio'])
```

| Measure | Gives |
|---|---|
| `first Y`, `last Y` | Value at the start or end |
| `min Y`, `max Y`, `mean Y` | Lowest, highest or average value over the run |
| `swing Y` | Distance from the lowest to the highest value |
| `when_min Y`, `when_max Y` | Time of the lowest or highest value |
| `change Y`, `growth Y` | End minus start; end over start, minus 1 |
| `sd Y` | How far Y strays from its average, as a standard deviation |
| `persistence Y` | How much a value is like the one before it, from -1 to 1 |
| `at 30 Y` | Value at t = 30 |
| `swing Y from 60`, `max Y from 10 to 20`, `mean Y to 40` | Any of the above except `at`, for that part of the run only |

A time is a number or the name of a parameter, such as `min Y from t_slump`. With dated scenarios it can also be `scenario_from` or `scenario_until`.
Look at a cycle over two rounds or more: one that is cut off halfway looks smaller.

`seeds=8` runs each case with the seeds 1 to 8, in a model with random numbers. Each measure is then the average, and `sd of last Y` says how far luck alone
moves one run. `workers=4` shares the runs over four processes.

`sweep_curves(rows, vary)` gives a `.mky` in which Minsky draws the results, one plot for each measure: the first setting varied runs along the bottom, and
each combination of the others is a line. It draws them as soon as it opens the file. `plotted` does this for any numbers you have:
`mky.plotted([{'title': 'Wealth', 'xlabel': 'age', 'ylabel': 'money', 'lines': {'men': (ages, money_m), 'women': (ages, money_w)}}])`.
In the file, such a line is a parameter with a `series` and `along`, the name of its horizontal axis.

Without measures you get the last value of each plotted variable. For anything else, call `run` in a loop. A case with no solution has `error` and the
reason in place of its measures; the others still run.

### Comparing scenarios

`compare` runs each of a model's `scenarios` and returns `{name: result}`, each like what `run` returns.

```python
cases = {**spec, 'scenarios': {'baseline': {}, 'dear loans': {'r_L': 0.1, 'from': 10}, 'slow spending': {'tau_H': 2, 'from': 10}}}
runs = mky.compare(cases)
effect = [b - a for a, b in zip(runs['baseline']['Y'], runs['dear loans']['Y'])]
png = mky.render(cases, result=runs)                      # every scenario in every plot (section 9)
one = mky.run(cases, {'scenario': 'dear loans'})          # a name, or its number: 1
grid = mky.sweep(cases, {'scenario': ['baseline', 'dear loans'], 'tau_repay': [5, 10]}, ['min Y'])
```

`compare(spec, ['baseline', 'dear loans'], {'tau_repay': 5}, until=40)` runs only those two, both with that setting.

### From a terminal

```
python mky.py verify model.yml
python mky.py compare model.yml --measure "min Y" --measure "when_min Y" --show Y -o scenarios.csv
python mky.py run model.yml --set scenario="dear loans"
python mky.py run model.yml --set g_slump=0.02 --show Y debt_ratio --until 40 -o results.csv
python mky.py sweep model.yml --vary g_slump=0:0.1:6 omega=0.5,0.7 --measure "min Y" --measure "last debt_ratio" -o sweep.csv
```

`0:0.1:6` means six evenly spaced values from 0 to 0.1.

| Command | Options | Writes |
|---|---|---|
| `build model.yml` | `--chains NAME` | `model.mky` |
| `read model.mky` | | `model.yml` |
| `edit model.mky changed.yml` | | `model.mky` itself, unless `-o` names another file |
| `check model.yml` | | |
| `verify model.yml` | | |
| `run model.yml` | `--set`, `--show`, `--until`, `--every` | A CSV of every variable, with `-o` |
| `sweep model.yml` | `--vary`, `--measure`, `--seeds`, `--workers`, `--until`, `--every` | A CSV of the cases, or with `-o sweep.mky` plots for Minsky |
| `distribution model.yml` | `--show`, `--at` for the times, `--set`, `--only` for some scenarios or all, `--until` | A CSV of every agent, or with `-o spread.mky` plots for Minsky |
| `stress model.yml` | `--vary NAME=LOW:HIGH`, the ranges under `stress` if left out, `--only` for some expectations by number, `--cases`, `--seed`, `--set`, `--until`, `--workers` | A CSV of every case, with `-o` |
| `tipping model.yml` | `--vary NAME=LOW:HIGH`, `--claim` for the expectation by number, `--along NAME=VALUES`, `--set`, `--until`, `--workers` | A CSV of the tips, with `-o` |
| `compare model.yml` | `--only` for some scenarios, `--set`, `--show`, `--measure`, `--until`, `--every` | A CSV of every variable, with `-o` |
| `fit model.yml` | `--free NAME=LOW:HIGH`, `--match`, `--set`, `--cases`, `--rounds`, `--seeds`, `--seed`, `--until`, `--workers` | A CSV of every case, with `-o` |
| `baseline model.yml` | `--steady`, `--free`, `--target`, `--set` | The changed `model.yml`, with `-o` |
| `estimates model.yml` | | A CSV of the coefficients, with `-o` |
| `layouts model.yml` | `--every` lists every combination | One `.mky` per style, in the existing folder given with `-o` |
| `loops model.yml` | | |
| `render model.yml` | `--scale`, `--area`, `--tab`, `--view`, `--group`, `--no-values`, `--run`, `--compare`, `--set`, `--until` | `model.png` |

- `-o`, or `--out`, names the file to write. Without it, `build`, `read`, `edit` and `render` write the file shown, beside the source, and replace one
  that is already there.
- `check`, `verify`, `run`, `sweep`, `baseline`, `estimates`, `loops` and `render` also take a `.mky`. `compare`, `stress`, `tipping`, `fit`
  and `render --compare` need the `model.yml`.
- `--every` is the time between results, except in `layouts`. `--measure` can be repeated.
- Scenarios are named as in `--only baseline "credit crunch"` and `--vary "scenario=baseline,credit crunch"`.
- A command that fails prints `error:` with the reasons and ends with exit code 1.

### Designing an experiment

1. **Start from a steady baseline** (section 14), so that whatever moves is the effect of the shock.
2. **Compare with the baseline, not with the starting value.** Report the gap between the two runs at the same time.
3. **Change one thing at a time first.** Then vary two together to see whether they reinforce each other.
4. **Look at the paths, not only the measures.** Two runs can end at the same value after very different routes.
5. **Run long enough.** Double `until`; if the conclusion changes, the model had not settled.
6. **Try to break the conclusion.** Write it under `expect` and run `stress` (section 3).
7. **Look for thresholds.** If neighbouring cases differ sharply, or one returns an `error`, let `tipping` find the value between them (section 3).

### Limits

- Most array functions and any `.mky` that `read` marks `unsupported` are refused.
- In a chaotic model, or one that explodes, two solvers drift apart. Trust the pattern, not the exact values.
- A flow that cannot be calculated, such as a ratio to a stock of 0, is `nan` at those times if no stock depends on it. If a stock does, the run stops
  and names it.
- `the solution cannot be followed past about t = N` means that something grows without limit there:

  ```
  the solution cannot be followed past about t = 28.04: b_Y grows without limit, because Y, which it is divided by, goes to 0.
  It is on the loop 'The doom loop through banks': b_Y -> r_B -> Cap -> r_L -> Y_d -> Y -> b_Y. It gets to t = 40 with
  tax at 0.407 instead of 0.4, or G_n at 36.3 instead of 37, or r_n at 0.024 instead of 0.03
  ```

  That is often a true property of the model. If it is the point, claim it with `behavior: {b_Y: runs away}`. If not, ask first whether the loop lacks
  something that would stop it in life, and only then change a setting. The settings named are the smallest changes found, one at a time, that get
  the run to its end. They do not make the model settle. `sweep` and `stress` leave them out, because looking for them takes a few seconds.

## 16. Before you finish

`python mky.py verify model.yml`, or `mky.verify(spec)`, should end with no errors, no warnings, nothing under `untested` and every expectation holding.
What is left is what only you can judge:

1. `expect` says that the baseline is steady and states every result that the description, the scenarios and `start_here` promise. If they speak of a
   cycle, a crisis or a recovery, a `behavior` says so, and it was tested.
2. `mky.stress` has tried to break the claims the argument rests on, over ranges you find believable. If some cases break one, the description says
   under what condition it holds.
3. You can say of every main variable what it does in each scenario, which loop is behind it and why that makes sense in life, and you tested it by
   switching that loop off ("Run it, read it, explain it"). Your answer to the user says so, and says what does not make sense.
4. Rates and time constants use the same unit of time, and so do data. In a discrete model, stocks that should be opening balances are written `(-1)`.
5. The model says who wrote it and what it is based on, and every parameter, stock and equation has a `short_description` and a `description`.
6. Large models have canvas sections. The loops that carry the argument are under `canvas.loops`, each with a `title` and a `says`, and each equation in
   `mky.off_loops(spec)` is there for a reason.
7. `mky.render(spec, result=mky.run(spec))` shows a canvas with nothing overlapping or too small to read, and plots that show what their titles say
   (section 9). The same goes for each tab, with `tab='Dashboard'`.
8. Each `start_here` step does what it says when you run it.

## 17. Discrete time, data and estimation

**Skip this section unless your model has `type: discrete`, reads data or estimates its coefficients.**

### Discrete time

With `type: discrete` a model moves one period at a time, as most textbook stock-flow models are written. This is model SIM from Godley and Lavoie:

```yaml
name: Model SIM
type: discrete
description: Government spending of 20 starts in period 2 and works through income and wealth.
reference: Godley and Lavoie (2007), Monetary Economics, chapter 3

parameters:
  alpha_1: {default: 0.6, range: [0, 1], description: Propensity to consume out of income}
  alpha_2: {default: 0.4, range: [0, 1], description: Propensity to consume out of wealth}
  theta:   {default: 0.2, range: [0, 1], description: Tax rate}
  G_0:     {default: 20, range: [0, 40], description: Government spending from period 2}

state_variables:
  H:   {initial: 0, description: Money held by households}
  V_h: {initial: 0, description: Household net worth}
  V_g: {initial: 0, description: Government net worth}

equations:
  G:  {formula: "Piecewise((0, t < 2), (G_0, True))", description: Government spending}
  Y:  {formula: C + G, description: Output}
  T:  {formula: theta * Y, description: Taxes}
  YD: {formula: Y - T, description: Disposable income}
  C:  {formula: alpha_1 * YD + alpha_2 * H(-1), description: Consumption}

godley_tables:
  tables:
    - name: Households
      asset_columns: [{name: H}]
      equity_column: {name: V_h}
      flows:
        - {label: Government spending, entries: {H: G, V_h: G}}
        - {label: Taxes, entries: {H: -T, V_h: -T}}
    - name: Government
      liability_columns: [{name: H}]
      equity_column: {name: V_g}
      flows:
        - {label: Government spending, entries: {H: G, V_g: -G}}
        - {label: Taxes, entries: {H: -T, V_g: T}}

minsky_plots:
  widgets:
    - title: Output and consumption
      ports: {y_left: [{variable: Y, label: Output}, {variable: C, label: Consumption}]}

simulation: {t0: 1, tmax: 60, time_unit: period}
```

**Stocks.** In a formula, `H` is the balance at the end of the current period and `H(-1)` the balance it opened with. The table says that
`H = H(-1) + G - T`, so do not write it again. Consumption out of last period's wealth needs `H(-1)`.

```
 period 1              period 2              period 3
 ├─ H(-1) opening      ├─ H(-1)              ├─ H(-1)
 │  flows G, T         │  flows              │
 └─ H closing ─────────┘─ H ─────────────────┘
```

Minsky, plots and `run` show a stock at its **opening** balance. To show the closing one, give it an equation: `H_close: H`.

**Equations that depend on each other.** Above, `C` depends on `Y` and `Y` on `C` in the same period. The compiler adds the equations that solve this:
exactly if they are linear, otherwise by four rounds of correction starting from last period's values. `Y_gap` shows what is left over: 0, apart from
rounding. A circle that is not linear needs a value other than 0 to start from, given by the data or by `initial` on the equation.

**Before the first period.** A lag of an equation needs a value to start from: `C: {formula: ..., initial: 80}`. It comes from the data if there are any,
and is 0 if not.

**Time.** `t` starts at `t0` and moves by 1, or by 0.25 with `sample: {frequency: 4}`. Rates are per period too, so a quarterly model charges `r / 4`
when `r` is an annual rate.

### Data

```yaml
data:
  file: us.csv
  series: [C, G, Y]              # columns to use; all of them if left out
sample:
  start: 1992Q1                  # first period simulated; default is the first in the file
  end: 2025Q4                    # sets tmax; default is the last in the file
```

- The first column holds the periods: `1992`, `1992Q1`, `1992M01`, `1992-01` or `1992-01-31`. They must follow each other without gaps. Leave a cell
  empty where a value is missing.
- `series: {C: PCEC, G: GCE}` gives columns names of your own.
- Pass the file as text, `mky.build(spec, files={'us.csv': text})`; from pandas, `text` is `frame.to_csv()`. From a terminal the file is read for you,
  relative to the current folder. The data are stored inside the `.mky`, which needs no other file afterwards.
- **Data do not drive the model by themselves.** `G: observed(G)` makes `G` follow its data. If `G` has another equation, its data are used only for
  estimates, lags and comparison, for example in `G_actual: observed(G)`.
- `observed(Y)` also works when `Y` is not in the file but is an identity between series that are, such as `Y: C + I + G`.
- Stocks in the data are taken as measured at the end of each period.
- Use the same units throughout. Quarterly data often come at annual rates: divide the flows by 4 before accumulating them into stocks.

### Estimates

```yaml
estimates:
  cons:
    y: dlog(C)
    x: {b_0: 1, b_1: dlog(YD), b_2: log(YD(-1) / C(-1))}
    from: 1992Q1                 # default: the first period with every value
    to: 2019Q4                   # default: the last

equations:
  C: C(-1) * exp(fitted(cons))
```

Each entry is a least squares regression that Minsky works out from the stored data when the model starts. `x` names each coefficient and its
regressor; exactly one must be the constant, written `1`. `fitted(cons)` is the right-hand side with the model's own current values, in the units of
`y`: here the growth of `C`. These become variables of the model:

| Name | Holds |
|---|---|
| `b_1`, `b_1_se`, `b_1_t` | Coefficient, standard error, t-statistic |
| `cons_R2`, `cons_DW`, `cons_n` | R-squared, Durbin-Watson, number of observations |
| `cons_residual` | Residual in the current period |

`mky.estimates(spec, files)` gives the same numbers without Minsky, and `python mky.py estimates model.yml` prints them:

```python
found = mky.estimates(spec, files)
found['cons']['R2'], found['cons']['DW'], found['cons']['observations']
found['cons']['coefficients']['b_1']          # {'value': ..., 'se': ..., 't': ...}
```

**Look at them before trusting a simulation:** signs, standard errors, and a Durbin-Watson far from 2.

- Regressors can use `+ - * /`, powers, `log`, `exp`, `sqrt`, `abs`, lags, `d` and `dlog`. For a dummy or anything else, write an equation and use its
  name: `D_2008: "Piecewise((1, t >= 2008 and t < 2010), (0, True))"`.
- For a trend use `t - 2000`, not `t`, which loses accuracy.
- Only least squares is available: no instruments, no tests for cointegration, and standard errors that assume independent residuals of equal
  variance. Estimate anything more demanding elsewhere and enter the results as `parameters`.

### Coefficients that move

In a discrete model, `forget` or `window` estimates an equation again every period, on the data up to the period before:

```yaml
estimates:
  cons:
    y: dlog(C)
    x: {b_0: 1, b_1: dlog(YD)}
    forget: 0.98                 # each period counts 2% less than the one after it; 1 counts all alike
    to: 2019Q4                   # the last period to learn from; default: the last with data
    after: hold                  # then keep the last coefficients, the default, or go on with: model
```

- `window: 40` uses the last 40 periods and nothing older. Use one of the two.
- The first estimate needs data from before the first period simulated: as many periods as the window, or one more than there are coefficients. Start
  `sample` later than the data.
- `b_1`, `b_1_se` and `b_1_t` are then paths. Plot them: how far a coefficient drifts says how far to trust it. `cons_R2` and `cons_DW` are not worked out.
- `after: model` goes on estimating from what the model itself produces. That teaches it nothing: the coefficients stay where they are while their
  standard errors shrink.
- Coefficients that move fit the past better. That does not make them forecast better: compare with the fixed ones on periods neither has seen.

**A parameter that moves for a reason is an equation, not an estimate:** `c_1: {formula: 0.8 - 0.1 * debt_ratio}`, or a stock if it adjusts gradually.

### History, forecasts and scenarios

Every model with estimates gets a parameter `use_residuals`:

| `use_residuals` | Result |
|---|---|
| 0, the default | The equations on their own from the first period. Compare with `observed()` to judge the model |
| 1 | Residuals are added back, so the model reproduces the data exactly while they last, then carries on by itself |

**To forecast,** add rows to the CSV for the coming periods with the series the model takes as given, such as `G`, and leave the others empty. Run with
`use_residuals: 1`. A series used past its last value is missing, and so is everything that depends on it.

**For a scenario,** add a parameter that is 0 in the baseline, `G: observed(G) + G_extra` or `C(-1) * exp(fitted(cons) + shock)`, and change it under
`scenarios`. `from` and `until` are years here, so the second quarter of 2008 is 2008.25. An estimated coefficient cannot be set, because it is calculated.

### Data in continuous time

`data`, `estimates`, `observed()` and `fitted()` also work with `type: continuous`. Values between two periods are read off a straight line. Lags, `d` and
`dlog` can be used inside `estimates` but not in `equations`, so estimate a relation between levels and let a stock close on it:
`{state_for: Cons, formula: speed * (C_target - Cons)}`, with `C_target` built from the coefficients. Flows in the data are per period, so multiply by
the periods in a year before they enter a stock.

### Data sources

In continuous time a data source feeds a few points straight into a flow, which is simplest for a path you make up. Its `target` must not also appear in
`equations`. Values between points are interpolated in a straight line, and the nearest value is held before the first and after the last.

```yaml
data_sources:
  - name: Policy rate
    target: r_P
    description: Central bank rate
    source:
      inline: {0: 0.02, 5: 0.02, 6: 0.05, 20: 0.03}
```

For a CSV, pass its text to the compiler: `mky.build(spec, files={path: text})`.

```yaml
data_sources:
  - name: GDP growth
    target: g_data
    source:
      csv:
        path: macro.csv
        time_column: date
        value_column: gdp_growth
        time_mode: year_frac         # number, index, normalized or year_frac
        time_format: "%Y-%m-%d"
```

| `time_mode` | Time of each row |
|---|---|
| `number` (default) | The number in `time_column` |
| `index` | 0, 1, 2, ... times `time_unit` |
| `normalized` | Spread evenly from 0 to 1 |
| `year_frac` | The date as a year, so mid-2020 is 2020.5 |

With `year_frac`, set `simulation.t0` to the first year. Rows with an empty value are skipped.

### A complete estimated model

```yaml
name: US national income, annual
type: discrete
description: Consumption and taxes estimated on US data; spending, investment and the current account are given.
reference: BEA national accounts and US Treasury, through FRED

data: {file: us_annual.csv}          # every column after the first
sample: {start: 1992}                # the first year simulated

estimates:
  cons:
    y: dlog(C)
    x: {b_0: 1, b_1: dlog(YD), b_2: log(YD(-1) / C(-1))}
    to: 2019
  tax:
    y: tax_rate
    x: {t_0: 1, t_1: tax_rate(-1), t_2: dlog(Y)}
    to: 2019

state_variables:
  B:   {initial: data, description: Government debt held by the private sector}
  N:   {initial: data, description: Net claims on the rest of the world}
  V:   {initial: B + N, description: Private net financial wealth}
  E_g: {initial: -B, description: Government net worth}
  E_r: {initial: -N, description: Rest of the world net worth}

equations:
  I:  {formula: observed(I), description: Private investment}
  G:  {formula: observed(G), description: Government purchases}
  CA: {formula: observed(CA), description: Current account}
  Y:  {formula: C + I + G + CA, description: National income}
  C:  {formula: C(-1) * exp(fitted(cons)), description: Consumption}
  tax_rate: {formula: T / Y, description: Taxes net of transfers per unit of income}
  T:  {formula: Y * fitted(tax), description: Taxes net of transfers}
  YD: {formula: Y - T, description: Private disposable income}
  Y_actual: {formula: observed(Y), description: National income in the data}
  debt_ratio: {formula: B / Y, description: Closing debt to income}

godley_tables:
  tables:
    - name: Private
      asset_columns: [{name: B}, {name: N}]
      equity_column: {name: V}
      flows:
        - {label: Government purchases, entries: {B: G, V: G}}
        - {label: Net taxes, entries: {B: -T, V: -T}}
        - {label: Current account, entries: {N: CA, V: CA}}
    - name: Government
      liability_columns: [{name: B}]
      equity_column: {name: E_g}
      flows:
        - {label: Government purchases, entries: {B: G, E_g: -G}}
        - {label: Net taxes, entries: {B: -T, E_g: T}}
    - name: Rest of the world
      liability_columns: [{name: N}]
      equity_column: {name: E_r}
      flows:
        - {label: Current account, entries: {N: CA, E_r: -CA}}

minsky_plots:
  widgets:
    - title: National income
      ports: {y_left: [{variable: Y, label: Model}, {variable: Y_actual, label: Data}]}
    - title: Debt to income
      ports: {y_left: [{variable: debt_ratio, label: Debt / income}]}

simulation: {time_unit: year}
```

The data, `us_annual.csv`, in billions of dollars. The first row only supplies the opening stocks:

```csv
year,C,I,G,CA,T,B,N
1989,,,,,,2245,-34
1990,3809,993,1239,-75,912,2572,-109
1991,3943,944,1299,8,912,2959,-101
1992,4198,1013,1344,-46,870,3433,-147
1993,4452,1107,1365,-79,923,3875,-226
1994,4721,1256,1402,-116,1034,4243,-342
1995,4963,1317,1449,-106,1091,4601,-448
1996,5245,1432,1493,-115,1207,4887,-563
1997,5537,1596,1547,-130,1367,5067,-693
1998,5877,1737,1612,-205,1526,5153,-898
1999,6284,1887,1720,-277,1670,5203,-1175
2000,6767,2038,1826,-397,1859,5170,-1572
2001,7074,1935,1950,-391,1749,5371,-1963
2002,7349,1930,2089,-455,1504,5956,-2418
2003,7741,2027,2211,-528,1468,6699,-2946
2004,8232,2281,2338,-638,1624,7413,-3584
2005,8769,2535,2475,-751,1883,8005,-4335
2006,9277,2701,2624,-819,2149,8480,-5154
2007,9747,2673,2791,-741,2199,9072,-5895
2008,10050,2478,2983,-704,1880,10175,-6599
2009,9891,1930,3076,-383,1163,12088,-6982
2010,10260,2165,3156,-440,1274,13970,-7422
2011,10699,2333,3148,-460,1419,15699,-7882
2012,11047,2622,3136,-424,1626,17209,-8306
2013,11388,2838,3133,-351,2135,18207,-8657
2014,11874,3074,3169,-375,2247,19129,-9032
2015,12297,3288,3233,-423,2384,19978,-9455
2016,12727,3278,3303,-401,2284,20997,-9856
2017,13291,3468,3397,-378,2529,21865,-10234
2018,13934,3725,3590,-441,2326,23129,-10675
2019,14438,3894,3786,-447,2342,24573,-11122
2020,14231,3763,3999,-565,799,27773,-11687
2021,16115,4249,4224,-868,1383,30614,-12555
2022,17671,4844,4463,-982,3489,31588,-13537
2023,18773,5026,4790,-941,2589,33789,-14478
2024,19822,5306,5134,-1194,2780,36143,-15672
2025,20870,5557,5355,-1167,3104,38394,-16839
```

In these data the stocks accumulate exactly the flows of the tables: `B` grows by `G - T` and `N` by `CA`. Published balance sheets also contain
revaluations. Give those a row of their own, or the model's stocks will drift from the data.

## 18. Agents

**Skip this section unless your model has many people, firms or banks, each with numbers of its own, or you want to find settings that match data.**

Use agents if the answer depends on who has what: who finds work, which bank fails, how wealth spreads, how one failure leads to another. If averages would
give the same answer, a model of sectors is shorter, faster and easier to explain. Test that: run both, or make all agents alike and see what changes.

### A complete model

```yaml
name: A town of five hundred
type: discrete
description: >-
  Everyone spends a share of their money and of last month's income. What the town buys decides how many hours are worked, and people line up
  for them in random order. The accounts of each person and the balance sheets of the town agree to the last cent.
agents: {people: 500}
parameters:
  G:     {default: 100, range: [50, 200], short_description: Public spending, description: What the government buys each month}
  tax:   {default: 0.2, range: [0.1, 0.5], short_description: Tax rate, description: Share of wages}
  c_Y:   {default: 0.7, range: [0.4, 0.9], short_description: Spending from income, description: Share of last month's income}
  c_M:   {default: 0.3, range: [0.1, 0.6], short_description: Spending from savings, description: Share of money held}
  hours: {each: people, default: "1 + uniform(people)", short_description: Hours offered, description: "By each person, in units of output. The wage is 1"}
state_variables:
  M:   {each: people, initial: 0.9, short_description: Money of each person, description: In the bank}
  Dep: {initial: sum(M), short_description: Money of all, description: What the government owes}
  E_P: {short_description: Net worth of people, description: Their money}
  E_G: {short_description: Net worth of government, description: Its debt as a minus}
equations:
  # each person
  spend: {formula: "c_Y * income(-1) + c_M * M(-1)", short_description: Spending of each person, description: From income and savings}
  line:  {formula: "turns(hours, people)", short_description: Hours before me, description: "Of those ahead of each person in the line for work, which is drawn anew each month"}
  work:  {formula: "Max(0, Min(hours, Y - line))", short_description: Hours worked, description: Until all the work is given out}
  income: {formula: "(1 - tax) * work", initial: 0.8, short_description: Income of each person, description: After tax}
  # the town
  Cons:  {formula: sum(spend), short_description: Spending, description: By everyone}
  Y:     {formula: "Min(Cons + G, sum(hours))", short_description: Output, description: "What is bought, as long as there are hours for it"}
  Tax:   {formula: "tax * sum(work)", short_description: Taxes, description: On all wages}
  Bought: {formula: "Y - Cons", short_description: Bought by government, description: Less than it wants if everyone works}
  # what to watch
  idle:  {formula: "1 - Y / sum(hours)", short_description: Hours without work, description: As a share of those offered}
  low:   {formula: "quantile(M, 0.1, people)", short_description: Poorest tenth, description: Money that a tenth of the people do not go above}
  high:  {formula: "quantile(M, 0.9, people)", short_description: Richest tenth, description: Money that only a tenth of the people go above}
  apart: {formula: Abs(Dep - sum(M)), short_description: Accounts that differ, description: The balance sheet against the sum over everyone}
derivatives:
  - {state_for: M, formula: income - spend}
godley_tables:
  tables:
    - {name: People, description: Everyone in the town., account: Dep, asset_columns: [Dep], equity_column: E_P}
    - {name: Government, description: It pays by owing more., account: Dep, liability_columns: [Dep], equity_column: E_G}
payments:
  - {label: Wages for public work, from: Government, to: People, amount: Bought}
  - {label: Taxes, from: People, to: Government, amount: Tax}
scenarios:
  baseline: {}
  cuts: {G: 80, from: 40, description: The government buys a fifth less}
expect:
  - {scenario: baseline, measure: max apart, below: 0.000001, says: The balance sheets match the sum over everyone}
  - {scenario: cuts, measure: last idle, minus: baseline, above: 0.05, says: Cuts leave more people without work}
  - {scenario: baseline, measure: last high, above: 1, says: "People who started alike end up with more or less, by luck alone"}
stress: {seed: [1, 1000], G: [70, 130], c_Y: [0.5, 0.8]}
minsky_plots:
  widgets:
    - {title: Hours without work, description: As a share of those offered., ports: {y_left: [{variable: idle, label: Without work}]}}
    - {title: Money, description: Four people out of 500., ports: {y_left: [{variable: M, label: Person, agents: [0, 1, 2, 3]}]}}
    - {title: Poor and rich, description: The range that holds most people., ports: {y_left: [{variable: low, label: Poorest tenth}, {variable: high, label: Richest tenth}]}}
canvas:
  loops:
    - {title: Spending gives work, through: [spend, Cons, Y, work, income], says: "What people buy gives others work, and they spend what they earn."}
  controls: [G, tax, c_Y]
  start_here:
    - "Press Play. All start with the same money. Luck in the line for work sets them apart."
    - "Set scenario to 1, then Reset and Play. The government buys less from month 40, and more hours find no work."
  sections:
    - {title: Each person, equations: [spend, line, work, income]}
    - {title: The town, equations: [Cons, Y, Tax, Bought]}
    - {title: What to watch, equations: [idle, low, high, apart]}
simulation: {t0: 0, tmax: 120, time_unit: month}
```

### What is new

| Part | Says |
|---|---|
| `agents: {people: 500, firms: 40}` | The kinds of agents, and how many of each there are. `people` is then also their numbers, 0 to 499, in a formula |
| `each: people` | On a parameter or stock: every one of them has a value of its own. `each: [people, firms]` has one for each pair |
| `default`, `initial` | The same number for all, or a formula such as `"1 + uniform(people)"`, worked out once and saved in the file. It can use numbers, what stands above it and every function below but `match` and `survive`, but none of your own under `functions`. A parameter without `each` is always a plain number |
| `values: [0.1, 0.5, 0.9]` | In place of `default` or `initial`: one number for each agent, in order |

Equations need no `each`. One that uses a value of each person gives a value for each person, and one that uses people and firms gives a value for each pair.
In continuous time agents can differ and pull at each other, but they cannot line up or draw random numbers once the run has started. Those need `type: discrete`.
Leave `check_units` off: Minsky does not let `sum` and its like add up anything that has a unit.

The same few lines, with payments that agents decide on, in continuous time:

```yaml
type: continuous
agents: {people: 500}
parameters:
  pace: {each: people, default: "0.5 + uniform(people)"}        # a year, how fast each closes the gap
  goal: {default: 2, range: [0, 5]}
state_variables:
  M: {each: people, initial: 1}
  Dep: {initial: sum(M)}
equations:
  save: {formula: "pace * (goal - M)"}                          # no (-1) and no = M(-1) + ...: these are rates
  Saving: {formula: sum(save)}
derivatives:
  - {state_for: M, formula: save}
payments:
  - {label: Saving, from: Bank, to: People, amount: Saving}     # the tables are those of any other model
```

Minsky works out the flows of a table before all else, so here the file also holds copies of the totals, named `Saving_0` and `Saving_T`, under "For the balance sheets".

### Functions over agents

| Formula | Gives |
|---|---|
| `sum(x)`, `mean(x)`, `infimum(x)`, `supremum(x)` | One number for the economy |
| `sum(x, firms)` | The sum over firms only. What is left has a value for each of the others: `sum(loan * (bank == banks), firms)` is what each bank has lent |
| `size(people)` | How many there are |
| `gather(price, shop)` | For each person, the price of the shop whose number is in `shop`. It must be from 0 to the number of shops less 1 |
| `bank == banks` | 1 where the number of a firm's bank is that of the bank, and 0 elsewhere: who belongs to whom |
| `uniform(people)`, `normal(people)` | A random number for each person in each period, even between 0 and 1, or with mean 0 and standard deviation 1. `uniform()` is one for all, and `uniform(banks, firms)` one for each pair |
| `uniform(people, 7)` | The same numbers wherever 7 is written. Without it every call draws others |
| `turns(x, people)` | How much `x` stands before each person if they line up in random order, drawn anew each period. `turns(1, people)` is how many people |
| `ahead(x)`, `ahead(x, price, shops)` | The same in the order of their numbers, or from the lowest price to the highest |
| `match(want, before, supply, ahead_of_it)` | What each pair trades if buyers and sellers stand in two lines. Sum it over one side to get what the other got |
| `pick(weight, shops, people)` | For each person the number of a shop, drawn with odds in proportion to `weight` |
| `quantile(x, 0.9, people)` | The value that 90% do not go above. The share can also have several values, as with `values: [0.1, 0.5, 0.9]` |
| `rank(x, people)` | The place of each by `x`, from 0 for the lowest |
| `survive(weight, tries)` | For each try, the number of the one that takes its place, so that each gets copies in proportion to its weight |
| `relabel(x, firms)` | The values of one kind given to another of the same number: the first to the first, the second to the second |

### Recipes

`town` is the model above, and `economy` the one under "A complete economy", where each of these works beside the others.

| Want | Write | In |
|---|---|---|
| Share out what is short | `Max(0, Min(hours, Y - turns(hours, people)))`: each gets what is left when his turn comes, and not more than he wants. The same goes for goods, loans and jobs | `town` |
| Some go first | `line: stay * turns(stay, people) + (1 - stay) * (sum(stay) + turns(1 - stay, people))`, with `stay` at 1 for those who keep their place | `economy` |
| Add up by group | Give each agent the number of its group. `sum(x * (bank == banks), firms)` is the total of each bank, and `gather(y, bank)` hands something of the bank back to its firms | `economy` |
| Banks that ration credit | `room` is what their capital allows less what they have lent, `grant` is `Min(1, room / what their firms ask for)`, and a firm gets `ask * gather(grant, bank)` | `economy` |
| Losses that spread | A loan written off takes capital from the bank, and its other firms find less `room`. Or the bank raises its rate: `r_b: r_0 + react * Max(0, rule - E(-1) / L_b)`, and firms pay `gather(r_b, bank)` | `economy` |
| Shoppers who compare prices | `pull: exp(-look * P(-1) / mean(P(-1)))`, and each firm gets `sum(want) * pull / sum(pull)`. To send each person to one shop use `pick(pull, shops, people)` | `economy` |
| Owners | `owner: {each: firms, default: "floor(size(people) * uniform(firms))"}`, and each person gets `sum(div_f * (owner == people), firms)` | `economy` |
| Loans between banks | The other side needs a name of its own: `agents: {banks: 30, peers: 30}` and a stock `X: {each: [banks, peers]}`, lent by the first to the second. Each bank lent `sum(X(-1), peers)` and owes `relabel(sum(X(-1), banks), banks)`. With `failed` at 1 for banks that fail, each loses `sum(X(-1) * relabel(failed, peers), peers)` | |
| Who knows whom | As with owners, each agent holds the number of a friend: `gather(x(-1), friend)` is what the friend did. Two friends take two parameters | |

**Entry and exit:** Minsky cannot change how many agents there are, so a new firm takes the place of one that fails. With `failed` at 1 for those:

- its loan goes: `bad: L(-1) * failed`, which also leaves the capital of its bank, and the tables by a payment with only `changes: {Loans: -sum(bad)}`
- what it planned starts afresh: a stock changes by `failed * (start - x(-1)) + (1 - failed) * ...`
- money for the new firm comes from somebody: `start * failed` is added to `F`, and a payment of `sum(start * failed)` goes from People to Firms
- it does nothing else in that period: `target`, interest, repayment and dividends are all times `(1 - failed)`

### Agents and balance sheets

Tables hold one number in each cell, so they get totals, which can stand in the payment itself: `amount: tax * sum(earned)`. The stocks of the agents move
by `derivatives`, and the totals by `payments`. Both must tell the same story, so go through them side by side: each payment is a `sum` of something that
also stands in the derivative of the one who pays and of the one who is paid. One equation and one claim keep it true: `apart: Abs(Dep - sum(M))`, and `max apart`
close to 0 under `expect`. If it is not, run the first period alone and see which
total moved by something else than the sum of its agents. A random number in an amount is drawn once for the whole payment.
What agents of one kind pay each other changes no table, so it stands in their derivatives only.

**Opening at rest:** nobody can work out by hand what thousands of agents hold in the long run. Open near it with a formula, such as savings in proportion to income, let the run
settle, and start the scenario after that: `t_shock: 60`, and `from 60` in every measure. If settling takes too long, run once to the end, take what the agents hold there from
`distribution`, and give it under `values`.

### A complete economy

Three kinds of agents, four balance sheets, and two loops that meet: wages are spent and give others work, and failures make banks lend less.

```yaml
name: People, firms and banks
type: discrete
description: >-
  Two hundred people work for and buy from twenty firms, which borrow from four banks. A firm that owes more than it has fails, its bank loses the
  loan, and a bank short of capital lends less to its other firms. Every account is kept for each of them, and the balance sheets hold the totals.
agents: {people: 200, firms: 20, banks: 4}
parameters:
  rule:   {default: 0.1, range: [0.03, 0.3], short_description: Capital rule, description: Bank capital needed for each unit of loans}
  tax:    {default: 0.2, range: [0.1, 0.4], short_description: Tax rate, description: Share of wages and dividends}
  dole:   {default: 0.5, range: [0.2, 0.8], short_description: Unemployment pay, description: As a share of the wage}
  look:   {default: 4, range: [0, 10], short_description: Hunt for bargains, description: "At 0 price does not matter. The higher this is, the more shoppers go to cheap firms"}
  quit:   {default: 0.1, range: [0, 0.5], short_description: Workers who leave, description: Share of those with a job who go back to the line}
  r_L:    {default: 0.02, range: [0, 0.05], short_description: Loan rate, description: Each quarter}
  repay:  {default: 0.1, range: [0.05, 0.5], short_description: Repayment, description: Share of a loan paid back each quarter}
  payout: {default: 0.5, range: [0, 1], short_description: Share paid out, description: Of the money a firm does not need for wages}
  c_Y:    {default: 0.8, range: [0.5, 1], short_description: Spending from income, description: Share of last quarter's income}
  c_M:    {default: 0.2, range: [0.05, 0.5], short_description: Spending from savings, description: Share of money held}
  wage:   {default: 1, short_description: Wage, description: "The same everywhere, and the measure of all prices"}
  bank:   {each: firms, default: "firms - size(banks) * floor(firms / size(banks))", short_description: My bank, description: "Number of each firm's bank: 0, 1, 2, 3, 0, 1 and so on"}
  owner:  {each: firms, default: "floor(size(people) * uniform(firms))", short_description: My owner, description: Number of the person who gets the dividends}
state_variables:
  M:     {each: people, initial: 1.5, short_description: Money of each person, description: In the bank}
  F:     {each: firms, initial: 6, short_description: Money of each firm, description: In the bank}
  L:     {each: firms, initial: 5, short_description: Loan of each firm, description: What it owes its bank}
  P:     {each: firms, initial: "1.2 + 0.1 * uniform(firms)", short_description: Price of each firm, description: For the next quarter}
  S_e:   {each: firms, initial: "8 + 2 * uniform(firms)", short_description: Expected sales, description: "Of each firm, in goods. One worker makes one"}
  E:     {each: banks, initial: "0.6 * size(firms) / size(banks)", short_description: Capital of each bank, description: Its own money}
  Loans: {initial: sum(L), short_description: All loans, description: What firms owe}
  Dep_P: {initial: sum(M), short_description: Deposits of people, description: All their money}
  Dep_F: {initial: sum(F), short_description: Deposits of firms, description: All their money}
  Res:   {initial: "sum(M) + sum(F) + sum(E) - sum(L)", short_description: Public debt, description: Held by banks as reserves}
  E_B:   {short_description: Net worth of banks, description: Their capital}
  E_F:   {short_description: Net worth of firms, description: Money less loans}
  E_P:   {short_description: Net worth of people, description: Their money}
  E_G:   {short_description: Net worth of government, description: Its debt as a minus}
equations:
  # credit
  failed: {formula: "L(-1) > F(-1)", short_description: Is the firm broke, description: "1 if it owes more than it has. The loan is written off, and a new firm goes on with the money that is left"}
  target: {formula: "S_e(-1) * (1 - failed)", short_description: Planned output, description: What a firm expects to sell}
  ask:    {formula: "Max(0, wage * target - F(-1))", short_description: Loan wanted, description: Wages that a firm cannot pay from its own money}
  client: {formula: bank == banks, short_description: Who banks where, description: 1 where a firm is a client of a bank}
  L_b:    {formula: "sum(L(-1) * client, firms)", short_description: Loans of each bank, description: To all its firms}
  room:   {formula: "Max(0, E(-1) / rule - L_b)", short_description: Room to lend, description: What the capital rule still allows each bank}
  grant:  {formula: "Min(1, room / Max(0.000001, sum(ask * client, firms)))", short_description: Share granted, description: Of what its firms ask for}
  lend:   {formula: "ask * gather(grant, bank)", short_description: New loan, description: What a firm asked for times what its bank grants}
  # work
  hire:   {formula: "Min(target, (F(-1) + lend) / wage)", short_description: Workers wanted, description: As many as the firm can pay}
  staff:  {formula: "Max(0, Min(hire, size(people) - turns(hire, firms)))", short_description: Workers of each firm, description: Firms hire in random order until nobody is left}
  stay:   {formula: "And(work(-1) > 0.5, uniform(people) > quit)", short_description: Keeps the job, description: 1 for those who worked and do not leave}
  line:   {formula: "stay * turns(stay, people) + (1 - stay) * (sum(stay) + turns(1 - stay, people))", short_description: Workers before me, description: "Those who keep their job come first, then everyone else in random order"}
  work:   {formula: "Max(0, Min(1, sum(staff) - line))", initial: 1, short_description: Has a job, description: As long as there are jobs for those in line}
  # shopping
  want:   {formula: "Min(M(-1), c_Y * income(-1) + c_M * M(-1))", short_description: Spending planned, description: By each person}
  pull:   {formula: "exp(-look * P(-1) / mean(P(-1)) + 0.2 * normal(firms))", short_description: Pull of each firm, description: "Strong for a cheap firm, with some luck"}
  asked:  {formula: "sum(want) * pull / sum(pull)", short_description: Money of its shoppers, description: What they would spend at each firm}
  sales:  {formula: "Min(asked, P(-1) * staff)", short_description: Sales of each firm, description: No more than it made}
  spend:  {formula: "Max(0, Min(want, sum(sales) - turns(want, people)))", short_description: Spending of each person, description: The last in line find the shops empty}
  # paying
  cash:   {formula: "F(-1) + lend - wage * staff + sales", short_description: Money before interest, description: Of each firm}
  int_f:  {formula: "Min(r_L * L(-1) * (1 - failed), cash)", short_description: Interest of each firm, description: No more than it has}
  back:   {formula: "Min(repay * L(-1) * (1 - failed), cash - int_f)", short_description: Loan paid back, description: By each firm}
  div_f:  {formula: "payout * Max(0, cash - int_f - back - wage * S_e(-1)) * (1 - failed)", short_description: Dividend of each firm, description: From money it does not need for wages}
  bad:    {formula: "L(-1) * failed", short_description: Loan written off, description: The whole loan of a firm that is broke}
  left_b: {formula: "E(-1) + sum((int_f - bad) * client, firms)", short_description: Capital left, description: "Of each bank, after interest and losses"}
  help_b: {formula: "Max(0, 0.2 * size(firms) / size(banks) - left_b)", short_description: Rescue of each bank, description: The government tops it up when too little is left}
  div_b:  {formula: "0.2 * Max(0, left_b - 1.5 * rule * L_b)", short_description: Dividend of each bank, description: From capital it does not need}
  earned: {formula: "wage * work + sum(div_f * (owner == people), firms) + sum(div_b) / size(people)", short_description: Income before tax, description: "Wage, dividends of the firms I own, and my share of what banks pay out"}
  income: {formula: "(1 - tax) * earned + dole * wage * (1 - work)", initial: 1, short_description: Income of each person, description: After tax}
  # what to watch
  jobless: {formula: "1 - mean(work)", short_description: Unemployment, description: Share of people without work}
  fails:   {formula: sum(failed), short_description: Firms that fail, description: This quarter}
  refused: {formula: "1 - sum(lend) / Max(0.000001, sum(ask))", short_description: Loans refused, description: Share of what firms asked for}
  Rescue:  {formula: sum(help_b), short_description: Bank rescues, description: Paid by the government}
  apart:   {formula: "Abs(Dep_P - sum(M)) + Abs(Dep_F - sum(F)) + Abs(Loans - sum(L)) + Abs(E_B - sum(E))", short_description: Accounts that differ, description: The balance sheets against the sums over everyone}
derivatives:
  - {state_for: M, formula: income - spend}
  - {state_for: F, formula: cash - int_f - back - div_f - F(-1)}
  - {state_for: L, formula: lend - back - bad}
  - {state_for: E, formula: left_b - div_b + help_b - E(-1)}
  - {state_for: P, formula: "0.04 * uniform(firms) * P(-1) * ((asked > sales) * (P(-1) < mean(P(-1))) - (asked < 0.95 * P(-1) * staff) * (P(-1) > 1.05 * wage))"}
  - {state_for: S_e, formula: "failed * (0.5 * size(people) / size(firms) - S_e(-1)) + (1 - failed) * 0.4 * (asked / P(-1) - S_e(-1))"}
godley_tables:
  tables:
    - {name: Banks, description: Four banks as one., asset_columns: [Loans, Res], liability_columns: [Dep_P, Dep_F], equity_column: E_B}
    - {name: Firms, description: Twenty firms as one., account: Dep_F, asset_columns: [Dep_F], liability_columns: [Loans], equity_column: E_F}
    - {name: People, description: Everyone., account: Dep_P, asset_columns: [Dep_P], equity_column: E_P}
    - {name: Government, description: It pays by adding to the reserves of banks., account: Res, liability_columns: [Res], equity_column: E_G}
payments:
  - {label: Wages, from: Firms, to: People, amount: wage * sum(staff)}
  - {label: Spending, from: People, to: Firms, amount: sum(spend)}
  - {label: New loans, from: Banks, to: Firms, amount: sum(lend), for: Loans}
  - {label: Loans paid back, from: Firms, to: Banks, amount: sum(back), for: Loans}
  - {label: Interest, from: Firms, to: Banks, amount: sum(int_f)}
  - {label: Dividends of firms, from: Firms, to: People, amount: sum(div_f)}
  - {label: Dividends of banks, from: Banks, to: People, amount: sum(div_b)}
  - {label: Taxes, from: People, to: Government, amount: tax * sum(earned)}
  - {label: Unemployment pay, from: Government, to: People, amount: dole * wage * sum(1 - work)}
  - {label: Bank rescues, from: Government, to: Banks, amount: Rescue}
  - {label: Loans written off, changes: {Loans: -sum(bad)}}
scenarios:
  baseline: {}
  low capital rule: {rule: 0.05, description: Banks may lend twice as much for the same capital}
expect:
  - {scenario: baseline, measure: max apart, below: 0.000001, says: The balance sheets match the sums over everyone}
  - {scenario: baseline, measure: sd jobless from 50, above: 0.02, says: "Unemployment goes up and down, with no shock from outside"}
  - {scenario: low capital rule, measure: mean refused from 50, minus: baseline, below: -0.1, says: Fewer loans are refused}
  - {scenario: low capital rule, measure: mean Rescue from 50, minus: baseline, above: 1, says: "But more of them go bad, and the government pays for it by rescuing banks"}
stress: {seed: [1, 1000], tax: [0.1, 0.3], look: [0, 8], payout: [0.2, 1], quit: [0, 0.3]}
minsky_plots:
  widgets:
    - {title: Work and credit, description: "No shock comes from outside.", ports: {y_left: [{variable: jobless, label: Unemployment}, {variable: refused, label: Loans refused}]}}
    - {title: Failures and rescues, description: "Banks lose the loans of firms that fail.", ports: {y_left: [{variable: fails, label: Firms that fail}], y_right: [{variable: Rescue, label: Bank rescues}]}}
    - {title: Capital of each bank, description: "Losses pull it down, and a bank without room lends nothing.", ports: {y_left: [{variable: E, label: Bank, agents: [0, 1, 2, 3]}]}}
canvas:
  loops:
    - {title: Jobs pay for what keeps jobs, through: [hire, staff, work, earned, income, want, asked, S_e, target], says: "Wages are spent, sales tell firms what to plan, and plans decide who works."}
    - {title: Losses tighten credit, through: [E, room, grant, lend, L, failed, bad, left_b], says: "A failed firm takes capital from its bank, which then lends less to others."}
  controls: [rule, tax, payout, look]
  start_here:
    - "Press Play. Unemployment rises and falls, though nothing hits the economy from outside."
    - "Set scenario to 1, then Reset and Play. Fewer loans are refused, but the government rescues banks more often."
  sections:
    - {title: Credit, equations: [failed, target, ask, client, L_b, room, grant, lend]}
    - {title: Work, equations: [hire, staff, stay, line, work]}
    - {title: Shopping, equations: [want, pull, asked, sales, spend]}
    - {title: Paying, equations: [cash, int_f, back, div_f, bad, left_b, help_b, div_b, earned, income]}
    - {title: What to watch, equations: [jobless, fails, refused, Rescue, apart]}
simulation: {t0: 0, tmax: 200, time_unit: quarter}
```

To build one like it, start with people and firms alone and get `apart` to 0. Then add banks, then failures, and check `apart` after each. Look at the
averages over several seeds before you explain anything.

### Random numbers

A model with random numbers gets a parameter `seed`. Each whole number gives another history, the same one every time.

- **One run is one draw of luck.** Claims must hold for other seeds: put `seed: [1, 1000]` under `stress`. `sweep` with `seeds` gives averages.
- **What agents open with is drawn by `seed` too**, so other seeds are other people and not only other luck. This goes for `run`, `sweep`, `stress` and `fit`. In Minsky the
  opening values are those in the file: moving `seed` there changes what is drawn in each period, and for other people you set `seed` in `model.yml` and build again.
- The same is true of every setting that only shapes the opening values, such as how unequal banks are at the start. Leave those out of `controls`, and say in a note that they
  take a new build.
- Scenarios with the same seed share their luck, so the difference between two runs is the effect of what you changed.

### Plots and distributions

A plot takes at most four agents, by number. Show the rest with lines that sum them up: two or three quantiles, the share of the richest, how many failed.

`distribution(spec, 'M', at=[0, 12, 120])` gives the money of every person at those times. `inequality` puts a list in numbers: `mean`, what 10%, 50%, 90% and
99% of agents have less than, the `most` that one has, the shares of the top 10% and 1%, and `gini`, from 0 if all have the same to 1 if one has everything.
`distribution_curves` gives a `.mky` in which Minsky draws how many have how much, and what share the poorest hold:

```
python mky.py distribution model.yml --show M --at 0 12 120 -o spread.mky
python mky.py sweep model.yml --vary tax=0.1:0.4:7 --seeds 8 --workers 4 --measure "mean idle from 40" -o sweep.mky
```

`run` returns what has one number at a time, and leaves out the values of each agent.

### Speed

- The number of agents hardly matters: 20,000 people and 2,000 firms take a quarter of a second for each period in Minsky, and 500 people no time at all.
- In continuous time a run takes many small steps: 1 to 6 seconds with 2,000 agents, where discrete time takes a tenth of a second. For hundreds of cases use fewer agents, or `workers`.
- The number of equations matters. Minsky takes a few seconds to open a model with several hundred of them, and twice as many take four times as long.
- `quantile` adds 20 equations. Ask for several shares in one call.
- `rank`, `ahead` with a price, `match` and anything for each pair compare everyone with everyone. Keep them below a few hundred agents a side.

### Finding settings that match data

`fit` looks for the settings at which the model does what is known, and says how sure that makes us of each:

```yaml
fit:
  free: {c_Y: [0.4, 0.9], tax: [0.1, 0.5]}               # the settings to find, and where to look
  match:
    - {measure: mean idle from 40, value: 0.07, give: 0.01}        # a number, and how far off it may be
    - {path: infl, to: infl_data, give: 0.5}                       # a variable against data, at every time
```

With `path`, `from` leaves out the years before it. In a discrete model with `data`, `infl_data: observed(infl)` holds the data.

It runs `cases` in each of `rounds`, and draws each round near those that matched best. A model with random numbers runs with `seeds` seeds each time, and the
luck of one history is added to `give`.

| Key | Holds |
|---|---|
| `settings` | For each: `own`, the value in the model; `middle`, with `low` and `high` around 68% of the weight; `best`, in the case that matched best; `range`; `left`, the doubt that remains as a share of the range; and `found` |
| `matches` | For each measure: `what`, `wanted`, `got` in the best case, `give` with luck added, and `luck`. For a path: `what` and `miss` |
| `together` | For each `pair` of settings, the `tie` between them. Near 1 or -1, the data tell more about the two combined than about each |
| `count` | How many cases carry the weight. Below 30 the ranges are rough, so ask for more rounds |
| `failed` | How many cases had no result |
| `cases` | The `settings`, `weight` and `values` of each |

- **`left` near 1 means that the data say nothing about that setting.** Match something else that depends on it, or keep it fixed and say so.
- **`found` tests the method on the model itself:** some of its own runs play the data, and it is the share of them whose setting came out between `low` and
  `high`. It should be near 0.68.
- A good match shows that the model can do what the data did. It does not show that the model is right. Keep some facts back and check them afterwards.

**Inside Minsky:** agents can also be tries, 500 or more, so that the plot shows how each year of data changes the estimate. Each try has settings of its own, all live
through the data side by side, and those that miss die out. Here `x` and `y` come from the data, and the model looks for `b` in `y = b * x`:

```yaml
state_variables:
  b: {each: tries, initial: "4 * uniform(tries)"}                       # anything from 0 to 4
equations:
  alive: {formula: "sum(w(-1))**2 / sum(w(-1)**2)"}                     # how many tries carry the weight
  renew: {formula: "alive < size(tries) / 2"}
  from:  {formula: "renew * survive(w(-1), tries) + (1 - renew) * tries"}
  guess: {formula: "gather(b(-1), from) + drift * normal(tries)"}
  fit:   {formula: "exp(-0.5 * ((y - guess * x) / noise)**2) + 0.000001"}
  w:     {formula: "(renew + (1 - renew) * w(-1) / mean(w(-1))) * fit", initial: 1}
  b_m:   {formula: "sum(w * guess) / sum(w)"}                           # the estimate
  b_s:   {formula: "sqrt(Max(0, sum(w * guess**2) / sum(w) - b_m**2))"}   # the doubt
derivatives:
  - {state_for: b, formula: "guess - b(-1)"}
```

- **`drift` must be above 0.** At 0 the copies stay alike, the doubt shrinks to nothing, and the estimate cannot follow when people change their ways.
- Whatever else a try remembers, such as its own share of optimists, comes along with `gather(..., from)` as well.
- **One run is one draw of luck here too.** Run several seeds. If the estimates differ by more than `b_s`, use more tries or estimate less at once.
- Compare the misses with those of a simple guess, such as "as last year". If they are no smaller, the data do not speak for the model.
