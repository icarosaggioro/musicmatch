"""First-run Gemini key prompt and the CLI flags around it (issue #32)."""

from unittest.mock import MagicMock, patch

import pytest

from musicmatch import cli
from musicmatch.config import settings
from musicmatch.harness import first_run
from musicmatch.services import audio_decoder

FAKE_KEY = "AIzaFAKE-test_key_0123456789abcdef"


@pytest.fixture(autouse=True)
def keep_settings(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


def run(env_file, answer, lines=None):
    lines = [] if lines is None else lines
    saved = first_run.run_setup(env_file=env_file, read_secret=lambda prompt: answer, write=lines.append)
    return saved, lines


def test_first_run_means_no_key_and_no_env_file(tmp_path):
    env_file = tmp_path / ".env"
    assert first_run.needs_first_run(env_file, api_key="")
    assert not first_run.needs_first_run(env_file, api_key=FAKE_KEY)
    env_file.write_text("# GEMINI_API_KEY=\n")
    assert not first_run.needs_first_run(env_file, api_key="")  # skipped before: no prompt again


def test_the_key_is_saved_to_the_env_file_and_never_shown(tmp_path):
    env_file = tmp_path / "MusicMatch" / ".env"
    saved, lines = run(env_file, f"  {FAKE_KEY}  ")
    assert saved
    assert f"GEMINI_API_KEY={FAKE_KEY}" in env_file.read_text(encoding="utf-8").splitlines()
    assert settings.GEMINI_API_KEY == FAKE_KEY
    assert not any(FAKE_KEY in line for line in lines)


def test_skipping_writes_a_commented_line_so_the_prompt_is_not_repeated(tmp_path):
    env_file = tmp_path / ".env"
    saved, lines = run(env_file, "")
    assert not saved
    assert "# GEMINI_API_KEY=" in env_file.read_text(encoding="utf-8").splitlines()
    assert any("musicmatch --setup" in line for line in lines)


def test_setup_replaces_the_key_and_keeps_other_settings(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_MODEL=gemini-x\nGEMINI_API_KEY=old_key_0123456789abcdef\nLOG_LEVEL=DEBUG\n")
    run(env_file, FAKE_KEY)
    assert env_file.read_text(encoding="utf-8").splitlines() == [
        "GEMINI_MODEL=gemini-x", f"GEMINI_API_KEY={FAKE_KEY}", "LOG_LEVEL=DEBUG"]


def test_skipping_setup_never_removes_an_existing_key(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_API_KEY=old_key_0123456789abcdef\n")
    run(env_file, "")
    assert env_file.read_text(encoding="utf-8") == "GEMINI_API_KEY=old_key_0123456789abcdef\n"


def test_something_that_is_not_a_key_is_rejected(tmp_path):
    env_file = tmp_path / ".env"
    saved, lines = run(env_file, "minha chave com espaços")
    assert not saved
    assert "GEMINI_API_KEY=minha" not in env_file.read_text(encoding="utf-8")


def test_ctrl_c_at_the_prompt_counts_as_skipping(tmp_path):
    def interrupted(prompt):
        raise KeyboardInterrupt

    assert not first_run.run_setup(env_file=tmp_path / ".env", read_secret=interrupted, write=lambda _: None)


def test_main_prompts_on_a_real_first_run_in_a_terminal():
    harness = MagicMock(exit_code=0)
    with patch.object(cli.first_run, "needs_first_run", return_value=True), \
            patch.object(cli.first_run, "run_setup") as setup, \
            patch.object(cli.sys.stdin, "isatty", return_value=True), \
            patch.object(cli, "configure_logging"), patch.object(cli, "Harness", return_value=harness), \
            patch.object(cli, "configure_issue_reporter"), patch.object(cli, "shutdown_issue_reporter"):
        cli.main([])
    setup.assert_called_once()
    harness.start.assert_called_once()


def test_main_never_prompts_without_a_terminal():
    with patch.object(cli.first_run, "needs_first_run", return_value=True), \
            patch.object(cli.first_run, "run_setup") as setup, \
            patch.object(cli.sys.stdin, "isatty", return_value=False), \
            patch.object(cli, "configure_logging"), patch.object(cli, "Harness", return_value=MagicMock(exit_code=0)), \
            patch.object(cli, "configure_issue_reporter"), patch.object(cli, "shutdown_issue_reporter"):
        cli.main([])
    setup.assert_not_called()


def test_setup_flag_runs_the_prompt_and_exits():
    with patch.object(cli.first_run, "run_setup") as setup, patch.object(cli, "Harness") as harness:
        cli.main(["--setup"])
    setup.assert_called_once()
    harness.assert_not_called()


def test_paths_flag_prints_the_folders(capsys):
    with patch.object(cli, "Harness") as harness:
        cli.main(["--paths"])
    out = capsys.readouterr().out
    assert str(cli.APP_PATHS.env_file) in out and settings.DATABASE_PATH in out
    harness.assert_not_called()


def test_the_installer_ffmpeg_is_found_without_configuration(monkeypatch, tmp_path):
    monkeypatch.setattr(audio_decoder.settings, "FFMPEG_PATH", "")
    monkeypatch.setattr(audio_decoder.shutil, "which", lambda name: None)
    monkeypatch.setattr(audio_decoder, "BUNDLED_FFMPEG_DIR", tmp_path / "ffmpeg")
    assert audio_decoder.find_ffmpeg() is None
    binary = tmp_path / "ffmpeg" / "bin" / ("ffmpeg.exe" if audio_decoder.os.name == "nt" else "ffmpeg")
    binary.parent.mkdir(parents=True)
    binary.write_text("")
    assert audio_decoder.find_ffmpeg() == str(binary)
