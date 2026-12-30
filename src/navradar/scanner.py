"""Scan orchestration: discovery, cache lookup and concurrent inspection."""

import os
import sqlite3
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

from navradar.cache import ScanCache, get_git_mtime
from navradar.config import NavRadarConfig
from navradar.discovery import discover_repos
from navradar.git_inspector import ensure_git_available, inspect_git
from navradar.health import check_health
from navradar.models import RepoInfo, ScanSummary, replace_undecodable
from navradar.paths import get_cache_db_path
from navradar.storage import analyze_storage

ProgressCallback = Callable[[int, int], None]


def scan_workspace(
    roots: list[Path],
    config: NavRadarConfig,
    use_cache: bool = True,
    on_progress: ProgressCallback | None = None,
) -> ScanSummary:
    """Scan every repository under ``roots``, in path order.

    With ``use_cache=False`` cached entries are ignored, but fresh results are
    still stored so that later scans benefit. ``cache.enabled = false`` in the
    config turns the cache off entirely. A cache that cannot be used never fails
    the scan.

    ``on_progress(done, total)`` is called from the calling thread: once after
    the cache lookup, then after each inspected repository.

    Raises ``GitNotFoundError`` if git is not installed.
    """
    started = time.perf_counter()
    ensure_git_available()
    paths = discover_repos(
        roots,
        max_depth=config.scan.max_depth,
        ignore_dirs=config.scan.ignore_dirs,
        follow_symlinks=config.scan.follow_symlinks,
    )
    cache = _open_cache() if config.cache.enabled else None
    try:
        results: dict[Path, RepoInfo] = {}
        if cache is not None and use_cache:
            results = _read_cached(cache, paths, config.cache.ttl_seconds)
        pending = [path for path in paths if path not in results]
        if on_progress is not None:
            on_progress(len(results), len(paths))
        _inspect_all(pending, results, config, cache, len(paths), on_progress)
    finally:
        if cache is not None:
            cache.close()

    repos = [results[path] for path in paths]
    return _summarize(roots, repos, started)


def _open_cache() -> ScanCache | None:
    try:
        return ScanCache(get_cache_db_path())
    except (OSError, sqlite3.Error):
        return None


def _read_cached(cache: ScanCache, paths: list[Path], ttl_seconds: int) -> dict[Path, RepoInfo]:
    results: dict[Path, RepoInfo] = {}
    with suppress(sqlite3.Error):
        for path in paths:
            cached = cache.get(path, ttl_seconds)
            if cached is not None:
                results[path] = cached
    return results


def _inspect_all(
    pending: list[Path],
    results: dict[Path, RepoInfo],
    config: NavRadarConfig,
    cache: ScanCache | None,
    total: int,
    on_progress: ProgressCallback | None,
) -> None:
    """Inspect ``pending`` concurrently, adding to ``results`` and the cache."""
    if not pending:
        return
    with ThreadPoolExecutor(max_workers=config.scan.workers) as pool:
        try:
            futures = [pool.submit(_inspect_repo, path, config) for path in pending]
            # Cache writes stay in this thread, so SQLite never sees contention.
            for future in as_completed(futures):
                repo, git_mtime = future.result()
                results[repo.path] = repo
                if cache is not None:
                    with suppress(sqlite3.Error):
                        cache.set(repo, git_mtime)
                if on_progress is not None:
                    on_progress(len(results), total)
        except BaseException:
            # On Ctrl+C, do not work through the rest of the queue first.
            pool.shutdown(wait=False, cancel_futures=True)
            raise


def _inspect_repo(path: Path, config: NavRadarConfig) -> tuple[RepoInfo, int]:
    # Read before inspecting, so a change made meanwhile invalidates the entry.
    git_mtime = get_git_mtime(path)
    repo = RepoInfo(
        name=replace_undecodable(path.name or str(path)),
        path=path,
        git=inspect_git(path),
        disk=analyze_storage(path, config.storage.tracked_artifacts),
        health=check_health(path, config.health),
        scanned_at=datetime.now(UTC),
    )
    return repo, git_mtime


def _summarize(roots: list[Path], repos: list[RepoInfo], started: float) -> ScanSummary:
    scored = [repo for repo in repos if repo.has_health_score]
    average = sum(repo.health.score for repo in scored) / len(scored) if scored else 0.0
    return ScanSummary(
        roots=[Path(os.path.realpath(root.expanduser())) for root in roots],
        repos=repos,
        total_repos=len(repos),
        dirty_repos=sum(repo.git.is_dirty for repo in repos),
        unhealthy_repos=sum(repo.is_unhealthy for repo in repos),
        total_bytes=sum(repo.disk.total_bytes for repo in repos),
        average_health=round(average, 1),
        duration_ms=round((time.perf_counter() - started) * 1000),
        scanned_at=datetime.now(UTC),
    )
