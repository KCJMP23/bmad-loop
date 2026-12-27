# Typed pending-verification interface proposal

Status: scope review required. No interface described as proposed below is installed by this document. The baseline is `1bb0c431bc7ce9d629a757ec05f52d44dc3cb29c`.

## Scope

Provide deterministic result matching and durable local pending-state primitives using synthetic fixtures. Leave the real producer, authenticated channel, admission authority and live adapter unbound. Missing or uncertain authority preserves pending state.

This proposal cannot certify external tests, end an external operation, grant a successor operation or accept a ticket. A fixture result is test data. Supplying a dictionary, file, callback or matching hash supplies no authority.

## Existing source and missing connection

| Existing producer | Existing consumer | Available behavior and limit |
|---|---|---|
| `verify.run_verify_commands` in `src/bmad_loop/verify.py` | `Engine._verify_commands_with_results` in `src/bmad_loop/engine.py` | Produces ordinary `CommandResult` records; no typed request/candidate result provider |
| Captured `CommandResult` list | `verify.verify_command_results_outcome` | Classifies observed exits; has no typed-envelope or authority input |
| `VerifyOutcome` in `src/bmad_loop/model.py` | `Engine._escalate_outcome` | Existing escalation; no durable typed pending payload |
| Engine-owned `RunState` | `journal.state_lock`, `load_state`, `save_state` | Reentrant same-run locking and local state persistence; no shared admission transaction |
| Pending-state observation | `Journal.append` and `Journal.entries` | Existing event storage/readback; state and event are separate writes |
| Bound ticket | `TicketTree.mark` in `src/bmad_loop/tickettree.py` | Sole locked ticket-plan writer with readback |

The exact missing capture connection is an engine-owned typed result provider consumed by `Engine._verify_commands_with_results`. The constructor has no such provider parameter. `VerifyCommandRecords` is immutable observation data, and `post_dev_verify` exposes records after classification. Neither is an authenticated result input.

`Engine._park_awaiting_operator` is a verified success/commit path. `TicketsEngine._terminal_plan_write` operates inside that commit window. `operatoractions.record_park` indexes committed operator actions and is not authoritative pending storage. None may be reused to manufacture successful verification.

The local lock/save primitives can support a new conditional pending writer. They do not establish that a supported engine input connection already exists. Before implementation, the independent reader must either identify that supported connection or approve the exact synthetic-only connection below. Otherwise stop at this plan with the missing provider named above. No production provider is inferred from fixture support.

## Proposed typed values

The proposed names describe a contract for review, not existing imports.

`VerificationBinding` is an immutable engine-supplied value containing:

- `schema_version`, fixed to integer `1`;
- `run_id`, canonical `ticket_ref`, `admission_generation` and `operation_id`;
- `candidate_sha`, `request_id` and `verifier_invocation_id`;
- `required_suites_digest` and `expected_pending_revision`.

Identity strings must be nonempty. Candidate identifiers must be full canonical commit identifiers. Booleans cannot substitute for integer versions or revisions. The engine creates a binding before requesting a result; a result cannot choose its own active binding.

`VerificationObservation` contains the same binding identities, a closed `kind` and a reason. Kinds are `DEADLINE`, `PENDING`, `TESTS_FAILED` and `PASSED`. Unknown versions, keys, types or kinds are refused. A reason is diagnostic text and cannot override the kind or binding.

`PendingVerification` retains the original binding, operation revision, cause and local write progress. It is serialized through the existing task/run-state model. It has no acceptance flag and cannot be deserialized as a successful outcome.

`PendingMatch` reports `MATCH`, `MISMATCH` or `UNAVAILABLE`. It reports identity comparison only. Even a matching `PASSED` observation leaves durable verification pending while real producer authority is unbound. A matching failure cannot charge a repair without a separately admitted authoritative consumer.

## Fixture producer and consumer

The fixture producer exists only in tests, beside the existing scripted verifier and mock-adapter helpers. It receives a binding from the test harness and returns one observation or an explicit unavailable result. It makes no network request, invokes no coding CLI and writes no ticket state.

The proposed local matcher receives the expected binding and observation explicitly. It does not discover an observation from stdout, a workspace file or a fabricated receipt path. It compares every binding field, including request and invocation identity for repeated runs of an unchanged candidate.

An explicit synthetic engine fixture may call the proposed local pending writer after a matched deadline. It must not change ordinary `CommandResult` interpretation or install a CLI/policy/registry option. Test injection is not evidence that a production input connection has been bound.

Default external producer and authority are unavailable. A missing provider, missing authority, malformed payload, conflicting observation or uncertain operation cannot return a passing `VerifyOutcome`. An unrelated untyped configured environment-fault exit retains its existing classification.

## Locked local persistence and recovery

Use the existing run-state store rather than a new registry. One same-run transition:

1. Acquire `journal.state_lock` for the exact run directory.
2. Reload the persisted state through the recorded run identity. Require an acceptable recorded identity and supported read/write arm.
3. Revalidate run, ticket, operation, request, candidate and expected pending revision against that persisted state.
4. Persist the nonaccepting intent through `save_state` before an observational event or ticket mark.
5. Append the corresponding journal event with the same operation and revision.
6. Preserve enough progress in state to reconcile an interruption between those separate writes.

`save_state` acquires the run lock internally and can reenter an outer same-run lock. `load_state` does not acquire it. Its legacy identity compatibility arms do not establish the stricter pending transition's identity guarantee. Missing or unacceptable identity, unsupported confinement, corrupt state or lock/save failure refuses the new transition. Existing compatibility behavior elsewhere stays unchanged.

The state record is the durable pending source; an event is supporting evidence. If append succeeds but acknowledgement is interrupted, replay compares that exact operation/revision/payload before appending again. Conflicting records remain pending. A failed append is visible and cannot be reported as a completed park. Do not claim atomicity across state, event and ticket writes.

`Journal.append` does not itself provide a synchronized, durable multi-record transaction. Its reader reports malformed JSON lines with unreadable markers. Unreadable or uncertain history prevents a completed-reconciliation claim. State remains pending even if an event acknowledgement is lost; this proposal grants no exactly-once external-effect or durable-event guarantee.

An exact replay recognizes an already-recorded operation before checking whether its original expected revision is still current. A different payload under that operation is refused. A new transition must match the current revision. The caller must adopt the reloaded state; a subsequent save from a stale engine snapshot must not erase the pending record.

For an eventual ticket mark, retain the same operation in durable state first. Use only `TicketTree.mark` with the already-bound exact plan. A mark or readback failure preserves the pending intent for reconciliation. No plan can be marked done, confirmed or promoted by these primitives. Do not enter either existing success/commit parking method to reach the mark.

No new operation is issued during replay. Retransmitting an operation reuses its identity; an intentional new request for the same candidate has a distinct admitted request/invocation binding. The old observation stays attached to the old request. This proposal supplies no cross-run admission or external-effect fencing.

## Required fixture crossings

| Crossing | Fixture | Required observation |
|---|---|---|
| Fixture producer -> matcher | Exact binding; one changed field at a time; malformed values | Exact comparison or explicit refusal; no acceptance or repair debit |
| Matcher -> local state writer | Bound deadline with unavailable external authority | Durable pending identity; external authority remains unavailable |
| State lock -> reload -> save -> journal | Expected revision and a competing stale update | One conditional transition; stale update refused |
| State/event -> restart | Interrupt before save, after save, after append and before acknowledgement | Same pending operation reconciled; no duplicate successful mark |
| Pending intent -> sole ticket writer | Real temporary ticket tree with mark/readback failures | Blocked only through sole writer; precise failure; pending retained |
| Pending prerequisite -> selector | One dependent and one unrelated fixture ticket | Dependent excluded; unchanged limits; no live second-ticket admission |
| Existing classifier -> engine escalation | Ordinary configured environment-fault exit | Existing environment-fault escalation, no typed park inferred |
| Matching fixture evidence -> missing authority | Both matching PASS and matching failure | Pending retained; no completion or attempt debit |

Read actual state/event and ticket-plan bytes back across each seam. A mock at the persistence or sole-writer boundary does not close that crossing. Preserve the existing fake-tree unit characterizations as additional coverage; use the existing real temporary-tree fixture for the new writer crossing.

## Reuse and delivery limits

Reuse the MIT-licensed pinned engine, its existing journal, state model, ticket writer, scripted adapters and temporary-Git fixtures. A second state store or orchestration dependency would not supply the missing producer or authority and is rejected.

Independent scope review is required before Build Auto implementation. Commit and push synthetic failing tests before source repairs. No tests have been authored or executed for this proposal. Actual test output, local paths and review records remain outside public source documentation.

No dependency installation, live activation, external command adapter, checkpoint-finalization repair or additional story is part of this proposal.
