"""R20-LIVE (A8) tests: Governor hardening (in-flight loss, EOA floor, baseline drawdown, tz, lock) + limits loader."""
from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from tools.live import governor as governor_module
from tools.live.governor import USDG_ADDR, WETH_ADDR, Governor, GovernorConfig, GovernorState
from tools.live.limits import (
    DEFAULT_LIMITS_PATH,
    LimitsError,
    LimitsNotApproved,
    load_live_limits,
)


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


def make_cfg(tmp_path: Path, **over) -> GovernorConfig:
    base = dict(
        live_trading_env_flag=True,
        live_trading_config_flag=True,
        max_borrow_wei_per_trade_by_asset={USDG_ADDR: 10**9, WETH_ADDR: 10**20},
        max_gas_wei_per_trade=10**16,
        max_gas_wei_per_day=10**18,
        max_loss_usd_per_day=1.0,
        max_consecutive_failures=5,
        total_stop_loss_usd=50.0,
        kill_switch_file=tmp_path / "kill",
        audit_log_path=tmp_path / "audit.jsonl",
        state_file=tmp_path / "state.json",
    )
    base.update(over)
    return GovernorConfig(**base)


# --------------------------------------------------------------------------- daily loss incl. in-flight
def test_daily_loss_counts_in_flight_worst_case(tmp_path: Path):
    gov = Governor(make_cfg(tmp_path))  # cap $1.00, each order's worst case $0.30
    for i in range(3):
        d = gov.evaluate(Order(), f"o{i}")
        assert d.allowed, d.reasons
        gov.reserve(f"o{i}", 1_000_000_000, worst_loss_usd=0.3)
    # 3 in flight x 0.3 = 0.9; a 4th order's own worst case would make it 1.2 > 1.0
    d4 = gov.evaluate(Order(), "o3")
    assert d4.checks["max_loss_per_day"] is False
    assert "in-flight worst case" in d4.reasons["max_loss_per_day"]
    assert d4.allowed is False and d4.would_allow_if_live is False


def test_daily_loss_never_overshoots_cap_by_even_one_order(tmp_path: Path):
    gov = Governor(make_cfg(tmp_path, max_loss_usd_per_day=1.0))
    accepted = 0
    for i in range(20):
        if gov.evaluate(Order(gas_cost_usd=0.3), f"x{i}").allowed:
            gov.reserve(f"x{i}", 10**9, worst_loss_usd=0.3)
            accepted += 1
    assert accepted == 3  # 4 x 0.3 = 1.2 would exceed the cap
    for i in range(accepted):  # every accepted order reverts, losing exactly its worst case
        gov.record_outcome(f"x{i}", "revert", -0.3, 10**9)
    assert gov.state.daily_loss_usd <= 1.0
    assert gov.state.daily_loss_usd == pytest.approx(0.9)


def test_this_orders_own_worst_case_counts_even_with_nothing_in_flight(tmp_path: Path):
    gov = Governor(make_cfg(tmp_path, max_loss_usd_per_day=1.0))
    gov.state.daily_loss_usd = 0.9  # realised < cap: the OLD check ("< cap") would have allowed this
    d = gov.evaluate(Order(gas_cost_usd=0.2), "o")
    assert d.checks["max_loss_per_day"] is False
    assert gov.evaluate(Order(gas_cost_usd=0.1), "o2").checks["max_loss_per_day"] is True  # exactly at the cap


def test_old_realised_loss_condition_is_kept(tmp_path: Path):
    gov = Governor(make_cfg(tmp_path, max_loss_usd_per_day=1.0))
    gov.state.daily_loss_usd = 1.0
    assert gov.evaluate(Order(gas_cost_usd=0.0), "o").checks["max_loss_per_day"] is False


def test_legacy_reservation_without_worst_loss_uses_configured_default(tmp_path: Path):
    gov = Governor(make_cfg(tmp_path, inflight_worst_loss_usd_default=0.5))
    gov.reserve("legacy", 10**9)  # no worst_loss_usd (the shadow pipeline's call shape)
    assert "worst_loss_usd" not in gov.state.pending_orders["legacy"]
    d = gov.evaluate(Order(gas_cost_usd=0.6), "o")
    assert d.checks["max_loss_per_day"] is False  # 0.5 + 0.6 > 1.0
    gov2 = Governor(make_cfg(tmp_path / "b", max_loss_usd_per_day=1.0))  # default 0.0: shadow behaviour unchanged
    gov2.reserve("legacy", 10**9)
    assert gov2.evaluate(Order(gas_cost_usd=0.6), "o").checks["max_loss_per_day"] is True


def test_worst_loss_is_persisted_and_restored(tmp_path: Path):
    cfg = make_cfg(tmp_path)
    gov = Governor(cfg)
    gov.reserve("a", 10**9, target_block=5, worst_loss_usd=0.25)
    restored = Governor(cfg)
    assert restored.state.pending_orders["a"]["worst_loss_usd"] == 0.25
    assert restored._inflight_worst_loss_usd() == pytest.approx(0.25)
    assert GovernorState.from_dict(GovernorState().to_dict()).pending_orders == {}


def test_settling_releases_the_in_flight_charge(tmp_path: Path):
    gov = Governor(make_cfg(tmp_path))
    gov.reserve("a", 10**9, worst_loss_usd=0.9)
    assert gov.evaluate(Order(gas_cost_usd=0.3), "b").checks["max_loss_per_day"] is False
    gov.record_outcome("a", "success", 0.5, 10**9)
    assert gov.evaluate(Order(gas_cost_usd=0.3), "c").checks["max_loss_per_day"] is True


# --------------------------------------------------------------------------- EOA balance floor
def test_eoa_floor_absent_when_not_configured(tmp_path: Path):
    d = Governor(make_cfg(tmp_path)).evaluate(Order(), "o")
    assert "eoa_balance_floor" not in d.checks


def test_eoa_floor_rejects_below_and_unknown_and_accepts_at_floor(tmp_path: Path):
    floor = 10**15
    gov = Governor(make_cfg(tmp_path, min_eoa_balance_wei=floor))
    order = Order(gas_estimate_units=100_000, gas_price_wei=10_000_000)  # 1e12 wei
    gas = 100_000 * 10_000_000

    unknown = gov.evaluate(order, "u")  # balance not supplied -> fail-closed
    assert unknown.checks["eoa_balance_floor"] is False and unknown.stop is True
    assert "EOA_BALANCE_UNKNOWN" in unknown.reasons["eoa_balance_floor"]

    below = gov.evaluate(order, "b", eoa_balance_wei=floor - 1)
    assert below.checks["eoa_balance_floor"] is False and below.stop is True and below.allowed is False
    assert below.would_allow_if_live is False
    assert "EOA_BALANCE_BELOW_FLOOR" in (below.stop_reason or "")

    # the floor is a POST-trade floor: the order's own gas must still leave the balance at/above it
    assert gov.evaluate(order, "g", eoa_balance_wei=floor + gas - 1).checks["eoa_balance_floor"] is False
    ok = gov.evaluate(order, "ok", eoa_balance_wei=floor + gas)
    assert ok.checks["eoa_balance_floor"] is True and ok.allowed is True


def test_eoa_floor_counts_reserved_gas(tmp_path: Path):
    floor = 10**15
    gov = Governor(make_cfg(tmp_path, min_eoa_balance_wei=floor))
    gov.reserve("a", 5 * 10**14, worst_loss_usd=0.0)
    gas = 100_000 * 10_000_000
    assert gov.evaluate(Order(), "b", eoa_balance_wei=floor + gas).checks["eoa_balance_floor"] is False
    assert gov.evaluate(Order(), "c", eoa_balance_wei=floor + gas + 5 * 10**14).checks["eoa_balance_floor"] is True


# --------------------------------------------------------------------------- stop_loss_baseline_usd wired
def test_baseline_drawdown_trips_total_stop_loss(tmp_path: Path):
    gov = Governor(make_cfg(tmp_path, stop_loss_baseline_usd=100.0, total_stop_loss_usd=50.0))
    assert gov.evaluate(Order(), "a", eoa_equity_usd=51.0).checks["total_stop_loss"] is True
    d = gov.evaluate(Order(), "b", eoa_equity_usd=50.0)  # drawdown exactly 50 -> meets the stop
    assert d.checks["total_stop_loss"] is False and d.stop is True
    assert "BASELINE_DRAWDOWN" in d.reasons["total_stop_loss"]


def test_baseline_is_inert_without_equity_or_without_baseline(tmp_path: Path):
    gov = Governor(make_cfg(tmp_path, stop_loss_baseline_usd=100.0, total_stop_loss_usd=50.0))
    assert gov.evaluate(Order(), "a").checks["total_stop_loss"] is True  # no equity passed (shadow callers)
    gov0 = Governor(make_cfg(tmp_path / "z", stop_loss_baseline_usd=0.0, total_stop_loss_usd=50.0))
    assert gov0.evaluate(Order(), "a", eoa_equity_usd=1.0).checks["total_stop_loss"] is True


def test_baseline_and_pnl_reasons_are_combined(tmp_path: Path):
    gov = Governor(make_cfg(tmp_path, stop_loss_baseline_usd=100.0, total_stop_loss_usd=50.0))
    gov.state.cumulative_loss_from_baseline_usd = 60.0
    d = gov.evaluate(Order(), "a", eoa_equity_usd=10.0)
    assert "cumulative loss" in d.reasons["total_stop_loss"] and "BASELINE_DRAWDOWN" in d.reasons["total_stop_loss"]


# --------------------------------------------------------------------------- day_boundary_tz wired
def test_default_tz_is_utc_and_uses_the_seam(tmp_path: Path, monkeypatch):
    gov = Governor(make_cfg(tmp_path))
    gov.state.daily_loss_usd = 0.5
    gov.state.daily_gas_wei_used = 7
    monkeypatch.setattr(governor_module, "get_current_utc_date", lambda: gov.state.current_day + timedelta(days=1))
    gov.evaluate(Order(), "o")
    assert gov.state.daily_loss_usd == 0.0 and gov.state.daily_gas_wei_used == 0


def test_non_utc_tz_is_honoured_for_fresh_state_and_rollover(tmp_path: Path):
    east = Governor(make_cfg(tmp_path / "e", day_boundary_tz="Pacific/Kiritimati"))
    west = Governor(make_cfg(tmp_path / "w", day_boundary_tz="Pacific/Pago_Pago"))
    assert east.state.current_day != west.state.current_day  # 25h apart: never the same calendar day
    for gov, tz in ((east, "Pacific/Kiritimati"), (west, "Pacific/Pago_Pago")):
        expected = {datetime.now(ZoneInfo(tz)).date(), (datetime.now(ZoneInfo(tz)) - timedelta(seconds=2)).date()}
        assert gov.state.current_day in expected
    east.state.current_day = east.state.current_day - timedelta(days=1)
    east.state.daily_loss_usd = 0.7
    east.evaluate(Order(), "o")
    assert east.state.daily_loss_usd == 0.0


def test_unknown_tz_fails_closed_at_construction(tmp_path: Path):
    with pytest.raises(ZoneInfoNotFoundError):
        Governor(make_cfg(tmp_path, day_boundary_tz="Mars/Olympus_Mons"))


# --------------------------------------------------------------------------- thread lock
def test_state_touching_methods_hold_the_lock(tmp_path: Path, monkeypatch):
    gov = Governor(make_cfg(tmp_path))
    held = []

    real_persist = gov._persist_state
    real_audit = gov._append_audit_log

    def persist():
        held.append(("persist", gov._lock._is_owned()))
        real_persist()

    def audit(rec):
        held.append(("audit", gov._lock._is_owned()))
        real_audit(rec)

    monkeypatch.setattr(gov, "_persist_state", persist)
    monkeypatch.setattr(gov, "_append_audit_log", audit)
    gov.evaluate(Order(), "a")
    gov.reserve("a", 10**9, worst_loss_usd=0.1)
    gov.record_outcome("a", "success", 0.1, 10**9)
    assert held and all(owned for _, owned in held), held


def test_concurrent_reserve_and_settle_keeps_books_exact(tmp_path: Path):
    gov = Governor(make_cfg(tmp_path, max_loss_usd_per_day=10**6, max_gas_wei_per_day=10**30))
    n_threads, per_thread, gas = 8, 25, 1_000

    def work(t: int) -> None:
        for i in range(per_thread):
            oid = f"t{t}-{i}"
            gov.evaluate(Order(gas_cost_usd=0.0), oid)
            gov.reserve(oid, gas, worst_loss_usd=0.0)
            gov.record_outcome(oid, "success", 0.0, gas)

    threads = [threading.Thread(target=work, args=(t,)) for t in range(n_threads)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert gov.state.daily_gas_wei_used == n_threads * per_thread * gas
    assert gov.state.daily_gas_wei_reserved == 0 and gov.state.pending_orders == {}
    assert Governor(gov.config).state.daily_gas_wei_used == n_threads * per_thread * gas  # persisted file is whole


# --------------------------------------------------------------------------- limits file
def test_repo_placeholder_is_marked_unapproved_and_refused(tmp_path: Path):
    text = DEFAULT_LIMITS_PATH.read_text(encoding="utf-8")
    assert "approved_by_user = false" in text and "未经用户批准" in text
    with pytest.raises(LimitsNotApproved):
        load_live_limits(DEFAULT_LIMITS_PATH, state_dir=tmp_path)


def test_placeholder_loads_only_with_explicit_allow_and_never_enables_live_trading(tmp_path: Path):
    limits = load_live_limits(DEFAULT_LIMITS_PATH, state_dir=tmp_path, allow_unapproved=True)
    g = limits.governor
    assert limits.approved is False
    assert g.live_trading_env_flag is False and g.live_trading_config_flag is False
    assert g.max_borrow_wei_per_trade_by_asset[USDG_ADDR] == 50_000_000
    assert g.max_borrow_wei_per_trade_by_asset[WETH_ADDR] == 20_000_000_000_000_000
    assert g.min_eoa_balance_wei > 0 and g.max_consecutive_failures == 3
    assert g.kill_switch_file.parent == tmp_path and g.state_file.parent == tmp_path
    assert limits.plan.max_amount_in_by_asset == g.max_borrow_wei_per_trade_by_asset
    assert limits.plan.allow_hooked_v4 is False and limits.plan.allow_algebra is False


def _approved_text(**sets: str) -> str:
    """The placeholder, marked approved, with a MEASURED baseline (the placeholder's 0.0 is not allowed once approved)."""
    import re

    text = DEFAULT_LIMITS_PATH.read_text(encoding="utf-8").replace("approved_by_user = false", "approved_by_user = true")
    text = re.sub(r"(?m)^stop_loss_baseline_usd = .*$", "stop_loss_baseline_usd = 100.0", text)
    for key, val in sets.items():
        assert re.search(rf"(?m)^{key} = ", text), key
        text = re.sub(rf"(?m)^{key} = .*$", f"{key} = {val}", text)
    return text


def test_approved_copy_loads_without_the_escape_hatch(tmp_path: Path):
    approved = tmp_path / "approved.toml"
    approved.write_text(_approved_text())
    limits = load_live_limits(approved, state_dir=tmp_path)
    assert limits.approved is True
    import hashlib

    assert limits.source_sha256 == hashlib.sha256(approved.read_bytes()).hexdigest()  # recorded in the runner summary


def test_approved_file_values_reach_the_governor_unchanged_C08(tmp_path: Path):
    """The baseline / floors / loss caps of an approved file are what the Governor gets (nothing is zeroed or scaled)."""
    approved = tmp_path / "approved.toml"
    approved.write_text(_approved_text(stop_loss_baseline_usd="77.5", total_stop_loss_usd="25.0", max_loss_usd_per_day="9.0"))
    g = load_live_limits(approved, state_dir=tmp_path).governor
    assert g.stop_loss_baseline_usd == 77.5 and g.total_stop_loss_usd == 25.0 and g.max_loss_usd_per_day == 9.0
    assert g.min_eoa_balance_wei == 500000000000000 and g.max_consecutive_failures == 3


@pytest.mark.parametrize("bad", ["1", '"yes"', '"true"', "2"])
def test_only_a_literal_boolean_true_approves_C01(tmp_path: Path, bad: str):
    p = tmp_path / "x.toml"
    p.write_text(_approved_text().replace("approved_by_user = true", f"approved_by_user = {bad}"))
    with pytest.raises(LimitsNotApproved):
        load_live_limits(p, state_dir=tmp_path)
    assert load_live_limits(p, state_dir=tmp_path, allow_unapproved=True).approved is False


@pytest.mark.parametrize(
    "sets,match",
    [
        ({"stop_loss_baseline_usd": "0.0"}, "stop_loss_baseline_usd"),
        ({"stop_loss_baseline_usd": "-5.0"}, "stop_loss_baseline_usd"),
        ({"stop_loss_baseline_usd": "inf"}, "stop_loss_baseline_usd"),
        ({"stop_loss_baseline_usd": "nan"}, "stop_loss_baseline_usd"),
        ({"min_eoa_balance_wei": "0"}, "min_eoa_balance_wei"),
        ({"max_loss_usd_per_day": "0.0"}, "max_loss_usd_per_day"),
        ({"max_loss_usd_per_day": "inf"}, "max_loss_usd_per_day"),
        ({"max_loss_usd_per_day": "nan"}, "max_loss_usd_per_day"),
        ({"total_stop_loss_usd": "0.0"}, "total_stop_loss_usd"),
        ({"total_stop_loss_usd": "-1.0"}, "total_stop_loss_usd"),
        ({"total_stop_loss_usd": "150.0"}, "total_stop_loss_usd must be <= stop_loss_baseline_usd"),
    ],
)
def test_an_approved_file_must_pass_the_strict_checks(tmp_path: Path, sets, match):
    p = tmp_path / "x.toml"
    p.write_text(_approved_text(**sets))
    with pytest.raises(LimitsError, match=match):
        load_live_limits(p, state_dir=tmp_path)
    # the same numbers are fine for analysis / drills (the placeholder itself carries a 0.0 baseline)
    load_live_limits(p, state_dir=tmp_path, allow_unapproved=True)


def test_total_stop_loss_equal_to_the_baseline_is_allowed(tmp_path: Path):
    p = tmp_path / "x.toml"
    p.write_text(_approved_text(total_stop_loss_usd="100.0"))
    load_live_limits(p, state_dir=tmp_path)


def test_usd_borrow_cap_must_be_finite_and_positive_in_an_approved_file(tmp_path: Path):
    import re

    base = DEFAULT_LIMITS_PATH.read_text(encoding="utf-8").replace("approved_by_user = false", "approved_by_user = true")
    base = re.sub(r"(?m)^stop_loss_baseline_usd = .*$", "stop_loss_baseline_usd = 100.0", base)
    base = re.sub(r"(?m)^max_borrow_wei_per_trade = .*$", "max_borrow_usd_per_trade = {v}", base)
    for v in ("0.0", "inf", "nan", "-3.0"):
        p = tmp_path / f"u{v}.toml"
        p.write_text(base.replace("{v}", v))
        with pytest.raises(LimitsError, match="max_borrow_usd_per_trade"):
            load_live_limits(p, state_dir=tmp_path, eth_usd=2700.0)
    ok = tmp_path / "ok.toml"
    ok.write_text(base.replace("{v}", "300.0"))
    load_live_limits(ok, state_dir=tmp_path, eth_usd=2700.0)


def test_missing_required_limit_is_an_error_not_a_default(tmp_path: Path):
    broken = tmp_path / "broken.toml"
    broken.write_text(
        DEFAULT_LIMITS_PATH.read_text(encoding="utf-8").replace("max_loss_usd_per_day = 20.0\n", "")
    )
    with pytest.raises(LimitsError, match="max_loss_usd_per_day"):
        load_live_limits(broken, state_dir=tmp_path, allow_unapproved=True)
    with pytest.raises(LimitsError):
        load_live_limits(tmp_path / "nope.toml", state_dir=tmp_path, allow_unapproved=True)
    unknown_asset = tmp_path / "u.toml"
    unknown_asset.write_text(
        DEFAULT_LIMITS_PATH.read_text(encoding="utf-8").replace("USDC = 50000000", "DOGE = 1")
    )
    with pytest.raises(LimitsError, match="DOGE"):
        load_live_limits(unknown_asset, state_dir=tmp_path, allow_unapproved=True)


# --------------------------------------------------------------------------- max_orders_total (canary / window)
def test_max_orders_total_absent_unless_configured(tmp_path: Path):
    d = Governor(make_cfg(tmp_path)).evaluate(Order(), "o")
    assert "max_orders_total" not in d.checks


def test_canary_allows_exactly_one_order_then_stops(tmp_path: Path):
    gov = Governor(make_cfg(tmp_path, max_orders_total=1))
    first = gov.evaluate(Order(), "a")
    assert first.allowed and first.checks["max_orders_total"] is True
    gov.reserve("a", 10**9, worst_loss_usd=0.1)
    gov.reserve("a", 10**9, worst_loss_usd=0.1)  # re-reserving the same id is not a new order
    assert gov.state.orders_total == 1
    gov.record_outcome("a", "success", 0.1, 10**9)  # settled orders still count against the budget
    second = gov.evaluate(Order(), "b")
    assert second.allowed is False and second.stop is True and second.checks["max_orders_total"] is False
    assert "ORDER_BUDGET_EXHAUSTED" in (second.stop_reason or "")


def test_window_budget_of_20_and_persistence_across_restart_and_day_rollover(tmp_path: Path, monkeypatch):
    cfg = make_cfg(tmp_path, max_orders_total=20, max_loss_usd_per_day=10**6)
    gov = Governor(cfg)
    for i in range(20):
        assert gov.evaluate(Order(gas_cost_usd=0.0), f"w{i}").allowed, i
        gov.reserve(f"w{i}", 10**9, worst_loss_usd=0.0)
        gov.record_outcome(f"w{i}", "success", 0.0, 10**9)
    assert gov.evaluate(Order(gas_cost_usd=0.0), "w20").allowed is False
    restarted = Governor(cfg)
    assert restarted.state.orders_total == 20 and restarted.evaluate(Order(gas_cost_usd=0.0), "w21").allowed is False
    monkeypatch.setattr(governor_module, "get_current_utc_date", lambda: restarted.state.current_day + timedelta(days=1))
    assert restarted.evaluate(Order(gas_cost_usd=0.0), "w22").allowed is False  # the budget is NOT a daily counter


def test_old_state_files_without_orders_total_load_as_zero():
    assert GovernorState.from_dict({"current_day": None}).orders_total == 0


# --------------------------------------------------------------------------- conservative limits file
CONSERVATIVE = DEFAULT_LIMITS_PATH.parent / "live_limits.conservative.toml"


def test_conservative_file_is_unapproved_and_refused_by_default(tmp_path: Path):
    text = CONSERVATIVE.read_text(encoding="utf-8")
    assert "approved_by_user = false" in text
    with pytest.raises(LimitsNotApproved):
        load_live_limits(CONSERVATIVE, state_dir=tmp_path, stage="canary", eth_usd=2700.0)


@pytest.mark.parametrize("stage,orders", [("canary", 1), ("window", 20)])
def test_conservative_numbers_and_usd_conversion(tmp_path: Path, stage: str, orders: int):
    lim = load_live_limits(CONSERVATIVE, state_dir=tmp_path, allow_unapproved=True, stage=stage, eth_usd=2700.0)
    g = lim.governor
    assert lim.approved is False and g.max_orders_total == orders
    assert g.max_loss_usd_per_day == 5.0 and g.max_consecutive_failures == 3 and g.total_stop_loss_usd == 20.0
    assert g.min_eoa_balance_wei == 500_000_000_000_000
    caps = g.max_borrow_wei_per_trade_by_asset
    assert caps[USDG_ADDR] == 100_000_000_000  # $100,000 at 1.0, 6 decimals
    assert caps[WETH_ADDR] == 37_037_037_037_037_037_037  # floor(100000 / 2700 x 1e18): rounded DOWN, never above $100,000
    assert caps[WETH_ADDR] * 2700 <= 100_000 * 10**18
    assert lim.plan.max_amount_in_by_asset == caps
    assert g.live_trading_env_flag is False and g.live_trading_config_flag is False


def test_weth_cap_tracks_the_eth_price(tmp_path: Path):
    lo = load_live_limits(CONSERVATIVE, state_dir=tmp_path, allow_unapproved=True, stage="window", eth_usd=1500.0)
    hi = load_live_limits(CONSERVATIVE, state_dir=tmp_path, allow_unapproved=True, stage="window", eth_usd=3000.0)
    assert lo.governor.max_borrow_wei_per_trade_by_asset[WETH_ADDR] == 2 * hi.governor.max_borrow_wei_per_trade_by_asset[WETH_ADDR]
    stable = load_live_limits(CONSERVATIVE, state_dir=tmp_path, allow_unapproved=True, stage="window", eth_usd=2700.0, stable_usd=0.5)
    assert stable.governor.max_borrow_wei_per_trade_by_asset[USDG_ADDR] == 200_000_000_000


def test_usd_cap_without_eth_price_and_stage_misuse_fail_closed(tmp_path: Path):
    with pytest.raises(LimitsError, match="eth_usd"):
        load_live_limits(CONSERVATIVE, state_dir=tmp_path, allow_unapproved=True, stage="canary")
    with pytest.raises(LimitsError, match="stage"):
        load_live_limits(CONSERVATIVE, state_dir=tmp_path, allow_unapproved=True, eth_usd=2700.0)
    with pytest.raises(LimitsError, match="stage"):
        load_live_limits(CONSERVATIVE, state_dir=tmp_path, allow_unapproved=True, stage="nope", eth_usd=2700.0)
    with pytest.raises(LimitsError, match="no \\[stages\\]"):
        load_live_limits(DEFAULT_LIMITS_PATH, state_dir=tmp_path, allow_unapproved=True, stage="canary")
    both = tmp_path / "both.toml"
    both.write_text(CONSERVATIVE.read_text(encoding="utf-8").replace(
        "max_borrow_usd_per_trade = 100000.0", "max_borrow_usd_per_trade = 100000.0\nmax_borrow_wei_per_trade = { USDG = 1 }"))
    with pytest.raises(LimitsError, match="exactly one"):
        load_live_limits(both, state_dir=tmp_path, allow_unapproved=True, stage="canary", eth_usd=2700.0)


def test_canary_governor_built_from_the_conservative_file_stops_after_one_order(tmp_path: Path):
    lim = load_live_limits(CONSERVATIVE, state_dir=tmp_path, allow_unapproved=True, stage="canary", eth_usd=2700.0,
                           live_trading_env_flag=True, live_trading_config_flag=True)
    gov = Governor(lim.governor)
    order = Order(flashloan_amount_wei=100_000_000_000, gas_cost_usd=0.05)
    assert gov.evaluate(order, "c1", eoa_balance_wei=10**16).allowed
    gov.reserve("c1", 10**12, worst_loss_usd=0.05)
    assert gov.evaluate(order, "c2", eoa_balance_wei=10**16).stop is True
    assert gov.evaluate(Order(flashloan_amount_wei=100_000_000_001, gas_cost_usd=0.0), "c3", eoa_balance_wei=10**16).checks["max_borrow_per_trade"] is False


# --------------------------------------------------------------------------- R20-LIVE-RUN: own reservation / release
def test_release_reservation_holds_the_lock_and_returns_the_order_budget(tmp_path: Path, monkeypatch):
    gov = Governor(make_cfg(tmp_path, max_orders_total=3))
    held = []
    real = gov._persist_state
    monkeypatch.setattr(gov, "_persist_state", lambda: (held.append(gov._lock._is_owned()), real())[1])
    gov.reserve("a", 10**9, worst_loss_usd=0.1)
    gov.reserve("b", 10**9, worst_loss_usd=0.1)
    assert gov.state.orders_total == 2
    held.clear()
    assert gov.release_reservation("a") is True
    assert held and all(held)
    assert gov.state.orders_total == 1 and gov.state.daily_gas_wei_reserved == 10**9 and "a" not in gov.state.pending_orders
    assert gov.release_reservation("a") is False and gov.state.orders_total == 1  # idempotent, never negative
    assert gov.state.daily_loss_usd == 0.0 and gov.state.consecutive_failures == 0  # not an outcome


def test_evaluate_does_not_count_an_orders_own_reservation_against_itself(tmp_path: Path):
    gov = Governor(make_cfg(
        tmp_path, max_loss_usd_per_day=0.5, max_orders_total=1, max_gas_wei_per_day=1_500_000_000, min_eoa_balance_wei=10**9,
    ))
    o = Order(gas_estimate_units=100, gas_price_wei=10_000_000)  # 1e9 wei
    bal = 2_500_000_000
    assert gov.evaluate(o, "mine", eoa_balance_wei=bal).allowed
    gov.reserve("mine", 10**9, worst_loss_usd=0.3)
    d = gov.evaluate(o, "mine", eoa_balance_wei=bal)  # the submitter's pre-charge re-evaluation
    assert d.allowed, d.reasons  # loss 0.3+0.3>0.5, orders 1+1>1, gas 1e9+1e9, balance would all trip if double counted
    # ...but ANOTHER order still sees it
    d2 = gov.evaluate(o, "other", eoa_balance_wei=bal)
    assert not d2.allowed
    assert {"max_orders_total", "max_loss_per_day", "max_gas_per_day", "eoa_balance_floor"} <= {k for k, v in d2.checks.items() if not v}


# --------------------------------------------------------------------------- R2 diagnosis: plan defaults
def test_plan_defaults_gas_700k_slack_25_blocks_3_seconds_in_the_loader_and_in_both_shipped_files(tmp_path: Path):
    import re

    conservative = DEFAULT_LIMITS_PATH.parent / "live_limits.conservative.toml"
    for path in (DEFAULT_LIMITS_PATH, conservative):
        p = load_live_limits(path, state_dir=tmp_path, allow_unapproved=True, eth_usd=2700.0, stage=("canary" if path != DEFAULT_LIMITS_PATH else None)).plan
        assert p.gas_limit_est == 700_000 and p.slack_blocks == 25 and p.slack_seconds == 3, path
    # a file that does not mention them gets the same defaults (the loader's own fallback, not the file's)
    text = re.sub(r"(?m)^(gas_limit_est|slack_blocks|slack_seconds)\s*=.*\n", "", DEFAULT_LIMITS_PATH.read_text(encoding="utf-8"))
    bare = tmp_path / "bare.toml"
    bare.write_text(text)
    q = load_live_limits(bare, state_dir=tmp_path, allow_unapproved=True).plan
    assert q.gas_limit_est == 700_000 and q.slack_blocks == 25 and q.slack_seconds == 3
