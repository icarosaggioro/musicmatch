"""Guards that environment variables are never read with an inline fallback.

``os.getenv(name, default)`` invites a real value to be pasted into the code one day, and
content checks flag the pattern (``env_fallback``) whatever the variable holds. Settings are read
with ``config.env_setting(name)``, whose fallback values live in ``config.SETTING_DEFAULTS``;
secrets have no fallback at all: ``os.getenv(name)`` is ``None`` when unset.
"""

import re
from pathlib import Path

from musicmatch import config

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
# An environment read with a second (fallback) argument, or followed by `or <fallback>`.
ENV_READ_WITH_FALLBACK = re.compile(
    r"(?:\bgetenv|\benviron\.get)\(\s*[^,()]+,"
    r"|(?:\bgetenv|\benviron\.get|\benv\.get)\([^()]*\)\s*or\b"
)


def test_no_environment_read_in_src_has_an_inline_fallback() -> None:
    offenders = []
    for path in sorted(SRC_DIR.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for match in ENV_READ_WITH_FALLBACK.finditer(text):
            number = text.count("\n", 0, match.start()) + 1
            offenders.append(f"{path.relative_to(SRC_DIR).as_posix()}:{number}: {match.group(0)}")
    assert offenders == [], "environment read with an inline fallback:\n" + "\n".join(offenders)


def test_the_guard_recognises_the_pattern() -> None:
    assert ENV_READ_WITH_FALLBACK.search('os.getenv("GEMINI_MODEL", "gemini-3.6-flash")')
    assert ENV_READ_WITH_FALLBACK.search("os.environ.get(\n    'LOG_LEVEL',\n    'INFO')")
    assert ENV_READ_WITH_FALLBACK.search('(env.get("MUSICMATCH_HOME") or "").strip()')
    assert not ENV_READ_WITH_FALLBACK.search('os.getenv("GEMINI_API_KEY")')
    assert not ENV_READ_WITH_FALLBACK.search('env_setting("LOG_LEVEL")')


def test_env_setting_uses_the_default_only_when_the_variable_is_unset(monkeypatch) -> None:
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    assert config.env_setting("LOG_LEVEL") == config.SETTING_DEFAULTS["LOG_LEVEL"] == "INFO"
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    assert config.env_setting("LOG_LEVEL") == "DEBUG"
    # Set but empty still wins, as with os.getenv(name, default).
    monkeypatch.setenv("LOG_LEVEL", "")
    assert config.env_setting("LOG_LEVEL") == ""


def test_secrets_have_no_default() -> None:
    assert not any(re.search(r"KEY|TOKEN|SECRET|PASSWORD", name) for name in config.SETTING_DEFAULTS)
