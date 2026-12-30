"""Tests for the command-line interface."""

import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from conftest import ODD_NAMES, GitRepoFactory
from typer.testing import CliRunner

from navradar import __version__, cli, scanner
from navradar.cli import app
from navradar.config import NavRadarConfig, load_config, render_default_config
from navradar.models import GitStatus, RepoState, ScanSummary
from navradar.paths import get_cache_db_path, get_config_file
from navradar.tui.app import NavRadarApp

runner = CliRunner()


@pytest.fixture(autouse=True)
def environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg-cache"))
    monkeypatch.setenv("COLUMNS", "120")
    monkeypatch.setenv("NO_COLOR", "1")


@pytest.fixture
def root(git_repo_factory: GitRepoFactory) -> Path:
    """Three repos whose order differs for each sort field."""
    alpha = git_repo_factory("ws/alpha", files={"README.md": "x", "big.bin": "x" * 200_000})
    git_repo_factory("ws/Beta", files={"README.md": "x", "LICENSE": "x", ".gitignore": "x"})
    git_repo_factory("ws/gamma", commit=False)
    (alpha / "new.txt").write_text("x")
    return alpha.parent


@pytest.fixture
def launches(monkeypatch: pytest.MonkeyPatch) -> list[NavRadarApp]:
    """Pretend to be in a terminal and record dashboard launches."""
    apps: list[NavRadarApp] = []

    class Terminal:
        def isatty(self) -> bool:
            return True

    class FakeSys:
        stdin = stdout = Terminal()

    monkeypatch.setattr(cli, "sys", FakeSys)
    monkeypatch.setattr(NavRadarApp, "run", lambda self: apps.append(self))
    return apps


def scan_json(*args: str) -> ScanSummary:
    result = runner.invoke(app, ["scan", "--json", *args])
    assert result.exit_code == 0, result.output
    return ScanSummary.model_validate_json(result.stdout)


def write_config(content: str) -> None:
    path = get_config_file()
    path.parent.mkdir(parents=True)
    path.write_text(content)


@pytest.mark.parametrize("flag", ["--version", "-V"])
def test_version(flag: str) -> None:
    result = runner.invoke(app, [flag])
    assert result.exit_code == 0
    assert result.stdout == f"navradar {__version__}\n"


def test_runs_as_a_module() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "navradar", "--version"], check=True, capture_output=True, text=True
    )
    assert result.stdout == f"navradar {__version__}\n"


def test_scan_prints_a_table(root: Path) -> None:
    result = runner.invoke(app, ["scan", str(root)])
    assert result.exit_code == 0
    rows = [line for line in result.stdout.splitlines() if line.strip()]
    lines = {line.split()[0]: line for line in rows}
    assert "main" in lines["alpha"]
    assert "DIRTY*" in lines["alpha"]
    assert "33%" in lines["alpha"]
    assert "CLEAN" in lines["Beta"]
    assert "never" in lines["gamma"]
    assert rows[-2] == lines["gamma"]
    assert rows[-1].startswith("3 repos | 1 dirty")


def test_scan_prints_errors_below_the_table(git_repo_factory: GitRepoFactory) -> None:
    root = git_repo_factory("ws/healthy").parent
    (root / "broken" / ".git").mkdir(parents=True)
    broken, _ = scan_json(str(root)).repos
    assert broken.git.error_message

    result = runner.invoke(app, ["scan", str(root)])
    assert result.exit_code == 0
    rows = [line for line in result.stdout.splitlines() if line.strip()]
    broken_row, healthy_row, detail, totals = rows[-4:]
    assert "ERROR" in broken_row
    assert "CLEAN" in healthy_row
    assert detail == f"broken: {broken.git.error_message}"
    assert totals.startswith("2 repos |")


def test_scan_dirty_only_omits_filtered_error_details(git_repo_factory: GitRepoFactory) -> None:
    root = git_repo_factory("ws/healthy").parent
    (root / "broken" / ".git").mkdir(parents=True)
    (root / "healthy" / "untracked.txt").write_text("x")

    result = runner.invoke(app, ["scan", str(root), "--dirty-only", "--no-cache"])
    assert result.exit_code == 0
    assert "healthy" in result.stdout
    assert "broken" not in result.stdout
    assert "2 repos | 1 dirty" in result.stdout


def test_scan_error_details_are_plain_text(
    git_repo_factory: GitRepoFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = git_repo_factory("ws/[red]broken")
    error = GitStatus(state=RepoState.ERROR, error_message="[bold]bad\nref\x1b")
    monkeypatch.setattr(scanner, "inspect_git", lambda path: error)

    result = runner.invoke(app, ["scan", str(repo)])
    assert result.exit_code == 0
    assert "[red]broken: [bold]bad\ufffdref\ufffd" in result.stdout.splitlines()


def test_scan_empty_directory(tmp_path: Path) -> None:
    result = runner.invoke(app, ["scan", str(tmp_path)])
    assert result.exit_code == 0
    assert "No Git repositories found." in result.stdout


def test_names_are_not_parsed_as_markup(git_repo_factory: GitRepoFactory) -> None:
    repo = git_repo_factory("ws/[red]name")
    assert "[red]name" in runner.invoke(app, ["scan", str(repo.parent)]).stdout


def test_scan_json_is_a_scan_summary(root: Path) -> None:
    summary = scan_json(str(root))
    assert summary.total_repos == 3
    assert summary.roots == [root.resolve()]


def test_dirty_only_filters_repos_but_not_totals(root: Path) -> None:
    summary = scan_json(str(root), "--dirty-only")
    assert [repo.name for repo in summary.repos] == ["alpha"]
    assert summary.total_repos == 3

    (root / "alpha" / "new.txt").unlink()
    result = runner.invoke(app, ["scan", str(root), "--dirty-only", "--no-cache"])
    assert "No repositories with uncommitted changes." in result.stdout


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ([], ["alpha", "Beta", "gamma"]),
        (["--sort", "name", "--desc"], ["gamma", "Beta", "alpha"]),
        (["-s", "size", "--desc"], ["alpha", "Beta", "gamma"]),
        (["-s", "health"], ["gamma", "alpha", "Beta"]),
        (["-s", "status", "--desc"], ["alpha", "Beta", "gamma"]),
    ],
)
def test_sort(root: Path, args: list[str], expected: list[str]) -> None:
    assert [repo.name for repo in scan_json(str(root), *args).repos] == expected


def test_sort_by_last_commit(
    git_repo_factory: GitRepoFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_COMMITTER_DATE", "1700000000 +0000")
    git_repo_factory("ws/a-old")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "1600000000 +0000")
    git_repo_factory("ws/b-older")
    root = git_repo_factory("ws/c-never", commit=False).parent
    names = [repo.name for repo in scan_json(str(root), "-s", "modified", "--desc").repos]
    assert names == ["a-old", "b-older", "c-never"]


def test_max_depth_overrides_config(root: Path) -> None:
    write_config("[scan]\nmax_depth = 0\n")
    assert scan_json(str(root)).total_repos == 0
    assert scan_json(str(root), "--max-depth", "1").total_repos == 3


def test_no_cache(root: Path) -> None:
    scan_json(str(root))
    assert all(repo.from_cache for repo in scan_json(str(root)).repos)
    assert not any(repo.from_cache for repo in scan_json(str(root), "--no-cache").repos)


def test_roots_come_from_the_config(root: Path) -> None:
    write_config(f"[scan]\nroots = [{json.dumps(str(root))}, '/no/such/dir']\n")
    result = runner.invoke(app, ["scan", "--json"])
    assert result.exit_code == 0
    assert ScanSummary.model_validate_json(result.stdout).total_repos == 3
    assert "skipping missing scan root /no/such/dir" in result.stderr


def test_roots_default_to_the_current_directory(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(root)
    assert scan_json().total_repos == 3


@pytest.mark.parametrize(
    "args", [["/no/such/dir"], ["--sort", "colour"], ["--max-depth", "-1"], ["--bogus"]]
)
def test_invalid_arguments_exit_2(args: list[str]) -> None:
    assert runner.invoke(app, ["scan", *args]).exit_code == 2


def test_no_existing_configured_root_exits_2() -> None:
    write_config("[scan]\nroots = ['/no/such/dir']\n")
    result = runner.invoke(app, ["scan"])
    assert result.exit_code == 2
    assert "/no/such/dir" in result.stderr


def test_invalid_config_exits_1(tmp_path: Path) -> None:
    path = tmp_path / "bad.toml"
    path.write_text("[scan\n")
    result = runner.invoke(app, ["scan", "--config", str(path)])
    assert result.exit_code == 1
    assert "invalid TOML" in result.stderr
    assert result.stdout == ""


def test_missing_git_exits_1(root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    result = runner.invoke(app, ["scan", str(root)])
    assert result.exit_code == 1
    assert "git executable not found" in result.stderr


def test_cache_status_and_clear(root: Path) -> None:
    result = runner.invoke(app, ["cache", "status"])
    assert result.exit_code == 0
    assert "Cached repos: 0" in result.stdout
    assert "never" in result.stdout
    assert not get_cache_db_path().exists()
    assert "Removed 0 cached repos." in runner.invoke(app, ["cache", "clear"]).stdout

    scan_json(str(root))
    result = runner.invoke(app, ["cache", "status"])
    assert str(get_cache_db_path()) in result.stdout
    assert "Cached repos: 3" in result.stdout
    assert "never" not in result.stdout

    assert "Removed 3 cached repos." in runner.invoke(app, ["cache", "clear"]).stdout
    assert "Cached repos: 0" in runner.invoke(app, ["cache", "status"]).stdout


def test_unreadable_cache_exits_1() -> None:
    get_cache_db_path().mkdir(parents=True)
    result = runner.invoke(app, ["cache", "status"])
    assert result.exit_code == 1
    assert "cannot read cache" in result.stderr


@pytest.mark.parametrize(
    "args",
    [
        ["{root}", "--no-cache", "-d", "2"],
        ["--no-cache", "--max-depth", "2", "{root}"],
        ["--max-depth=2", "{root}", "--no-cache"],
    ],
)
def test_default_command_launches_the_dashboard(
    root: Path, launches: list[NavRadarApp], args: list[str]
) -> None:
    result = runner.invoke(app, [arg.format(root=root) for arg in args])
    assert result.exit_code == 0, result.output
    (launched,) = launches
    assert launched._roots == [root]
    assert launched._config.scan.max_depth == 2
    assert not launched._use_cache


def test_dashboard_defaults(launches: list[NavRadarApp]) -> None:
    assert runner.invoke(app, []).exit_code == 0
    (launched,) = launches
    assert launched._roots == [Path(".")]
    assert launched._config == NavRadarConfig()
    assert launched._use_cache


def test_dashboard_accepts_several_roots(root: Path, launches: list[NavRadarApp]) -> None:
    paths = [root / "alpha", root / "Beta"]
    assert runner.invoke(app, [str(path) for path in paths]).exit_code == 0
    assert launches[0]._roots == paths


def test_command_names_win_over_directories(
    root: Path, launches: list[NavRadarApp], monkeypatch: pytest.MonkeyPatch
) -> None:
    (root / "scan").mkdir()
    monkeypatch.chdir(root)
    assert "3 repos" in runner.invoke(app, ["scan"]).stdout
    assert launches == []
    assert runner.invoke(app, ["./scan"]).exit_code == 0
    assert launches[0]._roots == [Path("scan")]


@pytest.mark.parametrize("args", [["no-such-command"], ["--no-cache", "scan"], ["-d", "2", "scan"]])
def test_bad_root_invocations_exit_2(launches: list[NavRadarApp], args: list[str]) -> None:
    assert runner.invoke(app, args).exit_code == 2
    assert launches == []


def test_dashboard_needs_a_terminal() -> None:
    result = runner.invoke(app, [])
    assert result.exit_code == 1
    assert "navradar scan" in result.stderr


def test_help_lists_commands_and_dashboard_options() -> None:
    # Typer always styles its help on GitHub Actions, which splits up the words.
    output = re.sub(r"\x1b\[[0-9;]*m", "", runner.invoke(app, ["--help"]).stdout)
    for text in ("scan", "cache", "--no-cache", "--version", "interactive dashboard"):
        assert text in output


@pytest.mark.parametrize("flags", [[], ["--format", "markdown"], ["-f", "md"]])
def test_report_prints_markdown(root: Path, flags: list[str]) -> None:
    result = runner.invoke(app, ["report", str(root), *flags])
    assert result.exit_code == 0
    assert result.stdout.startswith("# NavRadar Report\n")
    assert "| alpha | main | DIRTY\\* |" in result.stdout


def test_report_json_matches_scan_json(root: Path) -> None:
    result = runner.invoke(app, ["report", str(root), "--format", "json"])
    report = ScanSummary.model_validate_json(result.stdout)
    assert [repo.name for repo in report.repos] == ["alpha", "Beta", "gamma"]
    scanned = scan_json(str(root))
    assert [repo.model_copy(update={"from_cache": False}) for repo in scanned.repos] == report.repos


@pytest.mark.parametrize("report_format", ["markdown", "json"])
def test_report_to_a_file(root: Path, tmp_path: Path, report_format: str) -> None:
    output = tmp_path / "report.out"
    args = ["report", str(root), "-f", report_format]
    result = runner.invoke(app, [*args, "-o", str(output)])
    assert result.exit_code == 0
    assert result.stdout == ""
    assert str(output) in result.stderr
    content = output.read_text(encoding="utf-8")
    assert content.endswith("\n")
    assert "alpha" in content


def test_report_of_an_empty_workspace(tmp_path: Path) -> None:
    result = runner.invoke(app, ["report", str(tmp_path)])
    assert result.exit_code == 0
    assert "No Git repositories found." in result.stdout


@pytest.mark.parametrize("args", [["-f", "html"], ["-o", "{tmp}"], ["-o", "{tmp}/no/such/x.md"]])
def test_report_bad_arguments_exit_2(tmp_path: Path, args: list[str]) -> None:
    args = [arg.format(tmp=tmp_path) for arg in args]
    assert runner.invoke(app, ["report", str(tmp_path), *args]).exit_code == 2


def test_config_path(tmp_path: Path) -> None:
    result = runner.invoke(app, ["config", "path"])
    assert result.exit_code == 0
    assert result.stdout == f"{tmp_path / 'xdg-config' / 'navradar' / 'config.toml'}\n"


def test_config_init_creates_a_valid_file() -> None:
    result = runner.invoke(app, ["config", "init"])
    assert result.exit_code == 0
    assert str(get_config_file()) in result.stdout
    assert get_config_file().read_text() == render_default_config()
    load_config()


def test_config_init_does_not_overwrite_without_force() -> None:
    write_config("[scan]\nmax_depth = 9\n")
    result = runner.invoke(app, ["config", "init"])
    assert result.exit_code == 1
    assert "--force" in result.stderr
    assert load_config().scan.max_depth == 9

    assert runner.invoke(app, ["config", "init", "--force"]).exit_code == 0
    assert load_config().scan.max_depth == 4


def test_config_init_reports_write_errors(tmp_path: Path) -> None:
    (tmp_path / "xdg-config").write_text("a file where the directory should be")
    result = runner.invoke(app, ["config", "init"])
    assert result.exit_code == 1
    assert result.stderr.startswith("Error: ")


def test_config_show_prints_the_effective_config() -> None:
    result = runner.invoke(app, ["config", "show"])
    assert result.exit_code == 0
    assert "does not exist" in result.stdout
    assert NavRadarConfig.model_validate(tomllib.loads(result.stdout)) == NavRadarConfig()

    write_config("[scan]\nmax_depth = 9\n")
    shown = tomllib.loads(runner.invoke(app, ["config", "show"]).stdout)
    assert NavRadarConfig.model_validate(shown) == load_config()
    assert shown["scan"]["max_depth"] == 9
    assert shown["cache"]["ttl_seconds"] == 300


def test_config_show_rejects_an_invalid_file() -> None:
    write_config("[scan\n")
    result = runner.invoke(app, ["config", "show"])
    assert result.exit_code == 1
    assert "invalid TOML" in result.stderr


@pytest.mark.parametrize("command", [["scan"], ["scan", "--json"], ["report"]])
def test_odd_names_are_printed_safely(git_repo_factory: GitRepoFactory, command: list[str]) -> None:
    root = [git_repo_factory(f"ws/{name}") for name in ODD_NAMES][0].parent
    # A real process, because CliRunner does not use the terminal's encoding.
    result = subprocess.run(
        [sys.executable, "-m", "navradar", *command, str(root)], capture_output=True
    )
    assert result.returncode == 0, result.stderr.decode()
    assert "日本語".encode() in result.stdout
    assert b"\x1b" not in result.stdout


def test_bare_repo_has_no_health_percentage(mixed_bare_workspace: Path) -> None:
    result = runner.invoke(app, ["scan", str(mixed_bare_workspace)])
    assert result.exit_code == 0, result.output
    rows = {line.split()[0]: line for line in result.stdout.splitlines() if line.strip()}
    assert "BARE" in rows["hub"]
    assert rows["hub"].split()[-1] == "-"
    assert rows["healthy"].split()[-1] == "100%"
    assert rows["unhealthy"].split()[-1] == "0%"
    assert "health 50%" in result.stdout
    assert (
        "health 50%"
        in runner.invoke(app, ["scan", str(mixed_bare_workspace), "--dirty-only"]).stdout
    )
    only_bare = runner.invoke(app, ["scan", str(mixed_bare_workspace / "hub")])
    assert only_bare.exit_code == 0
    assert "health - |" in only_bare.stdout


def test_markdown_report_bare_health_not_applicable(mixed_bare_workspace: Path) -> None:
    result = runner.invoke(app, ["report", str(mixed_bare_workspace)])
    assert result.exit_code == 0, result.output
    row = next(line for line in result.stdout.splitlines() if line.startswith("| hub |"))
    cells = [cell.strip() for cell in row.split("|")[1:-1]]
    assert cells[2] == "BARE"
    assert cells[7:9] == ["-", "-"]
    assert "| 3 | 0 | 1 |" in result.stdout
    only_bare = runner.invoke(app, ["report", str(mixed_bare_workspace / "hub")])
    assert re.search(r"\| 1 \| 0 \| 0 \| [^|]+ \| - \|", only_bare.stdout)
