"""Opt-in external integrations. Authentication stays with gh/git, never Hibi."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import re
import sqlite3
import subprocess
import tempfile

_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix='hibi-integrations')


def run_command(args: list[str], cwd: Path | None = None, timeout=30) -> str:
    proc = subprocess.run(
        args,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GH_PROMPT_DISABLED': '1'},
    )
    if proc.returncode:
        raise RuntimeError((proc.stderr or proc.stdout or 'Command failed').strip()[:1000])
    return proc.stdout


def github_repo(url: str) -> str:
    m = re.fullmatch(
        r'(?:https://github\.com/|git@github\.com:)([A-Za-z0-9][\w.-]*/[A-Za-z0-9][\w.-]*?)(?:\.git)?/?',
        (url or '').strip(),
    )
    if not m:
        raise ValueError('Set a github.com owner/repository URL in project settings.')
    return m[1]


def fetch_pull_requests(url: str):
    """Returns a Future: no network requests on the render thread."""
    repo = github_repo(url)
    return _POOL.submit(
        run_command,
        [
            'gh', 'pr', 'list', f'--repo={repo}', '--state', 'open',
            '--limit', '30', '--json', 'number,title,url,headRefName,isDraft,statusCheckRollup',
        ],
    )


def snapshot(db, target: Path) -> Path:
    """SQLite online backup API; atomic rename, owner-only permissions on POSIX."""
    target = target.expanduser().resolve()
    if target == db.path.resolve():
        raise ValueError('Snapshot cannot replace the live database.')
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.hibi-', dir=target.parent)
    os.close(fd)
    try:
        with sqlite3.connect(tmp) as conn:
            db.conn.backup(conn)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        Path(tmp).replace(target)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return target


def sync_snapshot(db, folder: Path, action: str) -> Path:
    """Explicit single-writer snapshot exchange, not live-database merging.

    The user creates/clones a PRIVATE repo first. Downloads never replace the
    open database. A separate CLI restore requires --yes and a safety backup.
    """
    folder = folder.expanduser().resolve(strict=True)
    if not (folder / '.git').exists():
        raise ValueError('Choose an existing private Git repository for snapshots.')
    # Never stage app source changes or the user's unrelated working tree.
    app_repo = Path(__file__).resolve().parents[2]
    if folder == app_repo or folder == Path.cwd().resolve():
        raise ValueError('Use a separate snapshot repository, not the application/source directory.')
    target = folder / 'hibi.sqlite3'
    if action == 'push':
        if run_command(['git', 'status', '--porcelain'], folder).strip():
            raise ValueError('Snapshot repository must be clean before publishing.')
        snapshot(db, target)
        run_command(['git', 'add', '--', 'hibi.sqlite3'], folder)
        changed = run_command(['git', 'diff', '--cached', '--name-only'], folder).strip()
        if changed:
            run_command(['git', 'commit', '-m', 'Hibi workspace snapshot'], folder)
        run_command(['git', 'push'], folder, timeout=60)
    elif action == 'pull':
        if run_command(['git', 'status', '--porcelain'], folder).strip():
            raise ValueError('Snapshot repository must be clean before downloading.')
        run_command(['git', 'pull', '--ff-only'], folder, timeout=60)
        if not target.is_file():
            raise ValueError('No hibi.sqlite3 snapshot in repository.')
    else:
        raise ValueError('Use push or pull.')
    return target


def restore_snapshot(source: Path, target: Path) -> None:
    """CLI only: Hibi must be closed on every machine before restore."""
    source, target = source.expanduser().resolve(strict=True), target.expanduser().resolve()
    if source == target:
        raise ValueError('Source is the active database.')
    # Validate before touching the user's existing data. No pickle or SQL script.
    with sqlite3.connect(f'{source.as_uri()}?mode=ro', uri=True) as conn:
        if conn.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise ValueError('Invalid SQLite snapshot.')
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'projects', 'tasks', 'notes', 'settings'} <= tables:
            raise ValueError('Not a Hibi workspace.')
        target.parent.mkdir(parents=True, exist_ok=True)
        safety_path = Path(str(target) + '.before-restore')
        if target.exists():
            with sqlite3.connect(target) as old, sqlite3.connect(safety_path) as safety:
                old.backup(safety)
            try:
                os.chmod(safety_path, 0o600)
            except OSError:
                pass
        with sqlite3.connect(target) as dest:
            conn.backup(dest)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
