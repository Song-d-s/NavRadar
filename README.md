# NavRadar

[![CI](https://github.com/ekansh-exe/NavRadar/actions/workflows/ci.yml/badge.svg)](https://github.com/ekansh-exe/NavRadar/actions/workflows/ci.yml)

See the state of all your local Git repositories in one terminal dashboard: which have uncommitted changes, which take up the most disk space, and which lack a README, license or `.gitignore`.

```text
 REPO          BRANCH    STATUS   ↑↓         SIZE   LAST COMMIT   HEALTH
 ───────────────────────────────────────────────────────────────────────
 ml-pipeline   dev       DIRTY    ·        892 MB        3d ago      33%
 navradar      main      CLEAN    ·       14.2 MB        2h ago     100%
 web-portal    feat/ui   DIRTY*   ↑2 ↓1   1.42 GB       14m ago      67%
```

NavRadar never changes the repositories it scans and makes no network requests. It writes only its own cache, its config file when you ask for one, and reports you export.

## Install

You need Linux, Python 3.11 or newer, and `git`. With [uv](https://docs.astral.sh/uv/):

```bash
uv tool install git+https://github.com/ekansh-exe/NavRadar
```

Or with [pipx](https://pipx.pypa.io/):

```bash
pipx install git+https://github.com/ekansh-exe/NavRadar
```

## Quick start

```bash
navradar ~/projects          # open the dashboard
navradar scan ~/projects     # print a table instead
```

To scan the same folders every time, run `navradar config init`, list them under `scan.roots` in the new file, and then run `navradar` without arguments.

## Commands

| Command | What it does |
| --- | --- |
| `navradar [PATHS]...` | Open the dashboard |
| `navradar scan [PATHS]...` | Print a table, or JSON with `--json` |
| `navradar report [PATHS]...` | Export a Markdown or JSON report |
| `navradar cache status` | Show the cache location, size and contents |
| `navradar cache clear` | Remove all cached results |
| `navradar config init` | Create a config file (`--force` overwrites an existing one) |
| `navradar config path` | Print the config file location |
| `navradar config show` | Print the settings in effect |

Without paths, NavRadar uses `scan.roots` from the config file, or the current directory if there is no config file.

The dashboard, `scan` and `report` share these options:

| Option | Meaning |
| --- | --- |
| `-d`, `--max-depth N` | How many folder levels to search (default 4) |
| `--no-cache` | Rescan everything instead of using cached results |
| `-c`, `--config FILE` | Use another config file |

`scan` also has `--dirty-only`, `--sort name|size|modified|health|status`, `--desc` and `--json`. `report` has `--format markdown|json` and `--output FILE`, which overwrites an existing file.

```bash
navradar scan ~/projects --sort size --desc
navradar report ~/projects --output report.md
navradar scan ~/projects --json | jq -r '.repos[] | select(.git.state == "error") | .path'
```

`scan` and `report` exit with `0` on success, `1` on a runtime error such as a missing `git` or an invalid config file, and `2` on invalid arguments or a scan folder that does not exist.

## Dashboard keys

| Key | Action |
| --- | --- |
| `j` / `k`, arrow keys | Move down / up |
| `g` / `G`, `Home` / `End` | Jump to the first / last row |
| `/` | Search name, path and branch (`Esc` returns to the table) |
| `f` | Cycle the filter |
| `a` `d` `u` `h` | Show all, dirty, unhealthy or heavy repositories |
| `s` / `S` | Change the sort column / reverse the order |
| `Enter` | Show or hide the detail panel |
| `r` | Rescan, ignoring the cache |
| `?` | Show the keyboard shortcuts |
| `q`, `Ctrl+C` | Quit |

## Reading the results

- **Status:** `DIRTY` means staged or modified files, and `DIRTY*` means there are untracked files. `BARE` is a repository without working files. `ERROR` means `git` could not read it; the detail panel and Markdown report show why.
- **↑↓:** commits ahead of and behind the upstream branch, as of your last `git fetch`.
- **Size:** disk space in use, including `.git` and folders such as `node_modules`.
- **Health:** the share of README, license and `.gitignore` that is present. Bare repositories have no working files, so they are excluded from health totals and the unhealthy filter. They show a dash instead of a health score.

Results are cached for five minutes. Staging, committing or switching branches refreshes a repository sooner, but unstaged edits and new files may not show up until then. Press `r` or use `--no-cache` for current results.

## Configuration

The config file is `~/.config/navradar/config.toml`, or under `$XDG_CONFIG_HOME` if that is set. Every setting is optional. `navradar config init` creates the file with these values:

```toml
[scan]
roots = ["~/projects", "~/code"]
max_depth = 4
ignore_dirs = [".cache", ".local", ".Trash", "__pycache__"]
workers = 8                 # repositories inspected in parallel
follow_symlinks = false

[storage]
heavy_threshold_mb = 500    # for the "heavy" filter
tracked_artifacts = ["node_modules", ".venv", "venv", "target", "dist", "build", ".next", ".tox"]

[health]                    # items that count towards the health score
require_readme = true
require_license = true
require_gitignore = true

[cache]
enabled = true
ttl_seconds = 300

[ui]
default_sort = "name"       # name, size, modified, health or status
sort_descending = false
show_detail_panel = true
```

## Contributing

See [CONTRIBUTING.md](https://github.com/ekansh-exe/NavRadar/blob/main/CONTRIBUTING.md).

## License

[MIT](https://github.com/ekansh-exe/NavRadar/blob/main/LICENSE)
