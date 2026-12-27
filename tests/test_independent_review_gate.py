"""Required receipt boundary checks using sandbox repositories and scripted sessions."""

import pytest
from conftest import dev_effect, review_effect, write_sprint, write_spec, spec_path
from test_engine import make_engine

from bmad_loop.engine import RunPaused
from bmad_loop.model import Phase, StoryTask


def test_required_mode_without_authority_never_accepts(project):
    write_sprint(project, {"epic-1": "backlog", "1-1-a": "ready-for-dev"})
    engine, _ = make_engine(
        project, [dev_effect(project, "1-1-a"), review_effect(project, "1-1-a", clean=True)]
    )
    engine.independent_review_required = True
    with pytest.raises(RunPaused, match="independent review"):
        engine.run()
    assert engine.state.tasks["1-1-a"].phase != Phase.DONE


def test_required_review_prompt_uses_official_skill_and_full_candidate(project):
    engine, _ = make_engine(project, [])
    engine.independent_review_required = True
    from conftest import git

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
