# Survey of Finance Verification

**User:** Anonymous  
**Created:** 12/27/2026 21:56:11  
**Updated:** 12/27/2026 22:02:21  
**Exported:** 12/27/2026 22:13:03  
**Link:** [https://chatgpt.com/c/6b31ebea-6a94-83e8-b3e7-ebe93fe84919](https://chatgpt.com/c/6b31ebea-6a94-83e8-b3e7-ebe93fe84919)  

## Prompt:
12/27/2026, 9:56:33 PM

do a survey of applications of formal verification concepts to finance - finlean i think was one, but prob a few other papers and tweets nad articles of people claiming to do verification in financila domains

## Response:
12/27/2026, 9:56:34 PM · gpt-6-2-thinking-wm

I’ll look across formal-methods research, finance-specific Lean projects, smart-contract verification, and practitioner claims, distinguishing actual machine-checked proofs from looser uses of “verification.”

> **Worked**
>
> 
>
> **Searched the web**
>
> 
>
> **Searched the web**
>
> 
>
> Worked for 2m 39s

# Survey: Formal verification in finance

There is a surprisingly substantial body of work here, and **the intersection of AI agents, theorem proving and financial reasoning has become particularly active in 2026.** FinLean is one of the newest examples, but it builds on more than a decade of work applying formal methods to financial contracts, trading infrastructure and economic theory.

I would divide the landscape into seven areas\:

| Area | What is being verified | Representative projects |
|--------|--------|--------|
| Financial theory | Mathematical theorems, equilibria and model implications | FinLean, MathFin |
| Quantitative finance | Pricing formulas, numerical implementations, risk models | Logos Research, MathFin |
| AI financial reasoning | Numbers, source evidence, calculations and financial claims | VeriFin, FinVerify, AuditFlow |
| Agent harnesses | Permitted actions, risk limits, policies and execution | Formal-Quant, Lean-Agent Protocol |
| Market infrastructure | Matching engines, exchange rules, trading protocols | Imandra, Coq-verified auctions |
| Financial contracts | Cash flows, obligations and settlement semantics | Findel, Marlowe |
| Financial data | Accounting identities, semantic constraints, data consistency | XBRL verification, typed financial ontologies |

An important distinction throughout this survey is that **proving a financial theorem, proving that software implements that theorem, and verifying a factual assertion about the economy are three fundamentally different problems.** Several projects address only one of these, even if their marketing suggests something broader.

# 1\. Formal verification of financial and economic theory

## 1.1 FinLean - Autonomous discovery and verification of financial theories

(December 2026) (Lean 4) (AI research agents)

[arxiv.org](https://arxiv.org/abs/2612.36966?utm_source=chatgpt.com)

Published December 22 by Wentao Zhang, Yilei Zhao, Guangyan Gan, Shuo Sun and Lin William Cong.

FinLean has three major components\:

- **FinLean-Bench\:** A catalogue of 371 financial economics sources across 49 subject areas, with 44 executable formal tasks.
- **FinLean Language\:** A domain-specific language representing financial instruments, information sets, payment dates and market constraints.
- **FinLean-Agent\:** An agent that proposes conjectures, searches for counterexamples, selects informative experiments and verifies conclusions through Lean.

One particularly interesting application concerns discovering the minimum information required about individual investor positions to determine the price impact of a short-selling restriction.

The research levels range from formalizing definitions to finding necessary conditions and extending models.

**Important limitation\:** Not all 371 sources have been formalized. Only 19 contribute executable tasks, and the empirical finance papers have no executable tasks yet. This remains a relatively early research framework. \[[\[2612.36966\] FinLean: Towards Autonomous Discovery and Formal Verification of Financial Theories](https://arxiv.org/abs/2612.36966?utm_source=chatgpt.com); [FinLean: Towards Autonomous Discoveryand Formal Verification of Financial Theories](https://arxiv.org/html/2612.36966v1?utm_source=chatgpt.com)\]

## 1.2 MathFin - A formally verified library of mathematical finance

2026 (Lean 4) (Open source)

- [arxiv.org](https://arxiv.org/abs/2606.01356?utm_source=chatgpt.com)
- [github.com](https://github.com/formal-applied-math/mathfinlib?utm_source=chatgpt.com)

Probably the most relevant foundational library for quantitative finance.

Built on Lean's Mathlib and BrownianMotion libraries, its development covers\:

| Domain | Examples |
|--------|--------|
| Stochastic calculus | Itô calculus, Girsanov's theorem, stochastic differential equations |
| Derivatives | Black-Scholes, binomial pricing, American options, replication |
| Fixed income | Vasicek, Hull-White, caps, swaptions, CMS |
| Credit | CDS, CVA, credit portfolio models |
| Risk | VaR, expected shortfall, coherent risk measures |
| Portfolio theory | Optimization and diversification |
| Volatility | SVI, convexity and arbitrage restrictions |
| Microstructure | Market models and DeFi |

The repository distinguishes complete proofs from reduced formulations and restatements of existing results. It also audits the axioms relied upon by its theorems.

This is potentially the beginning of a **Mathlib for quantitative finance** rather than merely a finance-oriented AI agent. \[[A Formally Verified Library of Mathematical Finance in Lean 4](https://arxiv.org/abs/2606.01356?utm_source=chatgpt.com); [GitHub - formal-applied-math/mathfinlib: The Lean Financial Mathematics Library](https://github.com/formal-applied-math/mathfinlib?utm_source=chatgpt.com); [formal-mathfin/.zenodo.json at main · formal-applied-math/formal-mathfin](https://github.com/formal-applied-math/formal-mathfin/blob/main/.zenodo.json?utm_source=chatgpt.com)\]

## 1.3 The Fundamental Theorem of Asset Pricing, Formalized in Lean 4

2026 (Mathematical proof)

[arxiv.org](https://arxiv.org/abs/2606.28990?utm_source=chatgpt.com)

A companion development in mathematical finance that formalizes the relationship\:

$$
\text{No arbitrage}
\iff
\text{Existence of an equivalent martingale measure}
$$

The proof covers finite-state markets and several one-period settings, including markets with multiple assets on arbitrary probability spaces.

The authors explicitly identify where the formalization stops: it does not establish the full general multiperiod or continuous-time equivalence. \[[The Fundamental Theorem of Asset Pricing, Formalized in Lean 4](https://arxiv.org/abs/2606.28990?utm_source=chatgpt.com)\]

## 1.4 FormalEcon - Multi-agent verification of economic theory

(December 2026) (Yale / Duke / MIT / Harvard)

- [arxiv.org](https://arxiv.org/abs/2612.23709?utm_source=chatgpt.com)
- [formal-economics.github.io](https://formal-economics.github.io/?utm_source=chatgpt.com)
- [cadmy.yale.edu](https://cadmy.yale.edu/posts/2026-12-15-announcing-formal-economics-a-machine-checked-reference-library-for-economic?utm_source=chatgpt.com)

This is arguably as interesting as FinLean, particularly from a macroeconomic perspective.

FormalEcon separates\:

- Interpretation of the original economic model.
- Translation of assumptions and definitions.
- Formal theorem construction.
- Proof search.
- Counterexample generation.
- Verification of fidelity to the original paper.

Its December launch reports a library containing 3,883 theorems and 1,296 definitions.

## FormalEcon verification results

110 results across a graduate textbook and four research papers

# 86

Proved as printed

# 22

Modified statement proved

# 2

Unproved

Source: FormalEcon research team, December 2026. \[[Center for Algorithms, Data, and Market Design at Yale (CADMY)](https://cowles.yale.edu/center-algorithms-data-and-market-design-yale-cadmy?utm_source=chatgpt.com)\]

The distinction between proving an original result and proving a modified result is especially important in economic research. \[[FormalEcon: A Multi-Agent System for Formal Verification and Problem Solving in Economic Theory](https://arxiv.org/abs/2612.23709?utm_source=chatgpt.com); [Announcing Formal Economics, a Machine-Checked Reference Library for Economic Theory \| Center for Algorithms, Data, and Market Design at Yale](https://cadmy.yale.edu/posts/2026-12-15-announcing-formal-economics-a-machine-checked-reference-library-for-economic?utm_source=chatgpt.com)\]

## 1.5 Axiom Math - Aumann's theorem and assumption accounting

(June 2026) (AI-assisted theorem proving)

- [papers.ssrn.com](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=6837298&utm_source=chatgpt.com)
- [github.com](https://github.com/AxiomMath/AgreeToDisagree/?utm_source=chatgpt.com)
- [t.co](https://t.co/4r4R1iWQJ9?utm_source=chatgpt.com)
- [fortune.com](https://fortune.com/2026/06/01/axiom-math-econlib-antitrust-economic-theory-verified/?utm_source=chatgpt.com)

Scott Duke Kominers and Axiom Math formalized Aumann's theorem that agents with common priors cannot agree to disagree when their posteriors are common knowledge.

Their work exposes technical assumptions concerning information partitions, measurability and aggregation that need to be made explicit in the proof.

The broader implications concern\:

- No-trade theorems.
- Information asymmetry.
- Prediction markets.
- Bayesian updating.
- Rational expectations.
- Market efficiency.

They are also pursuing a broader EconLib project for economic theory. \[[We Can't Agree to Disagree, Formally: Aumann's Theorem and Assumption Accounting in Lean](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=6837298&utm_source=chatgpt.com); [Thread by @skominers on Thread Reader App](https://t.co/4r4R1iWQJ9?utm_source=chatgpt.com); [Aumann's Theorem in Lean and EconLib \| Axiom Math posted on the topic](https://www.linkedin.com/posts/activity-7468019861307224066-Uoe8?utm_source=chatgpt.com)\]

## 1.6 Other economic theory formalization projects

| Project | Contribution |
|--------|--------|
| [arxiv.org](https://arxiv.org/abs/2606.13306?utm_source=chatgpt.com) | Human-AI-Lean workflow for formalizing economics and computation research papers. |
| [lean4.party](https://lean4.party/econlib.pdf?utm_source=chatgpt.com) | Reusable library of economic and political theory, shared definitions and proofs. |
| [naproche.github.io](https://naproche.github.io/publications.html?utm_source=chatgpt.com) | A 2025 paper by Peter Koepke and Patrick Schäfer formalizing the Solow growth model. |
| [leanbot.org](https://leanbot.org/?utm_source=chatgpt.com) | Formal verification tooling and education aimed at economists. |

The Solow paper is particularly interesting as a direct precedent for formal verification of **dynamic macroeconomic models**\. \[[EconCSLib: AI-Assisted Lean Formalization for Economics &amp; Computation research](https://arxiv.org/abs/2606.13306?utm_source=chatgpt.com); [Econlib: A Formal Library for Economic and Political Theory](https://lean4.party/econlib.pdf?utm_source=chatgpt.com#page=1); [Naproche](https://naproche.github.io/publications.html?utm_source=chatgpt.com); [LeanBot](https://leanbot.org/?utm_source=chatgpt.com)\]

---

# 2\. Verification of quantitative finance software

## 2.1 Logos Research - Verification of interest-rate pricing models

2026 (AI agents + Lean) (Rates)

[logosresearch.ai](https://www.logosresearch.ai/blog/verification-workflow/?utm_source=chatgpt.com)

This is one of the strongest practical demonstrations I found.

Logos applied its verification system to an approximately 2,800-line Python interest-rate modeling library.

The company reports formalizing 108 mathematical specification items covering seven models, including\:

- Vasicek.
- Cox-Ingersoll-Ross.
- Hull-White.
- Ho-Lee.
- G2++.
- HJM.
- LIBOR market model.

Its workflow is particularly instructive.

**Existing quant codebase**

Source code, docstrings, textbooks, unit tests

**Extraction agent**

Constructs mathematical specifications and records evidence

**Independent reviewer**

Challenges specifications without seeing implementation details

**Human-approved mathematical specification**

**Lean formalization and proof agents**

**Verified property**

**Counterexample**

To demonstrate the system, Logos deliberately reintroduced a historical QuantLib bug into the shifted CIR option-pricing implementation. The unit tests continued to pass, but the verification process produced a counterexample in which a call option returned a negative price despite being guaranteed to expire worthless.

This is a company-reported demonstration, not an independent certification of all the original Python library's behavior. Nevertheless, the methodology is highly relevant to real-world rates analytics and model validation. \[[Verifying a codebase for the pricing of interest rate options](https://www.logosresearch.ai/blog/verification-workflow/?utm_source=chatgpt.com); [Verifying a codebase for the pricing of interest rate options](https://www.logosresearch.ai/blog/verification-workflow/?utm_source=chatgpt.com)\]

## 2.2 Vincent Codes Finance - Formally proving the Kyle equilibrium

[vincent.codes.finance](https://vincent.codes.finance/posts/lean-finance/?utm_source=chatgpt.com)

A particularly accessible practitioner article demonstrating how Claude Code and Lean can formalize Kyle's 1985 market microstructure model.

It verifies the insider's optimal trading strategy, the market maker's conditional-expectation pricing rule and the resulting equilibrium coefficients\:

$$
\beta=\frac{\sigma_u}{\sqrt{\Sigma_0}}
$$

$$
\lambda=\frac{\sqrt{\Sigma_0}}{2\sigma_u}
$$

The author reports a compiling proof without unfinished proof placeholders and using only standard Lean axioms.

This is a good worked example of what verifying a finance research paper actually looks like. \[[Can a Computer Check Your Proof? Lean for Financial Economists](https://vincent.codes.finance/posts/lean-finance/?utm_source=chatgpt.com)\]

## 2.3 CvxLean - Verified optimization

- [arxiv.org](https://arxiv.org/abs/2301.09347?utm_source=chatgpt.com)
- [github.com](https://github.com/verified-optimization/CvxLean?utm_source=chatgpt.com)

CvxLean formalizes transformations of optimization problems, including disciplined convex programming.

Potential financial applications include portfolio construction, hedging optimization, constrained asset allocation and covariance estimation.

The important nuance is that validating the transformation of an optimization problem is not necessarily equivalent to validating the floating-point answer returned by an external solver. The original work identifies that boundary explicitly. \[[Verified reductions for optimization](https://arxiv.org/abs/2301.09347?utm_source=chatgpt.com); [14  Anonymous authors](https://abentkamp.github.io/pubs/verified_optimization.pdf?utm_source=chatgpt.com#page=14)\]

---

# 3\. Verification of AI-generated financial reasoning

This is probably the area with the most immediate applicability to a financial research agent that uses data tools, retrieves news, builds analyses and explains market movements.

## 3.1 VeriFin - Neurosymbolic verification of LLM financial claims

(August 2026) (Z3 SMT solver)

[arxiv.org](https://arxiv.org/abs/2608.10213?utm_source=chatgpt.com)

Rather than asking another LLM whether a financial answer looks correct, VeriFin\:

1. Retrieves underlying financial filing evidence.
2. Grounds inputs in structured XBRL facts.
3. Establishes the necessary financial formula independently.
4. Uses Z3 to check whether the answer follows from those facts.

The paper reports that its verifier accepted no incorrect answers in the evaluated fixed candidate pools of 600 XBRLFiling and 67 FinanceBench claims.

This is much stronger than conventional LLM-as-a-judge verification for numerical claims, though it still depends on correctly identifying the relevant inputs and calculation. \[[VeriFin: A Neurosymbolic Framework for Verifying LLM-Generated Financial Claims](https://arxiv.org/abs/2608.10213?utm_source=chatgpt.com)\]

## 3.2 FinVerify - Verification framework for financial agents

(November 2026)

[arxiv.org](https://arxiv.org/abs/2611.20423?utm_source=chatgpt.com)

FinVerify examines 190 incorrect financial agent trajectories and develops five classes of verification.

| Verification domain | Example failure |
|--------|--------|
| Temporal integrity | Using data from the wrong period or vintage |
| Source fidelity | Retrieving the wrong financial line item |
| Comparability | Comparing nominal and real values |
| Accounting integrity | Violating financial statement relationships |
| Financial-model fidelity | Using the wrong valuation methodology |

It reports accepted-claim precision of 99.8% on XBRLFiling and 87.9% on FinanceBench-67.

Unlike Lean, this is principally an evidence-grounded verification framework rather than universal theorem proving. It also demonstrates the trade-off between accepting correct answers and rejecting or abstaining on uncertain ones. \[[FinVerify: A Verification Framework for Financial Agents](https://arxiv.org/abs/2611.20423?utm_source=chatgpt.com)\]

## 3.3 AuditFlow - Symbolic environments for financial reporting

2026 (Multi-agent architecture) (Knowledge graphs)

[arxiv.org](https://arxiv.org/abs/2606.03031?utm_source=chatgpt.com)

AuditFlow constructs a financial verification environment from two connecting graphs\:

- A relatively static US-GAAP taxonomy.
- A dynamic graph of company-specific XBRL filing information.

Agents have typed tools for navigating the graph, retrieving facts, checking accounting relationships and evaluating numerical constraints. Deterministic tools perform the actual consistency checks.

This is an excellent precedent for combining **financial ontologies, agent harnesses and deterministic verification tools**\. \[[\[2606.03031\] AUDITFLOW: Executable Symbolic Environments for Structured Financial Reporting Verification](https://arxiv.org/abs/2606.03031?utm_source=chatgpt.com)\]

## 3.4 Related benchmarks

These are useful for building verification-centric finance evaluations, although they are not all formal verification systems themselves.

| Paper | Relevance |
|--------|--------|
| [arxiv.org](https://arxiv.org/abs/2608.11047?utm_source=chatgpt.com) | Generates financial QA tasks using executable computation trees. |
| [arxiv.org](https://arxiv.org/abs/2611.01236?utm_source=chatgpt.com) | Financial risk reasoning with formal constraints and reference outcomes. |
| [arxiv.org](https://arxiv.org/abs/2605.14355?utm_source=chatgpt.com) | MCP-based agent evaluation across trading, hedging, market insights and auditing. |
| [arxiv.org](https://arxiv.org/abs/2611.04813?utm_source=chatgpt.com) | Financial agent evaluation with claim auditing and evidence grounding. |

\[[V-FiLLM: Verified Financial LLM Reasoning Benchmark](https://arxiv.org/abs/2608.11047?utm_source=chatgpt.com); [RiskReason: A Benchmark for Verifiable Financial Risk Reasoning](https://arxiv.org/abs/2611.01236?utm_source=chatgpt.com); [Herculean: An Agentic Benchmark for Financial Intelligence](https://arxiv.org/abs/2605.14355?utm_source=chatgpt.com); [AgenticFinBench: Benchmarking Financial Agents on Diverse Tasks from Real-World Requests](https://arxiv.org/abs/2611.04813?utm_source=chatgpt.com)\]

---

# 4\. Formal verification of financial AI agent harnesses

## 4.1 Formal Verification for Harness Engineering in Quantitative Finance

2026 (Lean + Rust) (Agent harness engineering)

- [github.com](https://github.com/roigecode/formal-quant?utm_source=chatgpt.com)
- [linkedin.com](https://www.linkedin.com/posts/activity-7484938171550482432-sXsB?utm_source=chatgpt.com)

By Alejandro Roigé Vázquez, Nicolas Andreoulis and Miquel Noguer.

**Of everything I found, this is arguably the most directly relevant to your agent harness research.**

Its architecture treats the AI as an untrusted proposer and places formal verification between the proposal and execution.

**Untrusted AI agent**

Proposes financial strategies or policies

**Formal verification gate**

Type constraints · semantic contracts · bounded scenarios

**Authorized artifact**

Exact verified code, version and execution permissions

Trusted financial state

Account and market snapshots

**Risk gateway**

Validate and reserve risk

**Controlled execution**

State transitions maintain specified invariants

The formal developments address\:

- Pre-trade risk constraints.
- Position and cash commitment limits.
- Markowitz optimization.
- Ledger conservation.
- Exact binding between verified artifacts and execution authority.
- Replay protection.
- Order lifecycle invariants.

The repository is commendably explicit about scope. Its Lean proofs concern a bounded reference model; the separately implemented Rust service has not been formally proven to refine that model. This is not yet a verified production trading system. \[[GitHub - roigecode/formal-quant: Formal Verification for Harness Engineering in Quantitative Finance](https://github.com/roigecode/formal-quant?utm_source=chatgpt.com)\]

## 4.2 Type-Checked Compliance - The Lean-Agent Protocol

[arxiv.org](https://arxiv.org/abs/2604.01483?utm_source=chatgpt.com)

This paper proposes using Harmonic's Aristotle system to translate institutional financial policies into Lean and provide deterministic guardrails for financial agents.

Conceptually\:

- Institutional policy is interpreted as mathematical constraints.
- AI agents propose actions.
- Formal checks determine whether those actions satisfy the constraints.
- The execution layer rejects unauthorized actions.

The key distinction is between proving compliance with the *encoded policy* and establishing that the encoded policy faithfully represents all applicable regulations. I would regard this as an interesting prototype rather than evidence of comprehensive regulatory compliance. \[[\[2604.01483\] Type-Checked Compliance: Deterministic Guardrails for Agentic Financial Systems Using Lean 4 Theorem Proving](https://arxiv.org/abs/2604.01483?utm_source=chatgpt.com)\]

## 4.3 Federated Formal Verification

[arxiv.org](https://arxiv.org/abs/2606.02019?utm_source=chatgpt.com)

Pierre Falda proposes a multi-backend verification architecture combining\:

- TLA+ for distributed system behavior.
- Coq and Lean for mathematical properties.
- Apalache for symbolic model checking.
- AI agents for orchestrating proof attempts.

The paper reports applications to the Mercury HFT platform involving Raft consensus and financial arithmetic, including balance accounting, AMM invariants, margin and settlement.

The interesting architectural principle is that **the AI orchestrates the verification process without becoming the verification authority**\. The formal backends remain responsible for deciding correctness. \[[Federated Formal Verification: Cross-Backend Citation, Cross-Axis Convergence, and AI-Orchestrated Proof Dispatch for Production Systems](https://arxiv.org/abs/2606.02019?utm_source=chatgpt.com)\]

---

# 5\. Established applications in traditional finance

Formal verification in finance predates the recent emergence of LLM theorem provers.

| Project or paper | Year | Application |
|--------|--------|--------|
| [microsoft.com](https://www.microsoft.com/en-us/research/publication/composing-contracts-an-adventure-in-financial-engineering/?utm_source=chatgpt.com) | 2000 | Algebraic DSL and formal semantics for financial contract valuation. |
| [bahr.io](https://bahr.io/pubs/talks/bahr15icfp.html?utm_source=chatgpt.com) | 2015 | Coq-based certification of contract transformations and analysis. |
| [ssrn.com](https://ssrn.com/abstract=2580331?utm_source=chatgpt.com) | 2015 | Verified auction designs and executable code generation using Isabelle. |
| [doi.org](https://doi.org/10.1007/978-3-319-63046-5_3?utm_source=chatgpt.com) | 2017 | Automated reasoning for exchanges, dark pools and trading connectivity. |
| [arxiv.org](https://arxiv.org/abs/2007.10805?utm_source=chatgpt.com) | 2020 | Coq verification of financial order-matching properties. |

\[[Composing contracts: an adventure in financial engineering](https://www.microsoft.com/en-us/research/publication/composing-contracts-an-adventure-in-financial-engineering/?lang=zh-cn&utm_source=chatgpt.com); [Patrick Bahr - Certified Symbolic Management of Financial Multi-party Contracts](https://bahr.io/pubs/talks/bahr15icfp.html?utm_source=chatgpt.com); [Sound auction specification and implementation](https://research.birmingham.ac.uk/en/publications/sound-auction-specification-and-implementation/?utm_source=chatgpt.com); [Formal Verification of Financial Algorithms](https://www.researchgate.net/publication/318329122_Formal_Verification_of_Financial_Algorithms?utm_source=chatgpt.com); [Formally Verified Trades in Financial Markets](https://ideas.repec.org/p/arx/papers/2007.10805.html?utm_source=chatgpt.com)\]

## Imandra - Commercial formal verification for capital markets

[imandra.ai](https://www.imandra.ai/financial-services?utm_source=chatgpt.com)

Imandra, originally Aesthetic Integration, is an established company investigating automated reasoning in financial infrastructure.

Some of its documented applications\:

- [docs.imandra.ai](https://docs.imandra.ai/fix-engine/?utm_source=chatgpt.com)
- [imandra.ai](https://www.imandra.ai/articles/case-study-2015-sec-fine-against-ubs-ats?utm_source=chatgpt.com)
- Verification of exchange matching logic.
- Detection of inconsistent market rules.
- Automated generation of edge cases for trading systems.

The UBS example is an external case study applying Imandra to publicly available exchange specifications, rather than proof that UBS deployed Imandra internally. \[[Introduction](https://docs.imandra.ai/fix-engine/?utm_source=chatgpt.com); [Blog, news and white papers](https://www.imandra.ai/articles/case-study-2015-sec-fine-against-ubs-ats?utm_source=chatgpt.com); [Financial Services](https://www.imandra.ai/financial-services?utm_source=chatgpt.com)\]

## Financial ontologies and executable specifications

There are also two important industry initiatives adjacent to formal verification.

- **[github.com](https://github.com/finos/legend-pure?utm_source=chatgpt.com)\:** Strongly typed financial domain models, mappings, transformations and queries.
- **[isda.org](https://www.isda.org/isda-solutions-infohub/isda-digital-regulatory-reporting/?utm_source=chatgpt.com)\:** Machine-executable interpretations of regulatory reporting requirements built on the Common Domain Model.

These are not general theorem-proving platforms, but they supply something formal verification desperately needs: precise, machine-readable representations of financial concepts and rules. \[[legend-pure/docs/architecture/overview.md at master · finos/legend-pure](https://github.com/finos/legend-pure/blob/master/docs/architecture/overview.md?utm_source=chatgpt.com); [ISDA Digital Regulatory Reporting](https://www.isda.org/isda-solutions-infohub/isda-digital-regulatory-reporting/?utm_source=chatgpt.com)\]

---

# 6\. Financial contracts and decentralized finance

DeFi is probably the most mature publicly documented area for commercial financial software verification.

| Project | Technology | Application |
|--------|--------|--------|
| [kar.kent.ac.uk](https://kar.kent.ac.uk/82483/?utm_source=chatgpt.com) | Isabelle/HOL, SMT | Contract semantics and conservation of money |
| [arxiv.org](https://arxiv.org/abs/1909.05464?utm_source=chatgpt.com) | Coq | Forward, swap and option contract properties |
| [github.com](https://github.com/tripp-smith/leancontracts?utm_source=chatgpt.com) | Lean 4 | Composable financial contracts, taxes, subsidies and policy instruments |
| [github.com](https://github.com/monoid-gmbh/actus-spec-lean?utm_source=chatgpt.com) | Lean 4 | Formal representations of standardized financial contract lifecycle events |
| [certora.com](https://www.certora.com/reports/aave-v301?utm_source=chatgpt.com) | Automated provers | Lending protocol and financial invariant verification |
| [github.com](https://github.com/runtimeverification/verified-smart-contracts?utm_source=chatgpt.com) | K Framework | Smart contract correctness relative to formal specifications |

\[[Marlowe: Implementing and Analysing Financial Contracts on Blockchain](https://kar.kent.ac.uk/82483/?utm_source=chatgpt.com); [Certifying Findel derivatives for blockchain](https://www.sciencedirect.com/science/article/pii/S2352220821000286?utm_source=chatgpt.com); [GitHub - tripp-smith/leancontracts: Combinator-based DSL for verifiable policy instruments and financial contracts in Lean 4](https://github.com/tripp-smith/leancontracts?utm_source=chatgpt.com); [GitHub - monoid-gmbh/actus-spec-lean: Formal Specification of ACTUS](https://github.com/monoid-gmbh/actus-spec-lean?utm_source=chatgpt.com); [Certora's Audit &amp; Formal Verification Report](https://www.certora.com/reports/aave-v301?utm_source=chatgpt.com); [GitHub - runtimeverification/verified-smart-contracts: Smart contracts which are formally verified](https://github.com/runtimeverification/verified-smart-contracts?utm_source=chatgpt.com)\]

One useful insight from these projects is that financial transactions and contracts can be represented as **state machines with invariants**, independent of whether one uses blockchain technology.

---

# 7\. Companies, practitioners and social media discussions worth following

Beyond the papers, I found a number of people and organizations actively discussing or developing this intersection.

| Person / organization | Focus | Source |
|--------|--------|--------|
| Logos Research | Verification of quantitative finance codebases | [logosresearch.ai](https://www.logosresearch.ai/blog/verification-workflow/?utm_source=chatgpt.com) |
| Cajal Technologies (YC W26) | AI mathematicians in applied science and finance | [ycombinator.com](https://www.ycombinator.com/companies/cajal-technologies?utm_source=chatgpt.com) |
| Scott Duke Kominers | Formal economic theory and assumption accounting | [t.co](https://t.co/4r4R1iWQJ9?utm_source=chatgpt.com) |
| Axiom Math | AI-assisted formalization of economic results | [linkedin.com](https://www.linkedin.com/posts/activity-7468019861307224066-Uoe8?utm_source=chatgpt.com) |
| Nick Firoozye | Formally verified order-matching engines in Rocq/OCaml | [linkedin.com](https://www.linkedin.com/posts/firoozye_high-speed-formally-verified-order-matching-activity-7495802073578627072-c0Hg?utm_source=chatgpt.com) |
| Miquel Noguer | Formal verification of quant agent harnesses | [linkedin.com](https://www.linkedin.com/posts/activity-7484938171550482432-sXsB?utm_source=chatgpt.com) |
| Pierre Falda | Formal methods applied to HFT architecture | [linkedin.com](https://www.linkedin.com/posts/faldapierre_hft-distributedsystems-formalmethods-activity-7482402406597668865-fXua?utm_source=chatgpt.com) |
| Vincent Codes Finance | AI-assisted formalization of finance research | [vincent.codes.finance](https://vincent.codes.finance/posts/lean-finance/?utm_source=chatgpt.com) |
| ProofTree | Governance and verifiability of financial agents | [linkedin.com](https://www.linkedin.com/posts/prooftree_we-recently-brought-together-people-from-activity-7507543153139417088-vLoA?utm_source=chatgpt.com) |

I would distinguish the technical demonstrations from the aspirational claims. Logos, Formal-Quant and the economic formalization projects provide relatively detailed technical material. Cajal explicitly targets finance, for example, but its public company description alone does not establish a verified financial deployment. \[[Cajal: Scaling formal verification to accelerate scientific discovery](https://www.ycombinator.com/companies/cajal-technologies?utm_source=chatgpt.com); [Formally Verified Order Matching Engines Revolutionize Finance \| Nick Firoozye posted on the topic](https://www.linkedin.com/posts/firoozye_high-speed-formally-verified-order-matching-activity-7496724056445095936-7RZH?utm_source=chatgpt.com); [DARPA and AI in Financial Systems Roundtable \| ProofTree posted on the topic](https://www.linkedin.com/posts/prooftree_we-recently-brought-together-people-from-activity-7507543153139417088-vLoA?utm_source=chatgpt.com)\]

Directly accessible X posts were comparatively sparse in my search, so I've included LinkedIn discussions and technical articles rather than inventing tweet references. The Kominers thread was indexed, but I could not independently open its original X page.

---

# 8\. How these concepts could be applied to your macro and rates agent

I think the greatest opportunity is not to put every financial problem into Lean. Instead, build a **heterogeneous verification layer** where different kinds of financial assertions are dispatched to different types of verifiers.

| Financial problem | Appropriate verification technology |
|--------|--------|
| Mathematical derivations | Lean / Mathlib / MathFin |
| Numerical claims | Exact arithmetic, Z3 |
| Portfolio optimization | Convex optimization certificates |
| Data units and dimensions | Type systems, dimensional analysis |
| Time-series vintage integrity | Temporal constraints |
| Financial accounting consistency | Algebraic invariants |
| Data ontology consistency | SHACL, logical constraints |
| Agent tool permissions | Policy engines, typed capabilities |
| Distributed financial workflows | TLA+, model checking |
| Empirical market hypotheses | Statistical testing and robustness analysis |
| News-based factual claims | Source provenance and evidence checking |

## A verification-centric financial agent architecture

## Financial research agent

Retrieval, hypothesis generation, analysis and synthesis

**Structured claim decomposition**

Facts · calculations · definitions · assumptions · hypotheses

**Source verifier**

Filing, news and data provenance

**Temporal verifier**

Release dates and vintages

**Semantic verifier**

Units, concepts and ontology

**Quantitative verifier**

Formulas and numerical results

**Theorem prover**

Model implications and identities

**Empirical verifier**

Statistical evidence and uncertainty

**Verification ledger**

Claim, evidence, assumptions, method, verdict and limitations

Verified

Refuted

Unresolved

### Potential concrete applications

**Macro data and Haver analytics**

- Prove that comparisons use compatible series definitions, frequencies, units and transformation conventions.
- Prevent look-ahead bias by enforcing vintage and release-date constraints.
- Verify GDP decompositions and growth contribution calculations.
- Check that derived indicators actually follow from the underlying observations.

**US rates**

- Verify cash flow and duration calculations.
- Validate curve construction and interpolation properties.
- Check DV01-neutral portfolio constructions.
- Validate arbitrage restrictions in volatility surfaces.
- Verify trade lifecycle and scenario P&amp;L calculations.

**Stock-flow consistent macroeconomic models**

This is an especially promising and comparatively unexplored area.

An SFC model already has a natural set of formal verification requirements\:

$$
\sum_s \Delta FA_s-\sum_s \Delta FL_s=0
$$

For a closed accounting perimeter with consistent valuation conventions, every financial asset must have a corresponding liability.

A theorem-proving layer could verify\:

- Balance-sheet consistency.
- Transaction-flow matrix consistency.
- Conservation across sectoral transactions.
- Correct stock accumulation.
- Model dimensional consistency.
- Steady-state conditions.
- Conditional stability results.
- Whether an ABM preserves aggregate accounting identities across agent transitions.

An LLM could then autonomously modify a Godley-Lavoie or Minsky model while being prevented from introducing accounting-inconsistent changes. Its behavioral assumptions would remain separate objects of empirical investigation.

---

# 9\. My recommended reading order

If I were researching this specifically to design next-generation financial AI systems, I would start with these ten, in order of relevance rather than publication quality.

| Priority | Reading | Primary takeaway |
|--------|--------|--------|
| 1 | [github.com](https://github.com/roigecode/formal-quant?utm_source=chatgpt.com) | Formally verified agent harness architecture |
| 2 | [arxiv.org](https://arxiv.org/abs/2612.36966?utm_source=chatgpt.com) | Automated financial theory discovery |
| 3 | [logosresearch.ai](https://www.logosresearch.ai/blog/verification-workflow/?utm_source=chatgpt.com) | Verification of real quantitative code |
| 4 | [arxiv.org](https://arxiv.org/abs/2612.23709?utm_source=chatgpt.com) | Economic reasoning and assumption accounting |
| 5 | [arxiv.org](https://arxiv.org/abs/2608.10213?utm_source=chatgpt.com) | Symbolic verification of financial claims |
| 6 | [arxiv.org](https://arxiv.org/abs/2611.20423?utm_source=chatgpt.com) | Taxonomy of financial agent reasoning errors |
| 7 | [arxiv.org](https://arxiv.org/abs/2606.03031?utm_source=chatgpt.com) | Financial ontology and deterministic verification |
| 8 | [arxiv.org](https://arxiv.org/abs/2606.01356?utm_source=chatgpt.com) | Reusable financial mathematical foundations |
| 9 | [arxiv.org](https://arxiv.org/abs/2606.02019?utm_source=chatgpt.com) | Multi-backend verification orchestration |
| 10 | [arxiv.org](https://arxiv.org/abs/2301.09347?utm_source=chatgpt.com) | Verification of mathematical optimization |

**My overall takeaway\:** The emerging paradigm is less about making an LLM inherently trustworthy and more about allowing an LLM to reason, explore, program and conjecture freely within an environment that independently verifies specific assertions and controls consequential actions.

For finance, the combination of a rich domain ontology, typed financial tools, symbolic solvers, formal mathematical libraries and evidence-grounded verification seems substantially more promising than relying on any one theorem prover alone.

This is a targeted literature and practitioner survey as of December 27, 2026, rather than a systematic academic review. I have inspected the public papers, repositories and technical descriptions, but have not independently compiled or replayed their formal proofs.



---
Powered by [ChatGPT Exporter](https://www.chatgptexporter.com)