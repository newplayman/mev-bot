#!/usr/bin/env python3
"""
tools/test_shadow_s3fix.py -- R20-S3FIX regression tests (zero network):

  (a)/(b) tools/shadow/ws_feed.py: eth_subscribe acks are matched by JSON-RPC
          request id; pushes that arrive while a later ack is still pending
          are buffered and replayed (never mistaken for an ack, never lost);
          ack errors / unknown sub ids are counted and visible.
  (c)     pipeline._current_feed_head takes max(feed_head, log_clock) so the
          recorded lag is never negative.
  (d)     daily_report.is_valid_sample excludes negative-lag orders
          (NEGATIVE_LAG); sensitivity has a separate "negative" lag bucket.
  (e)     PipelineStats.quote_fail_messages counts the first 80 chars of the
          ETH_CALL_FAILED error message, capped at 50 distinct keys.
  (f)     gate 2 (gate_check) judges on §4 valid samples only; the
          all-level0 (tax UNKNOWN included) figures are reference output.
"""
from __future__ import annotations

import asyncio
import json
import sys
import types
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest

import tools.shadow.ws_feed as ws_feed_mod
from tools.shadow.daily_report import is_valid_sample, sample_invalid_reason
from tools.shadow.gate_check import build_gate_report, compute_gate2_inputs, render_markdown
from tools.shadow.pipeline import (
    QUOTE_FAIL_MESSAGE_MAX_KEYS, PipelineConfig, SignalPipeline, classify_quote_fail_reason,
    count_quote_fail_message, extract_quote_fail_message,
)
from tools.shadow.sensitivity import compute_sensitivity, lag_bucket, load_block_time_table
from tools.shadow.shadow_order import AtomicRotatingJsonlWriter


# ---------------------------------------------------------------------------
# (a)/(b) ws_feed subscribe-ack race
# ---------------------------------------------------------------------------

class _StopFeed(Exception):
    pass


class FakeWs:
    def __init__(self, scripted_recvs: List[str]):
        self.sent: List[str] = []
        self._recvs = list(scripted_recvs)

    async def send(self, msg: str) -> None:
        self.sent.append(msg)

    async def recv(self) -> str:
        if not self._recvs:
            raise _StopFeed("scripted frames exhausted")
        return self._recvs.pop(0)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _install_fake_websockets(monkeypatch, fake_ws: FakeWs):
    monkeypatch.setitem(sys.modules, "websockets", types.SimpleNamespace(connect=lambda url, **kw: fake_ws))


def _ack(req_id: int, sub_id: str) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": req_id, "result": sub_id})


def _ack_err(req_id: int, code: int, message: str) -> str:
    return json.dumps({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def _push(sub_id: str, block_hex: str, tag: str = "0x0") -> str:
    return json.dumps({
        "jsonrpc": "2.0", "method": "eth_subscription",
        "params": {"subscription": sub_id, "result": {
            "address": "0xpool", "topics": ["0xtopic"], "data": "0x", "blockNumber": block_hex,
            "transactionHash": "0xtx", "logIndex": tag,
        }},
    })


def _head_push(sub_id: str, block_hex: str) -> str:
    return json.dumps({
        "jsonrpc": "2.0", "method": "eth_subscription",
        "params": {"subscription": sub_id, "result": {"number": block_hex}},
    })


class _NullClient:
    def call_raw(self, method, params):
        return {"ok": False, "error": "no network in this test"}


class _Meter:
    def __init__(self):
        self.calls: List[str] = []

    def record(self, name, *a, **kw):
        self.calls.append(name)


def _runner(logs: List[Any], heads: List[Any] = None, ru_meter=None, n_extra: int = 1):
    extra = [{"address": ["0xv4"], "topics": [["0xtopic"], [f"0xpool{i}"]]} for i in range(n_extra)]
    return ws_feed_mod.WsFeedRunner(
        ws_url="wss://fake", http_client=_NullClient(), watch_addresses=["0xaaa"],
        v4_pool_manager_address=None, topics=["0xtopic"],
        on_log=lambda log, ns: logs.append(log),
        on_new_head=(lambda b, ns: heads.append(b)) if heads is not None else None,
        ru_meter=ru_meter, extra_filters=extra,
    )


@pytest.mark.parametrize("n_interleaved", [1, 2, 3])
def test_ack_race_pushes_before_second_ack_are_replayed_and_v4_sub_id_recognised(monkeypatch, n_interleaved):
    """The S2b bug: after the base subscription's ack, its pushes (20+/s) arrive BEFORE the V4
    filter's ack. The old code took the first of them as the ack (result=None), lost the real
    ack, and then silently dropped every V4 frame as an unknown sub_id."""
    frames = [_ack(1, "0xBASE")]
    frames += [_push("0xBASE", hex(100 + i), tag=hex(i)) for i in range(n_interleaved)]  # race window
    frames += [_ack(2, "0xV4")]
    frames += [_push("0xV4", "0x200"), _push("0xBASE", "0x201")]  # live frames afterwards
    fake_ws = FakeWs(frames)
    _install_fake_websockets(monkeypatch, fake_ws)
    logs: List[Dict[str, Any]] = []
    meter = _Meter()
    runner = _runner(logs, ru_meter=meter)
    asyncio.run(runner.run_forever(max_runtime_seconds=0.05))

    d = runner.diagnostics()
    assert d["logs_sub_ids_expected"] == 2 and d["logs_sub_ids_acked"] == 2
    # every push reached on_log: the buffered ones (replayed) + both live ones (incl. the V4 frame)
    assert len(logs) == n_interleaved + 2
    assert d["ack_wait_pushes_buffered"] == n_interleaved
    assert d["ack_wait_pushes_replayed"] == n_interleaved
    assert d["unknown_sub_id_frames_dropped"] == 0
    assert d["ws_pushes_by_sub"] == {"logs[0]": n_interleaved + 1, "logs[1]": 1}
    assert meter.calls.count("ws_log_push") == n_interleaved + 2  # replay keeps RU metering
    assert runner.logs_message_count == n_interleaved + 2
    assert d["subscribe_ack_errors"] == {}
    # replay preserves arrival order, V4 frame delivered
    assert [l["blockNumber"] for l in logs][:n_interleaved] == [hex(100 + i) for i in range(n_interleaved)]
    assert any(l["blockNumber"] == "0x200" for l in logs)


def test_ack_race_with_new_heads_subscription_ack_also_matched_by_id(monkeypatch):
    frames = [
        _ack(1, "0xBASE"),
        _push("0xBASE", "0x64"),           # interleaved before the V4 ack
        _ack(2, "0xV4"),
        _push("0xBASE", "0x65"),           # interleaved before the newHeads ack
        _head_push("0xHEAD", "0x66"),      # (cannot really precede its own ack; harmless if it does)
        _ack(3, "0xHEAD"),
        _head_push("0xHEAD", "0x67"),
        _push("0xV4", "0x68"),
    ]
    fake_ws = FakeWs(frames)
    _install_fake_websockets(monkeypatch, fake_ws)
    logs: List[Dict[str, Any]] = []
    heads: List[int] = []
    runner = _runner(logs, heads=heads)
    asyncio.run(runner.run_forever(max_runtime_seconds=0.05))

    d = runner.diagnostics()
    assert d["logs_sub_ids_acked"] == 2
    assert d["ack_wait_pushes_buffered"] == 3
    assert d["ack_wait_pushes_replayed"] == 3
    # replayed head frame 0x66 is UNKNOWN at replay time? No -- replay happens after ALL acks,
    # so the newHeads id is known by then and it is routed as a head, not dropped.
    assert d["unknown_sub_id_frames_dropped"] == 0
    assert d["ws_pushes_by_sub"].get("newHeads") == 2
    assert d["ws_pushes_by_sub"].get("logs[0]") == 2
    assert d["ws_pushes_by_sub"].get("logs[1]") == 1
    assert 0x66 in heads and 0x67 in heads
    assert {l["blockNumber"] for l in logs} == {"0x64", "0x65", "0x68"}


def test_ack_error_is_counted_logged_and_unknown_sub_frames_are_counted(monkeypatch, caplog):
    frames = [
        _ack(1, "0xBASE"),
        _push("0xBASE", "0x64"),
        _ack_err(2, -32602, "too many topics in filter"),
        _push("0xBASE", "0x65"),
        _push("0xGHOST", "0x66"),  # a sub id no ack ever announced -> counted, not silently lost
    ]
    fake_ws = FakeWs(frames)
    _install_fake_websockets(monkeypatch, fake_ws)
    logs: List[Dict[str, Any]] = []
    runner = _runner(logs)
    with caplog.at_level("WARNING", logger="tools.shadow.ws_feed"):
        asyncio.run(runner.run_forever(max_runtime_seconds=0.05))

    d = runner.diagnostics()
    assert d["subscribe_ack_errors"] == {"logs[1]": 1}
    assert any("too many topics" in s for s in d["subscribe_ack_error_samples"])
    assert d["logs_sub_ids_expected"] == 2 and d["logs_sub_ids_acked"] == 1
    assert d["unknown_sub_id_frames_dropped"] == 1
    assert d["ws_pushes_by_sub"]["unknown:0xGHOST"] == 1
    assert len(logs) == 2  # the base subscription still delivers (incl. the replayed one)
    msgs = [r.getMessage() for r in caplog.records]
    assert any("had no subscription id" in m and "too many topics" in m for m in msgs)
    assert any("acked=1 != expected=2" in m for m in msgs)


def test_new_heads_ack_error_is_counted(monkeypatch):
    frames = [_ack(1, "0xBASE"), _ack(2, "0xV4"), _ack_err(3, -32601, "newHeads not supported")]
    fake_ws = FakeWs(frames)
    _install_fake_websockets(monkeypatch, fake_ws)
    runner = _runner([], heads=[])
    asyncio.run(runner.run_forever(max_runtime_seconds=0.05))
    assert runner.diagnostics()["subscribe_ack_errors"] == {"newHeads": 1}


def test_ws_push_label_cap_folds_overflow_into_other():
    runner = _runner([])
    for i in range(runner.MAX_WS_PUSH_LABELS + 20):
        runner._count_push(f"unknown:{i}")
    assert len(runner.ws_pushes_by_sub) == runner.MAX_WS_PUSH_LABELS + 1  # + "__other__"
    assert runner.ws_pushes_by_sub["__other__"] == 20


# ---------------------------------------------------------------------------
# pipeline fixtures
# ---------------------------------------------------------------------------

def _bare_pipeline(tmp_path: Path) -> SignalPipeline:
    config = PipelineConfig(
        eth_price_usd=2000.0, base_fee_wei=1, run_mode="live", run_id="s3fix_test",
        fetch_closing_tx_sender=False, market_refs_refresh_interval_seconds=0.0,
    )
    writer = AtomicRotatingJsonlWriter(tmp_path / "shadow_orders.jsonl")
    return SignalPipeline(
        watchlist={}, client=None, writer=writer, config=config,
        closing_out_path=tmp_path / "shadow_orders.live_reconcile.jsonl",
    )


# ---------------------------------------------------------------------------
# (c) lag never negative
# ---------------------------------------------------------------------------

def test_current_feed_head_is_max_of_feed_head_and_log_clock(tmp_path: Path):
    p = _bare_pipeline(tmp_path)
    assert p._current_feed_head() is None
    p.log_clock = 100
    assert p._current_feed_head() == 100          # only log_clock known
    p.feed_head = 60                               # feed read loop blocked: feed_head behind the log
    assert p._current_feed_head() == 100
    assert p._compute_lag(100) == 0                # was -40 before the fix
    assert p._compute_lag(98) == 2
    p.feed_head = 105                              # normal case: feed ahead of logs
    assert p._current_feed_head() == 105
    assert p._compute_lag(100) == 5
    p.log_clock = None
    assert p._current_feed_head() == 105           # only feed_head known
    p.close()


# ---------------------------------------------------------------------------
# (d) is_valid_sample / sensitivity: negative lag
# ---------------------------------------------------------------------------

def _valid_order(**over) -> Dict[str, Any]:
    o = {"lag_blocks_at_quote": 0, "lag_blocks_at_signal": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED"}
    o.update(over)
    return o


_WIN = {"verdict": "WIN"}


def test_is_valid_sample_excludes_negative_lag_with_named_reason():
    assert is_valid_sample(_valid_order(), _WIN) is True
    assert sample_invalid_reason(_valid_order(), _WIN) is None
    # negative at quote
    assert is_valid_sample(_valid_order(lag_blocks_at_quote=-1), _WIN) is False
    assert sample_invalid_reason(_valid_order(lag_blocks_at_quote=-73), _WIN) == "NEGATIVE_LAG"
    # negative only at signal (quote lag looks fine)
    assert is_valid_sample(_valid_order(lag_blocks_at_signal=-3), _WIN) is False
    assert sample_invalid_reason(_valid_order(lag_blocks_at_signal=-3), _WIN) == "NEGATIVE_LAG"
    # a missing lag_blocks_at_signal (older records) is not penalised; other reasons keep their labels
    o = _valid_order()
    del o["lag_blocks_at_signal"]
    assert is_valid_sample(o, _WIN) is True
    assert sample_invalid_reason(_valid_order(lag_blocks_at_quote=3), _WIN) == "LAG_MISSING_OR_HIGH"
    assert sample_invalid_reason(_valid_order(tax_status="UNKNOWN"), _WIN) == "TAX_NOT_KNOWN"


def test_lag_bucket_negative_has_its_own_bucket():
    assert lag_bucket(-1) == "negative"
    assert lag_bucket(-73) == "negative"
    assert lag_bucket(0) == "0" and lag_bucket(2) == "1-2" and lag_bucket(3) == ">2" and lag_bucket(None) == "UNKNOWN"


def _sens_order(target_block, **over) -> Dict[str, Any]:
    o = {
        "target_block": target_block, "pool_cheap": f"0xc{target_block}", "pool_expensive": f"0xe{target_block}",
        "venue_cheap": "v2", "venue_expensive": "v2",
        "detected_at_utc": 100.0, "quote_completed_at_utc": 100.0,
        "lag_blocks_at_quote": 0, "lag_blocks_at_signal": 0, "tax_status": "KNOWN", "fee_status": "VERIFIED",
        "ru_degrade_level_at_detection": 0, "warmup": False, "est_net_profit_usd": 10.0, "gas_cost_usd": 1.0,
        "gas_source": "test",
    }
    o.update(over)
    return o


def _sens_closing(target_block) -> Dict[str, Any]:
    return {
        "target_block": target_block, "pool_cheap": f"0xc{target_block}", "pool_expensive": f"0xe{target_block}",
        "detected_at_utc": 100.0, "verdict": "WIN", "closing_block_number": target_block + 1,
    }


def _sens_run_data(orders: List[Dict[str, Any]]) -> Dict[str, Any]:
    table = load_block_time_table(None)
    for o in orders:
        table.record(o["target_block"], 100.5, source="block_clock")
    return {"joined": [(o, _sens_closing(o["target_block"])) for o in orders], "block_time_table": table}


def test_sensitivity_valid_group_excludes_unknown_tax_and_negative_lag_and_has_negative_bucket():
    orders = [
        _sens_order(100),                                              # valid
        _sens_order(101, tax_status="UNKNOWN"),                        # tax UNKNOWN: not a valid sample
        _sens_order(102, lag_blocks_at_quote=-5, lag_blocks_at_signal=-5),  # negative lag
        _sens_order(103, fee_status="UNVERIFIED"),                     # fee unverified
    ]
    res = compute_sensitivity(_sens_run_data(orders), (30.0,))["30.0"]
    # reference headline still counts every level0 order ...
    assert res["per_order"].get("WIN") == 4
    # ... but the decision group is the §4 valid samples only
    assert res["per_order_valid"].get("WIN") == 1
    assert sum(res["per_order_valid"].values()) == 1
    assert res["per_event_valid"].get("WIN") == 1
    assert res["total_independent_events_valid"] == 1
    # negative lag lands in its own bucket, not ">2"
    lag_buckets = res["buckets"]["lag_blocks"]
    assert lag_buckets["negative"].get("WIN") == 1
    assert ">2" not in lag_buckets
    assert lag_buckets["0"].get("WIN") == 3


# ---------------------------------------------------------------------------
# (e) quote_fail_messages
# ---------------------------------------------------------------------------

def test_extract_quote_fail_message_variants():
    r = "ETH_CALL_FAILED: {'code': -32000, 'message': 'historical state is not available', 'data': 'x'}"
    assert extract_quote_fail_message(r) == "historical state is not available"
    assert extract_quote_fail_message('ETH_CALL_FAILED: {"code": -32000, "message": "it\'s gone"}') == "it's gone"
    assert extract_quote_fail_message("ETH_CALL_FAILED: HTTP 429") == "HTTP 429"
    assert extract_quote_fail_message("QUOTER_REVERT_OR_ZERO_SIZE") is None
    long_msg = "x" * 200
    assert extract_quote_fail_message("ETH_CALL_FAILED: {'code': -32000, 'message': '%s'}" % long_msg) == "x" * 80


def test_reason_bucket_strings_unchanged_by_message_counting():
    r = "ETH_CALL_FAILED: {'code': -32000, 'message': 'historical state is not available'}"
    counts: Dict[str, int] = {}
    count_quote_fail_message(counts, r)
    assert classify_quote_fail_reason(r) == "ETH_CALL_FAILED:JSONRPC_-32000"


def test_quote_fail_messages_counted_via_finalize_and_capped(tmp_path: Path):
    p = _bare_pipeline(tmp_path)
    fail = lambda reason: types.SimpleNamespace(ok=False, reason=reason)  # noqa: E731

    def finalize(reason):
        return p._finalize_quote_result(None, None, None, 0.0, fail(reason), None, 0, 0)

    for _ in range(3):
        assert finalize("ETH_CALL_FAILED: {'code': -32000, 'message': 'historical state is not available'}") is None
    finalize("ETH_CALL_FAILED: {'code': -32000, 'message': 'execution timeout'}")
    finalize("QUOTER_REVERT_OR_ZERO_SIZE")  # not an error-message failure: bucketed, not message-counted
    assert p.stats.quote_fail_messages == {"historical state is not available": 3, "execution timeout": 1}
    assert p.stats.quote_fail_reasons["ETH_CALL_FAILED:JSONRPC_-32000"] == 4
    assert p.stats.quote_fail_reasons["QUOTER_REVERT_OR_ZERO_SIZE"] == 1
    assert p.stats.quotes_failed == 5

    # cap: at most 50 distinct keys, the rest folded into "__other__"
    for i in range(QUOTE_FAIL_MESSAGE_MAX_KEYS + 30):
        finalize("ETH_CALL_FAILED: {'code': -32000, 'message': 'distinct error %d'}" % i)
    msgs = p.stats.quote_fail_messages
    assert len(msgs) == QUOTE_FAIL_MESSAGE_MAX_KEYS + 1
    assert "__other__" in msgs
    # an already-known key keeps counting after the cap is reached
    finalize("ETH_CALL_FAILED: {'code': -32000, 'message': 'execution timeout'}")
    assert msgs["execution timeout"] == 2
    assert sum(msgs.values()) == 3 + 1 + (QUOTE_FAIL_MESSAGE_MAX_KEYS + 30) + 1

    # surfaces in the run summary (and hence stats snapshots)
    summary = p.stats_summary()
    assert summary["stats"]["quote_fail_messages"] == msgs
    json.dumps(summary, default=str)
    p.close()


# ---------------------------------------------------------------------------
# (f) gate 2 decides on §4 valid samples only; all-level0 is reference
# ---------------------------------------------------------------------------

def _gate_order(target_block, **over) -> Dict[str, Any]:
    return _sens_order(target_block, **over)


def test_compute_gate2_inputs_valid_only_excludes_unknown_tax_and_negative_lag():
    orders = [
        _gate_order(100, est_net_profit_usd=10.0),
        _gate_order(101, est_net_profit_usd=500.0, tax_status="UNKNOWN"),
        _gate_order(102, est_net_profit_usd=500.0, lag_blocks_at_quote=-2, lag_blocks_at_signal=-2),
    ]
    rd = _sens_run_data(orders)
    ref = compute_gate2_inputs(rd, 30.0)  # legacy population: every level0 order
    val = compute_gate2_inputs(rd, 30.0, valid_only=True)
    assert ref["win_event_count"] == 3 and ref["win_profit_total_usd"] == 1010.0
    assert val["win_event_count"] == 1 and val["win_profit_total_usd"] == 10.0
    assert val["orders_in_scope"] == 1 and val["gas_cost_total_usd"] == 1.0
    assert val["valid_only"] is True and ref["valid_only"] is False


def _write_jsonl(path: Path, records: List[Dict[str, Any]]) -> None:
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


def _write_session(session_dir: Path, orders: List[Dict[str, Any]]) -> None:
    session_dir.mkdir(parents=True, exist_ok=True)
    _write_jsonl(session_dir / "shadow_orders.jsonl", orders)
    _write_jsonl(session_dir / "shadow_orders.live_reconcile.jsonl", [_sens_closing(o["target_block"]) for o in orders])
    _write_jsonl(session_dir / "block_arrivals.jsonl", [
        {"block_number": o["target_block"], "source": "block_clock", "arrival_utc": 100.5} for o in orders
    ])
    (session_dir / "run_summary.json").write_text(json.dumps({"stats": {}}), encoding="utf-8")


def test_gate2_verdict_ignores_unknown_tax_wins_and_reports_both_populations(tmp_path: Path):
    # 32 valid orders whose WIN profit ($1 each) is BELOW 3x gas ($1 each), plus 32 tax-UNKNOWN orders
    # with a huge (untaxed) profit. Judged on all level0 orders gate 2 would PASS; on §4 valid
    # samples only it must FAIL.
    for label in ("s1", "s2"):
        orders = [_gate_order(1000 + i, est_net_profit_usd=1.0) for i in range(32)]
        orders += [_gate_order(2000 + i, est_net_profit_usd=1000.0, tax_status="UNKNOWN") for i in range(32)]
        _write_session(tmp_path / label, orders)

    report = build_gate_report([tmp_path / "s1", tmp_path / "s2"])
    g2 = report["gates"]["2"]
    assert g2["verdict"] == "FAIL"
    assert g2["total_win_event_count"] == 64            # 2 sessions x 32 valid
    assert g2["total_win_profit_total_usd"] == 64.0
    ref = g2["reference_all_level0_not_for_decision"]
    assert ref["total_win_event_count"] == 128
    assert ref["total_win_profit_total_usd"] == 64.0 + 64_000.0
    assert ref["profit_to_gas_multiple"] > 3.0          # would have passed on the old population
    assert "参考, 不作判定" in g2["note"]
    md = render_markdown(report)
    assert "门槛 2 口径对照" in md and "否（仅参考）" in md


# ---------------------------------------------------------------------------
# (g) gate 3 decides on §4 valid samples; all-level0 is reference; caveat printed
# ---------------------------------------------------------------------------

def _g3_session(sens: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "session_dir": "s", "complete": True,
        "daily_report": {"orders": {"valid_ratio_level0": 0.9, "valid_samples_level0": 40, "total_orders_level0": 40},
                         "sensitivity": sens, "ru": {"cumulative_ru_estimate": None}},
        "gate2_inputs": {"win_event_count": 0, "win_profit_total_usd": 0.0, "gas_cost_total_usd": 0.0,
                         "orders_in_scope": 0, "gas_data_available": True,
                         "degenerate_profit_events": [], "degenerate_gas_events": []},
    }


def test_gate3_decision_uses_valid_samples_not_all_level0_orders():
    from tools.shadow.gate_check import evaluate_gate3
    # all-level0 says "WIN exists at both latencies" (stable) but the valid-sample population has WIN
    # only at 12ms -> the decision (valid) must FAIL; the reference is reported, not judged.
    sens = {
        "12.0": {"per_event": {"WIN": 5}, "per_event_valid": {"WIN": 1}},
        "60.0": {"per_event": {"WIN": 4}, "per_event_valid": {"WIN": 0}},
    }
    g3 = evaluate_gate3([_g3_session(sens)])
    assert g3["verdict"] == "FAIL" and g3["pooled_direction_stable"] is False
    assert g3["pooled_win_event_count_low"] == 1 and g3["pooled_win_event_count_high"] == 0
    ref = g3["reference_all_level0_not_for_decision"]
    assert ref["pooled_win_event_count_low"] == 5 and ref["pooled_win_event_count_high"] == 4
    assert ref["pooled_direction_stable"] is True
    # and the reverse: valid stable, all-level0 flipping -> PASS on the decision population
    sens2 = {
        "12.0": {"per_event": {"WIN": 5}, "per_event_valid": {"WIN": 2}},
        "60.0": {"per_event": {"WIN": 0}, "per_event_valid": {"WIN": 1}},
    }
    g3b = evaluate_gate3([_g3_session(sens2)])
    assert g3b["verdict"] == "PASS"
    assert g3b["reference_all_level0_not_for_decision"]["pooled_direction_stable"] is False


def test_gate3_unknown_when_sensitivity_lacks_valid_group_never_falls_back():
    from tools.shadow.gate_check import evaluate_gate3
    sens = {"12.0": {"per_event": {"WIN": 3}}, "60.0": {"per_event": {"WIN": 3}}}  # pre-fix sensitivity.json
    g3 = evaluate_gate3([_g3_session(sens)])
    assert g3["verdict"] == "UNKNOWN"
    assert g3["per_session"][0]["status"] == "MISSING_LATENCY_RESULT"


def test_check_direction_stable_event_key_selects_population():
    from tools.shadow.sensitivity import check_direction_stable
    res = {"12.0": {"per_event": {"WIN": 2}, "per_event_valid": {"WIN": 0}},
           "60.0": {"per_event": {"WIN": 2}, "per_event_valid": {"WIN": 1}}}
    assert check_direction_stable(res) is True                       # default unchanged
    assert check_direction_stable(res, event_key="per_event_valid") is False
    assert check_direction_stable({"12.0": {"per_event": {}}, "60.0": {"per_event": {}}},
                                  event_key="per_event_valid") is None


def test_gate3_md_lists_both_populations_and_states_the_weak_criterion(tmp_path: Path):
    # real files: 32 valid WIN orders + 32 tax-UNKNOWN WIN orders per session
    for label in ("s1", "s2"):
        orders = [_gate_order(1000 + i) for i in range(32)]
        orders += [_gate_order(2000 + i, tax_status="UNKNOWN") for i in range(32)]
        _write_session(tmp_path / label, orders)
    report = build_gate_report([tmp_path / "s1", tmp_path / "s2"])
    g3 = report["gates"]["3"]
    assert g3["verdict"] == "PASS"
    assert g3["pooled_win_event_count_low"] == 64                       # valid only
    assert g3["reference_all_level0_not_for_decision"]["pooled_win_event_count_low"] == 128
    md = render_markdown(report)
    assert "门槛 3 口径对照与判据说明" in md
    assert "否（仅参考）" in md
    assert "基本必然 PASS" in md and "判据本身未改" in md
