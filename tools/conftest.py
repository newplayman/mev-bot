import os
import subprocess
from pathlib import Path
from typing import Optional
import pytest

from tools.solc_resolver import resolve_solc

_solc_available_cache: Optional[bool] = None


def solc_available() -> bool:
    """
    Hermetic, cached check for whether a real solc compiler can be resolved
    AND actually executed (not just found on PATH).

    Used to gate solc-dependent tests so they:
    - SKIP with reason "solc not available" on machines without solc, and
    - still RUN (and must pass) in CI / any environment where solc is installed.
    """
    global _solc_available_cache
    if _solc_available_cache is None:
        try:
            solc_bin = resolve_solc()
            subprocess.run([solc_bin, "--version"], capture_output=True, check=True)
            _solc_available_cache = True
        except Exception:
            _solc_available_cache = False
    return _solc_available_cache


# Shared marker for any test that requires a working solc compiler (directly
# or indirectly, e.g. via contract compilation / bytecode generation helpers).
# Apply as `@requires_solc` on the test function. Only skips when solc is
# genuinely unavailable; never used to skip for any other reason.
requires_solc = pytest.mark.skipif(
    not solc_available(), reason="solc not available"
)


@pytest.fixture(autouse=True)
def divert_radar_scheduler_log(tmp_path, monkeypatch):
    """
    Prevents pytest runs from polluting production logs/radar_scheduler.log.
    Directs all scheduler log writes to tmp_path / 'test_radar_scheduler.log'.
    Enforces Thirteen Audit Section 1 (#44) requirement.
    """
    test_log = tmp_path / "test_radar_scheduler.log"
    monkeypatch.setenv("ATS_RADAR_LOG_FILE", str(test_log))
    try:
        import tools.radar_scheduler as rs
        monkeypatch.setattr(rs, "DEFAULT_LOG_FILE", test_log)
    except Exception:
        pass
    yield
