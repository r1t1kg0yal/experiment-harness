Minsky Brain Dump 1


This brain dump represents my full set of unstructured thoughts about the overall Minsky harness and the connection between Minsky and Prism, Prism's abilities, our overarching goals, and what those end-goal models and architectures look like.

At a high level, the goal is to produce balance-sheet-based, stockflow-consistent models that have various mixes of empirical, statistical, and non-statistical methods. The idea is that non-mathematical, entirely balance-sheet-based models have a lot of explanatory power as well. We want to use all approaches.

Some work will be done in the Prism codebase. Some work will be done outside of it, building the primitives and interacting with the actual Minsky source code. The constraint is that the Minsky source code only lives outside of the Prism codebase, but what the Prism codebase will ultimately accept is a skill file on how to write the domain-specific Minsky language and the Python compiler that generates a .mky file.

That requires first getting tight on a few facts, including:
- The extent to which native source Minsky supports empirical approaches, agent-based modeling approaches, etc.


The answer to that implicates the need to build out alternative interactive viewers or tools with respect to Minsky models.

Essentially, for the harness, I want Minsky to be an internal interim intermediate point. The ability to generate a .mky file for every single model, I think, is very, very important in native Minsky, so that any Minsky user can immediately import the model and play with it.

We have to get tighter on:
- What that compilation looks like
- What deterministic processes to use to organize the various wirings and connections in an aesthetic way, and also expose the necessary graphs and the necessary toggles


Set up the Minsky canvas, and I want that compiler to do a better job than it's doing right now. That's one thing we have to note down. But then the idea is this: assuming what I think is the case right now (that native Minsky supports some, but not all, empirical estimation and empirical methods), we can make the claim invariant right now: native Minsky and the Minsky compiler (from the model YAML domain-specific language to .mky) can support full empirical stockflow-consistent modeling.

This opens up the ultimate point of this experiment, which is back to where we started: the end-goal vision. The vision is to be able to produce multi-agent or single-agent state systems that are autonomous and running in loops. In those systems, agents are iterating on these various models and adding complexity, explanatory power, parameter sweeping, etc., to build intuition.

Specifically, in the case of non-statistical, non-mathematical Minsky models that do not have estimation attached to them, they understand and produce examples of emergent behavior. The canonical sets of emergent behavior that are represented in the PK literature and in my prior work are in the Steve Keen sense of emergent behavior. It's the tendency for investment buildouts and bank-led financing to produce instability due to the oscillations in worker and capitalist shares of income. It also includes the extent to which bank money is necessarily self-defeating in terms of profit redirection, which produces Minsky moments. Fiscal equity addition is necessary to reduce that, and that's proven in his financial instability hypothesis system dynamics model.

On the other end is work that I've done with respect to modeling with no empirical statistics whatsoever: fundamental mechanistic relationships in a government plus household, in which the household is split into three wealth categories, plus banks, plus lending, and also shadow banks. This produces emergent behavior with respect to how inequality tends over time in different rate environments or fiscal spending environments.

I think inequality between macro wealth sectors is a huge opportunity for new research, and that's what I have: a Minsky model in my Prism codebase. What I've noticed from that conversation is that Minsky Prism, if I give it a .mky file with that much complexity, like an extremely advanced one, it's already able to fully parse that and generate the relationships, etc. It's able to read raw .mky by just intuiting what the relationship is between various components in that XML text. Essentially, what that proves is that Prism/Claude's native interpretation of .mky code is already sufficient in quality. When combined with the guide to write model.yaml code and the compiler itself (which Prism may or may not need to see at runtime when generating these models), that should be sufficient for Prism to fully generate mky models.

The reason we will still have to build other infrastructure that lives in the Prism system is that Prism does not have access to MKY software. It does not have access to Minsky software, the ability to use Minsky in the computer-use sense, or the Minsky source code. All it can do with the .mky file is hand it to the user.

For Prism to be able to make sense of these models, run them, and experiment with them, it needs to handle all of that layer of work in this system-dynamics-software-consistent modeling harness:
- Run the models
- Do parameter sweeps
- Visualize the model


I think we have some logic in this local codebase under Minsky Web. I think in the Prism conversation, it was also able to build these HTMLs that do all the work of showing the wiring, showing the equations, running the model, and simulating the model.

Prism is able to do all of that on a per-MKY-file basis with very little context, which means it shouldn't be difficult for us to build a Prism-centric or Prism-native complementary companion visualization and GUI architecture. Prism must still be able to generate a raw .mky file, though, because that's how you get adoption: if the millions of Minsky software users in the world can have access to all of your models immediately. Beyond that, Prism needs the ability to take the equations that a .mky file would output (the system dynamics equations) and run the model itself through its own harness. Ideally, if we can make the mky.py file (the compiler file that we already have in this local codebase) also be a full harness for running and simulating the model headless, then I think that could be useful.

I want to think through that a little bit better, but I am not sure what mix of tools and harness components we need and where they should live. I think we're definitely pretty close.

I want to reiterate that the model.yaml compilation, from a spatial perspective or spatial standpoint, is close, especially with the addition of the racetrack loops. I want to do a little bit more work to give Prism more flexibility to write notes, write comments, etc., and make everything look aesthetic.

I want us to do a bunch of frontend or compilation experiments locally here, or do Minsky model QA, like visual QA. You make the model.yaml-to-Canvas compilation process better because you've already proven you can do this. Take screenshots or outputs of the generated, compiled Minsky model, and use vision to actually see what they look like.

I just want to make sure that when a new user opens a Prism generated via a YAML MKY file, there are plentiful directions, like:
- Start here
- This is where this goes
- This is where this equation is for
- This is what this model describes


All of that on the canvas in a nice way.

I think the race car layout is a necessary component of how we, in a pedagogical way, expose those different chains of reasoning. That's the only thing that has to change for the model.yaml compilation part.

On the Prism side, the only purpose of the .mkY file is to give an interactive engine that can also run the model. Another set of considerations is support for discrete and continuous time modeling and which estimation techniques work.

Essentially, the thought is that, to the extent that we build a separate infra for Prism visualization through this sort of HTML proof of concept (which it's already done in its conversation with respect to building the example for the MPY files that I had already dropped in without any context), that infra needs to support the full gamut of functions, not just what Minsky natively does, which is continuous time system dynamics.

The new infra will have to support the spectrum between discrete and continuous, Godley-style stock-flow consistent modeling, and the main estimation methods, but that's, I think, a secondary concern. Again, Prism has already demonstrated that if you paste in a raw MKY file, it can parse the MKY file to get the equations and then run the equations.

We can keep that additional infra super light and keep it more in context rather than building out full coding. I think that's what I'm trying to get: the Prism-side visualization, simulation, and interpretation handshake with the user, which is to have these HTML artifacts that walk through the model, because Prism cannot actually interact with the MKY model via Minsky itself. That can all be taught via context.

I want to work on all of that to live in the guide file as well, like how this whole harness works from start to finish. 

Back to articulating the top of a vision: we are setting up the harness to facilitate one atomic unit of work, represented by one turn or one conversation turn, which is to iterate.

Now I want to articulate what that agent graph looks like: all the states the agent could find itself in, and all the states Prism can find itself in with respect to how this model, or set of models, looks in the sessions folder.

I want to build out some primitives for how to represent these product processes as long-running. The core primitive is a single loop in which the entire graph is encoded in context, in a wake-up prism.md-style context. It also includes the ability, in a composer session, to queue the prompt to continue or cue the prompt to go 10 times.

Initially, the spec very clearly lays out, for example, that this session's purpose is to look for emergent behavior in inequality trends with different frameworks or paradigms of fiscal, credit, and spending. It then lets the agent go loose with the underlying guidance that it has to use Minsky, build the Minsky model, run the model, and think through it.

Obviously, there's the whole estimation side, where the experiments that Prism is allowed to try can also involve changing or adjusting parameters and thinking about what those behavioral relationships are. It can also be the non-statistical side, where it's just building mental models to try to look for true emergent behavior.

I want to do these things in parallel. I know that Nate Minsky can fully support non-statistical models, like mental models, but I also necessarily place more weight on the findings from non-statistical models because they can help us uncover emergent properties in systems. Those emergent properties are more valuable as alpha than a parameterized model that provides a forecast, but we should work on both these workstreams simultaneously. 

At a very high level, the purpose of providing the Minsky harness to Prism is always ultimately in service of long-running processes. In those processes, Minsky provides a toolkit and a set of frameworks for thinking about parameter space and fundamental relationships.

The benefit of long-running processes is to define problems that necessarily have lower outcomes or worse outcomes than problems that only humans would solve if only human resources were available. A higher-payout, lower-chance-of-success problem, for example:
- Look for emergent behavior in wealth quintiles under various models of (pick your core balance sheet metric here).
- Look for emergent behaviors in the relationship between housing and different models of financing, or perhaps in multi-country or multi-currency systems.
- Understand drivers between capital investment and currency fluctuations.


Another thing this also should facilitate is mass. This is a broader, separate topic, and one of the goals of this entire process is to do batch ingestion and processing of the full corpus of stock-flow consistent models that exist today. This should be able to do that in a relatively systematic way, which would facilitate the ability to collect what the corpus has and says about emergent behaviors and have that as a canonical set to work off of.

This would also mean being able to convert the entire corpus of SFC into structured models that have shared components, and then flexibly interact with those models, with a common language and shared components between that full universe of constructed models.

This is a separate conversation and a separate workstream. Let's say the corpus is 500 SFC models that, in union, discuss 2,400 concepts. Ultimately, the better the process set of MKY files that have been generated from converting that paper (or reading that paper and writing its respective model.yaml), the more structured those relationships are. The easier it is to traverse or search across models in the corpus to compare what their stated outcomes are. That has to be a core effort with this buildout of this harness, along with one middle-ground concept on the spectrum from statistical to non-statistical techniques for SFC modeling via Minsky.

The middle ground is a Bridgewater-style real-life check for the logic, which means:
1. Establish, in a non-statistical way, the causal relationships between the variables at play.
2. Survey the necessary points in history in which those relationships reared their head or played out in a certain way.
3. Ascertain whether the causal dynamics claimed by the non-statistical Minsky model are corroborated by those case studies. This is like a big-debt style: cataloging the last 150 financial crises and what their common systemic risk factors were, which is what Dalio does.


That model is something that Prism should also be able to do when empowered by Minsky and these tools.

The point of Minsky in this is to drive across all these subefforts, drive systemization, and drive adoption of the corpus of Minsky models that will be generated either via ingestion from papers or in a novel, original way by Prism.

If there are components of models that cannot be represented by native Minsky, those can have headless versions that still have their full interactivity. To the extent fully possible, all models that are generated or pursued should always have their .mkY compiled copy so that all of them can be opened and experimented with by the user. 

I think the proper primitive for how I'm approaching building out these systems is, in the sense of having the proper primitive being, just having a quality spec and then an infinite stream of continues. It is to just use the Ralph Wiggum primitive, which is to articulate what an objective criteria set is and what a good end model looks like, which can be articulated and decomposed into a set of parts. 

Given the spectrum between statistical and non-statistical approaches, depending on the role that estimation plays, we would have to adjust the criteria set that the model is being optimized for. Statistical models have a more statistical out-of-sample forecast accuracy paradigm, whereas the non-statistical, causal, mental-model-style models have a qualitative criteria set or a rubric that boils down to "general ability." General ability to approximate real-world cause-and-effect dynamics and conditions using conceptually and intellectually rich, validated case studies and real-life or real-world validations. The ability to approximate linkages in a causal sense and expose emergent behavior is the primary metric by which a purely dynamic model should be judged. 


---

## Status, 2026-12-28

**Done**
- Write, build, run, sweep, draw and edit a model, in continuous or discrete time, with data and OLS. Works in Prism LOCAL.
- Feedback loops drawn as loops by default. The main ones can be named, and the tool says which equations are on none and why. Loops that share a stretch are drawn as one figure, and each says what happens round it.
- A first case worked through by a fresh agent: can prices keep rising with no new money (`cases/velocity`).
- Plots of one variable against another, with guidance on when to use one; `demo/debt_boom.yml` shows a growing cycle.
- Switches: one setting can choose between versions of a model, and conditions give the same result in Minsky and in `run`.
- Scenarios: named cases with a start and an end, chosen with one setting, compared side by side and drawn in the same plots.
- Payments written once and entered in every Godley table, with net worth and its opening value worked out.
- `expect` and `verify`: the results a model must show, tested by one command with books, units, unused parameters and accounts that run out. Every mistake comes in one message, and books that do not balance fail it.
- `stress`: hundreds of random settings, how often each expected result breaks, and which setting decides it.
- The canvas explains itself: Start here, main settings, each equation written out with its description, legends off the lines, and a picture with the plots filled in after a run.
- A Dashboard tab with every plot, the main settings, the scenarios and the text on one page, and bookmarks for each section and any view named in `model.yml`.

**Partly**
- Canvas layout: shaped like a screen, or to any ratio set in `model.yml`. Large models still have some wide gaps.
- Estimation beyond OLS.

**Not started**
- Solving for a baseline at rest, which test agents found the most tedious part of building a model.
- Sums over a group, such as `Sum(C_{q})`, and values per group, for models with wealth classes.
- A. An HTML walkthrough of a model, taught in the guide.
- B. Finding emergent behavior: cycles, blow-ups, tipping points, and how strong each loop is.
- Groups on the canvas, for larger models. Tried by hand: both engines give the same results with 136 items folded into one group.
- C. The long-running loop: spec, session folder, log, then "continue" ten times.
- D. A scoring rubric for models that are not statistical.
- E. Checking a causal story against historical episodes.
- F. The corpus of about 500 papers, with shared parts and common names. Raw material: of 373 different models in `agent-minsky`, 141 compile once converted to today's spellings (not checked against their papers), and about 150 papers are extracted.

**Easy to forget**
- The inequality model exists only in Prism, where session folders last 30 days. Save it to the cabinet.
- `mky.py` and `GUIDE.md` must be given to each conversation until they are part of Prism's codebase.
- DEV and PROD are untested.
- License: `mky.py` holds a symbol table from Minsky's GPL v3 source, and the public repo has no license.
- 14 older `agent-minsky` models have equations that disagree with their Godley tables. Fix them before they seed the corpus.

**Suggested next:** B, C and D together.
