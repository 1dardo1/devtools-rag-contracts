# Ingestion at a glance

**What this is.** A description of the producer as a whole: what the ingestion
service is, what state it is in, and every surface a contracts author or the
retrieval service has to know about. It exists so that nobody working here has to
open the ingestion repository to find out.

**What it is not.** The events themselves. Their payloads, the envelope and the
delivery guarantees are in [`EVENT-INVENTORY.md`](EVENT-INVENTORY.md), and are not
repeated here.

**Snapshot** of [`devtools-rag-ingestion`](https://github.com/1dardo1/devtools-rag-ingestion)
`main` at `d245a55`, 2026-12-31. Paths are relative to that repository's root;
ADR numbers are its own unless stated. If its code changes, this file is wrong
until corrected.

---

## 1. Where it stands

**Built, deployed and in use.** It runs at
<https://devtools-rag-ingestion.onrender.com>.

| Phase | Units | State | Source |
|---|---|---|---|
| 0 Environment | Scaffold, CI | Done | `docs/ROADMAP.md`, ADR 0008 |
| 1 Domain | Value objects, entities, rules, event, ports | Done. `domain/` has zero external imports | `domain/` |
| 2 Use cases | `IngestDocument`, `CreateCollection`, `GetIngestionStatus` | Done, against in-memory fakes | `application/` |
| 3 Event schemas | n/a | Done, in this repository. Ingestion pins `v0.4.0` | `pyproject.toml`, ADR 0026 |
| 4 Infrastructure | PostgreSQL, outbox, relay, HTTP, composition root | Done | ADRs 0013 to 0017, 0027 to 0030 |
| 5 Containers | `Dockerfile`, compose stack | Done. CI builds and starts both | ADRs 0019 to 0021 |
| 6 Quality | Integration tests, coverage, secrets | Done. Floor 99%, branch coverage on | ADRs 0011, 0022, 0024 |
| 7 Deployment | Public URL, README, ADRs | Done on 2026-11-21, which was the gate for the retrieval repository | ADR 0025 |
| 13 Security | Rate limiting, hardening | Not started, except the write key | ADR 0033 |

Added since, outside those phases: the content route (contracts ADR 0010), the
consumer of retrieval's reports (ADR 0032), the write key (ADR 0033) and a daily
watchdog (`docs/runbooks/watchdog.md`).

**Tests:** 580 collected, 462 unit and 118 integration (`pytest --collect-only` at
`e38d3ba`).

---

## 2. The domain the event is derived from

`src/rag_ingestion/domain/`, standard library only.

### 2.1 Value objects

| Type | Holds | Invariant | Source |
|---|---|---|---|
| `DocumentId` | `UUID` | Minted by ingestion with `uuid4()`, never accepted from a client. `parse(str)` raises `InvalidDocumentIdError` | `domain/document_id.py` |
| `CollectionId` | `UUID` | Same shape as `DocumentId`, deliberately a distinct type. `parse` raises `InvalidCollectionIdError` | `domain/collection_id.py` |
| `ContentHash` | `str` | Exactly 64 characters from `0123456789abcdef`. `ContentHash.of(bytes)` is SHA-256 hexdigest. Empty content hashes fine | `domain/content_hash.py` |
| `Metadata` | 4 fields | See below | `domain/metadata.py` |
| `DocType` | `StrEnum` | Closed set of 25 lowercase values (listed in [the inventory, 1.3](EVENT-INVENTORY.md#13-doc_types-25-values)) | `domain/doc_type.py` |
| `DocumentStatus` | `StrEnum` | `pending`, `processing`, `indexed`, `failed` | `domain/document_status.py` |
| `IngestionLimits` | 2 ints | Both must be positive, else `InvalidLimitError` | `domain/limits.py` |

`Metadata` (frozen); a blank optional field is refused, absence is `None`:

| Field | Type | Rule |
|---|---|---|
| `source_library` | `str` | Required. Stripped; blank after stripping raises `MissingMetadataFieldError` |
| `doc_type` | `DocType` | Required |
| `library_version` | `str \| None` | Optional. If present, stripped and non-blank. Free text |
| `source_url` | `str \| None` | Optional. If present, stripped, scheme `http` or `https`, non-empty host, else `InvalidSourceUrlError` |

### 2.2 Entities

**`Document`** (`domain/document.py`), equality and hash on `document_id` only.
Fields: `document_id: DocumentId`, `collection_id: CollectionId`,
`content_hash: ContentHash`, `size_in_bytes: int` (`>= 0`, else
`NegativeDocumentSizeError`), `metadata: Metadata`, `ingested_at: datetime`
(timezone required, else `NaiveTimestampError`; supplied by the `Clock` port),
`status: DocumentStatus = pending`. **It does not hold the content**: the bytes
travel beside it, as the second argument of `DocumentRepository.add`.

Status transitions (`_ALLOWED_TRANSITIONS`), through three methods only:

| From | Allowed to | Method |
|---|---|---|
| `pending` | `processing` | `start_processing()` |
| `processing` | `indexed` or `failed` | `mark_indexed()`, `mark_failed()` |
| `indexed` | nothing (terminal) | |
| `failed` | nothing (terminal) | |

Any other move raises `IllegalStatusTransitionError`. A failed document is
recovered by **submitting the content again**, which creates a new document with
a new `document_id`. It is never revived.

**`RecordIndexingResult` calls all three methods** when retrieval reports a result
(ADR 0032). It goes through `processing` without storing it, so a stored status is
`pending`, `indexed` or `failed`. The first report wins: a later, different one is
logged and changes nothing. See
[inventory 4.2](EVENT-INVENTORY.md#42-nothing-reports-indexing-back).

**`Collection`** (`domain/collection.py`), equality and hash on `collection_id`.
Fields: `collection_id: CollectionId` (minted by `CreateCollection`, never
accepted from a client) and `name: str`. Name rules: surrounding whitespace is
stripped and nothing else is normalised; blank raises
`MissingCollectionNameError`; uniqueness is **exact and case-sensitive**
(`Docs` and `docs` are two collections); no length limit
(`application/create_collection.py`, migration). A collection does not hold its
documents and records no creation time (ADR 0012). Creating one publishes **no
event**: retrieval learns of collections only through the `collection_id` of
documents arriving in them (`application/create_collection.py`).

### 2.3 Limits

`IngestionLimits` defaults (`domain/limits.py`): `max_document_size_in_bytes =
5 * 1024 * 1024` (5 MiB of **decoded** content) and `max_documents_per_collection
= 10_000`. **These are the production values**: `main.py` builds
`IngestDocument` without a `policy`, and `Settings` exposes neither number.

### 2.4 The ingestion rules

`IngestDocument.execute` (`application/ingest_document.py`) runs these in order.
The first failure refuses the document, and nothing has been written yet:

1. The collection must exist (`CollectionRepository.get`), else
   `CollectionNotFoundError`. Then the service computes `ContentHash.of(content)`
   and `len(content)`; a caller never supplies either.
2. **Size:** `size_in_bytes > max_document_size_in_bytes` raises
   `DocumentTooLargeError`. Exactly 5 MiB is accepted.
3. **Count:** `count_in_collection >= max_documents_per_collection` raises
   `CollectionFullError`. **The count includes failed documents**
   (`infrastructure/postgres/document_repository.py`).
4. **Duplicate:** if the collection already holds this `content_hash` in any
   status other than `failed`, `DuplicateDocumentError`. Dedup is **per
   collection**, never service-wide (`domain/ingestion_policy.py`), and failed
   documents are excluded so they can be resubmitted.
5. A `Document` is built with a new `DocumentId`, status `pending`, and
   `ingested_at = clock.now()`, the clock being read **once**.
6. `documents.add(document, content)`, then
   `events.publish(DocumentIngested.about(document))`, on one connection, in one
   transaction committed by the caller (`main.py`, `transaction_per_request`).

The duplicate rule is enforced twice: by the query in step 4 (which gives a
readable domain error) and by the partial unique index in section 4 (which makes
it true under concurrency). The same holds for collection names.

### 2.5 The ports

`domain/ports.py`, all `typing.Protocol`, **all synchronous** (ADR 0007). Those that
store a document and announce it, copied exactly, docstrings removed:

```python
class Clock(Protocol):
    def now(self) -> datetime: ...


class DocumentRepository(Protocol):
    def add(self, document: Document, content: bytes) -> None: ...
    def get(self, document_id: DocumentId) -> Document | None: ...
    def exists_with_content_hash(
        self, collection_id: CollectionId, content_hash: ContentHash
    ) -> bool: ...
    def count_in_collection(self, collection_id: CollectionId) -> int: ...


class CollectionRepository(Protocol):
    def add(self, collection: Collection) -> None: ...
    def get(self, collection_id: CollectionId) -> Collection | None: ...
    def exists_with_name(self, name: str) -> bool: ...


class EventPublisher(Protocol):
    def publish(self, event: DocumentIngested) -> None: ...
```

The others, each narrow because it has one client:

| Port | Used by | Adapter |
|---|---|---|
| `DocumentContentReader` | The content route | `PostgresDocumentContentReader` |
| `EventBacklog` | `GET /outbox/backlog` and the relay | `PostgresEventBacklog` |
| `Outbox` | The relay: claim rows, mark them published | `PostgresOutbox` |
| `EventBroker` | The relay: send one row | `RedisEventBroker` |
| `OutboxRetention` | The outbox cleanup: delete old published rows | `PostgresOutboxRetention` |
| `IndexingResultStream` | The indexing consumer: read reports, acknowledge | `RedisIndexingResultStream` |
| `DocumentStatusRecorder` | The indexing consumer: lock a document, save its status | `PostgresDocumentStatusRecorder` |

Adapters are in `infrastructure/`: psycopg 3 with hand-written SQL, and `redis-py`.
**No PostgreSQL adapter commits** (ADR 0013). `SystemClock` returns
`datetime.now(UTC)`.

---

## 3. The HTTP API

`src/rag_ingestion/api/`. FastAPI, every endpoint declared `def`. The generated
OpenAPI is at `/openapi.json` and the interactive version at `/docs`. Every
request model sets `extra="forbid"`, so an unknown field is a `422`.

### 3.1 Endpoints

| Method and path | Request body | Success | Response body |
|---|---|---|---|
| `POST /collections` (key) | `{"name": str}` | **`201`** | `{"collection_id": uuid}` |
| `POST /collections/{collection_id}/documents` (key) | `{"content": base64 str, "metadata": {...}}` | **`202`** | `{"document_id": uuid}` |
| `GET /documents/{document_id}` | none | **`200`** | `{"document_id", "collection_id", "status", "ingested_at"}` |
| `GET /documents/{document_id}/content` | none | **`200`** | the stored bytes, `application/octet-stream` |
| `GET /outbox/backlog` | none | **`200`** | `{"unpublished", "oldest_unpublished_age_seconds"}` (the age is `null` when nothing waits) |

Source: `api/routes.py`, `api/schemas.py`.

- **(key) means the request needs an `X-API-Key` header** equal to the
  `WRITE_API_KEY` setting, or it answers `401` before opening a database connection.
  Reads need none. **With the setting empty, writes are open** and the service only
  logs a warning when it starts (ADR 0033).

- **`content` is base64 inside JSON** (`Base64Bytes`); UTF-8 strings and
  `multipart/form-data` were rejected (ADR 0015). Over-padding is tolerated.
- **`metadata`** has the four fields of 2.1. `doc_type` is typed `DocType`, and
  path ids are typed `UUID`, so bad values are a FastAPI `422` before domain code.
- **`202`, never `201`, for a document**: recorded, not finished (ADR 0015).
- **The content route returns the bytes as submitted, whatever the document's
  status**: no JSON, no base64, no metadata (contracts ADR 0010). No endpoint
  returns the hash or the size.
- **`ingested_at` is written with `Z`** by Pydantic, e.g.
  `2026-09-13T08:17:34.105557Z` (`README.md`, `tests/unit/api/test_routes.py`),
  and **drops the fraction when the microseconds are zero**
  (`2026-10-28T08:00:00Z`, checked). The event's `occurred_at` also uses `Z`.
  The value is read back from PostgreSQL, so its offset follows the session
  `TimeZone`, which no code sets; the `Z` was observed on `postgres:16` (UTC by
  default), not yet on Neon.
- Responses carry an **`X-Request-Id`** header, minted per request; an inbound one is
  ignored (`api/request_id.py`). Two answers lack it: the body cap's `413` (ADR 0018),
  and an unhandled `500`, such as a failed commit, which is plain text (ADR 0017).

### 3.2 Refusals

**Every refusal answers `{"code": str, "detail": str}`** (`ErrorResponse`),
and every `4xx` in the OpenAPI document declares that shape. `code` is a literal
string, never derived from a class name, because renaming it on the wire is a
breaking change (`api/error_handling.py`). What the framework itself refuses, such as
an unknown route, has no handler there and keeps FastAPI's own shape.

| Status | `code` | Raised by | Endpoint |
|---|---|---|---|
| `401` | `invalid_api_key` | `WriteKeyRefusedError` (`api/write_key.py`) | both `POST` routes |
| `404` | `collection_not_found` | `CollectionNotFoundError` | `POST …/documents` |
| `404` | `document_not_found` | `DocumentNotFoundError` (HTTP layer; the use case returns `None`) | `GET /documents/{id}`, `GET /documents/{id}/content` |
| `409` | `duplicate_collection_name` | `DuplicateCollectionNameError` | `POST /collections` |
| `409` | `duplicate_document` | `DuplicateDocumentError` | `POST …/documents` |
| `409` | `collection_full` | `CollectionFullError` | `POST …/documents` |
| `413` | `document_too_large` | `DocumentTooLargeError` (domain) | `POST …/documents` |
| `413` | `request_too_large` | `BodySizeLimitMiddleware` (transport) | any |
| `422` | `missing_metadata_field` | `MissingMetadataFieldError` | `POST …/documents` |
| `422` | `invalid_source_url` | `InvalidSourceUrlError` | `POST …/documents` |
| `422` | `missing_collection_name` | `MissingCollectionNameError` | `POST /collections` |
| `422` | `invalid_request` | FastAPI's `RequestValidationError`: unknown or missing field, wrong type, unknown `doc_type`, bad base64, malformed path UUID | any |
| `500` | `internal_error` | any `DomainError` not in the table | any |

Sources: `api/error_handling.py`, `api/body_limit.py`. One handler answers
domain errors, the unknown document, the refused key and validation failures. For
`invalid_request`, `detail` names each failing location and why
(`body.metadata.doc_type: Input should be …`) and **never echoes the input**,
which for a document is its content.

### 3.3 Two size caps, not one

| Cap | Value | Measures | Layer | Refusal |
|---|---|---|---|---|
| `max_document_size_in_bytes` | 5 MiB | **Decoded** content bytes | Domain (`domain/limits.py`) | `413 document_too_large` |
| `max_body_bytes` | 7 MiB (7,340,032) | **Request body on the wire** | Transport (`config.py`, `api/body_limit.py`) | `413 request_too_large` |

The wire cap is larger because base64 expands content by a third, so a 5 MiB
document arrives as about 6.7 MiB of JSON. A body whose `Content-Length` exceeds
the cap is refused before it is read. A body without one (chunked) is counted as
it streams and cut off at the cap. The middleware is added last in `build`, so it
runs first. `test_the_body_cap_cannot_refuse_a_document_the_domain_accepts`
fails if the two numbers are ever set so that the wire cap shadows the domain
rule (ADR 0018). **Clients tell the two `413`s apart by `code` only**
(`OPEN-DECISIONS.md` §4.2).

---

## 4. The database schema

One revision, `0001`, in
`src/rag_ingestion/migrations/versions/v0001_create_the_initial_schema.py`. SQL
copied from it, comments removed. Reasons for each choice are in ADR 0012.

```sql
CREATE TABLE collections (
    collection_id uuid PRIMARY KEY,
    name          text NOT NULL,
    CONSTRAINT collections_name_is_not_blank CHECK (name <> ''),
    CONSTRAINT collections_name_is_unique UNIQUE (name)
);

CREATE TABLE documents (
    document_id     uuid        PRIMARY KEY,
    collection_id   uuid        NOT NULL REFERENCES collections (collection_id),
    content_hash    text        NOT NULL,
    content         bytea       NOT NULL,
    size_in_bytes   bigint      NOT NULL,
    status          text        NOT NULL,
    source_library  text        NOT NULL,
    doc_type        text        NOT NULL,
    library_version text,
    source_url      text,
    ingested_at     timestamptz NOT NULL,
    CONSTRAINT documents_content_hash_is_a_sha256_digest
        CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT documents_size_in_bytes_is_not_negative
        CHECK (size_in_bytes >= 0),
    CONSTRAINT documents_size_in_bytes_matches_content
        CHECK (size_in_bytes = octet_length(content)),
    CONSTRAINT documents_status_is_known
        CHECK (status IN ('pending', 'processing', 'indexed', 'failed')),
    CONSTRAINT documents_source_library_is_not_blank
        CHECK (source_library <> ''),
    CONSTRAINT documents_doc_type_is_not_blank
        CHECK (doc_type <> ''),
    CONSTRAINT documents_library_version_is_not_blank
        CHECK (library_version <> ''),
    CONSTRAINT documents_source_url_is_not_blank
        CHECK (source_url <> '')
);

CREATE UNIQUE INDEX documents_live_content_is_unique_per_collection
    ON documents (collection_id, content_hash)
    WHERE status <> 'failed';

CREATE INDEX documents_by_collection ON documents (collection_id);

CREATE TABLE outbox (
    outbox_id    bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_type   text        NOT NULL,
    payload      jsonb       NOT NULL,
    occurred_at  timestamptz NOT NULL,
    published_at timestamptz,
    CONSTRAINT outbox_event_type_is_not_blank CHECK (event_type <> '')
);

CREATE INDEX outbox_unpublished ON outbox (outbox_id) WHERE published_at IS NULL;
```

What a consumer should know about it (ADR 0012):

- **The content is `documents.content`**, `bytea`, beside the record; no
  separate table or object storage.
- **`doc_type` is not constrained** in the database; a misspelled value is
  storable and fails only when read back through `DocType`.
- **No `ON DELETE`** on the foreign key; nothing deletes collections or documents.
- **`outbox` has no foreign key to `documents`** and unpublished rows are never deleted.
  `published_at IS NULL` is the backlog; the relay sets the column. A
  command deletes rows published more than 30 days ago; nothing schedules it (ADR 0031).
- **`outbox_id` orders by insert, not commit**: no global ordering
  ([inventory §2](EVENT-INVENTORY.md#2-delivery-guarantees)). **`jsonb`
  normalises** key order and whitespace.
- `timestamptz` everywhere. Tests and compose pin `postgres:16`. Migrations are
  hand-written and applied with `alembic upgrade head` (ADR 0010).

---

## 5. Configuration and runtime

### 5.1 Environment variables

| Variable | Read by | Required | Default | Meaning |
|---|---|---|---|---|
| `DATABASE_URL` | `Settings`, `migrations/env.py` | Yes | none | Plain libpq URL (`postgresql://…`). **Not** SQLAlchemy's `postgresql+psycopg://`, which `psycopg.connect` rejects; `env.py` adds that prefix for Alembic (ADR 0017) |
| `WRITE_API_KEY` | The API | No | none: writes are open | The key of section 3.1. Printable ASCII, or the service does not start |
| `REDIS_URL` | The relay and the indexing consumer | By those two | none | `redis://` or, with TLS, `rediss://`. The API ignores it |
| `RELAY_BATCH_SIZE` | The relay | No | `100` | Outbox rows sent in one transaction (ADR 0028) |
| `LOG_LEVEL` | `Settings` | No | `INFO` | Any `logging` level name |
| `MAX_BODY_BYTES` | `Settings` | No | `7340032` | The transport cap of section 3.3 |
| `PORT` | Render only | n/a | `8000` in `render.yaml` | Tells Render where the image listens. `Settings` does not read it |

Sources: `config.py`, `.env.example`, `render.yaml`. `Settings` has
`extra="forbid"`. The three secrets, `DATABASE_URL`, `REDIS_URL` and `WRITE_API_KEY`,
live in Render's dashboard or in GitHub Environments, never in the repository
(ADRs 0022, 0025, 0027, 0033).

### 5.2 Process model

- **One API process**: `uvicorn rag_ingestion.main:build --factory --host 0.0.0.0
  --port 8000`, one worker, non-root user, image `python:3.14-slim`
  (`Dockerfile`, ADR 0019).
- **One connection and one transaction per request**: `transaction_per_request`
  in `main.py` connects, commits on success, rolls back on any exception, closes.
  **The commit runs before the response is sent**, so a `201` or `202` is never
  answered for a write that failed to commit (ADR 0017). No pool; no connection until
  a request arrives.
- **The relay is a separate command**, `python -m rag_ingestion.relay`, with `--once`
  (drain the outbox and exit) or `--loop`. Per batch it locks rows, sends each with
  `XADD`, marks them and commits (ADR 0028). It exits 0 when done, 1 if it could not
  send, 2 on bad configuration, and 3 if the oldest waiting event is older than
  `--alarm-after-minutes` (30).
- **The indexing consumer is another**, `python -m rag_ingestion.indexing_consumer
  --once`. It reads `documents.indexing` with the group `ingestion`, applies the
  reports, commits, and only then acknowledges (ADR 0032).
- **Logs**: one JSON object per line on stdout, uvicorn's included (ADR 0016).
- **No health endpoint.** Compose and Render probe `/openapi.json`, which proves
  the process, not the database.

### 5.3 Deployment

| | Choice | Source |
|---|---|---|
| Compute | Render free web service, `runtime: docker`, the repository's `Dockerfile` | `render.yaml` |
| Database | Neon free PostgreSQL, **direct** URL (not the pooled PgBouncer one) | ADR 0025 |
| Region | Frankfurt for both (Render `frankfurt`, Neon AWS `eu-central-1`) | ADR 0025 |
| Broker | Upstash Redis, free plan | ADR 0027 |
| Relay and indexing consumer | `.github/workflows/relay.yml`: two steps of one job, `main` only. A Cloudflare Worker starts it every 30 minutes; GitHub's schedule, `4-59/15 * * * *`, is a fallback | ADRs 0027, 0032 |
| Deploy trigger | A commit on `main`, after its CI checks pass (`autoDeployTrigger: checksPass`) | `render.yaml` |
| Migrations | `.github/workflows/migrate.yml`: `workflow_dispatch` only, `main` only, one at a time, upgrade only. **Never at container start** (ADR 0019) | ADR 0025 |
| Daily check | `.github/workflows/watchdog.yml`: opens an issue if the backlog is old, the relay is silent, the schedules are about to be disabled or the Redis keep-alive failed | `docs/runbooks/watchdog.md` |
| Local stack | `compose.yaml`: `postgres`, a one-shot `migrate`, `app`, `redis`, and `relay` in `--loop` mode | ADR 0021 |

Known costs that reach a consumer:

- **Two cold starts in a row.** Render sleeps the API after 15 idle minutes (up
  to about a minute to wake); Neon suspends after 5. A first request after a
  quiet spell can take close to a minute.
- **The relay's trigger can stop.** It depends on a Cloudflare Worker and a GitHub token
  that expires. GitHub's schedule, the fallback, skips most runs and is disabled after 60
  days without repository activity. `GET
  /outbox/backlog` shows what is waiting.
- **The stream is trimmed at about 100,000 entries**, read or not (ADR 0029).
- **Reads are public**: whoever has a `document_id` can download its content.
- **The health check cannot see a wrong `DATABASE_URL`**: it deploys green and
  fails on the first real request.

---

## 6. Open decisions that touch contracts

| Item | What is open | Why it matters here |
|---|---|---|
| ADR 0031 | How and when the command that deletes old published outbox rows runs | ADR 0008 here removes an old schema class only once no unpublished row carries it. Unpublished rows are never deleted |
| ADR 0029 | The stream's bound rests on estimates | A consumer that is off for longer than the stream holds loses events |
| Health endpoint | Not added; adding one is an API change | Probes depend on `/openapi.json` meanwhile |
| Two `413`s | Whether they should share a status; told apart by `code` | Any client of the HTTP API |
| Phase 13 | Rate limiting and authentication beyond the write key | The content route retrieval calls is public until then |
