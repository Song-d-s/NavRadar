"""Side panel with the details of the selected repository."""

from pathlib import Path

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import VerticalScroll
from textual.widgets import Static

from navradar.cli import ACCENT, GREEN, MUTED, RED
from navradar.exporters import branch_label, format_age, format_size, printable
from navradar.models import DiskUsage, GitStatus, HealthCheck, RepoInfo


class DetailPanel(VerticalScroll, can_focus=False):
    def compose(self) -> ComposeResult:
        yield Static(id="detail")

    def show_repo(self, repo: RepoInfo | None) -> None:
        text = Text("No repository selected.", style=MUTED) if repo is None else _details(repo)
        self.query_one("#detail", Static).update(text)


def _details(repo: RepoInfo) -> Text:
    lines = [
        Text.assemble(("SELECTED: ", "bold"), (printable(repo.name), f"bold {ACCENT}")),
        _field("Path", _shorten_home(repo.path)),
        _field("Remote", repo.git.remote_url or "none"),
        _field("Branch", f"{branch_label(repo)}  ↑{repo.git.ahead} ↓{repo.git.behind}"),
        *_git_lines(repo.git),
        Text(),
        *_disk_lines(repo.disk),
        Text(),
        *(_health_lines(repo.health) if repo.has_health_score else _bare_health_lines()),
    ]
    return Text("\n").join(lines)


def _field(label: str, value: str, style: str = "") -> Text:
    return Text.assemble((f"{label}: ", MUTED), (printable(value), style))


def _shorten_home(path: Path) -> str:
    home = Path.home()
    return f"~/{path.relative_to(home)}" if path.is_relative_to(home) else str(path)


def _git_lines(git: GitStatus) -> list[Text]:
    if git.error_message is not None:
        return [_field("Error", git.error_message, RED)]
    lines = [
        _field("Commit", f'{git.commit_hash} "{git.commit_message}"')
        if git.commit_hash
        else _field("Commit", "none"),
        _field("Committed", format_age(git.last_commit_at)),
    ]
    if git.is_dirty:
        counts = (
            (git.staged_count, "staged"),
            (git.modified_count, "modified"),
            (git.untracked_count, "untracked"),
        )
        lines.append(_field("Changes", ", ".join(f"{n} {what}" for n, what in counts if n)))
    return lines


def _disk_lines(disk: DiskUsage) -> list[Text]:
    largest_first = sorted(disk.artifacts.items(), key=lambda item: -item[1])
    sizes = [("Total", disk.total_bytes), (".git", disk.git_dir_bytes), *largest_first]
    width = max(len(name) for name, _ in sizes) + 1
    lines = [Text("DISK BREAKDOWN", style="bold")]
    for name, size in sizes:
        lines.append(Text.assemble((f"  {name + ':':<{width}} ", MUTED), format_size(size)))
    return lines


def _bare_health_lines() -> list[Text]:
    return [
        Text("HEALTH CHECKS (-)", style="bold"),
        Text("  Not applicable to bare repositories.", style=MUTED),
    ]


def _health_lines(health: HealthCheck) -> list[Text]:
    items = (
        ("README", health.has_readme),
        (".gitignore", health.has_gitignore),
        ("LICENSE", health.has_license),
    )
    lines = []
    present = 0
    for name, found in items:
        if found:
            present += 1
            lines.append(Text.assemble(("  ✓ ", GREEN), name))
        elif name in health.missing_items:
            lines.append(Text.assemble(("  ✗ ", RED), f"{name} (missing)"))
        else:
            lines.append(Text(f"  - {name} (not required)", style=MUTED))
    total = present + len(health.missing_items)
    return [Text(f"HEALTH CHECKS ({present}/{total})", style="bold"), *lines]
