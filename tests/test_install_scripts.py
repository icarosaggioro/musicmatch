"""Static checks of the Windows install scripts (issue #32, ADR 0022)."""

import importlib.util
import re
import shutil
import subprocess
import tomllib
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def locked_versions() -> dict[str, str]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    return {normalize(p["name"]): p["version"] for p in lock["package"] if "version" in p}


def constraints() -> dict[str, str]:
    pins = {}
    for line in (SCRIPTS / "install-constraints.txt").read_text(encoding="utf-8").splitlines():
        line = line.split(";")[0].strip()
        if line and not line.startswith("#"):
            name, version = line.split("==")
            pins[normalize(name)] = version.strip()
    return pins


def stale_pins(pinned: dict[str, str], locked: dict[str, str]) -> dict[str, tuple[str, str | None]]:
    """Return the pins that differ from the lock, as name -> (pinned, locked)."""
    return {name: (version, locked.get(name)) for name, version in pinned.items() if locked.get(name) != version}


def load_export_script():
    spec = importlib.util.spec_from_file_location("export_constraints", SCRIPTS / "export_constraints.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_installer_constraints_match_uv_lock():
    """The installer must install the versions the tests ran with (issue #58)."""
    stale = stale_pins(constraints(), locked_versions())
    assert not stale, (
        f"scripts/install-constraints.txt is out of date with uv.lock (pinned, locked): {stale}. "
        "Run: python scripts/export_constraints.py"
    )


def test_stale_pin_detection_flags_a_pin_that_left_the_lock_behind():
    """A Dependabot PR that bumps only the constraints file must be caught (#59)."""
    locked = {"certifi": "2026.7.22", "pyasn1": "0.6.4"}
    assert stale_pins({"certifi": "2026.7.22", "pyasn1": "0.6.4"}, locked) == {}
    assert stale_pins({"certifi": "2026.10.18", "pyasn1": "0.6.4"}, locked) == {"certifi": ("2026.10.18", "2026.7.22")}
    assert stale_pins({"gone": "1.0"}, locked) == {"gone": ("1.0", None)}


def test_constraints_file_keeps_the_header_that_names_its_generator():
    """Regenerating must not drop the header (#58); it points at the export script."""
    text = (SCRIPTS / "install-constraints.txt").read_text(encoding="utf-8")
    assert text.startswith(load_export_script().HEADER), "header missing; run: python scripts/export_constraints.py"


def test_export_script_prepends_the_header_to_uv_output():
    export = load_export_script()
    assert export.render("anyio==4.15.1\r\ncertifi==2026.11.20\r\n") == export.HEADER + "anyio==4.15.1\ncertifi==2026.11.20\n"
    assert export.render("anyio==4.15.1") == export.HEADER + "anyio==4.15.1\n"
    assert "--frozen" in export.EXPORT_COMMAND and "--no-dev" in export.EXPORT_COMMAND


def test_dependabot_watches_the_lock_and_actions_but_not_the_review_action():
    """Dependency updates are automated (guide 08, #58); the review action is bumped by hand."""
    config = (ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8")
    assert re.search(r'package-ecosystem:\s*"uv"', config)
    assert re.search(r'package-ecosystem:\s*"github-actions"', config)
    assert config.count('interval: "weekly"') == 2
    assert config.count("open-pull-requests-limit: 5") == 2
    assert re.search(r'dependency-name:\s*"alibaba/open-code-review"', config)
    assert '"scripts/install-constraints.txt"' in config


def test_every_runtime_dependency_is_pinned_for_the_installer():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    names = {normalize(re.split(r"[<>=!~\[; ]", dep, maxsplit=1)[0]) for dep in project["dependencies"]}
    missing = names - set(constraints())
    assert not missing, f"not pinned in scripts/install-constraints.txt: {sorted(missing)}"


def test_scripts_are_ascii_for_windows_powershell():
    """Windows PowerShell 5.1 reads a .ps1 without BOM as the ANSI code page."""
    for name in ("install.ps1", "uninstall.ps1"):
        text = (SCRIPTS / name).read_bytes()
        assert text.isascii(), f"scripts/{name} has non-ASCII characters"


def test_scripts_resolve_the_data_folder_like_the_app():
    """Both scripts must agree with musicmatch.config.user_data_dir on Windows."""
    for name in ("install.ps1", "uninstall.ps1"):
        text = (SCRIPTS / name).read_text(encoding="ascii")
        assert "$env:MUSICMATCH_HOME" in text
        assert 'Join-Path $local "MusicMatch"' in text
        assert 'Join-Path $HOME "AppData\\Local"' in text


POWERSHELL = shutil.which("powershell") or shutil.which("pwsh")


def _assert_safe_archive(zip_path: Path, destination: Path) -> subprocess.CompletedProcess:
    """Runs the installer's own Assert-SafeArchive function on a zip file."""
    text = (SCRIPTS / "install.ps1").read_text(encoding="ascii")
    function = re.search(r"^function Assert-SafeArchive.*?^}$", text, re.S | re.M).group(0)
    command = f"$ErrorActionPreference = 'Stop'\n{function}\nAssert-SafeArchive '{zip_path}' '{destination}'"
    return subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", command],
                          capture_output=True, text=True, timeout=60)


@pytest.mark.skipif(POWERSHELL is None, reason="PowerShell not installed")
def test_installer_refuses_archives_that_write_outside_the_destination(tmp_path):
    safe, evil = tmp_path / "safe.zip", tmp_path / "evil.zip"
    with zipfile.ZipFile(safe, "w") as archive:
        archive.writestr("ffmpeg-build/bin/ffmpeg.exe", b"x")
    with zipfile.ZipFile(evil, "w") as archive:
        archive.writestr("ffmpeg-build/bin/ffmpeg.exe", b"x")
        archive.writestr("../escaped.txt", b"x")
    destination = tmp_path / "unpacked"

    assert _assert_safe_archive(safe, destination).returncode == 0
    refused = _assert_safe_archive(evil, destination)
    assert refused.returncode != 0 and "Unsafe path" in refused.stderr + refused.stdout
