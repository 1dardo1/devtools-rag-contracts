# System overview

For a reader who knows nothing about the project. It says what the system does, how
a document and a question travel through it, and what each outside service is for.
Checked against the three repositories and the public services on 2026-12-31.
Decisions are linked, not repeated.

## What it does

You ask a question about a developer library in plain language, and the system
answers from that library's documentation, with links to the pages it used. This
technique is called retrieval-augmented generation (RAG): find the relevant
passages first, then have a language model write an answer from those passages only.

The corpus is documentation for the project's own tools. On 2026-12-30 the index
holds 39 pages about FastAPI, Pydantic, `uv`, Redis and pytest. Qdrant's pages are
left out because no licence for them was found
([retrieval ADR 0016][r16]). `GET /corpus` on the retrieval service gives the
current list.

It is a portfolio project on free plans only.

## The three repositories

| Repository | What it is | Where it runs |
|---|---|---|
| [`devtools-rag-ingestion`](https://github.com/1dardo1/devtools-rag-ingestion) | The write path: accepts documents, stores them, announces them. Knows nothing about AI | <https://devtools-rag-ingestion.onrender.com> |
| [`devtools-rag-retrieval`](https://github.com/1dardo1/devtools-rag-retrieval) | The read path: indexes documents and answers questions | <https://devtools-rag-retrieval.onrender.com> |
| `devtools-rag-contracts` (this one) | A Python package with the messages the two services exchange. Not a service | Installed in both, pinned to `v0.4.0` |

The two services never share a database. Why they are split:
[ADR 0002](adr/0002-two-services-and-a-contracts-package.md).

## The journey of a document

```mermaid
sequenceDiagram
    actor W as Writer with the key
    participant I as Ingestion API (Render)
    participant P as PostgreSQL (Neon)
    participant A as Relay workflow (GitHub Actions)
    participant S as Redis streams (Upstash)
    participant C as Consumer workflow (GitHub Actions)
    participant M as bge-m3 (Cloudflare)
    participant Q as Qdrant Cloud

    W->>I: POST the document, with X-API-Key
    I->>P: Document and outbox row, one transaction
    I-->>W: 202, status pending
    A->>P: Read unpublished outbox rows
    A->>S: DocumentIngested on documents.events
    A->>P: Mark the rows published
    C->>S: Read DocumentIngested
    C->>I: GET the document's content
    C->>M: Turn each passage into a vector
    C->>Q: Store passages and vectors
    C->>S: DocumentIndexed on documents.indexing
    A->>S: Read the reports, on a later run
    A->>P: Status becomes indexed or failed
```

1. **Upload.** The writer sends the document to ingestion with an access key
   ([ingestion ADR 0033][i33]). Ingestion checks its rules (size, duplicates, room in
   the collection) and answers `202`: recorded, not yet searchable.
2. **Outbox.** The document and a note announcing it are saved in one database
   transaction, so a stored document always has its announcement
   ([ADR 0003](adr/0003-events-through-a-transactional-outbox.md)).
3. **Relay.** A separate command reads the notes and sends each as a
   `DocumentIngested` event to the Redis stream `documents.events`. A small Cloudflare
   Worker starts it every 30 minutes ([ingestion ADR 0027][i27]). GitHub's own schedule
   is only a fallback, because it skipped most runs. It can also be started by hand.
4. **Consumer.** Retrieval's consumer reads the event and fetches the text from
   ingestion ([ADR 0010](adr/0010-how-retrieval-reads-a-documents-content.md)). It
   splits the text into passages without cutting code examples
   ([retrieval ADR 0009][r09]), turns each passage into a vector (a list of numbers
   that captures its meaning) and stores both in Qdrant. The same Worker starts
   it every 30 minutes, ten minutes after the relay ([retrieval ADR 0011][r11]).
5. **Report.** Retrieval publishes `DocumentIndexed` or `DocumentIndexingFailed` to a
   second stream, `documents.indexing`. The relay workflow's second step reads it and
   updates the document's status
   ([ADR 0011](adr/0011-how-indexing-is-reported-back-to-ingestion.md),
   [ADR 0012](adr/0012-indexing-is-reported-as-two-events.md)).

A message can arrive twice, so both consumers ignore repeats. A temporary failure
leaves the message in the stream's pending list, and the next run tries it again.

## The journey of a question

```mermaid
sequenceDiagram
    actor B as Browser
    participant R as Retrieval API (Render)
    participant M as bge-m3 (Cloudflare)
    participant Q as Qdrant Cloud
    participant L as gemma-4 (Cloudflare)

    B->>R: GET / (the page)
    B->>R: POST /query, with X-API-Key
    R->>M: Turn the question into a vector
    R->>Q: Search by meaning and by keywords
    R->>L: Rewrite the question as search queries
    R->>M: Turn each query into a vector
    R->>Q: Search again for each
    Q-->>R: The best passages, five at most
    R->>L: Question and passages
    L-->>R: Answer
    R-->>B: Answer and its source links
```

1. **Ask.** The page at `/` sends the question with an access key. The service limits
   how many questions it accepts per minute and per day, to protect the free
   allowance ([retrieval ADR 0014][r14]).
2. **Search.** The question becomes a vector with the same model as the passages.
   Qdrant searches twice, by meaning and by keywords, and merges the two lists
   ([retrieval ADR 0012][r12]). The same is done for up to two search queries that the
   language model writes from the question, to correct its spelling and separate the
   things it asks ([retrieval ADR 0018][r18]).
3. **Answer.** Up to five passages go to the language model, which is told to answer
   only from them. If nothing is found, it is not asked to answer and the reply says that
   the corpus does not cover the question.
4. **Sources.** The links come from the stored metadata, never from the model's text.

A visitor can also upload a document of their own and ask about it. That never goes
through ingestion or Qdrant: its text goes to Cloudflare, and the service keeps it in
memory until 00:00 UTC at the latest ([retrieval ADR 0017][r17]).

## What each external service does

Free-plan limits are those the linked record gives. Providers change them.

| Service | What it does here | Free-plan limit | Decided in |
|---|---|---|---|
| Render | Runs the two web APIs | Sleeps after 15 idle minutes; 750 hours a month per workspace; 512 MB of memory | [ingestion 0025][i25], [retrieval 0011][r11] |
| Neon | Ingestion's PostgreSQL | 100 compute hours a month; suspends after 5 idle minutes; storage 1 GB ([ingestion 0027][i27]) | [ingestion 0025][i25] |
| Upstash Redis | The two event streams | 250 MB; 500,000 commands a month; deleted after about 30 idle days | [0004](adr/0004-redis-streams-as-the-broker.md), [ingestion 0027][i27] |
| Qdrant Cloud | The search index | Suspended after a week without use; deleted if not reactivated within four weeks | [retrieval 0008][r08] |
| Cloudflare Workers AI | The two AI models | 10,000 neurons a day, shared by indexing, questions and evaluation | [retrieval 0006][r06], [retrieval 0007][r07] |
| GitHub Actions | Tests, and every background job | Free for public repositories; schedules not guaranteed, and disabled after 60 days without activity | [ingestion 0027][i27], [retrieval 0011][r11] |

### Render

- **How it works.** It builds each repository's `Dockerfile` and serves it at a public
  HTTPS address. A commit on `main` is deployed once its checks pass.
- **Why it is needed.** The APIs have to run somewhere reachable. A sleeping service
  takes up to about a minute to answer its first request.

### Neon

- **How it works.** A hosted PostgreSQL that switches its compute off when idle and
  wakes on the next connection.
- **Why it is needed.** It is the permanent record: collections, documents with their
  content, and the outbox. Only ingestion can reach it.

### Upstash Redis

- **How it works.** A Redis stream is an ordered log. Each consumer group remembers
  what it has read and what it has not yet confirmed.
- **Why it is needed.** Ingestion can accept documents while retrieval is asleep or
  broken. Each stream keeps about its last 100,000 entries, so a
  consumer that is off for too long loses the oldest ([ingestion ADR 0029][i29]).

### Qdrant Cloud

- **How it works.** A database for vectors: given one, it returns the stored vectors
  closest to it. It also does the keyword search.
- **Why it is needed.** It finds the passages that match a question. A lost
  index has to be rebuilt, which means embedding every document again.

### Cloudflare Workers AI

- **How it works.** It runs AI models behind an HTTP API and charges each call in
  "neurons", its unit of work. On the free plan a call over the allowance is refused
  instead of billed, and the allowance renews at 00:00 UTC.
- **Why it is needed.** `bge-m3` turns text into vectors, for English and Spanish, and
  `gemma-4-26b-a4b-it` rewrites the questions and writes the answers.

### GitHub Actions

- **How it works.** It runs a repository's workflows on temporary machines, on a push,
  on a schedule, by hand or when another program asks.
- **Why it is needed.** Render's free plan has no background processes, so these jobs
  run here: the relay and the consumer, started by the Cloudflare Worker; a daily check
  on a schedule; the corpus loader, the evaluation, the database migration and this package's
  [release](adr/0009-releases-are-made-by-a-workflow-a-person-starts.md) by hand. It also
  runs every repository's tests.

## Where to go next

- [Architecture](ARCHITECTURE.md), [the events](EVENT-INVENTORY.md) and
  [the ingestion service](INGESTION-AT-A-GLANCE.md) in detail.
- [Retrieval's README](https://github.com/1dardo1/devtools-rag-retrieval#readme): the
  query API, how to run it, and how good the answers were measured to be.

[i25]: https://github.com/1dardo1/devtools-rag-ingestion/blob/main/docs/adr/0025-the-public-deployment.md
[i27]: https://github.com/1dardo1/devtools-rag-ingestion/blob/main/docs/adr/0027-the-relay-runs-as-a-scheduled-command-and-its-silence-is-measured-by-backlog-age.md
[i29]: https://github.com/1dardo1/devtools-rag-ingestion/blob/main/docs/adr/0029-the-redis-stream-is-bounded-by-an-approximate-count.md
[i33]: https://github.com/1dardo1/devtools-rag-ingestion/blob/main/docs/adr/0033-writes-need-a-key.md
[r06]: https://github.com/1dardo1/devtools-rag-retrieval/blob/main/docs/adr/0006-answers-come-from-gemma-4-on-cloudflare-workers-ai.md
[r07]: https://github.com/1dardo1/devtools-rag-retrieval/blob/main/docs/adr/0007-embeddings-come-from-bge-m3-on-cloudflare-workers-ai.md
[r08]: https://github.com/1dardo1/devtools-rag-retrieval/blob/main/docs/adr/0008-vectors-are-stored-in-a-qdrant-cloud-free-cluster.md
[r09]: https://github.com/1dardo1/devtools-rag-retrieval/blob/main/docs/adr/0009-chunking-follows-the-documents-structure.md
[r11]: https://github.com/1dardo1/devtools-rag-retrieval/blob/main/docs/adr/0011-deploy-on-free-plans-and-drain-the-stream-from-github-actions.md
[r12]: https://github.com/1dardo1/devtools-rag-retrieval/blob/main/docs/adr/0012-one-qdrant-collection-searched-by-meaning-and-by-bm25.md
[r14]: https://github.com/1dardo1/devtools-rag-retrieval/blob/main/docs/adr/0014-the-query-endpoint-is-public-with-limits-and-one-fixed-collection.md
[r16]: https://github.com/1dardo1/devtools-rag-retrieval/blob/main/docs/adr/0016-the-corpus-is-loaded-and-measured-by-programs-outside-the-service.md
[r17]: https://github.com/1dardo1/devtools-rag-retrieval/blob/main/docs/adr/0017-uploaded-documents-live-in-memory-until-midnight.md
[r18]: https://github.com/1dardo1/devtools-rag-retrieval/blob/main/docs/adr/0018-questions-are-rewritten-before-searching.md
