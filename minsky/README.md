# minsky

How to give an AI agent a way to build, edit and run stock-flow consistent (SFC) and
system dynamics models. Minsky is the first tool we try. Whether the agent ends up
using Minsky or something we build ourselves is an open question, and this folder
is where it gets answered.

Everything for letting an agent work with `.mky` files is here: the compiler and its
guide, the tests, the proof and the conclusions. Minsky Web is a separate app in
`../../minsky-web/`.

```
minsky/
├── mky/              what the agent gets, plus its tests
│   ├── mky.py        the compiler: one file; only some commands need a library
│   ├── GUIDE.md      all the agent reads: how to choose a model's parts, model.yml, every function and command, what each returns
│   └── test_mky.py   226 tests, run in real Minsky
├── models/           thirteen large models, one economic question each; every .yml has its .mky beside it
│   ├── unit/         sixteen small models, one part of the compiler each
│   └── data/         the CSV files that the US and euro models read
├── qa/               what a change does to the models
│   ├── qa.py         before and after pictures, exported by Minsky, and numbers: quick, full, two versions of a model, answers of fresh agents
│   ├── page.py       one interactive page for each change: toy models run before and after it, with sliders
│   ├── page.html     the template of those pages
│   ├── demos/        what each page shows, one small file for each change; the pages are built from these
│   ├── questions.yml eight questions to put to an agent that has only the two files
│   ├── loops.py      how strong each loop is, measured in other ways
│   └── velocity_search.py   random searches for cases that break the claims of the velocity model
├── worktree.py       several sessions at once, each in its own folder and branch: new, prepare, land, remove
├── proof/            proof.py: the empirical and discrete-time models, checked against numpy and statsmodels; us_continuous.yml is used only here
├── reference/        a survey of ways to verify financial models
├── engine-3.3.1/     how to build the engine of Minsky 3.3.1 for the tests
└── test-engine/      Minsky's own engines, for our tests only; not in the repo, and the agent never needs them
```

## What it does today

An agent with `mky.py`, `GUIDE.md` and Python can do all of this without Minsky:

```
   agent reads GUIDE.md
          │
          ▼                            ┌─→ build       a .mky that opens in Minsky
   writes model.yml ───┐               ├─→ verify      every mistake, and whether the results are the ones expected
                       │               ├─→ stress      which of those results break with random settings, and where
                       │               ├─→ tipping     the value of a setting at which a result changes, alone or along a second one
                       │               ├─→ run, sweep  results as numbers or CSV
                       │               ├─→ compare     every scenario, side by side
                       ├──→  mky.py  ──┼─→ render      a picture of the canvas, as Minsky lays it out
                       │               ├─→ estimates   coefficients, errors and fit
   or is given a .mky ─┘               ├─→ loops       what reinforces, what balances
                                       └─→ read, edit  .mky → model.yml, or change it in place
```

| Area | Covered | Not covered |
|---|---|---|
| Models | SFC with Godley tables, filled in from a list of payments written once each, system dynamics; continuous or discrete time; conditions, switches between versions of a model, and named scenarios with a start and an end; agent-based models with thousands of people, firms or banks, who line up, choose, meet at random, fail and are replaced, with balance sheets that hold their totals | A number of agents that changes; networks that change shape; arrays of your own |
| Data | CSV series inside the model, history then forecast, scenarios, one set of equations for several countries | Fetching data |
| Checking | Every mistake in one message; books, opening balances, units, unused parameters, accounts that run out; results the model must show, listed under `expect` for all or part of a run, tested at one set of values or at hundreds drawn at random, only where a condition holds if the claim has one; how a variable behaves, such as settling, swinging or running away, and the value of a setting that divides two behaviors; what each variable does in a run and on which loop, with a warning if one runs away or swings wider with no claim about it; a baseline at rest worked out from what must hold still | Whether the economics is right |
| Estimation | Ordinary least squares, once or again every period with `forget` or `window`; settings of any model, agents or not, found from what they must match, with how sure that makes us of each, and a test of the method on the model's own runs | Instruments, systems |
| Drawing | Positions, sections, plots, joined equations, feedback loops and how strong each is, equations of a loop in one box with a plot on it, functions written once and used many times, a Start here panel, main settings, each equation written out beside its wiring, a canvas shaped like a screen or to any ratio; bookmarks for each section and for views you name; tabs, with every plot, the settings and the scenarios on one Dashboard | Changing the layout of an existing file |
| Pictures | The canvas, a tab or a bookmark as Minsky shows it before or after a run, with the plots filled in, as PNG or SVG; several runs or scenarios in the same plots; sweeps and how something is spread over agents, as a `.mky` in which Minsky draws them | Bar plots after a run; log axes, groups inside groups, sheets, ravels, tables shown as icons |
| Existing `.mky` files | 146 of 170 gave the same results after `edit` with no changes; the rest were refused with a reason | Files older than Minsky 2.19 |

## Where it stands

As of 2026-12-31 the tool works end to end, and the work on it is about making it easier to use and harder to misread.

| Question | Answer so far |
|---|---|
| Are the results right? | Yes, for what it covers: 226 tests against three versions of Minsky, and 59 checks of the discrete-time and estimated models against numpy and statsmodels |
| Can an agent use it from the guide alone? | Yes: fresh agents answered five questions, later the same five and a sixth, and then two about many agents: loans between 30 banks, and a wealth tax on 2,000 households. All thirteen models balance and pass `verify`, after two to nine versions |
| Do an agent's claims survive other settings? | Partly: in the later six models, claims held in 36% to 79% of the tests when every setting moved by up to a quarter |
| Can a person read the canvas? | It is built around the feedback loops, with a dashboard, captions and hover texts. Large models are still wide |
| Can it do models of many agents? | Yes: matching, queues, failure and replacement, and learning from real data run in unmodified Minsky and agree with numpy to about six digits. `fit` finds settings that it hid itself, and says when the data cannot tell |
| Does an agent do useful work with it? | Not tested: the five experiments at the end of this file have not been run |

Still open:

| Area | What |
|---|---|
| Speed | A model that rests exactly where a formula bends makes the solver take tiny steps. Near a tipping value some runs give up only after about 5 seconds, which makes `stress` slow. Seen in one of five models checked |
| Canvas | `rate_hike` and `velocity` have wide gaps, and `wealth_classes` is long because each class has its own equations. A section is left nearly bare when loops take most of its equations. A payment reaches its stock by a dashed arrow, not a wire |
| Guide | The shorter version has not been tried by a fresh agent. It has no patterns for exchange rates and foreign debt, though `dollar_debt` now shows one way. `Sum` has not been tried by a fresh agent either |
| Checking | `growing swings` can depend on where the run stops. About 1 in 20 runs cut short gets a wrong shape. `rate_hike` and `velocity` have no ranges for `stress` |
| Agents | Two fresh agents used the guide's section on them, each on one question. The number of agents is fixed, so a new firm takes the place of a failed one. A network is a full table of who deals with whom, which limits it to some hundreds of agents. Tables of accounts show totals over agents one step late in discrete time, though the model uses them in time. In Minsky, moving `seed` leaves what agents open with as it was built. Units cannot be checked, because Minsky does not add up agents that have one. A setting far from rest can keep a run in continuous time going without end, and gives no message |
| Models | `baseline` and loop strength work in continuous time only. In `housing` companies can run out of money in a deep bust, because they pay out the same income whatever they sell. In `wealth_classes` the opening values rest only at the model's own settings. In `post_growth` the runs with a falling limit end with three to four times as many jobs as the paper's, spending differs less between classes than in its Figure 9, and the file takes 18 seconds to open in Minsky |
| Not yet tried by hand in the Minsky app | Zooming into a box, the bookmarks and tabs, and the latest drawing of loop 2 in `doom_loop` |

## The models

Thirteen large models for demos and regression. Each asks one question, has full balance sheets and states under `expect` what it must show:

| Model | Question |
|---|---|
| `debt_boom` | Why does a boom financed by debt end by itself? |
| `housing` | Why do house prices swing, and what does a bust do to what households own? |
| `doom_loop` | When do a government and its banks pull each other down? |
| `rate_hike` | What does a rate rise do in a four-sector economy? Written by an agent from the guide alone |
| `velocity` | Can prices keep rising with no new money? |
| `dollar_debt` | When does a falling currency correct itself, and when does foreign debt make it a crisis? |
| `shadow_banks` | How do public spending, bank credit and shadow banks drive each other round? |
| `wealth_classes` | Where do new public money and higher interest end up, among three classes of households? |
| `agent_economy` | Why do firms fail and people lose work with no shock from outside? 400 people, 40 firms and 4 banks |
| `failing_firms` | When does one bank's loss become every bank's loss? 2,000 firms and 20 banks |
| `post_growth` | What happens to inequality when output stops growing or falls? 1,000 households in three classes, after Rey (2026), with the paper's own curves beside the model's |
| `us_quarterly` | How far do four estimated equations follow the United States? Discrete time; in the proof |
| `euro_panel` | How different are four euro countries under one set of equations? In the proof |

Sixteen small ones in `models/unit/`, each for one part of the compiler:

| Model | Tests | Also |
|---|---|---|
| `growth_limit` | Stocks, rates and the strength of loops, against values known by hand | |
| `goodwin` | A cycle, and one variable plotted against another | Printed in the guide |
| `credit_economy` | Tables and payments | Printed in the guide |
| `sim` | Discrete time, lags and equations solved together; Godley and Lavoie's SIM | Printed in the guide; in the proof |
| `policy_rules` | `Switch` | |
| `credit_crunch` | Scenarios that start and end | Printed in the guide |
| `two_countries` | `for_each` | |
| `us_annual` | Data and estimates | Printed in the guide |
| `logistic` | How the shape of a path is told, at known tipping points | |
| `boxes` | Boxes on loops, and functions | |
| `town` | Agents whose accounts match the tables | Printed in the guide |
| `people_firms_banks` | A whole economy of agents: work, shops, loans, failures and owners | Printed in the guide |
| `fair_coin` | Meetings at random, and `quantile`, with 2,000 households | |
| `shoppers` | Choice among shops, with 2,000 shoppers | |
| `inflation_views` | Estimation inside Minsky: 1,000 tries of 100 people each against US inflation | |
| `inflation_learning` | The same with tries that die and are copied, for settings that drift | |

`qa.py quick` compares the large models, `qa.py full` all twenty-nine. A model added to either folder is picked up by itself. The
tests check that every `.mky` is up to date, that every model shows what it claims, and that what the guide prints is the same
as the file here. Every picture is exported by Minsky 3.34.2 from the built files: the canvas and its bookmarks as the file opens,
the tabs after a run. Two versions that build the same file get no pictures. `quick` takes about 10 seconds, or 50 if every
other model is drawn differently, most of it for the two estimated models; `post_growth` alone takes 100.

Models that name a CSV file are built from the folder it is in:

    cd models/data
    python ../../mky/mky.py build ../us_quarterly.yml -o ../us_quarterly.mky

## Log

| Date | What happened |
|---|---|
| Dec 2025 to Jan 2026 | First attempt, in `agent-minsky`: commands sent to the open Minsky app, a browser view of models, a separate Python solver, and our own modified Minsky with discrete time. Most of it needed Minsky running, which an agent in a sandbox cannot have |
| 2026-12-21 to 12-27 | Minsky Web built as a separate app with its own engine and file format. Still the alternative if `.mky` gets in the way |
| 2026-12-26 | New approach: the agent writes `model.yml` and plain Python compiles it. First `mky.py` and `GUIDE.md`; demo written by a fresh agent and matched in Minsky 3.34.2; `run` and `sweep` added |
| 2026-12-26 | Modified Minsky dropped, because its vector Godley tables gave wrong numbers with no error. `proof/` showed that unmodified Minsky can run discrete-time and estimated models |
| 2026-12-27 | Discrete time, data and estimation merged into `mky.py`. Everything moved here from `agent-minsky`, and the 2.6 GB Minsky source cut to one 62 MB test file. Editing tested on 170 real files. Repo published |
| 2026-12-27 | Feedback loops: `loops` lists them, and `canvas: {loops: true}` draws them as loops. The version in `agent-minsky` had only worked in a browser |
| 2026-12-27 | Faulty drawings read as Minsky reads them: spare integrators, missing inputs, flows that divide by zero. A stock that nothing changes, usually a misspelled name, is reported. Checked against Minsky, and nothing else changed in the 170 real files |
| 2026-12-27 | `render` draws the canvas without Minsky, so the agent can check a layout before handing over the file |
| 2026-12-27 | An agent in a sandbox without Minsky went through everything `mky.py` does, from writing `model.yml` to the drawn canvas, and reported no failures. Every command except `estimates`, which the demo has no use for, also ran here on the demo with Python 3.12 and numpy 1.26 |
| 2026-12-27 | The canvas explains itself: a Start here panel, the main settings with their sliders, and a caption on each equation, table and plot. Legends moved off the lines. `render` can show the plots after a run. Fixed: wrong line colours in plots with more lines on the right than on the left |
| 2026-12-27 | The canvas is wider than tall: the demo went from 2360 by 7642 to 4837 by 2853. Loops are drawn unless turned off, can be named, and hold more of a model: in the demo 41 of 50 equations are on or beside one, up from 32. `loops` also says why the others are not. Each equation is written out above its wiring. Fixed: `edit` given the original `model.yml` moved plots, and tables with a display name, that had not changed |
| 2026-12-27 | Switches: `Switch(rule, a, b, c)` lets one setting choose between versions of a model, and a Minsky switch with any number of cases is read as that. Fixed: `Piecewise((a / b, b > 0), (0, True))` gave no value in Minsky at b = 0, because Minsky works out both cases, while `run` gave 0. The compiler now protects `b`, and `run` stops where Minsky would. `canvas.ratio` sets the shape of the canvas |
| 2026-12-27 | Scenarios: a `scenarios` section names versions of a model, each changing one or more parameters for all or part of a run. The compiler writes the setting that chooses and the switches. `compare` runs them side by side, and `render` can draw them all in the same plots. Every scenario of `demo/scenarios.yml`, and of a discrete model, matches Minsky. `presets`, `experiments` and `plots`, which were ignored in silence, now give a warning |
| 2026-12-27 | Bookmarks and tabs: each file opens with a Dashboard tab that holds every plot, the main settings, the scenarios and the text, and with bookmarks for the whole model, Start here and each section. `canvas.views` and `canvas.tabs` add or replace them. Tabs are shaped like a screen however many plots they hold, and open zoomed to fit. Plots mark when the chosen scenario starts and ends. `render` draws a tab or a bookmark, and `edit` keeps both in step. Every tab and bookmark opens in both Minsky engines and the scenario slider works on the tab; none of it has been clicked through in the app |
| 2026-12-27 | Payments: `{from: Firms, to: Households, amount: Wages}` is written once and entered in every table it touches, with net worth taking what is left. Opening net worth is worked out. `expect` lists the results a model must show, and `verify` tests them, runs every scenario and reports accounts that run out. All mistakes come in one message. Units are worked out from the formulas, which catches an interest rate that depends on the amount of debt. Both demos are now written this way: same tables, same results. The 142 older `model.yml` files that compile still give the same `.mky`, byte for byte |
| 2026-12-27 | `GUIDE.md` is all an agent has to read: it lists every function with what it returns, every command, the names the compiler reserves, and a complete model with scenarios. Tests fail if `mky.py` accepts or returns something the guide leaves out. Two fresh agents, told not to open `mky.py`, built, ran, drew and edited models of their own from the guide alone. Fixed, both found by them: `edit` lost descriptions when a formula changed, of that equation and of the parameters and stocks in it, and the CSV from `compare` had two columns called `scenario`. Also fixed: `edit` crashed on two real files, because tabs did not find a setting written `:x`, which in Minsky means x of the whole model |
| 2026-12-27 | Loops that share a stretch are drawn as one figure, with a second path inside where there is one, and this is the default; `join_loops: false` draws each on its own. The words on the canvas centre on the loops: what drives the model, what happens round each loop (`says`), how joined loops act on each other, and an arrow by each variable for the way it moves |
| 2026-12-27 | First case, `cases/velocity`, by a fresh agent with only `mky.py` and the guide, which now has a section on time, delays, where each stock goes and what gives way. Its eight scenarios match a separate solver and Minsky 3.34.2. `sweep` no longer stops when a case overflows |
| 2026-12-27 | `stress` draws random settings, tests every result under `expect` in each, and shows which setting separates the cases that break one |
| 2026-12-28 | One spelling for each setting, and a warning for any key that does nothing. `verify` fails a model whose books do not balance, which was only a warning. A dashed arrow on a loop says what happens there, such as `adds to Loans`. The guide explains when to plot one variable against another, and every demo has an `expect` that the tests check. The 141 older `agent-minsky` models that compile give the same `.mky` apart from those arrows, once a copy is converted to today's spellings; the originals keep theirs, because that project's own tools read them |
| 2026-12-28 | Files work in Minsky 3.3.1 as well as in 3.34.2. The older version always gives a plot four places on each side and goes by the place, so plots with fewer had right-hand lines on the left axis and one-against-another plots drawn against time: 8 of 24 in the demos and `cases/velocity`. Every plot now leaves room for four, and the tests also run in 3.3.1 |
| 2026-12-28 | The canvas opens on a dashboard at full size: the main settings and Start here, with every plot beside them. Minsky 3.3 shrinks the plots on a tab whenever the canvas is zoomed out, and this one stays readable. The Dashboard tab is still there. `canvas.plots: right` draws plots in their sections, as before |
| 2026-12-28 | Hovering shows what a thing is: its name and meaning on variables, the rate equation as well on integrals, and the description on tables and plots. `hover` replaces any of them. Before, only `short_description` was shown, integrals, tables and plots had nothing, notes showed the compiler's own tags, and a stock that stands only in a table lost its texts. In the demos, the guide's models and `cases/velocity`, the canvas is the same to the pixel in all three versions of Minsky |
| 2026-12-28 | Behavior claims: `expect` can say that a variable settles, swings, grows steadily or runs away, and `verify` judges it from the numbers of the path. A run too short to tell does not fail, but is listed under `untested` and printed as NOT TESTED with how long to run. `stress` keeps such cases apart and gives the value at which a setting tips the result: the doom loop stops running away when spending cuts reach 1.93 for each unit of interest, up from 0.5. A run that blows up names the variable, the loop and the nearest settings that hold. `baseline` works out the settings at which chosen variables hold still; it finds the calibration of the rate-hike demo again from settings up to 60% off. No picture and no result changed |
| 2026-12-29 | Loop strength: `canvas.loop_strength` writes on each loop what happens to the result when that loop is made 10% stronger, and how it changes growth and swings. `qa/loops.py` compares the ways of measuring it. Continuous time only, and less reliable with thousands of loops |
| 2026-12-29 | Groups: `canvas.groups` folds a model into one box for each sector or section, with what it takes and gives on its edges, and `render --group` draws one opened. The rate-hike canvas takes 40% of its area by sector and 47% by section. Every demo gives the same results with and without boxes in Minsky 3.34.2 and 3.3.1. An opened box is drawn about 15% smaller in 3.34.2 than by `render`. Not yet opened by hand in the app |
| 2026-12-29 | Coefficients that move: `forget` or `window` estimates an equation again every period on the data up to the one before. They match statsmodels, and Minsky and `run` agree. On US consumption they forecast slightly better than fixed ones over short horizons before 2020 and clearly worse from 2022 |
| 2026-12-29 | `stress` in a `model.yml` keeps the range each setting is tried over, so `stress model.yml` needs no other input. Fixed: some models read back from a `.mky` could not be built again, because a second path was joined to an equation drawn on another loop |
| 2026-12-30 | Five fresh agents, one for each question in `qa/questions.yml`, answered from the guide alone. All five models balance and pass `verify`; none used groups or loop strength. Fixed, all found through them: a loop listed under `canvas.loops` could be missing from the canvas without a message, a run that blew up right after a timed change stopped a whole `sweep` or `stress`, long opening balances stood in tables as `E_{F\_open}` and now as `EF_0`, and `qa.py score` failed when one side had no answers |
| 2026-12-30 | The canvas puts loops first. When `canvas.loops` lists loops, only those are drawn. A box now holds equations of a loop and stands in it, wired in on both sides with a plot on its face; the boxes for whole sectors and sections, which stood apart from the loops, are gone. Every core demo was drawn with boxes and gives the same results in Minsky 3.34.2 and 3.3.1; `doom_loop` ships with three, the others without. In the app the boxes draw their curves; the first version lacked a wire there, because Minsky hides one that runs from box to box, so an arrow now stands between two boxes. `functions` are written once and called with different inputs, and `opens_with` chooses the scenario a file opens on. Text in tables has one size, tabs fit the window and neighboring scenarios share the box of a value |
| 2026-12-30 | A run takes 15 to 27 ms on most models in place of 40 to 121, with every number the same to the last digit; models with data series are as before. `stress` counts a run that grows without limit where it settles the question: in the doom loop 47 of 200 cases that had no result now break the claim that debt stays below twice output. `verify` names two lines of a plot that hide each other, which was so in `doom_loop` and `rate_hike` until their plots were changed. A setting that scenarios change is set by its own name, without `_base` |
| 2026-12-30 | The models tracked went from 17 to 13, all in `models/` with each `.mky` beside its `.yml`. Gone: the guide's Population model, whose place Goodwin takes, a second SIM, a second copy of the credit crunch, and the two-country model, whose check is now a test. No kept model changed |
| 2026-12-30 | Six fresh agents answered from the guide alone, five on the same questions as in the morning and one asked for boxes. All models balance and pass `verify`, in fewer versions than before on four of the five; only the one asked for boxes drew any, four of them, each on a loop. Fixed, all found through them: a missing unit could keep `check` busy for ever, a line at rest but for rounding filled memory when its plot was drawn, and an opening value written as a formula kept its old number when `run`, `sweep`, `expect` or `stress` changed a setting in it. A slider under `controls` that cannot move such a value in Minsky now gives a warning. No kept model changed |
| 2026-12-30 | A measure can look at part of a run, such as `swing gap from 60` or `max Y from 10 to t_slump`, in `expect`, `stress`, `sweep`, `compare` and `canvas.loop_strength`. Asked for by both agents that answered the housing question: over the whole run, the slump a policy causes hides how calm prices are afterwards. No kept model changed |
| 2026-12-30 | Three things on the canvas that puzzled the fresh agents. The last cell of a table's opening row can show names where 0 is expected, because Minsky adds up names and not their values; Start here says so in models where it happens, two of ours among them. The title of a box no longer covers the curve of its plot in Minsky 3.34.2, and the box is wide enough for it. `loops` says why a drawn loop is a ring of its own instead of part of a joined figure, and the guide gives the rules. Results are the same |
| 2026-12-30 | Names in any text on the canvas are shown as on the boxes. Minsky read `h_min` in a description as h with a small m, and then in, and lost the space after a Greek letter, so `raise eta to 0.4` ran together. `read` gives back the names as they were written. Two kept models had such a name; results are the same |
| 2026-12-31 | Claims under `expect` can have a condition (`when`), so that a rescue is judged only where there is a crisis, and a `margin` within which two runs count as about the same. A difference between two scenarios counts even if one of them grows without limit. On one agent's debt crisis, whether spending cuts keep the interest rate lower had no result in 151 of 200 random cases when asked of the debt ratio, and in 27 when asked of the peak interest rate, which is what runs away. `stress` also gives the lowest, middle and highest value of each claim, and `workers=8` shares its work among eight processes: 272 seconds became 56 on that model and 186 became 31 on the housing one, with every number the same. No kept model changed |
| 2026-12-31 | `GUIDE.md` is shorter: what an agent has to read for a model without data went from 139,000 characters to 106,000. Discrete time, data and estimation moved to the end, as section 17, marked as one to skip. The table of messages keeps only those that do not already say what to do. Every example, key, function and option is still there. Not yet tried by fresh agents. `mky.py` and all models unchanged |
| 2026-12-31 | `mky.py` loads what it needs to start processes only when `stress` is given `workers`. Before, a sandbox that refuses `subprocess`, `threading`, `queue` or `pickle` could not load the file at all. A test refuses them and builds, verifies, runs, draws and stresses a model. No model changed |
| 2026-12-31 | The models are now two sets of ten: large ones in `models/`, one economic question each, and small ones in `models/unit/`, one part of the compiler each. `debt_boom`, `housing` and `doom_loop` have full balance sheets; the first two give the same results as before, and the third is a new version with other numbers, set so that the claims of the old one still hold. Three are new: `dollar_debt`, `shadow_banks`, whose cycle keeps itself going, and stops if lenders never take fright or if public debt does not replace shadow loans, and `wealth_classes`, where money given to the lowest class lifts its spending for good, but the lasting gain in households' net worth is all with the top one. `us_quarterly` and `euro_panel` state claims. `us_continuous` moved to `proof/`. In `mky.py`, `Sum(q, W_{q})` adds up over the labels of `for_each`, and `{low: 1, top: 3}` gives each label its own value |
| 2026-12-31 | The claims of `doom_loop`, `dollar_debt`, `wealth_classes`, `shadow_banks`, `housing` and `debt_boom` say what each force does, by comparing runs with and without it, in place of exact levels that held only at the models' own settings. In 300 random cases for each model, 38 of 44 claims never broke; before, 16 of 44. The ranges of `shadow_banks` are twice as wide. `doom_loop`, `shadow_banks` and `housing` have scenarios, so each case can be picked in Minsky. No equation changed and all results are the same. Found on the way: in `debt_boom` the swings stay the same size if debt costs nothing, so it is interest that makes them grow; in `wealth_classes` higher interest takes income from the low class only for some months; in `shadow_banks` the cycle dies out if fright is weak and comes early |
| 2026-12-31 | In `housing` the price can no longer fall below 0, and builders can no longer build less than nothing. The price moves in percent of itself, building follows the price as a power, and people want a few fewer homes when homes are dear. The swings grow more and more slowly and in the long run keep their size, where before they grew until the numbers made no sense. The results of this model are new: in 60 years the price moves between 0.72 and 1.20, before between 0.37 and 1.44. The cycle dies out when new loans bid for fewer than about 0.41 homes per unit |
| 2026-12-31 | `GUIDE.md` asks for runs that play for 30 seconds to a minute, so that whoever presses Play has time to think through what each part shows: `tmax` in the hundreds, or a smaller `step_max`. The length has not been timed in the app. `mky.py` and all models unchanged |
| 2026-12-31 | The examples in `GUIDE.md` play longer, since agents copy them. Goodwin runs for 200 years in place of 100, and the two credit models take steps a fifth as large over the same years, so Play takes 2,900 to 4,300 screen updates in place of 570 to 1,430. Model SIM keeps its 60 periods: it has settled by then, and more would only add a flat line. Equations and claims unchanged |
| 2026-12-31 | The guide puts running a model and explaining what it does at its center: a section on reading a run against the feedback loops, and `verify` and `run` say what each variable does and on which loop. `verify` warns when something runs away or swings wider with no claim about it, but not of swings that are a rounding error. Four fresh agents, one with the old and one with the new guide on each of two questions, came to the same conclusions. Their claims survived random settings in 67% with the old guide and 72% with the new one for the doom loop, and 68% and 58% for housing, so one agent on each side shows no gain. They did show what was missing: `tipping` finds the value at which a result changes, alone or along a second setting, and says when the run was too short to be sure; the guide covers the run length of a model that runs away and a policy that changes an opening value. Every change now gets an interactive page of toy demos (`qa/page.py`). All charts and canvases on it, and all pictures of `qa.py`, are exported by Minsky. Before, `qa.py` used our own drawing and stopped with an error at a log axis |
| 2026-12-31 | Models of many agents: every person, firm or bank can have numbers of its own, with matching, random draws, failure and replacement, inside accounts that balance. They build, run, verify, sweep, draw and read back like other models. `fit` finds the settings that match data and how sure that makes us, `distribution` shows how something is spread over agents, and `sweep` averages over seeds. Seven new models, two of which estimate from US data inside Minsky. Results of the earlier models are unchanged |
| 2027-01-01 | The guide has what it takes to build an economy of people, firms and banks: recipes for the patterns that recur, a complete model (`people_firms_banks`), loans between banks, entry and exit, and estimates that follow a link that changes. A seed now draws other people too, and not only other luck, so claims are tested on more than one town; seed 1 gives what it gave before. Fixed: in continuous time the balance sheets in Minsky used the flows of agents from the last step and drifted away from them, which neither `run` nor `verify` could show; `fit` stopped from a terminal; payments such as `tax * sum(wages)` did not balance, and one with a random number drew it anew for each account. Loops that would make Minsky stop with "wiring loop detected" are each drawn on their own. Two fresh agents answered from the two files alone; what stopped them is in the guide. Two claims about doubt in the inflation models held for some seeds only and now say what holds for all 40 tried. Results of the large models are unchanged |
| 2027-01-01 | A new large model, `post_growth`, rebuilds Rey (2026): 1,000 households in three classes, firms, banks and a government over 30 years, in business as usual and the paper's nine scenarios, with the curves of its Figures 4 to 9 dashed beside the model's. Three things the paper leaves out were read from its figures: output may be at most beta times last month's, the limit stops falling at a share of the first emissions, and production gets cleaner by 0.36% a month. Tax rates, interest rates, public purchases and support for the jobless are not in the paper and were fitted. With output held level or left free, output, public spending, jobs and the Gini are on average 2 to 4% from the paper's. With a falling limit output is 12% off and there are three to four times too many jobs at the end, and Figure 9 is not matched in any run. Of its 11 claims, 10 held in all of 100 random cases and one in 99. `verify` says of two lines that they run away, public spending and the Gini in one scenario each. The test allows these two: in each of 24 draws there was some such warning, mostly about other lines, and every claim held. `mky.py` and all other models unchanged |

## Using the compiler

    python mky/mky.py                                            # menu
    python mky/mky.py build model.yml -o model.mky
    python mky/mky.py verify model.yml                           # is it right, and does it show what it should?
    python mky/mky.py stress model.yml                           # do those results survive random settings?
    python mky/mky.py stress model.yml --workers 8               # the same, shared among eight processes
    python mky/mky.py tipping model.yml --vary hike=0:0.1          # where does its first result stop holding?
    python mky/mky.py baseline model.yml --steady debt_ratio --free alpha -o steady.yml    # settings at which it starts at rest
    python mky/mky.py run model.yml --set hike=0.05
    python mky/mky.py sweep model.yml --vary hike=0:0.05:6
    python mky/mky.py sweep model.yml --vary tax=0:0.4:5 --seeds 8 -o sweep.mky     # averages over luck, drawn by Minsky
    python mky/mky.py distribution model.yml --show M --at 0 60 -o spread.mky       # who has how much
    python mky/mky.py fit model.yml --workers 8                  # which settings match the data?
    python mky/mky.py compare model.yml --measure "min Y"          # its scenarios side by side
    python mky/mky.py estimates model.yml                        # its estimated equations
    python mky/mky.py layouts model.yml                          # ways to connect its equations
    python mky/mky.py loops model.yml                            # its feedback loops
    python mky/mky.py render model.yml -o model.png              # its canvas, as Minsky draws it
    python mky/mky.py render model.yml --run --set hike=0.05     # the same after a run, plots filled in
    python mky/mky.py render model.yml --compare                 # every scenario in the same plots
    python mky/mky.py render model.yml --tab --run               # its Dashboard tab after a run
    python mky/mky.py render model.yml --view Dashboard          # what a bookmark shows

Feedback loops are drawn as loops, with icons turned to follow them and curved wires.
`canvas: {loops: false}` in a `model.yml` gives straight trees instead.

Reading a `model.yml` needs PyYAML, running one in continuous time needs scipy, agents and a PNG need numpy, and `fit` needs both.
The tests check the output in three versions of Minsky: 3.34.2, the installed Ravel app's
3.18.0, and 3.3.1 from February 2024. Bookmarks, tabs and marker lines are only checked
in the first two; the guide lists what 3.3.1 shows differently:

    uv run --python /opt/homebrew/bin/python3 --with scipy,pyyaml,numpy python -m unittest discover mky

`test-engine/pyminsky.so` is the engine of unmodified Minsky 3.34.2 as one file (62 MB,
for a Mac with Homebrew's Python 3.14). It is not in the repo. To make it, clone that tag of
`highperformancecoder/minsky` with its submodules and run `make NOWERROR=1 pyminsky.so`.

`test-engine/minsky-3.3.1` (57 MB) is made by `engine-3.3.1/build.sh`. Minsky 3.3.1 has no
`pyminsky`, so `engine-3.3.1/pyminsky.py` passes the same calls to its REST engine. `changes.patch`
holds what it takes to compile on this Mac, a smaller drawing area that today's cairo can handle,
and a command that lists every value. How it calculates and draws a model is unchanged.

## Every change gets a page of demos

Whatever changes, in the compiler, the guide, a model or the drawing, comes with an interactive page that shows it before
and after. Each demo on it is a toy model made to show that change, and both versions of `mky.py` run it at every setting of
its sliders.

Every chart is Minsky's own picture of a plot in the model: the `.mky` is built, run in Minsky 3.34.2 at the file's own settings,
and the plot exported. Nothing else draws a chart, so a result can be shown only if the model plots it. Each demo has its `.mky`
to download: open it, press Play, and the same chart appears.

| What changed | What the page shows |
|---|---|
| Results | Minsky's plots from both versions, over the sliders and scenarios |
| Layout | Both canvases, as Minsky draws them, on top of each other, to swipe across, with the changes boxed |
| What a command or function does | What each version prints, side by side, with the changed lines marked |
| `qa.py` | The pictures each version of it makes of the same two models |

    uv run qa/page.py                                 # menu
    uv run qa/page.py list
    uv run qa/page.py build behavior-report --open    # demos/behavior-report.yml -> pages/behavior-report.html

Building a page needs `test-engine/pyminsky.so`. A page is one file that works offline. It is not in the repo: `demos/` is, and names the two commits, so any page can be built
again. The page works out by itself what differs, and the command says so when a demo shows no difference.

## Working on it in several sessions at once

Each session gets a folder and a branch of its own beside this repo, in `experiment-harness-wt/`.
The main folder only receives finished work, one session at a time.

    python worktree.py                   # menu
    python worktree.py new canvas        # a folder and branch, with the test engines
    python worktree.py prepare canvas    # take main in, rebuild every .mky, test all of it against main
    python worktree.py land canvas       # move main to what was tested, and push
    python worktree.py remove canvas     # once it has landed

Nearly every change to the compiler rewrites thousands of lines in the `.mky` files, so two
sessions always conflict there. A merge keeps one side's and `prepare` builds them again.
`land` refuses a session that has changed since it was tested, or that lacks something in main.

## Do conditions mean the same as in Minsky?

Checked on 2026-12-27 with 1,500 random formulas mixing `Piecewise`, `Switch`, logic, division and
logs, half in Minsky 3.34.2 and half in 3.18.0:

| Result | Formulas |
|---|---|
| `run` and Minsky give the same value | 1,309 |
| Neither has a value | 168 |
| `run` gives none where Minsky lets a missing or infinite part drop out, as in `Min(log(0), 2)` | 23 |
| Different values | 0 |

All 1,500 also came back from the `.mky` as the same formula. In 11 real files that have switches and
that `run` accepts, every variable matched Minsky after three units of time.

## What can a model prove? The velocity case

The question: can prices keep rising when no new money is created? `models/velocity.yml` has three versions of what people
do when their balance gets thin. Money is constant, and 600 random cases of each were run for 60 years.

| When balances get thin | Inflation goes on | Prices settle | Neither, after 60 years | No solution |
|---|---|---|---|---|
| Nobody reacts | 296 | 156 | 148 | 0 |
| People gradually spend less | 53 | 301 | 235 | 11 |
| Spending stops at a minimum balance | 73 | 252 | 275 | 0 |

The books balance in every one of these, so stock-flow consistency does not settle the question. It shows what each side
has to assume.

| Layer | What it establishes |
|---|---|
| Books and units, checked by `verify` | Every payment has two sides, for any parameter values |
| `expect` | A claim holds at the chosen values |
| Random settings with `stress` | No counterexample among the cases tried. Not a proof |
| Data | Which version describes the world. The model cannot say |

    python qa/velocity_search.py                                 # menu
    python qa/velocity_search.py --task search

## Is the picture right?

`render` was compared with the pictures and port positions Minsky 3.34.2 gives for the
same files, in its default font.

| Compared | Result |
|---|---|
| Ports in 63 of the 170 files below, 10,357 of them | None more than 0.01 units off |
| Ports in every model in the guide and in `rate_hike`, with and without loops | None more than 0.02 units off; checked by the tests |
| Every kind of icon, turned eight ways and resized | The same |
| 11 pictures, pixel by pixel | At least 99.5% of the ink in each lies within 1.5 pixels of the other's |
| 5 pictures after a run: `rate_hike` and every model in the guide with a plot | At least 96.9% of the ink in each lies within 2 pixels of the other's; the curves look the same |

The other 107 files are refused with a reason, mostly for groups, sheets, tables shown as icons
or age. The blank margin can differ by up to 2 pixels, and letters look slightly lighter.

Letter shapes are Arimo's, under the SIL Open Font License, which is kept in `mky.py` with them.

## The question is really three questions

"Use Minsky" can mean its file format, its engine or its app. Each can be chosen
separately.

```
   1 FILE                     2 ENGINE                    3 SCREEN
   what a model is saved as   what computes the results   what a person looks at
   ┌────────────────────┐     ┌────────────────────┐      ┌────────────────────┐
   │ .mky               │     │ Minsky's own       │      │ Minsky app         │
   │ Minsky Web JSON    │ ──→ │ Minsky Web's       │ ──→  │ Minsky Web         │
   │ model.yml          │     │ a small Python one │      │ the agent's charts │
   └────────────────────┘     └────────────────────┘      └────────────────────┘
```

For example, the agent could save `.mky` files that anyone can open in Minsky while
computing the results with a small Python solver.

## What the agent can run

An agent is assumed to have one way to run code: a Python script in a sandbox.

| Assumption | What it means here |
|---|---|
| Only plain Python files are easy to add | One file with no dependencies is the easiest thing to give it |
| numpy, pandas, scipy and statsmodels are available | A solver and parameter estimation can be written with what is there |
| A script has minutes, not hours | Enough for single runs; large searches must be split up |
| No desktop, and no app left open between calls | Anything that drives an open window is ruled out |

## What we have

| Piece | Edits `.mky` | Runs models | Could work in a Python sandbox |
|---|---|---|---|
| `mky/mky.py`: one file that builds, reads, edits, checks, runs and draws `.mky`, in continuous or discrete time, with data, estimation and agents | Yes | Yes, without Minsky | Yes, an agent has used it in one; continuous runs also need scipy, and a PNG needs numpy |
| `pyminsky`: Minsky's own engine, called from Python | Loads and saves | Yes, with no window | Only if built for the sandbox's system |
| `../../agent-minsky/minsky_engine`: scipy solver for `model.yml` | No | Yes | Yes, with sympy and PyYAML |
| `../../agent-minsky/minsky_dsl`: sends commands to the open Minsky app | Yes | Yes | No, it needs the app open |
| `../../minsky-web/engine`: our Rust engine | No, it has its own JSON format | Yes, also from the command line | Only if compiled for the sandbox's system |

Minsky itself runs discrete-time and empirical models, as the next section shows,
and `mky.py` writes them from a `model.yml`; its `GUIDE.md` section 17 explains how.
It runs agent-based models too, as arrays with one number for each agent (section 18).
What its formulas lack, the compiler builds from what they have:

| Missing in Minsky | What `mky.py` writes instead | Cost |
|---|---|---|
| Random numbers | A formula of the date and a seed, which gives the same numbers in Minsky and in Python | One equation for each kind of chance |
| Sorting | Halving the range 18 times to find a quantile | 20 equations; 4 ms a period for 2,000 agents |
| A line in random order | Two shuffles by multiplication, and a running sum | 8 equations; 5 ms |
| Conditions for each agent | Sums of cases times 0 or 1 | None |
| Agents who enter or leave | A new one takes the place of one that failed | The number of agents is fixed |
| Two lists of the same people | A second set of labels, since Minsky takes axes with equal labels for one | None |

Minsky searches the whole model for each name when it opens a file, so loading takes four times as long with twice the equations,
while agents cost little up to some tens of thousands. A quarter of `agent_economy` with 20,000 people and 2,000 firms takes 0.27 s in Minsky and 0.007 s in
`run`; with 100,000 and 10,000 it is 1.75 and 0.046 s. Minsky Web handles agents as well.

## Proof: empirical and discrete-time models in unmodified Minsky

`proof/proof.py` uses `mky.py` to compile models from `models/`, and `us_continuous.yml` beside it, to an ordinary `.mky` that holds the
data, the estimation and the model. Minsky does all the arithmetic. Each file is saved by
Minsky, reopened and run, then compared with a separate calculation in numpy,
statsmodels and scipy.

| Model | What it shows | Largest difference from the referee |
|---|---|---|
| `sim` | Discrete time; Godley and Lavoie's SIM, 101 periods | 2e-16 |
| `us_quarterly` | 4 equations estimated and simulated, US data, 145 quarters | 3e-13 coefficients, 4e-14 paths |
| the same, residuals added back | Reproduces the published data | 6e-12 |
| the same, last 12 quarters blanked | Follows the data, then forecasts from the equations | 6e-12 |
| `us_continuous` | Continuous time, data and estimates, 1990 to 2020 | 4e-7, the solver's own step error |
| `euro_panel` | One set of equations written out for 4 countries | 3e-12 |

The results are identical in Minsky 3.34.2 and in the installed Ravel app's engine,
3.18.0. The files were run through the engine from Python, not by hand in the app.

How it works:

```
   data        a CSV series becomes a tensor parameter stored inside the .mky
   today       gather(series, clock) reads the current period
   estimates   mean and covariance of the tensors, then ordinary scalar equations
   discrete    solver order 1, implicit off, step = one period: stock += flow
   X(-1)       a stock shows its opening balance; any other lag is a small stock
   circles     C depends on Y and Y on C: solved exactly if linear, else 4 rounds of correction
```

Limits of Minsky, each demonstrated by `proof.py limits`:

- A whole vector cannot be a flow in a Godley table, so countries and sectors are
  written out one by one.
- A flow that uses `t`, or a tensor held in an ordinary variable, is displayed one
  step late. The balances are right. The compiler uses a clock stock and builds
  tensor expressions only from stored data and stocks.
- A number typed as an opening balance in a table keeps six digits. The compiler
  uses a named parameter.
- Past the last data point a series is missing, with no message.
- A switch passes on a missing value even from the side it does not choose. The
  compiler holds residuals at the last period that has one.

Limits of the compiler: estimation is ordinary least squares with fixed samples, no
instruments or systems. Lagged ratios fitted this way are not a test for
cointegration. The estimation and solver equations fill most of the canvas: the US
model has 269 equations, of which 13 are the economics. The
US balances leave out revaluations.

    cd proof
    uv run --with numpy,scipy,statsmodels,pandas,pyyaml python proof.py        # menu
    uv run --with numpy,scipy,statsmodels,pandas,pyyaml python proof.py all    # about 3 minutes

## Test: can we edit real Minsky files safely?

Run on 2026-12-27 on the 170 different files in
`../../agent-minsky/corpus/3_mky_corpus/` and Minsky's own examples. Each was read,
written back with no changes, then run for 100 steps in Minsky 3.34.2 next to the
original.

| Result | Edited in place | Rebuilt from scratch |
|---|---|---|
| Same results as the original | 146 | 126 |
| Refused by `mky.py`, with the reason | 24 | 24 |
| Ran, but gave different results | 0 | 14 |
| Minsky could not open or run the new file | 0 | 6 |

```
   edited in place   █████████████████████░░░░   146 of 170 the same, the rest refused
   rebuilt           ███████████████████░░░░░░   126 of 170 the same
```

- Of the 24 refused, 15 are in a format older than Minsky 2.19, 8 have two names that
  would look the same in Minsky, and 1 uses a user-defined function.
- `edit` is the safe way to change someone else's file. It leaves alone the parts
  `model.yml` cannot express, such as arrays, which 71 of the files have.
- `build` loses those parts, which is why most of the 20 failed rebuilds failed. Of the
  79 accepted files without such parts, 76 rebuild with the same results.
- The test makes no changes. Whether a real change gives the right answer in someone
  else's model is experiment 2 below.

## Options

| | A. Minsky files, Python solver | B. Minsky files, Minsky engine | C. Our own tool |
|---|---|---|---|
| File | `.mky` | `.mky` | Minsky Web JSON |
| Engine | `run` and `sweep` in `mky.py` | `pyminsky` | Minsky Web's engine |
| For | Plain Python; files open in Minsky; discrete time and estimation match Minsky's engine | Results are Minsky's by definition; discrete time and estimation are proven | Agents, vectors, accounting checked at every step |
| Against | Runs only what `mky.py` can express, so not files with other array functions | Linux build with graphics libraries; Minsky is GPL v3, which sets conditions on passing it on | Nobody else has the format; needs a compiled engine; no `.mky` import |
| To get started | Least | A build for each system | Most to build and maintain |

**Starting point: A.** It is the quickest to give to an agent. `pyminsky` stays
on this laptop as the referee for whether the results are right. C is worth it if
the experiments show that Minsky's format gets in the way.

## Experiments

Each option gets the same tasks, done by an agent limited to Python 3.12, the
libraries above and scripts of up to 15 minutes.

| # | Task | Passes when |
|---|---|---|
| 1 | Open a `.mky` and explain the model | Sectors, stocks and main feedbacks are right |
| 2 | Change a parameter and report the effect | Numbers match Minsky's engine |
| 3 | Add a sector or instrument to an existing model | Books balance and Minsky opens the file |
| 4 | Build a published model from its paper | Matches the paper's results |
| 5 | Fit a model to real data | Beats a simple forecast out of sample |

Record for each: pass or fail, number of attempts, time taken, and what the agent
got stuck on. Task 5 is also what `../../autoresearch/experiments/sfc-modeling/` needs.

## What would settle it

| If we find | Then |
|---|---|
| The people using the models want to open and change them in Minsky | Keep `.mky` (A or B) |
| Models are mostly built by the agent and seen as charts | The format matters less, and C gets stronger |
| Most useful models are agent-based, or have many sectors or countries | C |
| The Python solver disagrees with Minsky on real models | B |

## Still to find out

- Whether the people who would use the models have Minsky, or could install it.
