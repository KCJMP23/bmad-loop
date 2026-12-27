"""Exercise opt-in publication at the engine's real commit and restart boundaries."""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict

import pytest
from conftest import git

from bmad_loop import policy, verify
from bmad_loop.adapters.mock import MockAdapter
from bmad_loop.engine import Engine, RunPaused
from bmad_loop.journal import Journal, load_state
from bmad_loop.model import Phase, RunState, StoryTask

MODE = "preserve-checkpoints"
CONFIG = f'[scm]\nfinalization_mode = "{MODE}"\n[tickets]\nmark_done = "never"\n[notify]\ndesktop = false'
REF = "refs/heads/main"
KEY = "1-1-a"


class Interrupted(BaseException):
    """Simulate process loss without turning it into an adapter error."""


class Publisher:
    """A synthetic authority with a bare repository and an atomic operation receipt."""

    def __init__(self, project, tmp_path):
        self.paths = project
        self.repo = project.project
        self.remote = tmp_path / "destination.git"
        self.run = self.repo / ".bmad-loop" / "runs" / "trial"
        self.adapter = MockAdapter([])
        self.fault = ""
        self.calls = []
        self.approved = True
        self.base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "init", "--bare", str(self.remote))
        git(self.repo, "commit", "--allow-empty", "-m", "claim")
        self.claim = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "push", str(self.remote), f"HEAD:{REF}")
        self.tests = self.commit("example_test.py", "assert answer == 42")
        git(self.repo, "push", str(self.remote), f"HEAD:{REF}")
        self.candidate = self.commit("src.txt", "answer = 42")
        self.expected = self.tests
        self.target = self.tested = self.reviewed = self.candidate
        self.ref = REF
        self.operation_id = "attempt"
        self.marker = "refs/receipts/attempt"

    def commit(self, path, text):
        (self.repo / path).write_text(text + "\n")
        git(self.repo, "add", path)
        git(self.repo, "commit", "-m", path)
        return git(self.repo, "rev-parse", "HEAD")

    def supports(self, revision):
        return self.approved and revision == verify.checkpoint_revision()

    def operation(self):
        return verify.CheckpointOperation(
            run_id="trial",
            story_key=KEY,
            baseline=self.base,
            operation_id=self.operation_id,
            destination=str(self.remote),
            ref=self.ref,
            expected=self.expected,
            claim=self.claim,
            tests=self.tests,
            candidate=self.candidate,
            target=self.target,
        )

    def evidence(self, operation):
        if self.fault == "missing":
            return None
        return verify.CheckpointEvidence(operation, self.tested, self.reviewed)

    def tip(self):
        return git(self.remote, "rev-parse", REF)

    def readback(self, operation):
        tip = self.tip()
        recorded = git(self.remote, "for-each-ref", "--format=%(objectname)", self.marker)
        if recorded:
            if self.fault == "readback":
                raise Interrupted
            if self.fault == "wrong":
                tip = self.tests
            payload = json.loads(git(self.remote, "cat-file", "blob", recorded))
            return verify.CheckpointReadback(verify.CheckpointOperation(**payload), tip, True)
        return verify.CheckpointReadback(self.operation(), tip, False)

    def publish(self, operation):
        # Observe the durable intent from disk *inside* the side-effect boundary.
        assert load_state(self.run).tasks[KEY].checkpoint_operation == asdict(operation)
        if self.fault == "before":
            raise Interrupted
        if self.fault == "refused":
            raise OSError("transport unavailable")
        self.calls.append(operation)
        git(self.remote, "fetch", "--no-tags", str(self.repo), operation.target)
        git(self.remote, "merge-base", "--is-ancestor", operation.expected, operation.target)
        if self.fault == "race":
            # A competing writer lands C between observation and the append of D.
            git(self.remote, "update-ref", REF, self.candidate, operation.expected)
        receipt = subprocess.run(
            ["git", "-C", str(self.remote), "hash-object", "-w", "--stdin"],
            input=json.dumps(asdict(operation)),
            text=True,
            check=True,
            capture_output=True,
        ).stdout.strip()
        subprocess.run(
            ["git", "-C", str(self.remote), "update-ref", "--stdin"],
            text=True,
            check=True,
            capture_output=True,
            input=(
                f"update {operation.ref} {operation.target} {operation.expected}\n"
                f"create {self.marker} {receipt}\n"
            ),
        )
        if self.fault == "after":
            raise Interrupted

    def engine(self, state=None, config=CONFIG, *, inject=True):
        selected = policy.loads(config)
        if config == CONFIG:
            assert getattr(selected.scm, "finalization_mode", None) == MODE
        if state is None:
            state = RunState("trial", str(self.repo), "now")
            self.run.mkdir(parents=True, exist_ok=True)
            identity = self.run.stat()
            state.run_dir_identity = identity.st_dev, identity.st_ino
        engine = Engine(
            self.paths,
            selected,
            self.adapter,
            self.run,
            Journal(self.run, pin=state),
            state,
            **({"checkpoint_publisher": self} if inject else {}),
        )
        if not state.tasks:
            state.tasks[KEY] = StoryTask(KEY, 1, phase=Phase.DEV_VERIFY, baseline_commit=self.base)
            engine._save()
        return engine


@pytest.fixture
def publisher(project, tmp_path):
    return Publisher(project, tmp_path)


def finish(publisher):
    engine = publisher.engine()
    task = engine.state.tasks[KEY]
    engine._commit(task)
    assert task.phase == Phase.DONE
    assert task.commit_sha == publisher.tip() == publisher.target
    assert git(publisher.repo, "rev-parse", "HEAD") == publisher.target
    assert load_state(publisher.run).tasks[KEY].commit_sha == publisher.target


def held(publisher):
    with pytest.raises(RunPaused, match="checkpoint"):
        finish(publisher)
    task = load_state(publisher.run).tasks[KEY]
    assert task.phase == Phase.ESCALATED and task.commit_sha is None
    assert not any(row["kind"] == "story-done" for row in Journal(publisher.run).entries())


def test_preserve_mode_keeps_pushed_test_chain(publisher):
    finish(publisher)
    assert git(publisher.repo, "status", "--porcelain") == ""
    assert git(publisher.remote, "rev-list", "--reverse", f"{publisher.base}..{REF}").split() == [
        publisher.claim,
        publisher.tests,
        publisher.candidate,
    ]
    assert publisher.calls == [publisher.operation()]


@pytest.mark.parametrize("kind", ["tracked", "staged", "untracked"])
def test_preserve_mode_refuses_unrelated_dirt(publisher, kind):
    repo = publisher.repo
    path = repo / ("extra" if kind == "untracked" else "src.txt")
    path.write_text("keep me")
    if kind == "staged":
        git(repo, "add", path)
        path.write_text("second edit")

    def snapshot():
        return (
            git(repo, "show-ref"),
            git(repo, "ls-files", "--stage"),
            path.read_bytes(),
            git(repo, "status", "--porcelain"),
            publisher.tip(),
        )

    before = snapshot()
    held(publisher)
    assert snapshot() == before and not publisher.calls


@pytest.mark.parametrize("proof", ["tests", "review", "both", "missing"])
def test_descendant_needs_own_receipt(publisher, proof):
    publisher.target = publisher.commit("record.txt", "built")
    if proof in ("tests", "both"):
        publisher.tested = publisher.target
    if proof in ("review", "both"):
        publisher.reviewed = publisher.target
    publisher.fault = proof
    if proof == "both":
        finish(publisher)
        assert git(publisher.remote, "rev-parse", f"{REF}^") == publisher.candidate
    else:
        held(publisher)
        assert not publisher.calls and publisher.tip() == publisher.tests


@pytest.mark.parametrize("fault", ["before", "after", "readback", "save"])
def test_preserve_mode_crash_retry_is_idempotent(publisher, fault, monkeypatch):
    engine = publisher.engine()
    original = engine._save

    def save():
        if fault == "save" and engine.state.tasks[KEY].phase == Phase.DONE:
            raise Interrupted
        original()

    monkeypatch.setattr(engine, "_save", save)
    publisher.fault = fault
    with pytest.raises(Interrupted):
        engine._commit(engine.state.tasks[KEY])
    publisher.fault = ""
    persisted = load_state(publisher.run)
    assert persisted.tasks[KEY].phase == Phase.COMMITTING
    assert persisted.tasks[KEY].checkpoint_operation == asdict(publisher.operation())
    resumed = publisher.engine(persisted)
    resumed._finish_inflight()
    assert publisher.calls == [publisher.operation()]
    assert persisted.tasks[KEY].phase == Phase.DONE
    assert persisted.tasks[KEY].commit_sha == publisher.tip() == publisher.candidate
    assert git(publisher.repo, "rev-parse", "HEAD") == publisher.candidate


@pytest.mark.parametrize("change", ["ref", "target", "expected", "operation_id", "missing-intent"])
def test_restart_never_retargets(publisher, change):
    publisher.fault = "before"
    with pytest.raises(Interrupted):
        finish(publisher)
    publisher.fault = ""
    state = load_state(publisher.run)
    if change == "missing-intent":
        state.tasks[KEY].checkpoint_operation = None
    elif change == "target":
        publisher.target = publisher.tested = publisher.reviewed = publisher.commit("note", "later")
    elif change == "expected":
        publisher.expected = publisher.claim
    else:
        setattr(publisher, change, "other")
    with pytest.raises((RunPaused, policy.PolicyError), match="checkpoint"):
        publisher.engine(state)._finish_inflight()
    assert not publisher.calls and publisher.tip() == publisher.tests


@pytest.mark.parametrize("fault", ["race", "wrong", "refused", "missing", "unproven"])
def test_failed_push_never_reports_preserved_acceptance(publisher, fault):
    publisher.fault = fault
    if fault == "race":
        publisher.target = publisher.tested = publisher.reviewed = publisher.commit("note", "built")
    if fault == "unproven":
        git(publisher.repo, "push", str(publisher.remote), f"HEAD:{REF}")
    held(publisher)
    assert git(publisher.repo, "rev-parse", "HEAD") == publisher.target
    expected = publisher.tests if fault in ("refused", "missing") else publisher.candidate
    assert publisher.tip() == expected
    if fault == "race":
        assert len(publisher.calls) == 1


@pytest.mark.parametrize("bad", ['"unsupported"', '""', "false", "2"])
def test_bad_policy_rejected(bad):
    with pytest.raises(policy.PolicyError, match="finalization_mode"):
        policy.loads(f"[scm]\nfinalization_mode = {bad}")


def test_default_preserves_squash_selection():
    assert getattr(policy.loads("").scm, "finalization_mode", None) == "legacy-squash"


@pytest.mark.parametrize("problem", ["absent", "unsupported", "revision", "mode", "old"])
def test_incompatible_preservation_refuses_before_dispatch(publisher, problem):
    state = None
    config = CONFIG
    if problem in ("revision", "mode", "old"):
        publisher.engine()
        state = load_state(publisher.run)
        assert state.finalization_mode == MODE and state.finalization_revision
        if problem == "mode":
            config = ""
        else:
            state.finalization_revision = "" if problem == "old" else "other"
    if problem == "unsupported":
        publisher.approved = False
    with pytest.raises(policy.PolicyError, match="checkpoint"):
        publisher.engine(state, config, inject=problem != "absent")
    assert not publisher.adapter.sessions and not publisher.calls


@pytest.mark.parametrize("field", ["claim", "tests", "candidate"])
def test_exact_checkpoint_identities_are_required(publisher, field):
    setattr(publisher, field, publisher.base)
    held(publisher)
    assert not publisher.calls


def test_preservation_refuses_uncommitted_bookkeeping(publisher):
    engine = publisher.engine()
    task = engine.state.tasks[KEY]
    task.operator_actions = ["confirm"]
    with pytest.raises(RunPaused, match="checkpoint"):
        engine._commit(task)
    assert task.phase == Phase.ESCALATED
    assert not publisher.calls and git(publisher.repo, "status", "--porcelain") == ""
