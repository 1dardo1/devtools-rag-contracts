# 4. Redis Streams as the broker

- **Status:** Accepted
- **Last revised:** 2026-12-31

## Context

Contracts ADR 0003 has the services communicate through events, written to an
outbox and published by a relay. The relay needs somewhere to publish them, and
the retrieval service needs somewhere to consume them from. This decision was
taken when the system was designed and recorded in `ARCHITECTURE.md` §2 ("Why
Redis Streams") and §3; this record writes it down where the system's ADRs
belong. `ARCHITECTURE.md` itself says **"this decision belongs in an ADR"**, and
principle 9 lists "broker choice" among the decisions that need one.

**The source reasoning is short, and this record does not lengthen it.**
`ARCHITECTURE.md` §2 gives three reasons for Redis Streams and names one
alternative. Nothing more was compared, and nothing had run against Redis when
this was written. The relay and both consumers have since run against a hosted
one, and the compose stack includes Redis and the relay (ingestion ADRs 0021 and
0027).

## Options considered

- **RabbitMQ.** A dedicated message broker. `ARCHITECTURE.md` §2 names it as
  "the choice if complex routing or dead-letter topologies were required".
  Rejected because neither is required: there was one event type, one producer
  and one consumer. There are three event types now, but each stream still has one
  producer and one consumer (contracts ADR 0011).
- **Leave the broker open until the relay is built.** Rejected: Phase 3 has to
  decide what a stream entry looks like and what the stream is called
  (`docs/EVENT-INVENTORY.md` §3, questions 2 and 3), and those answers depend
  on the broker's data model.
- **Redis Streams.** Chosen, for the three reasons `ARCHITECTURE.md` §2 gives:
  **sufficient throughput for this workload, a minimal local footprint, and
  consumer groups built in.**

## Decision

The relay publishes outbox rows to **Redis Streams**, and the retrieval service
consumes them through a **consumer group** (`ARCHITECTURE.md` §2, §5 Phase 9).

What this decision did **not** settle, and left to Phase 3 here. Contracts ADR
0007 has since answered all three:

- **The shape of a stream entry.** An entry is a flat map of strings, so the
  payload either travels as one JSON field or is flattened into several. It
  travels as one, because the relay should stay a dumb pipe (ingestion ADR 0014).
- **The stream name**, and whether there is one stream per event type or one
  for everything. There is one per direction: `documents.events`, and
  `documents.indexing` for the results (contracts ADRs 0011 and 0012).
- **Where `event_type` and the schema version travel**, inside the payload or
  beside it in the entry. `event_type` is beside it and the version inside.

**The broker carries announcements, never content.** `DocumentIngested` leaves
the document's bytes out on purpose; pushing up to 5 MiB per document through
Redis would make it a content store (`docs/EVENT-INVENTORY.md` §1.5).

## Consequences

**Positive.** One small dependency gives both halves what they need: an
append-only log the relay can write to, and consumer groups the retrieval
service can read from with acknowledgements. Running it locally is one more
container in the compose stack.

**Negative: the guarantees come from the outbox, not from Redis.** At-least-once
delivery and the absence of loss are properties of the outbox and the relay
(contracts ADR 0003, `docs/EVENT-INVENTORY.md` §2). A stream orders entries by
when the relay appended them, which is not the order documents were ingested
(ingestion ADR 0012), and Redis adds no exactly-once promise. A consumer may
lean on neither.

**Negative: no dead-letter handling comes with it.** `ARCHITECTURE.md` names
dead-letter topologies as the reason to pick RabbitMQ instead. If the retrieval
consumer needs somewhere to put an event it cannot process, that is built by
hand on top of streams, or this decision is revisited.

**Negative: the reasons are not measured.** Streams and consumer groups work here:
both services publish and consume through them. Throughput has only been exercised
with tens of documents, so that reason is still an expectation.

**Negative: Redis has to be hosted somewhere.** The ingestion API runs on Render's
free web service, and its broker is a further piece of infrastructure: Upstash's
free plan, 250 MB, with no replication, and deleted after about 30 days without
requests (ingestion ADR 0027).
