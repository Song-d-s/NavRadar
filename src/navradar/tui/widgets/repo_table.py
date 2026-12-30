"""The main repository table."""

from pathlib import Path

from rich.text import Text
from textual import events
from textual.binding import Binding
from textual.widgets import DataTable

from navradar.cli import GREEN, MUTED, RED, YELLOW
from navradar.exporters import branch_label, format_age, format_size, printable, status_label
from navradar.models import RepoInfo

_STATUS_COLORS = {"CLEAN": GREEN, "BARE": MUTED, "ERROR": RED}
# Marks the column that takes up the free space.
_FILL = -1
# Label, width, width in a narrow table (0 hides the column) and right alignment.
_COLUMNS = (
    ("", 2, 2, False),  # health
    ("REPO", _FILL, _FILL, False),
    ("BRANCH", 16, 10, False),
    ("STATUS", 10, 6, False),
    ("↑↓", 7, 0, True),  # the detail panel shows this as well
    ("SIZE", 9, 7, True),
    ("LAST COMMIT", 11, 11, True),
)
_MIN_REPO_WIDTH = 12


class RepoTable(DataTable[Text]):
    """Repositories, one per row, with vim-style navigation."""

    BINDINGS = [
        Binding("enter", "app.toggle_detail", "Detail"),
        Binding("j", "cursor_down", "Down"),
        Binding("k", "cursor_up", "Up"),
        Binding("g,home", "first_row", "First", show=False),
        Binding("G,end", "last_row", "Last", show=False),
    ]

    def __init__(self) -> None:
        # "renderable" keeps the health and status colors in the selected row.
        super().__init__(cursor_type="row", cursor_foreground_priority="renderable")
        self._repos: list[RepoInfo] = []
        self._built_width = -1

    @property
    def selected_repo(self) -> RepoInfo | None:
        if 0 <= self.cursor_row < len(self._repos):
            return self._repos[self.cursor_row]
        return None

    def show_repos(self, repos: list[RepoInfo]) -> None:
        """Replace the rows, keeping the same repository selected if possible."""
        selected = self.selected_repo
        self._repos = repos
        self._rebuild(selected.path if selected is not None else None)

    def on_resize(self, event: events.Resize) -> None:
        # DataTable has no flexible columns, so they are rebuilt to fit.
        if self.scrollable_content_region.width != self._built_width:
            selected = self.selected_repo
            self._rebuild(selected.path if selected is not None else None)

    def _rebuild(self, selected: Path | None) -> None:
        self._built_width = self.scrollable_content_region.width
        widths = [width for _, width, _, _ in _COLUMNS]
        if self._free_width(widths) < _MIN_REPO_WIDTH:
            widths = [narrow for _, _, narrow, _ in _COLUMNS]
        repo_width = max(_MIN_REPO_WIDTH, self._free_width(widths))

        self.clear(columns=True)
        for (label, _, _, right), width in zip(_COLUMNS, widths, strict=True):
            if width:
                self.add_column(
                    Text(label, justify="right" if right else "left"),
                    width=repo_width if width == _FILL else width,
                )
        cursor = 0
        for index, repo in enumerate(self._repos):
            cells = zip(_cells(repo), widths, strict=True)
            self.add_row(*(cell for cell, width in cells if width), key=str(repo.path))
            if repo.path == selected:
                cursor = index
        self.move_cursor(row=cursor)

    def _free_width(self, widths: list[int]) -> int:
        shown = [width for width in widths if width]
        fixed = sum(width for width in shown if width != _FILL)
        return self._built_width - fixed - 2 * self.cell_padding * len(shown)

    def action_first_row(self) -> None:
        self.move_cursor(row=0)

    def action_last_row(self) -> None:
        self.move_cursor(row=self.row_count - 1)


def _cells(repo: RepoInfo) -> list[Text]:
    score = repo.health.score
    status = status_label(repo)
    git = repo.git
    tracking = (
        Text(f"↑{git.ahead} ↓{git.behind}", justify="right")
        if git.ahead or git.behind
        else Text("·", style=MUTED, justify="right")
    )
    return [
        Text("●", style=GREEN if score == 100 else YELLOW if score >= 50 else RED)
        if repo.has_health_score
        else Text("-", style=MUTED),
        Text(printable(repo.name), no_wrap=True, overflow="ellipsis"),
        Text(branch_label(repo), no_wrap=True, overflow="ellipsis"),
        Text(status, style=_STATUS_COLORS.get(status, YELLOW)),
        tracking,
        Text(format_size(repo.disk.total_bytes), justify="right"),
        Text(format_age(git.last_commit_at), justify="right"),
    ]
