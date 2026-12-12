# 10. How the retrieval service reads a document's content

- **Status:** Accepted
- **Last revised:** 2026-12-12

## Context

`DocumentIngested` announces a document and leaves its bytes out on purpose
(contracts ADR 0004, `docs/EVENT-INVENTORY.md` §1.5). Its docstring says a consumer
fetches the bytes by `document_id`, and today nothing can serve them: `GET
/documents/{document_id}` returns the id, the collection, the status and the
ingestion instant, no content, and the only copy of the bytes is `documents.content`
in ingestion's PostgreSQL. This is the first of the two gaps `docs/EVENT-INVENTORY.md`
§4 names (§4.1). Retrieval cannot consume anything until it is closed, and a boundary
between two services is an ADR trigger (`docs/COLLABORATION.md` §8).

`docs/proposals/content-fetch.md` compared five ways and recommended one. Carlos
accepted its recommendation on 2026-12-12, with the sub-decisions below. This record
writes the decision down; the proposal keeps the full comparison and its evidence.

## Options considered

- **A. A read endpoint on ingestion's HTTP API.** Chosen.
- **B. The content inside the event.** Rejected. It turns the stream into a content
  store (contracts ADR 0004). The stream is bounded by count, and one event could be
  6.7 MiB of base64, so the bound would have to be redone around bytes. It also
  duplicates `documents.content` inside a database capped at 0.5 GB, and makes every
  outbox read and every `XADD` move megabytes. A "content inline below a size"
  variant means two code paths and a threshold that is a guess.
- **C. A shared object store.** Rejected. The document row and the object become two
  writes to two systems that no transaction spans, which is the failure the outbox
  exists to prevent (ingestion ADR 0012 rejected object storage for that reason, and
  the corpus has not changed). It also adds a hosted dependency and a credential in
  both services.
- **D. Retrieval reads ingestion's database directly.** Rejected. The `documents`
  table is ingestion's private storage; reading it makes every migration a breaking
  change to a contract nobody wrote down and defeats independent deployment
  (contracts ADR 0002). A SQL view as the interface keeps the shared database, the
  credential and the migration schedule.
- **E. A URL or token in the event.** Rejected. A plain URL bakes a host into events
  that outlive deployments and makes the consumer fetch whatever an event names. A
  signed token would be minted when the row is written (the relay does not shape
  payloads), so it would expire before an event delayed by an outage is read.
- **A JSON body with the content in base64**, instead of raw bytes. Rejected: a third
  more bytes, a response model that would have to live somewhere, and a decode step.
- **A shared-secret header now.** Rejected: it protects only the read while the write
  stays open, adds a secret to two services, and is replaced by Phase 13.

## Decision

**Ingestion serves the bytes at `GET /documents/{document_id}/content`.** Retrieval
builds the URL from a configured base URL and the event's `document_id`, never from
anything the event names, and checks the SHA-256 of what it received against the
event's `content_hash`.

1. **The response is the raw bytes.** `200`, `Content-Type:
   application/octet-stream`, the stored bytes as the body, no JSON and no base64.
   `document_id` is a `UUID` path parameter, so a malformed id is the existing `422
   invalid_request`; an unknown one is the existing `404 document_not_found`. No new
   refusal code. **No metadata in the response**: the event already carries it, and
   two sources for one fact can disagree. Ingestion stores no media type or encoding,
   so `application/octet-stream` is the only honest type, and interpreting the bytes
   is retrieval's concern.
2. **The status does not gate the read.** Any stored document's content is readable
   whatever its `status`. A document is never updated after it is stored, so two reads
   of one `document_id` return the same bytes, which is what makes repeating the
   fetch safe under at-least-once delivery. The read changes nothing.
3. **No authentication now.** The route is as open as the rest of the API until
   Phase 13. This is recorded as a cost below, not as a property.
4. **The route's contract lives in this record, and its OpenAPI lives in ingestion.**
   There is **no constant, model or schema for it in `rag_contracts`**, **no change
   to any event schema** and **no contracts release**. `DocumentIngested` keeps its
   five fields and `schema_version` 1, and ingestion does not move its pin.
5. **Retrieval's failure handling is a recommendation to Phase 9, not decided
   here.** Retry and error handling is retrieval's to decide (`docs/COLLABORATION.md`
   §4). What the failure modes imply:
   - retry with backoff on a timeout, a connection failure or a `5xx`, since the
     first request after an idle period can take close to a minute;
   - `404 document_not_found` is permanent: acknowledge it and log it with the
     `document_id`;
   - a body whose SHA-256 differs from `content_hash` is a non-retryable error;
   - do not acknowledge the stream entry until the document is indexed;
   - on redelivery, check whether the `document_id` is already indexed before
     fetching again.

## Consequences

**Positive: nothing about the event, the broker or the outbox moves**, and the bytes
stay under the one transaction the architecture protects. No second system, no second
copy, no hidden contract, no secret on the wire.

**Negative: retrieval now depends on ingestion being awake.** Render's free web
service sleeps after 15 idle minutes and takes up to about a minute to wake (Neon
suspends after 5). The relay does not wake it, because it talks to PostgreSQL and
Redis and never to the API. This is the coupling `ARCHITECTURE.md` §2 removes from the
write path, moved to a read path that can wait, and it is accepted on purpose.

**Negative: a second public, unauthenticated route until Phase 13.** Anyone who knows
a `document_id` can read the document. The id is a random UUID minted by ingestion and
the corpus is public documentation, but anyone may also submit anything, and the route
offers anyone a way to spend bandwidth on a free plan (limits unresearched). A
shared-secret header would be the first credential of a new shape, which is when
ingestion ADR 0022 says its secret scanner must be revisited.

**Negative: ingestion needs a new route, a use case and a read on its document
repository port.** That is a port change, which still needs Carlos's approval in
ingestion's own proposal. This record does not approve it, and no code follows from
it here.

**Negative: only half of the interface is versioned.** Event schemas live in one place
(principle 6) and have a compatibility policy (ADR 0008). This route's behaviour, that
the bytes hash to `content_hash`, has no equivalent guard. It relies on a test in
ingestion asserting exactly that and on retrieval's check at runtime.

**Negative: retrieval's repository contradicts this decision today.**
`docs/proposals/toolchain-scaffold.md` in `devtools-rag-retrieval` says retrieval must
not call ingestion's HTTP API. It has to be corrected in a retrieval pull request. That
repository is not edited here.

**Stale snapshots, corrected later.** `docs/INGESTION-AT-A-GLANCE.md` §3.1 and
`docs/EVENT-INVENTORY.md` §4.1 describe ingestion without the route and stay true until
ingestion ships it. They are corrected in that ingestion pull request, not now.

**Not decided here:** caching of fetched content, streaming or range requests,
authentication and rate limiting (Phase 13), a health endpoint, and any way to
re-announce an event lost to the stream's bound.
