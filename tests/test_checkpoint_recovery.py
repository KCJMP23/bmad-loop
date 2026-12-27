"""Regression cases for checkpoint admission, interruption and custody."""

import json
import sys
from dataclasses import dataclass, replace

import pytest
from conftest import git, write_ledger
from test_checkpoint_finalization import KEY, Interrupted, Publisher, finish, held

from bmad_loop import journal, platform_util, policy, runs, statemachine, verify
from bmad_loop.engine import RunPaused, RunStopped
from bmad_loop.model import Phase


@pytest.fixture
def host(project, tmp_path):
    return Publisher(project, tmp_path)


def test_dev_baseline_can_be_the_pushed_empty_claim(project, tmp_path, monkeypatch):
    class FromClaim(Publisher):
        def commit(self, path, text):
            if not hasattr(self, "tests"):
                # Enter dev at the published claim, before the scripted commits.
                self.driver = self.engine()
                task = self.driver.state.tasks[KEY]
                task.phase = Phase.PENDING

                def stop_before_session(task):
                    raise Interrupted

                monkeypatch.setattr(self.driver, "_ledger_digest", stop_before_session)
                with pytest.raises(Interrupted):
                    self.driver._dev_phase(task)
                assert task.baseline_commit == self.claim == self.tip()
            return super().commit(path, text)

    host = FromClaim(project, tmp_path)
    task = host.driver.state.tasks[KEY]
    task.phase = Phase.DEV_VERIFY
    host.driver._save()
    host.driver._commit(task)
    saved = journal.load_state(host.run).tasks[KEY]
    assert saved.baseline_commit == host.claim
    assert saved.checkpoint_operation["baseline"] == host.base
    assert saved.commit_sha == host.candidate == host.tip()


def test_engine_ledger_cannot_create_a_checkpoint(host):
    engine = host.engine()
    task = engine.state.tasks[KEY]
    write_ledger(host.paths, {"DW-1": "open"}, commit=False)
    before = git(host.repo, "status", "--porcelain")
    assert before
    engine._commit_engine_ledger(task, site="dev")
    assert git(host.repo, "rev-parse", "HEAD") == host.candidate
    assert git(host.repo, "status", "--porcelain") == before
    with pytest.raises(RunPaused, match="checkpoint"):
        engine._commit(task)
    assert not host.calls


@pytest.mark.parametrize("site", ["supports", "operation", "publish", "readback", "evidence"])
def test_stop_is_not_a_publisher_failure(host, site, monkeypatch):
    def stop(*args):
        raise RunStopped()

    monkeypatch.setattr(host, site, stop)
    with pytest.raises(RunStopped):
        finish(host)
    assert not any(row["kind"] == "story-escalated" for row in journal.Journal(host.run).entries())


@pytest.mark.parametrize("matches", [True, False])
def test_resume_after_commit_stamp_rechecks_exact_target(host, matches):
    host.fault = "after"
    with pytest.raises(Interrupted):
        finish(host)
    host.fault = ""
    state = journal.load_state(host.run)
    task = state.tasks[KEY]
    assert task.phase == Phase.COMMITTING
    task.commit_sha = host.target if matches else host.tests
    journal.save_state(host.run, state)
    if matches:
        host.engine(state)._finish_inflight()
        assert task.phase == Phase.DONE
        assert task.commit_sha == host.tip() == host.target
    else:
        with pytest.raises((RunPaused, policy.PolicyError), match="checkpoint"):
            host.engine(state)._finish_inflight()
        assert task.phase != Phase.DONE
    assert len(host.calls) == 1


@pytest.mark.parametrize("action", ["rearm", "resume", "dispatch"])
def test_unresolved_append_blocks_new_attempts(host, action):
    host.fault = "wrong"
    held(host)
    state = journal.load_state(host.run)
    assert state.tasks[KEY].checkpoint_operation
    before = (host.run / journal.STATE_FILE).read_bytes()
    with pytest.raises((runs.RearmError, policy.PolicyError, RunPaused), match="checkpoint"):
        if action == "rearm":
            runs.rearm_escalation(host.run, KEY, isolated_redrive=False, resolution_recorded=False)
        elif action == "resume":
            host.engine(state)._finish_inflight()
        else:
            host.engine(state)._run_session(state.tasks[KEY], "dev", "build", 1)
    assert before == (host.run / journal.STATE_FILE).read_bytes()
    assert not host.adapter.sessions


@pytest.mark.parametrize("value", [True, 0, None])
def test_invalid_saved_version_refuses_publication(host, value):
    host.engine()
    path = host.run / journal.STATE_FILE
    data = json.loads(path.read_text())
    if value is None:
        del data["checkpoint_version"]
    else:
        data["checkpoint_version"] = value
    path.write_text(json.dumps(data))
    with pytest.raises((policy.PolicyError, RunPaused, OSError, ValueError), match="checkpoint"):
        engine = host.engine(journal.load_state(host.run))
        engine._commit(engine.state.tasks[KEY])
    assert not host.calls


def test_pre_commit_cannot_publish_after_saved_intent_changes(host, monkeypatch):
    engine = host.engine()
    emit = engine._emit

    def competing_write(stage, *args, **kwargs):
        if stage == "pre_commit":
            other = journal.load_state(host.run)
            other.tasks[KEY].checkpoint_operation["operation_id"] = "replacement"
            journal.save_state(host.run, other)
        return emit(stage, *args, **kwargs)

    monkeypatch.setattr(engine, "_emit", competing_write)
    with pytest.raises((RunPaused, OSError), match="checkpoint"):
        engine._commit(engine.state.tasks[KEY])
    assert not host.calls and host.tip() == host.tests


def test_publication_holds_state_lock(host, monkeypatch):
    publish = host.publish
    lock = runs.lock_path_for(host.run / journal.STATE_FILE, follow_final_symlink=False)

    def guarded(op):
        with pytest.raises(OSError):
            with platform_util.file_lock(lock, blocking=False):
                pytest.fail("another writer can invalidate the checked operation")
        publish(op)

    monkeypatch.setattr(host, "publish", guarded)
    finish(host)


@dataclass(frozen=True)
class Issuer:
    """Synthetic approved receipt, independent of the publisher's current inputs."""

    receipt: verify.CheckpointEvidence

    def evidence(self, operation):
        return self.receipt


@pytest.mark.parametrize("change", ["none", "destination", "operation_id", "order"])
def test_descendant_receipt_pins_the_approved_operation_and_order(host, monkeypatch, change):
    host.target = host.commit("record.txt", "built")
    approved = host.operation()
    if change == "order":
        approved = replace(approved, claim=host.tests, tests=host.claim)
    issuer = Issuer(verify.CheckpointEvidence(approved, host.target, host.target))
    monkeypatch.setattr(host, "evidence", issuer.evidence)
    if change in ("destination", "operation_id"):
        original = host.operation
        monkeypatch.setattr(host, "operation", lambda: replace(original(), **{change: "changed"}))
    if change == "none":
        finish(host)
    else:
        held(host)
        assert not host.calls


@pytest.mark.parametrize("component", ["interpreter", "dependency"])
def test_host_approval_does_not_follow_runtime_changes(host, monkeypatch, component):
    approved = verify.checkpoint_revision()
    monkeypatch.setattr(host, "supports", lambda observed: observed == approved)
    if component == "interpreter":
        monkeypatch.setattr(sys, "executable", verify.__file__)
    else:
        monkeypatch.setattr(statemachine, "__file__", verify.__file__)
    with pytest.raises(policy.PolicyError, match="checkpoint"):
        host.engine()
    assert not host.adapter.sessions
