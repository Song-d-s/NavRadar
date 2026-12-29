"""Shared pytest fixtures."""

import os
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Protocol

import pytest

# Valid Linux directory names that are easy to mishandle.
ODD_NAMES = [
    "日本語 プロジェクト",
    " spaces around ",
    "new\nline",
    "escape\x1b[31mred",
    "quo'te\"$HOME`x`",
    "-dash",
    os.fsdecode(b"caf\xe9"),  # not valid UTF-8
]


class GitRepoFactory(Protocol):
    def __call__(
        self,
        name: str = "repo",
        *,
        files: Mapping[str, str] | None = None,
        commit: bool = True,
        bare: bool = False,
    ) -> Path: ...


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def git_repo_factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> GitRepoFactory:
    """Create throwaway Git repositories isolated from the user's Git config."""
    # Drop inherited variables such as GIT_DIR, which would redirect commands.
    for key in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Test User")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "test@example.com")

    def factory(
        name: str = "repo",
        *,
        files: Mapping[str, str] | None = None,
        commit: bool = True,
        bare: bool = False,
    ) -> Path:
        """Create a repo under ``tmp_path``.

        ``files`` maps relative paths to contents. With ``commit=True`` they are
        committed (an empty commit if there are none), otherwise left untracked.
        """
        if bare and (files or commit):
            raise ValueError("a bare repository needs commit=False and no files")
        repo = tmp_path / name
        repo.mkdir(parents=True)
        _git(repo, "init", "--initial-branch=main", *(["--bare"] if bare else []))
        for relative, content in (files or {}).items():
            target = repo / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        if commit:
            _git(repo, "add", "--all")
            _git(repo, "commit", "--allow-empty", "-m", "initial commit")
        return repo

    return factory


@pytest.fixture
def mixed_bare_workspace(git_repo_factory: GitRepoFactory) -> Path:
    healthy = git_repo_factory(
        "mixed/healthy", files={"README.md": "x", "LICENSE": "x", ".gitignore": "x"}
    )
    git_repo_factory("mixed/unhealthy")
    git_repo_factory("mixed/hub/.bare", bare=True, commit=False)
    root = healthy.parent
    (root / "hub" / ".git").write_text("gitdir: ./.bare\n")
    return root
