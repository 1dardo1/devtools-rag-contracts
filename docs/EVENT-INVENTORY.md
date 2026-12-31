# Event inventory

**What this is.** A description of every event the system publishes, **as the
code writes it today**, with the source of every claim. The schemas themselves are in
`rag_contracts.events`; this file does not replace them.

**Why it exists.** It was written before Phase 3, as its input: ingestion already
wrote `DocumentIngested` to its outbox, and the contract had to start from what was
true. Sections 3 and 4 keep the questions and the gaps found then, each with its
answer.

**How to keep it honest.** Every claim names a file or a record. If the code changes,
this file is wrong until it is corrected, and the pull request that changes the code
is where to correct it.

Last checked on 2026-12-31, against `devtools-rag-ingestion` `main` at `d245a55` and
the publisher and consumer in `devtools-rag-retrieval`.

---

## The events

| Event | Producer | Consumer | Stream | Status |
|---|---|---|---|---|
| `DocumentIngested` | ingestion | retrieval | `documents.events` | Published by ingestion's relay, started every 30 minutes. Consumed by a workflow a person starts |
| `DocumentIndexed` | retrieval | ingestion | `documents.indexing` | Published by retrieval's consumer. Read by the second step of ingestion's relay workflow |
| `DocumentIndexingFailed` | retrieval | ingestion | `documents.indexing` | The same |

There are no others. Sections 1 to 3 are about `DocumentIngested`; the other two are
in section 4.2.

---

## 1. `DocumentIngested`

**Meaning.** A document has been accepted, stored and committed, and is ready to
be indexed. It is published **once per accepted document**, and only for a
document that is stored — the outbox row and the document row are written in the
same transaction (ingestion ADR 0014, `TestTheDocumentAndItsOutboxRowAreAtomic`).

**Source of the shape:** `src/rag_ingestion/domain/events.py` (the event) and
`src/rag_ingestion/infrastructure/postgres/outbox_event_publisher.py`
(`_as_payload`, which builds `rag_contracts.events.DocumentIngested` and stores its
JSON; ingestion ADR 0026).

### 1.1 The payload as stored today

```json
{
  "schema_version": 1,
  "document_id": "2f6b3c1e-6a3e-4c55-9d3f-7b6a1f0e9c42",
  "collection_id": "8d1e0a57-3b8c-4f0f-a2c4-55e1c0b7d913",
  "content_hash": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
  "occurred_at": "2026-10-28T08:17:34.105557Z",
  "metadata": {
    "source_library": "pydantic",
    "doc_type": "how_to",
    "library_version": "2.9",
    "source_url": "https://docs.pydantic.dev/2.9/concepts/models/"
  }
}
```

The identifiers and the URL are illustrative. The keys, nesting and value formats
are what the contract model writes. **Rows written before ingestion ADR 0026** have no
`schema_version`, which reads as 1, and end `occurred_at` in `+00:00` instead of `Z`.

### 1.2 Field by field

| Field | Type on the wire | Rule | Source |
|---|---|---|---|
| `schema_version` | integer, `1` | Always written; absent means 1 | contracts ADR 0007 |
| `document_id` | string, UUID | Minted by ingestion (`uuid4`), never chosen by a client | `domain/document_id.py` |
| `collection_id` | string, UUID | The collection the document belongs to | `domain/collection_id.py` |
| `content_hash` | string, exactly 64 lowercase hex digits | SHA-256 of the **decoded** content bytes, computed by ingestion, never accepted from a caller | `domain/content_hash.py` |
| `occurred_at` | string, RFC 3339, in UTC with `Z` | The instant ingestion **accepted** the document; equal to `Document.ingested_at` | `domain/events.py`, ADR 0009 |
| `metadata.source_library` | string, required | Non-blank, surrounding whitespace stripped | `domain/metadata.py` |
| `metadata.doc_type` | string, one of 25 values | A closed set in ingestion's domain, see 1.3. The contract accepts any `^[a-z_]+$` | `domain/doc_type.py` |
| `metadata.library_version` | string or `null` | If present: non-blank, stripped. **Free text, not a parsed version** | `domain/metadata.py` |
| `metadata.source_url` | string or `null` | If present: stripped, scheme `http` or `https`, non-empty host | `domain/metadata.py` |

**Absent optional fields are `null`, not missing.** The key is always there
(`test_absent_optional_metadata_is_null_in_the_payload`).

### 1.3 `doc_type`'s 25 values

`tutorial`, `how_to`, `reference`, `explanation`, `api_reference`,
`cli_reference`, `configuration`, `specification`, `glossary`, `installation`,
`quickstart`, `example`, `cookbook`, `changelog`, `release_notes`,
`migration_guide`, `deprecation_notice`, `troubleshooting`, `faq`, `readme`,
`overview`, `architecture`, `contributing`, `blog_post`, `other`.

Lowercase strings, so a value is readable without a lookup table and survives a
reordering of the enum. **Adding one is a domain change in ingestion**, by design:
the set is closed so that an unrecognised kind cannot be stored.

### 1.4 What travels outside the payload

The outbox row is an **envelope** around the payload (ingestion ADR 0012):

| Column | Meaning |
|---|---|
| `outbox_id` | `bigint` identity, assigned at insert. The relay's publication order |
| `event_type` | The literal `"DocumentIngested"`, a constant, never `type(event).__name__` (ADR 0014) |
| `payload` | The JSON above, as `jsonb` |
| `occurred_at` | The same instant as the payload's, written from one value in one statement |
| `published_at` | `NULL` until the relay has sent the row |

**A stream entry has two fields, `event_type` and `payload`**, the second being the
JSON as text (contracts ADR 0007, ingestion's `event_broker.py`). `event_type` is not
in the payload; the version is. The other columns do not travel.

### 1.5 What it deliberately does not carry

- **The content.** A consumer fetches the bytes by `document_id`, from
  `GET /documents/{document_id}/content` (section 4.1). Pushing up to 5 MiB through
  the broker per document would make Redis Streams a content store.
- **The size, the status, the collection's name.** None of them is needed to
  decide whether to index a document or how to file the result.
- **An event identifier.** There is one event per document, so `document_id`
  identifies the event. That stops being true the day a second event about the
  same document exists.

---

## 2. Delivery guarantees

These come from the outbox's design and the relay (ingestion ADRs 0012 and 0028).

- **At-least-once.** The relay publishes a batch and only then marks it sent, in one
  transaction, so a relay that crashes in between, or fails half way through a batch,
  sends rows again. The consumer must be idempotent (principle 7).
- **No global ordering.** `outbox_id` is assigned at insert, not at commit, so
  under concurrency a lower id can commit after a higher one and be published
  later. Ingestion ADR 0012 says so and tells 4.3 not to assume an order.
- **No loss before the stream.** A committed document always has its row; a
  rolled-back one never does.
- **Loss is possible after it.** Both streams are trimmed at about 100,000 entries
  (`MAXLEN ~ 100000`, ingestion ADR 0029 and retrieval ADR 0013), read or not, so a
  consumer that is off for too long misses the oldest.
- **Arbitrary delay.** The relay publishes later: a Cloudflare Worker starts it every
  30 minutes, with GitHub's schedule as a fallback (ingestion ADR 0027). That is why
  `occurred_at` is the instant of ingestion, not of publication (ingestion ADR 0009).
  The same Worker starts retrieval's consumer ten minutes later (retrieval ADR 0011).

### What a consumer can rely on to recognise a repeat

`document_id` identifies the document. **`content_hash` alone does not**:
deduplication in ingestion is scoped to a collection and excludes failed
documents (the partial unique index is `WHERE status <> 'failed'`, ingestion ADR
0012). The same content can be stored twice in two collections, and twice in one
collection if the first attempt failed. Each time with a new `document_id`.

---

## 3. Questions Phase 3 has to answer

**All answered**, by [ADR 0007](adr/0007-the-documentingested-contract.md) and, for how
changes roll out, [ADR 0008](adr/0008-versioning-and-compatibility.md).

| Question | Answer |
|---|---|
| 1. Where the version travels, and what is a breaking change | `schema_version` inside the payload. Adding an optional field or a `doc_type` value is compatible |
| 2. The shape of a stream entry | Two fields, `event_type` and `payload` |
| 3. The stream's name | One stream per direction: `documents.events`, and `documents.indexing` for the reports |
| 4. `event_type` and version, inside or outside | `event_type` outside, version inside |
| 5. The timestamp format | RFC 3339, always UTC. **The fraction is absent when the microseconds are zero**, so use a parser, not a fixed pattern |
| 6. Field names | The ingestion domain's, unchanged |
| 7. Who validates | Both: the producer before the outbox, the consumer after reading |

These answers were free to choose until ingestion's relay shipped. **They no longer
are**: each change now alters something already published.

---

## 4. Gaps: contracts the design implies and nobody has drawn

Found while reading ingestion for this inventory. **Both are closed.**

### 4.1 The consumer cannot fetch the content

**The gap.** The event leaves the bytes out, and no endpoint returned them.

**Closed.** [ADR 0010](adr/0010-how-retrieval-reads-a-documents-content.md) decided
it, and ingestion built the route in its pull request #80:
`GET /documents/{document_id}/content` returns the stored bytes as
`application/octet-stream`. Retrieval's consumer calls it and checks the SHA-256 of
the body against `content_hash`. The event did not change.

### 4.2 Nothing reports indexing back

**The gap.** A document's status is `pending → processing → indexed | failed`
(`domain/document.py`), and nothing told ingestion how indexing had ended, so every
document stayed `pending`.

**Closed.** [ADR 0011](adr/0011-how-indexing-is-reported-back-to-ingestion.md) decided
how and [ADR 0012](adr/0012-indexing-is-reported-as-two-events.md) defined the events:

| Event | Payload | Published when |
|---|---|---|
| `DocumentIndexed` | `schema_version`, `document_id` | The document is searchable, or already was |
| `DocumentIndexingFailed` | `schema_version`, `document_id`, `reason` | Trying again would not help |

- **`reason` is an open string**, `^[a-z_]+$`. Retrieval writes `content_not_found`,
  `hash_mismatch`, `not_text` or `empty_document` (its `stream_consumer.py`).
- **A temporary failure is not reported.** The `DocumentIngested` entry stays pending
  and is delivered again.
- **Retrieval has no outbox.** It acknowledges `DocumentIngested` only after
  publishing the report, so a report can repeat. In ingestion the first report wins
  (its ADR 0032).
- **`processing` is passed through and never stored**, so a status is `pending`,
  `indexed` or `failed`.

**Seen working on 2026-12-30.** Ingestion's runs of that day recorded 42 reports,
none in conflict or undecodable: 3, then 34 (run 52740145975), then 5 (run
52761523280).
