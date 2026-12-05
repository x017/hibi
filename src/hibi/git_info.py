from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
import hashlib
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Optional

import nexa as ui


EXT_LANG_MAP: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".cc": "cpp",
    ".rs": "rust",
    ".go": "go",
    ".js": "javascript",
    ".mjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".jsx": "javascript",
    ".json": "json",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".md": "markdown",
    ".sh": "bash",
    ".zsh": "bash",
    ".sql": "sql",
    ".html": "html",
    ".css": "css",
}

UNMERGED_STATUS_CODES: frozenset[str] = frozenset(
    {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
)


def detect_lang(path: str) -> str:
    ext = Path(path).suffix.lower()
    return EXT_LANG_MAP.get(ext, "")


@dataclass
class GitCommit:
    sha: str
    full_sha: str
    author: str
    date_iso: str
    subject: str
    action: str = "other"
    refs: str = ""
    parents: list[str] = field(default_factory=list)


@dataclass
class GitStatusFile:
    status: str  # raw XY status e.g. 'M ', ' M', 'MM', '??', 'UU'
    path: str
    index_status: str = " "
    worktree_status: str = " "
    orig_path: str = ""

    @property
    def conflicted(self) -> bool:
        return (
            self.status in UNMERGED_STATUS_CODES
            or self.index_status == "U"
            or self.worktree_status == "U"
        )

    @property
    def staged(self) -> bool:
        if self.conflicted:
            return False
        return self.index_status not in (" ", "?", "!")

    @property
    def has_unstaged(self) -> bool:
        if self.conflicted:
            return False
        return self.worktree_status not in (" ", "!") or self.index_status == "?"

    @property
    def untracked(self) -> bool:
        return self.index_status == "?" and self.worktree_status == "?"


@dataclass
class GitBranchInfo:
    name: str
    short_sha: str
    subject: str = ""
    upstream: str = ""
    track: str = ""
    is_current: bool = False
    is_remote: bool = False


@dataclass
class GitTagInfo:
    name: str
    short_sha: str
    subject: str = ""
    date_iso: str = ""


@dataclass
class GitStashInfo:
    ref: str       # e.g. stash@{0}
    branch: str
    message: str


@dataclass
class GitRemoteInfo:
    name: str
    fetch_url: str
    push_url: str = ""


@dataclass
class GitWorktreeInfo:
    path: str
    head_sha: str = ""
    branch: str = ""
    detached: bool = False
    bare: bool = False
    locked: bool = False
    prunable: bool = False
    is_main: bool = False


@dataclass
class GitReflogEntry:
    selector: str   # e.g. HEAD@{0}
    full_sha: str
    sha: str
    action: str     # e.g. commit, rebase, reset, checkout
    subject: str
    date_iso: str


@dataclass
class GitSequencerState:
    operation: str = ""     # "" | "merge" | "rebase" | "cherry-pick" | "revert" | "bisect"
    label: str = ""
    step: int = 0
    total_steps: int = 0

    @property
    def active(self) -> bool:
        return bool(self.operation)


@dataclass
class GitDiffHunk:
    index: int
    old_start: int      # 0-based line index in old_text
    old_count: int
    new_start: int      # 0-based line index in new_text
    new_count: int
    removed_lines: list[str] = field(default_factory=list)
    added_lines: list[str] = field(default_factory=list)

    @property
    def header(self) -> str:
        o_ln = self.old_start + 1 if self.old_count > 0 else self.old_start
        n_ln = self.new_start + 1 if self.new_count > 0 else self.new_start
        return f"@@ -{o_ln},{self.old_count} +{n_ln},{self.new_count} @@"

    @property
    def summary(self) -> str:
        preview = ""
        for ln in self.added_lines or self.removed_lines:
            s = ln.strip()
            if s:
                preview = s[:38]
                break
        base = f"@@ L{self.new_start + 1} (+{len(self.added_lines)} -{len(self.removed_lines)})"
        return f"{base} · {preview}" if preview else base


@dataclass
class GitConflictBlock:
    index: int
    start_line: int     # 0-based line index of <<<<<<<
    end_line: int       # exclusive 0-based line index after >>>>>>>
    ours_label: str
    theirs_label: str
    ours_text: str
    theirs_text: str
    base_label: str = ""
    base_text: str = ""
    has_base: bool = False


@dataclass
class GitStats:
    valid: bool = False
    branch: str = ""
    remote_url: str = ""
    ahead: int = 0
    behind: int = 0
    total_commits: int = 0
    contributors: list[tuple[str, int]] = field(default_factory=list)
    daily_commits: dict[str, int] = field(default_factory=dict)
    recent_commits: list[GitCommit] = field(default_factory=list)
    commit_graph_rows: list[dict[str, Any]] = field(default_factory=list)
    status_files: list[GitStatusFile] = field(default_factory=list)
    branches: list[GitBranchInfo] = field(default_factory=list)
    tags: list[GitTagInfo] = field(default_factory=list)
    stashes: list[GitStashInfo] = field(default_factory=list)
    remotes: list[GitRemoteInfo] = field(default_factory=list)
    worktrees: list[GitWorktreeInfo] = field(default_factory=list)
    reflog: list[GitReflogEntry] = field(default_factory=list)
    sequencer: GitSequencerState = field(default_factory=GitSequencerState)
    action_counts: dict[str, int] = field(default_factory=dict)
    graph_lines: list[str] = field(default_factory=list)
    tracked_files: list[str] = field(default_factory=list)


KNOWN_ACTIONS = (
    "feat", "fix", "chore", "docs", "refactor", "style", "test", "perf", "ci", "build", "revert",
    "add", "update", "remove",
)


def parse_commit_action(subject: str) -> str:
    s = subject.strip()
    if ":" in s:
        prefix = s.split(":", 1)[0].strip().lower()
        if "(" in prefix:
            prefix = prefix.split("(", 1)[0].strip()
        prefix = prefix.rstrip("!")
        if prefix and len(prefix) <= 16 and " " not in prefix:
            return prefix
    first = s.split(" ", 1)[0].lower().strip(":[]()") if s else ""
    if first in KNOWN_ACTIONS:
        return first
    return "other"


def _run_git(
    repo_path: str,
    args: list[str],
    timeout: float = 8.0,
    input_text: Optional[str] = None,
    extra_env: Optional[dict[str, str]] = None,
) -> tuple[int, str, str]:
    try:
        env = dict(os.environ)
        env.setdefault("GIT_TERMINAL_PROMPT", "0")
        env.setdefault("GCM_INTERACTIVE", "never")
        if extra_env:
            env.update(extra_env)
        res = subprocess.run(
            ["git", "-C", repo_path, *args],
            input=input_text,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
            env=env,
        )
        return res.returncode, res.stdout, res.stderr
    except Exception as exc:
        return 1, "", str(exc)


def _git_out(repo_path: str, args: list[str], timeout: float = 8.0) -> str:
    code, out, _ = _run_git(repo_path, args, timeout=timeout)
    return out if code == 0 else ""


def _has_head(repo_path: str) -> bool:
    code, _, _ = _run_git(repo_path, ["rev-parse", "--verify", "HEAD"])
    return code == 0


def _resolve_git_dir(repo_path: str) -> Optional[Path]:
    """Resolve the active .git directory (supporting linked worktrees) without spawning git."""
    dot_git = Path(repo_path).expanduser() / ".git"
    if dot_git.is_dir():
        return dot_git
    if dot_git.is_file():
        try:
            raw = dot_git.read_text(encoding="utf-8", errors="replace").strip()
            if raw.startswith("gitdir:"):
                rel = raw[len("gitdir:"):].strip()
                p = Path(rel)
                return p if p.is_absolute() else (Path(repo_path) / p).resolve()
        except OSError:
            return None
    return None


def inspect_sequencer_state(repo_path: str) -> GitSequencerState:
    """Detect in-progress merge / rebase / cherry-pick / revert / bisect via filesystem."""
    gdir = _resolve_git_dir(repo_path)
    if gdir is None:
        return GitSequencerState()

    for rb_dir_name in ("rebase-merge", "rebase-apply"):
        rb_dir = gdir / rb_dir_name
        if rb_dir.is_dir():
            step, total = 0, 0
            try:
                if (rb_dir / "msgnum").is_file():
                    step = int((rb_dir / "msgnum").read_text(encoding="utf-8").strip())
                elif (rb_dir / "next").is_file():
                    step = int((rb_dir / "next").read_text(encoding="utf-8").strip())
                if (rb_dir / "end").is_file():
                    total = int((rb_dir / "end").read_text(encoding="utf-8").strip())
                elif (rb_dir / "last").is_file():
                    total = int((rb_dir / "last").read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                pass
            head_name = ""
            if (rb_dir / "head-name").is_file():
                try:
                    head_name = (rb_dir / "head-name").read_text(encoding="utf-8").strip().removeprefix("refs/heads/")
                except OSError:
                    pass
            prog = f" ({step}/{total})" if total else ""
            lbl = f"Rebasing {head_name}{prog}".strip() if head_name else f"Rebase in progress{prog}"
            return GitSequencerState(operation="rebase", label=lbl, step=step, total_steps=total)

    if (gdir / "MERGE_HEAD").is_file():
        sha = ""
        try:
            sha = (gdir / "MERGE_HEAD").read_text(encoding="utf-8").splitlines()[0].strip()[:8]
        except (OSError, IndexError):
            pass
        return GitSequencerState(operation="merge", label=f"Merging {sha}".strip())

    if (gdir / "CHERRY_PICK_HEAD").is_file():
        sha = ""
        try:
            sha = (gdir / "CHERRY_PICK_HEAD").read_text(encoding="utf-8").splitlines()[0].strip()[:8]
        except (OSError, IndexError):
            pass
        return GitSequencerState(operation="cherry-pick", label=f"Cherry-picking {sha}".strip())

    if (gdir / "REVERT_HEAD").is_file():
        sha = ""
        try:
            sha = (gdir / "REVERT_HEAD").read_text(encoding="utf-8").splitlines()[0].strip()[:8]
        except (OSError, IndexError):
            pass
        return GitSequencerState(operation="revert", label=f"Reverting {sha}".strip())

    if (gdir / "BISECT_LOG").is_file():
        return GitSequencerState(operation="bisect", label="Bisect session active")

    return GitSequencerState()


def inspect_repo(repo_path: str) -> GitStats:
    p = Path(repo_path).expanduser()
    if not p.exists():
        return GitStats(valid=False)
    inside = _git_out(str(p), ["rev-parse", "--is-inside-work-tree"]).strip()
    if inside != "true":
        return GitStats(valid=False)

    rp = str(p)
    stats = GitStats(valid=True)
    stats.sequencer = inspect_sequencer_state(rp)

    # Branch & remote tracking
    branch = _git_out(rp, ["symbolic-ref", "--short", "-q", "HEAD"]).strip()
    if not branch:
        short_head = _git_out(rp, ["rev-parse", "--short", "HEAD"]).strip()
        branch = f"HEAD@{short_head}" if short_head else "main (unborn)"
    stats.branch = branch

    # Remotes
    rem_out = _git_out(rp, ["remote", "-v"])
    rem_map: dict[str, GitRemoteInfo] = {}
    for line in rem_out.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            rname, rurl = parts[0].strip(), parts[1].strip()
            kind = parts[2].strip("()") if len(parts) >= 3 else "fetch"
            info = rem_map.setdefault(rname, GitRemoteInfo(name=rname, fetch_url=rurl, push_url=rurl))
            if kind == "fetch":
                info.fetch_url = rurl
            elif kind == "push":
                info.push_url = rurl
    stats.remotes = list(rem_map.values())
    if "origin" in rem_map:
        stats.remote_url = rem_map["origin"].fetch_url
    elif stats.remotes:
        stats.remote_url = stats.remotes[0].fetch_url

    has_head = _has_head(rp)
    if has_head:
        ab_out = _git_out(rp, ["rev-list", "--left-right", "--count", "@{upstream}...HEAD"]).strip()
        if ab_out and "\t" in ab_out:
            parts = ab_out.split("\t")
            try:
                stats.behind = int(parts[0])
                stats.ahead = int(parts[1])
            except ValueError:
                pass

        cnt = _git_out(rp, ["rev-list", "--count", "HEAD"]).strip()
        try:
            stats.total_commits = int(cnt)
        except ValueError:
            stats.total_commits = 0

        # Contributors
        sl = _git_out(rp, ["shortlog", "-sne", "HEAD"])
        for line in sl.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split("\t", 1)
            if len(parts) == 2:
                try:
                    c = int(parts[0].strip())
                    name = parts[1].split("<", 1)[0].strip() or parts[1].strip()
                    stats.contributors.append((name, c))
                except ValueError:
                    pass

        # 53-week commit heatmap
        since = (date.today() - timedelta(days=372)).isoformat()
        dates_out = _git_out(rp, ["log", f"--since={since}", "--date=short", "--pretty=format:%ad"])
        daily: dict[str, int] = {}
        for d in dates_out.splitlines():
            d = d.strip()
            if d:
                daily[d] = daily.get(d, 0) + 1
        stats.daily_commits = daily

        # Commit graph topology + recent commits (branches, tags, remotes, HEAD — excluding refs/stash)
        log_fmt = "%H%x1f%h%x1f%P%x1f%an%x1f%ad%x1f%D%x1f%s"
        log_out = _git_out(
            rp,
            ["log", "--branches", "--tags", "--remotes", "HEAD", "-n", "85", "--date=short", f"--pretty=format:{log_fmt}"],
        )
        parsed_commits: list[GitCommit] = []
        action_counts: dict[str, int] = {}
        for row in log_out.splitlines():
            cols = row.split("\x1f")
            if len(cols) == 7:
                full_sha, short_sha, parents_raw, author, dt, refs, subj = cols
                act = parse_commit_action(subj)
                action_counts[act] = action_counts.get(act, 0) + 1
                parents = [x for x in parents_raw.strip().split(" ") if x]
                parsed_commits.append(
                    GitCommit(
                        sha=short_sha,
                        full_sha=full_sha,
                        author=author,
                        date_iso=dt,
                        subject=subj,
                        action=act,
                        refs=refs.strip(),
                        parents=parents,
                    )
                )
        stats.recent_commits = parsed_commits
        stats.action_counts = dict(sorted(action_counts.items(), key=lambda kv: kv[1], reverse=True))

        sha_to_row = {c.full_sha: idx for idx, c in enumerate(parsed_commits)}
        graph_rows: list[dict[str, Any]] = []
        for c in parsed_commits:
            p0 = sha_to_row.get(c.parents[0], -1) if len(c.parents) >= 1 else -1
            p1 = sha_to_row.get(c.parents[1], -1) if len(c.parents) >= 2 else -1
            graph_rows.append(
                {
                    "hash": c.sha,
                    "full_sha": c.full_sha,
                    "message": c.subject,
                    "author": c.author,
                    "date": c.date_iso,
                    "refs": c.refs,
                    "action": c.action,
                    "parent": [p0, p1],
                }
            )
        stats.commit_graph_rows = graph_rows

        graph_out = _git_out(rp, ["log", "--graph", "--oneline", "--decorate", "--all", "-n", "25"])
        stats.graph_lines = [ln for ln in graph_out.splitlines() if ln.strip()]

        # Reflog (recovery history)
        rl_fmt = "%gd%x1f%H%x1f%h%x1f%gs%x1f%ad"
        rl_out = _git_out(rp, ["reflog", "-n", "60", "--date=short", f"--pretty=format:{rl_fmt}"])
        for row in rl_out.splitlines():
            cols = row.split("\x1f")
            if len(cols) == 5:
                sel, fsha, ssha, raw_gs, rdate = cols
                act = "other"
                subj = raw_gs.strip()
                if ":" in subj:
                    act_part, rest = subj.split(":", 1)
                    act = act_part.strip()
                    subj = rest.strip()
                stats.reflog.append(
                    GitReflogEntry(
                        selector=sel.strip(),
                        full_sha=fsha.strip(),
                        sha=ssha.strip(),
                        action=act,
                        subject=subj,
                        date_iso=rdate.strip(),
                    )
                )

    # Working tree & index status
    st_out = _git_out(rp, ["status", "--porcelain=v1", "-uall"])
    for raw in st_out.splitlines():
        if len(raw) < 4:
            continue
        xy = raw[:2]
        x_st, y_st = xy[0], xy[1]
        fpath = raw[3:].strip()
        orig = ""
        if " -> " in fpath:
            orig, fpath = fpath.split(" -> ", 1)
            orig = orig.strip().strip('"')
        fpath = fpath.strip().strip('"')
        stats.status_files.append(
            GitStatusFile(
                status=xy,
                path=fpath,
                index_status=x_st,
                worktree_status=y_st,
                orig_path=orig,
            )
        )

    # Branches (local + remote)
    br_fmt = "%(HEAD)%09%(refname:short)%09%(objectname:short)%09%(upstream:short)%09%(upstream:track)%09%(contents:subject)"
    br_out = _git_out(rp, ["for-each-ref", f"--format={br_fmt}", "refs/heads", "refs/remotes"])
    for line in br_out.splitlines():
        cols = line.split("\t")
        if len(cols) >= 6:
            head_mark, bname, bsha, bup, btrack, bsubj = cols[:6]
            if bname.endswith("/HEAD"):
                continue
            is_remote = bname.startswith("origin/") or (
                "/" in bname and head_mark != "*" and not _branch_exists_local(rp, bname)
            )
            stats.branches.append(
                GitBranchInfo(
                    name=bname,
                    short_sha=bsha,
                    subject=bsubj,
                    upstream=bup,
                    track=btrack,
                    is_current=(head_mark.strip() == "*"),
                    is_remote=is_remote,
                )
            )
    stats.branches.sort(key=lambda b: (b.is_remote, not b.is_current, b.name))

    # Tags
    tag_fmt = "%(refname:short)%09%(objectname:short)%09%(creatordate:short)%09%(contents:subject)"
    tag_out = _git_out(rp, ["for-each-ref", "--sort=-creatordate", f"--format={tag_fmt}", "refs/tags"])
    for line in tag_out.splitlines()[:40]:
        cols = line.split("\t")
        if len(cols) >= 4:
            stats.tags.append(
                GitTagInfo(name=cols[0], short_sha=cols[1], date_iso=cols[2], subject=cols[3])
            )

    # Stashes
    stash_out = _git_out(rp, ["stash", "list", "--pretty=format:%gd%x09%gs"])
    for line in stash_out.splitlines():
        if "\t" in line:
            sref, smsg = line.split("\t", 1)
            sbranch = ""
            if ":" in smsg and smsg.lower().startswith(("wip on ", "on ")):
                head_part, rest = smsg.split(":", 1)
                sbranch = head_part.split(" ", 2)[-1].strip()
                smsg = rest.strip()
            stats.stashes.append(GitStashInfo(ref=sref.strip(), branch=sbranch, message=smsg.strip()))

    # Linked Worktrees
    wt_out = _git_out(rp, ["worktree", "list", "--porcelain"])
    cur_wt: Optional[GitWorktreeInfo] = None
    for idx_line in wt_out.splitlines() + [""]:
        if not idx_line.strip():
            if cur_wt is not None:
                stats.worktrees.append(cur_wt)
                cur_wt = None
            continue
        if idx_line.startswith("worktree "):
            wt_path = idx_line[len("worktree "):].strip()
            cur_wt = GitWorktreeInfo(path=wt_path, is_main=(len(stats.worktrees) == 0))
        elif cur_wt is not None:
            if idx_line.startswith("HEAD "):
                cur_wt.head_sha = idx_line[len("HEAD "):].strip()[:8]
            elif idx_line.startswith("branch "):
                cur_wt.branch = idx_line[len("branch "):].strip().removeprefix("refs/heads/")
            elif idx_line == "detached":
                cur_wt.detached = True
            elif idx_line == "bare":
                cur_wt.bare = True
            elif idx_line.startswith("locked"):
                cur_wt.locked = True
            elif idx_line.startswith("prunable"):
                cur_wt.prunable = True

    # Tracked files (for Blame picker)
    ls_out = _git_out(rp, ["ls-files"])
    stats.tracked_files = [ln.strip() for ln in ls_out.splitlines() if ln.strip()][:400]

    invalidate_git_cache()
    return stats


_GIT_CACHE: dict[tuple[Any, ...], Any] = {}
_RENAME_MAP: dict[tuple[str, str, str], str] = {}
_GIT_GEN: int = 0


def invalidate_git_cache() -> None:
    global _GIT_GEN
    _GIT_GEN += 1
    if len(_GIT_CACHE) > 256:
        _GIT_CACHE.clear()
        _RENAME_MAP.clear()
    else:
        _GIT_CACHE.clear()


def _branch_exists_local(repo_path: str, name: str) -> bool:
    code, _, _ = _run_git(repo_path, ["show-ref", "--verify", "--quiet", f"refs/heads/{name}"])
    return code == 0


def _safe_repo_target(repo_path: str, file_path: str) -> Optional[Path]:
    repo_root = Path(repo_path).expanduser().resolve()
    target = (repo_root / file_path).resolve()
    try:
        target.relative_to(repo_root)
    except ValueError:
        return None
    return target


# --- Working Tree & Index Operations ---

def git_stage_file(repo_path: str, file_path: str) -> tuple[bool, str]:
    code, _, err = _run_git(repo_path, ["add", "--", file_path])
    invalidate_git_cache()
    return (code == 0), (err.strip() or f"Staged {file_path}")


def git_unstage_file(repo_path: str, file_path: str) -> tuple[bool, str]:
    if _has_head(repo_path):
        code, _, err = _run_git(repo_path, ["restore", "--staged", "--", file_path])
        if code != 0:
            code, _, err = _run_git(repo_path, ["reset", "HEAD", "--", file_path])
    else:
        code, _, err = _run_git(repo_path, ["rm", "--cached", "-f", "--", file_path])
    invalidate_git_cache()
    return (code == 0), (err.strip() or f"Unstaged {file_path}")


def git_stage_all(repo_path: str) -> tuple[bool, str]:
    code, _, err = _run_git(repo_path, ["add", "-A"])
    invalidate_git_cache()
    return (code == 0), (err.strip() or "Staged all changes")


def git_unstage_all(repo_path: str) -> tuple[bool, str]:
    if _has_head(repo_path):
        code, _, err = _run_git(repo_path, ["reset", "HEAD"])
    else:
        code, _, err = _run_git(repo_path, ["rm", "-r", "--cached", "."])
    invalidate_git_cache()
    return (code == 0), (err.strip() or "Unstaged all files")


def git_discard_file(repo_path: str, file_path: str, untracked: bool = False) -> tuple[bool, str]:
    target = _safe_repo_target(repo_path, file_path)
    if target is None:
        return False, "Refusing path outside repository"
    if untracked:
        code, _, err = _run_git(repo_path, ["clean", "-fd", "--", file_path])
        invalidate_git_cache()
        return (code == 0), (err.strip() or f"Removed untracked {file_path}")
    code, _, err = _run_git(repo_path, ["checkout", "--", file_path])
    invalidate_git_cache()
    return (code == 0), (err.strip() or f"Discarded unstaged changes in {file_path}")


def git_write_worktree_file(
    repo_path: str,
    file_path: str,
    content: str,
    stage: bool = False,
) -> tuple[bool, str]:
    """Write edited buffer text back to ``repo_path/file_path`` (and optionally ``git add``)."""
    target = _safe_repo_target(repo_path, file_path)
    if target is None:
        return False, "Refusing path outside repository"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    except OSError as exc:
        return False, f"Failed writing {file_path}: {exc}"
    invalidate_git_cache()
    if stage:
        ok, msg = git_stage_file(repo_path, file_path)
        return ok, (f"Saved & staged {file_path}" if ok else msg)
    return True, f"Saved {file_path}"


def _read_git_blob_exact(repo_path: str, spec: str, max_chars: int = 200_000) -> tuple[bool, str]:
    code, out, _ = _run_git(repo_path, ["show", spec])
    if code != 0:
        return False, ""
    return True, out[:max_chars]


def _read_git_blob(repo_path: str, spec: str, max_chars: int = 200_000) -> str:
    _, txt = _read_git_blob_exact(repo_path, spec, max_chars=max_chars)
    return txt


def _read_worktree_file(repo_path: str, rel_path: str, max_chars: int = 200_000) -> str:
    fpath = Path(repo_path) / rel_path
    if not fpath.is_file():
        return ""
    try:
        return fpath.read_text(encoding="utf-8", errors="replace")[:max_chars]
    except Exception:
        return ""


def _worktree_stat_sig(repo_path: str, rel_path: str) -> tuple[int, int]:
    fpath = Path(repo_path) / rel_path
    try:
        st = fpath.stat()
        return (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return (-1, -1)


def git_file_diff_pair(repo_path: str, file_path: str, staged: bool = False) -> tuple[str, str, str]:
    """Return (old_text, new_text, lang) for ``ui.diff_view`` with zero-subprocess frame caching."""
    wt_sig = (0, 0) if staged else _worktree_stat_sig(repo_path, file_path)
    ck = ("file_diff", _GIT_GEN, repo_path, file_path, bool(staged), wt_sig)
    if ck in _GIT_CACHE:
        return _GIT_CACHE[ck]

    lang = detect_lang(file_path)
    if staged:
        old_txt = _read_git_blob(repo_path, f"HEAD:{file_path}") if _has_head(repo_path) else ""
        new_txt = _read_git_blob(repo_path, f":{file_path}")
        res = (old_txt, new_txt, lang)
        _GIT_CACHE[ck] = res
        return res
    has_idx, old_txt = _read_git_blob_exact(repo_path, f":{file_path}")
    if not has_idx and _has_head(repo_path):
        old_txt = _read_git_blob(repo_path, f"HEAD:{file_path}")
    new_txt = _read_worktree_file(repo_path, file_path)
    res = (old_txt, new_txt, lang)
    _GIT_CACHE[ck] = res
    return res


# --- Hunk & Line-Level Staging / Unstaging / Discarding ---

def compute_diff_hunks(old_text: str, new_text: str) -> list[GitDiffHunk]:
    """Compute hunks in-memory aligned 1-to-1 with ``ui.diff_view`` change indices (zero subprocesses)."""
    if old_text == new_text:
        return []
    digest = hashlib.blake2b(
        (f"{len(old_text)}:{old_text}\x00{new_text}").encode("utf-8", errors="replace"),
        digest_size=12,
    ).digest()
    ck = ("mem_hunks", digest)
    if ck in _GIT_CACHE:
        return list(_GIT_CACHE[ck])

    raw_hunks, _ = ui.diff_compute(old_text, new_text, max_hunks=512)
    old_lines = old_text.splitlines(keepends=True)
    new_lines = new_text.splitlines(keepends=True)
    out: list[GitDiffHunk] = []
    for idx, rh in enumerate(raw_hunks):
        rem = [ln.rstrip("\r\n") for ln in old_lines[rh.old_start : rh.old_start + rh.old_count]]
        add = [ln.rstrip("\r\n") for ln in new_lines[rh.new_start : rh.new_start + rh.new_count]]
        out.append(
            GitDiffHunk(
                index=idx,
                old_start=int(rh.old_start),
                old_count=int(rh.old_count),
                new_start=int(rh.new_start),
                new_count=int(rh.new_count),
                removed_lines=rem,
                added_lines=add,
            )
        )
    _GIT_CACHE[ck] = out
    return list(out)


def _splice_text_lines(
    base_text: str,
    start: int,
    count: int,
    replacement_lines: list[str],
) -> str:
    base_lines = base_text.splitlines(keepends=True)
    before = list(base_lines[:start])
    after = list(base_lines[start + count :])
    repl = list(replacement_lines)
    if before and (repl or after) and not before[-1].endswith(("\n", "\r")):
        before[-1] = before[-1] + "\n"
    if repl and after and not repl[-1].endswith(("\n", "\r")):
        repl[-1] = repl[-1] + "\n"
    return "".join(before + repl + after)


def _detect_index_mode(repo_path: str, file_path: str) -> str:
    ls = _git_out(repo_path, ["ls-files", "-s", "--", file_path]).strip()
    if ls:
        mode = ls.split()[0]
        if mode in ("100644", "100755", "120000"):
            return mode
    fpath = Path(repo_path) / file_path
    if fpath.is_file() and os.access(fpath, os.X_OK):
        return "100755"
    return "100644"


def _write_index_blob(repo_path: str, file_path: str, content: str) -> tuple[bool, str]:
    mode = _detect_index_mode(repo_path, file_path)
    code, sha_out, err = _run_git(repo_path, ["hash-object", "-w", "--stdin"], input_text=content)
    if code != 0 or not sha_out.strip():
        return False, (err.strip() or "Failed hashing index blob")
    blob_sha = sha_out.strip()
    code2, _, err2 = _run_git(
        repo_path,
        ["update-index", "--add", "--cacheinfo", f"{mode},{blob_sha},{file_path}"],
    )
    invalidate_git_cache()
    if code2 != 0:
        return False, (err2.strip() or f"Failed updating index for {file_path}")
    return True, blob_sha


def _select_chunk_lines(
    old_chunk: list[str],
    new_chunk: list[str],
    line_indices: Optional[set[int]],
    forward: bool,
) -> list[str]:
    """Build replacement lines for full hunk (``line_indices is None``) or selected change rows.

    Change rows inside a hunk are ordered ``0..M-1`` (removed ``-`` rows) followed by
    ``M..M+K-1`` (added ``+`` rows).
    ``forward=True`` applies selected changes (stage); ``forward=False`` reverts selected changes
    (unstage or discard).
    """
    m = len(old_chunk)
    k = len(new_chunk)
    if line_indices is None:
        return list(new_chunk) if forward else list(old_chunk)
    sel_minus = {i for i in line_indices if 0 <= i < m}
    sel_plus = {j - m for j in line_indices if m <= j < m + k}
    if forward:
        kept_old = [old_chunk[i] for i in range(m) if i not in sel_minus]
        added_new = [new_chunk[j] for j in range(k) if j in sel_plus]
        return kept_old + added_new
    restored_old = [old_chunk[i] for i in range(m) if i in sel_minus]
    kept_new = [new_chunk[j] for j in range(k) if j not in sel_plus]
    return restored_old + kept_new


def git_stage_hunk(
    repo_path: str,
    file_path: str,
    hunk_index: int,
    line_indices: Optional[set[int]] = None,
) -> tuple[bool, str]:
    """Stage a single diff hunk (or selected line indices within that hunk) into the Git index."""
    has_idx, idx_txt = _read_git_blob_exact(repo_path, f":{file_path}")
    if not has_idx and _has_head(repo_path):
        _, idx_txt = _read_git_blob_exact(repo_path, f"HEAD:{file_path}")
    wt_txt = _read_worktree_file(repo_path, file_path)
    hunks = compute_diff_hunks(idx_txt, wt_txt)
    if not (0 <= hunk_index < len(hunks)):
        return False, "Hunk index out of range"
    h = hunks[hunk_index]
    old_lines = idx_txt.splitlines(keepends=True)
    new_lines = wt_txt.splitlines(keepends=True)
    repl = _select_chunk_lines(
        old_lines[h.old_start : h.old_start + h.old_count],
        new_lines[h.new_start : h.new_start + h.new_count],
        line_indices,
        forward=True,
    )
    updated_idx = _splice_text_lines(idx_txt, h.old_start, h.old_count, repl)
    ok, err = _write_index_blob(repo_path, file_path, updated_idx)
    if not ok:
        return False, err
    scope = f"{len(line_indices)} line(s)" if line_indices is not None else f"hunk {hunk_index + 1}/{len(hunks)}"
    return True, f"Staged {scope} in {file_path}"


def git_unstage_hunk(
    repo_path: str,
    file_path: str,
    hunk_index: int,
    line_indices: Optional[set[int]] = None,
) -> tuple[bool, str]:
    """Unstage a single staged diff hunk (or selected lines within that hunk) back to HEAD."""
    has_head_blob = False
    head_txt = ""
    if _has_head(repo_path):
        has_head_blob, head_txt = _read_git_blob_exact(repo_path, f"HEAD:{file_path}")
    _, idx_txt = _read_git_blob_exact(repo_path, f":{file_path}")
    hunks = compute_diff_hunks(head_txt, idx_txt)
    if not (0 <= hunk_index < len(hunks)):
        return False, "Hunk index out of range"
    h = hunks[hunk_index]
    old_lines = head_txt.splitlines(keepends=True)
    new_lines = idx_txt.splitlines(keepends=True)
    repl = _select_chunk_lines(
        old_lines[h.old_start : h.old_start + h.old_count],
        new_lines[h.new_start : h.new_start + h.new_count],
        line_indices,
        forward=False,
    )
    updated_idx = _splice_text_lines(idx_txt, h.new_start, h.new_count, repl)
    if not has_head_blob and updated_idx == "":
        code, _, err = _run_git(repo_path, ["rm", "--cached", "-f", "--", file_path])
        invalidate_git_cache()
        return (code == 0), (err.strip() or f"Unstaged {file_path}")
    ok, err = _write_index_blob(repo_path, file_path, updated_idx)
    if not ok:
        return False, err
    scope = f"{len(line_indices)} line(s)" if line_indices is not None else f"hunk {hunk_index + 1}/{len(hunks)}"
    return True, f"Unstaged {scope} in {file_path}"


def git_discard_hunk(
    repo_path: str,
    file_path: str,
    hunk_index: int,
    line_indices: Optional[set[int]] = None,
) -> tuple[bool, str]:
    """Discard a single working-tree hunk (or selected lines within it) back to the index state."""
    target = _safe_repo_target(repo_path, file_path)
    if target is None:
        return False, "Refusing path outside repository"
    has_idx, idx_txt = _read_git_blob_exact(repo_path, f":{file_path}")
    if not has_idx and _has_head(repo_path):
        _, idx_txt = _read_git_blob_exact(repo_path, f"HEAD:{file_path}")
    wt_txt = _read_worktree_file(repo_path, file_path)
    hunks = compute_diff_hunks(idx_txt, wt_txt)
    if not (0 <= hunk_index < len(hunks)):
        return False, "Hunk index out of range"
    h = hunks[hunk_index]
    old_lines = idx_txt.splitlines(keepends=True)
    new_lines = wt_txt.splitlines(keepends=True)
    repl = _select_chunk_lines(
        old_lines[h.old_start : h.old_start + h.old_count],
        new_lines[h.new_start : h.new_start + h.new_count],
        line_indices,
        forward=False,
    )
    updated_wt = _splice_text_lines(wt_txt, h.new_start, h.new_count, repl)
    try:
        target.write_text(updated_wt, encoding="utf-8")
    except OSError as exc:
        return False, f"Failed discarding hunk: {exc}"
    invalidate_git_cache()
    scope = f"{len(line_indices)} line(s)" if line_indices is not None else f"hunk {hunk_index + 1}/{len(hunks)}"
    return True, f"Discarded {scope} in {file_path}"


# --- Merge Conflict Parser & Resolver ---

def parse_conflict_blocks(text: str) -> list[GitConflictBlock]:
    """Parse standard and diff3 (``<<<<<<<`` / ``|||||||`` / ``=======`` / ``>>>>>>>``) conflict blocks."""
    lines = text.splitlines(keepends=True)
    blocks: list[GitConflictBlock] = []
    n = len(lines)
    i = 0
    while i < n:
        raw = lines[i]
        if raw.startswith("<<<<<<<"):
            start_i = i
            ours_lbl = raw[7:].strip() or "HEAD (Ours)"
            base_lbl = ""
            ours_buf: list[str] = []
            base_buf: list[str] = []
            theirs_buf: list[str] = []
            section = "ours"
            has_base = False
            j = i + 1
            closed = False
            while j < n:
                ln = lines[j]
                if section == "ours" and ln.startswith("|||||||"):
                    has_base = True
                    base_lbl = ln[7:].strip() or "Base"
                    section = "base"
                elif section in ("ours", "base") and ln.startswith("======="):
                    section = "theirs"
                elif section == "theirs" and ln.startswith(">>>>>>>"):
                    theirs_lbl = ln[7:].strip() or "Incoming (Theirs)"
                    blocks.append(
                        GitConflictBlock(
                            index=len(blocks),
                            start_line=start_i,
                            end_line=j + 1,
                            ours_label=ours_lbl,
                            theirs_label=theirs_lbl,
                            ours_text="".join(ours_buf),
                            theirs_text="".join(theirs_buf),
                            base_label=base_lbl,
                            base_text="".join(base_buf),
                            has_base=has_base,
                        )
                    )
                    i = j + 1
                    closed = True
                    break
                else:
                    if section == "ours":
                        ours_buf.append(ln)
                    elif section == "base":
                        base_buf.append(ln)
                    else:
                        theirs_buf.append(ln)
                j += 1
            if not closed:
                i += 1
        else:
            i += 1
    return blocks


def resolve_conflict_block(text: str, block_index: int, strategy: str) -> str:
    """Resolve one conflict region in ``text``.

    ``strategy`` may be ``'ours'``, ``'theirs'``, ``'both_ours_first'``, ``'both_theirs_first'``, or ``'base'``.
    """
    blocks = parse_conflict_blocks(text)
    if not (0 <= block_index < len(blocks)):
        return text
    b = blocks[block_index]
    if strategy == "ours":
        chosen = b.ours_text
    elif strategy == "theirs":
        chosen = b.theirs_text
    elif strategy == "base":
        chosen = b.base_text
    elif strategy == "both_ours_first":
        a = b.ours_text
        if a and b.theirs_text and not a.endswith(("\n", "\r")):
            a += "\n"
        chosen = a + b.theirs_text
    elif strategy == "both_theirs_first":
        t = b.theirs_text
        if t and b.ours_text and not t.endswith(("\n", "\r")):
            t += "\n"
        chosen = t + b.ours_text
    else:
        return text
    repl_lines = chosen.splitlines(keepends=True)
    return _splice_text_lines(text, b.start_line, b.end_line - b.start_line, repl_lines)


def resolve_all_conflicts(text: str, strategy: str) -> str:
    """Resolve all conflict blocks in ``text`` from bottom to top."""
    cur = text
    blocks = parse_conflict_blocks(cur)
    for idx in range(len(blocks) - 1, -1, -1):
        cur = resolve_conflict_block(cur, idx, strategy)
    return cur


def git_conflict_stages(repo_path: str, file_path: str) -> tuple[str, str, str, str]:
    """Return ``(base_txt, ours_txt, theirs_txt, worktree_txt)`` cached per frame."""
    wt_sig = _worktree_stat_sig(repo_path, file_path)
    ck = ("conflict_stages", _GIT_GEN, repo_path, file_path, wt_sig)
    if ck in _GIT_CACHE:
        return _GIT_CACHE[ck]
    base_txt = _read_git_blob(repo_path, f":1:{file_path}")
    ours_txt = _read_git_blob(repo_path, f":2:{file_path}")
    theirs_txt = _read_git_blob(repo_path, f":3:{file_path}")
    wt_txt = _read_worktree_file(repo_path, file_path)
    res = (base_txt, ours_txt, theirs_txt, wt_txt)
    _GIT_CACHE[ck] = res
    return res


def git_resolve_conflict_side(repo_path: str, file_path: str, side: str) -> tuple[bool, str]:
    """Resolve an unmerged file using Git index stages: ``'ours'``, ``'theirs'``, ``'add'``, or ``'rm'``."""
    if side in ("ours", "theirs"):
        c1, _, e1 = _run_git(repo_path, ["checkout", f"--{side}", "--", file_path])
        if c1 != 0:
            # Handle modify/delete conflicts where --ours/--theirs blob does not exist
            stage_num = "2" if side == "ours" else "3"
            exists, _ = _read_git_blob_exact(repo_path, f":{stage_num}:{file_path}")
            if not exists:
                return git_resolve_conflict_side(repo_path, file_path, "rm")
            return False, (e1.strip() or f"Failed checking out {side} for {file_path}")
        return git_stage_file(repo_path, file_path)
    if side == "rm":
        code, _, err = _run_git(repo_path, ["rm", "-f", "--", file_path])
        invalidate_git_cache()
        return (code == 0), (err.strip() or f"Resolved {file_path} by removal")
    return git_stage_file(repo_path, file_path)


def git_sequencer_action(repo_path: str, action: str) -> tuple[bool, str]:
    """Continue, skip, or abort an active merge / rebase / cherry-pick / revert / bisect."""
    seq = inspect_sequencer_state(repo_path)
    if not seq.active:
        return False, "No merge, rebase, cherry-pick, or revert in progress"
    op = seq.operation
    if op == "bisect":
        if action == "abort":
            code, out, err = _run_git(repo_path, ["bisect", "reset"], timeout=15.0)
            invalidate_git_cache()
            return (code == 0), (out.strip() or err.strip() or "Reset bisect session")
        return False, "Use bisect reset to exit bisect"

    if action not in ("continue", "skip", "abort"):
        return False, f"Unknown sequencer action: {action}"
    if op == "merge" and action == "skip":
        return False, "Merge does not support --skip (resolve conflicts or abort)"

    code, out, err = _run_git(
        repo_path,
        [op, f"--{action}"],
        timeout=25.0,
        extra_env={"GIT_EDITOR": "true"},
    )
    invalidate_git_cache()
    raw = (out.strip() or err.strip() or f"{op} --{action} finished").splitlines()
    return (code == 0), (raw[-1] if raw else f"{op} --{action}")


# --- Commit & Non-Interactive History Rewrite Operations ---

def git_commit(repo_path: str, message: str, body: str = "", amend: bool = False) -> tuple[bool, str]:
    args = ["commit", "-m", message.strip()]
    if body.strip():
        args.extend(["-m", body.strip()])
    if amend:
        args.append("--amend")
    code, out, err = _run_git(repo_path, args, timeout=15.0)
    invalidate_git_cache()
    msg = (out.strip() or err.strip() or "Commit finished").splitlines()[-1]
    return (code == 0), msg


def git_amend_extend_head(repo_path: str) -> tuple[bool, str]:
    """Fold staged changes into HEAD without altering its commit message (LazyGit 'A')."""
    code, out, err = _run_git(
        repo_path,
        ["commit", "--amend", "--no-edit"],
        timeout=15.0,
        extra_env={"GIT_EDITOR": "true"},
    )
    invalidate_git_cache()
    msg = (out.strip() or err.strip() or "Amended HEAD with staged changes").splitlines()[-1]
    return (code == 0), msg


def git_undo_last_commit(repo_path: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["reset", "--soft", "HEAD~1"])
    invalidate_git_cache()
    return (code == 0), (err.strip() or out.strip() or "Soft-reset HEAD~1 (changes kept staged)")


def git_cherry_pick(repo_path: str, sha: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["cherry-pick", sha], extra_env={"GIT_EDITOR": "true"})
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Cherry-picked {sha[:8]}")


def git_revert_commit(repo_path: str, sha: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["revert", "--no-edit", sha], extra_env={"GIT_EDITOR": "true"})
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Reverted {sha[:8]}")


def git_reset_to_commit(repo_path: str, target_ref: str, mode: str = "mixed") -> tuple[bool, str]:
    if mode not in ("soft", "mixed", "hard"):
        return False, f"Invalid reset mode: {mode}"
    code, out, err = _run_git(repo_path, ["reset", f"--{mode}", target_ref], timeout=15.0)
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Reset ({mode}) to {target_ref[:10]}")


def git_checkout_commit(repo_path: str, target_ref: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["checkout", target_ref], timeout=15.0)
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Checked out {target_ref[:10]}")


def _commit_parents(repo_path: str, sha: str) -> list[str]:
    raw = _git_out(repo_path, ["rev-list", "--parents", "-n", "1", sha]).strip()
    parts = raw.split()
    return parts[1:] if len(parts) > 1 else []


def _run_noninteractive_sequence_rebase(
    repo_path: str,
    target_sha: str,
    todo_verb: str,
    new_message: Optional[str] = None,
) -> tuple[bool, str]:
    """Rewrite a single linear ancestor commit via ``git rebase -i`` with temporary Python editors."""
    full = _git_out(repo_path, ["rev-parse", "--verify", target_sha]).strip()
    if not full:
        return False, f"Unknown commit {target_sha}"
    anc_code, _, _ = _run_git(repo_path, ["merge-base", "--is-ancestor", full, "HEAD"])
    if anc_code != 0:
        return False, "Commit is not an ancestor of current HEAD"

    parents = _commit_parents(repo_path, full)
    if len(parents) > 1:
        return False, "Cannot rewrite a merge commit via linear rebase"
    if todo_verb in ("squash", "fixup") and not parents:
        return False, "Root commit has no parent commit to squash into"

    # Determine rebase base: squash/fixup needs parent commit in the todo list too!
    if todo_verb in ("squash", "fixup"):
        grandparents = _commit_parents(repo_path, parents[0])
        base_args = [grandparents[0]] if grandparents else ["--root"]
    else:
        base_args = [parents[0]] if parents else ["--root"]

    with tempfile.TemporaryDirectory() as tmpd:
        tmp_path = Path(tmpd)
        seq_script = tmp_path / "seq_edit.py"
        msg_script = tmp_path / "msg_edit.py"
        msg_file = tmp_path / "new_msg.txt"
        done_flag = tmp_path / "msg_applied.flag"

        if new_message is not None:
            msg_file.write_text(new_message, encoding="utf-8")

        seq_script.write_text(
            "import pathlib, subprocess, sys\n"
            "todo_path = pathlib.Path(sys.argv[1])\n"
            f"target_full = {full!r}\n"
            f"verb = {todo_verb!r}\n"
            f"repo = {str(Path(repo_path).resolve())!r}\n"
            "out = []\n"
            "replaced = False\n"
            "for ln in todo_path.read_text(encoding='utf-8').splitlines(keepends=True):\n"
            "    s = ln.strip()\n"
            "    if not replaced and s and not s.startswith('#'):\n"
            "        parts = s.split()\n"
            "        if len(parts) >= 2 and parts[0] in ('pick', 'p'):\n"
            "            r = subprocess.run(['git', '-C', repo, 'rev-parse', '--verify', parts[1]], capture_output=True, text=True)\n"
            "            if r.returncode == 0 and r.stdout.strip() == target_full:\n"
            "                rest = s.split(None, 2)[2] if len(parts) >= 3 else ''\n"
            "                ln = f'{verb} {parts[1]} {rest}'.rstrip() + '\\n'\n"
            "                replaced = True\n"
            "    out.append(ln)\n"
            "todo_path.write_text(''.join(out), encoding='utf-8')\n",
            encoding="utf-8",
        )

        if new_message is not None:
            msg_script.write_text(
                "import pathlib, sys\n"
                "dest = pathlib.Path(sys.argv[1])\n"
                f"src = pathlib.Path({str(msg_file)!r})\n"
                f"flag = pathlib.Path({str(done_flag)!r})\n"
                "if not flag.exists():\n"
                "    dest.write_text(src.read_text(encoding='utf-8'), encoding='utf-8')\n"
                "    flag.write_text('1', encoding='utf-8')\n",
                encoding="utf-8",
            )
        else:
            # Strip comment lines for squash or act as no-op editor
            msg_script.write_text(
                "import pathlib, sys\n"
                "p = pathlib.Path(sys.argv[1])\n"
                "lines = [ln for ln in p.read_text(encoding='utf-8', errors='replace').splitlines(keepends=True) if not ln.startswith('#')]\n"
                "txt = ''.join(lines).strip() + '\\n'\n"
                "p.write_text(txt, encoding='utf-8')\n",
                encoding="utf-8",
            )

        py_q = shlex.quote(sys.executable)
        env = {
            "GIT_SEQUENCE_EDITOR": f"{py_q} {shlex.quote(str(seq_script))}",
            "GIT_EDITOR": f"{py_q} {shlex.quote(str(msg_script))}",
        }
        code, out, err = _run_git(
            repo_path,
            ["rebase", "-i", "--autostash", *base_args],
            timeout=25.0,
            extra_env=env,
        )
        invalidate_git_cache()
        combined = (err.strip() or out.strip() or f"{todo_verb.capitalize()} {full[:8]} complete").splitlines()
        return (code == 0), (combined[-1] if combined else f"{todo_verb} complete")


def git_reword_commit(repo_path: str, sha: str, summary: str, body: str = "") -> tuple[bool, str]:
    clean_sum = summary.strip()
    if not clean_sum:
        return False, "Commit summary cannot be empty"
    head_full = _git_out(repo_path, ["rev-parse", "--verify", "HEAD"]).strip()
    target_full = _git_out(repo_path, ["rev-parse", "--verify", sha]).strip()
    if not target_full:
        return False, f"Unknown commit {sha}"

    if target_full == head_full:
        args = ["commit", "--amend", "--only", "-m", clean_sum]
        if body.strip():
            args.extend(["-m", body.strip()])
        code, out, err = _run_git(repo_path, args, timeout=15.0)
        invalidate_git_cache()
        msg = (out.strip() or err.strip() or f"Reworded {sha[:8]}").splitlines()[-1]
        return (code == 0), msg

    full_msg = f"{clean_sum}\n\n{body.strip()}\n" if body.strip() else f"{clean_sum}\n"
    return _run_noninteractive_sequence_rebase(repo_path, target_full, "reword", new_message=full_msg)


def git_rewrite_commit(repo_path: str, sha: str, action: str) -> tuple[bool, str]:
    """Perform LazyGit interactive history action ``'squash'``, ``'fixup'``, or ``'drop'`` on ``sha``."""
    if action not in ("squash", "fixup", "drop"):
        return False, f"Unsupported rewrite action: {action}"
    return _run_noninteractive_sequence_rebase(repo_path, sha, action)


def git_commit_message(repo_path: str, sha: str) -> tuple[str, str]:
    """Return ``(summary, body)`` for ``sha`` with frame caching."""
    if not sha:
        return "", ""
    ck = ("commit_msg", repo_path, sha)
    if ck in _GIT_CACHE:
        return _GIT_CACHE[ck]
    subj = _git_out(repo_path, ["log", "-n", "1", "--pretty=format:%s", sha])
    body = _git_out(repo_path, ["log", "-n", "1", "--pretty=format:%b", sha]).strip()
    res = (subj.strip(), body)
    _GIT_CACHE[ck] = res
    return res


def git_commit_files(repo_path: str, sha: str) -> list[tuple[str, str]]:
    if not sha:
        return []
    ck = ("commit_files", repo_path, sha)
    if ck in _GIT_CACHE:
        return list(_GIT_CACHE[ck])

    out = _git_out(
        repo_path,
        ["diff-tree", "-m", "--first-parent", "--no-commit-id", "--name-status", "-r", "--root", sha],
    )
    files: list[tuple[str, str]] = []
    seen: set[str] = set()
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            st = parts[0].strip()
            new_p = parts[-1].strip()
            if st.startswith("R") and len(parts) >= 3:
                _RENAME_MAP[(repo_path, sha, new_p)] = parts[1].strip()
            if new_p and new_p not in seen:
                seen.add(new_p)
                files.append((st, new_p))
    _GIT_CACHE[ck] = files
    return list(files)


def git_commit_file_diff_pair(repo_path: str, sha: str, file_path: str) -> tuple[str, str, str]:
    if not sha or not file_path:
        return "", "", detect_lang(file_path)
    ck = ("commit_diff", repo_path, sha, file_path)
    if ck in _GIT_CACHE:
        return _GIT_CACHE[ck]

    git_commit_files(repo_path, sha)
    old_path = _RENAME_MAP.get((repo_path, sha, file_path), file_path)
    lang = detect_lang(file_path)
    parent_ok, _, _ = _run_git(repo_path, ["rev-parse", "--verify", f"{sha}^"])
    old_txt = _read_git_blob(repo_path, f"{sha}^:{old_path}") if parent_ok == 0 else ""
    new_txt = _read_git_blob(repo_path, f"{sha}:{file_path}")
    res = (old_txt, new_txt, lang)
    _GIT_CACHE[ck] = res
    return res


# --- Branch, Tag, Remote & Worktree Operations ---

def git_checkout_branch(repo_path: str, branch_name: str) -> tuple[bool, str]:
    target = branch_name
    if branch_name.startswith("origin/"):
        local_name = branch_name[len("origin/"):]
        if _branch_exists_local(repo_path, local_name):
            target = local_name
        else:
            code, out, err = _run_git(repo_path, ["checkout", "-b", local_name, "--track", branch_name])
            invalidate_git_cache()
            return (code == 0), (out.strip() or err.strip() or f"Checked out {local_name}")
    code, out, err = _run_git(repo_path, ["checkout", target])
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Switched to {target}")


def git_create_branch(
    repo_path: str,
    branch_name: str,
    checkout: bool = True,
    start_point: str = "",
) -> tuple[bool, str]:
    clean = branch_name.strip().replace(" ", "-")
    if not clean:
        return False, "Branch name required"
    args = ["checkout", "-b", clean] if checkout else ["branch", clean]
    if start_point.strip():
        args.append(start_point.strip())
    code, out, err = _run_git(repo_path, args)
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Created branch {clean}")


def git_rename_branch(repo_path: str, old_name: str, new_name: str) -> tuple[bool, str]:
    clean = new_name.strip().replace(" ", "-")
    if not clean:
        return False, "New branch name required"
    code, out, err = _run_git(repo_path, ["branch", "-m", old_name, clean])
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Renamed {old_name} -> {clean}")


def git_delete_branch(repo_path: str, branch_name: str, force: bool = False) -> tuple[bool, str]:
    flag = "-D" if force else "-d"
    code, out, err = _run_git(repo_path, ["branch", flag, branch_name])
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Deleted branch {branch_name}")


def git_merge_branch(repo_path: str, branch_name: str, no_ff: bool = False) -> tuple[bool, str]:
    args = ["merge"]
    if no_ff:
        args.append("--no-ff")
    args.append(branch_name)
    code, out, err = _run_git(repo_path, args, extra_env={"GIT_EDITOR": "true"})
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Merged {branch_name}")


def git_rebase_onto(repo_path: str, onto_ref: str) -> tuple[bool, str]:
    code, out, err = _run_git(
        repo_path,
        ["rebase", onto_ref],
        timeout=25.0,
        extra_env={"GIT_EDITOR": "true"},
    )
    invalidate_git_cache()
    msg = (err.strip() or out.strip() or f"Rebased onto {onto_ref}").splitlines()[-1]
    return (code == 0), msg


def git_fast_forward_branch(repo_path: str, branch_name: str = "") -> tuple[bool, str]:
    args = ["merge", "--ff-only"]
    if branch_name.strip():
        args.append(branch_name.strip())
    code, out, err = _run_git(repo_path, args, timeout=20.0)
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or "Fast-forwarded branch")


def git_create_tag(
    repo_path: str,
    tag_name: str,
    message: str = "",
    target_ref: str = "",
) -> tuple[bool, str]:
    clean = tag_name.strip().replace(" ", "-")
    if not clean:
        return False, "Tag name required"
    args = ["tag", "-a", clean, "-m", message.strip()] if message.strip() else ["tag", clean]
    if target_ref.strip():
        args.append(target_ref.strip())
    code, out, err = _run_git(repo_path, args)
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Created tag {clean}")


def git_delete_tag(repo_path: str, tag_name: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["tag", "-d", tag_name])
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Deleted tag {tag_name}")


def git_remote_add(repo_path: str, name: str, url: str) -> tuple[bool, str]:
    rname, rurl = name.strip(), url.strip()
    if not rname or not rurl:
        return False, "Remote name and URL are required"
    code, out, err = _run_git(repo_path, ["remote", "add", rname, rurl])
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Added remote {rname}")


def git_remote_set_url(repo_path: str, name: str, url: str) -> tuple[bool, str]:
    rname, rurl = name.strip(), url.strip()
    if not rname or not rurl:
        return False, "Remote name and URL are required"
    code, out, err = _run_git(repo_path, ["remote", "set-url", rname, rurl])
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Updated URL for {rname}")


def git_remote_remove(repo_path: str, name: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["remote", "remove", name.strip()])
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Removed remote {name}")


def git_worktree_add(
    repo_path: str,
    target_path: str,
    branch_name: str = "",
    new_branch: bool = True,
) -> tuple[bool, str]:
    tp = target_path.strip()
    if not tp:
        return False, "Worktree directory path is required"
    args = ["worktree", "add"]
    clean_br = branch_name.strip().replace(" ", "-")
    if clean_br:
        if new_branch:
            args.extend(["-b", clean_br, tp])
        else:
            args.extend([tp, clean_br])
    else:
        args.extend(["--detach", tp])
    code, out, err = _run_git(repo_path, args, timeout=15.0)
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Added worktree at {tp}")


def git_worktree_remove(repo_path: str, target_path: str, force: bool = False) -> tuple[bool, str]:
    args = ["worktree", "remove"]
    if force:
        args.append("--force")
    args.append(target_path)
    code, out, err = _run_git(repo_path, args, timeout=15.0)
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Removed worktree {target_path}")


def git_worktree_prune(repo_path: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["worktree", "prune"])
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or "Pruned stale worktree entries")


# --- Stash Operations ---

def git_stash_push(
    repo_path: str,
    message: str = "",
    include_untracked: bool = True,
    staged_only: bool = False,
    keep_index: bool = False,
    file_path: str = "",
) -> tuple[bool, str]:
    args = ["stash", "push"]
    if staged_only:
        args.append("--staged")
    else:
        if include_untracked:
            args.append("-u")
        if keep_index:
            args.append("--keep-index")
    if message.strip():
        args.extend(["-m", message.strip()])
    if file_path.strip():
        args.extend(["--", file_path.strip()])
    code, out, err = _run_git(repo_path, args)
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or "Saved stash")


def git_stash_apply(repo_path: str, stash_ref: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["stash", "apply", stash_ref])
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Applied {stash_ref}")


def git_stash_pop(repo_path: str, stash_ref: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["stash", "pop", stash_ref])
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Popped {stash_ref}")


def git_stash_drop(repo_path: str, stash_ref: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["stash", "drop", stash_ref])
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Dropped {stash_ref}")


def git_stash_branch(repo_path: str, branch_name: str, stash_ref: str) -> tuple[bool, str]:
    clean = branch_name.strip().replace(" ", "-")
    if not clean:
        return False, "Branch name required"
    code, out, err = _run_git(repo_path, ["stash", "branch", clean, stash_ref])
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Created branch {clean} from {stash_ref}")


def git_stash_diff_pair(repo_path: str, stash_ref: str) -> tuple[str, str]:
    ck = ("stash_diff", _GIT_GEN, repo_path, stash_ref)
    if ck in _GIT_CACHE:
        return _GIT_CACHE[ck]
    stat_txt = _git_out(repo_path, ["stash", "show", stash_ref])
    patch_txt = _git_out(repo_path, ["stash", "show", "-p", stash_ref])
    res = (stat_txt, patch_txt[:120_000])
    _GIT_CACHE[ck] = res
    return res


# --- Remote Operations ---

def git_fetch(repo_path: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["fetch", "--all", "--prune"], timeout=25.0)
    invalidate_git_cache()
    return (code == 0), (err.strip() or out.strip() or "Fetched remotes")


def git_push(repo_path: str, force_with_lease: bool = False, set_upstream_branch: str = "") -> tuple[bool, str]:
    args = ["push"]
    if force_with_lease:
        args.append("--force-with-lease")
    if set_upstream_branch.strip():
        args.extend(["-u", "origin", set_upstream_branch.strip()])
    code, out, err = _run_git(repo_path, args, timeout=25.0)
    invalidate_git_cache()
    msg = (err.strip() or out.strip() or "Pushed to remote").splitlines()[-1]
    return (code == 0), msg


def git_pull(repo_path: str, rebase: bool = False) -> tuple[bool, str]:
    args = ["pull", "--rebase"] if rebase else ["pull"]
    code, out, err = _run_git(repo_path, args, timeout=25.0, extra_env={"GIT_EDITOR": "true"})
    invalidate_git_cache()
    msg = (out.strip() or err.strip() or "Pulled from remote").splitlines()[-1]
    return (code == 0), msg


_PROGRESS_PCT_RE = re.compile(r"(\d{1,3})%")


@dataclass
class GitAsyncJob:
    """Non-blocking background Git network/refresh job with live progress streaming."""

    kind: str               # "fetch" | "pull" | "push" | "force_push" | "push_upstream" | "refresh"
    project_id: str
    repo_path: str
    title: str
    command_display: str = ""
    started_at: float = field(default_factory=time.monotonic)
    stage_text: str = "Connecting to remote…"
    progress: Optional[float] = None
    done: bool = False
    cancelled: bool = False
    ok: bool = False
    message: str = ""
    log_output: str = ""
    fresh_stats: Optional[GitStats] = None
    _proc: Optional[subprocess.Popen[bytes]] = field(default=None, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _thread: Optional[threading.Thread] = field(default=None, repr=False)

    def is_done(self) -> bool:
        with self._lock:
            return self.done

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "kind": self.kind,
                "project_id": self.project_id,
                "repo_path": self.repo_path,
                "title": self.title,
                "command_display": self.command_display,
                "elapsed": max(0.0, time.monotonic() - self.started_at),
                "stage_text": self.stage_text,
                "progress": self.progress,
                "done": self.done,
                "cancelled": self.cancelled,
                "ok": self.ok,
                "message": self.message,
                "log_output": self.log_output,
                "fresh_stats": self.fresh_stats,
            }

    def cancel(self) -> None:
        with self._lock:
            if self.done:
                return
            self.cancelled = True
            self.stage_text = "Cancelling…"
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass


def start_git_async_job(
    kind: str,
    project_id: str,
    repo_path: str,
    *,
    rebase: bool = False,
    upstream_branch: str = "",
    timeout: float = 60.0,
) -> GitAsyncJob:
    """Spawn a background thread for Fetch / Pull / Push / Refresh so the UI never freezes."""
    if kind == "fetch":
        git_args = ["fetch", "--all", "--prune", "--progress"]
        title = "Fetching remotes"
        init_stage = "Contacting remote repositories…"
        fallback_msg = "Fetched remotes"
    elif kind == "pull":
        git_args = ["pull", "--rebase", "--progress"] if rebase else ["pull", "--progress"]
        title = "Pulling (rebase)" if rebase else "Pulling from remote"
        init_stage = "Fetching & integrating remote commits…"
        fallback_msg = "Pulled from remote"
    elif kind == "push":
        git_args = ["push", "--progress"]
        title = "Pushing to remote"
        init_stage = "Negotiating refs & uploading objects…"
        fallback_msg = "Pushed to remote"
    elif kind == "force_push":
        git_args = ["push", "--force-with-lease", "--progress"]
        title = "Force-pushing (with lease)"
        init_stage = "Verifying remote lease & uploading…"
        fallback_msg = "Force-pushed with lease"
    elif kind == "push_upstream":
        br = upstream_branch.strip() or "HEAD"
        git_args = ["push", "-u", "origin", br, "--progress"]
        title = f"Pushing -u origin/{br}"
        init_stage = f"Publishing branch {br} to origin…"
        fallback_msg = f"Published {br} to origin"
    else:
        git_args = []
        title = "Refreshing Git workspace"
        init_stage = "Scanning working tree, branches & commit graph…"
        fallback_msg = "Git status refreshed"

    cmd_disp = f"git {' '.join(git_args)}" if git_args else "git status & log scan"
    job = GitAsyncJob(
        kind=kind,
        project_id=project_id,
        repo_path=repo_path,
        title=title,
        command_display=cmd_disp,
        stage_text=init_stage,
    )

    def _consume_stream(pipe: Optional[Any], collector: list[str], update_stage: bool) -> None:
        if pipe is None:
            return
        fd = pipe.fileno()
        pending = ""
        try:
            while True:
                chunk = os.read(fd, 512)
                if not chunk:
                    break
                pending += chunk.decode("utf-8", errors="replace")
                while True:
                    r_pos = pending.find("\r")
                    n_pos = pending.find("\n")
                    if r_pos == -1 and n_pos == -1:
                        break
                    cut = r_pos if (r_pos != -1 and (n_pos == -1 or r_pos < n_pos)) else n_pos
                    sep = pending[cut]
                    seg = pending[:cut].strip()
                    pending = pending[cut + 1 :]
                    if not seg:
                        continue
                    if sep == "\n":
                        collector.append(seg)
                    if update_stage:
                        m = _PROGRESS_PCT_RE.search(seg)
                        with job._lock:
                            if not job.cancelled:
                                job.stage_text = seg[:84]
                                if m:
                                    job.progress = min(1.0, max(0.0, int(m.group(1)) / 100.0))
        except OSError:
            pass
        finally:
            rem = pending.strip()
            if rem:
                collector.append(rem)
            try:
                pipe.close()
            except OSError:
                pass

    def _worker() -> None:
        if kind == "refresh":
            try:
                fresh = inspect_repo(repo_path)
                with job._lock:
                    job.fresh_stats = fresh
                    job.ok = True
                    job.message = fallback_msg
                    job.done = True
            except Exception as exc:
                with job._lock:
                    job.ok = False
                    job.message = str(exc)
                    job.done = True
            return

        env = dict(os.environ)
        env.setdefault("GIT_TERMINAL_PROMPT", "0")
        env.setdefault("GCM_INTERACTIVE", "never")
        env["GIT_EDITOR"] = "true"

        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        timed_out = False
        code = 1

        try:
            proc = subprocess.Popen(
                ["git", "-C", repo_path, *git_args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            with job._lock:
                job._proc = proc
                if job.cancelled:
                    proc.terminate()

            t_out = threading.Thread(target=_consume_stream, args=(proc.stdout, stdout_lines, False), daemon=True)
            t_err = threading.Thread(target=_consume_stream, args=(proc.stderr, stderr_lines, True), daemon=True)
            t_out.start()
            t_err.start()

            deadline = time.monotonic() + timeout
            while proc.poll() is None:
                if job.cancelled:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    break
                if time.monotonic() >= deadline:
                    timed_out = True
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    break
                time.sleep(0.04)

            try:
                code = proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass
                code = proc.wait(timeout=1.0)

            t_out.join(timeout=1.0)
            t_err.join(timeout=1.0)
        except Exception as exc:
            stderr_lines.append(str(exc))
            code = 1

        invalidate_git_cache()
        fresh: Optional[GitStats] = None
        if not job.cancelled:
            with job._lock:
                job.stage_text = "Updating workspace state…"
                job.progress = None
            try:
                fresh = inspect_repo(repo_path)
            except Exception:
                fresh = None

        non_progress_err = [
            ln for ln in stderr_lines
            if not ln.startswith(("Enumerating objects:", "Counting objects:", "Compressing objects:", "Writing objects:", "Receiving objects:", "Resolving deltas:"))
        ]
        summary_candidates = (stdout_lines + non_progress_err) if code == 0 else (non_progress_err + stdout_lines)
        final_msg = summary_candidates[-1] if summary_candidates else fallback_msg
        if job.cancelled:
            final_msg = f"Cancelled {title.lower()}"
        elif timed_out:
            final_msg = f"{title} timed out after {int(timeout)}s"
            code = 1

        combined_log = "\n".join(stdout_lines + non_progress_err).strip()
        with job._lock:
            job.fresh_stats = fresh
            job.ok = (code == 0) and not job.cancelled and not timed_out
            job.message = final_msg
            job.log_output = combined_log
            job.done = True

    worker = threading.Thread(target=_worker, name=f"hibi-git-{kind}", daemon=True)
    job._thread = worker
    worker.start()
    return job


# --- Blame & Terminal ---

def git_file_blame(repo_path: str, file_path: str, max_lines: int = 500) -> tuple[list[str], list[int], list[dict[str, Any]], str, int]:
    """Parse ``git blame --line-porcelain`` for ``ui.blame`` with frame caching."""
    wt_sig = _worktree_stat_sig(repo_path, file_path)
    ck = ("blame", _GIT_GEN, repo_path, file_path, max_lines, wt_sig)
    if ck in _GIT_CACHE:
        return _GIT_CACHE[ck]

    lang = detect_lang(file_path)
    now_ts = int(time.time())
    code, out, _ = _run_git(repo_path, ["blame", "--line-porcelain", "--", file_path], timeout=12.0)
    if code != 0 or not out:
        empty_res = ([], [], [], lang, now_ts)
        _GIT_CACHE[ck] = empty_res
        return empty_res

    lines: list[str] = []
    line_commit: list[int] = []
    commits: list[dict[str, Any]] = []
    sha_to_idx: dict[str, int] = {}

    cur_sha = ""
    meta: dict[str, dict[str, Any]] = {}

    for raw in out.splitlines():
        if raw.startswith("\t"):
            content = raw[1:]
            if cur_sha not in sha_to_idx:
                m = meta.get(cur_sha, {})
                sha_to_idx[cur_sha] = len(commits)
                commits.append(
                    {
                        "hash": cur_sha[:8],
                        "author": m.get("author", "Unknown"),
                        "summary": m.get("summary", ""),
                        "time": int(m.get("time", now_ts)),
                    }
                )
            lines.append(content)
            line_commit.append(sha_to_idx[cur_sha])
            if len(lines) >= max_lines:
                break
            continue

        parts = raw.split(" ", 1)
        head = parts[0]
        if len(head) == 40 and all(ch in "0123456789abcdef" for ch in head):
            cur_sha = head
            meta.setdefault(cur_sha, {})
        elif cur_sha:
            if head == "author" and len(parts) > 1:
                meta[cur_sha]["author"] = parts[1]
            elif head == "author-time" and len(parts) > 1:
                try:
                    meta[cur_sha]["time"] = int(parts[1].strip())
                except ValueError:
                    pass
            elif head == "summary" and len(parts) > 1:
                meta[cur_sha]["summary"] = parts[1]

    res = (lines, line_commit, commits, lang, now_ts)
    _GIT_CACHE[ck] = res
    return res


def git_run_subcommand(repo_path: str, command_line: str) -> tuple[bool, str]:
    """Execute a git command inside ``repo_path`` for the integrated Git console."""
    raw = command_line.strip()
    if not raw:
        return True, ""
    try:
        tokens = shlex.split(raw)
    except ValueError as exc:
        return False, f"Parse error: {exc}"
    if not tokens:
        return True, ""
    if tokens[0] == "git":
        tokens = tokens[1:]
    if not tokens:
        tokens = ["status", "-sb"]
    code, out, err = _run_git(repo_path, tokens, timeout=15.0, extra_env={"GIT_EDITOR": "true"})
    invalidate_git_cache()
    combined = "\n".join(part for part in (out.rstrip(), err.rstrip()) if part)
    return (code == 0), (combined or "(ok)")
