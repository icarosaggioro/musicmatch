"""Which copy of MusicMatch is running (issue #73).

The version in pyproject.toml changes only at a release, so a copy installed from a branch or a
commit reports the same number as the last release. The installer records where each copy came
from (PEP 610: direct_url.json in the package metadata), and that record tells them apart:

    archive   https://github.com/<owner>/<repo>/archive/<ref>.zip   (install.ps1 -Ref <ref>)
    vcs       git+https://...@<commit>
    folder    a local checkout, editable or not

Nothing here may fail: a missing or broken record only makes the source unknown.
"""

import json
import platform
import re
from dataclasses import dataclass
from importlib.metadata import PackageNotFoundError, distribution
from typing import List, Optional
from urllib.parse import unquote, urlsplit

import musicmatch

DISTRIBUTION = "musicmatch"
_GITHUB_ARCHIVE = re.compile(
    r"^/(?P<repo>[^/]+/[^/]+)/archive/(?:refs/(?:heads|tags)/)?(?P<ref>.+?)\.(?:zip|tar\.gz)$"
)
_COMMIT = re.compile(r"^[0-9a-fA-F]{40}$")
_WINDOWS_DRIVE = re.compile(r"^/[A-Za-z]:")

NOT_INSTALLED = "código-fonte sem instalação"
NO_RECORD = "pacote instalado, sem registro de origem"
UNKNOWN = "desconhecida"


@dataclass(frozen=True)
class BuildInfo:
    version: str
    source: str
    python: str

    def lines(self) -> List[str]:
        return [f"MusicMatch {self.version}", f"Origem: {self.source}", f"Python {self.python}"]


def _short(ref: str) -> str:
    return f"commit {ref[:7]}" if _COMMIT.match(ref) else ref


def _without_credentials(url: str) -> str:
    parts = urlsplit(url)
    host = parts.netloc.rpartition("@")[2]  # keeps the port and the brackets of an IPv6 address
    return f"{parts.scheme}://{host}{parts.path}"


def _folder(url: str) -> str:
    path = unquote(urlsplit(url).path)
    return path[1:] if _WINDOWS_DRIVE.match(path) else path  # file:///C:/x -> C:/x


def describe_source(direct_url: Optional[str]) -> str:
    """Where a copy came from, given the text of its direct_url.json (None: there is none)."""
    if direct_url is None:
        return NO_RECORD
    try:
        record = json.loads(direct_url)
        url = record["url"]
        if not isinstance(url, str):
            return UNKNOWN
        if isinstance(record.get("dir_info"), dict):
            kind = "checkout local (editável)" if record["dir_info"].get("editable") else "pasta local"
            return f"{kind}: {_folder(url)}"
        vcs = record.get("vcs_info")
        if isinstance(vcs, dict):
            commit = vcs.get("commit_id")
            where = f"{vcs.get('vcs', 'vcs')} {_without_credentials(url)}"
            return f"{where}, commit {commit[:7]}" if isinstance(commit, str) and commit else where
        if "archive_info" in record:
            parts = urlsplit(url)
            found = _GITHUB_ARCHIVE.match(parts.path) if parts.hostname == "github.com" else None
            if found:
                return f"GitHub {found['repo']}, {_short(unquote(found['ref']))}"
            return _without_credentials(url)
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return UNKNOWN


def _read_source() -> str:
    try:
        return describe_source(distribution(DISTRIBUTION).read_text("direct_url.json"))
    except PackageNotFoundError:
        return NOT_INSTALLED
    except Exception:  # a broken metadata folder must not break the command
        return UNKNOWN


def describe_build() -> BuildInfo:
    system = " ".join(part for part in (platform.system(), platform.release(), platform.machine()) if part)
    return BuildInfo(
        version=musicmatch.__version__,
        source=_read_source(),
        python=f"{platform.python_version()} · {system}" if system else platform.python_version(),
    )


__all__ = ["BuildInfo", "describe_build", "describe_source"]
