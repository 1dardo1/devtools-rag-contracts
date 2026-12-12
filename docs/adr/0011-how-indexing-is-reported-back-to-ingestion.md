# 11. How indexing is reported back to ingestion

- **Status:** Accepted
- **Last revised:** 2026-12-12

## Context

Ingestion's `Document` has the state machine `pending -> processing -> indexed |
failed`, and nothing calls `start_processing()`, `mark_indexed()` or `mark_failed()`,
so every stored document is `pending` (`docs/EVENT-INVENTORY.md` §4.2). `POST
.../documents` answers `202`, "recorded, not finished", which promises a status that
cannot move. Events flow one way, and contracts ADR 0003 said closing that "would make
ingestion a consumer too, and is not decided".

`docs/proposals/indexing-report-back.md` compared four ways and recommended one.
Carlos accepted its recommendation on 2026-12-12, with the sub-decisions below. **Only
the mechanism is decided.** The event's shape is not, because a field no domain needs
is a guess on the wire (`CLAUDE.md`), and the facts such an event carries belong to
retrieval's Phase 8, in a repository that is still empty.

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
   that `documents.events` carries the events from ingestion to retrieval. **The new
   stream's name and its bound are not decided.** ADR 0004 left names to Phase 3 and
   this record does not take one; the bound needs retrieval's outage tolerance.
2. **A conflicting report is ignored and logged.** If `failed` arrives and then
   `indexed`, ingestion keeps the status `failed`: it catches
   `IllegalStatusTransitionError` and logs it with the `document_id`. No domain
   change.
3. **`processing` is not observable.** The handler calls `start_processing()` and then
   `mark_indexed()` in one transaction. There is no third event. Adding one later
   (`DocumentIndexingStarted` or similar) would be a new event, a minor release under
   ADR 0008.

**Open, and not decided here:**

- **The event class names and fields.** They come from retrieval's Phase 8. The names
  `DocumentIndexed` and `DocumentIndexingFailed` come from the request that started the
  proposal and are not approved. The one field the mechanism forces is the document's
  identity, `document_id`.
- **A failure reason.** The domain's `mark_failed()` takes none and the `documents`
  table has no column for one.
- **Whether the consumer is a second workflow or a second step of the relay's.**
- **The stream's exact name and bound.**
- **Ingestion's port change.** `DocumentRepository` has no way to save a changed
  document (`add`, `get`, `exists_with_content_hash`, `count_in_collection`). That
  needs Carlos's approval in ingestion's own proposal.

**Order of work.** (1) The content-fetch gap is settled first (ADR 0010), because
retrieval cannot consume anything until then. (2) Retrieval's Phase 8 defines what
indexing produces. (3) A later contracts ADR defines the two events, and a minor
release (ADR 0008) adds them: defining an event contract is an ADR trigger, and this
record is not that one. (4) Ingestion's consumer ships **before** retrieval starts
publishing, so entries never wait on a stream that may trim them.

## Consequences

**Positive.** Ingestion does not call retrieval and no public write surface is added.
The machinery is the one already chosen for the other direction: a stream, a consumer
group, `redis-py` and a `--once` command on a schedule.

**Negative: the status lags, up to about ten minutes.** The relay's schedule (up to 5
minutes), plus retrieval's indexing time, plus the consumer's schedule (up to 5
minutes). The status is always late, never live. Until a report arrives `pending`
means "no report received", not "not indexed".

**Negative: ingestion becomes a consumer.** `docs/ARCHITECTURE.md`'s topology and
ingestion's `CLAUDE.md` describe it as a producer only. They change in a pair of pull
requests, because `ARCHITECTURE.md` and `COLLABORATION.md` are kept identical in both
repositories; neither is edited here.

**Negative: a second scheduled job with the first one's risks.** GitHub's schedule is
not a promise, it is disabled after 60 days without repository activity, and a
workflow nobody runs fails silently (ingestion ADR 0027).

**Negative: the command budget is arithmetic, not measured, and the Upstash test has
not been run.** About 8,640 runs a month at two or three Redis commands per idle run is
roughly 17,000 to 26,000 of Upstash's 500,000 monthly commands, on top of the relay's.
Whether the free plan persists data and counts stream commands normally is unverified.

**Negative: retrieval has no outbox.** It has no relational store, so "write my state
and announce it" cannot be atomic. The substitute is to acknowledge the
`DocumentIngested` entry only after the result is published, which gives at-least-once
and relies on idempotent indexing, but costs a repeat of chunking and embedding after
a crash, which may cost money. It is weaker than a transactional outbox.

**Negative: a report can be lost to the bound.** If the result stream trims an entry
before ingestion reads it, the status stays `pending`: a stale value, never a wrong
one.

**Negative: a decision with its shape missing.** Nothing can be built on the wire until
the later event ADR exists, so the gap stays open for as long as Phase 8 takes.

**Correction made with this record.** The negative consequence "events flow one way" in
contracts ADR 0003 is corrected in place, and ADR 0007's stream decision is annotated.
