"""Which copy of MusicMatch is running: /version and musicmatch --version (issue #73)."""

import json
import platform
from importlib.metadata import PackageNotFoundError
from unittest.mock import MagicMock, patch

import pytest

import musicmatch
from musicmatch import build_info, cli
from musicmatch.build_info import NO_RECORD, NOT_INSTALLED, UNKNOWN, describe_build, describe_source
from musicmatch.commands.base import CommandContext
from musicmatch.commands.registry import CommandRegistry

SHA = "7638adca1e42b450f480c9b0eb54a819526c7992"


def archive(url):
    return json.dumps({"url": url, "archive_info": {}})


@pytest.mark.parametrize(
    "url, shown",
    [
        (f"https://github.com/icarosaggioro/musicmatch/archive/{SHA}.zip", "GitHub icarosaggioro/musicmatch, commit 7638adc"),
        ("https://github.com/icarosaggioro/musicmatch/archive/v0.3.4.zip", "GitHub icarosaggioro/musicmatch, v0.3.4"),
        ("https://github.com/icarosaggioro/musicmatch/archive/feat/10-rcs-v1-curator-and-mixer.zip",
         "GitHub icarosaggioro/musicmatch, feat/10-rcs-v1-curator-and-mixer"),
        ("https://github.com/icarosaggioro/musicmatch/archive/refs/tags/v0.3.4.tar.gz", "GitHub icarosaggioro/musicmatch, v0.3.4"),
        ("https://user:secret@example.com/builds/musicmatch.zip?token=x", "https://example.com/builds/musicmatch.zip"),
        ("https://me@[2001:db8::1]:8443/builds/musicmatch.zip", "https://[2001:db8::1]:8443/builds/musicmatch.zip"),
    ],
)
def test_an_archive_install_shows_its_ref(url, shown):
    assert describe_source(archive(url)) == shown


def test_a_vcs_install_shows_its_commit():
    record = {"url": "https://token@github.com/icarosaggioro/musicmatch.git",
              "vcs_info": {"vcs": "git", "commit_id": SHA, "requested_revision": "main"}}
    assert describe_source(json.dumps(record)) == "git https://github.com/icarosaggioro/musicmatch.git, commit 7638adc"


@pytest.mark.parametrize(
    "url, editable, shown",
    [
        ("file:///home/me/musicmatch", True, "checkout local (editável): /home/me/musicmatch"),
        ("file:///C:/Users/me/Music%20Match", False, "pasta local: C:/Users/me/Music Match"),
    ],
)
def test_a_folder_install_shows_the_folder(url, editable, shown):
    assert describe_source(json.dumps({"url": url, "dir_info": {"editable": editable}})) == shown


@pytest.mark.parametrize("text", ["", "not json", "[]", "{}", '{"url": 3, "archive_info": {}}', '{"url": "x"}'])
def test_a_broken_record_makes_the_source_unknown(text):
    assert describe_source(text) == UNKNOWN


def test_without_a_record_or_an_installed_package():
    assert describe_source(None) == NO_RECORD
    with patch.object(build_info, "distribution", side_effect=PackageNotFoundError):
        assert describe_build().source == NOT_INSTALLED
    with patch.object(build_info, "distribution", side_effect=OSError("unreadable")):
        assert describe_build().source == UNKNOWN


def test_the_build_names_the_version_and_the_python():
    build = describe_build()
    assert build.version == musicmatch.__version__
    assert build.python.startswith(platform.python_version())
    assert build.lines() == [f"MusicMatch {build.version}", f"Origem: {build.source}", f"Python {build.python}"]


def test_the_command_shows_the_build():
    ui = MagicMock()
    ctx = CommandContext(ui=ui, agent=MagicMock(), db=MagicMock(), registry=CommandRegistry())
    assert ctx.registry.dispatch("/version", ctx) is True
    assert [call.args[0] for call in ui.render_info.call_args_list] == describe_build().lines()


def test_the_flag_prints_the_build_without_starting(capsys):
    with patch.object(cli, "Harness") as harness:
        cli.main(["--version"])
    assert capsys.readouterr().out.splitlines() == describe_build().lines()
    harness.assert_not_called()
