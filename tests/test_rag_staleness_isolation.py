"""The RAG staleness record is isolated from the operator's live file under pytest."""

import os
import subprocess
import sys
from pathlib import Path

from beagle.context import rag_staleness as rs

LIVE = Path.home() / ".beagle" / "rag_staleness.json"


def test_pytest_does_not_use_the_live_staleness_file():
    if os.environ.get("BEAGLE_RAG_STALENESS_FILE"):
        return  # explicit override: the operator chose the file
    assert rs._default_staleness_file() != str(LIVE)
    # A tracker built without an explicit file must not land on the live record.
    assert str(rs.RAGStalenessTracker(staleness_file=None)._file) != str(LIVE)


def test_marking_stale_under_pytest_leaves_the_live_record_untouched():
    if os.environ.get("BEAGLE_RAG_STALENESS_FILE") or not LIVE.is_file():
        return
    before = LIVE.read_bytes()
    rs.reset_staleness_tracker()
    try:
        rs.get_staleness_tracker().mark_stale(reason="unit test probe")
        assert LIVE.read_bytes() == before
    finally:
        rs.reset_staleness_tracker()


def test_explicit_override_is_honoured(tmp_path):
    override = tmp_path / "custom.json"
    code = (
        "from beagle.context import rag_staleness as rs\n"
        "print(rs._default_staleness_file())\n"
    )
    env = dict(os.environ, BEAGLE_RAG_STALENESS_FILE=str(override), PYTEST_CURRENT_TEST="probe")
    out = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == str(override)
