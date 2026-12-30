"""Filter selection and live search."""

from enum import StrEnum

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.message import Message
from textual.widgets import Input, Static

from navradar.cli import ACCENT, MUTED
from navradar.exporters import branch_label
from navradar.models import RepoInfo


class FilterMode(StrEnum):
    ALL = "all"
    DIRTY = "dirty"
    UNHEALTHY = "unhealthy"
    HEAVY = "heavy"


class SearchInput(Input):
    BINDINGS = [Binding("escape,enter", "leave", "Back to table")]

    class Left(Message):
        """The user is done typing."""

    def action_leave(self) -> None:
        self.post_message(self.Left())


class FilterBar(Horizontal):
    """Holds the filter mode and search text and applies them to repositories."""

    class Changed(Message):
        """The mode or the search text changed."""

    def __init__(self, heavy_threshold_mb: int) -> None:
        super().__init__()
        self._heavy_threshold_mb = heavy_threshold_mb
        self.mode = FilterMode.ALL

    def compose(self) -> ComposeResult:
        yield Static(self._mode_text(), id="filter-modes")
        yield Static("Search (/):", id="search-label")
        yield SearchInput(placeholder="name, path, branch", id="search", compact=True)

    @property
    def search(self) -> str:
        return self.query_one(SearchInput).value.strip()

    def set_mode(self, mode: FilterMode) -> None:
        self.mode = mode
        self.query_one("#filter-modes", Static).update(self._mode_text())
        self.post_message(self.Changed())

    def cycle_mode(self) -> None:
        modes = list(FilterMode)
        self.set_mode(modes[(modes.index(self.mode) + 1) % len(modes)])

    def focus_search(self) -> None:
        self.query_one(SearchInput).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        event.stop()
        self.post_message(self.Changed())

    def apply(self, repos: list[RepoInfo]) -> list[RepoInfo]:
        needle = self.search.casefold()
        return [repo for repo in repos if self._mode_matches(repo) and _contains(repo, needle)]

    def _mode_matches(self, repo: RepoInfo) -> bool:
        match self.mode:
            case FilterMode.ALL:
                return True
            case FilterMode.DIRTY:
                return repo.git.is_dirty
            case FilterMode.UNHEALTHY:
                return repo.is_unhealthy
            case FilterMode.HEAVY:
                return repo.disk.total_bytes > self._heavy_threshold_mb * 1024 * 1024

    def _mode_text(self) -> Text:
        labels = {
            FilterMode.ALL: ("All", "a"),
            FilterMode.DIRTY: ("Dirty", "d"),
            FilterMode.UNHEALTHY: ("Unhealthy", "u"),
            FilterMode.HEAVY: (f"Heavy >{self._heavy_threshold_mb}MB", "h"),
        }
        text = Text("Filter:")
        for mode, (label, key) in labels.items():
            style = f"bold {ACCENT}" if mode is self.mode else MUTED
            text.append(f" [{label}]", style=style)
            text.append(f" ({key})", style=MUTED)
        return text


def _contains(repo: RepoInfo, needle: str) -> bool:
    haystacks = (repo.name, str(repo.path), branch_label(repo))
    return any(needle in text.casefold() for text in haystacks)
