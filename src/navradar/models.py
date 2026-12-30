"""Core immutable data models shared across NavRadar."""

import re
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

_SURROGATES = re.compile(r"[\ud800-\udfff]")


def replace_undecodable(text: str) -> str:
    """Replace the parts of a file name that are not valid UTF-8.

    Python represents them as surrogates, which cannot be printed or encoded.
    """
    return _SURROGATES.sub("\N{REPLACEMENT CHARACTER}", text)


# A path that always serializes, even if its name is not valid UTF-8.
SerializablePath = Annotated[
    Path,
    PlainSerializer(lambda path: replace_undecodable(str(path)), return_type=str, when_used="json"),
]


class RepoState(StrEnum):
    CLEAN = "clean"
    DIRTY = "dirty"
    DETACHED = "detached"
    BARE = "bare"
    ERROR = "error"


class GitStatus(BaseModel):
    model_config = ConfigDict(frozen=True)

    state: RepoState
    branch: str | None = None
    commit_hash: str | None = None
    commit_message: str | None = None
    last_commit_at: datetime | None = None
    remote_url: str | None = None
    staged_count: int = 0
    modified_count: int = 0
    untracked_count: int = 0
    ahead: int = 0
    behind: int = 0
    error_message: str | None = None

    @property
    def is_dirty(self) -> bool:
        return (self.staged_count + self.modified_count + self.untracked_count) > 0


class DiskUsage(BaseModel):
    model_config = ConfigDict(frozen=True)

    total_bytes: int = Field(ge=0)
    git_dir_bytes: int = Field(ge=0)
    artifacts: dict[str, int] = Field(default_factory=dict)

    @property
    def artifact_total_bytes(self) -> int:
        return sum(self.artifacts.values())


class HealthCheck(BaseModel):
    model_config = ConfigDict(frozen=True)

    has_readme: bool
    has_license: bool
    has_gitignore: bool
    missing_items: list[str] = Field(default_factory=list)
    score: int = Field(ge=0, le=100)


class RepoInfo(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    path: SerializablePath
    git: GitStatus
    disk: DiskUsage
    health: HealthCheck
    scanned_at: datetime
    from_cache: bool = False

    @property
    def has_health_score(self) -> bool:
        """Bare repositories have no working files to check."""
        return self.git.state is not RepoState.BARE

    @property
    def is_unhealthy(self) -> bool:
        return self.has_health_score and self.health.score < 100


class ScanSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    roots: list[SerializablePath]
    repos: list[RepoInfo]
    total_repos: int
    dirty_repos: int
    unhealthy_repos: int
    total_bytes: int
    average_health: float
    duration_ms: int
    scanned_at: datetime
