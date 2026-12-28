"""Publication guards using a temporary checkout and its bare destination."""

import argparse
import json
import shutil
from dataclasses import asdict
from types import SimpleNamespace

import pytest
import test_checkpoint_finalization
from conftest import git
from test_checkpoint_finalization import CONFIG, KEY, Interrupted, Publisher, finish, held

from bmad_loop import cli, engine, gates, journal, policy, runs, tickets_source, verify
from bmad_loop.adapters.base import SessionResult
from bmad_loop.checkpoints import CheckpointFlags, CheckpointFlowMixin
from bmad_loop.engine import Engine, RunPaused, RunStopped
from bmad_loop.model import PAUSE_ESCALATION, PAUSE_PLAN_CHECKPOINT, PAUSE_STORY_CHECKPOINT, Phase


@pytest.fixture
def host(project, tmp_path):
    return Publisher(project, tmp_path)


def events(host):
    return [row["kind"] for row in journal.Journal(host.run).entries()]


def interrupted(host, site):
    host.fault = site
    with pytest.raises(Interrupted):
        finish(host)
    host.fault = ""
    return journal.load_state(host.run)


def test_auto_retrospective_refused_at_admission(host):
    index = host.repo / ".git/index"
    before = index.read_bytes()
    with pytest.raises(policy.PolicyError, match="checkpoint"):
        host.engine(config=CONFIG + '\n[gates]\nretrospective = "auto"')
    assert not host.adapter.sessions and not host.calls
    assert git(host.repo, "rev-parse", "HEAD") == host.target
    assert host.tip() == host.tests and before == index.read_bytes()


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_hidden_tracked_edits_remain_untouched(host, flag):
    git(host.repo, "update-index", flag, ".gitignore")
    source = host.repo / ".gitignore"
    original = source.read_bytes()
    source.write_bytes(original + b"# changed\n")
    index = host.repo / ".git/index"
    before = index.read_bytes(), git(host.repo, "ls-files", "-v")
    held(host)
    assert (index.read_bytes(), git(host.repo, "ls-files", "-v")) == before
    assert source.read_bytes() == original + b"# changed\n"
    assert not host.calls and host.tip() == host.tests
    assert git(host.repo, "rev-parse", "HEAD") == host.target


@pytest.mark.parametrize("override", ["GIT_INDEX_FILE", "GIT_DIR", "GIT_WORK_TREE"])
def test_redirected_checkout_is_refused(host, tmp_path, monkeypatch, override):
    alternate = tmp_path / "alternate"
    shutil.copytree(host.repo, alternate)
    location = {
        "GIT_INDEX_FILE": alternate / ".git/index",
        "GIT_DIR": alternate / ".git",
        "GIT_WORK_TREE": alternate,
    }[override]
    source = host.repo / "src.txt"
    old = source.read_bytes()
    source.write_text("different\n")
    if override != "GIT_WORK_TREE":
        git(host.repo, "add", source.name)
        source.write_bytes(old)
    index = host.repo / ".git/index"
    before = index.read_bytes(), source.read_bytes()
    with monkeypatch.context() as patch:
        patch.setenv(override, str(location))
        held(host)
    assert not host.calls and host.tip() == host.tests
    assert before == (index.read_bytes(), source.read_bytes())


def test_indirect_branch_is_not_the_admitted_destination(host):
    git(host.repo, "branch", "other")
    git(host.repo, "symbolic-ref", host.ref, "refs/heads/other")
    assert git(host.repo, "rev-parse", "HEAD") == host.target
    held(host)
    assert not host.calls and host.tip() == host.tests


@pytest.mark.parametrize("case", ["merge", "changed-claim", "empty-tests", "empty-code", "graft"])
def test_rejects_invalid_objects_even_with_matching_evidence(host, case):
    def child(tree_of, parent, *extra):
        tree = git(host.repo, "rev-parse", f"{tree_of}^{{tree}}")
        return git(host.repo, "commit-tree", tree, "-p", parent, *extra, "-m", case)

    claim = child(host.candidate if case == "changed-claim" else host.base, host.base)
    tests = child(host.base if case == "empty-tests" else host.tests, claim)
    candidate = child(
        tests if case == "empty-code" else host.candidate,
        claim if case == "graft" else tests,
        *(("-p", host.base) if case == "merge" else ()),
    )
    host.ref = "refs/heads/example"
    git(host.repo, "switch", "-c", "example", candidate)
    git(host.repo, "push", str(host.remote), f"{tests}:{host.ref}")
    host.tip = lambda: git(host.remote, "rev-parse", host.ref)
    host.claim = claim
    host.tests = host.expected = tests
    host.candidate = host.target = host.tested = host.reviewed = candidate
    if case == "graft":
        (host.repo / ".git/info/grafts").write_text(f"{candidate} {tests}\n")
        assert git(host.repo, "log", "-1", "--format=%P") == tests
        assert f"parent {claim}" in git(host.repo, "cat-file", "commit", candidate)
    assert host.evidence(host.operation()).tested == candidate
    held(host)
    assert not host.calls and host.tip() == tests


def test_correct_tip_with_another_operations_receipt(host, tmp_path):
    state = interrupted(host, "after")
    old = git(host.remote, "rev-parse", host.marker)
    payload = json.loads(git(host.remote, "cat-file", "blob", old))
    payload["operation_id"] = "different"
    receipt = tmp_path / "other.json"
    receipt.write_text(json.dumps(payload))
    other = git(host.remote, "hash-object", "-w", str(receipt))
    git(host.remote, "update-ref", host.marker, other, old)
    with pytest.raises(RunPaused, match="checkpoint"):
        host.engine(state)._finish_inflight()
    assert host.tip() == host.target and len(host.calls) == 1
    assert git(host.remote, "rev-parse", host.marker) == other
    assert "story-done" not in events(host)


def test_stamped_task_cannot_publish_on_negative_readback(host):
    state = interrupted(host, "before")
    state.tasks[KEY].commit_sha = host.target
    journal.save_state(host.run, state)
    before = git(host.remote, "show-ref")
    with pytest.raises(RunPaused, match="checkpoint"):
        host.engine(state)._finish_inflight()
    assert not host.calls and git(host.remote, "show-ref") == before
    assert journal.load_state(host.run).tasks[KEY].phase != Phase.DONE
    assert "story-done" not in events(host)


@pytest.mark.parametrize("site", ["evidence", "readback", "publish"])
def test_publisher_diagnostics_never_reach_records(host, monkeypatch, site):
    notices = []
    monkeypatch.setattr(gates, "notify", lambda *args, **kw: notices.append((args, kw)))

    def unavailable(operation):
        raise verify.GitError("diagnostic-marker")

    monkeypatch.setattr(host, site, unavailable)
    held(host)
    assert notices and "diagnostic-marker" not in repr(notices)
    assert "diagnostic-marker" not in (host.run / journal.STATE_FILE).read_text()
    assert "diagnostic-marker" not in repr(list(journal.Journal(host.run).entries()))


@pytest.mark.parametrize("site", ["before", "after", "timeout"])
def test_lost_evidence_or_reply_never_authorizes_success(host, monkeypatch, site):
    readback = host.readback
    publish = host.publish

    def observe(operation):
        result = readback(operation)
        if site == "before":
            host.fault = "missing"
        return result

    def append(operation):
        publish(operation)
        if site == "timeout":
            raise TimeoutError("lost reply")
        host.fault = "missing"

    monkeypatch.setattr(host, "readback", observe)
    monkeypatch.setattr(host, "publish", append)
    held(host)
    with pytest.raises(policy.PolicyError, match="checkpoint"):
        host.engine(journal.load_state(host.run))
    if site == "before":
        assert not host.calls and host.tip() == host.tests
    else:
        assert host.calls == [host.operation()] and host.tip() == host.target
        assert readback(host.operation()).operation == host.operation()
        assert readback(host.operation()).published is True


def run_script(driver, monkeypatch, script):
    monkeypatch.setattr(driver, "_loop", script)
    monkeypatch.setattr(driver, "_prune_preserve_refs", lambda: None)
    monkeypatch.setattr(driver, "_kill_run_session", lambda: None)
    driver.run()


@pytest.mark.parametrize("site", ["advance", "published"])
def test_stop_teardown_preserves_recoverable_phase(host, monkeypatch, site):
    driver = host.engine()
    advance = engine.advance
    publish = host.publish

    def transition(task, phase):
        if site == "advance" and phase == Phase.COMMITTING:
            raise RunStopped()
        advance(task, phase)

    def append(operation):
        publish(operation)
        raise RunStopped()

    with monkeypatch.context() as patch:
        patch.setattr(engine, "advance", transition)
        patch.setattr(host, "publish", append)
        run_script(driver, patch, lambda: driver._commit(driver.state.tasks[KEY]))
    saved = journal.load_state(host.run)
    task = saved.tasks[KEY]
    assert saved.stopped and "run-stop" in events(host)
    assert "story-escalated" not in events(host) and "story-done" not in events(host)
    if task.phase == Phase.DEV_VERIFY:
        assert site == "advance" and task.checkpoint_operation is None and not host.calls
        host.engine(saved)._commit(task)
    else:
        assert task.phase == Phase.COMMITTING and task.checkpoint_operation == asdict(host.operation())
        if site == "published":
            assert host.tip() == host.target and host.readback(host.operation()).published
        host.engine(saved)._finish_inflight()
    assert host.calls == [host.operation()] and events(host).count("story-done") == 1


@pytest.mark.parametrize("change", ["replace", "clear", "omit"])
def test_current_version_writer_cannot_discard_intent(host, change):
    saved = interrupted(host, "before")
    path = host.run / journal.STATE_FILE
    before = path.read_bytes()
    if change == "omit":
        saved.tasks.pop(KEY)
    elif change == "clear":
        saved.tasks[KEY].checkpoint_operation = None
    else:
        saved.tasks[KEY].checkpoint_operation["operation_id"] = "different"
    with pytest.raises(OSError, match="checkpoint"):
        journal.save_state(host.run, saved)
    assert before == path.read_bytes()
    host.operation_id = "different"
    with pytest.raises((RunPaused, policy.PolicyError), match="checkpoint"):
        host.engine(journal.load_state(host.run))._finish_inflight()
    assert not host.calls and host.tip() == host.tests


@pytest.mark.parametrize("value", [None, {}, {"operation_id": 1}, "invalid"])
def test_corrupt_intent_remains_held_on_reload_and_rearm(host, value):
    state = interrupted(host, "before")
    path = host.run / journal.STATE_FILE
    data = json.loads(path.read_text())
    if value is None:
        data["tasks"][KEY].pop("checkpoint_operation")
    else:
        data["tasks"][KEY]["checkpoint_operation"] = value
    path.write_text(json.dumps(data))
    before = path.read_bytes()
    with pytest.raises(ValueError, match="checkpoint"):
        journal.load_state(host.run)
    with pytest.raises((ValueError, runs.RearmError), match="checkpoint"):
        runs.rearm_escalation(host.run, KEY, isolated_redrive=False, resolution_recorded=False)
    task = state.tasks[KEY]
    task.checkpoint_operation = value
    assert "checkpoint" in runs.reverify_refusal(
        state, task, KEY, run_dir=host.run, project_root=host.repo
    )
    with pytest.raises((policy.PolicyError, RunPaused), match="checkpoint"):
        host.engine(state)._run_session(task, "dev", "build", 1)
    assert not host.adapter.sessions and not host.calls and path.read_bytes() == before


@pytest.mark.parametrize("site", ["hook", "validator"])
def test_admission_repeated_after_prelaunch_callbacks(host, monkeypatch, site):
    driver = host.engine()
    gate = driver._emit_session_gate

    def withdraw():
        host.approved = False

    def hook(*args, **kwargs):
        result = gate(*args, **kwargs)
        withdraw()
        return result

    if site == "hook":
        monkeypatch.setattr(driver, "_emit_session_gate", hook)
    with pytest.raises(policy.PolicyError, match="checkpoint"):
        driver._run_session(
            driver.state.tasks[KEY], "dev", "build", 1,
            prelaunch_validator=withdraw if site == "validator" else None,
        )
    assert not host.approved and not host.adapter.sessions and "session-start" not in events(host)


def test_timeout_salvage_makes_no_early_success_claim(host, monkeypatch):
    driver = host.engine()
    task = driver.state.tasks[KEY]
    task.phase = Phase.REVIEW_VERIFY
    task.spec_file = str(host.repo / "src.txt")
    driver._save()
    host.fault = "missing"
    notices = []
    monkeypatch.setattr(gates, "notify", lambda *args, **kw: notices.append(args))
    monkeypatch.setattr(driver, "_observed_frontmatter", lambda *args: {"status": "done"})
    monkeypatch.setattr(driver, "_harvest_spec_deferrals", lambda *args: None)
    monkeypatch.setattr(driver, "_review_verify_gate", lambda *a, **kw: SimpleNamespace(ok=True))
    with pytest.raises(RunPaused, match="checkpoint"):
        driver._salvage_review_timeout(task, SessionResult(status="timeout"))
    assert "review-timeout-salvage" not in events(host)
    assert "work committed" not in repr(notices) and not host.calls


@pytest.mark.parametrize("site", ["saved", "post_commit", "pause"])
def test_interrupted_completion_holds_next_session(host, monkeypatch, site):
    driver = host.engine()
    task = driver.state.tasks[KEY]
    save = driver._save
    emit = driver._emit
    hooks = []

    def save_then_stop():
        save()
        if site == "saved" and task.phase == Phase.DONE:
            raise Interrupted

    def observe(stage, *args, **kwargs):
        if stage == "post_commit":
            if site == "post_commit":
                raise Interrupted
            hooks.append(stage)
        return emit(stage, *args, **kwargs)

    def pause(done):
        assert done == task
        raise Interrupted

    monkeypatch.setattr(driver, "_save", save_then_stop)
    monkeypatch.setattr(driver, "_emit", observe)
    monkeypatch.setattr(driver, "_after_story", pause)
    with pytest.raises(Interrupted):
        driver._commit(task)
        driver._after_story(task)
    saved = journal.load_state(host.run)
    assert saved.tasks[KEY].phase == Phase.DONE
    with pytest.raises((policy.PolicyError, RunPaused), match="checkpoint"):
        resumed = host.engine(saved)
        resumed._finish_inflight()
        resumed._run_session(engine.StoryTask("1-2-next", 1), "dev", "build", 1)
    assert not host.adapter.sessions and host.calls == [host.operation()]
    assert events(host).count("story-done") == int(site != "saved")
    assert hooks == (["post_commit"] if site == "pause" else [])


def test_delivered_story_pause_survives_teardown(host, monkeypatch):
    class Reviewing(CheckpointFlowMixin, Engine):
        def _entry_checkpoint_flags(self, task):
            return CheckpointFlags(False, True)

        def _schedule_complete(self):
            return False

    monkeypatch.setattr(test_checkpoint_finalization, "Engine", Reviewing)
    state = interrupted(host, "after")
    driver = host.engine(state)
    run_script(driver, monkeypatch, driver._finish_inflight)
    saved = journal.load_state(host.run)
    assert saved.paused_stage == PAUSE_STORY_CHECKPOINT
    assert events(host).count("checkpoint-pause") == 1
    saved.clear_pause()
    host.engine(saved)._finish_inflight()
    assert len(host.calls) == 1 and events(host).count("story-done") == 1


@pytest.mark.parametrize("action", ["resume", "resolve"])
@pytest.mark.parametrize("mode", ["saved", "current"])
def test_cli_refuses_before_approval_or_session(host, monkeypatch, capsys, action, mode):
    driver = host.engine() if mode == "saved" else host.engine(config="", inject=False)
    state = driver.state
    if action == "resume":
        state.source = tickets_source.SOURCE_TICKETS
        state.record_pause("approve", PAUSE_PLAN_CHECKPOINT, "pending")
    else:
        state.tasks[KEY].phase = Phase.ESCALATED
        state.record_pause("resolve", PAUSE_ESCALATION, KEY)
    driver._save()
    cli._policy_path(host.repo).write_text(CONFIG if mode == "current" else "")
    monkeypatch.setattr(runs, "resolve_run_dir", lambda *args: host.run)
    monkeypatch.setattr(cli, "_resolve_pre_session_gates", lambda *args: pytest.fail("session"))
    monkeypatch.setattr(runs, "write_trusted_config_digest", lambda *args: pytest.fail("write"))
    before = (host.run / journal.STATE_FILE).read_bytes(), events(host)
    if action == "resume":
        result = cli._prepare_resume_locked(host.repo, host.run)
    else:
        result = cli.cmd_resolve(argparse.Namespace(
            project=host.repo, run_id="trial", story=KEY, interactive=True,
            restore_patch=None, force=False,
        ))
    assert result == 1 and "checkpoint" in capsys.readouterr().err
    assert before == ((host.run / journal.STATE_FILE).read_bytes(), events(host))
    assert not journal.load_state(host.run).ticket_story_approvals
    assert not host.adapter.sessions
