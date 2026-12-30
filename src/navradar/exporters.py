"""JSON and Markdown reports, and the text formatting shared by all outputs."""

import re
from datetime import UTC, datetime

from navradar.models import RepoInfo, RepoState, ScanSummary, replace_undecodable

_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_MARKDOWN_SPECIAL = re.compile(r"([\\`*_\[\]<>|~&])")


def printable(text: str) -> str:
    """Make text from a repository safe to show on one line of a terminal.

    File names and commit messages can contain newlines and escape sequences.
    """
    return _CONTROL_CHARACTERS.sub("\N{REPLACEMENT CHARACTER}", replace_undecodable(text))


def format_size(size: int) -> str:
    """Format bytes with three significant digits, such as ``1.42 GB``."""
    if size < 1024:
        return f"{size} B"
    value = float(size)
    unit = "B"
    for unit in ("KB", "MB", "GB", "TB"):  # noqa: B007 - used after the loop
        value /= 1024
        if value < 1024:
            break
    decimals = 2 if value < 10 else 1 if value < 100 else 0
    return f"{value:.{decimals}f} {unit}"


def format_age(moment: datetime | None, now: datetime | None = None) -> str:
    """Format a time relative to now, such as ``3d ago``."""
    if moment is None:
        return "never"
    seconds = ((now or datetime.now(UTC)) - moment).total_seconds()
    if seconds < 60:
        return "just now"
    for size, suffix in ((365 * 86400, "y"), (30 * 86400, "mo"), (86400, "d"), (3600, "h")):
        if seconds >= size:
            return f"{int(seconds // size)}{suffix} ago"
    return f"{int(seconds // 60)}m ago"


def status_label(repo: RepoInfo) -> str:
    """Return the status shown to users. ``DIRTY*`` means untracked files."""
    if repo.git.state in (RepoState.ERROR, RepoState.BARE):
        return repo.git.state.value.upper()
    if not repo.git.is_dirty:
        return "CLEAN"
    return "DIRTY*" if repo.git.untracked_count else "DIRTY"


def branch_label(repo: RepoInfo) -> str:
    """Return the branch name, or ``@<sha>`` for a detached HEAD."""
    if repo.git.branch is not None:
        return repo.git.branch
    return f"@{repo.git.commit_hash}" if repo.git.commit_hash else "-"


def export_json(summary: ScanSummary, indent: int = 2) -> str:
    return summary.model_dump_json(indent=indent)


def export_markdown(summary: ScanSummary) -> str:
    """Render the summary as GitHub-flavored Markdown.

    Times are absolute (UTC), because a saved report outlives "2h ago".
    """
    lines = [
        "# NavRadar Report",
        "",
        f"- **Generated:** {_format_time(summary.scanned_at)}",
        f"- **Roots:** {', '.join(_escape(str(root)) for root in summary.roots)}",
        "",
        "## Summary",
        "",
        *_table(
            ["Repositories", "Dirty", "Unhealthy", "Total size", "Average health"],
            "rrrrr",
            [
                [
                    str(summary.total_repos),
                    str(summary.dirty_repos),
                    str(summary.unhealthy_repos),
                    format_size(summary.total_bytes),
                    f"{summary.average_health:g}%"
                    if any(repo.has_health_score for repo in summary.repos)
                    else "-",
                ]
            ],
        ),
        "",
        "## Repositories",
        "",
    ]
    if not summary.repos:
        lines.append("No Git repositories found.")
        return "\n".join(lines)

    lines += _table(
        [
            "Repository",
            "Branch",
            "Status",
            "Ahead/Behind",
            "Size",
            "Artifacts",
            "Last commit",
            "Health",
            "Missing",
            "Path",
        ],
        "lllrrrlrll",
        [_repo_row(repo) for repo in summary.repos],
    )
    errors = [repo for repo in summary.repos if repo.git.error_message]
    if errors:
        lines += ["", "## Errors", ""]
        lines += [
            f"- **{_escape(repo.name)}:** {_escape(repo.git.error_message or '')}"
            for repo in errors
        ]
    return "\n".join(lines)


def _repo_row(repo: RepoInfo) -> list[str]:
    return [
        _escape(repo.name),
        _escape(branch_label(repo)),
        _escape(status_label(repo)),
        f"{repo.git.ahead}/{repo.git.behind}",
        format_size(repo.disk.total_bytes),
        format_size(repo.disk.artifact_total_bytes),
        _format_time(repo.git.last_commit_at) if repo.git.last_commit_at else "never",
        f"{repo.health.score}%" if repo.has_health_score else "-",
        (", ".join(repo.health.missing_items) or "-") if repo.has_health_score else "-",
        _escape(str(repo.path)),
    ]


def _table(headers: list[str], alignment: str, rows: list[list[str]]) -> list[str]:
    markers = ["---:" if side == "r" else "---" for side in alignment]
    return [f"| {' | '.join(cells)} |" for cells in (headers, markers, *rows)]


def _format_time(moment: datetime) -> str:
    return f"{moment.astimezone(UTC):%Y-%m-%d %H:%M} UTC"


def _escape(text: str) -> str:
    """Escape Markdown, and fold whitespace so that a cell stays on one line."""
    return _MARKDOWN_SPECIAL.sub(r"\\\1", printable(" ".join(text.split())))
