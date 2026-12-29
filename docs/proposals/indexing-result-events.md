# Proposal: the two indexing result events

- **Status:** Approved by Carlos on 2026-12-29, all seven decisions as recommended.
  Recorded in contracts ADR 0012; the models are in `rag_contracts.events`.
- **Date:** 2026-12-29
- **Scope:** what contracts ADR 0011 leaves open about the wire: names, fields,
  failure reason, version, the second stream and its bound, and what ordering and
  duplicates mean for a consumer. The mechanism is not reopened.
- **Derived from:** retrieval's `IndexDocument` and its `IndexOutcome`
  (`docs/proposals/phase-8-domain.md` there), and ingestion's
  `docs/proposals/indexing-result-consumer.md`, which is itself still proposed.

## What the domain produces

| `IndexOutcome` | Report |
|---|---|
| `INDEXED`, `ALREADY_INDEXED` | success |
| `CONTENT_NOT_FOUND`, `HASH_MISMATCH`, `NOT_TEXT`, `EMPTY` | failure |
| a port raises (temporary failure) | **none**: not acknowledged, delivered again |

An entry that raises for ever is never reported, and its document stays `pending`.
What stops that retry is Phase 9's decision; if it ends in a failure report, that
is a new reason value (decision 3).

## Decisions

### 1. Two events (retrieval publishes, ingestion consumes)

| `event_type` literal and class name | Constant | Meaning |
|---|---|---|
| `DocumentIndexed` | `INDEXED_EVENT_TYPE` | the document is searchable |
| `DocumentIndexingFailed` | `INDEXING_FAILED_EVENT_TYPE` | it will not be, and retrying would not change it |

The literals are constants, never derived from class names, and travel beside a JSON
`payload` in a two-field entry, as ADR 0007 does. The existing `EVENT_TYPE` keeps
its name and meaning.

**Recommended:** the two above, one per transition ingestion applies.
**Rejected: one `DocumentIndexingFinished` with a `status` field.** The reason would
be required only for some values, and a third status would reach consumers built
for two.

**Affects:** contracts (two models, constants), retrieval, ingestion.

> **Q1.** Two events with these names?

### 2. Fields

| Field | `DocumentIndexed` | `DocumentIndexingFailed` |
|---|---|---|
| `schema_version` | integer, 1 | integer, 1 |
| `document_id` | UUID | UUID |
| `reason` | | required (decision 3) |

Both models are immutable and ignore unknown fields. No consumer needs more:
ingestion's use case takes a document and an outcome, and reads no clock.

**Recommended:** nothing else. Adding an optional field later is compatible;
removing one takes a major release.

**Rejected:**

- **`occurred_at`.** Retrieval's domain has no `Clock` (Phase 8, decision 2), so the
  publisher adapter would invent an instant that ingestion does not store. The
  stream entry's id already says when it was appended. The cost: a payload copied
  out of the stream carries no time.
- **`collection_id`, `content_hash`.** Ingestion already holds both for the document.
- **`chunk_count`.** It cannot be produced on `ALREADY_INDEXED`: `contains` returns
  only a boolean, and that is the path a redelivery takes.
- **An event id.** See decision 6.

**Affects:** contracts, retrieval, ingestion.

> **Q2.** These fields only, with no timestamp?

### 3. The failure reason

**Recommended:** `reason`, required, a string matching `^[a-z_]+$`, open like
`doc_type`. Retrieval writes one of `content_not_found`, `hash_mismatch`, `not_text`
or `empty_document`. Ingestion logs it and does not store it: `mark_failed()` takes
none. Its consumer proposal would have to add it to the conflict or failure log
line. Making a required field later is incompatible, so it starts required.

**Rejected:**

- **A closed `Literal`.** A new value would make an older consumer refuse the report,
  the argument ADR 0007 used for `doc_type`.
- **No reason.** The smallest contract, and an optional one could be added later.
  But whoever sees a `failed` document would have to search retrieval's logs.
- **A free-text message.** Unbounded, and it can carry internal detail or content.

**`content_not_found` is published.** Ingestion will usually count it as an unknown
document, but a lost file behind an existing row becomes `failed`, not `pending`
for ever. Retrieval must treat only the `document_not_found` code as not found
(ADR 0010), never any `404`: a wrong base URL would otherwise mark documents
`failed`, which is terminal. **Rejected: acknowledging it without a report**, which
contradicts ADR 0011's "each document it indexes or fails to index".

**Affects:** contracts, retrieval; ingestion for the log line.

> **Q3.** A required, open `reason` with those four values, including
> `content_not_found`?

### 4. Version and release

**Recommended:** each event has its own `schema_version`, `Literal[1]` with default
1, as `DocumentIngested`. Adding both is a **minor** release, `v0.4.0` if nothing
else is released first (ADR 0008), through the `Release` workflow (ADR 0009). No
existing schema changes, so there is no consumers-first roll-out. The order is ADR
0011's: release; ingestion moves its pin and ships the consumer; retrieval moves its
pin and publishes.

**Rejected: `schema_version` with no default.** It is stricter, and no legacy rows
need the default, but two rules for one field would have to be remembered. One
version number shared by both events is rejected too: a change to one would
version the other.

**Affects:** all three.

> **Q4.** Version 1 per event, defaulted, in a minor release?

### 5. The second stream and its bound

**Recommended:**

- Name **`documents.indexing`**, exported as `RESULT_STREAM_NAME`; `STREAM_NAME`
  stays `documents.events`. Both events share it.
- **`MAXLEN ~ 100000`**, set by retrieval's publisher and recorded in a retrieval
  ADR, as ingestion ADR 0029 records the other bound. It is not in the package.

The bound matches the first stream because each ingested document yields about one
report. At about 200 bytes an entry (**a guess, not measured**) that is about 20 MB,
beside the first stream's estimated 100 MB, in Upstash's 250 MB if both share one
database. It would nearly fill the 30 MB of the fallback broker, so a switch means
recomputing both. A trimmed report leaves `pending`: stale, not wrong.

**Rejected:**

- **`documents.results`** as the name: it does not say results of what.
- **A stream per event type**: two groups and two reads per run, on a counted
  command budget.
- **A bound of 10000**: about 2 MB, but a consumer that is off for long (GitHub
  disables schedules after 60 days of inactivity) loses reports sooner.
- **No bound, or `MINID` by age**: the first grows until writes fail; the second
  needs an outage window nobody has stated.

**Affects:** contracts (the name), retrieval (the bound), ingestion (the reader).

> **Q5.** `documents.indexing`, bounded at about 100000 by the publisher?

### 6. Ordering and idempotency

The contract states these rules for the consumer:

- Delivery is at-least-once: retrieval publishes, then acknowledges the input, so a
  crash between them repeats the report. There is no ordering guarantee.
- A repeat is recognised by `document_id` and the document's current status. A
  report for the status already held changes nothing.
- The first report applied wins; a conflicting one is ignored and logged (ADR 0011).
- A report for an unknown document is acknowledged and logged.

**Recommended:** no event id and no deduplication table.
**Rejected: an event id with a table of seen ids.** It needs a migration, and two
different reports for one document would have different ids anyway.

**The known cost.** Retrieval checks `contains` first, so success followed by failure
needs a lost index. The reverse can happen: a failure is published (a truncated
download gives `hash_mismatch`), retrieval crashes before acknowledging, and the
retry indexes it. The document is then searchable and `failed`, and resubmitting its
content indexes it twice under two ids. Changing that means reopening ADR 0011.
Phase 9 can make it rarer by retrying a hash mismatch before reporting, against ADR
0010's recommendation that it is not retried.

**Affects:** ingestion (consumer), retrieval (publish then acknowledge).

> **Q6.** Accept that rare `failed`-but-searchable case?

### 7. An `event_type` the consumer does not know

**Recommended:** acknowledge it, log it with its `event_type`, and carry on. A new
event is only a compatible, minor change (ADR 0008) if an older consumer survives
it. This covers a well-formed entry of an unknown type. A known type that fails
validation stays the open question of ingestion's proposal.

**Rejected: failing the run.** One newer entry would block every report behind it.
The cost of the choice: an ignored report is not replayed once the consumer learns
the type, so consumers still have to upgrade before a new event matters to them.

**Affects:** ingestion.

> **Q7.** Ignore unknown types on this stream?

## What this does not include

Any schema or ADR; ingestion's port, use case, command or workflow; retrieval's
publisher, Redis credential and retry policy; storing the reason; an event for
`processing`; and changes to `DocumentIngested`.

## If approved

1. A contracts ADR for the two events, then the schema and `v0.4.0`.
2. A note in ingestion's consumer proposal, which replaces its placeholders.
3. Retrieval's ADR for the bound, with its publisher in Phase 9.

## Why this way

These are the reply half of **choreography**: each service announces what happened
and neither commands the other. In C# or Java terms, each event is a `record` DTO in
a shared library, and the consumer is an **idempotent receiver** that uses the
entity's own state as its memory. Small payloads are easy to grow and hard to
shrink. The price is that a report alone says little: diagnosis needs both
services' logs, joined by `document_id`.
