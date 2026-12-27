---
id: 1
type: story
title: A verification deadline retains an unverified candidate
okrs: []
invariants: []
context:
  - docs/design/verification-pending/interface.md
after: []
refined: false
hitl: false
risk: high
---

# A verification deadline retains an unverified candidate

## Description

Specify synthetic-only primitives for a typed verification result and a durable pending record. External result production, admission authority and live activation remain unbound.

## Requirements

- **REQ-01:** WHEN a bound fixture reports a deadline, the engine shall retain verification as pending.
- **REQ-02:** WHEN recording pending verification, the engine shall retain the exact request and candidate identities.
- **REQ-03:** WHEN replaying the same request, the engine shall preserve its existing pending operation identity.
- **REQ-04:** WHEN an unrelated command returns the configured environment-fault code, the engine shall preserve its existing environment-fault classification.
- **REQ-05:** IF a pending-state write fails, THEN the engine shall expose the specific persistence failure.
- **REQ-06:** IF result identities mismatch the active request, THEN the engine shall refuse the result.
- **REQ-07:** WHILE a prerequisite remains pending, the dispatcher shall exclude its dependent tickets.
- **REQ-08:** IF producer authority is unavailable, THEN the engine shall keep verification pending.
- **REQ-09:** WHEN updating a pending record, the writer shall revalidate its expected revision under the existing run lock.
- **REQ-10:** IF a record is missing, corrupt or concurrently changed, THEN the writer shall refuse the transition.
- **REQ-11:** IF external effects remain uncertain, THEN the engine shall retain the pending operation.
- **REQ-12:** WHEN a fixture supplies matching evidence, the matcher shall report identity agreement without granting acceptance.
- **REQ-13:** WHEN the engine records a deadline, the engine shall preserve the candidate's existing commits.
- **REQ-14:** IF a supported typed input connection is unavailable, THEN implementation shall remain gated on the named missing connection.

## Invariants & Boundaries

This is one tooling capability. Synthetic matching and local persistence do not authenticate an external producer or create admission authority.

Preserve existing verifier defaults, command exit codes, tests, attempt budgets, ticket limits and checkpoint identities. A pending result cannot mean PASS, done, confirmation or permission to start another ticket.

No live result producer, network transport, trust store, scheduler, policy activation, alternative ticket writer or source finalization change belongs to this scope. Fixtures use existing scripted adapters and temporary repositories. No dependency installation is required by the proposal.

## Verification

All cases are proposed; no implementation or fixture execution is claimed.

| Case | Requirements | Input | Observable result |
|---|---|---|---|
| Bound deadline | REQ-01, REQ-02, REQ-13 | Exact fixture request/candidate; deadline | Reloaded pending identity; original commits retained; no acceptance |
| Missing authority | REQ-08, REQ-12 | Matching fixture evidence; external authority absent | Identity match may be reported; verification remains pending |
| Wrong binding | REQ-06 | Wrong run, request, candidate, invocation or generation | Result refused; prior pending state retained; no repair debit |
| Persistence failure | REQ-05 | Failed lock, state save or journal append | Specific visible failure; no completed-park claim |
| Restart boundaries | REQ-03, REQ-09, REQ-10 | Restart before/after each local write | Same operation reconciled; conflicting revision refused |
| Uncertain effect | REQ-11 | An earlier operation may still affect the target | Pending retained; no successor released |
| Generic fault | REQ-04 | Ordinary configured exit code without typed input | Existing environment-fault path |
| Dependent selection | REQ-07 | Pending prerequisite and separate eligible fixture ticket | Dependent excluded; existing scheduler limits unchanged |
| Unsupported connection | REQ-14 | No supported engine input provider | Exact missing method/producer named; no invented live binding |

Verify the real fixture path across result matching, locked state persistence, journal readback and restart. Preserve every existing test. Before source changes, commit and push synthetic failing tests separately and observe their intended failures. Run affected suites after the fix; retain execution evidence outside the source repository.

## References

- interface contract — [Typed pending interface](../interface.md)
- source baseline — [bmad-loop main](https://github.com/KCJMP23/bmad-loop/tree/1bb0c431bc7ce9d629a757ec05f52d44dc3cb29c)

## Notes

- Risk: high because false acceptance could release an unverified candidate.
- Decision: this specification covers synthetic primitives only; an independent scope review precedes implementation.
- Additional check: interrupt each local persistence boundary and verify that restart cannot turn uncertainty into acceptance.

## Reuse

Reuse the MIT-licensed engine's verifier outcomes, run journal, state lock, sole ticket writer and existing test fixtures. Another orchestration framework or state store would duplicate these boundaries without supplying external authority.

## Integration seams

The [interface contract](../interface.md) names both source sides and proposed crossing cases. Every crossing remains NOT VERIFIED until executed against an approved implementation.
