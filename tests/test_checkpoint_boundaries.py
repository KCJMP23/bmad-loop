"""Cross the sprint boundary after reconciling a published checkpoint."""

import shutil

import pytest
from conftest import git, write_sprint
from test_checkpoint_finalization import KEY, Publisher, held
from test_checkpoint_guards import events, interrupted

from bmad_loop import journal
from bmad_loop.model import PAUSE_EPIC_BOUNDARY, Phase


@pytest.mark.parametrize("next_epic", [False, True])
def test_resumed_publication_through_sprint_loop(project, tmp_path, monkeypatch, next_epic):
    board = {"epic-1": "done", KEY: "done", "epic-1-retrospective": "optional"}
    if next_epic:
        board.update({"epic-2": "backlog", "2-1-b": "ready-for-dev"})
    write_sprint(project, board)
    git(project.project, "add", str(project.sprint_status))
    git(project.project, "commit", "-m", "seed sprint")
    host = Publisher(project, tmp_path)
    state = interrupted(host, "after")
    state.current_epic = 1
    journal.save_state(host.run, state)
    driver = host.engine(state)
    monkeypatch.setattr(driver, "_kill_run_session", lambda: None)
    monkeypatch.setattr(driver, "_prune_preserve_refs", lambda: None)

    def snapshot():
        return (
            git(host.repo, "show-ref"),
            git(host.repo, "ls-files", "--stage"),
            git(host.remote, "show-ref"),
        )

    before = snapshot()
    summary = driver.run()
    saved = journal.load_state(host.run)
    assert saved.tasks[KEY].phase == Phase.DONE
    assert not saved.tasks[KEY].checkpoint_completion_pending
    if next_epic:
        assert summary.paused and saved.paused_stage == PAUSE_EPIC_BOUNDARY
        assert "epic-boundary" in events(host)
    else:
        assert saved.finished and "retro-run-end" in events(host)
    assert events(host).count("story-done") == 1
    assert not host.adapter.sessions and host.calls == [host.operation()]
    assert git(host.repo, "rev-parse", "HEAD") == host.target == host.tip()
    assert git(host.repo, "status", "--porcelain") == ""
    assert snapshot() == before


def test_redirected_repository_rejected_before_host_readback(project, tmp_path, monkeypatch):
    """Ablation target: omit the repository environment guard and evidence is requested."""
    host = Publisher(project, tmp_path)
    alternate = tmp_path / "other"
    shutil.copytree(host.repo, alternate)
    observations = []
    evidence = host.evidence

    def observe(op):
        observations.append(op)
        return evidence(op)

    monkeypatch.setattr(host, "evidence", observe)
    with monkeypatch.context() as patch:
        patch.setenv("GIT_DIR", str(alternate / ".git"))
        held(host)
    assert not observations and not host.calls
    assert host.tip() == host.tests
