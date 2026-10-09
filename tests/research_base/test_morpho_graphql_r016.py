from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest


SCRIPT = Path(__file__).resolve().parents[2] / "research" / "base" / "scan_morpho_graphql_r016.py"
SPEC = importlib.util.spec_from_file_location("scan_morpho_graphql_r016", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def response(skip: int = 0) -> dict:
    return {"data": {"marketTransactions": {
        "items": [{"txHash": "0xabc", "logIndex": 2, "market": {"marketId": "0xdef"}, "timestamp": 100}],
        "pageInfo": {"countTotal": 4, "count": 1, "limit": 100, "skip": skip},
    }}}


def test_parse_page_requires_requested_skip_and_exact_count():
    rows, info = MODULE.parse_response(response(), 0)
    assert len(rows) == 1
    assert info["countTotal"] == 4
    with pytest.raises(ValueError, match="pageInfo"):
        MODULE.parse_response(response(skip=1), 0)


def test_event_key_is_stable_across_hex_case():
    a = {"txHash": "0xAbC", "logIndex": 2, "market": {"marketId": "0xDEF"}}
    b = {"txHash": "0xabc", "logIndex": 2, "market": {"marketId": "0xdef"}}
    assert MODULE.event_key(a) == MODULE.event_key(b)
