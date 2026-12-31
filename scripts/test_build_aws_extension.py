"""Tests for the mapping check / extension build CLI (no database; needs the AWS ontology)."""

import subprocess
import sys
from types import SimpleNamespace

import pytest

import _aws_mapping as am
from build_aws_extension import AWS_TTL, summary

SCRIPT = am.REPO / "scripts" / "build_aws_extension.py"
pytestmark = pytest.mark.skipif(not AWS_TTL.is_file(), reason=f"no AWS Resource Ontology at {AWS_TTL}")


def run(*args, env=None):
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                          timeout=120, env=env)


def test_build_WhenGivenOut_ShouldWriteTheExtensionAndReportTheMapping(tmp_path):
    out = tmp_path / "ext.ttl"
    proc = run("--out", str(out))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "mapping checks passed" in proc.stdout
    assert "relationship pairs: 171" in proc.stdout
    assert "owl:imports <https://w3id.org/arango-solutions/aws-ontology>" in out.read_text()


def test_check_WhenFileIsCurrent_ShouldPassAndWriteNothing():
    before = am.EXTENSION_FILE.read_bytes()
    proc = run("--check")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "is up to date" in proc.stdout
    assert am.EXTENSION_FILE.read_bytes() == before


def test_check_WhenFileIsStaleOrMissing_ShouldFail(tmp_path):
    stale = tmp_path / "stale.ttl"
    stale.write_text("@prefix owl: <http://www.w3.org/2002/07/owl#> .\n<http://x/o> a owl:Ontology .\n")
    assert run("--check", "--out", str(stale)).returncode == 1
    missing = run("--check", "--out", str(tmp_path / "absent.ttl"))
    assert missing.returncode == 1 and "does not exist" in missing.stdout


def test_build_WhenAwsOntologyIsAbsent_ShouldExitWithAReadableMessage(tmp_path):
    import os
    proc = run("--out", str(tmp_path / "x.ttl"),
               env={**os.environ, "AWS_ONTOLOGY_TTL": str(tmp_path / "nowhere.ttl")})
    assert proc.returncode != 0
    assert "cannot be checked without the AWS" in proc.stderr
    assert not (tmp_path / "x.ttl").exists()


def test_summary_ShouldReportHowTightTheMappedGraphIs():
    lines = "\n".join(summary(am.load()))
    assert "171 subject->object pairs" in lines
    assert "collections: 50" in lines


def test_summary_ShouldReportTheClassHierarchy():
    assert "class hierarchy: 64 parent links, 15 classes above the 50 mapped ones, up to 5 levels" in \
        "\n".join(summary(am.load()))


def test_check_WhenTheHierarchyTableIsCurrent_ShouldLeaveItAlone():
    before = am.HIERARCHY_FILE.read_bytes()
    assert run("--check").returncode == 0
    assert am.HIERARCHY_FILE.read_bytes() == before


@pytest.fixture
def stale_build(monkeypatch, tmp_path):
    """The build with a table that lacks a link, and its default outputs under tmp_path."""
    import build_aws_extension as bae
    mapping = am.load()
    full = list(mapping.hierarchy)
    mapping.hierarchy = [r for r in full if r["class"] != "aws:S3Bucket"]
    extension, hierarchy = tmp_path / "default.ttl", tmp_path / "default.csv"
    hierarchy.write_text("untouched")
    monkeypatch.setattr(bae, "load", lambda: mapping)
    monkeypatch.setattr(bae, "EXTENSION_FILE", extension)
    monkeypatch.setattr(bae, "HIERARCHY_FILE", hierarchy)
    # write_hierarchy's own default is the tracked file; no test may reach it
    monkeypatch.setattr(bae, "write_hierarchy", lambda rows, path=hierarchy: am.write_hierarchy(rows, path))

    def main(*args):
        monkeypatch.setattr(sys, "argv", ["build_aws_extension.py", *map(str, args)])
        return bae.main()
    return SimpleNamespace(module=bae, main=main, full=full, extension=extension, hierarchy=hierarchy)


def test_main_WhenTheHierarchyTableIsStale_ShouldRewriteItOnADefaultRun(stale_build, capsys):
    """A new mapped class must not need a hand edit of the generated table."""
    assert stale_build.main() == 0
    assert am._read(stale_build.hierarchy) == stale_build.full
    assert stale_build.extension.is_file()
    assert "64 parent links" in capsys.readouterr().out


def test_main_WhenGivenOut_ShouldLeaveAStaleHierarchyTableAloneAndSaySo(stale_build, tmp_path, capsys):
    """Regression: --out redirected only the .ttl, so a test run rewrote the tracked table."""
    assert stale_build.main("--out", tmp_path / "ext.ttl") == 0
    assert stale_build.hierarchy.read_text() == "untouched"
    assert not stale_build.extension.exists()
    assert "left as it is because --out was given" in capsys.readouterr().out


def test_main_WhenGivenHierarchyOut_ShouldWriteTheTableThere(stale_build, tmp_path):
    target = tmp_path / "new" / "hierarchy.csv"
    assert stale_build.main("--out", tmp_path / "ext.ttl", "--hierarchy-out", target) == 0
    assert am._read(target) == stale_build.full
    assert stale_build.hierarchy.read_text() == "untouched"


def test_main_WhenAMappingCheckFails_ShouldWriteNeitherFile(stale_build, monkeypatch, capsys):
    """Regression: the table was written before the checks ran, so a failing run changed it."""
    monkeypatch.setattr(stale_build.module, "ontology_problems", lambda mapping, aws: ["a bad row"])
    assert stale_build.main() == 1
    assert "a bad row" in capsys.readouterr().out
    assert stale_build.hierarchy.read_text() == "untouched"
    assert not stale_build.extension.exists()


def test_main_WhenCheckIsCombinedWithHierarchyOut_ShouldRefuse(stale_build, tmp_path, capsys):
    with pytest.raises(SystemExit) as stop:
        stale_build.main("--check", "--hierarchy-out", tmp_path / "x.csv")
    assert stop.value.code == 2 and "--check writes nothing" in capsys.readouterr().err


def test_main_WhenCheckingAStaleHierarchyTable_ShouldFailAndWriteNothing(monkeypatch, capsys):
    import build_aws_extension as bae
    stale = am.load()
    stale.hierarchy = [r for r in stale.hierarchy if r["class"] != "aws:S3Bucket"]
    monkeypatch.setattr(bae, "load", lambda: stale)
    monkeypatch.setattr(bae, "write_hierarchy", lambda rows: pytest.fail("--check must not write"))
    monkeypatch.setattr(sys, "argv", ["build_aws_extension.py", "--check"])
    assert bae.main() == 1
    assert "hierarchy.csv: missing aws:S3Bucket -> aws:StorageResource" in capsys.readouterr().out
