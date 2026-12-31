# CLAUDE.md — devtools-rag-contracts

You are working on the **contracts package** of the Devtools RAG system.

## Read first

1. `docs/COLLABORATION.md` — the working agreement. It overrides your defaults.
   Propose before implementing. Never commit to `main`. Every change goes through
   a pull request. Every proposal names a rejected alternative.
2. `docs/ARCHITECTURE.md` — the full system: three repositories, why they are
   split, and the build order. Phase 3 is this repository's.

Both are copies of the files in `devtools-rag-ingestion/docs/` and are kept
identical to them; each carries a header saying how to check. ADR numbers inside
them that name no repository are the ingestion service's.

3. `docs/SYSTEM-OVERVIEW.md` — the whole system in plain words, with diagrams.
4. `docs/adr/` — this repository's ADRs: 0001 how records are kept across
   repositories, 0002 two services and a contracts package, 0003 events through
   a transactional outbox, 0004 Redis Streams, 0005 the corpus, 0006 this
   repository's toolchain and where it differs from ingestion's, 0007 the
   `DocumentIngested` contract, 0008 versioning and compatibility, 0009 releases are made by a
   workflow a person starts, 0010 how retrieval reads a document's content, 0011 how
   indexing is reported back to ingestion, 0012 the two indexing result events.
5. `docs/EVENT-INVENTORY.md` — the three events as the services write them today,
   field by field.

**Everything relevant from the ingestion repository is here, so it should not
need opening.** Reach for these when the question is about the producer:

| File | Answers |
|---|---|
| `docs/INGESTION-AT-A-GLANCE.md` | What ingestion is now: phases, domain, ports, HTTP API and refusal codes, schema, configuration, deployment |
| `docs/INGESTION-DECISIONS.md` | All 33 ingestion ADRs, each marked as binding the contract directly, a toolchain choice, or ingestion-only |
| `docs/TOOLCHAIN-REFERENCE.md` | Ingestion's exact tool configuration and CI, and its known traps |

All three are snapshots of ingestion `main` on 2026-12-30. When ingestion
changes something they describe, the pull request that changes it is where to
correct them.

## What this repository is

The **single source of truth for what crosses the wire** between the ingestion
service and the retrieval service. That means:

- Pydantic v2 schemas for every published event.
- Semantic versioning, with a written backward-compatibility policy.
- An installable package, `rag_contracts` (ingestion ADR 0003 set that prefix
  for all three import roots: `rag_ingestion`, `rag_contracts`, `rag_retrieval`), consumed by both services as a
  **pinned Git dependency**.
- The **system-wide ADRs**, in `docs/adr/`. Ingestion's `CLAUDE.md` says so, and
  its README already links here for the corpus decision.

Principle 6 of `ARCHITECTURE.md` is the reason the repository exists: event
schemas live **only** here. Copying a schema into a service defeats the split.

## What this repository is NOT

- **It is not a service.** No process, no endpoint, no Dockerfile, no database.
- **It has no infrastructure clients.** No Redis client, no psycopg, no Qdrant
  client, no FastAPI. A schema describes a message; sending it is a service's job.
- **It does not hold the ingestion service's public HTTP API.** Requests and
  responses of `POST /collections`, `POST /collections/{id}/documents` and
  `GET /documents/{id}` belong to that service (its ADR 0015). Only what one
  service publishes for the other to consume lives here.
- **It does not invent shapes ahead of the domains that produce them.** Phase 3
  comes after Phase 1 because the event is *derived* from the ingestion domain.
  A field that no domain needs is a guess, and a guess on the wire is permanent.

## What is already fixed, and where

These points come from the producer and are already on the wire. Each one has a
source; read it before arguing with it.

- **Ingestion publishes one event, `DocumentIngested`**, with five fields — `document_id`,
  `collection_id`, `content_hash`, `metadata`, `occurred_at` — plus
  `schema_version` (ADR 0007). Source: `domain/events.py` there.
- **It does not carry the content.** A consumer fetches the bytes by
  `document_id`. Redis Streams is not a content store.
- **Delivery is at-least-once**, through a transactional outbox and a relay.
  The consumer must be idempotent (principle 7). `document_id` identifies a
  repeat; **`content_hash` alone does not**, because the same content can be
  stored again under a new `document_id` — in another collection, or after a
  failed attempt (inventory §2).
- **There is no global ordering guarantee.** Outbox identity values are
  assigned at insert, not at commit, so two events can be published out of
  order. Ingestion ADR 0012.
- **`occurred_at` is the instant of ingestion, never of publication**, and is
  always timezone-aware. Ingestion ADR 0009.
- **`event_type` is a literal string, `"DocumentIngested"`**, not derived from a
  class name, because a rename on the wire is a breaking change. Ingestion
  ADR 0014.
- **The payload uses the domain's own field names**, with UUIDs as strings and
  `occurred_at` in UTC with `Z`. Ingestion's `_as_payload` builds it from
  `rag_contracts.events.DocumentIngested` (its ADR 0026).

**The window for changing that shape for free has closed: ingestion's relay (4.3)
has shipped** and runs about every 30 minutes. Every change is now a change to
something already published.

## Rules specific to this repository

- **Changing an event schema always needs explicit approval**
  (`COLLABORATION.md` §4), with at least one rejected alternative.
- **Defining an event contract is an ADR trigger** (`COLLABORATION.md` §8).
  Every new event, and every breaking change, gets one.
- **Two repositories consume this one.** A change here is not finished until the
  consumers have been considered; say in the proposal which of them it affects.
- **The toolchain is the ingestion service's, and ADR 0006 records every
  difference.** Python 3.14, `uv`, `hatchling`, `ruff`, `mypy --strict`,
  `pytest`, `coverage`, at the versions ingestion locks. Before opening a pull
  request: `uv run ruff check`, `uv run ruff format --check .`, `uv run mypy`,
  `uv run coverage run -m pytest`, `uv run coverage report`. There is no
  integration half, so a local report is the number CI enforces.
- **`ruff format --check .` reads Markdown too**: fenced Python in `docs/` is held
  to the formatter like any source file (ADR 0006).
- **CI builds the wheel and imports every module under `src/` from it**, in an
  isolated environment, because every other check runs against an editable
  install and cannot see a module the build leaves out. A file under `src/` that
  is not importable fails that step.
- **Skill `verification-before-completion`, in `.claude/skills/`**, to use
  without being asked before any claim that something is done, green, compatible
  or released. It is adapted from the MIT-licensed `obra/superpowers` skill of the
  same name and keeps its licence beside it. Where it and `docs/COLLABORATION.md`
  disagree, the collaboration protocol wins.
- **`new-adr` and the `adr-writer` agent** (`.claude/skills/new-adr/`,
  `.claude/agents/adr-writer.md`), for any decision record: a new event, a breaking
  change, or a correction in place. The agent drafts one ADR and touches nothing else;
  Carlos approves the decision first.

## Current phase

**Phase 3 is done, and both services run on this package.** Released: `v0.4.0`, which
both pin. Checked on 2026-12-31.

- **Three events are defined** in `rag_contracts.events`: `DocumentIngested` (ADR
  0007), and `DocumentIndexed` and `DocumentIndexingFailed` (ADR 0012).
- **All three have a producer and a consumer.** Ingestion's relay publishes the first,
  retrieval's consumer indexes the document and publishes a result, and ingestion's
  consumer records it. Ingestion's runs of 2026-12-30 recorded 42 results.
- **Both gaps the inventory named are closed:** the content route (ADR 0010) and the
  report-back (ADRs 0011 and 0012).
- **Both services are public**, with 39 pages indexed:
  <https://devtools-rag-ingestion.onrender.com> and
  <https://devtools-rag-retrieval.onrender.com>.
- **How the background jobs start:** a Cloudflare Worker starts ingestion's relay
  workflow every 30 minutes, with GitHub's own schedule as a fallback (its ADR 0027).
  The same Worker starts retrieval's consumer ten minutes later (its ADR 0011).
- **Never pin `v0.2.0`**: it has no `py.typed`, and its `source_url` pattern was
  stricter than ingestion's rule (ADR 0007). `v0.3.0` is valid, without the result
  events. CI's wheel step checks for `py.typed`.
- **`Lint, types, tests` is a required check** on `main`. That is set in GitHub's
  ruleset, not here.
- **Policy:** ADR 0008 for versions and rollout, ADR 0009 for releases, which a person
  starts with the `Release` workflow.

**Next:** nothing is planned here. This repository changes when an event does.

**Keep this section current.** It is the first thing a new session reads, and a
stale one sends the work in the wrong direction.
