"""Guards against drift in repository metadata.

The supported minimum Python version is declared in three places that must agree:
the README requirements, packaging metadata (pyproject.toml)
and the CI runtime (.github/workflows/ci.yml, when shipped). Build artifacts such as egg-info
must also stay out of version control.
"""

import re
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent


def _requires_python_minimum() -> str:
    pyproject = tomllib.loads((ROOT_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    spec = pyproject["project"]["requires-python"]
    match = re.fullmatch(r">=\s*(\d+\.\d+(?:\.\d+)?)", spec.strip())
    assert match, f"requires-python must be a single '>=X.Y[.Z]' bound, got {spec!r}"
    return match.group(1)


def _readme_minimums() -> set[str]:
    readme = (ROOT_DIR / "README.md").read_text(encoding="utf-8")
    versions = set(re.findall(r"Python (\d+\.\d+(?:\.\d+)?) or higher", readme))
    assert versions, "README.md must state the minimum Python version as 'Python X.Y[.Z] or higher'"
    return versions


def _ci_python_version() -> str:
    workflow = (ROOT_DIR / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    match = re.search(r"python-version:\s*[\"']?(\d+\.\d+(?:\.\d+)?)[\"']?", workflow)
    assert match, "ci.yml must pin a python-version"
    return match.group(1)


def _minor(version: str) -> tuple[int, int]:
    major, minor = version.split(".")[:2]
    return int(major), int(minor)


def test_requires_python_matches_readme() -> None:
    assert _readme_minimums() == {_requires_python_minimum()}


def test_ci_runs_the_supported_minor_version() -> None:
    if not (ROOT_DIR / ".github" / "workflows" / "ci.yml").exists():
        pytest.skip("CI workflow not shipped in this source export")
    # CI pins a minor series (e.g. "3.12") and gets its latest patch release, so only
    # the minor version has to match the minimum in requires-python.
    assert _minor(_ci_python_version()) == _minor(_requires_python_minimum())


def test_egg_info_is_not_tracked() -> None:
    ignored = (ROOT_DIR / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "*.egg-info/" in [line.strip() for line in ignored], ".gitignore must exclude *.egg-info/"

    # Source exports (zip/tarball) carry no .git folder; the ignore rule above is
    # then the only guard, so the tracked-files check runs only inside a checkout.
    if not (ROOT_DIR / ".git").exists():
        return
    tracked = subprocess.run(
        ["git", "ls-files", "--", "*.egg-info/*"],
        cwd=ROOT_DIR,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert tracked == "", f"egg-info build artifacts are tracked by git:\n{tracked}"


def test_package_version_matches_pyproject() -> None:
    import musicmatch

    pyproject = tomllib.loads((ROOT_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    assert musicmatch.__version__ == pyproject["project"]["version"]


def test_license_uses_spdx_expression() -> None:
    # The TOML-table form `license = { text = "..." }` is deprecated by setuptools,
    # which stops supporting it after 2027-02-18; the SPDX string needs setuptools>=77.
    pyproject = tomllib.loads((ROOT_DIR / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["license"] == "MIT"
    assert "LICENSE" in pyproject["project"]["license-files"]
    assert "setuptools>=77.0.0" in pyproject["build-system"]["requires"]
