from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
import shlex
import subprocess
import time
from typing import Any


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
    status: str  # raw XY status e.g. 'M ', ' M', 'MM', '??'
    path: str
    index_status: str = " "
    worktree_status: str = " "
    orig_path: str = ""

    @property
    def staged(self) -> bool:
        return self.index_status not in (" ", "?", "!")

    @property
    def has_unstaged(self) -> bool:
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


def _run_git(repo_path: str, args: list[str], timeout: float = 8.0) -> tuple[int, str, str]:
    try:
        res = subprocess.run(
            ["git", "-C", repo_path, *args],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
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


def inspect_repo(repo_path: str) -> GitStats:
    p = Path(repo_path).expanduser()
    if not p.exists():
        return GitStats(valid=False)
    inside = _git_out(str(p), ["rev-parse", "--is-inside-work-tree"]).strip()
    if inside != "true":
        return GitStats(valid=False)

    rp = str(p)
    stats = GitStats(valid=True)

    # Branch & remote tracking
    branch = _git_out(rp, ["symbolic-ref", "--short", "-q", "HEAD"]).strip()
    if not branch:
        short_head = _git_out(rp, ["rev-parse", "--short", "HEAD"]).strip()
        branch = f"HEAD@{short_head}" if short_head else "main (unborn)"
    stats.branch = branch

    remote_url = _git_out(rp, ["remote", "get-url", "origin"]).strip()
    if not remote_url:
        remotes = _git_out(rp, ["remote"]).splitlines()
        if remotes:
            remote_url = _git_out(rp, ["remote", "get-url", remotes[0].strip()]).strip()
    stats.remote_url = remote_url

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
            ["log", "--branches", "--tags", "--remotes", "HEAD", "-n", "65", "--date=short", f"--pretty=format:{log_fmt}"],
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
            is_remote = bname.startswith("origin/") or ("/" in bname and head_mark != "*" and not _branch_exists_local(rp, bname))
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
    for line in tag_out.splitlines()[:30]:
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

    # Tracked files (for Blame picker)
    ls_out = _git_out(rp, ["ls-files"])
    stats.tracked_files = [ln.strip() for ln in ls_out.splitlines() if ln.strip()][:300]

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
    if untracked:
        target = (Path(repo_path) / file_path).resolve()
        repo_root = Path(repo_path).resolve()
        if not str(target).startswith(str(repo_root)):
            return False, "Refusing path outside repository"
        code, _, err = _run_git(repo_path, ["clean", "-fd", "--", file_path])
        invalidate_git_cache()
        return (code == 0), (err.strip() or f"Removed untracked {file_path}")
    code, _, err = _run_git(repo_path, ["checkout", "--", file_path])
    invalidate_git_cache()
    return (code == 0), (err.strip() or f"Discarded unstaged changes in {file_path}")


def _read_git_blob(repo_path: str, spec: str, max_chars: int = 120_000) -> str:
    code, out, _ = _run_git(repo_path, ["show", spec])
    if code != 0:
        return ""
    return out[:max_chars]


def _read_worktree_file(repo_path: str, rel_path: str, max_chars: int = 120_000) -> str:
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
    old_txt = _read_git_blob(repo_path, f":{file_path}")
    if not old_txt and _has_head(repo_path):
        old_txt = _read_git_blob(repo_path, f"HEAD:{file_path}")
    new_txt = _read_worktree_file(repo_path, file_path)
    res = (old_txt, new_txt, lang)
    _GIT_CACHE[ck] = res
    return res


# --- Commit & History Operations ---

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


def git_undo_last_commit(repo_path: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["reset", "--soft", "HEAD~1"])
    invalidate_git_cache()
    return (code == 0), (err.strip() or out.strip() or "Soft-reset HEAD~1 (changes kept staged)")


def git_cherry_pick(repo_path: str, sha: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["cherry-pick", sha])
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Cherry-picked {sha[:8]}")


def git_revert_commit(repo_path: str, sha: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["revert", "--no-edit", sha])
    invalidate_git_cache()
    return (code == 0), (out.strip() or err.strip() or f"Reverted {sha[:8]}")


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

    # Ensure rename mapping is populated for this commit
    git_commit_files(repo_path, sha)
    old_path = _RENAME_MAP.get((repo_path, sha, file_path), file_path)
    lang = detect_lang(file_path)
    parent_ok, _, _ = _run_git(repo_path, ["rev-parse", "--verify", f"{sha}^"])
    old_txt = _read_git_blob(repo_path, f"{sha}^:{old_path}") if parent_ok == 0 else ""
    new_txt = _read_git_blob(repo_path, f"{sha}:{file_path}")
    res = (old_txt, new_txt, lang)
    _GIT_CACHE[ck] = res
    return res


# --- Branch & Tag Operations ---

def git_checkout_branch(repo_path: str, branch_name: str) -> tuple[bool, str]:
    target = branch_name
    if branch_name.startswith("origin/"):
        local_name = branch_name[len("origin/"):]
        if _branch_exists_local(repo_path, local_name):
            target = local_name
        else:
            code, out, err = _run_git(repo_path, ["checkout", "-b", local_name, "--track", branch_name])
            return (code == 0), (out.strip() or err.strip() or f"Checked out {local_name}")
    code, out, err = _run_git(repo_path, ["checkout", target])
    return (code == 0), (out.strip() or err.strip() or f"Switched to {target}")


def git_create_branch(repo_path: str, branch_name: str, checkout: bool = True) -> tuple[bool, str]:
    clean = branch_name.strip().replace(" ", "-")
    if not clean:
        return False, "Branch name required"
    args = ["checkout", "-b", clean] if checkout else ["branch", clean]
    code, out, err = _run_git(repo_path, args)
    return (code == 0), (out.strip() or err.strip() or f"Created branch {clean}")


def git_delete_branch(repo_path: str, branch_name: str, force: bool = False) -> tuple[bool, str]:
    flag = "-D" if force else "-d"
    code, out, err = _run_git(repo_path, ["branch", flag, branch_name])
    return (code == 0), (out.strip() or err.strip() or f"Deleted branch {branch_name}")


def git_merge_branch(repo_path: str, branch_name: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["merge", branch_name])
    return (code == 0), (out.strip() or err.strip() or f"Merged {branch_name}")


def git_create_tag(repo_path: str, tag_name: str, message: str = "") -> tuple[bool, str]:
    clean = tag_name.strip().replace(" ", "-")
    if not clean:
        return False, "Tag name required"
    args = ["tag", "-a", clean, "-m", message.strip()] if message.strip() else ["tag", clean]
    code, out, err = _run_git(repo_path, args)
    return (code == 0), (out.strip() or err.strip() or f"Created tag {clean}")


def git_delete_tag(repo_path: str, tag_name: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["tag", "-d", tag_name])
    return (code == 0), (out.strip() or err.strip() or f"Deleted tag {tag_name}")


# --- Stash Operations ---

def git_stash_push(repo_path: str, message: str = "", include_untracked: bool = True) -> tuple[bool, str]:
    args = ["stash", "push"]
    if include_untracked:
        args.append("-u")
    if message.strip():
        args.extend(["-m", message.strip()])
    code, out, err = _run_git(repo_path, args)
    return (code == 0), (out.strip() or err.strip() or "Saved stash")


def git_stash_apply(repo_path: str, stash_ref: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["stash", "apply", stash_ref])
    return (code == 0), (out.strip() or err.strip() or f"Applied {stash_ref}")


def git_stash_pop(repo_path: str, stash_ref: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["stash", "pop", stash_ref])
    return (code == 0), (out.strip() or err.strip() or f"Popped {stash_ref}")


def git_stash_drop(repo_path: str, stash_ref: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["stash", "drop", stash_ref])
    return (code == 0), (out.strip() or err.strip() or f"Dropped {stash_ref}")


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
    return (code == 0), (err.strip() or out.strip() or "Fetched remotes")


def git_push(repo_path: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["push"], timeout=25.0)
    msg = (err.strip() or out.strip() or "Pushed to remote").splitlines()[-1]
    return (code == 0), msg


def git_pull(repo_path: str) -> tuple[bool, str]:
    code, out, err = _run_git(repo_path, ["pull"], timeout=25.0)
    msg = (out.strip() or err.strip() or "Pulled from remote").splitlines()[-1]
    return (code == 0), msg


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
    code, out, err = _run_git(repo_path, tokens, timeout=15.0)
    invalidate_git_cache()
    combined = "\n".join(part for part in (out.rstrip(), err.rstrip()) if part)
    return (code == 0), (combined or "(ok)")
