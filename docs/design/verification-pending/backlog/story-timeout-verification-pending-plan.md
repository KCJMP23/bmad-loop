---
title: Synthetic pending-verification primitives
type: feature
ticket: '1'
created: '2026-12-27'
status: draft
baseline_revision: '1bb0c431bc7ce9d629a757ec05f52d44dc3cb29c'
route: full
route_source: auto
risk: high
review: ''
review_source: ''
lenses_ran: []
review_loop_iteration: 0
followup_review_recommended: false
context:
  - docs/design/verification-pending/backlog/story-timeout-verification-pending.md
  - docs/design/verification-pending/interface.md
warnings:
  - scope-review-required
  - typed-provider-unbound
deferred: []
---

<intent-contract>

## Intent

**Traces:** REQ-01, REQ-02, REQ-03, REQ-04, REQ-05, REQ-06, REQ-07, REQ-08, REQ-09, REQ-10, REQ-11, REQ-12, REQ-13, REQ-14.

**Problem:** The engine has no typed pending-verification input or durable request/candidate record. Ordinary command exits cannot establish cloud result identity.

**Approach:** Review a synthetic fixture interface and a conditional local pending writer using existing outcomes, run-state storage and locking. Leave external production and authority unbound.

## Boundaries & Constraints

**Always:** Pending remains nonaccepting. Preserve ordinary environment faults, existing tests, checkpoint identities, limits and sole ticket writes. Retain uncertainty across restart.

**Never:** Add live transport, authority, policy activation, a second store, source finalization changes, installation, acceptance or another story. Fixture matching cannot certify external tests.

## I/O & Edge-Case Matrix

| IDs | Scenario | Input | Output | Failure handling |
|---|---|---|---|---|
| REQ-01,02,13 | Deadline | Exact fixture binding | Reloadable pending candidate/request; commits unchanged | Never success parking |
| REQ-06,08,12 | Evidence match | Exact, wrong, malformed or unavailable observation | Match classification only; missing authority stays pending | No repair debit or acceptance |
| REQ-03,09,10 | Replay/race | Same operation, stale revision or changed payload | Idempotent same operation; conflicting transition refused | Retain pending intent |
| REQ-05,11 | Write/uncertain effect | Failed save/append/mark or unresolved predecessor | Specific visible failure; no successor | Preserve existing state/evidence |
| REQ-04,07 | Compatibility | Untyped configured fault; pending prerequisite | Existing escalation; dependent excluded | Existing limits retained |
| REQ-14 | Unsupported input | No supported typed provider | Named missing connection | Stop at plan |

</intent-contract>

## Code Map

- `src/bmad_loop/verify.py`: ordinary command capture/classifier; no typed provider input.
- `src/bmad_loop/model.py`: immutable outcomes and task/run serialization; proposed typed values and optional pending record.
- `src/bmad_loop/journal.py`: `state_lock`, `load_state`, `save_state`, `Journal.append` and `entries`; proposed conditional same-run writer.
- `src/bmad_loop/engine.py`: `_verify_commands_with_results`, `_escalate_outcome`, `_save`; input connection and stale-snapshot hazards.
- `src/bmad_loop/tickets_engine.py`, `tickettree.py`, `tickets_source.py`: existing sole mark, terminal commit path and dependent selection.
- `tests/test_verify.py`, `test_model.py`, `test_journal.py`, `test_engine.py`, `test_tickets_engine.py`, `test_tickettree.py`: existing unit/seam fixtures.

## Tasks & Acceptance

**Execution:**
- [ ] `docs/design/verification-pending/interface.md` and this plan: obtain independent scope review before implementation.
- [ ] `tests/test_verify.py`, `tests/test_model.py`, `tests/test_journal.py`: add synthetic matcher, serialization and locked persistence cases; push tests separately; observe intended failures.
- [ ] `tests/test_engine.py`, `tests/test_tickets_engine.py`, `tests/test_tickettree.py`: add scripted-adapter, real temporary-tree and restart crossings without a live CLI or network.
- [ ] `src/bmad_loop/model.py`, `src/bmad_loop/verify.py`: implement only reviewed typed values/matching; preserve ordinary command defaults.
- [ ] `src/bmad_loop/journal.py`: implement the approved conditional pending transition using existing storage and lock; expose specific faults.
- [ ] `src/bmad_loop/engine.py`: connect only an identified supported synthetic boundary. If none exists, stop before source changes.
- [ ] `src/bmad_loop/tickets_engine.py`: use the existing sole writer only if the reviewed synthetic crossing supports a non-success blocked mark.
- [ ] Affected tests and generic documentation: verify, perform required ablations, retain evidence outside the repository, then request exact independent code review.

**Acceptance Criteria:**
- WHEN external authority remains unbound, the engine shall retain pending state for every matching fixture outcome.
- IF persistence fails, THEN the operator shall receive the specific failure without a completed-park claim.
- WHEN the approved fixtures restart, the engine shall retain the same candidate and pending operation.

## Implementation Notes

## Plan Change Log

## Review Triage Log

## Design Notes

The proposed values and local transaction are defined in [the interface](../interface.md). They are not installed symbols. Fixture production belongs only in tests. No stdout or workspace document becomes trusted evidence.

The missing connection is the engine-owned typed producer input to `Engine._verify_commands_with_results`; its current result is ordinary `CommandResult` data. Neither the immutable `VerifyCommandRecords` nor the observational `post_dev_verify` hook supplies it. Scope review must identify a supported connection before implementation. An external producer and admission authority remain unbound even if a synthetic connection is found.

Do not use `_park_awaiting_operator`, `_terminal_plan_write` or committed operator records to manufacture a verified park. Local state, journal and ticket marks are separate writes. Existing per-run locking does not prove shared authority or external-effect isolation.

## Verification

After scope approval, push the failing-test commit before changing source. Run the new selections first, with collection/setup success and intended assertion failures. After the fix, run:

```sh
python -B -m pytest -q tests/test_verify.py tests/test_model.py tests/test_journal.py tests/test_engine.py tests/test_tickets_engine.py tests/test_tickettree.py tests/test_operatoractions.py tests/test_portability_guard.py
```

Use only an existing interpreter/environment and temporary fixture repositories. Add a live guard ablation for each new refusal assertion, restore the guard and rerun. Keep every existing expectation. Run available formatting/type checks without installing tools; report unavailable gates explicitly. No runtime check has run for this draft.

## Reuse

Reuse the pinned MIT engine's classifier, outcomes, same-run lock/save, event storage, sole ticket writer and fixture factories. Reject an additional framework, registry or state store because it supplies no missing authority.

## Integration seams

[The crossing table](../interface.md#required-fixture-crossings) names both sides and observable results. Matcher-to-persistence, state-to-journal/restart and pending-to-real-ticket-write crossings require actual readback. Mock-only coverage cannot establish them. All crossings remain NOT VERIFIED.

## Review prerequisite

This draft is ready for independent scope inspection, not development. Build Auto execution on this distinct plan is gated on that exact review and the supported-input finding. No live producer, authority or activation is admitted by a planning verdict.
