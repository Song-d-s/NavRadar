"""Command-line interface."""

import sqlite3
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer
from rich import box
from rich.console import Console
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn
from rich.table import Table
from rich.text import Text
from typer.core import TyperGroup

from navradar import __version__
from navradar.cache import CacheStats, ScanCache
from navradar.config import (
    ConfigError,
    NavRadarConfig,
    load_config,
    render_config,
    render_default_config,
)
from navradar.exporters import (
    branch_label,
    export_json,
    export_markdown,
    format_age,
    format_size,
    printable,
    status_label,
)
from navradar.git_inspector import GitNotFoundError, ensure_git_available
from navradar.models import RepoInfo, RepoState, ScanSummary
from navradar.paths import get_cache_db_path, get_config_file
from navradar.scanner import scan_workspace

EXIT_RUNTIME_ERROR = 1
EXIT_USAGE_ERROR = 2

GREEN = "#3fb950"
YELLOW = "#d29922"
RED = "#f85149"
MUTED = "#8b949e"
ACCENT = "#58a6ff"
FOREGROUND = "#e6edf3"
BACKGROUND = "#0d1117"
BORDER = "#30363d"


class _RootGroup(TyperGroup):
    """Accept both ``navradar [ROOT_PATHS]...`` and ``navradar COMMAND``.

    A variadic argument on a group normally swallows the command name, so the
    arguments are left out of parsing when a command is being called.
    """

    _CALLS_COMMAND = "navradar.calls_command"

    def parse_args(self, ctx: Any, args: list[str]) -> list[str]:
        if self._first_positional(args) in self.commands:
            ctx.meta[self._CALLS_COMMAND] = True
        else:
            # Allow options after the paths, as in "navradar ~/dev --no-cache".
            ctx.allow_interspersed_args = True
        return super().parse_args(ctx, args)

    def get_params(self, ctx: Any) -> list[Any]:
        params = super().get_params(ctx)
        if ctx.meta.get(self._CALLS_COMMAND):
            return [param for param in params if param.param_type_name != "argument"]
        return params

    def _first_positional(self, args: list[str]) -> str | None:
        takes_value = {
            name
            for param in self.params
            if param.param_type_name == "option" and not getattr(param, "is_flag", False)
            for name in param.opts
        }
        remaining = iter(args)
        for arg in remaining:
            if arg == "--":
                return None
            if not arg.startswith("-"):
                return arg
            if arg in takes_value:
                next(remaining, None)
        return None


app = typer.Typer(
    name="navradar",
    cls=_RootGroup,
    add_completion=False,
    pretty_exceptions_show_locals=False,
)
cache_app = typer.Typer(help="Inspect or clear the scan cache.", no_args_is_help=True)
app.add_typer(cache_app, name="cache")
config_app = typer.Typer(help="Create, locate or show the configuration.", no_args_is_help=True)
app.add_typer(config_app, name="config")


class SortField(StrEnum):
    NAME = "name"
    SIZE = "size"
    MODIFIED = "modified"
    HEALTH = "health"
    STATUS = "status"


def sort_repos(repos: list[RepoInfo], field: SortField, descending: bool = False) -> list[RepoInfo]:
    """Sort repositories, with ties always in ascending name order."""
    never = datetime.min.replace(tzinfo=UTC)
    keys: dict[SortField, Callable[[RepoInfo], Any]] = {
        SortField.NAME: lambda repo: repo.name.casefold(),
        SortField.SIZE: lambda repo: repo.disk.total_bytes,
        SortField.MODIFIED: lambda repo: repo.git.last_commit_at or never,
        SortField.HEALTH: lambda repo: repo.health.score,
        SortField.STATUS: status_label,
    }
    by_name = sorted(repos, key=lambda repo: (repo.name.casefold(), str(repo.path)))
    return sorted(by_name, key=keys[field], reverse=descending)


class ReportFormat(StrEnum):
    MARKDOWN = "markdown"
    MD = "md"
    JSON = "json"


# --- Shared command steps ---------------------------------------------------


def _fail(message: str, code: int = EXIT_RUNTIME_ERROR) -> NoReturn:
    typer.echo(f"Error: {message}", err=True)
    raise typer.Exit(code)


def _load_config(path: Path | None, max_depth: int | None) -> NavRadarConfig:
    try:
        config = load_config(path)
    except ConfigError as exc:
        _fail(str(exc))
    if max_depth is None:
        return config
    scan = config.scan.model_copy(update={"max_depth": max_depth})
    return config.model_copy(update={"scan": scan})


def _resolve_roots(arguments: list[Path] | None, config: NavRadarConfig) -> list[Path]:
    """Return the roots to scan. Paths given as arguments are already validated."""
    if arguments:
        return arguments
    existing = [root for root in config.scan.roots if root.is_dir()]
    missing = [str(root) for root in config.scan.roots if root not in existing]
    if not existing:
        _fail(f"no configured scan root exists: {', '.join(missing)}", EXIT_USAGE_ERROR)
    for root in missing:
        typer.echo(f"Warning: skipping missing scan root {root}", err=True)
    return existing


def _run_scan(roots: list[Path], config: NavRadarConfig, use_cache: bool) -> ScanSummary:
    """Scan with a progress bar on stderr, shown only in a terminal."""
    console = Console(stderr=True)
    columns = (TextColumn("Scanning"), BarColumn(), MofNCompleteColumn())
    try:
        with Progress(
            *columns, console=console, transient=True, disable=not console.is_terminal
        ) as progress:
            task = progress.add_task("scan", total=None)
            return scan_workspace(
                roots,
                config,
                use_cache=use_cache,
                on_progress=lambda done, total: progress.update(task, completed=done, total=total),
            )
    except GitNotFoundError as exc:
        _fail(str(exc))


# --- Commands ---------------------------------------------------------------


def _print_version(requested: bool) -> None:
    if requested:
        typer.echo(f"navradar {__version__}")
        raise typer.Exit


RootPaths = Annotated[
    list[Path] | None,
    typer.Argument(
        exists=True,
        file_okay=False,
        help="Directories to scan. Defaults to scan.roots from the config, or '.'.",
    ),
]
MaxDepth = Annotated[
    int | None,
    typer.Option("--max-depth", "-d", min=0, help="Maximum depth. Defaults to the config, or 4."),
]
NoCache = Annotated[
    bool, typer.Option("--no-cache", help="Ignore cached entries and rescan everything.")
]
ConfigPath = Annotated[
    Path | None, typer.Option("--config", "-c", help="Path to a TOML config file.")
]


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    root_paths: RootPaths = None,
    max_depth: MaxDepth = None,
    no_cache: NoCache = False,
    config_path: ConfigPath = None,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_print_version,
            is_eager=True,
            help="Print the version and exit.",
        ),
    ] = False,
) -> None:
    """Scan local directories for Git repositories and report their state.

    Without a command, this opens the interactive dashboard.
    """
    if ctx.invoked_subcommand is not None:
        if max_depth is not None or no_cache or config_path is not None:
            ctx.fail(f"options must come after the command: navradar {ctx.invoked_subcommand} ...")
        return

    config = _load_config(config_path, max_depth)
    roots = _resolve_roots(root_paths, config)
    try:
        ensure_git_available()
    except GitNotFoundError as exc:
        _fail(str(exc))
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        _fail("the dashboard needs a terminal; use 'navradar scan' instead")

    # Imported here because the TUI uses this module, and to keep commands fast.
    from navradar.tui.app import NavRadarApp

    NavRadarApp(roots, config, use_cache=not no_cache).run()


@app.command()
def scan(
    root_paths: RootPaths = None,
    max_depth: MaxDepth = None,
    no_cache: NoCache = False,
    dirty_only: Annotated[
        bool,
        typer.Option("--dirty-only", help="Show only repos with changes or untracked files."),
    ] = False,
    sort: Annotated[SortField, typer.Option("--sort", "-s", help="Sort field.")] = SortField.NAME,
    desc: Annotated[bool, typer.Option("--desc", help="Reverse the sort order.")] = False,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print the scan summary as JSON.")
    ] = False,
    config_path: ConfigPath = None,
) -> None:
    """Scan for repositories and print a table or JSON.

    --dirty-only limits the listed repositories. The totals always describe the
    whole scan.
    """
    config = _load_config(config_path, max_depth)
    summary = _run_scan(_resolve_roots(root_paths, config), config, use_cache=not no_cache)
    repos = [repo for repo in summary.repos if repo.git.is_dirty or not dirty_only]
    repos = sort_repos(repos, sort, desc)
    if as_json:
        typer.echo(export_json(summary.model_copy(update={"repos": repos})))
    else:
        _print_summary(summary, repos)


def _print_summary(summary: ScanSummary, repos: list[RepoInfo]) -> None:
    console = Console()
    if summary.total_repos == 0:
        console.print("No Git repositories found.")
        return
    if repos:
        console.print(_build_table(repos))
        for repo in repos:
            if repo.git.state is RepoState.ERROR and repo.git.error_message:
                detail = printable(f"{repo.name}: {repo.git.error_message}")
                console.print(Text(detail), soft_wrap=True)
    else:
        console.print("No repositories with uncommitted changes.")
    noun = "repo" if summary.total_repos == 1 else "repos"
    health = (
        f"{summary.average_health:.0f}%" if any(r.has_health_score for r in summary.repos) else "-"
    )
    console.print(
        f"{summary.total_repos} {noun} | {summary.dirty_repos} dirty | "
        f"{format_size(summary.total_bytes)} total | health {health} | "
        f"{summary.duration_ms / 1000:.2f}s",
        style=MUTED,
        highlight=False,
    )


def _build_table(repos: list[RepoInfo]) -> Table:
    table = Table(box=box.SIMPLE_HEAD, pad_edge=False)
    table.add_column("REPO", overflow="fold")
    table.add_column("BRANCH", overflow="fold")
    table.add_column("STATUS", no_wrap=True)
    table.add_column("↑↓", no_wrap=True, justify="right")
    table.add_column("SIZE", no_wrap=True, justify="right")
    table.add_column("LAST COMMIT", no_wrap=True, justify="right")
    table.add_column("HEALTH", no_wrap=True, justify="right")
    status_styles = {"CLEAN": GREEN, "BARE": MUTED, "ERROR": RED}
    for repo in repos:
        status = status_label(repo)
        score = repo.health.score
        git = repo.git
        # Text, unlike str, is not parsed for markup such as "[red]".
        table.add_row(
            Text(printable(repo.name)),
            Text(branch_label(repo)),
            Text(status, style=status_styles.get(status, YELLOW)),
            Text(f"↑{git.ahead} ↓{git.behind}")
            if git.ahead or git.behind
            else Text("·", style=MUTED),
            Text(format_size(repo.disk.total_bytes)),
            Text(format_age(git.last_commit_at)),
            Text(f"{score}%", style=GREEN if score == 100 else YELLOW if score >= 50 else RED)
            if repo.has_health_score
            else Text("-", style=MUTED),
        )
    return table


@app.command()
def report(
    root_paths: RootPaths = None,
    report_format: Annotated[
        ReportFormat, typer.Option("--format", "-f", help="Output format. 'md' means markdown.")
    ] = ReportFormat.MARKDOWN,
    output: Annotated[
        Path | None,
        typer.Option(
            "--output", "-o", dir_okay=False, help="Write to a file instead of standard output."
        ),
    ] = None,
    no_cache: NoCache = False,
    max_depth: MaxDepth = None,
    config_path: ConfigPath = None,
) -> None:
    """Export a scan report as Markdown or JSON."""
    # Checked first, so that a typo does not cost a whole scan.
    if output is not None and not output.parent.is_dir():
        _fail(f"output directory does not exist: {output.parent}", EXIT_USAGE_ERROR)
    config = _load_config(config_path, max_depth)
    summary = _run_scan(_resolve_roots(root_paths, config), config, use_cache=not no_cache)
    summary = summary.model_copy(update={"repos": sort_repos(summary.repos, SortField.NAME)})
    export = export_json if report_format is ReportFormat.JSON else export_markdown
    text = export(summary)
    if output is None:
        typer.echo(text)
        return
    try:
        output.write_text(text + "\n", encoding="utf-8")
    except OSError as exc:
        _fail(f"cannot write report: {exc}")
    typer.echo(printable(f"Report written to {output}"), err=True)


@cache_app.command("status")
def cache_status() -> None:
    """Show the location, size and contents of the cache."""
    db_path = get_cache_db_path()
    # Opening the cache would create it, so an absent one is reported as empty.
    stats = CacheStats(db_path=db_path, size_bytes=0, repo_count=0)
    if db_path.exists():
        try:
            with ScanCache(db_path) as cache:
                stats = cache.get_stats()
        except (OSError, sqlite3.Error) as exc:
            _fail(f"cannot read cache {db_path}: {exc}")
    last_scan = stats.last_scan_at
    typer.echo(f"Database:     {stats.db_path}")
    typer.echo(f"Size:         {format_size(stats.size_bytes)}")
    typer.echo(f"Cached repos: {stats.repo_count}")
    typer.echo(
        "Last scan:    "
        + (f"{last_scan.astimezone():%Y-%m-%d %H:%M:%S}" if last_scan is not None else "never")
    )


@cache_app.command("clear")
def cache_clear() -> None:
    """Remove all cached scan results."""
    db_path = get_cache_db_path()
    removed = 0
    if db_path.exists():
        try:
            with ScanCache(db_path) as cache:
                removed = cache.clear()
        except (OSError, sqlite3.Error) as exc:
            _fail(f"cannot clear cache {db_path}: {exc}")
    typer.echo(f"Removed {removed} cached {'repo' if removed == 1 else 'repos'}.")


@config_app.command("init")
def config_init(
    force: Annotated[bool, typer.Option("--force", help="Overwrite an existing file.")] = False,
) -> None:
    """Write a documented default config file."""
    path = get_config_file()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Mode "x" fails if the file exists, without a gap between check and write.
        with path.open("w" if force else "x", encoding="utf-8") as handle:
            handle.write(render_default_config())
    except FileExistsError:
        _fail(f"{path} already exists; use --force to overwrite it")
    except OSError as exc:
        _fail(f"cannot write config file: {exc}")
    typer.echo(f"Created {path}")
    typer.echo("Edit scan.roots in it to list the directories you want to scan.")


@config_app.command("path")
def config_path_command() -> None:
    """Print the path of the config file, whether or not it exists."""
    typer.echo(str(get_config_file()))


@config_app.command("show")
def config_show() -> None:
    """Print the effective configuration, including defaults, as TOML."""
    config = _load_config(None, None)
    path = get_config_file()
    typer.echo(f"# {path}" if path.exists() else f"# Defaults ({path} does not exist)")
    typer.echo(render_config(config), nl=False)
