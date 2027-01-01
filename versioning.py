"""Single version of the bot: the hash of the current commit of the deployed branch."""

import os
import subprocess

PROJECT_ROOT = os.path.abspath(os.path.dirname(__file__))


def git_commit_hash():
    """Return the full hash of the current commit (HEAD)."""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        return proc.stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return None


def bot_version():
    """Return the hash of the current commit, or \"unknown\" if git is unavailable."""
    return git_commit_hash() or "unknown"
