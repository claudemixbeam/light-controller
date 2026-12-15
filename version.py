"""App version shown in the UI (bottom-right of the Settings tab).

Bump ``__version__`` when releasing. ``app_version()`` adds the short git
commit when the app runs from a git checkout, so two builds with the same
number can still be told apart.
"""

from __future__ import annotations

from pathlib import Path

__version__ = "0.20.0"

BASE_DIR = Path(__file__).resolve().parent


def git_commit(base: Path = BASE_DIR) -> str | None:
    """Short commit id of the checkout at ``base``, read from .git directly."""
    git_dir = base / ".git"
    try:
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref:"):
            ref = head[4:].strip()
            ref_file = git_dir / ref
            if ref_file.exists():
                sha = ref_file.read_text(encoding="utf-8").strip()
            else:
                sha = ""
                packed = git_dir / "packed-refs"
                if packed.exists():
                    for line in packed.read_text(encoding="utf-8").splitlines():
                        parts = line.split()
                        if len(parts) == 2 and parts[1] == ref:
                            sha = parts[0]
                            break
        else:
            sha = head
    except OSError:
        return None
    sha = sha.strip()
    if len(sha) < 7 or any(c not in "0123456789abcdef" for c in sha.lower()):
        return None
    return sha[:7]


def app_version(base: Path = BASE_DIR) -> str:
    commit = git_commit(base)
    return f"v{__version__} ({commit})" if commit else f"v{__version__}"
