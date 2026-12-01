from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
import subprocess


@dataclass
class GitCommit:
    sha: str
    author: str
    date: str
    message: str


@dataclass
class GitContributor:
    name: str
    commits: int


@dataclass
class GitFileStatus:
    code: str
    path: str
    staged: bool


@dataclass
class GitRepoStats:
    is_valid: bool = False
    branch: str = ""
    remote_url: str = ""
    total_commits: int = 0
    commits: list[GitCommit] = field(default_factory=list)
    contributors: list[GitContributor] = field(default_factory=list)
    daily_counts: dict[str, int] = field(default_factory=dict)
    status_files: list[GitFileStatus] = field(default_factory=list)
    graph_lines: list[str] = field(default_factory=list)
    error: str = ""


def _run_git(repo_path: str, args: list[str]) -> tuple[bool, str]:
    try:
        res = subprocess.run(
            ["git", "-C", repo_path, *args],
            capture_output=True,
            text=True,
            timeout=5,
        )
        out = res.stdout.strip() or res.stderr.strip()
        return res.returncode == 0, out
    except Exception as exc:
        return False, str(exc)


def parse_commit_action(message: str) -> tuple[str, str]:
    """Parse 'action: reason' (e.g. 'feat: add login') -> (action, reason)."""
    if ":" in message:
        prefix, rest = message.split(":", 1)
        action = prefix.strip().lower()
        if action and " " not in action and len(action) <= 16:
            return action, rest.strip()
    return "", message


def inspect_repo(repo_path: str) -> GitRepoStats:
    p = Path(repo_path).expanduser()
    if not p.exists() or not (p / ".git").exists():
        return GitRepoStats(is_valid=False, error="Not a valid local Git repository.")

    ok_branch, branch = _run_git(str(p), ["rev-parse", "--abbrev-ref", "HEAD"])
    if not ok_branch:
        return GitRepoStats(is_valid=False, error="Unable to read Git repository.")

    _, remote_url = _run_git(str(p), ["remote", "get-url", "origin"])
    _, total_str = _run_git(str(p), ["rev-list", "--count", "HEAD"])
    total_commits = int(total_str) if total_str.isdigit() else 0

    ok_log, log_out = _run_git(
        str(p),
        ["log", "-n", "25", "--pretty=format:%h|%an|%ad|%s", "--date=short"],
    )
    commits: list[GitCommit] = []
    if ok_log and log_out:
        for line in log_out.splitlines():
            parts = line.split("|", 3)
            if len(parts) == 4:
                commits.append(GitCommit(sha=parts[0], author=parts[1], date=parts[2], message=parts[3]))

    ok_short, short_out = _run_git(str(p), ["shortlog", "-sn", "HEAD"])
    contributors: list[GitContributor] = []
    if ok_short and short_out:
        for line in short_out.splitlines()[:10]:
            line = line.strip()
            if not line:
                continue
            parts = line.split(None, 1)
            if len(parts) == 2 and parts[0].isdigit():
                contributors.append(GitContributor(name=parts[1], commits=int(parts[0])))

    # Full-year (365 days) daily commit counts
    since = (date.today() - timedelta(days=365)).isoformat()
    ok_dates, dates_out = _run_git(
        str(p),
        ["log", f"--since={since}", "--pretty=format:%ad", "--date=short"],
    )
    daily_counts: dict[str, int] = {}
    if ok_dates and dates_out:
        for d in dates_out.splitlines():
            d = d.strip()
            if d:
                daily_counts[d] = daily_counts.get(d, 0) + 1

    # Working tree status
    ok_st, st_out = _run_git(str(p), ["status", "--porcelain"])
    status_files: list[GitFileStatus] = []
    if ok_st and st_out:
        for line in st_out.splitlines():
            if len(line) >= 4:
                x, y = line[0], line[1]
                fpath = line[3:].strip()
                staged = x not in (" ", "?")
                status_files.append(GitFileStatus(code=f"{x}{y}", path=fpath, staged=staged))

    # Repo map graph
    ok_gr, gr_out = _run_git(str(p), ["log", "--graph", "--oneline", "-n", "25"])
    graph_lines = gr_out.splitlines() if ok_gr and gr_out else []

    return GitRepoStats(
        is_valid=True,
        branch=branch,
        remote_url=remote_url,
        total_commits=total_commits,
        commits=commits,
        contributors=contributors,
        daily_counts=daily_counts,
        status_files=status_files,
        graph_lines=graph_lines,
    )


def git_stage_file(repo_path: str, file_path: str) -> tuple[bool, str]:
    return _run_git(repo_path, ["add", file_path])


def git_unstage_file(repo_path: str, file_path: str) -> tuple[bool, str]:
    return _run_git(repo_path, ["reset", "HEAD", file_path])


def git_stage_all(repo_path: str) -> tuple[bool, str]:
    return _run_git(repo_path, ["add", "-A"])


def git_commit(repo_path: str, message: str) -> tuple[bool, str]:
    return _run_git(repo_path, ["commit", "-m", message])


def git_push(repo_path: str) -> tuple[bool, str]:
    return _run_git(repo_path, ["push"])


def git_pull(repo_path: str) -> tuple[bool, str]:
    return _run_git(repo_path, ["pull"])
