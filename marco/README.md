# marco

Should an AI agent take its macro econometrics from MaRCo@BIS, the agent framework the BIS
released in November 2026? It covers vector autoregressions (VARs), local projections,
conditional forecasts and nowcasting.

This folder holds our tests and conclusions. The code is in
`Research/reference_repos/agent_frameworks/marco_bis/` (Apache 2.0) and the paper is
`2026_Lombardi_Park_PerezCruz_MaRCo_BIS_Agentic_Econometrics`.

## Where it stands

The estimation code runs on Python 3.12 with numpy 1.26 and pandas 2.2, is fast enough,
and matched separate calculations in the three places checked. The agent workflow
around it has not been tried yet.

```
   MaRCo@BIS has three parts                               for an agent
   ┌──────────────────────────────────────────────┐
   │ LIBRARY      scripts/lib/, 20,000+ lines     │ ───→  take the modules we need
   ├──────────────────────────────────────────────┤
   │ DICTIONARY   30 published models as YAML,    │ ───→  take as reference data
   │              each with a runnable script     │
   ├──────────────────────────────────────────────┤
   │ SKILLS       12 Markdown playbooks, 7 stages │ ───→  borrow ideas, rewrite
   │              with a person confirming each   │
   └──────────────────────────────────────────────┘
```

## What was tested

Run on 2026-12-26 on this laptop with Python 3.12.11, numpy 1.26.4, pandas 2.2.3,
scipy 1.17.1 and statsmodels 0.15.0.
The FRED files used end in September 2025.

| Test | Result |
|---|---|
| Its own test suite, with the slow tests and FRED data | 1,358 passed, none failed, 8 skipped |
| Its 30 published-model scripts | 27 ran and met all their targets; 3 need data files from the original authors |
| Time per script | 26 took 21 seconds or less; `andrade_ferroni_melosi_2023_higher_moments` took 353 |
| Loading the whole library without plotly or PyYAML | Fails |
| Loading only the modules needed, without them | Works |

Those targets are weaker evidence than they sound. The authors say many are their own
earlier results, not numbers from the papers, and label 17 of the 30 scripts as
demonstrations of a method on different data. So `check.py` compares three methods with
separate calculations on US data, with plotly and PyYAML blocked:

| Method | Compared with | Largest difference |
|---|---|---|
| Bayesian VAR, Minnesota prior | Prior-precision formula in numpy | 2e-8 |
| Forecast given a path for the policy rate | Conditioning a joint normal in numpy | 1e-10 on the central path, 1.2% on band width from random draws |
| Monthly factor with recent months missing | `DynamicFactorMQ` in statsmodels, a different estimator | Correlation 0.9999; missing months within 0.02 standard deviations |

    uv run --python 3.12 --with numpy==1.26.4,pandas==2.2.3,scipy,statsmodels python check.py        # menu
    uv run --python 3.12 --with numpy==1.26.4,pandas==2.2.3,scipy,statsmodels python check.py all    # about a minute

The Bayesian VAR check leaves out two optional parts of the prior that are on by
default. Sign restrictions, instrument-based shocks, mixed-frequency and time-varying
models have not been checked separately.

## What to know before using it

- **It is not maintained.** The public repo is a frozen copy, so fixes would be ours.
- **Scenarios are paths, not causes.** `conditional_forecast` answers "what usually goes
  with rates at 5%", not "what happens if the Fed raises rates to 5%". It takes exact
  paths only, no ranges. `2021_AntolinDiaz_Petrella_RubioRamirez_Structural_Scenario_Analysis`
  covers the first gap and `2024_Chan_Pettenuzzo_Poon_Zhu_Conditional_Forecasts_Large_BVARs`
  the second.
- **Many paths are slow.** With 5 variables and 8 quarters, 2,000 paths took 5 seconds
  and 20,000 took 48. With parameter uncertainty, 1,000 took 3.
- **The workflow stops for a person at most stages.** That suits a researcher at a desk.
  An agent on its own would need it to choose, state its reasons and carry on.
- **The skills add a record more than a better answer.** In the authors' two paired
  sessions, the agent reached the same headline result with and without the framework.
  With it, sources, checks and decisions were logged; one session cost about the same
  and the other about two-thirds more.
- **Turn off the advisor skill.** It can send equations to an outside model. It is off by
  default.

## Recommendation

Take the library first, as a few modules and not the whole package. The three methods
checked here need nine files, about 8,550 lines. Feed them data directly in place of
the library's own data loaders, and draw charts in place of its HTML report.

Then write one skill from the parts of the workflow that hold up without a person:
where each choice came from, checks on signs and stability, and a log of every
specification tried.

## Still to find out

| Question | How |
|---|---|
| Does an agent do better econometrics with the library than by writing its own code? | Same ten tasks with and without it, limited to the same libraries; score against known answers |
| Is `bvar-toolkit` a better source for the Bayesian VARs and nowcasting? It is maintained, MIT licensed and written by a leading author in the field | Run both on the same US data; compare results, speed and lines of code |
| Are the unchecked methods right? | Add sign restrictions and mixed-frequency models to `check.py` |
| Does it load in a sandbox with an import allow-list? | Try it in one |
