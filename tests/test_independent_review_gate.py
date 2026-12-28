"""Required receipt boundary checks using sandbox repositories and scripted sessions."""

from dataclasses import replace

import pytest
from conftest import dev_effect, git, review_effect, spec_path, write_spec, write_sprint
from test_engine import make_engine

from bmad_loop.adapters.base import SessionResult
from bmad_loop.engine import RunPaused, _session_task_id
from bmad_loop.independent_review import (
    Identity,
    Patch,
    ReviewContract,
    ReviewReceipt,
    RuntimeProof,
    WorkflowPin,
)
from bmad_loop.model import Phase, StoryTask
from bmad_loop.plugins.digest import read_tree


def test_required_mode_without_authority_never_accepts(project):
    write_sprint(project, {"epic-1": "backlog", "1-1-a": "ready-for-dev"})
    engine, _ = make_engine(
        project, [dev_effect(project, "1-1-a"), review_effect(project, "1-1-a", clean=True)]
    )
    engine.independent_review_required = True
    summary = engine.run()
    assert summary.done == 0
    assert "independent review" in engine.state.paused_reason
    assert engine.state.tasks["1-1-a"].phase != Phase.DONE


def test_required_review_prompt_uses_official_skill_and_full_candidate(project):
    engine, _ = make_engine(project, [])
    engine.independent_review_required = True
    candidate = git(project.repo_root, "rev-parse", "HEAD").strip()
    task = StoryTask(story_key="1-1-a", epic=1)
    prompt = engine._review_prompt(task)
    assert "/bmad-code-review" in prompt
    assert candidate in prompt


@pytest.mark.parametrize("boundary", ["_apply_adoption", "_finalize_commit_phase"])
def test_required_resume_and_adoption_refuse_without_authority(project, boundary):
    engine, _ = make_engine(project, [])
    engine.independent_review_required = True
    task = StoryTask(story_key="1-1-a", epic=1, phase=Phase.COMMITTING)
    write_spec(spec_path(project, task.story_key), status="done", baseline="0" * 40)
    task.spec_file = str(spec_path(project, task.story_key))
    engine.state.tasks[task.story_key] = task
    with pytest.raises(RunPaused, match="independent review"):
        getattr(engine, boundary)(task)


class SyntheticIssuer:
    """Test-only producer. No identity claims are read from session output."""

    def __init__(self, contract):
        self.identities = {
            contract.builder_session: Identity("builder", "family-a"),
            contract.reviewer_session: Identity("reviewer", "family-b"),
            "patcher": Identity("patcher", "family-b"),
            "third": Identity("third", "family-c"),
        }
        self.result = ReviewReceipt(
            contract, "PASS", contract.reviewer_session, "bmad-code-review",
            tuple(RuntimeProof(s, contract.candidate, "PASS", 3) for s in contract.suites),
            reviewed_candidate=contract.candidate,
        )
        self.admitted = True

    def identity(self, session):
        return self.identities[session]

    def receipt(self, contract):
        return self.result

    def admit_dispatch(self, contract, session):
        return self.admitted


@pytest.fixture
def admitted(project, tmp_path):
    workflow = tmp_path / "workflow"
    workflow.mkdir()
    (workflow / "skill.md").write_text("synthetic official workflow fixture")
    engine, adapter = make_engine(project, [SessionResult(status="completed")])
    task = StoryTask(story_key="1-1-a", epic=1, phase=Phase.COMMITTING)
    engine.state.tasks[task.story_key] = task
    contract = ReviewContract(
        "source", engine.state.run_id, task.story_key,
        git(project.repo_root, "rev-parse", "HEAD").strip(), "builder",
        _session_task_id(task.story_key, "review", 1, task.generation),
        (WorkflowPin(workflow, read_tree(workflow).digest),), ("unit", "frozen"),
    )
    issuer = SyntheticIssuer(contract)
    engine.independent_review_required = True
    engine.review_authority = issuer
    engine.review_contract = contract
    return engine, adapter, task, contract, issuer


def check(admitted):
    engine, _, task, _, _ = admitted
    engine._required_review_gate(task)


def test_fixture_receipt_allows_only_exact_existing_candidate(admitted):
    engine, _, task, contract, _ = admitted
    engine._finalize_commit_phase(task)
    assert task.phase == Phase.DONE
    assert task.commit_sha == contract.candidate
    assert git(engine.workspace.root, "rev-parse", "HEAD").strip() == contract.candidate


def test_actual_review_adapter_dispatch_uses_official_exact_prompt(admitted):
    engine, adapter, task, contract, _ = admitted
    engine._run_session(task, "review", "ignored caller text", 1)
    assert len(adapter.sessions) == 1
    assert adapter.sessions[0].prompt.startswith("/bmad-code-review")
    assert contract.candidate in adapter.sessions[0].prompt


@pytest.mark.parametrize("case", ["missing", "unknown", "builder", "verdict", "stale",
    "selective", "skipped", "failed", "empty", "session", "workflow", "scope"])
def test_untrusted_or_incomplete_evidence_holds(admitted, case):
    engine, _, _, contract, issuer = admitted
    if case == "missing":
        engine.review_authority = None
    elif case == "unknown":
        issuer.identities.clear()
    elif case == "builder":
        issuer.identities[contract.reviewer_session] = issuer.identities["builder"]
    elif case == "verdict":
        issuer.result = replace(issuer.result, verdict="CHANGES-REQUIRED")
    elif case == "stale":
        issuer.result = replace(issuer.result, contract=replace(contract, candidate="0" * 40))
    elif case == "selective":
        issuer.result = replace(issuer.result, runtime=issuer.result.runtime[:1])
    elif case in ("skipped", "failed", "empty"):
        proof = replace(issuer.result.runtime[0], **{
            "skipped": {"skipped": 1}, "failed": {"failed": 1}, "empty": {"executed": 0}
        }[case])
        issuer.result = replace(issuer.result, runtime=(proof, issuer.result.runtime[1]))
    elif case == "session":
        issuer.result = replace(issuer.result, reviewer_session="unknown")
    elif case == "workflow":
        issuer.result = replace(issuer.result, workflow="other")
    elif case == "scope":
        engine.review_contract = replace(contract, scope="other")
    with pytest.raises(RunPaused, match="independent review"):
        check(admitted)


@pytest.mark.parametrize("change", ["added", "changed", "removed", "dirty", "commit"])
def test_actual_inventory_and_candidate_changes_invalidate_receipt(admitted, change):
    engine, _, _, contract, _ = admitted
    root = contract.workflows[0].root
    if change == "added":
        (root / "extra.md").write_text("extra executable input")
    elif change == "changed":
        (root / "skill.md").write_text("changed")
    elif change == "removed":
        (root / "skill.md").unlink()
    elif change == "dirty":
        (engine.workspace.root / "unexpected.txt").write_text("dirty")
    else:
        git(engine.workspace.root, "commit", "--allow-empty", "-m", "new identity same tree")
    with pytest.raises(RunPaused, match="independent review"):
        check(admitted)


def test_dispatch_admission_failure_never_starts_session(admitted):
    engine, adapter, task, _, issuer = admitted
    issuer.admitted = False
    with pytest.raises(RunPaused, match="dispatch"):
        engine._run_session(task, "review", "review", 1)
    assert adapter.sessions == []


def test_mutating_hook_cannot_publish_previous_receipt(admitted, monkeypatch):
    engine, _, task, _, _ = admitted
    def mutate(*args, **kwargs):
        (engine.workspace.root / "after-hook.txt").write_text("mutation")
    monkeypatch.setattr(engine, "_emit", mutate)
    with pytest.raises(RunPaused, match="dirty"):
        engine._finalize_commit_phase(task)
    assert task.phase != Phase.DONE


@pytest.mark.parametrize("case", ["valid", "missing", "builder", "patcher", "order", "tests"])
def test_ordered_patch_producer_consumer_crossing(admitted, case):
    engine, _, _, contract, issuer = admitted
    previous = contract.candidate
    commits = []
    for n in range(2):
        git(engine.workspace.root, "commit", "--allow-empty", "-m", f"patch {n}")
        commit = git(engine.workspace.root, "rev-parse", "HEAD").strip()
        commits.append(Patch(commit, previous, "patcher"))
        previous = commit
    contract = replace(contract, candidate=previous, patches=tuple(commits),
                       patch_reviewer_session="third")
    engine.review_contract = contract
    issuer.result = replace(issuer.result, contract=contract, verdict="PASS-WITH-PATCHES",
        checked_patches=tuple(p.commit for p in commits), patch_reviewer_session="third",
        runtime=tuple(RuntimeProof(s, previous, "PASS", 4) for s in contract.suites))
    if case == "missing":
        issuer.result = replace(issuer.result, checked_patches=())
    elif case in ("builder", "patcher"):
        issuer.identities["third"] = issuer.identities[case]
    elif case == "order":
        issuer.result = replace(issuer.result, checked_patches=tuple(reversed(issuer.result.checked_patches)))
    elif case == "tests":
        issuer.result = replace(issuer.result, runtime=(RuntimeProof("unit", commits[0].commit, "PASS", 4),))
    if case == "valid":
        check(admitted)
    else:
        with pytest.raises(RunPaused, match="independent review"):
            check(admitted)


def test_composition_does_not_inherit_source_authority(admitted):
    engine, _, task, _, _ = admitted
    with pytest.raises(RunPaused, match="composition authority"):
        engine._required_review_gate(task, scope="composition")


def test_guard_ablation_exposes_absent_authority(admitted, monkeypatch):
    engine, _, task, _, _ = admitted
    engine.review_authority = None
    with pytest.raises(RunPaused):
        engine._finalize_commit_phase(task)
    monkeypatch.setattr(engine, "_required_review_gate", lambda *a, **kw: None)
    engine._finalize_commit_phase(task)
    assert task.phase == Phase.DONE


@pytest.mark.parametrize("boundary", ["_terminal_plan_write", "_land_post_landing_writes", "_apply_adoption"])
def test_ticket_marks_and_adoption_refuse_before_mutation(project_v7, boundary):
    from conftest import FakeTicketTree
    from test_tickets_engine import make_engine as tickets_engine
    tree = FakeTicketTree(project_v7.project)
    engine, _ = tickets_engine(project_v7, tree)
    engine.independent_review_required = True
    task = StoryTask(story_key="1.1", epic=1, phase=Phase.COMMITTING)
    engine.state.tasks[task.story_key] = task
    with pytest.raises(RunPaused, match="independent review"):
        getattr(engine, boundary)(task)
    assert not task.ticket_done_pending


@pytest.mark.parametrize("enabled,recommended,budget", [(False, False, 2), (True, False, 2), (True, True, 0)])
def test_disabled_recommended_and_exhausted_review_paths_hold(project, enabled, recommended, budget):
    from bmad_loop.policy import Policy, ReviewPolicy, LimitsPolicy
    engine, adapter = make_engine(project, [], policy=Policy(
        review=ReviewPolicy(enabled=enabled), limits=LimitsPolicy(max_review_cycles=budget)))
    task = StoryTask(story_key="1-1-a", epic=1, phase=Phase.DEV_VERIFY,
                     followup_review_recommended=recommended)
    engine.state.tasks[task.story_key] = task
    engine.independent_review_required = True
    # Budget exit can defer rather than accept. Both paths must stay nonterminal.
    try:
        engine._review_and_commit(task)
    except RunPaused as exc:
        assert "independent review" in str(exc)
    assert task.phase != Phase.DONE
    assert adapter.sessions == []


def test_consumer_guard_ablation_is_detected(admitted, monkeypatch):
    from bmad_loop import independent_review
    engine, _, task, _, issuer = admitted
    issuer.result = replace(issuer.result, verdict="CHANGES-REQUIRED")
    with pytest.raises(RunPaused):
        check(admitted)
    monkeypatch.setattr(independent_review, "consume", lambda *a, **kw: None)
    engine._finalize_commit_phase(task)
    assert task.phase == Phase.DONE


def test_resume_required_run_restores_hold_without_host_authority(admitted):
    from test_engine import resume_engine
    engine, _, task, _, _ = admitted
    engine._save()
    resumed, adapter = resume_engine(engine.paths, engine, [])
    assert resumed.independent_review_required
    assert resumed.review_authority is None
    restored = resumed.state.tasks[task.story_key]
    with pytest.raises(RunPaused, match="trusted authority"):
        resumed._finalize_commit_phase(restored)
    assert adapter.sessions == []
    assert restored.phase != Phase.DONE


@pytest.mark.parametrize("boundary", ["integrate_unit", "merge_local"])
def test_real_landing_entry_cannot_inherit_source_receipt(admitted, boundary):
    from types import SimpleNamespace
    engine, _, task, _, _ = admitted
    unit = SimpleNamespace(path=engine.workspace.root)
    with pytest.raises(RunPaused, match="composition authority"):
        getattr(engine._worktree_flow, boundary)(task, unit)
    assert task.phase != Phase.DONE


@pytest.mark.parametrize("case", ["missing", "unknown", "builder", "verdict", "stale",
    "selective", "skipped", "failed", "empty", "session", "workflow", "scope"])
def test_refusal_checks_fail_when_consumer_is_ablated(admitted, monkeypatch, case):
    from bmad_loop import independent_review
    monkeypatch.setattr(independent_review, "consume", lambda *a, **kw: None)
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
        test_untrusted_or_incomplete_evidence_holds(admitted, case)


def test_timeout_salvage_holds_before_claiming_commit(project, monkeypatch):
    from bmad_loop.model import VerifyOutcome
    engine, _ = make_engine(project, [])
    task = StoryTask(story_key="1-1-a", epic=1, phase=Phase.REVIEW_VERIFY)
    plan = spec_path(project, task.story_key)
    write_spec(plan, status="done", baseline=git(project.repo_root, "rev-parse", "HEAD").strip())
    task.spec_file = str(plan)
    engine.state.tasks[task.story_key] = task
    engine.independent_review_required = True
    monkeypatch.setattr(engine, "_review_verify_gate", lambda *a, **kw: VerifyOutcome(ok=True))
    with pytest.raises(RunPaused, match="independent review"):
        engine._salvage_review_timeout(task, SessionResult(status="timeout"))
    assert not any(row["kind"] == "review-timeout-salvage" for row in engine.journal.entries())
    assert task.phase != Phase.DONE


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_ambiguous_index_flags_cannot_hide_changed_candidate(admitted, flag):
    engine, _, task, contract, _ = admitted
    repo = engine.workspace.root
    source = repo / "src.txt"
    git(repo, "update-index", flag, "--", source.name)
    source.write_text("changed after the issued receipt\n", encoding="utf-8")
    assert git(repo, "status", "--porcelain", "--untracked-files=all") == ""
    assert git(repo, "rev-parse", "HEAD").strip() == contract.candidate
    index = repo / ".git" / "index"
    before = index.read_bytes()
    try:
        with pytest.raises(RunPaused, match="index"):
            engine._finalize_commit_phase(task)
        assert task.phase != Phase.DONE
    finally:
        assert index.read_bytes() == before
        assert source.read_text(encoding="utf-8") == "changed after the issued receipt\n"


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_index_guard_ablation_exposes_hidden_content(admitted, monkeypatch, flag):
    from bmad_loop import verify
    original = verify.capture_index_flags

    def without_unread(repo, *, exclude):
        return {**original(repo, exclude=exclude), "unread": {}}

    monkeypatch.setattr(verify, "capture_index_flags", without_unread)
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
        test_ambiguous_index_flags_cannot_hide_changed_candidate(admitted, flag)


@pytest.mark.parametrize("pair", ["builder-reviewer", "builder-patch-reviewer", "patcher-patch-reviewer"])
def test_distinct_subjects_with_equal_issuer_family_are_refused(admitted, pair):
    engine, _, _, _, issuer = admitted
    if pair == "builder-reviewer":
        check(admitted)
        contract = engine.review_contract
        session = contract.reviewer_session
        other = issuer.identities[contract.builder_session]
        expected = "reviewer is not independent of builder"
    else:
        test_ordered_patch_producer_consumer_crossing(admitted, "valid")
        session = "third"
        other = issuer.identities["builder" if pair == "builder-patch-reviewer" else "patcher"]
        expected = ("patch reviewer family is not independent" if pair == "builder-patch-reviewer"
                    else "patch reviewer is the patcher")
    issuer.identities[session] = Identity("distinct-review-subject", other.family)
    assert issuer.identities[session].subject != other.subject
    assert issuer.identities[session].family == other.family
    with pytest.raises(RunPaused, match=expected):
        check(admitted)
    # Changing only the issuer-resolved family restores acceptance of the same evidence.
    issuer.identities[session] = Identity("distinct-review-subject", "family-independent")
    check(admitted)
