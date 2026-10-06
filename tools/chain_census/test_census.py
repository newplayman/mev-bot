#!/usr/bin/env python3
"""
Unit and integration tests for tools/chain_census package.
Strictly offline: zero network, mock RPC, authentic math validation.
Covers:
1. Log collector pagination & resumable downloading.
2. Universe extraction from factory events & registry comparison.
3. Pool state replay correctness (reproducing local_quote output).
4. Two-leg & Three-leg cyclic arbitrage detection.
5. Incumbent transaction extraction & attribution matching.
6. DEGENERATE rule discipline (n < 20) & waterfall reporting.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any, Dict, List

import pytest
from Crypto.Hash import keccak

from tools.chain_census.attribution import (
    attribute_opportunities,
    extract_incumbent_arbitrages,
    IncumbentTx,
)
from tools.chain_census.collect import (
    CENSUS_TOPICS,
    collect_census_shards,
    fetch_logs_in_range,
    RateLimiter,
)
from tools.chain_census.replay import (
    ArbitrageEpisode,
    CensusReplayer,
    norm_token,
    replay_logs,
    ReplayPoolState,
    USDG_ADDR,
    WETH_ADDR,
)
from tools.chain_census.report import (
    analyze_filter_waterfall,
    build_segment_stats,
    compute_linear_percentile,
    generate_census_report,
)
from tools.chain_census.universe import (
    compare_universe_with_registry,
    extract_universe_from_logs,
    parse_v2_pair_created,
    parse_v3_pool_created,
    parse_v4_initialize,
)
from tools.shadow.local_quote import quote_leg_v2


def make_keccak_addr(name: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(name.encode("utf-8"))
    return "0x" + k.hexdigest()[-40:]


def make_keccak_id(name: str) -> str:
    k = keccak.new(digest_bits=256)
    k.update(name.encode("utf-8"))
    return "0x" + k.hexdigest()


class MockRpcClient:
    def __init__(self, responses: Optional[Dict[str, Any]] = None):
        self.calls: List[Tuple[str, List[Any]]] = []
        self.responses = responses or {}

    def call(self, method: str, params: List[Any]) -> Dict[str, Any]:
        self.calls.append((method, params))
        key = f"{method}:{params[0].get('fromBlock')}-{params[0].get('toBlock')}" if params else method
        if key in self.responses:
            return {"jsonrpc": "2.0", "id": len(self.calls), "result": self.responses[key]}
        return {"jsonrpc": "2.0", "id": len(self.calls), "result": []}


# ---------------------------------------------------------------------------
# 1. Collector pagination and resume tests
# ---------------------------------------------------------------------------

def test_collector_pagination_and_resume(tmp_path: Path):
    mock_logs = [
        {"blockNumber": "0x64", "transactionHash": "0xabc", "topics": ["0x111"]},
        {"blockNumber": "0x65", "transactionHash": "0xdef", "topics": ["0x222"]},
    ]
    rpc = MockRpcClient(responses={
        "eth_getLogs:0x64-0x95": mock_logs,
        "eth_getLogs:0x96-0xc7": [],
        "eth_getLogs:0xc8-0xf9": [],
        "eth_getLogs:0xfa-0xfa": [],
    })

    # First run: 100 to 250 with shard size 100, batch size 50
    summary = collect_census_shards(
        rpc_client=rpc,
        from_block=100,
        to_block=250,
        out_dir=tmp_path / "shards",
        batch_blocks=50,
        shard_blocks=100,
        verbose=False,
    )

    assert summary["total_blocks"] == 151
    assert summary["completed_shards"] == 2
    assert summary["skipped_shards"] == 0

    shard1_file = tmp_path / "shards" / "logs_100_199.jsonl.gz"
    shard1_done = tmp_path / "shards" / "logs_100_199.done"
    assert shard1_file.exists()
    assert shard1_done.exists()

    with gzip.open(shard1_file, "rt", encoding="utf-8") as gz:
        lines = [json.loads(line) for line in gz]
    assert len(lines) == len(mock_logs)

    # Second run: test resumable capability (shards already done must be skipped)
    calls_before = len(rpc.calls)
    summary2 = collect_census_shards(
        rpc_client=rpc,
        from_block=100,
        to_block=250,
        out_dir=tmp_path / "shards",
        batch_blocks=50,
        shard_blocks=100,
        verbose=False,
    )
    calls_after = len(rpc.calls)
    assert calls_before == calls_after  # No new RPC calls made!

def test_census_topics_content_and_keccak():
    """Validates that CENSUS_TOPICS contains all required events and keccak signatures match."""
    expected_signatures = {
        "Sync(uint112,uint112)",
        "Swap(address,uint256,uint256,uint256,uint256,address)",
        "Swap(address,address,int256,int256,uint160,uint128,int24)",
        "Swap(address,address,int256,int256,uint160,uint128,int24,uint128,uint128)",
        "Initialize(uint160,int24)",
        "Mint(address,address,int24,int24,uint128,uint256,uint256)",
        "Burn(address,int24,int24,uint128,uint256,uint256)",
        "Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)",
        "Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)",
        "ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)",
        "PairCreated(address,address,address,uint256)",
        "PoolCreated(address,address,uint24,int24,address)",
    }
    assert len(CENSUS_TOPICS) == len(expected_signatures)
    for sig in expected_signatures:
        k = keccak.new(digest_bits=256)
        k.update(sig.encode("utf-8"))
        topic = "0x" + k.hexdigest()
        assert topic in CENSUS_TOPICS, f"Missing topic for signature {sig}"


def test_collect_binary_search_on_limit_error():
    """Tests that a limit error on [100..109] triggers inclusive binary splitting and succeeds."""
    class SplitRpcClient:
        def __init__(self):
            self.calls = []

        def call(self, method: str, params: List[Any]) -> Dict[str, Any]:
            self.calls.append((method, params))
            start_b = int(params[0]["fromBlock"], 16)
            end_b = int(params[0]["toBlock"], 16)
            # Fail if query span > 5 blocks with limit error
            if end_b - start_b >= 5:
                raise RuntimeError("Query returned more than 10000 results limit exceeded")
            # Succeed on smaller spans
            return {"jsonrpc": "2.0", "result": [{"blockNumber": hex(start_b), "logIndex": "0x0"}]}

    client = SplitRpcClient()
    logs = fetch_logs_in_range(client, from_block=100, to_block=109, batch_blocks=10)
    # The span 100..109 is 10 blocks -> split into 100..104 (5 blocks -> span 5 >= 5 -> split again) and 105..109
    assert len(logs) > 0
    assert any(c[1][0]["fromBlock"] == "0x64" for c in client.calls)


def test_collect_single_block_limit_error_raises():
    """Tests that a single block still exceeding limit raises RuntimeError."""
    class FailRpcClient:
        def call(self, method: str, params: List[Any]) -> Dict[str, Any]:
            raise RuntimeError("query returned more than 10000 results limit")

    with pytest.raises(RuntimeError, match="exceeded RPC getLogs limit"):
        fetch_logs_in_range(FailRpcClient(), from_block=100, to_block=100, batch_blocks=1)


def test_collect_non_list_result_raises():
    """Tests that eth_getLogs returning non-list result raises RuntimeError rather than being treated as empty."""
    class MalformedRpcClient:
        def call(self, method: str, params: List[Any]) -> Dict[str, Any]:
            return {"jsonrpc": "2.0", "result": "not_a_list"}

    with pytest.raises(RuntimeError, match="not a list"):
        fetch_logs_in_range(MalformedRpcClient(), from_block=100, to_block=100, batch_blocks=1)


def test_collect_corrupt_gzip_re_downloads(tmp_path: Path):
    """Tests that corrupted gzip shard is detected and re-downloaded."""
    shard_file = tmp_path / "logs_100_199.jsonl.gz"
    done_file = tmp_path / "logs_100_199.done"
    # Write corrupt data
    with open(shard_file, "wb") as f:
        f.write(b"not a valid gzip stream")
    with open(done_file, "w") as f:
        json.dump({"log_count": 5}, f)

    rpc = MockRpcClient(responses={
        "eth_getLogs:0x64-0x95": [{"blockNumber": "0x64"}],
        "eth_getLogs:0x96-0xc7": [],
    })
    summary = collect_census_shards(
        rpc_client=rpc,
        from_block=100,
        to_block=199,
        out_dir=tmp_path,
        batch_blocks=50,
        shard_blocks=100,
        verbose=False,
    )
    assert summary["completed_shards"] == 1
    assert summary["skipped_shards"] == 0
    # Must now be a valid gzip
    with gzip.open(shard_file, "rt", encoding="utf-8") as gz:
        lines = [line for line in gz]
    assert len(lines) == 1


def test_rate_limiter_thread_safety():
    """Tests that RateLimiter works in concurrent threads."""
    import threading
    rl = RateLimiter(max_rps=100.0)
    errors = []

    def worker():
        try:
            for _ in range(5):
                rl.wait()
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors


def test_snapshot_gate_checks_head_block(tmp_path: Path):
    """Tests that take_onchain_snapshot rejects block < head - 100."""
    from tools.chain_census.collect import take_onchain_snapshot

    class SnapRpcClient:
        def call(self, method: str, params: List[Any]) -> Dict[str, Any]:
            if method == "eth_blockNumber":
                return {"result": hex(1000)}
            return {"result": "0x"}

    # Head is 1000, requesting block 800 (800 < 900) must raise
    with pytest.raises(RuntimeError, match="too far in the past"):
        take_onchain_snapshot(
            rpc_client=SnapRpcClient(),
            pools_meta={},
            block_number=800,
            out_file=tmp_path / "snap.json",
            head_block=1000,
        )


# ---------------------------------------------------------------------------
# 2. Universe extraction and comparison
# ---------------------------------------------------------------------------

def test_universe_extraction_and_comparison():
    tok0 = make_keccak_addr("tok0")
    tok1 = make_keccak_addr("tok1")
    pool_v2 = make_keccak_addr("pool_v2")
    pool_v3 = make_keccak_addr("pool_v3")
    factory_v2 = "0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f"  # Known in config/v2_fee_table.toml (30 bps)

    # 1. V2 PairCreated event
    t_v2_pair = keccak.new(digest_bits=256).update(b"PairCreated(address,address,address,uint256)").hexdigest()
    log_v2 = {
        "address": factory_v2,
        "topics": ["0x" + t_v2_pair, "0x" + "00"*12 + tok0[2:], "0x" + "00"*12 + tok1[2:]],
        "data": "0x" + "00"*12 + pool_v2[2:] + "00"*31 + "01",
        "blockNumber": "0x100",
    }

    # 2. V3 PoolCreated event
    t_v3_pool = keccak.new(digest_bits=256).update(b"PoolCreated(address,address,uint24,int24,address)").hexdigest()
    log_v3 = {
        "address": make_keccak_addr("factory_v3"),
        "topics": ["0x" + t_v3_pool, "0x" + "00"*12 + tok0[2:], "0x" + "00"*12 + tok1[2:], "0x000bb8"],
        "data": "0x" + "00"*31 + "3c" + "00"*12 + pool_v3[2:],
        "blockNumber": "0x101",
    }

    # 3. V4 Initialize event with authentic ABI and matching keccak(abi.encode(PoolKey)) == poolId
    from tools.chain_census.universe import compute_pool_id
    fee_v4 = 3000
    ts_v4 = 60
    hooks_v4 = "0x0000000000000000000000000000000000000000"
    pool_v4_id = compute_pool_id(tok0, tok1, fee_v4, ts_v4, hooks_v4)

    t_v4_init = keccak.new(digest_bits=256).update(b"Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)").hexdigest()
    # Data is 5 words: fee (word 0), tickSpacing (word 1), hooks (word 2), sqrtPriceX96 (word 3), tick (word 4)
    data_v4 = (
        hex(fee_v4)[2:].zfill(64) +
        (ts_v4.to_bytes(32, "big", signed=True)).hex() +
        "00"*12 + hooks_v4[2:] +
        hex(1 << 96)[2:].zfill(64) +
        "00"*32
    )
    log_v4 = {
        "address": make_keccak_addr("pool_manager"),
        "topics": [
            "0x" + t_v4_init,
            pool_v4_id,
            "0x" + "00"*12 + tok0[2:],
            "0x" + "00"*12 + tok1[2:],
        ],
        "data": "0x" + data_v4,
        "blockNumber": "0x102",
    }

    universe, stats = extract_universe_from_logs([log_v2, log_v3, log_v4])
    assert len(universe) == 3
    assert pool_v2 in universe
    assert pool_v3 in universe
    assert pool_v4_id in universe
    assert universe[pool_v2]["venue"] == "v2"
    assert universe[pool_v2]["fee"] == 3000  # Loaded from v2_fee_table for 0x8bceaa40
    assert universe[pool_v3]["venue"] == "v3"
    assert universe[pool_v4_id]["venue"] == "v4"

    # Compare with registry: V4_UNRESOLVED must not count as covered
    registry_data = {
        "pools": {
            pool_v2: {"status": "RESOLVED"},
            pool_v4_id: {"status": "V4_UNRESOLVED"},
        }
    }
    comparison = compare_universe_with_registry(universe, registry_data=registry_data)
    assert comparison["universe_total_pools"] == 3
    assert comparison["registry_covered_count"] == 1  # Only pool_v2 is covered, pool_v4_id is UNRESOLVED!
    assert comparison["uncovered_count"] == 2
    assert comparison["coverage_rate"] == round(1 / 3, 4)


def test_v4_initialize_mismatch_raises():
    """Tests that mismatched keccak(abi.encode(PoolKey)) != poolId raises ValueError."""
    tok0 = make_keccak_addr("tok0")
    tok1 = make_keccak_addr("tok1")
    t_v4_init = keccak.new(digest_bits=256).update(b"Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)").hexdigest()
    log_bad = {
        "address": make_keccak_addr("pool_manager"),
        "topics": ["0x" + t_v4_init, "0x" + "11"*32, "0x" + "00"*12 + tok0[2:], "0x" + "00"*12 + tok1[2:]],
        "data": "0x" + "00"*32 * 5,
        "blockNumber": "0x102",
    }
    with pytest.raises(ValueError, match="V4 Initialize PoolKey mismatch"):
        parse_v4_initialize(log_bad)


def test_missing_registry_raises():
    """Tests that a non-existent registry file raises FileNotFoundError instead of silently returning 0%."""
    with pytest.raises(FileNotFoundError):
        compare_universe_with_registry({}, registry_file=Path("/non/existent/path/registry.json"))


def test_numeric_shard_sorting(tmp_path: Path):
    """Tests that iter_logs_from_shards sorts numerically (e.g., 20 before 100)."""
    from tools.chain_census.universe import iter_logs_from_shards
    shards_dir = tmp_path / "shards"
    shards_dir.mkdir()

    # Create logs_100_199.jsonl and logs_20_49.jsonl
    f100 = shards_dir / "logs_100_199.jsonl"
    f20 = shards_dir / "logs_20_49.jsonl"
    with open(f100, "w") as f:
        f.write(json.dumps({"block": 100}) + "\n")
    with open(f20, "w") as f:
        f.write(json.dumps({"block": 20}) + "\n")

    logs = list(iter_logs_from_shards(shards_dir))
    assert len(logs) == 2
    assert logs[0]["block"] == 20
    assert logs[1]["block"] == 100


# ---------------------------------------------------------------------------
# 3. Replay state maintenance and local_quote accuracy
# ---------------------------------------------------------------------------

def test_replay_state_maintenance_and_quote_accuracy():
    replayer = CensusReplayer()

    pool_addr = make_keccak_addr("v2_pair")
    tok0 = WETH_ADDR
    tok1 = USDG_ADDR

    # Pre-register pool
    replayer.pools[pool_addr] = ReplayPoolState(
        pool=pool_addr, venue="v2", token0=tok0, token1=tok1, fee=3000
    )

    # Apply V2 Sync: reserve0 = 100 WETH, reserve1 = 250,000 USDG
    r0 = 100 * 10**18
    r1 = 250_000 * 10**6
    sync_topic = keccak.new(digest_bits=256).update(b"Sync(uint112,uint112)").hexdigest()
    sync_log = {
        "address": pool_addr,
        "topics": ["0x" + sync_topic],
        "data": "0x" + hex(r0)[2:].zfill(64) + hex(r1)[2:].zfill(64),
        "blockNumber": "0x200",
    }
    replayer.process_log(sync_log, 0x200)

    st = replayer.pools[pool_addr]
    assert st.reserve0 == r0
    assert st.reserve1 == r1

    # Quote leg: swap 1 WETH for USDG
    amt_in = 1 * 10**18
    res = replayer.quote_pool_leg(st, tok0, amt_in)
    assert res.ok

    # Cross-check directly against quote_leg_v2 from shadow
    from tools.shadow.amm_math.v2_math import V2FeeResolution
    direct_res = quote_leg_v2(
        reserve_in=r0,
        reserve_out=r1,
        amount_in=amt_in,
        fee=V2FeeResolution(ok=True, reason="OK", fee_numerator=3000, fee_denominator=1_000_000, source="census", verified=True)
    )
    assert direct_res.ok
    assert res.amount_out == direct_res.amount_out


# ---------------------------------------------------------------------------
# 4. Two-leg & Three-leg opportunity detection
# ---------------------------------------------------------------------------

def test_two_leg_and_three_leg_detection():
    replayer = CensusReplayer(eth_price_usdg=2500.0)

    p1 = make_keccak_addr("pool1")
    p2 = make_keccak_addr("pool2")
    p3 = make_keccak_addr("pool3")
    tokA = USDG_ADDR
    tokB = WETH_ADDR
    tokC = make_keccak_addr("tokenC")

    # Create 2 pools for tokA/tokB with large price discrepancy:
    # Pool 1 (cheap WETH): 1 WETH = 2000 USDG
    replayer.pools[p1] = ReplayPoolState(
        pool=p1, venue="v2", token0=tokA, token1=tokB, fee=3000,
        reserve0=2_000_000 * 10**6, reserve1=1000 * 10**18
    )
    # Pool 2 (expensive WETH): 1 WETH = 3000 USDG
    replayer.pools[p2] = ReplayPoolState(
        pool=p2, venue="v2", token0=tokA, token1=tokB, fee=3000,
        reserve0=3_000_000 * 10**6, reserve1=1000 * 10**18
    )
    pair_ab = tuple(sorted([tokA, tokB]))
    replayer.pairs_to_pools[pair_ab].add(p1)
    replayer.pairs_to_pools[pair_ab].add(p2)

    # Evaluate block 1000
    replayer.evaluate_block_opportunities(1000)
    assert len(replayer.active_episodes) >= 1
    two_leg_opp = [e for e in replayer.active_episodes.values() if e.opportunity_type == "TWO_LEG"]
    assert len(two_leg_opp) >= 1
    assert two_leg_opp[0].peak_net_profit_usdg > 0
    assert two_leg_opp[0].peak_excess_bps > 0

    # Advance block to 1001, then close in 1002
    replayer.evaluate_block_opportunities(1001)
    # Rebalance prices in pool 2 so arbitrage vanishes
    replayer.pools[p2].reserve0 = 2_000_000 * 10**6
    replayer.evaluate_block_opportunities(1002)

    assert len(replayer.completed_episodes) >= 1
    closed = replayer.completed_episodes[0]
    assert closed.open_block == 1000
    assert closed.close_block == 1001
    assert closed.duration_blocks == 2


# ---------------------------------------------------------------------------
# 5. Incumbent extraction & attribution matching
# ---------------------------------------------------------------------------

def test_attribution_matching():
    pool1 = make_keccak_addr("arb_pool1")
    pool2 = make_keccak_addr("arb_pool2")
    invoker = make_keccak_addr("bot_contract")
    tx_hash = make_keccak_id("tx_arb_1")

    # Create 2 V2 swap logs in the same tx (cyclic arbitrage)
    swap_topic = keccak.new(digest_bits=256).update(b"Swap(address,uint256,uint256,uint256,uint256,address)").hexdigest()
    # Swap 1: in token0 (100), out token1 (200)
    log1 = {
        "address": pool1,
        "topics": ["0x" + swap_topic, "0x" + "00"*12 + invoker[2:], "0x" + "00"*12 + pool2[2:]],
        "data": "0x" + hex(100 * 10**18)[2:].zfill(64) + "00"*32 + "00"*32 + hex(200 * 10**18)[2:].zfill(64),
        "transactionHash": tx_hash,
        "blockNumber": "0x300",
        "transactionIndex": "0x0",
        "logIndex": "0x1",
    }
    # Swap 2: in token1 (200), out token0 (110) -> gross profit = 10 token0
    log2 = {
        "address": pool2,
        "topics": ["0x" + swap_topic, "0x" + "00"*12 + pool1[2:], "0x" + "00"*12 + invoker[2:]],
        "data": "0x" + "00"*32 + hex(200 * 10**18)[2:].zfill(64) + hex(110 * 10**18)[2:].zfill(64) + "00"*32,
        "transactionHash": tx_hash,
        "blockNumber": "0x300",
        "transactionIndex": "0x0",
        "logIndex": "0x2",
    }

    incumbents = extract_incumbent_arbitrages([log1, log2])
    assert len(incumbents) == 1
    inc = incumbents[0]
    assert inc.tx_hash == tx_hash
    assert inc.invoker == invoker
    assert inc.gross_profit == pytest.approx(10.0, rel=1e-4)

    # Attribute against simulated opportunity
    episodes = [{
        "episode_id": "OPP_1",
        "opportunity_type": "TWO_LEG",
        "pools": [pool1, pool2],
        "tokens": [WETH_ADDR, USDG_ADDR],
        "open_block": 0x2fe,
        "close_block": 0x300,
        "peak_excess_bps": 50.0,
        "peak_net_profit_usdg": 15.0,
        "in_whitelist": True,
        "tax_covered": True,
        "passed_persistence": True,
        "passed_min_excess": True,
    }]

    attributed, summary = attribute_opportunities(episodes, incumbents)
    assert len(attributed) == 1
    assert attributed[0]["taken_by_incumbent"] is True
    assert attributed[0]["incumbent_tx_hash"] == tx_hash
    assert attributed[0]["incumbent_lag_blocks"] == (0x300 - 0x2fe)
    assert summary["matched_episodes"] == 1
    assert summary["overall_take_rate"] == 1.0


# ---------------------------------------------------------------------------
# 6. DEGENERATE rule and report generation
# ---------------------------------------------------------------------------

def test_degenerate_rule_and_waterfall():
    # 1. Test percentile helper
    data = [10.0, 20.0, 30.0, 40.0, 50.0]
    assert compute_linear_percentile(data, 50) == 30.0
    assert compute_linear_percentile([], 50) is None

    # 2. Test degenerate marking when n < 20
    small_sample = [
        {"duration_blocks": 2, "peak_net_profit_usdg": 5.0, "taken_by_incumbent": True}
        for _ in range(10)
    ]
    stats_small = build_segment_stats(small_sample)
    assert stats_small["n_samples"] == 10
    assert stats_small["is_degenerate"] is True
    assert stats_small["status"] == "DEGENERATE"
    assert "n_samples=10 < 20" in stats_small["degenerate_reason"]

    # Valid segment when n >= 20
    large_sample = [
        {"duration_blocks": 3, "peak_net_profit_usdg": 8.0, "taken_by_incumbent": False}
        for _ in range(25)
    ]
    stats_large = build_segment_stats(large_sample)
    assert stats_large["n_samples"] == 25
    assert stats_large["is_degenerate"] is False
    assert stats_large["status"] == "VALID"
    assert stats_large["degenerate_reason"] is None

    # 3. Test waterfall filter analysis
    test_eps = [
        {"peak_net_profit_usdg": 10.0, "in_whitelist": True, "tax_covered": True, "passed_persistence": True, "passed_min_excess": True},
        {"peak_net_profit_usdg": 20.0, "in_whitelist": False, "tax_covered": True, "passed_persistence": True, "passed_min_excess": True},
        {"peak_net_profit_usdg": 15.0, "in_whitelist": True, "tax_covered": False, "passed_persistence": True, "passed_min_excess": True},
    ]
    wf = analyze_filter_waterfall(test_eps)
    assert wf["total_population"]["count"] == 3
    assert wf["total_population"]["profit_usdg"] == 45.0
    assert wf["filter_drops"]["dropped_by_whitelist"]["count"] == 1
    assert wf["filter_drops"]["dropped_by_whitelist"]["missed_profit_usdg"] == 20.0
    assert wf["live_executable_survivors"]["count"] == 1
    assert wf["live_executable_survivors"]["retained_profit_usdg"] == 10.0

    # 4. Generate report
    report_json, report_md = generate_census_report(test_eps, attribution_summary={"matched_episodes": 1, "total_episodes": 3, "overall_take_percentage": "33.33%"})
    assert "schema_version" in report_json
    assert "# Robinhood 链全链套利机会普查 P1 离线量化报告" in report_md
    assert "DEGENERATE" in report_md


def test_v3_v4_replay_and_tax_deduction():
    # Test tax cache lookup
    dummy_tax_cache = {
        "slots": {WETH_ADDR: {"slot": 0}},
        "tax_results": {
            f"{WETH_ADDR}|pool|0x123": {"deficit_bps": 50},
        }
    }
    replayer = CensusReplayer(tax_cache_data=dummy_tax_cache)
    assert replayer.is_tax_covered(WETH_ADDR) is True
    assert replayer.get_token_tax_bps(WETH_ADDR) == 0  # Canonical token has 0 bps tax

    dummy_token = make_keccak_addr("tax_token")
    dummy_tax_cache["tax_results"][f"{dummy_token}|pool|0x456"] = {"deficit_bps": 150}
    replayer_tax = CensusReplayer(tax_cache_data=dummy_tax_cache)
    assert replayer_tax.get_token_tax_bps(dummy_token) == 150

    # Test V3 pool state replay and quoting
    v3_pool = make_keccak_addr("v3_pair")
    replayer.pools[v3_pool] = ReplayPoolState(
        pool=v3_pool, venue="v3", token0=USDG_ADDR, token1=WETH_ADDR, fee=500, tick_spacing=10
    )
    v3_swap_topic = keccak.new(digest_bits=256).update(b"Swap(address,address,int256,int256,uint160,uint128,int24)").hexdigest()
    # sqrtPriceX96 for ~2500 USDG/ETH, liquidity = 1e20
    sqrt_p = 3961408125713216879677197516800  # ~2^96
    liq = 100 * 10**18
    tick = 0
    log_v3_swap = {
        "address": v3_pool,
        "topics": ["0x" + v3_swap_topic],
        "data": "0x" + "00"*32 + "00"*32 + hex(sqrt_p)[2:].zfill(64) + hex(liq)[2:].zfill(64) + "00"*32,
        "blockNumber": "0x400",
    }
    replayer.process_log(log_v3_swap, 0x400)
    st = replayer.pools[v3_pool]
    assert st.sqrt_price_x96 == sqrt_p
    assert st.liquidity == liq

    # Quote leg on V3 pool
    q_res = replayer.quote_pool_leg(st, USDG_ADDR, 100 * 10**6)
    assert q_res.ok
    assert q_res.amount_out > 0


def test_triangular_arbitrage_end_to_end():
    replayer = CensusReplayer(top_n_tri_tokens=10, eth_price_usdg=2500.0)
    tA = USDG_ADDR
    tB = WETH_ADDR
    tC = make_keccak_addr("token_third")

    p_ab = make_keccak_addr("pool_ab")
    p_bc = make_keccak_addr("pool_bc")
    p_ca = make_keccak_addr("pool_ca")

    # Cycle: USDG -> WETH -> TokenC -> USDG
    # ab: 1 WETH = 2000 USDG (WETH is cheap)
    replayer.pools[p_ab] = ReplayPoolState(
        pool=p_ab, venue="v2", token0=tA, token1=tB, fee=3000,
        reserve0=2_000_000 * 10**6, reserve1=1000 * 10**18
    )
    # bc: 1 WETH = 2000 TokenC
    replayer.pools[p_bc] = ReplayPoolState(
        pool=p_bc, venue="v2", token0=tB, token1=tC, fee=3000,
        reserve0=1000 * 10**18, reserve1=2_000_000 * 10**18
    )
    # ca: 1 TokenC = 2 USDG -> 2000 TokenC = 4000 USDG! (Huge profit)
    replayer.pools[p_ca] = ReplayPoolState(
        pool=p_ca, venue="v2", token0=tC, token1=tA, fee=3000,
        reserve0=1_000_000 * 10**18, reserve1=2_000_000 * 10**6
    )

    replayer.token_activity[tA] = 100
    replayer.token_activity[tB] = 100
    replayer.token_activity[tC] = 100

    tri_opps = replayer._search_three_leg_opportunities([tA, tB, tC])
    assert len(tri_opps) >= 1
    assert tri_opps[0]["type"] == "THREE_LEG"
    assert tri_opps[0]["net_profit_usdg"] > 0

