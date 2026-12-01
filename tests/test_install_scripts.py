"""Static checks of the Windows install scripts (issue #32, ADR 0022)."""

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


def test_installer_constraints_match_uv_lock():
    """The installer must install the versions the tests ran with; regenerate with uv export."""
    locked = locked_versions()
    stale = {name: (version, locked.get(name)) for name, version in constraints().items() if locked.get(name) != version}
    assert not stale, f"scripts/install-constraints.txt is out of date with uv.lock (pinned, locked): {stale}"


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
