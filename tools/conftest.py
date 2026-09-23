import os
from pathlib import Path
import pytest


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
