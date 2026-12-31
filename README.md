# experiment-harness

A catalog of outside work worth building on: papers, GitHub repos, APIs, packages
and libraries for running multi-agent experiments, doing reinforcement learning,
and modeling. The modeling packages matter most as raw material for tools, since a
good one can eventually be wrapped so that a person or an agent can call it.

A tool that looks worth giving to an AI agent gets its own folder here, where it is tried
out. Research experiments that use the tools live in `../autoresearch/`.

## Tools being tried

| Folder | Question | Status |
|---|---|---|
| `minsky/` | How should an AI agent build, edit and run SFC and system dynamics models: with Minsky, or with something we build? | Works end to end: fresh agents with only the compiler and its guide answered six questions with models that balance and pass their own checks. Whether they do useful work with it is not tested. Open points are in its README |
| `marco/` | Should an AI agent take its macro econometrics from the BIS's MaRCo@BIS? | Library runs on Python 3.12 with numpy 1.26 and matched three separate checks; agent workflow not tried |

```
   papers, repos, APIs,            experiment-harness/          where it gets used
   packages, libraries
   ┌──────────────────┐            ┌──────────────────┐         ┌──────────────────┐
   │ found by search  │ ─────────→ │ what it does     │ ──────→ │ autoresearch/    │
   │ or already held  │            │ what it is for   │         │ experiments      │
   │ in Research/     │            │ tool or not      │ ──────→ │ tools for people │
   └──────────────────┘            └──────────────────┘         │ and agents       │
                                                                └──────────────────┘
```

## What belongs here

| Area | Looking for | Question it should help answer |
|---|---|---|
| Multi-agent experiments | Orchestration frameworks, agent simulation environments, experiment tracking, evaluation harnesses, papers on experiment design | How do we run many agents, or many versions of one, and compare them fairly? |
| Reinforcement learning and model training | Training libraries, environment interfaces, reward design, fine-tuning and RL on language models, RL in economic settings | When does learning from a reward, or training our own model, beat editing a prompt, a skill file or a model? |
| Modeling tools | SFC, agent-based and system dynamics packages, solvers, estimation and calibration, parameter search, econometrics, data APIs | Which of these could become a tool someone can call? |

## Where things are kept

Papers and cloned repos are filed in `Documents/Research/` and listed in its
`registry.csv`; search that before looking for anything. The catalog holds only
what we concluded about each one, with a pointer to the copy or the URL. Tool
folders hold experiments and conclusions, plus the code we would hand to an agent.
Our own apps, such as Minsky Web, stay in their own projects.

## Catalog

Each entry says what the thing does, how it is reached (paper, repo, API, package),
its license and whether it is maintained, and which experiment or tool it could
serve. An entry is added after its source has been opened and read. The `Tool?`
column is one of:

- `candidate`: could be wrapped as a callable tool
- `reference`: useful for ideas or as a check, not to be wrapped
- `unassessed`: held, but not yet evaluated for this purpose

Papers were searched on 2026-12-26 and are filed in `Research/` under the same titles.
Results quoted are the authors' own, and many of the 2026 papers have not been checked
by anyone else. Only MaRCo@BIS has been run here. For papers, `Runs` is our estimate of
what each would need:

- `script`: fits a Python script of a minute or two, once any package it needs is installed
- `write`: the same, but we would write or port the code
- `job`: longer CPU work, or software outside Python
- `LLM`: calls a language model
- `GPU`: one GPU, or a hosted training service

### Multi-agent experiments

`../autoresearch/landscape.md` covers agent architectures for macro and investing.
Simulated economies of language-model agents are under agent-based modeling tools.

**Comparing and improving prompts, skills and agents**

| Paper | What it would give an agent | Code | Runs | Tool? |
|---|---|---|---|---|
| [optimize_anything](https://arxiv.org/abs/2605.19633) (Agrawal et al. 2026) | Improves any text, such as a prompt, skill or script, against a score. Later papers find simpler searches nearly as good and its gains overstated | [gepa](https://github.com/gepa-ai/gepa), MIT | LLM | candidate |
| [SySRs](https://arxiv.org/abs/2606.07726) (Lyu et al. 2026) | Picks the best of several versions by dropping the worst at each round; needed 8% of a full evaluation on average | [Repo](https://github.com/zifanlyu/llm-bandits-sysrs) has no license; short enough to write | write | candidate |
| [Winner's Curse](https://arxiv.org/abs/2610.09239) (Hu, Tang 2026) | Measures how much of a self-improvement gain is luck, by rescoring on unused cases. With 16 test cases, gains were overstated by 13 to 20 points | Files on arXiv | write | candidate |
| [Small-sample evals](https://arxiv.org/abs/2503.01747) (Bowyer et al. 2025) | Honest error bars, and the chance that one version beats another, when there are few test questions | [bayes_evals](https://github.com/sambowyer/bayes_evals), MIT | script | candidate |
| [Auditable agent loop](https://arxiv.org/abs/2603.17381) (Shin 2026) | The agent may edit one script, every try is logged, and a locked holdout is scored once at the end | None found; simple to write | LLM | candidate |
| [Prompt optimization is a coin flip](https://arxiv.org/abs/2604.14585) (Zhang et al. 2026) | A test of about $5 for whether a prompt is worth optimizing; 49% of optimized prompts scored below the plain one | None found | LLM | reference |

### Reinforcement learning and model training

Economic settings with learning agents (R-MABM, tradefloor, ASSUME, mbt_gym, AI
Economist) are listed under agent-based modeling tools.

**Training our own language models**

| Paper | What it would give an agent | Code | Runs | Tool? |
|---|---|---|---|---|
| [AutoTrainess](https://arxiv.org/abs/2606.31551) (Yu et al. 2026) | Skill files that let an agent plan, run and log the training of a small model. The place to start | [AutoTrainess](https://github.com/simple-agent-lab/AutoTrainess), MIT | GPU, 10 hours | candidate |
| [PocketRL](https://arxiv.org/abs/2611.37942) (Chung, Du 2026) | Reinforcement learning on a 7B model on one gaming GPU, for about $5. Tested on math only | [pocketrl](https://github.com/dualverse-ai/pocketrl), Apache 2.0 | GPU, 8 hours | candidate |
| [Learning Rate Matters](https://arxiv.org/abs/2602.04998) (Lee et al. 2026) | The default recipe: once the learning rate is tuned, plain LoRA (training a small add-on to a model) is within 1-2% of nine newer variants | [Repo](https://github.com/yuang-lee/lr-matters-lora) has no license; plain LoRA is in [PEFT](https://github.com/huggingface/peft), Apache 2.0 | GPU | reference |
| [PALM](https://arxiv.org/abs/2609.30316) (Lee et al. 2026) | Updates a model using only text dated before a decision, for backtests that cannot see the future. The trading signal was weak | [palm](https://github.com/seunghan96/palm), no license | GPU, minutes | reference |
| [One Training Example](https://arxiv.org/abs/2609.04172) (Fu et al. 2026) | Teaches a small model from a larger open one with about 16 varied prompts. Published on eight GPUs | [One-Shot-OPD](https://github.com/Thinking-Space/One-Shot-OPD), Apache 2.0 | GPU, several | reference |
| [MergeKit](https://arxiv.org/abs/2403.13257) (Goddard et al. 2024) | Blends a tuned model back into its original to limit what it forgets | [mergekit](https://github.com/arcee-ai/mergekit), LGPL 3 | job | candidate |

Training text written by OpenAI, Anthropic or Google models comes with terms against
building competing models, so an openly licensed teacher is the safer start.

**Learning policies from rewards**

| Paper | What it would give an agent | Code | Runs | Tool? |
|---|---|---|---|---|
| [LogWorthy](https://arxiv.org/abs/2611.22921) (Dang et al. 2026) | Checks whether a record of past decisions can teach a policy at all. Macro history is short, so expect it to say no often | [LogWorthy](https://github.com/tungtokyo1108/LogWorthy), MIT | script | reference |
| [Structural RL](https://arxiv.org/abs/2512.18892) (Yang et al. 2025) | Solves models with many different households and economy-wide shocks in about 2 minutes. The public code does not include the HANK model (households plus sticky prices) | [SRL](https://github.com/StructuralRL/SRL), MIT | GPU | reference |

### Modeling tools

#### Stock-flow consistent

Already in `Research/reference_repos/`:

| Repo | What it is | Tool? |
|---|---|---|
| `sfc_frameworks/sfc_models` | Python; generates a model's equations from how its sectors connect | unassessed |
| `sfc_frameworks/pksfc` | R package that solves Godley-Lavoie style models by Gauss-Seidel | unassessed |
| `sfc_frameworks/macrostat` | Python package, MacroStat | unassessed |
| `paper_replications/begrs_sfc` | Applies the BEGRS estimation toolbox to the Caiani et al. (2016) model; written for GPU and HPC nodes | unassessed |

#### Agent-based

Searched on 2026-12-26: software only, no papers. Entries rest on each repo's
README, license, commit history and declared dependencies. None has been installed
or run, so speed and accuracy claims are the authors' own. "Last commit" is on the
default branch.

What fits is judged against a plain Python 3.12 script with numpy 1.26 and pandas 2.2.
GPL and AGPL licenses carry conditions for anyone who passes the code on.

**Whole-economy models**

| Name | What it is | Language, license | Last commit | Tool? |
|---|---|---|---|---|
| [BeforeIT.jl](https://github.com/bancaditalia/BeforeIT.jl) | Bank of Italy's version of the Poledna et al. forecasting model: national accounts, input-output sectors, scenarios. Ships with Austria and Italy; [CalibrateBeforeIT.jl](https://github.com/ViennaInstitute/CalibrateBeforeIT.jl) (AGPL) prepares all EU27 from Eurostat. No US version | Julia, Apache 2.0 | 2026-12-22 | candidate |
| [macro-main](https://github.com/INET-Complexity/macro-main) | INET Oxford's multi-country model with trade, exchange rates, housing, credit and emissions. The user supplies the raw data; its own example uses France as a stand-in for the US and Canada. Needs torch, numba and HDF5 | Python 3.10-3.12, Apache 2.0 | 2026-11-23 | candidate |
| [bam-engine](https://github.com/kganitis/bam-engine) | The BAM model (Delli Gatti et al. 2011): firms, households and banks in labor, credit and goods markets, with extensions, validation and calibration. Needs only numpy and PyYAML. One author, before version 1.0 | Python 3.11+, MIT | 2026-12-25 | candidate |
| [lsd-rs](https://github.com/RJuro/lsd-rs) | Runs models from LSD without a window, with a JSON command line and an MCP server. Its author reports output identical to LSD, including the original Keynes+Schumpeter model. New, one author | Rust, GPL 3 | 2026-10-11 | candidate |
| [LSD](https://github.com/marcov64/Lsd) | The main platform for evolutionary macro, with the Keynes+Schumpeter family among its examples. Desktop program | C++, GPL | 2026-05-06 | reference |
| [ABCredit.jl](https://github.com/bancaditalia/ABCredit.jl) | Bank of Italy's version of the CATS capital and credit model. [R-MABM](https://github.com/Brusa99/R-MABM) lets firms in it learn by reinforcement learning, from Python | Julia, AGPL 3 | 2025-06-13 | reference |
| [sfctools](https://gitlab.com/dlr-ve/esy/sfctools/framework) | Toolkit for agent-based SFC models: balance sheets, consistency checks, parameters. Held in `sfc_frameworks/sfctools_framework`. Installs a desktop GUI library (PyQt5) | Python, MIT | 2024-01-05 | reference |
| [JMAB](https://github.com/S120/jmab) | The platform behind Caiani et al. (2016); the model itself is in [benchmark](https://github.com/S120/benchmark). A check for Minsky Web's `caiani.json` | Java, MIT terms in README | 2018-09-10 | reference |
| [amor-fati](https://github.com/amor-fati-systems/amor-fati) | SFC agent-based model of Poland that stops if any of 15 accounting identities fails each month | Scala, AGPL 3 | 2026-07-27 | reference |
| [EcoSimpy](https://github.com/sergiolmrivero/EcoSimpy) | Batch engine with models described in JSON; its author has built Keynes+Schumpeter and Caiani versions on it. Needs Python 3.13 | Python, GPL 3 | 2026-12-11 | reference |
| [ejmmp](https://github.com/terna/ejmmp) | Micro-based SFC macro model in notebooks. Held in `abm_frameworks/ejmmp` | Python, CC0 | 2026-12-22 | reference |
| [DSK, SFC version](https://github.com/CoMoS-SA/Reissl_2025) | Keynes+Schumpeter with climate and energy, calibrated to the EU27 | C++, no license file | 2025-12-23 | reference |
| [Eurace@Unibi](https://github.com/ETACE/eurace_unibi) | Large spatial macro model; needs the old FLAME libraries | C, own user agreement | 2020-04-26 | reference |
| [Jamel](https://github.com/pseppecher/jamel) | Monetary macro model with endogenous money | Java, GPL 3 | 2019-05-08 | reference |
| [Mark0](https://github.com/KarlNaumann/Mark0) | Python interface to the small Mark-0 "tipping points" model | C++ and Python, MIT | 2022-06-07 | reference |

**Banks and systemic risk**

| Name | What it is | Language, license | Last commit | Tool? |
|---|---|---|---|---|
| [resilience](https://github.com/ox-inet-resilience/resilience) | Building blocks for system-wide stress tests: banks, hedge funds and asset managers; repo, loans and tradable assets; leverage, LCR and capital limits; fire sales. Unmaintained, and needs a Cython build | Python, Apache 2.0 | 2021-11-22 | candidate |
| [firesale_stresstest](https://github.com/ox-inet-resilience/firesale_stresstest) | The same idea in under 1,000 lines, reproducing Cont-Schaanning (2017) on 2018 EU stress test data. The easiest one to read first | Python, Apache 2.0 | 2021-05-08 | reference |
| [abba](https://github.com/simular-fi/abba) | Banks forming an interbank network under capital rules; built on Mesa | Python, Apache 2.0 | 2024-07-20 | reference |
| [abcFinance](https://github.com/AB-CE/abcFinance) | Double-entry ledger that can be attached to any agent. Its parent, [abcEconomics](https://github.com/AB-CE/abce), is archived | Python, Apache 2.0 | 2020-10-14 | reference |

**Financial markets**

| Name | What it is | Language, license | Last commit | Tool? |
|---|---|---|---|---|
| [PAMS](https://github.com/masanorihirano/pams) | Artificial markets with order books and many agent types. Needs only numpy, scipy and tqdm | Python 3.10+, EPL 1.0 | 2026-10-01 | candidate |
| [tradefloor](https://github.com/simoncoombes/tradefloor) | Simulated stock market where orders move prices and a run can be forked to compare scenarios. Has an MCP server and Gymnasium environments; no Python dependencies. New, one author | Rust and Python 3.11+, MIT or Apache 2.0 | 2026-12-10 | candidate |
| [ABIDES](https://github.com/abides-sim/abides) | Exchange simulator with message delays. The [JPMorgan version](https://github.com/jpmorganchase/abides-jpmc-public) adds Gym environments but is archived and pinned to 2021-22 libraries | Python, BSD 3 | 2020-11-19 | reference |
| [PyMarketSim](https://github.com/dipplestix/pymarketsim) | Order book markets with zero-intelligence, informed and market-making agents, and RL wrappers | Python, MIT | 2026-01-12 | reference |
| [MarS](https://github.com/microsoft/MarS) | Microsoft's order-flow simulator driven by a trained model; only the three smallest models are released | Python, MIT | 2026-09-24 | reference |
| [ESL](https://github.com/INET-Complexity/ESL) | INET Oxford's market mechanisms: price setters, order books, auctions. The Python side lags the C++ and was last published in 2021 | C++, Apache 2.0 | 2025-09-30 | reference |
| [mbt_gym](https://github.com/JJJerome/mbt_gym) | RL environments for market making and execution | Python, BSD 3 | 2024-01-08 | reference |

**Housing, labor, supply chains and energy**

| Name | What it is | Language, license | Last commit | Tool? |
|---|---|---|---|---|
| [ASSUME](https://github.com/assume-framework/assume) | Electricity markets, with generators and demand that can learn to bid. German focus. Needs numpy 2 and pandas 3 | Python 3.11+, MIT | 2026-12-16 | candidate |
| [BoARIO](https://github.com/spjuhel/BoARIO) | How a shock to some sectors and regions spreads through input-output tables (ARIO). Agents are sectors, not firms | Python 3.10+, GPL 3 | 2026-12-23 | candidate |
| [DisruptSC](https://github.com/ccolon/disrupt-sc) | Supply chain disruption over real transport networks; comes with a demo country. Its license is unclear: GPL 3 in the repo, CC BY-NC-ND in the package file | Python 3.10-3.11 | 2026-11-20 | reference |
| [Acclimate](https://github.com/acclimate/acclimate) | Economic losses spreading through global supply | C++, AGPL 3 | 2024-07-16 | reference |
| [AMIRIS](https://github.com/dlr-ve-esy/amiris) | Electricity markets; a year of one zone in under a minute, per its README | Java, Apache 2.0 | 2026-12-16 | reference |
| [UK housing model](https://github.com/INET-Complexity/housing-model) | INET Oxford and Bank of England model of buyers, renters, landlords and lenders. A [2026 student update](https://github.com/max-stoddard/uk-housing-market-abm) adds validation and a dashboard | Java, MIT | 2024-11-12 | reference |
| [PolicySpace2](https://github.com/BAFurtado/PolicySpace2) | Housing, labor and credit in Brazilian cities, for comparing policies | Python, MIT | 2023-05-24 | reference |
| [Canada labor model](https://github.com/RMariaDelRioChanona/CanadaLaborApplication) | Workers moving between occupations as demand shifts (del Rio-Chanona et al.) | Python 3.12, Creative Commons (README says non-commercial) | 2025-03-24 | reference |

**Economies of language-model or learning agents**

| Name | What it is | Language, license | Last commit | Tool? |
|---|---|---|---|---|
| [Concordia](https://github.com/google-deepmind/concordia) | DeepMind's library for simulated people who act in plain language, with a game master deciding what happens | Python 3.12+, Apache 2.0 | 2026-12-22 | reference |
| [AgentSociety 2](https://github.com/tsinghua-fib-lab/AgentSociety) | Platform for social science experiments on simulated people; supports MCP. Heavy install | Python 3.11-3.13, Apache 2.0 | 2026-12-12 | reference |
| [Magentic Marketplace](https://github.com/microsoft/multi-agent-marketplace) | Microsoft's two-sided market of buyer and seller agents, scored on welfare. Needs Docker | Python, MIT | 2026-09-14 | reference |
| [econagents](https://github.com/IBEX-TUDelft/econagents) | Runs lab-style economic games with language models as players, set up in YAML | Python 3.10+, MIT | 2026-11-21 | reference |
| [LLM Economist](https://github.com/sethkarten/LLM-Economist) | A planner sets taxes and worker agents respond | Python, MIT | 2025-07-22 | reference |
| [AI Economist](https://github.com/salesforce/ai-economist) | Salesforce's Gym-style economy for learning tax policy. Archived | Python, BSD 3 | 2022-05-09 | reference |
| [Mesa-LLM](https://github.com/mesa/mesa-llm) | Language-model agents inside Mesa | Python 3.12+, Apache 2.0 | 2026-11-04 | reference |

**General frameworks**

| Name | What it is | Language, license | Last commit | Tool? |
|---|---|---|---|---|
| [Mesa](https://github.com/mesa/mesa) | The standard Python framework. Needs numpy, pandas, scipy and tqdm. Slow with many agents in other frameworks' benchmarks. Version 3.3.0 is held in `abm_frameworks/mesa`; 3.5.5 is current and 4 is in pre-release | Python 3.12+, Apache 2.0 | 2026-12-26 | candidate |
| [AMBER](https://github.com/a11to1n3/AMBER) | Agents in a Polars table, run as a loop, by column or on a GPU. Has guides for moving from Mesa and a skill for coding agents. New | Python 3.10+, BSD 3 | 2026-12-21 | reference |
| [mesa-frames](https://github.com/mesa/mesa-frames) | Mesa-style models on Polars tables. The PyPI version is a 2024 alpha | Python, Apache 2.0 | 2026-11-02 | reference |
| [Agents.jl](https://github.com/JuliaDynamics/Agents.jl) | The standard Julia framework; fast, with reinforcement learning support | Julia, MIT | 2026-12-21 | reference |
| [BPTK-Py](https://github.com/transentis/bptk_py) | System dynamics, agents, and both in one model. Needs Python 3.13 | Python, MIT | 2026-12-04 | reference |
| [Helipad](https://github.com/charwick/helipad) | Small framework with trade and money built in | Python 3.10+, MIT | 2025-12-21 | reference |
| [krABMaga](https://github.com/krABMaga/krABMaga) | Rust framework modeled on MASON | Rust, MIT | 2026-12-04 | reference |
| [FLAME GPU 2](https://github.com/FLAMEGPU/FLAMEGPU2) | Very large models on a GPU | C++ and Python, AGPL 3 | 2026-12-08 | reference |
| [AgentTorch](https://github.com/AgentTorch/AgentTorch) | Large populations with gradients, so parameters can be fitted by descent | Python, AGPL 3 | 2026-11-15 | reference |
| [Repast4Py](https://github.com/Repast/repast4py) | Models spread over many processors with MPI | Python 3.10+, BSD 3 | 2026-12-23 | reference |
| [NetLogo](https://github.com/NetLogo/NetLogo) | The classic teaching environment, with a large model library | Scala, GPL 2 | 2026-12-17 | reference |
| [GAMA](https://github.com/gama-platform/gama) | Spatial models with its own language; can run without a window | Java, GPL 3 | 2026-12-18 | reference |
| [MASON](https://github.com/eclab/mason) | Long-standing Java library | Java, mostly AFL 3 | 2026-07-10 | reference |
| [JAS-mine](https://github.com/jasmineRepo/JAS-mine-core) | Agent-based and household microsimulation tied to a database | Java, EUPL 1.2 | 2026-11-17 | reference |

**Fitting and testing models** (these work with any simulator, including Minsky Web)

| Name | What it is | Language, license | Last commit | Tool? |
|---|---|---|---|---|
| [Black-it](https://github.com/bancaditalia/black-it) | Bank of Italy's calibration kit for agent-based models: search methods plus measures of fit. Its version limits allow Python 3.12 and numpy 1.26 | Python 3.9-3.12, AGPL 3 | 2025-11-17 | candidate |
| [SALib](https://github.com/SALib/SALib) | Which parameters matter: Sobol, Morris and others. Version 1.5.1 is the last that accepts numpy 1.26 | Python, MIT | 2026-12-16 | candidate |
| [sbi](https://github.com/sbi-dev/sbi) | Bayesian parameter estimates from simulations, using neural networks. Needs torch. [sbi4abm](https://github.com/joelnmdyer/sbi4abm) applies it to economic models | Python 3.11+, Apache 2.0 | 2026-12-23 | reference |
| [EMA Workbench](https://github.com/quaquel/EMAworkbench) | Runs many scenarios to find where a policy fails; connects to Vensim and NetLogo | Python 3.12+, BSD 3 | 2026-12-24 | reference |
| [pyABC](https://github.com/ICB-DCM/pyABC) | Bayesian fitting without a likelihood, across many machines | Python 3.11+, BSD 3 | 2026-10-28 | reference |
| [BlackBIRDS](https://github.com/arnauqb/blackbirds) | Fitting for simulators written in PyTorch | Python, MIT | 2024-11-11 | reference |

**Looked at and left out**

| Name | Why |
|---|---|
| [AgentPy](https://github.com/jofmi/agentpy) | No longer developed; its README recommends Mesa |
| [BigSim](https://github.com/New-Consensus/bigsim) | Model definitions only; the README says the engine comes later. No license |
| [Utopia](https://github.com/Unjustcomposer/Utopia) | Large claims about a differentiable US economy from a 2026 project with no stars or outside use to back them |
| [EconAgent](https://github.com/tsinghua-fib-lab/ACL24-EconAgent) | Paper code on top of the archived AI Economist; no license |
| [JAX-LOB](https://github.com/KangOxford/jax-lob) | No license, and untouched since October 2023 |
| [StockSim](https://github.com/harrypapadakis/StockSim) | README says MIT but there is no license file; untouched since July 2025 |

#### Papers: building and checking models

No paper was found in which a language model builds a stock-flow consistent model from a
description.

| Paper | What it would give an agent | Code | Runs | Tool? |
|---|---|---|---|---|
| [MaRCo@BIS](https://www.bis.org/publications/working-paper-1395-marcobis-ai-agentic-econometric-analysis-central-bankers) (Lombardi et al. 2026) | Tested Python for macro econometrics, with 30 published models and agent skills around it. Being tried in `marco/` | [marco-BIS](https://github.com/bis-med-it/marco-BIS), Apache 2.0; held | script | candidate |
| [Vouch](https://arxiv.org/abs/2611.31736) (Abdul-Muumin et al. 2026) | Decides whether one what-if answer from an AI-written simulator can be trusted. A history check let 207 wrong answers through; this let 5. Tests would need writing for macro | [Artifact](https://anonymous.4open.science/r/vouch_artifact-6893), MIT; link expires 2027-04-15 | write | candidate |
| [Agentic orchestration](https://arxiv.org/abs/2607.23313) (Golden et al. 2026) | A design for running many existing models from one crisis description, with a source for every number. 16 of the 22 models that ran were simple stand-ins | [Repo](https://github.com/jgolden36/agenticAIForScenarioAnalysis), MIT | LLM | reference |
| [LLMacro](https://github.com/pdwhoward/LLMacro-Dynare-LSP) (Diercks et al. 2026; paper not held, no public PDF found) | Finds errors in Dynare models and explains them to an agent; full runs need MATLAB | Same link, GPL 3 | job | reference |
| [System dynamics assistants](https://arxiv.org/abs/2604.18566) (Leitch 2026) | Scores language models on turning text into stock-and-flow models, using the open sd-ai engine. Both the engine and its tests are reusable | [sd-ai](https://github.com/UB-IAD/sd-ai), MIT | LLM, job | candidate |
| [G-Sim](https://arxiv.org/abs/2506.09272) (Holt et al. 2025) | A language model proposes a simulator, a separate step fits it, and the misfit guides the next version | [Repo](https://github.com/samholt/generative-simulations), MIT | LLM, job | reference |
| [Read the Paper, Write the Code](https://arxiv.org/abs/2604.21965) (Kohler et al. 2026) | Rebuilds a paper's results from its methods and data, then compares every table cell | [Repo](https://github.com/benjamin-kohler/social_science_replicability), no license | LLM, job | reference |
| [SRHarness](https://arxiv.org/abs/2609.35501) (Yu et al. 2026) | An agent searches for a formula that fits a table. Untested on noisy macro data | [SRHarness](https://github.com/tsinghua-fib-lab/SRHarness), MIT | LLM, job | reference |

#### Papers: fitting and testing models

| Paper | What it would give an agent | Code | Runs | Tool? |
|---|---|---|---|---|
| [Sequence-Space Jacobian](https://www.nber.org/papers/w26123) (Auclert et al. 2021) | Solves and estimates models with many different households (HANK); answers rate-path questions almost at once after setup. Small shocks only | [sequence-jacobian](https://github.com/shade-econ/sequence-jacobian), MIT | script | candidate |
| [Sensitivity to moments](https://www.nber.org/papers/w20673) (Andrews et al. 2017) | Shows which facts in the data drive each estimate, with one matrix formula | None found; a few lines of numpy | write | candidate |
| [Global sensitivity](https://doi.org/10.3982/QE866) (Harenberg et al. 2019) | Ranks which parameters matter, including combinations. Changing one at a time was "very misleading" on a business cycle model | [SALib](https://github.com/SALib/SALib), MIT | script | candidate |
| [PyVBMC](https://arxiv.org/abs/2303.09519) (Huggins et al. 2023) | Bayesian estimates for slow models from few runs, up to about 10 to 15 parameters | [pyvbmc](https://github.com/acerbilab/pyvbmc), BSD 3; version 1.0.3 for numpy 1.26 | script | candidate |
| [DIME](https://gregorboehl.com/live/dime_mcmc_boehl.pdf) (Boehl 2022) | Bayesian sampler that copes with several peaks and needs no tuning run | [dime_sampler](https://github.com/gboehl/dime_sampler), MIT | script | candidate |
| [Statistical analysis of ABMs](https://arxiv.org/abs/2102.05405) (Vandin et al. 2022) | Says how many simulation runs are enough, and whether two runs really differ | [MultiVeStA](https://github.com/andrea-vandin/MultiVeStA), custom license; the rules are simple to write | write | candidate |
| [HANK on speed](https://gregorboehl.com/live/hank_speed_boehl.pdf) (Boehl 2025) | The same models with large shocks and the lower bound on rates | [econpizza](https://github.com/gboehl/econpizza), MIT; needs JAX | job | reference |
| [Sequential ABC](https://arxiv.org/abs/2612.40644) (Mlikota et al. 2026) | Fits a simulator by matching summary statistics, with no likelihood | None found | job | reference |

#### Papers: scenarios and stress tests

| Paper | What it would give an agent | Code | Runs | Tool? |
|---|---|---|---|---|
| [Entropy pooling](https://arxiv.org/abs/1012.2848) (Meucci 2008) | Takes a set of scenarios and a view, such as "10-year up 40 bp", and reweights everything else to match | [entropy-pooling](https://github.com/fortitudo-tech/entropy-pooling), BSD 3; needs only scipy | script | candidate |
| [Structural scenarios](https://doi.org/10.1016/j.jmoneco.2020.06.001) (Antolín-Díaz et al. 2021) | Forecasts given a path and its cause, so "rates at 5% from policy" differs from "from demand" | Third-party R: [APRScenario](https://github.com/giannilmbd/APRScenario), GPL 3 | write | candidate |
| [Large conditional forecasts](https://arxiv.org/abs/2407.02262) (Chan et al. 2024) | Forecasts that follow exact paths for some variables and stay inside ranges for others | None found | write | candidate |
| [Scenario Synthesis](https://arxiv.org/abs/2505.05193) (Adrian et al. 2025) | Puts weights on written scenarios and shows how much risk none of them covers | Third-party Julia: [ScenarioSynthesis.jl](https://github.com/andrerecio/ScenarioSynthesis.jl), MIT | write | candidate |
| [Reverse stress testing](https://arxiv.org/abs/1906.11186) (Traccucci et al. 2019) | Finds the most plausible scenario that causes a given loss | None found | write | candidate |
| [In and out of lockdown](https://arxiv.org/abs/2102.09608) (Pichler et al. 2021) | Spreads a shock through industries day by day. Its May 2020 call for UK GDP was -21.5%, against -22.1% in the official estimate. No prices | None found; numpy is enough | write | candidate |
| [Policy counterfactuals](https://www.nber.org/papers/w32988) (Caravello et al. 2024) | What would have happened under a different rate path or policy rule | [Repo](https://github.com/tcaravello/mp_modelcnfctls), MATLAB, no license | write | reference |
| [MuSE](https://www.ecb.europa.eu/pub/pdf/scpwps/ecb.wp3270~4eb87cfa17.en.pdf) (Bräutigam et al. 2026) | The ECB's way of generating thousands of stress scenarios, from daily market shocks through to euro area economies | None found | write | reference |

#### Papers: forecasting and nowcasting

| Paper | What it would give an agent | Code | Runs | Tool? |
|---|---|---|---|---|
| [Volatility in large BVARs](https://arxiv.org/abs/2208.13255) (Chan 2022) | Large Bayesian VARs whose uncertainty changes over time; better density forecasts than the constant kind | [bvar-toolkit](https://github.com/joshuaccchan/bvar-toolkit-python), MIT | script | candidate |
| [State space with missing data](https://arxiv.org/abs/2302.03172) (Chan et al. 2023) | Monthly GDP and current-quarter estimates from mixed monthly and quarterly data | Same package | script | candidate |
| [Staggered-Combination MIDAS](https://www.bankofengland.co.uk/macro-technical-paper/2025/nowcasting-gdp-at-the-bank-of-england-a-staggered-combination-midas-approach) (Moreira 2025) | The method Bank of England staff use to nowcast UK GDP, reweighting surveys and hard data as releases arrive | [nowcast-midas](https://github.com/bank-of-england/nowcast-midas), MIT, labeled experimental | script | candidate |
| [pyconformal](https://arxiv.org/abs/2611.36063) (Manokhin 2026) | Turns any forecaster's past errors into error bands. Needs only numpy | [pyconformal](https://github.com/valeman/pyconformal), MIT | script | candidate |
| [Chronos-2](https://arxiv.org/abs/2610.41956) (Ansari et al. 2026) | Forecasts a new series without fitting. In outside tests it was about level with simple methods on macro data and no better than "no change" on index futures | [chronos-forecasting](https://github.com/amazon-science/chronos-forecasting), Apache 2.0; package 2.3.0 for numpy 1.26; needs torch | script | candidate |
| [MACROCAST](https://arxiv.org/abs/2606.28670) (Carriero et al. 2026) | A small macro forecaster with a version for each year, so backtests are clean. Median gain over a simple benchmark is 3% at one month and under 1% at twelve | [Weights](https://huggingface.co/shubhranshu/MacroCast), Apache 2.0 | GPU | candidate |
| [Lookahead bias](https://arxiv.org/abs/2512.23847) (Gao et al. 2025) | Tests whether a language model is remembering outcomes, not forecasting them. Says little about GDP or CPI, where samples are small | None found | LLM | candidate |
| [Multimodal forecasting](https://arxiv.org/abs/2607.06973) (Liu et al. 2026) | Averaging a numeric forecast with a language model's reading of the news beat either alone | None found | LLM | reference |
