"""Regenerate scripts/install-constraints.txt from uv.lock (issue #58).

scripts/install.ps1 installs MusicMatch with these pinned versions, and a test fails
when they differ from uv.lock. Run this after any change to uv.lock, including a
Dependabot PR:

    python scripts/export_constraints.py

It runs `uv export` on the lock as it is (--frozen, no re-resolution) and keeps the
header, which `uv export -o` would overwrite.
"""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "scripts" / "install-constraints.txt"

HEADER = (
    "# Locked runtime dependency versions for scripts/install.ps1 (uv tool install --constraints).\n"
    "# Generated from uv.lock; regenerate after any uv.lock change (Dependabot PRs included):\n"
    "#   python scripts/export_constraints.py\n"
)

EXPORT_COMMAND = [
    "uv", "export", "--frozen", "--no-dev", "--no-hashes",
    "--no-emit-project", "--no-header", "--no-annotate",
]


def render(exported: str) -> str:
    """Return the file content: the header, then uv's output with LF line endings."""
    body = exported.replace("\r\n", "\n")
    if body and not body.endswith("\n"):
        body += "\n"
    return HEADER + body


def main() -> int:
    try:
        result = subprocess.run(EXPORT_COMMAND, cwd=ROOT, capture_output=True, text=True, check=False)
    except FileNotFoundError:
        print("uv not found on PATH; install it from https://docs.astral.sh/uv/", file=sys.stderr)
        return 1
    if result.returncode != 0:
        print(result.stderr, file=sys.stderr)
        return result.returncode
    TARGET.write_text(render(result.stdout), encoding="utf-8", newline="\n")
    print(f"Wrote {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
