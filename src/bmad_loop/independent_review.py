"""Opt-in receipt consumer; trusted host dependencies have no production loader."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from . import verify
from .plugins.digest import read_tree


class ReviewRefused(ValueError):
    """Required independent evidence is unavailable or does not match."""


@dataclass(frozen=True)
class Identity:
    subject: str
    family: str


@dataclass(frozen=True)
class WorkflowPin:
    root: Path
    digest: str


@dataclass(frozen=True)
class Patch:
    commit: str
    parent: str
    patcher_session: str


@dataclass(frozen=True)
class ReviewContract:
    """Host-admitted complete workflow roots and proof inventory, never receipt policy."""
    scope: str
    run: str
    unit: str
    candidate: str
    builder_session: str
    reviewer_session: str
    workflows: tuple[WorkflowPin, ...]
    suites: tuple[str, ...]
    patches: tuple[Patch, ...] = ()
    patch_reviewer_session: str = ""


@dataclass(frozen=True)
class RuntimeProof:
    suite: str
    candidate: str
    status: str
    executed: int
    failed: int = 0
    skipped: int = 0


@dataclass(frozen=True)
class ReviewReceipt:
    contract: ReviewContract
    verdict: str
    reviewer_session: str
    workflow: str
    runtime: tuple[RuntimeProof, ...]
    reviewed_candidate: str = ""
    checked_patches: tuple[str, ...] = ()
    patch_reviewer_session: str = ""


class ReviewAuthority(Protocol):
    """Host authenticates receipts and resolves sessions, never receipt labels."""
    def identity(self, session: str) -> Identity: ...
    def receipt(self, contract: ReviewContract) -> ReviewReceipt: ...
    def admit_dispatch(self, contract: ReviewContract, session: str) -> bool: ...


def _identity(authority: ReviewAuthority, session: str) -> Identity:
    value = authority.identity(session)
    if not isinstance(value, Identity) or not value.subject or not value.family:
        raise ReviewRefused("unresolved session identity")
    return value


def _git(repo: Path, *args: str) -> str:
    result = verify.git_bytes(repo, *args)
    if result.returncode != 0:
        raise ReviewRefused("candidate inspection failed")
    return result.stdout.decode("utf-8")


def _snapshot(repo: Path, contract: ReviewContract) -> tuple[str, tuple[str, ...]]:
    sha = verify.rev_parse_head(repo)
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", contract.candidate):
        raise ReviewRefused("full candidate identity required")
    if sha != contract.candidate:
        raise ReviewRefused("candidate changed")
    if verify.capture_index_flags(repo, exclude=())["unread"]:
        raise ReviewRefused("candidate index contains unread entries")
    if _git(repo, "status", "--porcelain", "--untracked-files=all"):
        raise ReviewRefused("candidate content is dirty")
    if not contract.workflows or len({p.root for p in contract.workflows}) != len(contract.workflows):
        raise ReviewRefused("complete workflow inventory required")
    digests = tuple(read_tree(p.root, pycache="refuse").digest for p in contract.workflows)
    if digests != tuple(p.digest for p in contract.workflows):
        raise ReviewRefused("workflow inventory changed")
    return sha, digests


def consume(repo: Path, contract: ReviewContract | None, authority: ReviewAuthority | None,
            *, scope: str, run: str, unit: str, dispatch_session: str | None = None) -> None:
    """Revalidate at every boundary, including after mutable authority calls."""
    try:
        if authority is None or contract is None:
            raise ReviewRefused("trusted authority and immutable contract required")
        if (contract.scope, contract.run, contract.unit) != (scope, run, unit):
            raise ReviewRefused("scope/run/unit mismatch")
        if not all((scope, run, unit, contract.builder_session, contract.reviewer_session)):
            raise ReviewRefused("incomplete contract")
        before = _snapshot(repo, contract)
        builder = _identity(authority, contract.builder_session)
        reviewer = _identity(authority, contract.reviewer_session)
        if builder.subject == reviewer.subject or builder.family == reviewer.family:
            raise ReviewRefused("reviewer is not independent of builder")
        if dispatch_session is not None:
            if dispatch_session != contract.reviewer_session or authority.admit_dispatch(
                contract, dispatch_session
            ) is not True:
                raise ReviewRefused("review dispatch not admitted")
        else:
            receipt = authority.receipt(contract)
            if not isinstance(receipt, ReviewReceipt) or receipt.contract != contract:
                raise ReviewRefused("receipt contract mismatch")
            if receipt.reviewer_session != contract.reviewer_session:
                raise ReviewRefused("receipt session mismatch")
            reviewed = contract.patches[0].parent if contract.patches else contract.candidate
            if receipt.reviewed_candidate != reviewed:
                raise ReviewRefused("source review candidate mismatch")
            if receipt.workflow != "bmad-code-review":
                raise ReviewRefused("official review required")
            if receipt.verdict != ("PASS-WITH-PATCHES" if contract.patches else "PASS"):
                raise ReviewRefused("review verdict does not authorize acceptance")
            if not contract.suites or len(set(contract.suites)) != len(contract.suites):
                raise ReviewRefused("complete runtime suite contract required")
            if tuple(p.suite for p in receipt.runtime) != contract.suites:
                raise ReviewRefused("runtime suite inventory mismatch")
            for proof in receipt.runtime:
                if (proof.candidate != contract.candidate or proof.status != "PASS"
                    or type(proof.executed) is not int or proof.executed <= 0
                    or proof.failed != 0 or proof.skipped != 0):
                    raise ReviewRefused("runtime proof incomplete")
            if receipt.checked_patches != tuple(p.commit for p in contract.patches):
                raise ReviewRefused("ordered patch inventory mismatch")
            if contract.patches:
                if receipt.patch_reviewer_session != contract.patch_reviewer_session:
                    raise ReviewRefused("patch reviewer mismatch")
                third = _identity(authority, contract.patch_reviewer_session)
                if third.family == builder.family or third.subject == builder.subject:
                    raise ReviewRefused("patch reviewer family is not independent")
                previous = contract.patches[0].parent
                for patch in contract.patches:
                    if not all(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha)
                               for sha in (patch.commit, patch.parent)):
                        raise ReviewRefused("full patch identity required")
                    patcher = _identity(authority, patch.patcher_session)
                    if third.family == patcher.family or third.subject == patcher.subject:
                        raise ReviewRefused("patch reviewer is the patcher")
                    if patch.parent != previous:
                        raise ReviewRefused("patch chain is not ordered")
                    parents = _git(repo, "rev-list", "--parents", "-n", "1", patch.commit).split()
                    if parents != [patch.commit, patch.parent]:
                        raise ReviewRefused("patch parent mismatch")
                    previous = patch.commit
                if previous != contract.candidate:
                    raise ReviewRefused("patch chain does not end at final candidate")
        if _snapshot(repo, contract) != before:
            raise ReviewRefused("candidate changed during authority lookup")
    except ReviewRefused:
        raise
    except Exception as exc:
        raise ReviewRefused(f"authority or evidence unavailable ({type(exc).__name__})") from exc
