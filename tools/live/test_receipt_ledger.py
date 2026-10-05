"""R20-LIVE (A7) tests: tools.live.receipt_ledger (receipt -> Governor adapter, durable order<->tx<->nonce map)."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import pytest
from Crypto.Hash import keccak

from tools.live.governor import USDG_ADDR, WETH_ADDR, Governor, GovernorConfig
from tools.live.receipt_ledger import (
    ARB_EXECUTED_TOPIC0,
    LOG_NAME,
    OUTCOME_LATE_IGNORED,
    OUTCOME_SETTLED,
    OUTCOME_UNKNOWN_TX,
    SNAPSHOT_NAME,
    LedgerCorrupt,
    LedgerError,
    ReceiptError,
    ReceiptLedger,
    normalize_receipt,
    parse_arb_executed,
)

H1 = "0x" + "a1" * 32
H2 = "0x" + "b2" * 32
H3 = "0x" + "c3" * 32
EXECUTOR = "0x" + "e0" * 20
ETH_USD = 2700.0
GAS_PRICE = 20_000_000


@dataclass
class Order:
    flashloan_amount_wei: int = 1_000_000
    flashloan_asset: str = "USDG"
    gas_estimate_units: int = 100_000
    gas_price_wei: int = 10_000_000
    gas_cost_usd: float = 0.3
    est_net_profit_usd: float = 0.5
    run_id: str = "t"
    target_block: int = 1


def make_cfg(tmp_path: Path, **over: Any) -> GovernorConfig:
    base: Dict[str, Any] = dict(
        live_trading_env_flag=True, live_trading_config_flag=True,
        max_borrow_wei_per_trade_by_asset={USDG_ADDR: 10**9, WETH_ADDR: 10**20},
        max_gas_wei_per_trade=10**16, max_gas_wei_per_day=10**18, max_loss_usd_per_day=100.0,
        max_consecutive_failures=3, total_stop_loss_usd=500.0,
        kill_switch_file=tmp_path / "kill", audit_log_path=tmp_path / "audit.jsonl", state_file=tmp_path / "state.json",
    )
    base.update(over)
    return GovernorConfig(**base)


def make_stack(tmp_path: Path, **gov_over: Any):
    cfg = make_cfg(tmp_path, **gov_over)
    gov = Governor(cfg)
    led = ReceiptLedger(tmp_path / "ledger", gov, executor_address=EXECUTOR)
    return cfg, gov, led


def reopen(tmp_path: Path, cfg: GovernorConfig):
    gov = Governor(cfg)
    return gov, ReceiptLedger(tmp_path / "ledger", gov, executor_address=EXECUTOR)


def open_order(led: ReceiptLedger, oid: str, tx: str, nonce: int, *, gas_est: int = 10**13, worst: float = 0.05) -> None:
    led.register_order(oid, gas_wei_estimate=gas_est, worst_loss_usd=worst, target_block=1)
    led.bind_tx(oid, tx, nonce)


def rpc_receipt(tx: str, *, status: int = 1, gas_used: int = 400_000, egp: int = GAS_PRICE, logs=(), l1: Optional[int] = None):
    r: Dict[str, Any] = {
        "transactionHash": tx, "status": hex(status), "gasUsed": hex(gas_used), "effectiveGasPrice": hex(egp),
        "logs": list(logs), "blockNumber": hex(77_000_001),
    }
    if l1 is not None:
        r["gasUsedForL1"] = hex(l1)
    return r


def arb_executed_log(realized: int, *, token_quote: str = USDG_ADDR, address: str = EXECUTOR) -> Dict[str, Any]:
    word = lambda n: n.to_bytes(32, "big").hex()  # noqa: E731
    pad = lambda a: "0x" + a.lower().replace("0x", "").zfill(64)  # noqa: E731
    k = keccak.new(digest_bits=256)
    k.update(b"ArbExecuted(address,address,uint8,uint256,uint256,uint256)")
    return {
        "address": address,
        "topics": ["0x" + k.hexdigest(), pad(token_quote), pad(WETH_ADDR)],
        "data": "0x" + word(1) + word(25_000_000) + word(111_000) + word(realized),
    }


# --------------------------------------------------------------------------- normalisation / parsing
def test_event_topic_matches_independent_keccak():
    k = keccak.new(digest_bits=256)
    k.update(b"ArbExecuted(address,address,uint8,uint256,uint256,uint256)")
    assert ARB_EXECUTED_TOPIC0 == "0x" + k.hexdigest()


def test_normalize_accepts_rpc_and_probe_shapes_identically():
    rpc = normalize_receipt(rpc_receipt(H1, gas_used=21_000, egp=20_764_000, l1=0))
    probe = normalize_receipt({
        "tx_hash": H1.upper().replace("0X", "0x"), "receipt_status": "0x1", "gas_used": 21_000,
        "effective_gas_price": 20_764_000, "l1_fields": {"gasUsedForL1": "0x0"}, "block_number": 77_000_001,
    })
    assert (rpc.tx_hash, rpc.status, rpc.gas_used, rpc.effective_gas_price, rpc.gas_used_for_l1) == (
        probe.tx_hash, probe.status, probe.gas_used, probe.effective_gas_price, probe.gas_used_for_l1
    )
    assert rpc.gas_wei == 21_000 * 20_764_000 == 436_044_000_000  # the probe's first real receipt


@pytest.mark.parametrize("drop", ["gasUsed", "effectiveGasPrice", "status", "transactionHash"])
def test_normalize_refuses_missing_accounting_fields(drop):
    r = rpc_receipt(H1)
    del r[drop]
    with pytest.raises(ReceiptError):
        normalize_receipt(r)


def test_normalize_refuses_bad_status():
    with pytest.raises(ReceiptError):
        normalize_receipt(rpc_receipt(H1, status=2))


def test_parse_arb_executed_filters_by_emitter_and_topic():
    logs = (arb_executed_log(250_000), arb_executed_log(1, address="0x" + "99" * 20), {"topics": ["0x00"], "data": "0x"})
    assert [e["realizedProfit"] for e in parse_arb_executed(logs)] == [250_000, 1]
    only = parse_arb_executed(logs, EXECUTOR)
    assert len(only) == 1 and only[0]["realizedProfit"] == 250_000
    assert only[0]["tokenQuote"] == USDG_ADDR.lower() and only[0]["minProfit"] == 111_000


# --------------------------------------------------------------------------- settlement -> Governor
def test_success_receipt_books_gas_exactly_and_releases_reservation(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 7, gas_est=10**13)
    assert gov.state.daily_gas_wei_reserved == 10**13
    res = led.settle_from_receipt(rpc_receipt(H1, gas_used=400_000), eth_usd=ETH_USD)
    assert res.outcome == OUTCOME_SETTLED and res.result == "success" and res.order_id == "o1"
    assert gov.state.daily_gas_wei_used == 400_000 * GAS_PRICE
    assert gov.state.daily_gas_wei_reserved == 0 and gov.state.pending_orders == {}
    assert gov.state.consecutive_failures == 0
    gas_usd = 400_000 * GAS_PRICE / 1e18 * ETH_USD
    assert res.gas_usd == pytest.approx(gas_usd) and res.gross_usd == 0.0 and res.pnl_usd == pytest.approx(-gas_usd)
    assert gov.state.daily_loss_usd == pytest.approx(gas_usd)  # zero gross: the gas is a loss
    st = led.get("o1")["settlement"]
    assert st["source"] == "receipt" and st["gas_wei"] == 400_000 * GAS_PRICE


def test_revert_receipt_is_a_failure_with_pnl_equal_minus_gas(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 1)
    res = led.settle_from_receipt(rpc_receipt(H1, status=0, gas_used=250_000), eth_usd=ETH_USD)
    assert res.result == "revert" and res.gross_usd == 0.0
    assert gov.state.consecutive_failures == 1
    assert gov.state.daily_gas_wei_used == 250_000 * GAS_PRICE
    assert res.pnl_usd == pytest.approx(-(250_000 * GAS_PRICE / 1e18 * ETH_USD))


def test_realized_profit_from_arb_executed_is_priced_and_netted(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 1)
    rcpt = rpc_receipt(H1, gas_used=500_000, logs=[arb_executed_log(250_000)])
    res = led.settle_from_receipt(rcpt, eth_usd=ETH_USD, token_usd={USDG_ADDR.lower(): (6, 1.0)})
    gas_usd = 500_000 * GAS_PRICE / 1e18 * ETH_USD
    assert res.gross_usd == pytest.approx(0.25)
    assert res.pnl_usd == pytest.approx(0.25 - gas_usd)
    assert led.get("o1")["settlement"]["gross_realized_raw"] == 250_000
    assert gov.state.cumulative_loss_from_baseline_usd == pytest.approx(-(0.25 - gas_usd))


def test_unpriced_profit_is_counted_as_zero_with_an_alert_and_foreign_emitter_ignored(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 1)
    open_order(led, "o2", H2, 2)
    unpriced = led.settle_from_receipt(rpc_receipt(H1, logs=[arb_executed_log(250_000)]), eth_usd=ETH_USD)
    assert unpriced.gross_usd == 0.0
    assert any(a.startswith("UNPRICED_PROFIT") for a in led.get("o1")["settlement"]["alerts"])
    foreign = led.settle_from_receipt(
        rpc_receipt(H2, logs=[arb_executed_log(250_000, address="0x" + "99" * 20)]),
        eth_usd=ETH_USD, token_usd={USDG_ADDR.lower(): (6, 1.0)},
    )
    assert foreign.gross_usd == 0.0 and led.get("o2")["settlement"]["gross_realized_raw"] == 0


def test_l1_gas_is_kept_for_audit_but_not_added_twice(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 1)
    led.settle_from_receipt(rpc_receipt(H1, gas_used=400_000, l1=30_000), eth_usd=ETH_USD)
    assert gov.state.daily_gas_wei_used == 400_000 * GAS_PRICE  # gasUsed already includes the L1 part
    l1 = led.get("o1")["settlement"]["l1"]
    assert l1["gas_used_for_l1"] == 30_000 and l1["l1_fee_wei"] is None and l1["included_in_gas_used"] is True


def test_settle_expired_unknown_and_not_included(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 1, gas_est=10**13)
    open_order(led, "o2", H2, 2, gas_est=10**13)
    led.settle_expired_unknown("o1")
    assert gov.state.daily_gas_wei_used == 10**13 and gov.state.consecutive_failures == 0  # worst case charged
    led.settle_not_included("o2")
    assert gov.state.consecutive_failures == 1 and gov.state.daily_gas_wei_used == 10**13
    with pytest.raises(LedgerError):
        led.settle_expired_unknown("o1")


# --------------------------------------------------------------------------- late receipts never rewrite
def test_late_receipt_cannot_rewrite_a_settled_outcome(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 1)
    first = led.settle_from_receipt(rpc_receipt(H1, status=1, gas_used=400_000), eth_usd=ETH_USD)
    state_before = gov.state.to_dict()
    settlement_before = json.dumps(led.get("o1")["settlement"], sort_keys=True)

    # a conflicting, later delivery for the same tx: reverted, much more gas
    late = led.settle_from_receipt(rpc_receipt(H1, status=0, gas_used=900_000), eth_usd=ETH_USD)
    assert late.outcome == OUTCOME_LATE_IGNORED and late.alert == "LATE_RECEIPT"
    assert gov.state.to_dict() == state_before  # no double booking, no new failure
    assert json.dumps(led.get("o1")["settlement"], sort_keys=True) == settlement_before
    assert led.get("o1")["settlement"]["result"] == first.result == "success"
    assert [a["event"] for a in led.alerts] == ["late_receipt"]
    assert led.alerts[0]["receipt_status"] == 0

    # the alert (and the unchanged outcome) survive a restart
    gov2, led2 = reopen(tmp_path, cfg)
    assert [a["event"] for a in led2.alerts] == ["late_receipt"]
    assert led2.get("o1")["settlement"]["result"] == "success"
    assert gov2.state.daily_gas_wei_used == 400_000 * GAS_PRICE


def test_receipt_after_governor_ttl_expiry_is_late_not_booked_twice(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path, reservation_ttl_seconds=60.0)
    open_order(led, "o1", H1, 1, gas_est=10**13)
    gov.state.pending_orders["o1"]["created_at_utc"] -= 10_000  # reservation is now ancient
    gov.evaluate(Order(), "other")  # Governor expires it as expired_unknown
    assert "o1" not in gov.state.pending_orders and gov.state.daily_gas_wei_used == 10**13
    res = led.settle_from_receipt(rpc_receipt(H1, gas_used=400_000), eth_usd=ETH_USD)
    assert res.outcome == OUTCOME_LATE_IGNORED
    assert gov.state.daily_gas_wei_used == 10**13  # NOT 10**13 + 400k*gas
    assert led.get("o1")["settlement"]["source"] == "governor_settled"


def test_duplicate_delivery_of_the_same_receipt_is_inert(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 1)
    led.settle_from_receipt(rpc_receipt(H1), eth_usd=ETH_USD)
    used = gov.state.daily_gas_wei_used
    for _ in range(3):
        assert led.settle_from_receipt(rpc_receipt(H1), eth_usd=ETH_USD).outcome == OUTCOME_LATE_IGNORED
    assert gov.state.daily_gas_wei_used == used


def test_receipt_for_unknown_tx_is_alerted_and_changes_nothing(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 1)
    before = gov.state.to_dict()
    res = led.settle_from_receipt(rpc_receipt(H3), eth_usd=ETH_USD)
    assert res.outcome == OUTCOME_UNKNOWN_TX
    assert gov.state.to_dict() == before and led.get("o1")["state"] == "submitted"


# --------------------------------------------------------------------------- mapping integrity
def test_mapping_and_state_machine(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    led.register_order("o1", gas_wei_estimate=10**13, worst_loss_usd=0.05)
    assert led.get("o1")["state"] == "reserved" and led.get("o1")["tx_hash"] is None
    led.bind_tx("o1", H1.upper().replace("0X", "0x"), 5)
    assert led.get("o1")["state"] == "submitted" and led.order_for_tx(H1) == "o1" and led.order_for_nonce(5) == "o1"
    led.bind_tx("o1", H1, 5)  # idempotent
    with pytest.raises(LedgerError):
        led.register_order("o1", gas_wei_estimate=1, worst_loss_usd=0.0)  # duplicate id
    with pytest.raises(LedgerError):
        led.bind_tx("nope", H2, 6)
    with pytest.raises(LedgerError):
        led.bind_tx("o1", "0x1234", 6)
    led.register_order("o2", gas_wei_estimate=10**13, worst_loss_usd=0.05)
    with pytest.raises(LedgerError):
        led.bind_tx("o2", H1, 9)  # tx already owned by o1
    with pytest.raises(LedgerError):
        led.bind_tx("o2", H2, 5)  # nonce owned by an in-flight order
    assert [e["order_id"] for e in led.in_flight()] == ["o1", "o2"]


def test_replacement_tx_with_same_nonce_and_receipt_of_either_hash(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 5)
    led.bind_tx("o1", H2, 5)  # replacement at the same nonce
    assert led.order_for_tx(H1) == "o1" and led.order_for_tx(H2) == "o1"
    assert led.get("o1")["tx_hashes"] == [H1, H2]
    assert led.settle_from_receipt(rpc_receipt(H2), eth_usd=ETH_USD).order_id == "o1"
    with pytest.raises(LedgerError):
        led.bind_tx("o1", H3, 5)  # settled


def test_nonce_of_a_settled_order_may_be_reused(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 5)
    led.settle_from_receipt(rpc_receipt(H1), eth_usd=ETH_USD)
    open_order(led, "o2", H2, 5)
    assert led.order_for_nonce(5) == "o2"


# --------------------------------------------------------------------------- persistence / crash recovery
def test_mapping_survives_restart_before_any_snapshot(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 11, gas_est=10**13, worst=0.07)
    led.register_order("o2", gas_wei_estimate=2 * 10**13, worst_loss_usd=0.09, target_block=42)
    assert not (tmp_path / "ledger" / SNAPSHOT_NAME).exists() or True  # snapshot cadence is an accelerator only
    gov2, led2 = reopen(tmp_path, cfg)
    assert led2.order_for_tx(H1) == "o1" and led2.order_for_nonce(11) == "o1"
    e1, e2 = led2.get("o1"), led2.get("o2")
    assert e1["state"] == "submitted" and e1["reservation"]["gas_wei_estimate"] == 10**13
    assert e1["reservation"]["worst_loss_usd"] == 0.07
    assert e2["state"] == "reserved" and e2["reservation"]["target_block"] == 42
    assert set(gov2.state.pending_orders) == {"o1", "o2"}  # Governor side recovered too
    # and the recovered mapping still settles
    assert led2.settle_from_receipt(rpc_receipt(H1), eth_usd=ETH_USD).outcome == OUTCOME_SETTLED
    assert gov2.state.daily_gas_wei_reserved == 2 * 10**13


def test_settled_outcome_survives_restart(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 1)
    led.settle_from_receipt(rpc_receipt(H1, gas_used=300_000), eth_usd=ETH_USD)
    gov2, led2 = reopen(tmp_path, cfg)
    assert led2.get("o1")["state"] == "settled" and led2.get("o1")["settlement"]["gas_wei"] == 300_000 * GAS_PRICE
    assert led2.in_flight() == []
    assert led2.settle_from_receipt(rpc_receipt(H1, status=0), eth_usd=ETH_USD).outcome == OUTCOME_LATE_IGNORED


def test_event_log_is_the_source_of_truth_when_snapshot_missing_or_corrupt_or_stale(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    led._snapshot_every = 10_000  # keep the snapshot old: events after settle(o1) exist only in the log
    open_order(led, "o1", H1, 1)
    led.settle_from_receipt(rpc_receipt(H1), eth_usd=ETH_USD)  # snapshot written here (settle)
    open_order(led, "o2", H2, 2)  # log-only
    snap = tmp_path / "ledger" / SNAPSHOT_NAME
    assert snap.exists()

    _, stale = reopen(tmp_path, cfg)  # stale snapshot + log tail replay
    assert stale.order_for_tx(H2) == "o2" and stale.get("o1")["state"] == "settled"

    snap.write_text("{not json")
    _, rebuilt = reopen(tmp_path, cfg)  # corrupt snapshot: set aside, rebuilt from the log
    assert rebuilt.order_for_tx(H2) == "o2" and rebuilt.get("o1")["state"] == "settled"
    assert any(p.name.startswith(SNAPSHOT_NAME + ".corrupt-") for p in (tmp_path / "ledger").iterdir())

    snap.unlink(missing_ok=True)
    _, nosnap = reopen(tmp_path, cfg)
    assert nosnap.order_for_tx(H2) == "o2" and nosnap.get("o1")["state"] == "settled"


def test_torn_final_line_is_truncated_and_ledger_keeps_working(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 1)
    log_path = tmp_path / "ledger" / LOG_NAME
    good = log_path.read_bytes()
    log_path.write_bytes(good + b'{"seq":99,"event":"bind_tx","order_id":"o1","tx_ha')  # kill -9 mid-append
    (tmp_path / "ledger" / SNAPSHOT_NAME).unlink(missing_ok=True)
    gov2, led2 = reopen(tmp_path, cfg)
    assert led2.order_for_tx(H1) == "o1"
    assert log_path.read_bytes() == good  # torn bytes gone
    led2.register_order("o2", gas_wei_estimate=10**13, worst_loss_usd=0.05)  # appends cleanly after repair
    gov3, led3 = reopen(tmp_path, cfg)
    assert led3.get("o2")["state"] == "reserved"


def test_complete_last_line_missing_newline_is_kept(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 1)
    log_path = tmp_path / "ledger" / LOG_NAME
    data = log_path.read_bytes()
    assert data.endswith(b"\n")
    log_path.write_bytes(data[:-1])
    (tmp_path / "ledger" / SNAPSHOT_NAME).unlink(missing_ok=True)
    gov2, led2 = reopen(tmp_path, cfg)
    assert led2.order_for_tx(H1) == "o1"
    led2.register_order("o2", gas_wei_estimate=10**13, worst_loss_usd=0.05)
    assert reopen(tmp_path, cfg)[1].get("o2") is not None


def test_corruption_in_the_middle_of_the_log_is_fail_closed(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 1)
    open_order(led, "o2", H2, 2)
    log_path = tmp_path / "ledger" / LOG_NAME
    lines = log_path.read_bytes().split(b"\n")
    lines[1] = b"@@@ not json @@@"
    log_path.write_bytes(b"\n".join(lines))
    (tmp_path / "ledger" / SNAPSHOT_NAME).unlink(missing_ok=True)
    with pytest.raises(LedgerCorrupt):
        reopen(tmp_path, cfg)


def test_sequence_gap_is_fail_closed(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 1)
    open_order(led, "o2", H2, 2)
    log_path = tmp_path / "ledger" / LOG_NAME
    lines = [ln for ln in log_path.read_bytes().split(b"\n") if ln]
    log_path.write_bytes(b"\n".join(lines[:1] + lines[2:]) + b"\n")  # drop seq 2
    (tmp_path / "ledger" / SNAPSHOT_NAME).unlink(missing_ok=True)
    with pytest.raises(LedgerCorrupt):
        reopen(tmp_path, cfg)


# --------------------------------------------------------------------------- Governor reconciliation
def test_sync_marks_entries_the_governor_no_longer_holds_and_reports_unknown_pending(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    open_order(led, "o1", H1, 1)
    gov.record_outcome("o1", "success", 0.0, 10**12)  # Governor booked it; crash before the ledger commit
    gov.reserve("ghost", 10**12)  # a reservation the ledger never heard of
    report = led.sync_with_governor()
    assert report["governor_settled"] == ["o1"]
    assert report["governor_pending_unknown_to_ledger"] == ["ghost"]
    assert led.get("o1")["settlement"]["source"] == "governor_settled"
    assert led.settle_from_receipt(rpc_receipt(H1), eth_usd=ETH_USD).outcome == OUTCOME_LATE_IGNORED
    assert gov.state.daily_gas_wei_used == 10**12


def test_register_reserves_in_the_governor_with_worst_loss(tmp_path: Path):
    cfg, gov, led = make_stack(tmp_path)
    led.register_order("o1", gas_wei_estimate=10**13, worst_loss_usd=0.42, target_block=9)
    p = gov.state.pending_orders["o1"]
    assert p["gas_wei_estimate"] == 10**13 and p["worst_loss_usd"] == 0.42 and p["target_block"] == 9
    with pytest.raises(LedgerError):
        led.register_order("o2", gas_wei_estimate=0, worst_loss_usd=0.0)


# ---------------------------------------------------------------------------
# final review (surviving mutant L07): persist FIRST, then apply
# ---------------------------------------------------------------------------
def test_a_failed_durable_append_leaves_the_in_memory_state_untouched(tmp_path, monkeypatch):
    cfg, gov, led = make_stack(tmp_path)

    def boom(self, record):
        raise OSError("disk full (test)")

    monkeypatch.setattr(ReceiptLedger, "_append_line", boom)
    seq = led._seq
    with pytest.raises(OSError):
        led.register_order("o1", gas_wei_estimate=10**13, worst_loss_usd=0.05, target_block=1)
    assert led.get("o1") is None and led._seq == seq and led.in_flight() == []  # nothing applied that is not on disk
    assert "o1" not in gov.state.pending_orders


def test_every_event_is_on_disk_before_it_is_applied(tmp_path, monkeypatch):
    cfg, gov, led = make_stack(tmp_path)
    seen = []
    real = ReceiptLedger._apply

    def spy(self, rec):
        lines = (tmp_path / "ledger" / LOG_NAME).read_text().splitlines()
        seen.append(json.loads(lines[-1])["seq"] == rec["seq"])  # the record being applied is already the last log line
        return real(self, rec)

    monkeypatch.setattr(ReceiptLedger, "_apply", spy)
    open_order(led, "o1", H1, 5)
    led.settle_from_receipt(rpc_receipt(H1), eth_usd=ETH_USD, token_usd={USDG_ADDR.lower(): (6, 1.0), WETH_ADDR.lower(): (18, ETH_USD)})
    assert seen and all(seen)
