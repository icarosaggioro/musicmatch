"""Guards that secret-named environment variables are never read with a fallback default.

A default such as ``os.getenv("API_KEY", "...")`` invites a real value to be pasted into the
code one day, and content checks flag the pattern even when the default is empty. Secrets are
read with ``os.getenv(name)`` (``None`` when unset) and checked where they are used.
"""

import re
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
SECRET_WITH_DEFAULT = re.compile(
    r"""(?:os\.getenv|os\.environ\.get|environ\.get)\(\s*["'][A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD)["']\s*,"""
)


def test_secret_environment_variables_have_no_default() -> None:
    offenders = []
    for path in sorted(SRC_DIR.rglob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if SECRET_WITH_DEFAULT.search(line):
                offenders.append(f"{path.relative_to(SRC_DIR).as_posix()}:{number}: {line.strip()}")
    assert offenders == [], "secret read with a fallback default:\n" + "\n".join(offenders)
