# devtools-rag-contracts

Versioned event schemas shared by the ingestion and retrieval services. Single
source of truth for the contract between them.

**New here? Start with [the system overview](docs/SYSTEM-OVERVIEW.md):** what the
whole system does, how a document and a question travel through it, and what each
external service is for.

## Status

**The package holds three schemas, at version `0.4.0`.** `rag_contracts.events`
defines `DocumentIngested`
([ADR 0007](docs/adr/0007-the-documentingested-contract.md)), `DocumentIndexed`
and `DocumentIndexingFailed`
([ADR 0012](docs/adr/0012-indexing-is-reported-as-two-events.md)). The
compatibility policy is
[ADR 0008](docs/adr/0008-versioning-and-compatibility.md). Services pin a release
tag, made by the `Release` workflow
([ADR 0009](docs/adr/0009-releases-are-made-by-a-workflow-a-person-starts.md)).

## What crosses the wire

**`DocumentIngested`**, published by the ingestion service when a document has
been accepted, on the stream `documents.events`. It carries the document's
identity, its collection, a SHA-256 fingerprint of its content and its metadata
(`source_library`, `doc_type`, `library_version`, `source_url`), plus the instant
it was ingested. **It does not carry the content itself.**

**`DocumentIndexed`** and **`DocumentIndexingFailed`**, published by the retrieval
service on the stream `documents.indexing`. Each carries the `document_id`; a
failure also carries a `reason`. The ingestion service consumes them and updates the
document's status.

Delivery is at-least-once and unordered, so a consumer must be idempotent;
`document_id` recognises a repeat, and `content_hash` alone does not.

## How it is consumed

Both services install `rag_contracts` as a **Git dependency pinned to a tag**, today
`v0.4.0`, and import its schemas rather than declaring their own. A schema copied into a
service is a second source of truth, and two sources of truth disagree.

## Where to read more

- [`docs/SYSTEM-OVERVIEW.md`](docs/SYSTEM-OVERVIEW.md) — the whole system in plain
  words, with diagrams.
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — its principles and build order.
- [`docs/COLLABORATION.md`](docs/COLLABORATION.md) — how changes are proposed,
  reviewed and merged.
- [`CLAUDE.md`](CLAUDE.md) — what is already fixed about the event, and why.
- [`docs/EVENT-INVENTORY.md`](docs/EVENT-INVENTORY.md) — `DocumentIngested` field
  by field, the two result events, and how the design's two gaps were closed.
- [`docs/adr/`](docs/adr/) — the system-wide decisions: the service split, the
  outbox, Redis Streams, the corpus, and the contracts themselves.
- [`docs/INGESTION-AT-A-GLANCE.md`](docs/INGESTION-AT-A-GLANCE.md),
  [`docs/INGESTION-DECISIONS.md`](docs/INGESTION-DECISIONS.md) and
  [`docs/TOOLCHAIN-REFERENCE.md`](docs/TOOLCHAIN-REFERENCE.md) — the producer,
  its 33 ADRs and its toolchain, so the other repository need not be opened.
- [`devtools-rag-ingestion`](https://github.com/1dardo1/devtools-rag-ingestion) —
  the service that publishes `DocumentIngested`.
- [`devtools-rag-retrieval`](https://github.com/1dardo1/devtools-rag-retrieval) —
  the service that consumes it and publishes the two result events.
