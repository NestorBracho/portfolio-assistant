# 6. A hexagonal core with a pipeline of stages

- **Status:** Accepted
- **Date:** 2026-11-30

## Context

The assistant grows in seven phases ([brief, section 5](../brief.md#5-fases)), and almost every phase adds a step to
the same path: a question comes in, and before an answer goes out it has to pass the kill switch and the spending
cap, then guardrails, a cache, retrieval, a model router, the model and its tools, and more guardrails. Each phase has
to be measured against the one before it, so each layer must be easy to add and easy to switch off for comparison.

Two more needs shape the code. The evaluations (phase 3) run on every pull request, and most of them should not call
a paid model or need a database. The router (phase 6) chooses between models, so the code that asks a model a
question must not depend on which model it is.

The usual Django layout, where views call a service, would put every phase's logic into the same chat service. A full
hexagonal architecture, with a port for everything, would add more ceremony than a single endpoint needs.

## Decision

The assistant uses a hexagonal architecture (ports and adapters), with the chat turn as a pipeline of stages inside
the core and ports only where there is a real boundary.

- The core is plain Python. It holds the turn, the stages, the runner that executes them, and the ports. It imports
  neither Django nor any provider's SDK, and CI enforces that with an `import-linter` contract.
- A turn is an immutable value that flows through an ordered list of stages. Each stage either passes on a new turn or
  ends the turn early with a reply and a reason, such as the spending cap being reached. Each phase adds its stages;
  the order is declared in one place.
- There is a port only where the core meets something outside it or something non-deterministic: the language model,
  the conversation store, the knowledge source and the clock. Each has a fake for tests.
- Django and Django REST framework are adapters. The ORM models, migrations and admin live outside the core, and a
  repository maps between them and the core's own data classes.

The full set of rules is in the [architecture spine](../architecture-spine.md).

## Consequences

- The evaluations run the core without a database: the harness, the checkers and cases with a scripted answer run
  with a fake model and store, fast, free and deterministic. Measuring what Clio answers needs the real model, so
  every case also runs against Claude in a separate tier ([ADR 9](0009-an-evaluation-suite-that-blocks-regressions.md)).
  *Amended on 2026-12-01: this line first said that most evaluations would run with fakes.*
- The router is a choice between two adapters of the same port, and a new model or provider is a new adapter.
- Every layer can be switched off by leaving its stage out, which makes before-and-after measurements cheap.
- The cost is a mapping between the ORM models and the core's data classes, and more files than a plain Django app.
  This cost is accepted on purpose, and kept small by allowing no port without a real boundary behind it.
