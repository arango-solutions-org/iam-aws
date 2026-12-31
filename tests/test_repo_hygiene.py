"""Repo-wide guards for a public repository: no real account IDs, hosts, or local paths.

These scan every git-tracked text file, so they catch a leak wherever it lands
(queries, docs, scripts, generated ontology).
"""

import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FICTITIOUS_ACCOUNT = "100000000002"   # scripts/generate_synthetic_data.py ACCOUNT_ID
SELF = Path(__file__).resolve()


def tracked_text_files():
    out = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, check=True,
                         capture_output=True).stdout.decode()
    for rel in filter(None, out.split("\0")):
        path = REPO / rel
        if path.resolve() == SELF or not path.is_file():
            continue
        try:
            yield rel, path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue   # binary


FILES = list(tracked_text_files())


def offenders(pattern, allowed=lambda m: False):
    regex = re.compile(pattern)
    return sorted({f"{rel}: {m.group(0)}" for rel, text in FILES
                   for m in regex.finditer(text) if not allowed(m)})


def test_tracked_files_ShouldExist():
    assert len(FILES) > 20


def test_aws_arns_ShouldOnlyUseTheFictitiousAccount():
    assert offenders(r"arn:aws:[a-z0-9-]*:[a-z0-9-]*:(\d{12}):",
                     allowed=lambda m: m.group(1) == FICTITIOUS_ACCOUNT) == []


@pytest.mark.parametrize("pattern", [
    r"/Users/[A-Za-z]",                                 # macOS home directories
    r"/home/[a-z][a-z0-9_-]*/",                         # Linux home directories
    r"https?://(?!localhost|127\.0\.0\.1)[A-Za-z0-9.-]+:8529",  # non-local ArangoDB endpoints
])
def test_tracked_files_ShouldNotContainMachineOrDeploymentSpecifics(pattern):
    assert offenders(pattern) == []
