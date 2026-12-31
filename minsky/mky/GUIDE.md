# Writing model.yml

`model.yml` describes an economic model: its parameters, stocks, equations,
balance sheets and plots. It can run in continuous time, or in discrete periods
with lags such as `C(-1)`. It can also hold data and estimate its own
coefficients from them (section 10). `mky.py` compiles it to a `.mky` file that
opens and runs in Minsky. You never write positions, wires, ports or ids: the
compiler works them out, and the same `model.yml` always gives the same file. You
can say how equations connect (section 8) and how the canvas is arranged
(section 9).

**This guide is all you need to read.** It covers every section of `model.yml`, every function with
what it returns, and every message worth explaining. Of `mky.py` you only need to know which folder it is in.

```
model.yml ──> build() ──> model.mky ──> opens and runs in Minsky
    │          │
    │          └── stops with every reason it finds if the model is wrong
    │
    ├──────> verify() ──> what is wrong, what looks wrong, and whether the results are the ones you expect (section 3)
    │
    ├──────> stress() ──> how often those results fail with random settings, and where (section 3)
    │
    ├──────> render() ──> a picture of the canvas, without Minsky (section 9)
    │
    └──────> run(), sweep(), compare() ──> results as numbers, without Minsky (section 16)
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

if report['ok']:
    Path('model.mky').write_text(mky.build(spec), encoding='utf-8')       # build returns the whole file as text
    Path('model.png').write_bytes(mky.render(spec))                       # render returns the bytes of a PNG
```

**`verify` does not raise an error when the model is wrong.** It puts the reasons in `report['errors']`, so always
look. Books that do not balance are among them. `ok` is true when there are no errors and no expectation fails; there can still be warnings, so read those too.
**`ok` can be true for a claim that was never tested,** such as one about behavior in a run too short to tell. `report['untested']` lists those. It must be empty
before you say that the model shows what it claims.
All other functions raise `mky.MkyError`, whose text gives every reason.

`mky.py` is one file, needs only the Python standard library, and never touches
the disk when called this way: you read and write the files. PyYAML is needed only to turn YAML text into a
dict, scipy only to run a model in continuous time (`run`, `sweep`, `compare`, `verify` and `stress`), and numpy only to
make a PNG.

From a terminal: `python mky.py build model.yml -o model.mky`. With no arguments
it opens a menu. `python mky.py verify model.yml` is the check to run before handing a model over.
Section 16 lists every command. Each does the same as the function of that name, so you never need a terminal.

### Every function

`spec` is the content of a `model.yml` as a dict, and `mky_text` the content of a `.mky`. None of them changes the `spec` you pass.

| Call | Returns | Section |
|---|---|---|
| `check(spec)` | A list of warnings. Quicker than `verify`, because it runs nothing | 14 |
| `verify(spec)` | `{errors, warnings, net_worth, expect, untested, ok}`, described below | 3 |
| `build(spec, chains=None)` | The `.mky`, as text | 8 |
| `read(mky_text)` | A spec | 1 |
| `edit(mky_text, spec)` | The changed `.mky`, as text | 1 |
| `lower(spec)` | A spec with lags, data, estimates and scenarios written out as plain equations | 1 |
| `run(spec, set=None, until=None, every=None)` | `{'t': [...], 'Y': [...], ...}`: the times, then every parameter, stock and equation | 16 |
| `sweep(spec, vary, measures=None, until=None, every=None)` | A list with one dict per case: its settings, then its measures, or `error` | 16 |
| `stress(spec, vary=None, cases=300, only=None, set=None, seed=1, until=None, workers=1)` | A list with one dict per expectation: how often it held and broke, and where | 3 |
| `baseline(spec, steady, free, targets=None, set=None)` | `{values, drift, spec}`: the settings at which a model starts at rest | 15 |
| `compare(spec, scenarios=None, set=None, until=None, every=None)` | `{scenario: what run returns}` | 16 |
| `measure(result, 'min Y')` | One number from what `run` returned | 16 |
| `estimates(spec)` | `{name: {observations, R2, DW, coefficients: {b_1: {value, se, t}}}}` | 10 |
| `loops(spec, strength=False)` | A list of `{loop, kind, drawn, apart}`; with `strength`, also how much each drawn loop matters | 9 |
| `off_loops(spec)` | `{equation: why it is on no loop}` | 9 |
| `choices(spec)` | `{equation: [the equations it can be joined into]}` | 8 |
| `layouts(spec, every=False)` | A list of `{name, trees, longest, chains}` | 8 |
| `render(source, kind='png', scale=1.0, area=None, values=True, result=None, tab=None, view=None, group=None)` | The bytes of a PNG, or the text of an SVG. `source` is a spec or `.mky` text | 9 |

- **`files`:** every function that takes a `spec` also takes `files={'us.csv': text}`, for a model that names CSV files (section 10).
- **A `.mky`:** `read` it first. Only `render` takes the text of one as it is.
- **`progress`:** `verify`, `sweep`, `stress`, `compare` and `render` take a function of your own, called as `progress(done, total)`
  while they work. Use it to print something during a long sweep.

What `verify` returns:

| Key | Holds |
|---|---|
| `errors` | Why the model cannot be compiled or run, and every table whose rows or opening balances do not balance, one text each. If it does not compile, the other keys stay empty |
| `warnings` | What looks wrong, one text each |
| `net_worth` | The opening net worth it worked out, as `{E_B: 5.0}` |
| `expect` | One dict per expectation: `says`, `scenario`, `what` was measured, its `value`, what was `wanted`, and whether it `holds`. `verdict` says the same in words: `supported`, `contradicted`, `too short to tell` or `no result`. If the run failed, `error` says why, `value` is `nan` and `wanted` is `a result`. `worst` names the variable that moved most under `steady`. For `behavior`, `value` is the shape found, `holds` is `None` if the run is too short to tell, `run_to` is then the time to run to, `evidence` gives the numbers behind the verdict, `worst` names the variable it is about, and `stopped` is true if the run ended because something grew without limit |
| `untested` | One text for each expectation that was not tested and why: the run is too short, its condition is not met, or it is too close to call. They are among the `warnings` too |
| `ok` | True if there are no errors and no expectation fails. Those in `untested` do not make it false |

### Changing an existing .mky

An existing `.mky` can be turned back into this format, changed, and saved:

```python
spec = mky.read(mky_text)
spec['parameters']['r_L']['default'] = 0.08
mky_text = mky.edit(mky_text, spec)  # everything you did not change stays where it is
```

A discrete or estimated model comes back written out in full, as Minsky holds it:
`type: stepped`, every lag, estimate and solving step as an equation of its own, data
under a parameter's `series`, and a stock's name meaning its opening balance. That
can be changed, run and edited like any other, but keep the original `model.yml`: it is far
shorter, and `edit` accepts it too. `mky.lower(spec, files)` shows the same form
without going through Minsky.

`read` lists anything this format cannot express under `unsupported`. `edit`
leaves those parts of the file alone; `build` would lose them. `read` also
reports a stock that nothing changes, which is usually a misspelled name and which
stops the model from running in Minsky. To repair it, use the right name in every formula,
delete the wrong one and call `edit`. `read` also
recovers the canvas sections, `controls`, your own `start_here` steps and the connections, which it
names `as_drawn`, and tabs that differ from the usual Dashboard, but not the other choices in `canvas`, such as `views` and what `loops` says. A table comes back under its `display_name`. `edit` keeps the positions already in the file.

**Keep the original `model.yml` of a model with scenarios.** In a `.mky` they are ordinary equations and a setting, so `read` returns no
`scenarios`: `run(spec, {'scenario': 1})` still works, by number, but names and `compare` do not. Nor does a `.mky` hold `expect`.
`verify` on what `read` returns checks that the books balance and the model runs, and its `ok` says nothing about the results.

Tables come back with rows written by hand (section 6), `equity_columns` as a list, and `other_columns` for columns that
the file marks as neither asset, liability nor equity.

## 2. A small model

The Goodwin cycle: employment pushes up the wage share, which squeezes profit and
investment. It has no balance sheets; section 11 has a model with them.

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

simulation: {tmax: 100}
```

`type` is `continuous` or `discrete`:

| | `continuous` | `discrete` |
|---|---|---|
| Time | Flows without a break | Moves one period at a time |
| A flow | An amount per year | An amount per period |
| The past | Through stocks that adjust gradually | Lags: `C(-1)` is last period's `C` |
| Use it for | Cycles, growth, adjustment | Textbook models written with lags, and estimated models |

Everything below applies to both unless it says otherwise.

Every model is made of three kinds of variable. Each name is defined once, in
one section.

| Kind | Section | What it is | In Minsky |
|---|---|---|---|
| Parameter | `parameters` | A fixed number the user can change with a slider | Parameter |
| Stock | `state_variables` | Accumulates over time; has an opening value | Integral, or a Godley column |
| Flow | `equations` | Calculated at every instant from the others | Flow variable |

A stock changes in exactly one of two ways:

- **It is a column in a Godley table.** The payments that go through it are its rate of
  change (section 6). Do not write a derivative for it.
- **It is not in any table.** Give it an entry in `derivatives`.

## Decide before you write

The format accepts a wrong model as readily as a right one. These six decisions settle most of what a model will
say, so make them first and put the ones a reader could dispute in `description` or `notes`.

```
question ──→ time ──→ delays ──→ where each stock goes ──→ what gives way ──→ how it could be wrong
```

### 1. The question, and what would answer it

Write one sentence that the model could show to be false, such as "a higher policy rate lowers inflation". Then name the
variable that shows it and over how many years. Leave out every sector, asset and price the answer does not depend on. If two people
disagree, write down what each expects to see. The model is finished when it says under what conditions each is right.

### 2. Continuous or discrete time

**Use `continuous` unless you have a reason not to.** In an economy, people pay, borrow and set prices at different times and at
different speeds. No single period fits them all, and data that come once a quarter do not mean that people act once a quarter.

| Use `discrete` for | Because |
|---|---|
| Repeating a published model written with lags | Its results depend on its periods |
| Equations estimated on data with lags | The coefficients belong to that frequency |
| Things that do happen together on a date | Such as an annual budget or a yearly wage round |

In a discrete model **the length of the period is an assumption about behavior.** `H(-1)` says that nobody reacts to this period's
change until the next one, whether that is a month or a year. Never change the length without converting the coefficients: a
household that spends 40% of its wealth in a year spends 1 - 0.6^(1/4) = 12% in a quarter. If the conclusion depends on the length, say so.

### 3. Delays

Give each process its own delay, in units of time, with a name such as `tau_price`. Do not give everything the same one.

| What happens | Write |
|---|---|
| A stock is drawn down: spending, repaying, scrapping | A flow `S / tau`. It fades as the stock empties, so the stock cannot go below 0. A constant outflow can |
| People see or react to something gradually | A stock that follows it: `{state_for: x_seen, formula: (x - x_seen) / tau}` |
| Nothing at first, then most of it at once: building, delivery | Two or three such stocks in a row, sharing the total delay |

- After `tau`, 63% of a change has come through; after three times `tau`, 95%. It is an average delay and not a date.
- One stock starts to react at once: 28% is through after a third of `tau`. Three in a row, each with a third of the delay, let
  only 8% through by then.
- Prefer `S / tau` to `rate * S`. They are the same, but "10 years to repay" can be checked against life and 0.1 cannot.
- **Spending `Dep / tau` fixes how fast money turns over:** `1 / tau` is its velocity. If the question is about velocity, saving or
  hoarding, `tau` must respond to something.
- Spending what comes in, `Cons: Wages`, and spending out of what is held, `Cons: Dep_H / tau`, are different theories. The first has no
  buffer, so it never runs short and never saves. Choose one on purpose.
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

Every model holds some things fixed and lets others adjust. Balanced books do not decide which: they allow
many economies, and the choice between them is yours.

| When | It can be taken up by |
|---|---|
| Spending exceeds what is produced | Output, prices, inventories, or some buyers going without |
| A sector spends more than it receives | Its deposits, new borrowing, sales of what it owns, or less spending |
| Claims on income add up to more than income | Prices, profits, or the wages of whoever is weaker |

For each, name the one that adjusts and what stops it. A model in which prices rise freely and nothing reacts will show inflation,
and one with a fixed turnover of money will not. **In both cases the answer was put in, not found.**

To find out instead of assuming:

1. Look for the equation in which the two sides of the question differ. Then look for a second condition that neither side
   mentions, such as how fully spending follows expected prices. It can matter as much.
2. Write each side's version, and choose between them with `Switch` (section 5) or a parameter that runs from one to the other.
3. Keep everything else the same, and report where the answer changes.

### 6. How it could be wrong

Write the claims under `expect` (section 3) before you tune anything. Include cases whose answer you know without the model: with the shock at 0
nothing moves, with no lending the stock of money does not grow, a very long delay is the same as no reaction.

Then try to break the claims with `stress`. It draws settings at random from the whole range you find believable, not only near the
baseline, and counts how often each claim fails (section 3):

```python
for x in mky.stress(spec, {'r_L': (0.01, 0.12), 'tau_repay': (3, 25), 'omega': (0.5, 0.75)}):
    print(x['held'], 'held,', x['broken'], 'broke,', x['unsolved'], 'had no result:', x['says'] or x['what'])
```

- If some cases break a claim, look at what separates them from the rest. That is the condition the claim needs, and usually the most useful
  result.
- If none do, the claim held in those cases and within those ranges. It is not a proof. Say how many cases and which ranges.
- A case with no result is evidence for neither side. Report how many there were: often it is a path that grows without limit.
- Run it again with a longer `until`. Some claims only need more time.
- Balanced books rule out money from nowhere. They do not make the behavior true: two models with opposite conclusions can both balance.

## 3. Sections

Only `name` and `type` are expected in every model. Leave out any
section you do not need. Order does not affect the results. It only decides the
order in which things are drawn.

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

`name`, `author` and `description` fill Minsky's own fields. The rest is kept as
`key: value` lines under the description. The name and a line with the author,
version and date head the canvas. `read` recovers all of it.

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

`initial` is a number, the name of one parameter, or `data` for the last observed
value before the start (section 10). It can also be a formula of parameters and
of other stocks' initial values, such as `L_0 + B_0` or `-B`. If `initial` is left out the
stock starts at 0, except for the net worth of a Godley table, which is worked out from
the rest of the table (section 6). Leave it out there.

Use a formula for stocks that must open together, such as deposits that match loans. Then `run`, `sweep`, `expect`,
`stress` and `baseline` can change `L_0` alone, and the others follow; one that you set yourself keeps your value. Minsky
cannot open a stock at a formula, so the file holds the number: moving the slider of `L_0` there moves only stocks whose
`initial` is `L_0` itself. If such a parameter is under `controls`, `check` warns of it.

`unit`, `category`, `source`, `short_description` and `description` work on every
parameter, stock and equation, and are kept in its help text.

**Hovering** over a variable, integral, table or plot in Minsky shows what it is, written for you from these texts:

```
┌─────────────────────────────────────────┐
│ Loan rate: Interest rate on loans       │   short_description: description
│ d r_L / dt = (r_P + spread - r_L) / tau │   and, on an integral, how the stock changes
└─────────────────────────────────────────┘
```

- **Give every parameter, stock and equation both.** A parameter needs them most: on the canvas it is only a symbol and a number.
- A Godley table and a plot show their `description`.
- `hover: "Any text"` on a parameter, stock, equation, table or plot is shown instead. Use it when the usual text is too long or says too little.
- `x^2` is raised and `_` is shown as it is. In a text with a LaTeX command, such as `\omega`, a letter after `_` is lowered.
- A variable listed under `markers` shows only its `short_description`, because Minsky uses its hover text as its name in the legend. If it has a
  `hover`, the legend shows that.
- If `hover` hides the `short_description`, the help text keeps it on a line that starts with `Called:`, so that `read` can find it. `Called: -` means there is none.
- Minsky 3.32 and later show nothing when you hover over a tab. The dashboard on the canvas does show it.
- A stock that stands only in a table has its texts too, but Minsky drops them when it saves the file. Keep `model.yml`.

**The compiler checks units by itself.** It starts from the units you give and from the
tables, whose columns are money (`$`) and whose payments are money per unit of time, and works out the
unit of everything else from the formulas. It warns when two things that are added, compared
or set equal cannot have the same unit, and when a parameter has to undo an amount of money:

```
r_L: r_P + spread * Loans      spread works out in 1/$ year: the interest rate would rise with the size of
                               the economy. Write spread * debt_ratio
Y: Cons + Inv + K              Cons is in $/year, but K is in $: a flow plus a stock
```

A missing unit is no error; the check simply knows less. The units that help most are those of
rates (`1/year`), times (`year`) and pure numbers (`share`). A number typed into a formula can have any
unit, except that `1` in a sum is a pure number. Discrete models are checked for money but not for time.

**Minsky's own unit check is off by default.** With `check_units: true` under `simulation`,
Minsky also gets the units of parameters and stocks and the `time_unit`, and
checks every formula each time the model runs. One missing or inconsistent unit
then shows an error, though the model still runs. Turn it on only if every
parameter and stock has its true unit:

- Write `$`, `$/year`, `1/year` or `kg m^2/s`: words separated by spaces, `^` for
  powers, and at most one `/`.
- Pure numbers have no unit: write `share`, `ratio`, `percent` or `index`, which
  Minsky treats as none.
- Minsky works out the units of equations itself, and plain numbers in formulas
  have none, so `t - 5` fails but `t - t_shock` with `t_shock` in years passes.
- Leave it off in discrete models, where lags mix stocks and flows.

### equations

```yaml
equations:
  Y: {formula: K / v, description: Output}
  C: alpha * Y                       # short form, when there is nothing else to say
```

Break long formulas into named steps. Each equation is written out on the canvas beside its
wiring, with its `description` under it, so give every equation a description and keep the
formula short enough to read in one line. Named steps also give feedback loops more to run
through (section 9).

### derivatives

```yaml
derivatives:
  - {state_for: K, formula: I - delta * K}
```

`state_for` names the stock; `formula` is its change per unit of time, or per
period in a discrete model. One entry per stock.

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

All optional; the values shown are the defaults, apart from `tmax` and
`time_unit`. **Always give `tmax`, unless data set it:** without one the file builds, but `verify` reports an error and `run`,
`sweep` and `compare` need `until`. With data, `t0` and `tmax` come from the sample. A discrete model
uses only `t0`, `tmax` and `time_unit`: the step is one period. Order 1 needs
`implicit: true`; without it Minsky adds each flow once per step, which is what
`type: discrete` is for.

### notes

```yaml
notes:
  - Calibrated to annual data.       # each one is a text box at the top of the canvas
```

The model's `name` is also shown there, and its `description` opens the Start here
panel (section 9). Use `notes` for what neither of them says.

### scenarios

Named versions of the model, chosen with one setting. Each changes one parameter or several, for the
whole run or for a period of it:

```yaml
scenarios:
  baseline: {}                                       # the first one is the model as written
  rate rise: {r_bar: r_bar + 0.03, from: 5}          # from year 5 on
  credit crunch: {crunch: 0.15, from: 5, until: 8, description: "Banks fund 15% less for three years"}
  crunch with rate cuts: {crunch: 0.15, rule: 1, from: 5, until: 8}
```

The compiler writes the switches. The canvas gets a setting called `scenario`, first under Main
settings, and a last section, Scenarios, that says what each one does and shows how:

```
scenario ─┬─→ scenario_from ──┬─→ scenario_now ──┬──→ r_bar ───→ the rest of the model,
 (slider) └─→ scenario_until ─┘   0 outside      ├──→ crunch ──→ which you write as if there
                 │                those dates    └──→ rule ────→ were no scenarios
                 └─→ dashed lines in the plots
```

- A scenario sets parameters. To change an equation or a stock, give it a parameter to depend on.
- A value is a number or a formula of parameters and `t`, in which every name means its baseline value.
  So `r_bar + 0.03` is 3 points above the baseline, and
  `"r_bar + 0.03 * Min(Max(t - 5, 0) / 2, 1)"` climbs there over two years from year 5.
- `from` and `until` are optional: a time, or a parameter if the reader should be able to move it. The scenario
  holds from the first up to, but not including, the second. Without them it holds from the start.
  All the changes in one scenario share them. If one must end sooner, write that into its value.
- Every plot against time gets a dashed grey line where the chosen scenario starts and one where it ends
  (section 7).
- The file opens on the first scenario. If nothing happens in that one, its plots stay flat, and whoever presses Play sees nothing:
  `opens_with: rate rise` under `canvas` makes the file open on another. `run`, `verify` and the rest are not affected.
- To change behavior and not only a number, let a scenario set the parameter of a `Switch`
  (section 5), as `rule` does above.
- A parameter that scenarios change is shown as calculated, and its slider in Minsky is called `r_bar_base`: it sets the baseline.
  In your file and in every call it stays `r_bar`. Setting `r_bar` in `run`, `sweep`, `expect` or `stress` sets the baseline too, so
  a scenario that gives `r_bar` a value of its own is not affected.
- A parameter that gives a stock its opening value cannot be changed by a scenario, because a stock opens
  before anything acts on it.
- With `check_units: true`, Minsky complains about plain numbers here. Leave it off, or use parameters.
- The names `scenario`, `scenario_now`, `scenario_from` and `scenario_until` are taken, and so are `from`, `until` and `description`.

Section 16 shows how to run scenarios side by side and draw them in one picture.
Section 11 ends with a complete model that has four.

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
| `measure` | One number from the run, such as `min Y` or `at 30 Loans`, or from part of it: `swing Y from 60`. The list is in section 16 |
| `above`, `below`, `between` | What it must be. Use one |
| `minus` | A scenario whose value of the same measure is taken off: `max Y, minus: boom` is how much higher or lower the peak is than in the boom. `set` applies to both runs, unless both are the same scenario: then the difference is what the settings do |
| `steady` | In place of `measure`: variables that must stay where they open |
| `behavior` | In place of `measure`: variables and the shape each of them takes, described below |
| `from` | With `behavior`: the time to judge from, a number or a parameter. For a `measure` it goes into the text: `max Y from 60` |
| `margin` | With `measure`: how near to the limit counts as about the same. `below: 0, margin: 0.5` holds under -0.5, fails over 0.5, and in between it is too close to call |
| `when` | A condition: the claim is judged only where it holds. It takes `measure`, `steady` or `behavior` with the keys that go with them, described below |
| `within` | With `steady`: the largest move allowed, as a share of the opening value; 0.001 if left out |
| `scenario`, `set`, `until` | The run to look at: a scenario, settings to change and a stop time. The first scenario and the model's own `tmax` if left out |
| `says` | The claim in words. Write the one your description or `start_here` makes |

- Expect the direction and rough size that the argument needs, not the exact number the model gives today. Then the
  model can be recalibrated, and an expectation that fails means the story has changed.
- With `minus`, `min Y` compares the two lowest points, whenever they come. If the baseline grows, measure a ratio
  such as `Y / Y_trend`, or a fixed date such as `at 25 Y`.
- **A policy often causes a slump before it calms anything.** Claim the two apart: `min gap` for the slump, and `swing gap from 60, minus: baseline`
  for how calm things are later.
- `verify` also runs every scenario and warns about each account that opens at 0 or more and falls below it, such as
  deposits that run out.
- `build` and `check` read `expect` for mistakes but do not run it. It is not stored in the `.mky`.

### Claims with a condition

Many claims are about a part of the cases only: a rescue works **where there is something to rescue**. Write that part under `when`:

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
- **Where the condition is not met, the claim counts for neither side.** `stress` counts those cases as `aside`. If it is not met at the model's own
  values, `verify` says `NOT TESTED`: `stress` is then what tests the claim, or give it settings under `set` at which the condition holds.
- **To compare two policies, name one as `scenario` and the other in `minus`.** Both then run with the same settings in each case. A `margin` keeps
  cases in which they do about as well as each other from counting as a win for either.
- **Measure the variable that runs away,** and its `max` rather than its `last`. In a debt crisis that can be the interest rate, while the run stops before
  the debt ratio has moved much. Then `last b_Y` has no result in just the cases the claim is about.
- Choose the condition from the argument, before you see which cases break. One that is added to remove the broken cases proves nothing.

### How a variable behaves

`behavior` says what a variable does in the long run, such as `behavior: {emp: growing swings}`. A loop that is drawn need not
make a cycle. If you say that it does, claim it here.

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

There are three verdicts, and `verify` prints the numbers behind each:

```
holds   behavior of emp is growing swings, wanted growing swings  (Each round of the cycle is larger than the last)
         emp makes 9 swings, the last 5 each about 14.1% larger than the one before
FAILS   behavior of emp is growing swings, wanted settles
         emp makes 9 swings, the last 5 each about 14.1% larger than the one before
NOT TESTED behavior of emp is too short to tell, wanted growing swings
         too short to tell: by t = 15, emp has turned only twice. Run to about t = 31: write until: 31 in this entry
```

- **`NOT TESTED` is not a pass.** The claim does not fail, so `ok` can be true, but nothing has been shown. Give the entry the `until` it names, and
  run `verify` again. It can ask for more than once.
- **Say which variable.** In an economy that grows, output has `steady growth` while the debt ratio `settles`. Claim the ratio if the
  argument is about the ratio.
- A path is judged from the start of the run. With a scenario, it is judged from when the scenario ends, or from when it starts if it does not end
  during the run. `from` sets another time, which helps if the path changes character late.
- **A growth rate that stays the same is `steady growth`,** however high. `runs away` needs a rate that rises.
- `runs away` holds if the run stops because that variable grew without limit. `verify` then gives the stop as a warning and not as an error.
- A path that swings wider and wider until it blows up counts as both `growing swings` and `runs away`.
- A change of less than 1% of the whole movement is not a swing, and what is still to come may be 5% of it when a path counts as at rest.
- A verdict is about the run it saw. A path can look settled and break away later, so also try the claim at two or three times the length.
- A discrete model with cycles of three or four periods needs many of them, because its true peaks fall between two periods.

### Trying to break what you expect

`verify` tests each expectation at one set of values. `stress` tests it at many, drawn at random and evenly between the two ends you give:

```python
found = mky.stress(spec, {'r_L': (0.01, 0.12), 'omega': (0.5, 0.75)}, cases=200)
```

    python mky.py stress model.yml --vary r_L=0.01:0.12 omega=0.5:0.75 --cases 200 -o cases.csv

Ranges you find believable are part of the argument, so keep them in the model, next to `expect`:

```yaml
stress: {r_L: [0.01, 0.12], omega: [0.5, 0.75]}      # parameters or opening stocks, each with its lowest and highest value
```

`mky.stress(spec)` and `python mky.py stress model.yml` then use them. Ranges given in the call or with `--vary` replace all of them.
They change nothing in the model and are not stored in the `.mky`.

It returns one dict per expectation:

| Key | Holds |
|---|---|
| `number`, `says`, `scenario`, `what`, `wanted` | Which expectation it is, counted from 1 in the order of `expect`, and what it asks for |
| `held`, `broken` | How many cases went each way |
| `untested`, `close`, `aside`, `unsolved` | How many count for neither side: too short to tell a behavior, within the `margin`, `when` not met, and no solution or no value that settles it |
| `spread` | The lowest, middle and highest value of the measure over all cases where the claim was judged, those within the margin too. `inf` or `-inf` is a run that grew without limit. `None` for a `behavior` |
| `closest` | The broken case closest to the model's own values, or `None` |
| `separates` | `{setting: {apart, broken, held}}`, the setting that best tells broken cases from the others first. `apart` is 1 if a single limit on it separates them completely and near 0 if it makes no difference. `broken` and `held` give the lowest, middle and highest value in each group. Empty unless there are both |
| `tips` | `{setting: {held, broken}}`: two values close together, one where the expectation holds and one where it breaks, with everything else at the model's own values. With a `margin` they lie on either side of it. It is worked out for the three settings that separate best. A setting that does not tip it alone is left out. Empty unless some cases held and some broke |
| `cases` | Every case: its `settings`, then its `value` and whether it `holds`, with `why` if that is `None`, or an `error` |

- **Choose which to test** with `only=[2, 5]`. An expectation of a `steady` baseline, or of an exact number, breaks as soon as the settings
  move, because it is about this calibration. Those that give a direction or a limit are the ones worth testing.
- **What an expectation sets itself stays as it is,** and so does what its scenario changes.
- **A run that grows without limit counts where it settles the matter.** A peak that already passed `above: 3` holds, and `last b_Y, below: 2`
  is broken once `b_Y` has run away. With `minus` it is the same: `last b_Y, minus: no rescue, below: 0` holds if only the run without the rescue does so.
  Where it does not settle the matter, as for another variable's last value or if both runs do so, the case has no result.
- `set={'rule': 1}` keeps another setting fixed. To compare versions of a model behind a `Switch`, run `stress` once for each.
- `until` applies to expectations that give none of their own.
- **To find where one behavior turns into another,** claim one of the two shapes and vary the settings that could decide it. `tips` then gives
  the value that divides them. To find it, paths that are too short to tell are run for longer; the random cases are not, so
  give a longer `until` if many are `untested`.
- Near a tipping point everything is slow, so those cases are the ones most often too short to tell.
- With few broken or few held cases, a setting can look `apart` by chance. Draw more cases, or use another `seed`, before relying on it.
- It runs the model once per case for each scenario and set of settings the expectations use, so 300 cases can take minutes. Start with 50.
- **`workers=8` shares the work among eight processes,** and `--workers 8` does so on the command line. The numbers are the same with any number of them. Give as many as
  the machine has cores to spare; with few cases on a fast model, starting them takes longer than they save.

## 4. Names

- Letters, digits and `_`, not starting with a digit. Names are case sensitive.
- `t` and `time` mean simulation time unless you define them yourself.
- `pi`, `euler`, `zero`, `one` and `inf` are constants unless you define them. A
  profit share called `pi` is fine if you define it; if you forget to, the
  formula silently uses 3.14159.
- The first underscore starts a subscript, and Greek words become letters:

| You write | Minsky shows |
|---|---|
| `r_L` | r with subscript L |
| `Dep_H` | Dep with subscript H |
| `lambda_S` | the letter lambda with subscript S |
| `w_real_0` | w with subscript real_0 |

The compiler makes some names of its own and stops if you have used one:

| Made for | Names, for a variable `Y`, estimate `cons` or coefficient `b_1` |
|---|---|
| Lags and closing balances | `Y_lag1`, `Y_lag2`, `Y_end` |
| Data | `Y_obs`, `Y_data` |
| Equations that depend on each other in a discrete model | `Y_gap`, `Y_at0`, `C_per_Y`, and names that start with `Y_1`, `Y_2`, `Y_3` or `Y_4` |
| Estimates | `cons_R2`, `cons_DW`, `cons_n`, `cons_residual`, other names that start with `cons_`, `b_1_se`, `b_1_t`, `use_residuals` |
| Scenarios | `scenario`, `scenario_now`, `scenario_from`, `scenario_until`, `r_bar_base` |

So call the data for `Y` something like `Y_actual`, not `Y_data`.

To show something else, set `minsky_name` on the variable. It can contain spaces
and `^` for superscripts: `minsky_name: "Bond_T^B"`. Formulas still use the plain
name.

## 5. Formulas

| Write | For |
|---|---|
| `+ - * /` and `( )` | Arithmetic |
| `x**2` or `x^2` | Powers |
| `< <= > >= == !=` | Comparisons; the result is 1 or 0 |
| `and` `or` `not` | Logic |
| `Min(a, b, ...)` `Max(a, b, ...)` | Smallest, largest |
| `Piecewise((value, condition), ..., (otherwise, True))` | Choosing by conditions |
| `Switch(setting, a, b, c, ...)` | Choosing by a number: `a` at 0, `b` at 1, `c` at 2 |
| `exp(x)` `ln(x)` `sqrt(x)` `abs(x)` `floor(x)` | The usual functions |
| `log(x)` `log(x, 10)` | Natural log; log to a given base |
| `sin cos tan asin acos atan sinh cosh tanh` | Trigonometry, in radians |
| `frac(x)` `fact(x)` `Gamma(x)` | Part after the decimal point, factorial, gamma function |
| `Diff(x)` | Rate of change of x; continuous time only |
| `t` | Current time |
| `x(-1)` `x(-2)` | x one or two periods earlier; discrete only |
| `d(x)` `dlog(x)` | Change in x, and in its log, since last period; discrete only |
| `observed(x)` | The data for x in the current period (section 10) |
| `fitted(name)` | What an estimated equation gives in the current period (section 10) |

SymPy's names work too: `Abs`, `And`, `Or`, `Not`, `Eq`, `Ne`, `Lt`, `Le`, `Gt`, `Ge`. Minsky's array functions, such as `gather`
or `runningSum`, can turn up in a file you `read`. Leave them as they are, and do not write them yourself.

`Piecewise` uses the first condition that holds and must end with a
`(value, True)` pair:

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

Each call is written out with its own inputs before anything else happens, so the canvas and `read` show the full formula. An
input can be a name, a number or a formula. A function can call another, and its formula can also use names of the model.
A function needs a name that no variable and no built-in function has.

### Conditions and switches

Both forms become Minsky's switch. **Use `Switch` to let the reader choose between versions of a
model**, such as policy rules, with one setting:

```yaml
parameters:
  rule: {default: 1, description: "0 fixed rate, 1 responds to inflation, 2 also to jobs"}
equations:
  r_P: {formula: "Switch(rule, r_fixed, r_infl, r_both)", description: Policy rate}
```

- For named cases that change several things at once, or that start and end at a date, write
  `scenarios` (section 3) and let the compiler write the switches.
- The slider of a parameter that only chooses moves by whole numbers, from 0 to the last case.
  Say in its `description` what each number means, list it under `canvas.controls`, and compare the
  cases with `sweep`, as in `--vary rule=0,1,2`.
- The setting is rounded down. Below 0 it gives the first case, and past the end the last.
- A number works as a condition too, and holds from 1 up: `Piecewise((a, use_rule), (b, True))` is
  the same as `Switch(use_rule, b, a)`. Inside `and`, `or` and `not` it holds above 0.5.
- **Minsky works out every case, also those not chosen, and one without a value spoils the result.**
  A condition on the same variable is enough protection when the division, log or power is written
  inside the case: `Piecewise((a / b, b > 0), (0, True))` works, because the compiler adds a second
  switch that keeps `b` from being 0 there. It is not enough when the division has an equation of its
  own, or when the condition is about something else. Then write `a / Max(b, 0.0001)`.
- In continuous time do not use `==` on anything that moves: `t == 5` is almost never exactly
  true. Write `t >= 5 and t < 6`. With parameters, or in a discrete model, `==` is fine.

### Quoting

YAML gives some characters a meaning of their own. **Put a formula in double
quotes whenever it contains a comma**, and always inside `{ }`. Without quotes,
YAML cuts `{formula: Max(a, b)}` off at the comma. The same goes for a
`description`, `note` or any other text with a comma inside `{ }`, and for text
containing a colon followed by a space anywhere. Quotes are never wrong, so when
unsure, use them.

Also quote a bare `"-"`, and avoid `yes`, `no`, `on`, `off`, `true` and `false`
as names: YAML turns them into booleans.

## 6. Godley tables

One table per sector says what it owns and owes. One list of payments says what moves between them.
Each payment is written once, and the compiler enters it in every table it touches:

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

Each column is a stock, seen from that sector's side. **One sector's asset is another's liability**: `Loans` is an
asset of the Bank and a liability of the Firms, under the same name in both. A stock may appear in at most two tables,
once as an asset and once as a liability.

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

**`account`** is the asset or liability a sector pays from and is paid into: deposits for firms and households, reserves
for banks and the government. An asset falls when its owner pays. A debt rises, so firms that live on an
overdraft can have `account: Loans`. A bank needs no account for dealing with its own depositors, because the payment only
changes what it owes them.

**`for` covers everything that is lent, repaid, bought or sold.** The payer gets the thing and the other side gives it.
For a debt, that means the payer is owed more, or owes less:

| | `from` | `to` | `for` |
|---|---|---|---|
| A bank lends to firms | Bank | Firms | Loans |
| Firms repay | Firms | Bank | Loans |
| Households buy government bonds | Households | Government | Bonds |
| The government buys them back | Government | Households | Bonds |
| Firms buy machines from each other | Firms | Firms | K |
| Households buy newly built houses | Households | Firms | Houses |
| Households buy houses that firms had in stock | Households | Firms | {Households: Houses, Firms: Unsold} |

**Net worth takes whatever is left.** Without `for`, the payer is poorer and the payee richer by the amount. With it,
neither is, unless only one of the two has that stock in its table: a new house is wealth for the household that buys it, and the
price is income for the firm.

**`changes`** is for what is not a payment. Wear of machines is `{K: -Depr}`, a gain in their price `{K: Reval}`, and a
loan written off `{Loans: -Default}`: the stock changes in every table that holds it, and net worth takes the rest. Write
how the stock changes, never flipping a sign because it is a liability. It can be added to a payment, for what happens at the
same moment: `{from: Firms, to: Bank, amount: Repay, for: Loans, changes: {Loans: -Default}}`.

**Taxes and public spending pass through the banks.** If the government's account is reserves, `Res`, then a tax paid from
`Dep_H` lowers both the deposits and the reserves in the banks' table, and it balances by itself. If a payment would leave a third
sector richer or poorer, the compiler stops and says by how much.

**Opening net worth is worked out:** opening assets less opening liabilities. Give an `initial` to the other columns in
`state_variables`, and leave it out for net worth. Any other column without one opens at 0. `verify` lists what it worked out.
A run that sets another opening stock works it out again, so `mky.run(spec, {'Dep': 120})` needs nothing else.

Minsky ends each row of a table with a check, which is 0 when the row balances. It adds up names, not what they are worth. A stock that
opens at a parameter, `initial: Debt_0`, therefore leaves a formula such as `60-Debt_0` at the end of Initial Conditions. That is no
mistake, and Start here says so. Write the number instead, `initial: 60`, unless the opening stock is something to vary: the check
then shows 0. In Minsky, moving the slider of `Debt_0` leaves net worth where it was, so compare opening stocks with `run` or `sweep`.

A table can lack assets or liabilities. A government that only owes has liabilities and a negative net worth.
A sector whose net worth never changes, such as a bank that pays out all its profit, can do without an `equity_column`.

**Name the amounts.** An amount is normally one name from `equations`. Anything else, such as a parameter,
`0.5 * W` or `W - T`, also works: the compiler adds the extra flow or row that Minsky needs. Naming
the flow yourself in `equations` gives a clearer table.

### Rows written by hand

A table can also have `flows`, which say what a transaction does to each column. They come after the rows from
`payments`, or replace them altogether. `read` gives tables back in this form:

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

Under each column, write how the transaction changes it: `Lend` raises it, `-Lend` lowers it, for assets and liabilities
alike. Every row must balance, and a stock in two tables needs the same entries in both:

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

- `label` is the legend text. Without it, the legend shows the variable's `short_description`, or its symbol if it has none.
- A line can also have `color: "#1f77b4"` (in quotes), `width` and `dash`
  (`solid`, `dash`, `dot`, `dashDot`):
  `{variable: Y, label: Output, color: "#1f77b4", width: 2, dash: dash}`.
- `legend` is `outside` (the default), `left`, `right` or `false`. Outside means beside
  the frame, or above it on the dashboard and if the plot has a right-hand axis. `left` and `right` are inside
  the frame, where the legend can cover the lines. A plot of one line whose title contains the name of that line has none.
- `markers: [t_shock]` draws an upright dashed line where the horizontal axis equals that parameter or variable, and
  names it in the legend by its `short_description`. In a model whose `scenarios` have dates, plots against time
  mark those dates by themselves and start at the start of the run; `markers: false` leaves the lines out.
  Minsky versions before July 2025 stretch the axis to reach a marker outside it, and list the markers in
  the legend even when no line is drawn, as in the baseline.
- `width` and `height` are in pixels; the defaults are 300 and 200.
- `options` accepts `plotType` (`line`, `bar`, `scatter`, `line_scatter`),
  `grid`, `subgrid`, `legend`, `logx`, `logy`, `ypercent`, `xlabel`, `ylabel`,
  `y1label`, and limits `xmin`, `xmax`, `ymin`, `ymax`, `y1max`. The `y1` ones are for
  the right-hand axis. It has no `y1min`, because Minsky hides the lines when that is set.
- A plot needs something on the left. With only `y_right`, Minsky leaves out the marks on
  the time axis.
- Put series of very different size on opposite axes.
- Keep to four lines on each side. Minsky 3.3 has room for no more, and draws the rest on the other axis.

The same file opens in Minsky 3.3 and in later versions, with the same results and the same lines on the same axes. In 3.3:

- Legends show the names of variables, not each `label`, so choose names that can be read.
- `markers` are not drawn.
- Plots and settings on a tab shrink when the canvas is zoomed out, for instance by the `00 Whole model` bookmark, while
  the text stays the same size. The `01 Dashboard` bookmark or Reset Zoom puts them right. The dashboard on the canvas is
  not affected, so use that one.
- Saving the file loses the markers, the time unit and the author, version, category and date. Keep `model.yml`.

### One variable against another

A plot against time shows when things happen. A plot with `x` shows how two variables move together, and is often the
clearest picture of a loop. The line is the path the model takes, and its shape tells you what the loop does:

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

- Take both variables from one loop, about half a loop apart. Two neighbours on a loop often move together
  and give a line, not a ring.
- Use ratios and rates. Levels that grow, such as output and debt in money, only climb to the upper right.
- Name both axes with `xlabel` and `ylabel`: the axis of `x` has no other label.
- Keep a plot against time beside it, because a path does not show how long a turn takes.
- One or two lines are enough. Leave `plotType` at `line`: with `scatter` the order of the points is lost.
- The path starts where the model starts. If it sets off from an odd place and then settles, the opening values are not
  those of the steady state (section 15).

## 8. Connecting equations

By default every equation is its own tree, and where one equation uses another,
the name is repeated. `chain_config` joins trees instead: the equation for `Y` is
drawn straight into the equation that uses `Y`, so the reader can follow cause to
effect along the wires. It changes the drawing, never the results.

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

**Each equation can be joined into one other equation that uses it, or none.**
Everywhere else it is used, its name is repeated. Any combination of those
choices can be written, as long as it does not form a circle.

Name an automatic style:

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

A chain can be longer than two: `[A, B, C]` joins A into B and B into C. In every
pair, the formula of the second must use the first. A stock that is in no Godley
table can be part of a chain; it is drawn with its integral. Godley stocks and
parameters cannot.

In a discrete model, an equation that the compiler solves for no longer uses the
others in its circle, so a link into it is left out with a warning.

`mky.choices(spec)` gives the equations each one can be joined into.
`mky.layouts(spec)` lists the styles for a model, each as `{name, trees, longest, chains}`: the number of trees, the
links in its longest chain, and the chains themselves, ready to copy and change. `every=True` lists every
combination, for a small model. `mky.build(spec, chains=name)`
uses another style without editing the model. From a terminal:
`python mky.py layouts model.yml`, with `-o folder` to build every one listed.

**Choosing.** Up to about 10 equations, use `balanced`. For larger models, use
sections (below) with `balanced`, or write the two or three chains that carry the
argument and leave the rest separate. Use `planar` when readers will look up
equations one at a time.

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

- **Dashboard.** The canvas opens on it: `controls` and Start here on the left, and every plot beside them, two across, in
  the order of `minsky_plots`. A window of 1400 by 850 shows the settings and usually the first four plots at full size, so put
  the plots that matter most first. `plots: right` (or `left`, `bottom`, `top`) draws each plot in its section instead.

- **Shape.** With `arrange: wide`, sections run down each column and then on to the next, in the order you list them.
  `ratio` asks for another shape, from 0.2 to 5: 0.7 for a printed page, 1 for a square, `"16:9"` for a slide (in quotes, or
  YAML reads it as a time). It comes close only when there are enough sections to move around. `down` puts all sections in
  one column and `across` in one row, which gets very long in a large model.
- **Sections.** Each is a headed area with its own tables and equations, and has a bookmark. List tables by `name` and
  equations by name, each in one section only. With `plots: right` or another side, a section lists `plots` by `title` too. Anything left out goes in a last section called Other.
- **Stocks.** A stock in a table is drawn there and is not listed. Any other stock is listed under `equations`.
- **Chains.** The automatic styles in section 8 join equations only within a section. Chains you write yourself can cross
  sections; the result is drawn where the last equation of the chain is.
- **Size.** About one section for every 5 to 10 equations reads well; split one that grows past 12. Its title should say what
  that part of the economy does.

### Words on the canvas

Someone who opens the file has not read your `model.yml`. Four things explain it to them:

- **Start here** is on the dashboard: the model's `description`, how to run it, how to read the boxes and tables, and the steps
  you give under `start_here`. Make each step one change and what it shows, and run it first to be sure that it does.
- **Main settings** stands above it if you list parameters under `controls`: each with its slider, `description` and range.
  Choose the three to six that drive the story. A slider here is the same one as wherever else that parameter appears.
- **The loops** are listed under Start here as `What drives this model`, and each is explained where it is drawn. These words
  matter most, because the loops are why the model moves as it does. See Feedback loops, below.
- **Captions** stand above each equation, table and plot, and together below a loop:

  ```
  Int_L = r_L × Loans          written for you from the formula
  Interest on loans            its description, or its short_description if there is none
  ```

  Write the second line for every equation: what it means, not the formula again. `edit` keeps captions in step with both.

In any of these texts, write a name as in a formula, `h_min` or `eta`, and the canvas shows it as it is on the boxes. A name without `_`, such as
`jobs`, is taken for a word, except under `start_here`.

### Bookmarks and tabs

A large model does not fit on a screen. The file opens with two ways around that, and you can add to both:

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

**All of it is made for a landscape screen:**

| | Shape | How it opens |
|---|---|---|
| Canvas | About 1.2 to 2 times as wide as tall, or near your `ratio`; a small model can be taller than wide, with the dashboard above the rest | At full size, at the dashboard |
| Dashboard and other tabs | At least 1.3 times as wide as tall, however many plots | Zoomed out until the whole page fits, but never below 0.6 |
| Bookmarks | A window of 1400 by 850 | `01 Dashboard` at full size; the rest zoomed to fit their own part of the canvas, but never below 0.6. A larger part opens at its top left |

- **The Dashboard tab** is the same on a page of its own, without the wires, whenever the model has a plot. It holds every plot, the `controls`, what each scenario does,
  the `description`, the `start_here` steps and the `notes`. Its settings work: drag one, then Reset and Play.
- **Bookmarks**, in Minsky's Bookmarks menu, are `00 Whole model`, `01 Dashboard` (`01 Start here` if no plots are on it), then the sections in order.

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

- `show` takes equations, stocks, tables by `name` and plots by `title`. The view is zoomed until all of them fit, so
  name things that are near each other.
- A tab takes `plots`, `tables`, `controls` and `notes`. The description and the steps to try are only on the
  usual Dashboard. What each scenario does comes with `scenario` in `controls`.
- About six plots fit a page at full size and about 16 at the smallest zoom, but text is hard to read well before that. From about
  10 plots, split the page into tabs by question, such as `Banks` and `Jobs`.
- A page with only one tall thing on it, such as a long table, is taller than wide. Put a plot beside it.
- Minsky cannot fit a zoom to the window it is in. In a window much smaller than 1400 by 850, zoom out.
- `edit` keeps tabs in step with the model without moving what is there. Something new goes at the bottom or on the right.

### Feedback loops

Feedback is what makes a model move by itself, so it is drawn as loops: along the top, round
the end and back along the bottom, with curved wires. Other inputs join from the side.
It changes the drawing, never the results. Without any settings, `build` draws three things:

1. **A loop** on its own, as a ring.
2. **Two loops that share a stretch** as one figure. The shared stretch runs through the middle, with one loop
   above it and the other below.
3. **A second path** inside such a figure: another way from one variable on a lane to a later one, through up to four
   equations of its own. It is a loop too, and has its own number.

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

**`join_loops: false` draws every loop as a ring of its own**, in the same order and with the same words, apart from the
sentence on how joined loops act on each other. Each equation is still worked out once, so where two loops share a
stretch, the later one shows it as a dashed arrow such as `- - - see loop 1 - - - >`. Choose by what the reader should see:

| | Use it when |
|---|---|
| `join_loops: true`, the default | The argument is how loops act on each other: which one wins, or what holds one back |
| `join_loops: false` | Each loop is a story of its own, to be read one at a time, or a joined figure is too wide or crowded |

It applies to the whole canvas. `render` both if you are unsure.

A loop that cannot be joined is a ring of its own, which is no mistake. `mky.loops(spec)` says why under `apart`. The rules are:

- **Two loops** join if they have one unbroken stretch of equations in common, and each comes to it and leaves it by an equation of its own.
  A balance that a table works out does not count as shared: there is no wire to draw through it.
- The two with most equations are joined first, and a loop is in one figure only. **A third** joins two others only as a second path. It
  leaves a lane at one variable and comes back at a later one on the same lane, through one to four equations not drawn elsewhere, and no table balance.
  Each figure has room for one.
- To see a certain pair joined, list only those two and the loops that share nothing with them. Do not add equations to the model for the sake of the drawing.

**`boxes` draws a step of a loop as one box, wired into the loop.** On its left edge is what it takes, on its right edge what it
gives, and on its face a plot of one against the other. Zoom in on it, or pick it in the Bookmarks menu, and it opens to show the equation and its
settings. Leave boxes out unless the user asks for them: written out, every step can be read and every slider reached at once.

```yaml
canvas:
  boxes:
    - r_B                                                  # one equation; its short_description is the title
    - {title: Austerity, equations: [Cuts, G]}             # several, the last one being what the box gives
    - {title: Weak banks lend dearly, equations: [Cap, r_L], plot: false}
```

- **Box a response, not a balance.** The best box is one behaviour: how wages respond to jobs, how lending responds to
  collateral. Then its plot is a curve that says what the behaviour is. If an equation holds a level as well, such as
  `Inv: (k_0 + k_1 * (pi_s - pi_n)) * Y`, split it: give `inv_share` its own equation and box that one.
- **Box what a loop runs through.** A loop that enters a box has to leave it by its last equation; if not, the message says which
  loop does not. A box on no loop that is drawn is an island, so it gets a warning.
- Leave out of boxes what the argument turns on, and anything the reader should change, as its slider is inside the box. `controls` shows
  that setting beside Start here as well.
- `plot` is what goes on the horizontal axis: one of the names the box takes, or `time`. Left out, it is the name the loop comes in by.
  `false` puts no plot on the box.
- Where one box feeds another, a small arrow stands between them. It passes the value on unchanged: Minsky does not draw a wire that runs
  straight from one closed box to another.
- One to three boxes in a figure are enough. An equation can be in one box only. Stocks of Godley tables and equations solved together cannot be in one.
- Results are the same with and without boxes. `render --group TITLE` draws one opened. After `edit`, a rewritten equation stands
  written out below the model.

A formula used in several places is written once under `functions`, in section 5. Each use can then be a box of its own.

**What is written on a loop:**

| Words | Where they come from |
|---|---|
| `Loop 2: The doom loop` | Your `title` |
| `Reinforcing: a change feeds on itself`, or `Balancing: a change is pushed back` | Worked out at the opening values |
| `Off at the start: policy rate does not respond to capacity use yet` | The same, for a loop that a switch or a limit holds still at first |
| What happens round the loop | Your `says`. Without it, each step in turn: `Output up, wages up, ...`, and a warning if you listed the loop |
| ▲ or ▼ by each variable | Which way it moves when the one marked `start` rises |
| The sentence above two joined loops | Where they meet and part, and whether they work together or against each other |

These sentences call a variable by its `short_description`, or by its symbol if it has none, so give every variable on
a loop a `short_description` of two to four words, such as `Loan rate`.

- If you list loops, only those are drawn, and Start here says how many others there are. If you list none, the one with most
  equations is drawn, then any that adds an integral, two equations, or one that goes out and back through a single table, such
  as repayment out of loans. Each equation is drawn once. Loops are numbered as they come on the canvas.
- A dashed arrow stands for a step that has no wire to draw. `- - - adds to Loans - - - >` is a payment that a Godley table
  adds to a stock, `takes from Loans` one that it takes out, and `see loop 2` a step worked out on that loop.
- A loop goes in the section that lists most of its equations, and takes its other equations there with it, whatever section lists them.
- Short equations that a loop uses are joined into it from the side, as are the connections
  in a `chain_config`. With `default: planar` written out, nothing is joined.
- In a discrete model, loops run through stocks and lags. Equations solved together
  within a period can be on a loop only if they are linear and are solved for one variable.
- After changing a formula, or what a loop `says`, `build` again. `edit` gives the right results but draws
  the new equation below, which leaves a gap in the loop.

`mky.loops(spec)` lists the loops found, as `{loop, kind, drawn, apart}`, whether or not they
are drawn. `loop` is the names in order, `kind` is `reinforcing`, `balancing` or `no effect at the start`, and `drawn` is
its number on the canvas, or `None`. `apart` says why a drawn loop is a ring of its own, and is `None` for one that is joined. It is a quick way to explain what drives a model. It holds the shortest loop
through each link between two variables, not every possible one. `mky.off_loops(spec)` gives
the equations that are neither on nor beside a drawn loop, as `{name: why}`. From a terminal,
`python mky.py loops model.yml` prints both.

`mky.loops(spec, strength=True)` also weighs the drawn loops, in continuous time only, and `canvas: {loop_strength: true}` writes the outcome
beside each. Both judge a loop by the variable of the first expectation, or by a result you name, such as `'swing Y'`. It judges the
first scenario. With thousands of loops it takes half a minute or more, and its answer is less reliable.

**Put as much of the model on loops as is true of it:**

1. List the loops before you arrange the canvas. Give the two to four that carry the argument under `loops`. Equations on
   no loop you list are drawn on their own, so list a loop too if the reader has to see it close.
   - `through` names the stocks and equations in order, each one used by the next and the last by the first. A stock in a
     table uses the amounts of the payments that change it, so write `[Cons, Dep_F]` if `Cons` is what is paid in, not a
     total such as `Y`.
   - `title` says what happens, in three to six words, such as `Interest squeezes investment`.
   - `says` is one or two sentences, under about 30 words, on why a change comes back round and when it matters. Say what people do
     ("banks charge more, so firms invest less"), not which way each symbol goes; the arrows show that. If it does not fit in
     the loop, `build` stops and tells you.
   - A pair that shares a stretch and pulls in opposite directions, such as borrowing that lifts spending and interest that cuts it,
     shows an argument best.
2. Put the equations of a loop in the same section, so that it is drawn beside its story. Add a plot of two of its variables
   against each other (section 7).
3. Go through `off_loops`. An equation that is `only a result` may be a missing link: if debt
   to income is only reported, should lending or interest rates respond to it? One with
   `nothing it affects comes back` is an outside force, such as a policy rate; should it
   respond to the economy? If it `is on the loop ...`, ask for that loop under `loops`. Ignore the names that scenarios
   add: `scenario_now`, `scenario_from`, `scenario_until` and the parameters they change.
4. Add a link only if you believe it. A ratio that is only plotted and a rate that is truly set
   from outside belong off the loops. Check with `run` what each new link does.

### Looking at the canvas

`render` draws the canvas as Minsky shows it when the file is opened: every box, port,
wire, table and plot frame in the same place and at the same size. Look at it before
handing over a `.mky`.

```python
png = mky.render(spec)                                   # or .mky text; bytes, nothing is written to disk
part = mky.render(spec, area=(0, 1200, 1400, 900))       # left, top, width, height, as x and y in the .mky
page = mky.render(spec, tab='Dashboard')                 # a tab, at the zoom it opens with
view = mky.render(spec, view='Households')               # what a bookmark shows, by its name with or without the number
inside = mky.render(spec, group='Austerity')             # what is inside a box
svg = mky.render(spec, 'svg')                            # text; needs no numpy
```

- Look at the whole canvas first, with a `scale` such as 0.4 if it is large. Then go through it a `view` or an `area` at a
  time, and look at each tab with the plots filled in. Text that is too small to read at `scale` 1 is too small on a screen.
- To choose an `area`: the canvas starts at about 40 from the left and 50 from the top, and a picture of the whole at `scale` 1 is as many pixels wide and tall as the canvas has units.
- Check that no boxes, titles or wires run over each other, that table text is large
  enough to read, and that each section reads from left to right.
- Fix a problem in `model.yml`: split a section or a tab, change `columns` or `spacing`, or
  join fewer equations (section 8). Then `build` and `render` again.
- Variables show their opening values, or their last ones after a run. `values=False` leaves the numbers out, which
  also works for a model that cannot be run yet.
- Plots are empty, as they are in Minsky before a run. To fill them in, pass the result of
  a run of the same source:

  ```python
  png = mky.render(spec, result=mky.run(spec, {'g_slump': 0.02}))
  ```

  This is the canvas as Minsky shows it when that run stops. The `.mky` file itself never holds
  results: whoever opens it presses Play. After a run, `render` refuses bar plots.
- To see several runs in the same plots, pass them together, up to eight: `result=mky.compare(spec)` for the
  scenarios, or `result={'low': run_1, 'high': run_2}` for any runs of the same source. Colour then says
  which run a line belongs to, and dashes say which variable. Variables show no values in such a picture. Minsky itself shows one run at a time.
- Letter shapes differ slightly from Minsky's, but their widths do not. The layout is
  that of Minsky 3.34 on a Mac with its default font, Helvetica 12.
- A few things in files made by hand are refused with the reason: groups inside groups, sheets,
  ravels, tables shown as icons, log axes, and files older than Minsky 3.

From a terminal: `python mky.py render model.yml -o model.png --scale 0.4`, or
`--tab` for the Dashboard, `--tab Bank` for another tab, `--view Households` for a bookmark and
`--area 0 1200 1400 900` for any other part. Add `--run` to fill in the plots, with `--set g_slump=0.02`
and `--until 40` if you want them. `--compare` runs every scenario and draws them together, and
`--compare baseline "credit crunch"` only those. A name ending in `.svg` gives an SVG.

## 10. Discrete time, data and estimation

### Discrete time

With `type: discrete` a model moves one period at a time, as most textbook
stock-flow models are written. This is model SIM from Godley and Lavoie:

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

**Stocks.** In a formula, `H` is the balance at the end of the current period and
`H(-1)` the balance it opened with. The flows of the period turn one into the
other: `H = H(-1) + G - T` is what the table says, so do not write it again.
Consumption out of last period's wealth needs `H(-1)`.

```
 period 1              period 2              period 3
 ├─ H(-1) opening      ├─ H(-1)              ├─ H(-1)
 │  flows G, T         │  flows              │
 └─ H closing ─────────┘─ H ─────────────────┘
```

Minsky, plots and `run` show a stock at its **opening** balance. To show the closing
one, give it an equation: `H_close: H`.

**Equations that depend on each other.** Above, `C` depends on `Y` and `Y` on `C`
in the same period. The compiler adds the equations that solve this: exactly if
they are linear, otherwise by four rounds of correction starting from last
period's values. For each variable solved for, an equation such as `Y_gap` shows
what is left over: 0, apart from rounding. A circle that is not linear needs a value other than 0 to start from, given
by the data or by `initial` on the equation.

**Before the first period.** A lag of an equation needs a value to start from:
`C: {formula: ..., initial: 80}`. It comes from the data if there are any, and is
0 if not.

**Time.** `t` starts at `t0` and moves by one period: by 1, or by 0.25 with
`sample: {frequency: 4}`. Rates are per period too, so a quarterly model charges
`r / 4` when `r` is an annual rate.

### Data

```yaml
data:
  file: us.csv
  series: [C, G, Y]              # columns to use; all of them if left out
sample:
  start: 1992Q1                  # first period simulated; default is the first in the file
  end: 2025Q4                    # sets tmax; default is the last in the file
```

- The first column holds the periods: `1992`, `1992Q1`, `1992M01`, `1992-01` or
  `1992-01-31`. They must follow each other without gaps. Leave a cell empty where a value is
  missing.
- `series: {C: PCEC, G: GCE}` gives columns names of your own.
- Pass the file as text, `mky.build(spec, files={'us.csv': text})`; from pandas,
  `text` is `frame.to_csv()`. Every other function that takes a spec takes `files` too. From a
  terminal the file is read for you, relative to the current folder.
- The data are stored inside the `.mky`, which needs no other file afterwards.
- **Data do not drive the model by themselves.** `G: observed(G)` makes `G` follow
  its data. If `G` has another equation, its data are used only for estimates,
  lags and comparison, for example in `G_actual: observed(G)`.
- `observed(Y)` also works when `Y` is not in the file but is an identity between
  series that are, such as `Y: C + I + G`.
- Stocks in the data are taken as measured at the end of each period.
- Use the same units throughout. Quarterly data often come at annual rates: divide the flows by
  4 before accumulating them into stocks.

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

Each entry is a least squares regression that Minsky works out from the stored
data when the model starts. `x` names each coefficient and its regressor; exactly
one must be the constant, written `1`. `fitted(cons)` is the right-hand side with
the model's own current values, in the units of `y`: here the growth of `C`.

These become variables of the model:

| Name | Holds |
|---|---|
| `b_1`, `b_1_se`, `b_1_t` | Coefficient, standard error, t-statistic |
| `cons_R2`, `cons_DW`, `cons_n` | R-squared, Durbin-Watson, number of observations |
| `cons_residual` | Residual in the current period |

`mky.estimates(spec, files)` gives the same numbers without Minsky, and
`python mky.py estimates model.yml` prints them:

```python
found = mky.estimates(spec, files)
found['cons']['R2'], found['cons']['DW'], found['cons']['observations']
found['cons']['coefficients']['b_1']          # {'value': ..., 'se': ..., 't': ...}
```

**Look at them before trusting a
simulation:** signs, standard errors, and a Durbin-Watson far from 2.

- Regressors can use `+ - * /`, powers, `log`, `exp`, `sqrt`, `abs`, lags, `d`
  and `dlog`. For a dummy or anything else, write an equation and use its name:
  `D_2008: "Piecewise((1, t >= 2008 and t < 2010), (0, True))"`.
- For a trend use `t - 2000`, not `t`, which loses accuracy.
- Regressors that move together exactly are refused.
- Only least squares is available. There are no instruments and no tests for cointegration, and
  standard errors assume residuals that are independent and of equal variance.
  Estimate anything more demanding elsewhere and enter the results as `parameters`.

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
- The first estimate needs data from before the first period simulated: as many periods as the window, or one more than there are
  coefficients. Start `sample` later than the data.
- `b_1`, `b_1_se` and `b_1_t` are then paths. Plot them: how far a coefficient drifts says how far to trust it. `cons_R2` and `cons_DW` are
  not worked out.
- `after: model` goes on estimating from what the model itself produces. Without shocks that teaches it nothing: the coefficients stay
  where they are while their standard errors shrink, which looks like certainty and is not.
- Coefficients that move fit the past better. That does not make them forecast better: compare with the fixed ones on periods neither has seen.

**A parameter that moves for a reason is an equation, not an estimate.** Move it from `parameters` to `equations` under the same name, and every
formula that uses it follows: `c_1: {formula: 0.8 - 0.1 * debt_ratio}`. If it adjusts gradually, make it a stock:
`{state_for: c_1, formula: (c_1_target - c_1) / tau}`.

### History, forecasts and scenarios

Every model with estimates gets a parameter `use_residuals`:

| `use_residuals` | Result |
|---|---|
| 0, the default | The equations on their own from the first period. Compare with `observed()` to judge the model |
| 1 | Residuals are added back, so the model reproduces the data exactly while they last, then carries on by itself |

**To forecast,** add rows to the CSV for the coming periods with the series the
model takes as given, such as `G`, and leave the others empty. Run with
`use_residuals: 1`. A series used past its last value is missing, and so is
everything that depends on it.

**For a scenario,** add a parameter that is 0 in the baseline, `G: observed(G) + G_extra` or
`C(-1) * exp(fitted(cons) + shock)`, and change it under `scenarios` (section 3). `from` and `until` are
years here, so the second quarter of 2008 is 2008.25. An estimated coefficient cannot be set, because it is calculated.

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

The data, `us_annual.csv`, in billions of dollars. The first row only supplies the
opening stocks:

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

In these data the stocks accumulate exactly the flows of the tables: `B` grows by
`G - T` and `N` by `CA`. Published balance sheets also contain revaluations. Give those a
row of their own, or the model's stocks will drift from the data.

### Data in continuous time

`data`, `estimates`, `observed()` and `fitted()` also work with `type: continuous`.
Values between two periods are read off a straight line. Lags, `d` and `dlog` can be used
inside `estimates` but not in `equations`, so estimate a relation between levels and let a
stock close on it: `{state_for: Cons, formula: speed * (C_target - Cons)}`, with
`C_target` built from the coefficients. Flows in the data are per period, so
multiply by the periods in a year before they enter a stock.

### Repeating equations

`for_each` writes anything containing the tag once per label:

```yaml
for_each: {c: [DEU, FRA]}

equations:
  "Y_{c}": {formula: "C_{c} + G_{c}", description: "Output, {c}"}
  Y_all: Y_DEU + Y_FRA
```

It works in every section: parameters, estimates, tables, rows, plots, lines of a
plot, and lists of names. Quote anything containing `{ }`. Each country or sector gets its own
equations and table, because Minsky's tables hold single numbers.

### Data sources

In continuous time a data source feeds a few points straight into a flow, which
is simplest for a path you make up. Its `target` must not also appear in
`equations`.

```yaml
data_sources:
  - name: Policy rate
    target: r_P
    description: Central bank rate
    source:
      inline: {0: 0.02, 5: 0.02, 6: 0.05, 20: 0.03}
```

Values between points are interpolated in a straight line. Before the first
point and after the last, the nearest value is held.

For a CSV, pass its text to the compiler: `mky.build(spec, files={path: text})`.
From a terminal the path is read for you, relative to the current folder.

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

With `year_frac`, set `simulation.t0` to the first year. Rows with an empty value
are skipped.

## 11. A complete stock-flow consistent model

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

simulation: {t0: 0, tmax: 60, time_unit: year}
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

simulation: {t0: 0, tmax: 40, time_unit: year}
```

## 12. Common patterns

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

## 13. What does not compile

- **Lags in continuous time.** `H(-1)` has no meaning there. Use `type: discrete`,
  or rewrite `H = H(-1) + S` as a stock with derivative `S`.
- **Algebraic loops in continuous time.** If A needs B and B needs A at the same
  instant, neither can be calculated. Turn one of them into a stock that adjusts
  to its target. A discrete model solves them.
- **Array models**, such as agent populations. A fixed list of countries or
  sectors is fine: see `for_each` in section 10.

## 14. Messages

The compiler reports every error it finds in one message, and `MkyError.problems` holds them as a list. Fix them all, then
compile again: some mistakes, such as an algebraic loop, can only be looked for once the names are right.

| Message | Meaning and fix |
|---|---|
| `uses X, which is not defined` | A misspelled or missing name. Capitals matter. |
| `algebraic loop: A -> B -> A` | See section 13. Break it at the variable that is slowest in reality. |
| `is a lag` | Lags need `type: discrete`. |
| `takes a starting value` | Equations that are not linear depend on each other. Set `initial` on the one named. |
| `no single answer exists` | Equations only restate each other, such as `A: B` and `B: A`. One of them needs other content. |
| `where the data have no value` | A lag reaches back before the data. Start the sample later or set `initial`. |
| `needs a value before the first period` | The variable is lagged but has no data. Set `initial` on its equation. |
| `is not an identity between series that do` | An estimate or `observed()` needs the history of something the data do not give. Add a column. |
| `cannot apply ... to a whole series` | Give that part an equation of its own and use its name in the estimate. |
| `constant or a combination of the other regressors` | Drop one of the regressors. |
| `periods must follow each other` | A row is missing or out of order in the CSV. |
| `is a name the compiler needs` | It makes that name itself. Rename yours; section 4 lists them. |
| `formula ends early` | Usually an unquoted comma. Quote the formula. |
| `defined more than once` | One name is in two sections. Keep one. |
| `has no derivative and is in no Godley table` | The stock never changes. Add a derivative, or make it a parameter. |
| `changes differently in ... and ...` | A stock has two definitions that disagree. The message ends with the flows that are in one and not the other. Use `payments`, which cannot disagree, or give it the same entries in both tables, and drop its derivative. |
| `has no account for its payments` | Give the table an `account`. See section 6. |
| `passes through X and changes its net worth` | A third sector would gain or lose. The two accounts are not both held there: check `account` and `using`, or name what else moves under `changes`. |
| `changes the net worth of X ... no equity_column` | Give that table an `equity_column`, or use `for` if the payer gets something it keeps. |
| `changes nothing` | `for` names the account the payment goes through. |
| `expect, ...` | An expectation names something that does not exist, or lacks one of `above`, `below` and `between`. See section 3. |
| `write one of measure, ... steady, ... and behavior` | One entry tests one kind of thing. Split it. |
| `is not a shape` | `behavior` takes the names listed in section 3, spelled exactly so. |
| `was NOT TESTED` | The run is too short to show that behavior: put the `until` it names in the entry. Or its `when` is not met at the model's own values: test it with `stress`, or under `set`. Until then nothing supports the claim. |
| `is TOO CLOSE to call` | The value is within the `margin` of the limit. Say so in your answer, or claim something the model shows more clearly. |
| `the solution cannot be followed past about t = N` | The run stopped. The message names the variable that ran away first, the loop that drives it, and settings close to yours for which the run gets to its end. See section 16. |
| `no baseline found` | What is under `steady` and `targets` cannot all be true with only those settings free, or your own values are too far away to start from. The message says what is furthest off. See section 15. |
| `many baselines fit` | Two of the free settings can offset each other. Take one out of `free`, or give a target that tells them apart. |
| `expectations do not hold` | The model compiles but does not show what you said it would. Find out why before changing either. |
| `is a column of Godley table ..., so it must be a state variable` | A column is also an equation or parameter. Move it to `state_variables`. |
| `closes a loop` | The chains form a circle. Leave one link out. |
| `canvas.loops ... there is no link from A to B` | The formula of B does not use A. Correct the order under `through`, or name the step between them. |
| `canvas.loops ... is left out` | Its equations are already drawn on the loops the message names. Move it up the list or drop it. If it has an equation that no loop above it has, `join_loops: false` draws it too. |
| `canvas.loops ... has no says` | The canvas shows what moves round that loop but not why. Add a `says`. |
| `no room for what it says` | The words do not fit inside that loop. Shorten its `says` or `title`. |
| `canvas.loops: nothing to draw` | No loop meets the conditions in section 9. The model is drawn without loops. |
| `lists plots, but every plot is on the dashboard` | Leave `plots` out of the section, or set `canvas.plots` to `right`. |
| `is in two sections` | List it in one canvas section only. |
| `is not one of the model's` | A canvas section names something that does not exist, or a stock drawn in its table. |
| `is not one of the model's parameters` | `canvas.controls` takes parameters only, not stocks or equations. |
| `canvas view ... is not the name of` | `show` takes equations, stocks, tables by `name` and plots by `title`. |
| `canvas tab ... is not` | A tab lists plots by `title`, tables by `name` and parameters under `controls`. |
| `there is no tab ...`, `there is no view ...` | Use one of the names listed. |
| `an edit cannot change the name Minsky shows` | `edit` leaves the names in the file as they are. Give each `minsky_name` as `read` returned it, or `build` a new file. |
| `is also the hover text of` | Minsky deletes a bookmark that has the same name as the hover text of an item. Change the title, or the `short_description`, `description` or `hover` it comes from. |
| `markers names ...` | List parameters or variables under `markers`. For a fixed time, make it a parameter. |
| `lie on top of each other` | One line of that plot hides another, because one follows from the other in a straight line. Draw only one of them, or set it against something that moves differently. |
| `canvas section ... is not drawn` | Loops carry all its equations to other sections. Leave the section out, or list most of a loop's equations in it, which puts the loop there. |
| `Minsky 3.3 has room for 4 on a side` | A plot has more than four lines under `y_left` or `y_right`. Split it into two plots. |
| `result does not come from a run of this model` | Give `render` the result of `run` on the same spec or `.mky` text. |
| `works out every case of a switch` | A case that is not chosen divides by zero or takes the log of zero. See section 5. |
| `canvas.ratio is ...` | Give width over height as a number, or as `"16:9"` in quotes. |
| `needs smooth formulas` | `Diff` or `implicit: true` reached a switch, a comparison, `floor`, `frac` or data. Write the rate of change yourself, or drop `implicit`. |
| `render does not cover` | The drawing has something `render` cannot draw. The file itself may be fine; look at it in Minsky. |
| `are the same setting` | You set both `r_bar` and `r_bar_base`. Keep `r_bar`. |
| `there is no scenario ...` | Use one of the names listed, or its number. |
| `can only use parameters and t` | A scenario's value depends on something the model calculates. Put a parameter in that equation and let the scenario set it. |
| `which sets the opening value of` | Use one parameter for the opening value and another for the scenarios. |
| `is a name that scenarios need` | Rename your `scenario`, `scenario_now`, `scenario_from`, `scenario_until`, or the name ending in `_base`. |
| `use a smaller scale` | The picture would be too large. Lower `scale` or draw an `area`. |
| `its width in Minsky is not known` | `render` cannot place that character. Use another, or its LaTeX name. |
| `would both be shown as` | Two names look the same in Minsky. Rename one or set `minsky_name`. |

Two mean that the books do not balance. The file can still be built, and Minsky runs it, but `verify` lists them under
`errors` and its `ok` is false. `check` and the other functions give them as warnings, because a file made by someone else may
have them:

| Message | Fix |
|---|---|
| `row ... does not balance` | Check the signs against section 6, or write the row as a payment. |
| `opening balances are out by N` | Leave out the `initial` of net worth, or correct another by N. |

Warnings do not stop it, but each one means something is probably wrong:

| Warning | Fix |
|---|---|
| `units: ... is in A, but ... is in B` | Two things are added, compared or set equal that cannot be. Correct the formula, or the `unit` if that is wrong. See section 3. |
| `units: parameter ... works out in 1/$` | It multiplies an amount of money where a ratio is meant. If it is meant, give the parameter that unit. |
| `parameter ... is not used by anything` | A forgotten term in a formula, or a parameter to delete. |
| `the run stops, as expectation N says it does` | You claimed `runs away`, and it does, so the run cannot reach its end. Shorten `tmax` if the plots should be filled in. |
| `... falls below 0 at t = N` | Deposits, loans or another account ran out in that scenario. Usually something keeps spending what it does not have. |
| `chain ... left out, because ...` | That link is impossible for the reason given. Everything else is still joined. |
| `... is the end of a text cut off at a comma` | Put the whole text in quotes. See section 5. |
| `the slider of ... does not move the opening value of ...` | A stock opens at a formula of it (section 3). Take it off `controls`, or say in its description that Minsky keeps the old opening value. |
| `is almost never true` | `==` on something that moves without a break. Use `<` or `>`. |
| `chooses between cases 0 to N, but is ...` | The setting is not one of the cases, so it is rounded or held at the last. |
| `... is not used` | A key that is misspelled or does not exist. It has no effect until corrected. `presets` and `experiments` have none either: write `scenarios`. |
| `y1min is left out` | Remove it. The right-hand axis then sets its own lower end. |
| `is shown one step late` | A formula puts a whole series in a variable of its own. Write that part directly where it is used. |
| `could not confirm that every definition of X agrees` | X appears twice in a form that cannot be compared. Check it by eye. |

## 15. Starting close to steady state

A shock is easiest to read when nothing else is moving.

1. Choose the steady growth rate, the main stocks relative to output, and the
   interest rates.
2. Work out the parameters from them, so that every stock grows at that rate. For
   example, new lending = repayments + growth rate x loans. `baseline` does this for you.
3. Put the shock in its own parameter and set it to 0. Ratios such as debt to
   output should stay flat.
4. Turn the shock on. Whatever moves now is the result.

Write step 3 as an expectation, `{scenario: baseline, steady: [debt_ratio, emp]}`, and `mky.verify` checks it each time
(section 3).

### Working out the baseline

You say what must hold still, what must have a certain value, and which settings may change to get there:

```python
found = mky.baseline(spec, steady=['debt_ratio', 'Dep_H / Y'], free=['alpha', 'g_L'], targets={'Y': 100}, set={'shock': 0})
found['values']        # {'alpha': 0.0542, 'g_L': 0.03}: write these into model.yml
found['drift']         # {'debt_ratio': 4e-10, ...}: the largest move over the whole run, as a share of the opening value
```

    python mky.py baseline model.yml --steady debt_ratio "Dep_H / Y" --free alpha g_L --target Y=100 --set shock=0 -o steady.yml

- **`steady`** takes variables and formulas of them. If nothing grows, list the stocks. If the economy grows, list ratios and rates:
  every stock over output, such as `Loans / Y`, and employment, the wage share and the like.
- **`free`** takes parameters and opening stocks. Choose those whose values you would otherwise make up, such as a payout ratio or a normal
  profit rate, and not those you know, such as an interest rate. Net worth is always worked out from the rest of its table.
- Free no more settings than there are things under `steady` and `targets`. More things than settings is fine, if they can all be true together.
- `spec` holds the changed model, with what is under `set` written in too. Everything outside `free` and `set` stays as it is.
- A model with scenarios is solved for its first one. It works in continuous time only.
- **Look at `drift`.** What holds still at the start can move later, if something behind it moves. Then add that to `steady`.
- **Look at the values.** The method knows nothing of economics, so it can return a negative saving rate.

If it cannot be done, the message is `no baseline found`, when what you ask cannot all be true or lies too far from your own values to be reached, or
`many baselines fit`, when some of the free settings do not matter for it or can offset each other.

## 16. Running and experimenting

`run` solves the model in Python. Minsky is not needed.

```python
base = mky.run(spec)                              # to simulation.tmax
slump = mky.run(spec, {'g_slump': 0.02})          # the same model with one setting changed
print(base['t'][-1], base['debt_ratio'][-1], slump['debt_ratio'][-1])
gap = [b - a for a, b in zip(base['Y'], slump['Y'])]      # effect of the change at each time
```

The result holds a list of times under `t`, and a list of the same length for
every parameter, stock and equation. The spec itself is not changed.

- Settings can be parameters or opening stocks. To change a calculated variable,
  change a parameter it depends on. Net worth and opening values written as formulas follow what you set (section 3).
  If a table then no longer balances, the message says by how much: set another of its stocks too.
- `until=40` stops at t = 40. It is required if the model has no `tmax`.
- `every=0.25` sets the time between results; the default is a 200th of the run.
  It does not affect accuracy, but a peak between two reported times is missed.
  Leave it out for a discrete model, which is reported once per period.
- A discrete model is stepped exactly as Minsky does it. In continuous time the solver keeps its own error far below what a plot can show, and ignores
  `step_max`, `order`, `rtol` and the other solver settings, which are Minsky's.

### Sweeps

`sweep` runs the model once per case and returns one dict per case: its settings,
then the measures you asked for.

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
| `at 30 Y` | Value at t = 30 |
| `swing Y from 60`, `max Y from 10 to 20`, `mean Y to 40` | Any of the above except `at`, for that part of the run only |

A time is a number or the name of a parameter, such as `min Y from t_slump`. With dated scenarios it can also be `scenario_from` or
`scenario_until`, when the chosen one starts or ends. Look at a cycle over two rounds or more: one that is cut off halfway looks smaller.

Without measures you get the last value of each plotted variable. For anything
else, call `run` in a loop and calculate it from the lists. A case with no
solution has `error` and the reason in place of its measures; the others still
run.

### Comparing scenarios

`compare` runs each of a model's `scenarios` (section 3) and returns `{name: result}`, each like what `run` returns.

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

`0:0.1:6` means six evenly spaced values from 0 to 0.1. `run` prints a few times and saves every one to the CSV.

| Command | Options | Writes |
|---|---|---|
| `build model.yml` | `--chains NAME` | `model.mky` |
| `read model.mky` | | `model.yml` |
| `edit model.mky changed.yml` | | `model.mky` itself, unless `-o` names another file |
| `check model.yml` | | |
| `verify model.yml` | | |
| `run model.yml` | `--set`, `--show`, `--until`, `--every` | A CSV of every variable, with `-o` |
| `sweep model.yml` | `--vary`, `--measure`, `--until`, `--every` | A CSV of the cases, with `-o` |
| `stress model.yml` | `--vary NAME=LOW:HIGH`, the ranges under `stress` if left out, `--only` for some expectations by number, `--cases`, `--seed`, `--set`, `--until`, `--workers` | A CSV of every case, with `-o` |
| `compare model.yml` | `--only` for some scenarios, `--set`, `--show`, `--measure`, `--until`, `--every` | A CSV of every variable, with `-o` |
| `baseline model.yml` | `--steady`, `--free`, `--target`, `--set` | The changed `model.yml`, with `-o` |
| `estimates model.yml` | | A CSV of the coefficients, with `-o` |
| `layouts model.yml` | `--every` lists every combination | One `.mky` per style, in the existing folder given with `-o` |
| `loops model.yml` | | |
| `render model.yml` | `--scale`, `--area`, `--tab`, `--view`, `--group`, `--no-values`, `--run`, `--compare`, `--set`, `--until` | `model.png` |

- `-o`, or `--out`, names the file to write. Without it, `build`, `read`, `edit` and `render` write the file shown, beside the
  source, and replace one that is already there.
- `check`, `verify`, `run`, `sweep`, `baseline`, `estimates`, `loops` and `render` also take a `.mky`. `compare`, `stress` and `render --compare` need the
  `model.yml`, because a `.mky` keeps neither the names of its scenarios nor `expect`.
- `--every` is the time between results, except in `layouts`. `--measure` can be repeated.
- Scenarios are named as in `--only baseline "credit crunch"` and `--vary "scenario=baseline,credit crunch"`.
- In the CSV from `compare`, the first column, `scenario`, holds the name.
- A command that fails prints `error:` with the reasons and ends with exit code 1.

### Designing an experiment

1. **Start from a steady baseline** (section 15), so that whatever moves is the
   effect of the shock.
2. **Compare with the baseline, not with the starting value.** Report the gap
   between the two runs at the same time.
3. **Change one thing at a time first.** Then vary two together to see whether
   they reinforce each other.
4. **Look at the paths, not only the measures.** Two runs can end at the same
   value after very different routes.
5. **Run long enough.** Double `until`; if the conclusion changes, the model had
   not settled.
6. **Try to break the conclusion.** Write it under `expect` and run `stress` (section 3).
7. **Look for thresholds.** If neighbouring cases differ sharply, or one returns
   an `error`, sweep more finely between them.

### Limits

- Most array functions and any `.mky` that `read` marks `unsupported` are refused.
- In a chaotic model, or one that explodes, two solvers drift apart. Trust the
  pattern, not the exact values.
- A flow that cannot be calculated, such as a ratio to a stock of 0, is `nan` at those
  times if no stock depends on it. Minsky shows some of these as infinite. If a stock does
  depend on it, the run stops and names it.
- `the solution cannot be followed past about t = N` means that something grows
  without limit there:

  ```
  the solution cannot be followed past about t = 28.04: b_Y grows without limit, because Y, which it is divided by, goes to 0.
  It is on the loop 'The doom loop through banks': b_Y -> r_B -> Cap -> r_L -> Y_d -> Y -> b_Y. It gets to t = 40 with
  tax at 0.407 instead of 0.4, or G_n at 36.3 instead of 37, or r_n at 0.024 instead of 0.03
  ```

  That is often a true property of the model. If it is the point, claim it with `behavior: {b_Y: runs away}`. If not, ask first
  whether the loop lacks something that would stop it in life, and only then change a setting. The settings named are the
  smallest changes found, one at a time, that get the run to its end. They do not make the model settle: a run can end just
  before it would have blown up. In `sweep` and `stress` the message leaves them out, because looking for them takes a few seconds.

## 17. Before you finish

`python mky.py verify model.yml`, or `mky.verify(spec)`, checks names, books, opening balances, units and unused parameters, runs
every scenario and tests what you expect. It should end with no errors, no warnings, nothing under `untested` and every expectation holding. What is left
is what only you can judge:

1. `expect` says that the baseline is steady and states every result that the description, the scenarios and
   `start_here` promise. If they speak of a cycle, a crisis or a recovery, a `behavior` says so, and it was tested.
2. `mky.stress` has tried to break the claims the argument rests on, over ranges you find believable. If some cases break one, the
   description says under what condition it holds.
3. The results make economic sense, not only the ones you expected. Look at the paths.
4. Rates and time constants use the same unit of time, and so do data. In a discrete model, stocks that should be opening
   balances are written `(-1)`.
5. The model says who wrote it and what it is based on, and every parameter, stock and equation has a `short_description` and a `description`.
6. Large models have canvas sections, and every equation has a description. The loops that carry
   the argument are under `canvas.loops`, each with a `title` and a `says`, and each equation in `mky.off_loops(spec)` is
   there for a reason.
7. `mky.render(spec, result=mky.run(spec))` shows a canvas with nothing overlapping or too small
   to read, and plots that show what their titles say (section 9). The same goes for each tab, with `tab='Dashboard'`.
8. Each `start_here` step does what it says when you run it.
