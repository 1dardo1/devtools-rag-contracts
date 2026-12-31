# 12. Indexing is reported as two events on a stream of their own

- **Status:** Accepted
- **Last revised:** 2026-12-31

## Context

ADR 0011 decided that retrieval reports back to ingestion through a second Redis
stream, and left the wire open. Retrieval's Phase 8 has since defined what indexing
produces: its `IndexOutcome` is a success (`INDEXED`, `ALREADY_INDEXED`), a
permanent failure (`CONTENT_NOT_FOUND`, `HASH_MISMATCH`, `NOT_TEXT`, `EMPTY`), or a
port that raises, which is temporary. Those facts are from
`docs/proposals/indexing-result-events.md`, which Carlos approved on 2026-12-29 and
which holds the full argument.

## Options considered

- **Two events, `DocumentIndexed` and `DocumentIndexingFailed`.** Chosen: one per
  transition ingestion applies. **One `DocumentIndexingFinished` with a `status`**
  was rejected: the reason would be required only for some values, and a third
  status would reach consumers built for two.
- **`document_id`, a version and, on failure, a reason.** Chosen. Rejected:
  `occurred_at` (retrieval's domain has no clock, and ingestion does not store it),
  `collection_id` and `content_hash` (ingestion holds both), `chunk_count` (unknown
  when the document was already indexed) and an event id (see below).
- **A required, open `reason`.** Chosen. Rejected: a closed `Literal`, because a new
  value would make an older consumer refuse the report; no reason, because a
  `failed` document could only be explained from retrieval's logs; free text, which
  is unbounded and can carry internal detail or content.
- **`schema_version` per event, `Literal[1]`, defaulted.** Chosen. Rejected: no
  default, which would be a second rule for one field; one version shared by both
  events, so that a change to one would version the other.
- **One stream for both, `documents.indexing`, bounded at about 100000.** Chosen.
  Rejected: the name `documents.results` (results of what); a stream per event type
  (two groups and two reads per run); a bound of 10000 (reports lost sooner while
  the consumer is off); no bound, or `MINID` by age (the first grows until writes
  fail, the second needs an outage window nobody has stated).
- **The document's status as the consumer's memory.** Chosen. An event id with a
  table of seen ids was rejected: it needs a migration, and two different reports
  for one document would have different ids anyway.
- **Acknowledging an unknown `event_type`.** Chosen. Failing the run was rejected:
  one newer entry would block every report behind it.

## Decision

- `rag_contracts.events` defines the two models, the constants `INDEXED_EVENT_TYPE`,
  `INDEXING_FAILED_EVENT_TYPE` and `RESULT_STREAM_NAME`. The schemas live there and
  are not restated here. An entry has the two fields of ADR 0007, `event_type` and a
  JSON `payload`.
- **Only permanent outcomes are reported.** A temporary failure is not
  acknowledged and is delivered again. `content_not_found` is reported, and
  retrieval treats only the `document_not_found` code as such (ADR 0010), never
  any `404`: `failed` is terminal.
- **The bound, `MAXLEN ~ 100000`, is set by retrieval's publisher** and recorded in
  retrieval ADR 0013. It is not in the package.
- **The consumer's rules.** Delivery is at-least-once and unordered. A report for the
  status already held changes nothing; the first report applied wins and a
  conflicting one is ignored and logged (ADR 0011); a report for an unknown document,
  or of an unknown `event_type`, is acknowledged and logged. Ingestion logs the
  `reason` and does not store it.
- **Under ADR 0008 these are new events: a minor release, `0.4.0`**, made by the
  `Release` workflow (ADR 0009). No existing schema changes, so there is no
  consumers-first rollout. The order is ADR 0011's: release; ingestion moves its pin
  and ships the consumer; retrieval moves its pin and publishes. All three are done.

## Consequences

**Positive.** Small payloads are easy to grow: an optional field with a default is
compatible. Neither side needs a new table.

**Negative: a document can be searchable and `failed`.** A failure is published (a
truncated download gives `hash_mismatch`), retrieval crashes before acknowledging,
and the retry indexes it. Resubmitting that content indexes it twice under two ids.
Accepted as rare; changing it means reopening ADR 0011.

**Negative: a report says little on its own.** It has no timestamp (the stream
entry's id gives the time of appending, which a copied payload loses), and
diagnosis needs both services' logs, joined by `document_id`.

**Negative: an ignored report is not replayed** once the consumer learns its type,
so consumers still upgrade before a new event matters to them.

**Negative: an entry that raises for ever is never reported**, and its document
stays `pending`. Retrieval ADR 0010 sets no limit on the attempts: every run fails
until a person looks.

**Negative: the size of the bound rests on a guess.** At about 200 bytes an entry,
not measured, it is about 20 MB of Upstash's 250 MB, and would nearly fill the 30
MB of the fallback broker, so a switch means recomputing both bounds.

**Negative: a consumer cannot be exhaustive over `reason`.**
