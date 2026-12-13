---
name: new-adr
description: Record an architecture decision for devtools-rag-contracts. Use whenever an approved decision is expensive to reverse and system-wide — a service boundary, a broker or storage choice, the corpus, a new event, a breaking change to an event, the versioning or release policy — or when an existing ADR has stopped matching reality. Decides whether a record is needed, whether it belongs here or in a service repository, whether to correct one in place, and delegates the draft to the adr-writer subagent.
---

# Recording a decision

## 1. Does it need an ADR at all?

Write one when the decision is expensive to reverse (`docs/COLLABORATION.md`
section 8): choosing a technology, choosing between two architectural
approaches, defining a boundary between services, defining an event contract.

In this repository two triggers are automatic (`CLAUDE.md`, "Rules specific to
this repository"): **every new event gets an ADR, and so does every breaking
change to an existing one.** A change to the versioning or release policy
(ADR 0008, ADR 0009) is the same kind of decision.

A decision that one commit can undo does not need one. Say so, and record the
reasoning in the pull request's "Decisions made" section instead.

## 2. Here, or in a service repository?

**System-wide decisions belong here, in `docs/adr/`**: anything both the
ingestion and the retrieval service must obey, above all what crosses the wire
between them. A decision only one service has to honour belongs in that
service's own `docs/adr/`, with its own numbering. Ingestion's ADRs are not
numbered with these: "ADR 0014" without a repository name is ambiguous, so
always name the repository when citing another one. If the decision is a
service's alone, stop and say so.

## 3. New record, or a correction?

Records are corrected in place, never superseded (`docs/COLLABORATION.md`
section 8, ADR 0001). If the decision changes or contradicts an existing record,
edit that record and update its `Last revised` date. Search first:
`grep -ril "<topic>" docs/adr/`. Also check the list of ADRs in `CLAUDE.md`
("Read first", item 3) and keep it current when a record is added.

## 4. Has Carlos approved the decision itself?

The ADR records a decision. It does not make one. If the approval, the rejected
alternatives and the reason for rejecting them are not in the conversation,
propose first (`docs/COLLABORATION.md` section 3) and stop. For an event schema,
the approval of `COLLABORATION.md` section 4 is explicit and per change.

## 5. Delegate the draft

Hand it to the `adr-writer` subagent with:
- the decision, in one sentence;
- every option considered, and why each rejected one was rejected;
- the costs Carlos accepted;
- where the facts came from, and which of them are guesses;
- which consumers the decision touches (ingestion, retrieval, or both);
- for an event: whether it is a new event, a compatible change or a breaking
  one under ADR 0008, and therefore whether it needs a `schema_version` bump,
  a consumers-first rollout and a release under ADR 0009;
- the existing ADR to correct, if any.

The draft touches `docs/adr/` only. No file under `src/` changes with it: the
schema code, its tests and any release are separate, approved steps.

## 6. Check what comes back

Before showing it to Carlos, confirm that it has at least one rejected option
with its reason, at least one real downside, the next sequential number, that it
is in English, and that it names the consumers it affects. Then run
`uv run ruff format --check .`, which reads fenced Python in `docs/` too
(ADR 0006), and add the record to the list in `CLAUDE.md`.
