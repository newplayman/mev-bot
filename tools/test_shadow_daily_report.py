#!/usr/bin/env python3
"""
tools/test_shadow_daily_report.py -- unit tests for tools/shadow/daily_report.py's
pure helpers (is_valid_sample per dispatch §4, compute_ru_degradation_windows).
The full pipeline-to-report path is covered by tools/test_shadow_c5_e2e.py.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.shadow.daily_report import compute_ru_degradation_windows, is_valid_sample


def _order(lag=0, tax="KNOWN"):
    return {"lag_blocks_at_quote": lag, "tax_status": tax}


def _closing(verdict="WIN", reason_code=None):
    return {"verdict": verdict, "reason_code": reason_code}


def test_valid_sample_win_lose_tie_are_valid():
    for v in ("WIN", "LOSE", "TIE"):
        assert is_valid_sample(_order(), _closing(verdict=v)) is True


def test_valid_sample_still_open_no_close_within_horizon_is_valid():
    assert is_valid_sample(_order(), _closing(verdict="STILL_OPEN", reason_code="NO_CLOSE_WITHIN_HORIZON")) is True


def test_valid_sample_still_open_data_gap_is_not_valid():
    assert is_valid_sample(_order(), _closing(verdict="STILL_OPEN", reason_code="DATA_GAP")) is False


def test_valid_sample_still_open_pending_anchor_is_not_valid():
    assert is_valid_sample(_order(), _closing(verdict="STILL_OPEN", reason_code="PENDING_ANCHOR_AT_SHUTDOWN")) is False


def test_valid_sample_still_open_pair_not_watched_is_not_valid():
    assert is_valid_sample(_order(), _closing(verdict="STILL_OPEN", reason_code="PAIR_NOT_WATCHED")) is False


def test_valid_sample_lag_too_high_is_not_valid():
    assert is_valid_sample(_order(lag=3), _closing()) is False


def test_valid_sample_lag_none_is_not_valid():
    assert is_valid_sample(_order(lag=None), _closing()) is False


def test_valid_sample_lag_0_1_2_are_all_ok():
    for lag in (0, 1, 2):
        assert is_valid_sample(_order(lag=lag), _closing()) is True


def test_valid_sample_tax_unknown_is_not_valid():
    assert is_valid_sample(_order(tax="UNKNOWN"), _closing()) is False


def test_valid_sample_no_closing_record_at_all_is_not_valid():
    assert is_valid_sample(_order(), None) is False


def test_compute_ru_degradation_windows_splits_by_level():
    events = [
        {"event": "ru_degradation_change", "ts_utc": 1010.0, "level": 1, "tokens": 0.0, "direction": "degrade", "step": "X"},
        {"event": "ru_degradation_change", "ts_utc": 1020.0, "level": 0, "tokens": 100.0, "direction": "recover", "step": "X"},
    ]
    windows = compute_ru_degradation_windows(events, session_start=1000.0, session_end=1030.0)
    # level 0: [1000,1010) + [1020,1030) = 10 + 10 = 20s; level 1: [1010,1020) = 10s
    assert windows["seconds_by_level"]["0"] == 20.0
    assert windows["seconds_by_level"]["1"] == 10.0
    assert windows["session_seconds"] == 30.0
    assert windows["degradation_events"] == 2


def test_compute_ru_degradation_windows_no_events_is_all_level_zero():
    windows = compute_ru_degradation_windows([], session_start=1000.0, session_end=1060.0)
    assert windows["seconds_by_level"]["0"] == 60.0


def test_compute_ru_degradation_windows_insufficient_bounds_returns_empty():
    windows = compute_ru_degradation_windows([], session_start=None, session_end=None)
    assert windows["seconds_by_level"] == {}
