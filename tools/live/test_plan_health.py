"""R20-LIVE (A3) tests: tools.live.plan_health on the committed 60-order S4r sample."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.live import plan_health
from tools.live.governor import USDG_ADDR, WETH_ADDR
from tools.live.live_plan import LivePlanConfig, load_algebra_pools
from tools.live.verify_arbplan_calldata import verify_decode
import tools.rh_tax_probe_cache as tax_cache_mod
from datetime import datetime

SAMPLE = Path(plan_health.__file__).resolve().parent.parent / "fixtures" / "live" / "s4r_sample_orders.jsonl"


@pytest.fixture(scope="module")
def records():
    return plan_health.load_records(SAMPLE)


TAX_SAMPLE = SAMPLE.parent / "tax_cache_sample.json"
TAX_CACHE = tax_cache_mod.load_cache(TAX_SAMPLE)
# staleness-neutral view: evaluate the 2026-09-28 cache as of its own newest entry
TAX_NOW = max(datetime.fromisoformat(v["probed_at_utc"]) for v in TAX_CACHE["tax_results"].values()).timestamp()


def _cfg() -> LivePlanConfig:
    return LivePlanConfig(algebra_pools=load_algebra_pools(), tax_cache=TAX_CACHE, tax_ttl_seconds=7 * 24 * 3600)


def test_sample_is_real_s4r_shape(records):
    assert len(records) == 60
    assert all(r["arb_plan"] and r["arb_executor_v1_calldata"] for r in records)


def test_decode_reconciliation_matches_an_independent_loop(records):
    report = plan_health.analyze(records, gas_limit_ests=[1_000_000], cfg_base=_cfg(), unbounded_caps=True, tax_now_unix=TAX_NOW)
    ok = sum(1 for r in records if verify_decode(r)["decode_status"] == "OK")
    assert report["decode"]["ok"] == ok == 60 and report["decode"]["ok_rate"] == 1.0


def test_old_basis_share_matches_a_hand_computation(records):
    expected = 0
    for r in records:
        plan = r["arb_plan"]
        usd = 1.0 if plan["tokenQuote"].lower() == USDG_ADDR.lower() else r["eth_price_usd_used"]
        dec = 6 if plan["tokenQuote"].lower() == USDG_ADDR.lower() else 18
        expected += (int(plan["minProfit"]) / 10**dec * usd) < r["gas_cost_usd"]
    report = plan_health.analyze(records, gas_limit_ests=[1_000_000], cfg_base=_cfg(), unbounded_caps=True, tax_now_unix=TAX_NOW)
    assert report["old_basis"]["min_profit_below_gas_cost"] == expected
    assert report["old_basis"]["share"] == pytest.approx(expected / 60)
    assert expected > 0  # the very defect the new basis exists to fix


def test_shadow_slack_is_two_and_new_plans_use_the_configured_slack(records):
    report = plan_health.analyze(records, gas_limit_ests=[1_000_000], cfg_base=_cfg(), unbounded_caps=True, tax_now_unix=TAX_NOW)
    assert report["shadow_maxblock_slack_dist"] == {"2": 60}
    new = report["new_basis_by_gas_limit_est"]["1000000"]
    assert set(new["new_plan_maxblock_slack_dist"]) <= {"25"}


def test_reject_reasons_are_exhaustive_and_consistent(records):
    report = plan_health.analyze(records, gas_limit_ests=[1_000_000, 474_834], cfg_base=_cfg(), unbounded_caps=True, tax_now_unix=TAX_NOW)
    for body in report["new_basis_by_gas_limit_est"].values():
        assert body["plannable"] + sum(body["reject_reasons_first_failure"].values()) == 60
        assert body["plannable_ignoring_pool_type"] + sum(body["reject_reasons_ignoring_pool_type"].values()) == 60
        assert body["plannable_ignoring_pool_type"] >= body["plannable"]
        assert set(body["reject_reasons_ignoring_pool_type"]) <= {"PLAN_MIN_PROFIT_UNREACHABLE"}  # tax gate + pool types bypassed
    cheap, dear = (report["new_basis_by_gas_limit_est"][k] for k in ("474834", "1000000"))
    assert cheap["plannable_ignoring_pool_type"] >= dear["plannable_ignoring_pool_type"]  # less gas -> lower floor


def test_hooked_v4_is_the_dominant_pool_refusal_in_the_sample(records):
    report = plan_health.analyze(records, gas_limit_ests=[1_000_000], cfg_base=_cfg(), unbounded_caps=True, tax_now_unix=TAX_NOW)
    reasons = report["new_basis_by_gas_limit_est"]["1000000"]["reject_reasons_first_failure"]
    assert reasons.get("PLAN_POOL_TYPE_HOOKED_V4", 0) > 0


def test_applying_the_placeholder_caps_adds_amount_refusals(records):
    base = LivePlanConfig(
        algebra_pools=load_algebra_pools(), max_amount_in_by_asset={USDG_ADDR: 1, WETH_ADDR: 1}, tax_cache=TAX_CACHE
    )
    report = plan_health.analyze(records, gas_limit_ests=[1_000_000], cfg_base=base, unbounded_caps=False, tax_now_unix=TAX_NOW)
    reasons = report["new_basis_by_gas_limit_est"]["1000000"]["reject_reasons_first_failure"]
    assert reasons.get("PLAN_AMOUNT_EXCEEDS_CAP", 0) > 0
    assert report["new_basis_by_gas_limit_est"]["1000000"]["plannable"] == 0


def test_tax_gate_reasons_show_up_in_the_distribution(records):
    # no cache at all: every order that gets past the pool-type gate is PLAN_TAX_UNKNOWN
    none = LivePlanConfig(algebra_pools=load_algebra_pools())
    r0 = plan_health.analyze(records, gas_limit_ests=[1_000_000], cfg_base=none, unbounded_caps=True)
    reasons = r0["new_basis_by_gas_limit_est"]["1000000"]["reject_reasons_first_failure"]
    assert reasons.get("PLAN_TAX_UNKNOWN", 0) > 0 and r0["new_basis_by_gas_limit_est"]["1000000"]["plannable"] == 0
    # strict order-time staleness: the 2026-09-28 cache is days older than the 2026-10-01 orders
    strict = LivePlanConfig(algebra_pools=load_algebra_pools(), tax_cache=TAX_CACHE)
    r1 = plan_health.analyze(records, gas_limit_ests=[1_000_000], cfg_base=strict, unbounded_caps=True)
    assert r1["new_basis_by_gas_limit_est"]["1000000"]["reject_reasons_first_failure"].get("PLAN_TAX_STALE", 0) > 0


def test_cli_writes_json_and_prints_text(tmp_path: Path, capsys):
    out = tmp_path / "r.json"
    rc = plan_health.main(["--session-dir", str(SAMPLE), "--gas-limit-est", "1000000", "--json-out", str(out),
                           "--tax-cache", str(TAX_SAMPLE), "--tax-now", "cache-newest", "--tax-ttl", "604800"])
    assert rc == 0
    text = capsys.readouterr().out
    assert "decode reconciliation: OK 60/60" in text and "plannable" in text
    data = json.loads(out.read_text())
    assert data["n_orders"] == 60 and data["decode"]["ok"] == 60


def test_unpriced_quote_token_is_counted_not_crashing():
    rec = {
        "arb_executor_v1_calldata": "0x", "arb_plan": {"tokenQuote": "0x" + "55" * 20, "minProfit": 1, "maxBlockNumber": 5,
                                                       "tokenBase": WETH_ADDR},
        "detected_at_block": 3, "gas_cost_usd": 0.1,
    }
    report = plan_health.analyze([rec], gas_limit_ests=[1_000_000], cfg_base=_cfg(), unbounded_caps=True, tax_now_unix=TAX_NOW)
    assert report["old_basis"]["unpriced"] == 1
    assert report["new_basis_by_gas_limit_est"]["1000000"]["reject_reasons_first_failure"] == {"UNPRICED": 1}
