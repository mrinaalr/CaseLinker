# Contributing to CaseLinker

Thanks for being here. CaseLinker turns public and collected data into structured, linkable knowledge for ICAC research, and it gets better when more people work on it. From typo fixes, to new tests, to proposals for whole new phases, every contribution makes CaseLinker better!

This file is everything you need to get started. For the day-to-day working process (conventions, tooling, agent workflows), see [AGENTS.md](https://github.com/mrinaalr/CaseLinker/blob/main/AGENTS.md).

## Where to start

1. **Read the [README](https://github.com/mrinaalr/CaseLinker/blob/main/README.md)** for what CaseLinker does and how to run it.
2. **Pick something** from the roadmap below, or open an issue describing what you want to work on.
3. **Consider saying hello in the issue** before starting anything large, so nobody duplicates effort.

> [!TIP]
> First contribution? Small is great. Documentation fixes, test coverage, and clearer error messages are all real contributions!

## Roadmap: where help is wanted

CaseLinker is heading to a stable 1.0. Help is welcome for contributions that make records easier to connect, evaluate, and trust:

- **Record linking** ([#114](https://github.com/mrinaalr/CaseLinker/issues/114)): connecting separate records of the same proceeding, across sources and procedural stages, with source records and case ids preserved
- **Extraction evaluation**: finding where extracted values drift from their source, and showing which cases a change affects
- **Graph validation loop**: building a new automated step in the pipeline that compares generated graphs with stored values and source passages, sending disagreements back for review
- **Fuller records** ([#17](https://github.com/mrinaalr/CaseLinker/issues/17), [#106](https://github.com/mrinaalr/CaseLinker/issues/106)): keeping each age with the person it describes, and extracting fines, forfeitures, and registration orders that come with sentencing

**Further out:** treating the corpus as a temporal, heterogeneous network of cases, platforms, technological capabilities, and offenses to study the role of technology in technology-facilitated exploitation. What stays stable as platforms come and go, and what changes? Which techniques recur, which are new, and which technological capabilities do they rely on? The goal is to use case reports for breadth and federal court records for depth, to understand how technology shapes documented offending over time, and how network structure might inform intervention.

I am also very interested in how well public records reflect crime (what is lost between offense, detection, investigation, and prosecution, and how much information a record needs to support meaningful inference). Case records can, for example, show how an offender used Snapchat to extort and how documented tactics changed over 20 years, but cannot show how common those tactics are or actions that go undetected.

Not sure where a task fits? Open an issue and we will sort it out together.

## Other directions worth exploring

The roadmap is a compass, and a rough one at that. Ideas within CaseLinker are welcome, such as new collectors, better entity resolution, performance work, new views over the graph, or improvements to the developer / analyst experience. Ideas outside the roadmap are welcome too. If you have a direction that is interesting, rigorous, and useful to the field, open an issue and pitch it!

**Data beyond case reports?** Yes. CaseLinker starts from public case reports because anyone can access and verify them, and they record enough about each case (platforms, offenses, investigation and prosecution) to support cross-case analysis at scale. The same collect, extract and model pipeline could be applied to other ICAC data, such as forensic extractions from seized devices, peer-to-peer file-sharing measurements, cryptocurrency payment graphs or Tor onion-service crawls, but each new kind of data needs its own collection, extraction, and modeling in UCO, CASE and CAC, and their publication may carry adversarial risk (see [*Scaling*](https://mrinaalr.github.io/website/Scaling.pdf)). This repository and its human-subjects determination (UMass Amherst HRPO #7668) cover public case reports only, so work on other data would need its own ethics review and may not be publishable here. Open an issue to talk it through.

## How to contribute

- **Open an issue** for anything beyond a small fix, so the approach can be talked through first.
- **Fork the repo and branch from `main`**, and keep each pull request to one small, reviewable change.
- **Write commit messages that say what shipped**, with the PR reference, for example `Add fidelity check for entity links (#123)`.
- **Document testing in the PR**: what you ran and what you saw. The PR is the record other people click through to.
- **Match the existing style** of the code and docs around your change.
- **Or just wow us with a big PR**: If you have a new idea and would like us to take a look without the paperwork, feel free to open a PR directly. The review may take longer, but we are open to it.

## Forking and extending CaseLinker

CaseLinker is built for one challenge: collecting and analyzing public and collected data for ICAC research. The same architecture should be able to adapt well beyond it. The processing layer is where domain knowledge lives: a new kind of document is [one module](https://github.com/mrinaalr/CaseLinker/blob/main/src/processing/README.md#document-kinds) that says how its files are recognized and read. A fork can retune that layer for other fields, such as financial investigation, or be used to turn PDFs relating to business operations into interoperable knowledge graphs.

CaseNoesis is where we are exploring this more general direction: a broader extraction layer on the same ingestion, storage, analysis, and agent pipeline. If you want to turn your own data into graphs, `pip install caselinker` and the CASE-UCO SDK are good places to start.

Forks are welcome and encouraged. Keep domain-specific work in your fork, and send improvements that help CaseLinker's ICAC research upstream. If you build something interesting, tell us about it!
