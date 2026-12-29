"""One-line header with the workspace KPIs."""

from datetime import datetime

from rich.text import Text
from textual.widgets import Static

from navradar import __version__
from navradar.cli import ACCENT, BORDER, GREEN, RED, YELLOW
from navradar.exporters import format_age, format_size
from navradar.models import ScanSummary


class HeaderBar(Static):
    """Shows scan progress, then the totals of the finished scan."""

    # How often the "Cached 2m ago" text is brought up to date.
    REFRESH_SECONDS = 30

    def __init__(self) -> None:
        super().__init__()
        self._summary: ScanSummary | None = None

    def on_mount(self) -> None:
        self._show(Text("Scanning..."))
        self.set_interval(self.REFRESH_SECONDS, self._render_summary)

    def show_progress(self, done: int, total: int) -> None:
        self._summary = None
        self._show(Text(f"Scanning {done}/{total} repos..."))

    def show_summary(self, summary: ScanSummary) -> None:
        self._summary = summary
        self._render_summary()

    def _render_summary(self) -> None:
        summary = self._summary
        if summary is None:
            return
        health = summary.average_health
        self._show(
            Text(f"{summary.total_repos} {'repo' if summary.total_repos == 1 else 'repos'}"),
            Text(f"{summary.dirty_repos} dirty", style=YELLOW if summary.dirty_repos else ""),
            Text(f"{format_size(summary.total_bytes)} total"),
            Text.assemble(
                "Health: ",
                (f"{health:.0f}%", GREEN if health >= 100 else YELLOW if health >= 50 else RED),
            )
            if any(repo.has_health_score for repo in summary.repos)
            else Text("Health: -"),
            Text(_freshness(summary)),
        )

    def _show(self, *parts: Text) -> None:
        title = Text.assemble(("NAVRADAR", f"bold {ACCENT}"), f"  v{__version__}")
        # The separator is styled as a span: join() applies the base style of the
        # joining text to everything it joins.
        separator = Text.assemble(("  │  ", BORDER))
        self.update(separator.join([title, *parts]))


def _freshness(summary: ScanSummary) -> str:
    """Describe the age of the oldest result on screen."""
    oldest: datetime = min((repo.scanned_at for repo in summary.repos), default=summary.scanned_at)
    verb = "Cached" if any(repo.from_cache for repo in summary.repos) else "Scanned"
    return f"{verb} {format_age(oldest)}"
