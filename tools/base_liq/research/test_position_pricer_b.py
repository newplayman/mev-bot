"""Offline tests for G3b sized quote cache (position_pricer_b). No network access.

Real data used (all captured by the G3b run, see fixtures/):
- g3b_state_52501915.json: raw eth_call returns at the observer block for 5 watchlist positions.
- g3b_quote_rpc_log.json: every raw return of the live quote_pair run for market 0x0068a564
  (eth_getCode bytecode truncated to 66 chars, original length kept in result_len).
- g3b_sized_quote_cache.jsonl: the cache rows the live run wrote.
- positions_liq.head5.jsonl / collateral_registry.head5.jsonl / route_quotes.head5.jsonl: observer,
  registry and market-level route rows from earlier runs.
Hand-written numbers appear only in arithmetic identities of economics()/reprice() (labelled synthetic).
"""
from __future__ import annotations

import copy
import inspect
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    from research import opportunity_generator as og
    from research import position_pricer_a as pa
    from research import position_pricer_b as pb
    from research.route_quote_producer import QuoteProducer
    from research.schema_validation import observer_issues, read_validated_jsonl, route_quote_issues
except ImportError:
    import opportunity_generator as og
    import position_pricer_a as pa
    import position_pricer_b as pb
    from route_quote_producer import QuoteProducer
    from schema_validation import observer_issues, read_validated_jsonl, route_quote_issues

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
USDS_MARKET = "0x0068a56453f6b3f0a184bc17aab1b21eaa53cd817b7c4bd36dbf396e34b271b0"
USDS_BORROWER = "0x75123c3589039b8e7bf65ff8011d2410173feb33"
USDC = "0x833589fcd6edb6e08f4c7c32d4f71b54bda02913"
USDS_SLIP_POOL_1 = "0xa441378a1cb4df371535296e539a1e0def6924e4"  # also the best pool in route_quotes.head5


def _jsonl(name: str) -> list[dict]:
    return [json.loads(line) for line in (FIXTURE_DIR / name).read_text(encoding="utf-8").splitlines() if line.strip()]


STATE = json.loads((FIXTURE_DIR / "g3b_state_52501915.json").read_text(encoding="utf-8"))
REPLAY_LOG = json.loads((FIXTURE_DIR / "g3b_quote_rpc_log.json").read_text(encoding="utf-8"))["log"]
CACHE_ROWS = _jsonl("g3b_sized_quote_cache.jsonl")
OBSERVER_ROWS = read_validated_jsonl(FIXTURE_DIR / "positions_liq.head5.jsonl", observer_issues)
REGISTRY_ROWS = _jsonl("collateral_registry.head5.jsonl")
ROUTE_ROWS = _jsonl("route_quotes.head5.jsonl")


def _observer(market_id: str, borrower: str) -> dict:
    row = next(r for r in OBSERVER_ROWS if r["market_id"] == market_id and r["borrower"] == borrower)
    # Real observer rows are all b0_censored=True and opportunity_generator skips censored rows.
    # The join test lifts the flag on a copy only; the fixture file is untouched.
    return {**copy.deepcopy(row), "b0_censored": False}


def _registry(market_id: str, s0_allowed: bool = True) -> dict:
    row = copy.deepcopy(next(r for r in REGISTRY_ROWS if r["market_id"] == market_id))
    row["s0_shadow_allowed"] = s0_allowed
    return row


def _market_level_route(market_id: str) -> dict:
    return copy.deepcopy(next(r for r in ROUTE_ROWS if r["market_id"] == market_id and "borrower" not in r))


def _synthetic_quoted_row() -> dict:
    """Synthetic row for reprice() arithmetic identities only (not market data)."""
    return {"quote_status": "quoted", "sizing_mode": "full_repay", "oracle_price_used": str(10**36),
            "seized_assets_raw": "1000", "collateral_raw": "5000", "quote_out_1x_raw": "1010",
            "quote_out_2x_raw": "2000", "repaid_assets_raw": "900", "loan_token_usd": 1.0,
            "loan_token_decimals": 6}


class PositionPricerBTest(unittest.TestCase):
    def test_state_block_matches_observer_block_and_timestamp(self) -> None:
        self.assertTrue(STATE["block_matches_observer"])
        self.assertEqual(STATE["state_block"], 52501915)
        self.assertEqual(STATE["state_timestamp"], 1791793177)
        self.assertEqual(len(STATE["positions"]), len(OBSERVER_ROWS))

    def test_sizing_recomputes_from_stored_raw_state(self) -> None:
        checked = 0
        for pos in STATE["positions"]:
            market = pos["market"]
            result = pb.size_position(market["market_raw"], market["params"], market["rate_raw"],
                                      pos["position_raw"], market["price_raw"], STATE["state_timestamp"])
            self.assertEqual(result["status"], pos["status"])
            if pos["status"] == "liquidatable":
                for key in ("seized_assets", "repaid_assets", "repaid_shares", "sizing_mode", "lif"):
                    self.assertEqual(result[key], pos[key], key)
            checked += 1
        self.assertEqual(checked, 5)

    def test_sizing_invariants_and_dust_finding(self) -> None:
        for pos in STATE["positions"]:
            self.assertEqual(pos["status"], "liquidatable")
            self.assertLessEqual(pos["seized_assets"], pos["collateral_raw"])
            if pos["sizing_mode"] == "full_repay":
                self.assertEqual(pos["repaid_shares"], pos["borrow_shares"])
            else:
                # Seize-all-collateral: the full-repay seize would exceed collateral.
                self.assertEqual(pos["seized_assets"], pos["collateral_raw"])
        # Finding recorded by the live run: every watchlist position is dust / bad debt at this block.
        self.assertEqual({p["sizing_mode"] for p in STATE["positions"]}, {"seize_all_collateral"})
        self.assertTrue(all(p["collateral_raw"] <= 10**12 for p in STATE["positions"]))

    def test_registry_hints_hash_to_their_market_ids(self) -> None:
        hints = pb._load_hints(FIXTURE_DIR / "collateral_registry.head5.jsonl")
        self.assertEqual(len(hints), len(REGISTRY_ROWS))

    def test_replayed_quote_pair_reproduces_live_cache_row(self) -> None:
        cache = CACHE_ROWS[0]
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            rpc = pb.ReplayRpc(REPLAY_LOG)
            producer = QuoteProducer(rpc, runtime_dir=tmp_path, registry_out=tmp_path / "r.json",
                                     quotes_out=tmp_path / "q.jsonl", pool_cache_path=tmp_path / "absent.json",
                                     pool_ttl_s=10**12)
            producer.current_block_number = STATE["state_block"]
            producer.current_block_tag = STATE["state_tag"]
            self.assertEqual(producer.get_pool("slip", cache["market_params"]["collateral_token"], USDC, 1,
                                               STATE["state_tag"]), USDS_SLIP_POOL_1)
            q1 = pb.quote_sized(producer, cache["market_params"], USDS_MARKET, int(cache["amount_in_raw"]))
            q2 = pb.quote_sized(producer, cache["market_params"], USDS_MARKET, 2 * int(cache["amount_in_raw"]))
        self.assertEqual(q1["quote_status"], cache["quote_status"])
        self.assertEqual(q2["quote_status"], cache["quote_2x_status"])
        self.assertEqual(q1["quote_status"], "no_route_quote")

    def test_quote_positions_offline_reproduces_cache_row(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            rpc = pb.ReplayRpc(REPLAY_LOG)
            producer = QuoteProducer(rpc, runtime_dir=tmp_path, registry_out=tmp_path / "r.json",
                                     quotes_out=tmp_path / "q.jsonl", pool_cache_path=tmp_path / "pc.json",
                                     pool_ttl_s=10**12)
            producer.current_block_number = STATE["state_block"]
            producer.current_block_tag = STATE["state_tag"]
            symbols = pb._load_registry_symbols(FIXTURE_DIR / "collateral_registry.head5.jsonl")
            out = tmp_path / "cache.jsonl"
            pb._write_jsonl(out, [], mode="w")
            result = pb.quote_positions(producer, rpc, STATE, symbols, {USDS_MARKET}, out,
                                        tmp_path / "pc.json", tmp_path / "log.json")
            rows = _jsonl_path(out)
        self.assertEqual(result["counts"]["written"], 1)
        self.assertEqual(result["counts"]["filtered_by_only_market"], 4)
        row = rows[0]
        for key in ("market_id", "borrower", "quote_status", "amount_in_raw", "quote_out_1x_raw",
                    "quote_out_2x_raw", "quote_2x_status", "repaid_assets_raw", "sizing_mode", "loan_token_usd",
                    "est_profit_usd", "route_depth_usd", "repay_usd"):
            self.assertEqual(row[key], CACHE_ROWS[0][key], key)

    def test_replay_fails_loudly_on_unrecorded_call(self) -> None:
        rpc = pb.ReplayRpc([])
        with self.assertRaises(AssertionError):
            rpc.request("eth_call", [{"to": "0x" + "11" * 20, "data": "0x"}, "latest"])

    def test_budget_and_endpoint_guards_send_nothing(self) -> None:
        rpc = pb.BudgetedRpc(pb.ENDPOINT, max_requests=5)
        rpc.seq = 5  # already at the cap: must refuse before any socket is opened
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("network used")):
            with self.assertRaises(pb.BudgetExhausted):
                rpc.request("eth_chainId", [])
        with self.assertRaises(ValueError):
            pb.BudgetedRpc("https://example.invalid", max_requests=5)
        with self.assertRaises(ValueError):
            pb.BudgetedRpc(pb.ENDPOINT, max_requests=pb.MAX_REQUESTS + 1)

    def test_economics_depth_rule_and_profit_sign(self) -> None:
        # Synthetic amounts: arithmetic identities of the depth rule only.
        econ = pb.economics(1000, 2000, 900, 1.0, 6)
        self.assertEqual(econ["depth_basis"], "2x")
        self.assertAlmostEqual(econ["route_depth_usd"], 2000 / 1e6)
        self.assertAlmostEqual(econ["est_profit_usd_signed"], 100 / 1e6)
        self.assertEqual(pb.economics(1000, 1900, 900, 1.0, 6)["depth_basis"], "1x")  # 5% slippage
        self.assertEqual(pb.economics(1000, 1995, 900, 1.0, 6)["depth_basis"], "2x")  # 0.25% slippage
        none_2x = pb.economics(1000, None, 900, 1.0, 6)
        self.assertEqual(none_2x["depth_basis"], "1x")
        self.assertIsNone(none_2x["slippage_2x_pct"])
        self.assertLess(pb.economics(800, None, 900, 1.0, 6)["est_profit_usd_signed"], 0)

    def test_loan_usd_from_quote(self) -> None:
        # 1 EURC (6 decimals) quoted at 1.08 USDC (6 decimals) -> 1.08 USD per EURC.
        self.assertAlmostEqual(pb.loan_usd_from_quote(1_080_000, 10**6, 6), 1.08)
        # 1 WETH (18 decimals) quoted at 2500 USDC (6 decimals) -> 2500 USD per WETH.
        self.assertAlmostEqual(pb.loan_usd_from_quote(2_500_000_000, 10**18, 18), 2500.0)

    def test_reprice_identity_at_same_price(self) -> None:
        row = _synthetic_quoted_row()
        out = pb.reprice(row, 10**36)
        self.assertTrue(out["repriced"])
        self.assertEqual(out["reprice_status"], "ok")
        self.assertEqual(out["seized_assets_raw"], "1000")
        self.assertEqual(out["quote_out_1x_raw"], "1010")
        self.assertAlmostEqual(out["est_profit_usd_signed"], 110 / 1e6)

    def test_reprice_scales_seized_and_quotes_inversely_with_price(self) -> None:
        out = pb.reprice(_synthetic_quoted_row(), 2 * 10**36)
        self.assertEqual(out["seized_assets_raw"], "500")  # seized ~ 1/price
        self.assertEqual(out["quote_out_1x_raw"], "505")
        self.assertEqual(out["quote_out_2x_raw"], "1000")
        self.assertEqual(out["repaid_assets_raw"], "900")  # repaid does not depend on price
        self.assertIsNone(out["est_profit_usd"])  # 505 < 900 repaid: negative, not an opportunity
        self.assertLess(out["est_profit_usd_signed"], 0)

    def test_reprice_flags_seize_cap_and_unsupported_rows(self) -> None:
        capped = pb.reprice(_synthetic_quoted_row(), 10**35)  # seized 10000 > collateral 5000
        self.assertEqual(capped["reprice_status"], "seize_cap_binds_at_new_price")
        self.assertIsNone(capped["seized_assets_raw"])
        seize_all = {**_synthetic_quoted_row(), "sizing_mode": "seize_all_collateral"}
        self.assertEqual(pb.reprice(seize_all, 10**36)["reprice_status"], "unsupported_sizing_or_no_route")
        self.assertEqual(pb.reprice(CACHE_ROWS[0], 10**36)["reprice_status"], "unsupported_sizing_or_no_route")

    def test_reprice_is_pure_and_rejects_bad_price(self) -> None:
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("network used")), \
                mock.patch("socket.socket", side_effect=AssertionError("network used")):
            self.assertEqual(pb.reprice(_synthetic_quoted_row(), 3 * 10**36)["reprice_status"], "ok")
        self.assertEqual(list(inspect.signature(pb.reprice).parameters), ["row", "new_oracle_price"])
        for bad in (0, -1, 1.5, True):
            with self.assertRaises(ValueError):
                pb.reprice(_synthetic_quoted_row(), bad)

    def test_cache_rows_pass_route_quote_schema(self) -> None:
        for row in CACHE_ROWS:
            self.assertEqual(route_quote_issues(row), [])

    def test_generator_emits_template_from_route_quote_for_real_observer_row(self) -> None:
        # Positive join test. The cache row for this position has no route (dust), so the route comes from
        # the real market-level quote in route_quotes.head5.jsonl (same market, quote_block == head_block).
        observer = _observer(USDS_MARKET, USDS_BORROWER)
        registry = {"markets": [_registry(USDS_MARKET, s0_allowed=True)]}
        rows, counts = og.build_templates([observer], [_market_level_route(USDS_MARKET)], registry, 2)
        self.assertGreaterEqual(counts["emitted"], 1)
        self.assertGreaterEqual(len(rows), 1)
        self.assertTrue(rows[0]["s0_eligible"])
        self.assertTrue(rows[0]["template_only"])
        self.assertFalse(rows[0]["s1_eligible"])  # registry is still review_status pending

    def test_generator_refuses_real_cache_row_without_route(self) -> None:
        observer = _observer(USDS_MARKET, USDS_BORROWER)
        registry = {"markets": [_registry(USDS_MARKET, s0_allowed=True)]}
        # Real cache row: no route. Stale-age gate relaxed so only the route check decides.
        rows, counts = og.build_templates([observer], [copy.deepcopy(CACHE_ROWS[0])], registry, 10**9)
        self.assertEqual(rows, [])
        self.assertEqual(counts["filtered"], 1)

    def test_generator_oracle_gate_null_is_unknown_known_bad_is_filtered(self) -> None:
        observer = _observer(USDS_MARKET, USDS_BORROWER)
        route = _market_level_route(USDS_MARKET)
        null_oracle = {"markets": [_registry(USDS_MARKET, s0_allowed=True)]}  # oracle_type null
        self.assertIsNone(null_oracle["markets"][0]["collateral_policy"]["oracle_type"])
        self.assertGreaterEqual(og.build_templates([observer], [route], null_oracle, 2)[1]["emitted"], 1)
        bad = _registry(USDS_MARKET, s0_allowed=True)
        bad["collateral_policy"]["oracle_type"] = "uniswap_twap"  # known, not an allowed oracle type
        rows, counts = og.build_templates([observer], [route], {"markets": [bad]}, 2)
        self.assertEqual(rows, [])
        self.assertEqual(counts["filtered"], 1)

    def test_generator_respects_s0_gate(self) -> None:
        observer = _observer(USDS_MARKET, USDS_BORROWER)
        registry = {"markets": [_registry(USDS_MARKET, s0_allowed=False)]}
        rows, counts = og.build_templates([observer], [_market_level_route(USDS_MARKET)], registry, 2)
        self.assertEqual(rows, [])
        self.assertEqual(counts["filtered"], 1)


def _jsonl_path(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


if __name__ == "__main__":
    unittest.main()


class C2StateReadErrorCacheTests(unittest.TestCase):
    """c2 fix: states containing RPC read failures are never cached (a transient error would skip the position forever)."""

    def test_read_error_states_flagged(self):
        self.assertTrue(pb.state_has_read_errors({"positions": [{"status": "healthy"}, {"status": "market_unreadable"}]}))
        self.assertTrue(pb.state_has_read_errors({"positions": [{"status": "position_unreadable"}]}))

    def test_clean_states_not_flagged(self):
        self.assertFalse(pb.state_has_read_errors({"positions": [{"status": "liquidatable"}, {"status": "no_debt"}]}))
        self.assertFalse(pb.state_has_read_errors(None))
        self.assertFalse(pb.state_has_read_errors({}))
