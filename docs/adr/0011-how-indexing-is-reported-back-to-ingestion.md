# 11. How indexing is reported back to ingestion

- **Status:** Accepted
- **Last revised:** 2026-12-31

## Context

Ingestion's `Document` has the state machine `pending -> processing -> indexed |
failed`, and nothing called `start_processing()`, `mark_indexed()` or `mark_failed()`,
so every stored document was `pending` (`docs/EVENT-INVENTORY.md` §4.2). `POST
.../documents` answers `202`, "recorded, not finished", which promised a status that
could not move. Events flowed one way, and contracts ADR 0003 said closing that "would
make ingestion a consumer too, and is not decided".

`docs/proposals/indexing-report-back.md` compared four ways and recommended one.
Carlos accepted its recommendation on 2026-12-12, with the sub-decisions below. **Only
the mechanism is decided here.** The events' shape is in ADR 0012: it was left out because a field no domain needs
is a guess on the wire (`CLAUDE.md`), and the facts such an event carries belong to
retrieval's Phase 8, in a repository that was still empty.

**It is built** (2026-12-31): retrieval publishes the results, and ingestion has
recorded them on the deployed service.

## Options considered

- **A. Retrieval publishes result events to a second Redis stream, and ingestion
  consumes them.** Chosen.
- **B. Retrieval calls an ingestion HTTP endpoint to set the status.** Rejected. The
  API is public and unauthenticated until Phase 13, so a write endpoint would let
  anyone mark any document `failed` (which makes its content resubmittable) or
  `indexed` (which makes the status lie). It reintroduces the availability coupling
  `ARCHITECTURE.md` §2 rejects, mirrored: if ingestion is down, the report fails.
  Retrieval has no database, so it has no durable place to keep an unsent report. And
  it would be an HTTP interface between two services with no versioning policy at all.
- **C. Ingestion polls retrieval.** Rejected. Ingestion "does not read from the
  retrieval service's store, and does not call it" (its `CLAUDE.md`), and work crosses
  the boundary only as published events (contracts ADR 0003). A poller would also
  visit every `pending` document on every run and spend a scheduled workflow's
  minutes asking a service that may be asleep.
- **D. Do not report back.** Rejected as the answer, kept as the fallback.
  - **D1, remove the unreachable statuses:** touches the domain, a `CHECK` constraint
    (a migration), the published `GET` response and `ARCHITECTURE.md` Phase 1.
  - **D2, keep the enum and redefine `pending` as "accepted, not known to be
    indexed":** the cheapest, honest and unfinished. **D2 stays available as the cheap
    fallback and does not block A**: it can be undone later by building A.
  - **D3, move the answer to retrieval:** a new retrieval endpoint and a client that
    joins two services.

## Decision

**Retrieval publishes a result event for each document it indexes or fails to index,
to a second Redis stream. Ingestion consumes that stream through a consumer group
with a `--once` command run from a scheduled GitHub Actions workflow, in the same
family as the relay (ingestion ADR 0027), and applies the transition.** A consumer
inside the web service was rejected (it sleeps and would share the API's lifecycle);
an always-on worker is rejected only by the no-payment constraint and stays the way
out if that relaxes.

1. **A second stream, not the same one.** Results travel on their own stream, and the
   events of the two directions are kept apart. This **deliberately refines ADR
   0007's "one stream, `documents.events`"**, which was chosen "while there is a
   single event": putting results on the same stream would make retrieval read its own
   output. ADR 0007 is annotated in place, as `docs/COLLABORATION.md` §8 asks, to say
   that `documents.events` carries the events from ingestion to retrieval. The new
   stream's name and its bound are in ADR 0012.
2. **A conflicting report is ignored and logged.** If `failed` arrives and then
   `indexed`, ingestion keeps the status `failed`: it catches
   `IllegalStatusTransitionError` and logs it with the `document_id`. No domain
   change.
3. **`processing` is not observable.** The handler calls `start_processing()` and then
   `mark_indexed()` in one transaction. There is no third event. Adding one later
   (`DocumentIndexingStarted` or similar) would be a new event, a minor release under
   ADR 0008.

**Not decided here, and decided since** (the events' names and fields, the failure
reason and the stream's name and bound are in ADR 0012):

- **Storing the failure reason.** Ingestion logs it and does not store it (ADR 0012).
- **Whether the consumer is a second workflow or a second step of the relay's.** It
  is a second step (ingestion ADR 0032).
- **Ingestion's port change.** `DocumentRepository` has no way to save a changed
  document. A port of its own does it, `DocumentStatusRecorder` (ingestion ADR 0032).

**Order of work, all of it done.** (1) The content-fetch gap is settled first (ADR
0010), because retrieval cannot consume anything until then. (2) Retrieval's Phase 8
defines what indexing produces. (3) A later contracts ADR defines the two events, and
a minor release (ADR 0008) adds them: defining an event contract is an ADR trigger,
and this record is not that one. (4) Ingestion's consumer ships **before** retrieval
starts publishing, so entries never wait on a stream that may trim them.

## Consequences

**Positive.** Ingestion does not call retrieval and no public write surface is added.
The machinery is the one already chosen for the other direction: a stream, a consumer
group, `redis-py` and a `--once` command on a schedule.

**Negative: the status lags, by an unbounded amount.** The relay's trigger (every 30
minutes, ingestion ADR 0027), plus the wait until a person starts retrieval's consumer
(retrieval ADR 0011), plus up to 30 minutes for ingestion's consumer, which runs in the
relay's workflow. The status is always late, never live. Until a report arrives `pending`
means "no report received", not "not indexed".

**Negative: ingestion becomes a consumer.** `docs/ARCHITECTURE.md` and ingestion's
`CLAUDE.md` described it as a producer only, and now say both.

**Negative: a second scheduled command with the first one's risks.** It shares the
relay's workflow. A Cloudflare Worker starts it, GitHub's schedule is a fallback that
is not a promise and is disabled after 60 days without repository activity, and a
workflow nobody runs fails silently (ingestion ADR 0027).

**Negative: the command budget is arithmetic, not measured.** About 1,440 runs a month,
one every 30 minutes, at two or three Redis commands per idle run is roughly 2,900 to
4,300 of Upstash's 500,000 monthly commands, on top of the relay's. The Upstash test
(ingestion ADR 0027) found that the free plan persists data. That stream commands are
billed like any other comes from its documentation.

**Negative: retrieval has no outbox.** It has no relational store, so "write my state
and announce it" cannot be atomic. The substitute is to acknowledge the
`DocumentIngested` entry only after the result is published, which gives at-least-once
and relies on idempotent indexing, but costs a repeat of chunking and embedding after
a crash, which may cost money. It is weaker than a transactional outbox.

**Negative: a report can be lost to the bound.** If the result stream trims an entry
before ingestion reads it, the status stays `pending`: a stale value, never a wrong
one.

**Negative: this record alone let nothing be built on the wire.** The events came
later, in ADR 0012, and the gap closed when both services used them, on 2026-12-30.

**Correction made with this record.** The negative consequence "events flow one way" in
contracts ADR 0003 is corrected in place, and ADR 0007's stream decision is annotated.
