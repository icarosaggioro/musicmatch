"""Regression test for scripts/check.py's success summary."""

import importlib.util
import re
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent


def _load_check_module():
    spec = importlib.util.spec_from_file_location("check_script", ROOT_DIR / "scripts" / "check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_success_summary_does_not_state_a_hardcoded_test_count(monkeypatch, capsys) -> None:
    check = _load_check_module()
    monkeypatch.setattr(check, "run_gate", lambda name, command: True)
    monkeypatch.setattr(check, "pip_available", lambda: True)  # gate 2 has a command on any machine

    assert check.main() == 0

    output = capsys.readouterr().out
    assert "ALL QUALITY GATES PASSED" in output
    # pytest prints the real count itself; a number here would go stale.
    assert not re.search(r"\d+\s+tests", output), output


# ----------------------------------------------------------------------
# Gate 2 (dependency health) works with pip-based and uv environments (#67)
# ----------------------------------------------------------------------


def test_dependency_check_uses_pip_when_the_interpreter_has_it(monkeypatch) -> None:
    check = _load_check_module()
    monkeypatch.setattr(check, "pip_available", lambda: True)
    monkeypatch.setattr(check.shutil, "which", lambda name: "/usr/bin/uv")

    assert check.dependency_check_command("/env/bin/python") == ["/env/bin/python", "-m", "pip", "check"]


def test_dependency_check_falls_back_to_uv_for_the_same_interpreter(monkeypatch) -> None:
    check = _load_check_module()
    monkeypatch.setattr(check, "pip_available", lambda: False)
    monkeypatch.setattr(check.shutil, "which", lambda name: "/usr/bin/uv" if name == "uv" else None)

    assert check.dependency_check_command("/env/bin/python") == [
        "/usr/bin/uv", "pip", "check", "--python", "/env/bin/python",
    ]


def test_dependency_check_fails_closed_without_pip_or_uv(monkeypatch, capsys) -> None:
    check = _load_check_module()
    monkeypatch.setattr(check, "pip_available", lambda: False)
    monkeypatch.setattr(check.shutil, "which", lambda name: None)
    ran = []
    monkeypatch.setattr(check, "run_gate", lambda name, command: ran.append(name) or True)

    assert check.dependency_check_command("/env/bin/python") is None
    assert check.main() == 1

    output = capsys.readouterr().out
    assert "pip" in output and "uv" in output and "[FAILED]" in output
    assert len(ran) == 1  # only gate 1 ran: the pipeline stops at gate 2, the tests never start
