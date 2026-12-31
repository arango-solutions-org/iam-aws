"""Every script must answer --help without touching a database.

Regression: before argparse, `teardown_synthetic_data.py --help` ignored the flag
and dropped the graph.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = sorted(p for p in (Path(__file__).resolve().parent.parent / "scripts").glob("*.py")
                 if not p.name.startswith(("_", "test_")))


def test_scripts_ShouldBeDiscovered():
    assert len(SCRIPTS) == 22


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_help_ShouldExitZeroWithoutConnecting(script):
    env = {**os.environ, "ARANGO_ENDPOINT": "http://203.0.113.1:9", "ARANGO_PASSWORD": "x"}
    proc = subprocess.run([sys.executable, str(script), "--help"], env=env,
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.startswith("usage:")
    assert "[iam]" not in proc.stderr   # _common.connect() announces every connection
