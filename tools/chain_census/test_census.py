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
    extract_incumbent_arbitrages,
    IncumbentTx,
)

attribute_opportunities = None  # removed in r3 (replaced by match_incumbents); legacy tests skipped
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
    USDC_ADDR,
    WETH_ADDR,
)
from tools.chain_census.state_rebuild import GenesisPoolRebuilder
analyze_filter_waterfall = build_segment_stats = generate_census_report = None  # removed in r3 report rewrite
from tools.chain_census.report import compute_linear_percentile
from tools.chain_census.universe import (
    compare_universe_with_registry,
    extract_universe_from_logs,
    parse_v2_pair_created,
    parse_v3_pool_created,
    parse_v4_initialize,
)
from tools.shadow.amm_state import PoolState
from tools.shadow.amm_math.v2_math import V2FeeResolution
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

# ---------------------------------------------------------------------------
# 3. Replay state maintenance and local_quote accuracy
# ---------------------------------------------------------------------------

@pytest.mark.skip(reason="DEPRECATED (r3: superseded by rh-engine record-all): tests deprecated state_rebuild/replay/crosscheck")
def test_replay_state_maintenance_and_quote_accuracy():
    from tools.chain_census.state_rebuild import GenesisPoolRebuilder
    pool_addr = make_keccak_addr("v2_pair")
    tok0 = WETH_ADDR
    tok1 = USDG_ADDR

    in_scope = {
        pool_addr: {"pool": pool_addr, "venue": "v2", "token0": tok0, "token1": tok1, "fee": 3000}
    }
    rebuilder = GenesisPoolRebuilder(in_scope)

    # Apply V2 Sync: reserve0 = 100 WETH, reserve1 = 250,000 USDG
    r0 = 100 * 10**18
    r1 = 250_000 * 10**6
    sync_topic = keccak.new(digest_bits=256).update(b"Sync(uint112,uint112)").hexdigest()
    sync_log = {
        "address": pool_addr,
        "topics": ["0x" + sync_topic],
        "data": "0x" + hex(r0)[2:].zfill(64) + hex(r1)[2:].zfill(64),
        "blockNumber": "0x200",
        "logIndex": "0x1",
    }
    rebuilder.apply_log(sync_log)

    st = rebuilder.states[pool_addr]
    assert st.reserve0 == r0
    assert st.reserve1 == r1

    # Cross-check quote directly using quote_leg_v2 from shadow
    amt_in = 1 * 10**18
    res = quote_leg_v2(
        reserve_in=r0,
        reserve_out=r1,
        amount_in=amt_in,
        fee=V2FeeResolution(ok=True, reason="OK", fee_numerator=3000, fee_denominator=1_000_000, source="census", verified=True)
    )
    assert res.ok
    assert res.amount_out > 0


# ---------------------------------------------------------------------------
# 4. Two-leg & Three-leg opportunity detection with exact pruning
# ---------------------------------------------------------------------------

@pytest.mark.skip(reason="DEPRECATED (r3: superseded by rh-engine record-all): tests deprecated state_rebuild/replay/crosscheck")
def test_two_leg_and_three_leg_detection():
    from tools.chain_census.state_rebuild import GenesisPoolRebuilder

    p1 = make_keccak_addr("pool1")
    p2 = make_keccak_addr("pool2")
    tokA = USDG_ADDR
    tokB = WETH_ADDR

    in_scope = {
        p1: {"pool": p1, "venue": "v2", "token0": tokA, "token1": tokB, "fee": 3000},
        p2: {"pool": p2, "venue": "v2", "token0": tokA, "token1": tokB, "fee": 3000},
    }
    rebuilder = GenesisPoolRebuilder(in_scope)

    # Pool 1 (cheap WETH): 1 WETH = 2000 USDG
    rebuilder.states[p1].reserve0 = 2_000_000 * 10**6
    rebuilder.states[p1].reserve1 = 1000 * 10**18
    # Pool 2 (expensive WETH): 1 WETH = 3000 USDG
    rebuilder.states[p2].reserve0 = 3_000_000 * 10**6
    rebuilder.states[p2].reserve1 = 1000 * 10**18

    replayer = CensusReplayer(
        in_scope_pools=in_scope,
        rebuilder=rebuilder,
        whitelist_pools={p1, p2},
        min_effective_excess_bps=3.0,
        max_spend_usd=100.0,
    )

    # Evaluate block 1000
    replayer.process_block(1000, {p1, p2})
    assert len(replayer.active_episodes) >= 1
    two_leg_opp = [e for e in replayer.active_episodes.values() if e.opportunity_type == "TWO_LEG"]
    assert len(two_leg_opp) >= 1
    assert two_leg_opp[0].peak_net_profit_usd is not None and two_leg_opp[0].peak_net_profit_usd > 0
    assert two_leg_opp[0].peak_excess_bps > 0

    # Advance block to 1001, then close in 1002
    replayer.process_block(1001, {p1, p2})
    # Rebalance prices in pool 2 so arbitrage vanishes
    rebuilder.states[p2].reserve0 = 2_000_000 * 10**6
    replayer.process_block(1002, {p1, p2})

    completed = replayer.finalize()
    assert len(completed) >= 1
    closed = completed[0]
    assert closed.open_block == 1000
    assert closed.close_block == 1001
    assert closed.duration_blocks == 2


@pytest.mark.skip(reason="DEPRECATED (r3: superseded by rh-engine record-all): tests deprecated state_rebuild/replay/crosscheck")
def test_exact_pruning_property():
    """Property test: whenever out1'(0) * out2'(0) <= 1, full grid search finds zero profit."""
    from tools.chain_census.replay import can_prune_two_leg
    from tools.shadow.local_quote import local_quote_two_leg

    # Create two V2 pools where prices are too close to overcome fees (30 bps on both sides)
    # Price ratio = 1.002, fee hurdle is ~1.006 -> marginal product <= 1.0
    tokA = USDG_ADDR
    tokB = WETH_ADDR
    meta1 = {"pool": "p1", "venue": "v2", "token0": tokA, "token1": tokB, "fee": 3000}
    meta2 = {"pool": "p2", "venue": "v2", "token0": tokA, "token1": tokB, "fee": 3000}

    st1 = PoolState(
        pool="p1", venue="v2", pair=(tokA, tokB), price=0.0, block_number=1, tx_hash="", log_index=0,
        updated_local_monotonic_ns=0, updated_wall_utc=0.0,
        reserve0=2_000_000 * 10**6, reserve1=1000 * 10**18, sqrt_price_x96=0, liquidity=0, tick=0
    )
    st2 = PoolState(
        pool="p2", venue="v2", pair=(tokA, tokB), price=0.0, block_number=1, tx_hash="", log_index=0,
        updated_local_monotonic_ns=0, updated_wall_utc=0.0,
        reserve0=2_004_000 * 10**6, reserve1=1000 * 10**18, sqrt_price_x96=0, liquidity=0, tick=0
    )

    # Pruning condition must be True
    pruned = can_prune_two_leg(meta1, st1, meta2, st2, tokA, tokB, tax_mid_bps=0, tax_in_bps=0)
    assert pruned is True

    # Property check: dense grid search over candidate sizes from 1 to 10,000 USDG
    for size_usdg in [1, 5, 10, 50, 100, 500, 1000, 5000, 10000]:
        amt_in = size_usdg * 10**6
        res, _ = local_quote_two_leg(
            tok_quote=tokA, tok_base=tokB, amount_in=amt_in,
            pool_meta_cheap=meta1, pool_meta_expensive=meta2,
            state_cheap=st1, state_expensive=st2,
            local_windows={}, tok_quote_decimals=6, direction=1
        )
        assert not res.ok or res.gross_profit_quote_units <= 0, (
            f"Pruning violated! Positive profit {res.gross_profit_quote_units} found for size {size_usdg}"
        )


@pytest.mark.skip(reason="DEPRECATED (r3: superseded by rh-engine record-all): tests deprecated state_rebuild/replay/crosscheck")
def test_v3_window_empty_ticks_causes_wrong_quote():
    """Mutation D-1 killer: empty tick window yields false profit on large swaps."""
    from tools.shadow.local_quote import quote_leg_v3_v4
    from tools.shadow.local_state import LocalTickWindow

    # 1. Authentic window: initialized ticks with limited liquidity between [-100, 100]
    auth_win = LocalTickWindow(
        ticks={-100: 10**15, 100: -10**15},
        min_observed_tick=-100,
        max_observed_tick=100,
        tick_spacing=10,
        fee_pips=500,
        initialized=True,
    )

    # 2. Mutant window: empty ticks dict assuming infinite liquidity across entire range
    mutant_win = LocalTickWindow(
        ticks={},
        min_observed_tick=-887272,
        max_observed_tick=887272,
        tick_spacing=10,
        fee_pips=500,
        initialized=True,
    )

    # Large swap that crosses beyond tick 100
    sqrt_p = 1 << 96
    tick = 0
    liq = 10**15
    amt_in = 100 * 10**18

    res_auth = quote_leg_v3_v4(sqrt_p, tick, liq, 500, 10, auth_win, zero_for_one=False, amount_in=amt_in)
    res_mutant = quote_leg_v3_v4(sqrt_p, tick, liq, 500, 10, mutant_win, zero_for_one=False, amount_in=amt_in)

    # Mutant fabricates output by assuming constant infinite liquidity!
    assert res_auth.amount_out != res_mutant.amount_out
    assert res_mutant.amount_out > res_auth.amount_out

    # Also assert CensusReplayer uses authentic window and strictly rejects empty tick mutant
    from tools.chain_census.replay import CensusReplayer
    from tools.chain_census.state_rebuild import GenesisPoolRebuilder
    p_addr = make_keccak_addr("p_v3_win")
    p_meta = {"pool": p_addr, "venue": "v3", "token0": "0xt0", "token1": "0xt1", "fee": 500, "tick_spacing": 10}
    rebuilder = GenesisPoolRebuilder({p_addr: p_meta})
    st = rebuilder.states[p_addr]
    st.sqrt_price_x96 = sqrt_p
    st.tick = tick
    st.liquidity = liq
    rebuilder.windows[p_addr] = auth_win

    replayer = CensusReplayer(
        in_scope_pools={p_addr: p_meta},
        rebuilder=rebuilder,
    )
    res_leg = replayer.quote_leg(p_meta, st, "0xt1", amt_in)
    assert res_leg.amount_out == res_auth.amount_out
    assert res_leg.amount_out != res_mutant.amount_out


@pytest.mark.skip(reason="DEPRECATED (r3: superseded by rh-engine record-all): tests deprecated state_rebuild/replay/crosscheck")
def test_valuation_non_weth_not_eth_price_and_no_default_18():
    """Mutation D-2 killer: non-WETH token uses authentic decimals (not 18) and null if unpriced."""
    from tools.chain_census.replay import CensusReplayer
    from tools.chain_census.state_rebuild import GenesisPoolRebuilder

    # Token with 6 decimals (e.g. USDC/USDG)
    replayer = CensusReplayer(
        in_scope_pools={},
        rebuilder=GenesisPoolRebuilder({}),
    )
    # Known decimals
    assert replayer.token_decimals[USDG_ADDR] == 6
    assert replayer.token_decimals[USDC_ADDR] == 6
    assert replayer.token_decimals[WETH_ADDR] == 18

    # Unknown token must NOT default to 18
    rand_tok = make_keccak_addr("rand_tok")
    assert rand_tok not in replayer.token_decimals

    # Price for unpriced token must be None, not ETH price
    assert replayer.token_prices_usd.get(rand_tok) is None


@pytest.mark.skip(reason="DEPRECATED (r3: superseded by rh-engine record-all): tests deprecated state_rebuild/replay/crosscheck")
def test_filters_independent_non_short_circuit():
    """Mutation D-6 killer: all 5 filters are evaluated independently (not short-circuited)."""
    from tools.chain_census.replay import ReplayOpportunity

    opp = ReplayOpportunity(
        block_number=100,
        opportunity_type="TWO_LEG",
        pools=["p1", "p2"],
        tokens=[USDG_ADDR, WETH_ADDR],
        direction=1,
        optimal_size_raw=1000,
        gross_profit_raw=10,
        gross_profit_usd=1.0,
        net_profit_usd=0.5,
        excess_bps=10.0,
        hit_max_spend=False,
        in_whitelist=False,     # Whitelist fails
        tax_covered=True,       # But tax covered is True!
        passed_persistence=False,# Persistence fails
        passed_min_excess=True, # Min excess passes
        is_hooked=False,
    )
    # Ensure attributes are preserved independently
    assert opp.in_whitelist is False
    assert opp.tax_covered is True
    assert opp.passed_persistence is False
    assert opp.passed_min_excess is True


# ---------------------------------------------------------------------------
# 5. Incumbent extraction & attribution matching
# ---------------------------------------------------------------------------

@pytest.mark.skip(reason="r3 rewrote report.py/attribution matching (new schema); covered by test_report_r3.py / test_attribution_r3.py")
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

    pool_meta = {
        pool1: {"token0": WETH_ADDR, "token1": USDG_ADDR, "venue": "V2"},
        pool2: {"token0": WETH_ADDR, "token1": USDG_ADDR, "venue": "V2"},
    }
    decimals = {WETH_ADDR: 18, USDG_ADDR: 18}
    prices = {WETH_ADDR: 1.0, USDG_ADDR: 1.0}

    incumbents = extract_incumbent_arbitrages(
        [log1, log2], pool_meta_map=pool_meta, token_decimals=decimals, token_prices=prices
    )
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

@pytest.mark.skip(reason="r3 rewrote report.py/attribution matching (new schema); covered by test_report_r3.py / test_attribution_r3.py")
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


@pytest.mark.skip(reason="DEPRECATED (r3: superseded by rh-engine record-all): tests deprecated state_rebuild/replay/crosscheck")
def test_v3_v4_replay_and_tax_deduction():
    # Test tax cache lookup
    dummy_tax_cache = {
        "slots": {WETH_ADDR: {"slot": 0}},
        "tax_results": {
            f"{WETH_ADDR}|pool|0x123": {"deficit_bps": 50},
        }
    }
    replayer = CensusReplayer(
        in_scope_pools={},
        rebuilder=GenesisPoolRebuilder({}),
        tax_cache=dummy_tax_cache,
    )
    assert replayer.is_tax_covered(WETH_ADDR) is True
    assert replayer.get_token_tax_bps(WETH_ADDR) == 0  # Canonical token has 0 bps tax

    dummy_token = make_keccak_addr("tax_token")
    dummy_tax_cache["tax_results"][f"{dummy_token}|pool|0x456"] = {"deficit_bps": 150}
    replayer_tax = CensusReplayer(
        in_scope_pools={},
        rebuilder=GenesisPoolRebuilder({}),
        tax_cache=dummy_tax_cache,
    )
    assert replayer_tax.get_token_tax_bps(dummy_token) == 150

@pytest.mark.skip(reason="DEPRECATED (r3: superseded by rh-engine record-all): tests deprecated state_rebuild/replay/crosscheck")
def test_triangular_arbitrage_end_to_end():
    from tools.chain_census.state_rebuild import GenesisPoolRebuilder

    tA = USDG_ADDR
    tB = WETH_ADDR
    tC = make_keccak_addr("token_third")

    p_ab = make_keccak_addr("pool_ab")
    p_bc = make_keccak_addr("pool_bc")
    p_ca = make_keccak_addr("pool_ca")

    in_scope = {
        p_ab: {"pool": p_ab, "venue": "v2", "token0": tA, "token1": tB, "fee": 3000},
        p_bc: {"pool": p_bc, "venue": "v2", "token0": tB, "token1": tC, "fee": 3000},
        p_ca: {"pool": p_ca, "venue": "v2", "token0": tC, "token1": tA, "fee": 3000},
    }
    rebuilder = GenesisPoolRebuilder(in_scope)

    # ab: 1 WETH = 2000 USDG (WETH cheap)
    rebuilder.states[p_ab].reserve0 = 2_000_000 * 10**6
    rebuilder.states[p_ab].reserve1 = 1000 * 10**18
    # bc: 1 WETH = 2000 TokenC
    rebuilder.states[p_bc].reserve0 = 1000 * 10**18
    rebuilder.states[p_bc].reserve1 = 2_000_000 * 10**18
    # ca: 1 TokenC = 2 USDG -> large disparity
    rebuilder.states[p_ca].reserve0 = 1_000_000 * 10**18
    rebuilder.states[p_ca].reserve1 = 2_000_000 * 10**6

    token_decimals = {tC: 18}
    replayer = CensusReplayer(
        in_scope_pools=in_scope,
        rebuilder=rebuilder,
        token_decimals=token_decimals,
        whitelist_pools={p_ab, p_bc, p_ca},
        max_spend_usd=50.0,
    )

    tri_opps = replayer.evaluate_three_leg(1000, [tA, tB, tC])
    assert len(tri_opps) >= 1
    assert tri_opps[0].opportunity_type == "THREE_LEG"
    assert tri_opps[0].net_profit_usd is not None and tri_opps[0].net_profit_usd > 0



# ---------------------------------------------------------------------------
# 7. State Rebuild & Correctness Gating Tests
# ---------------------------------------------------------------------------

def test_filter_in_scope_pools_and_unknown_fee_exclusion():
    from tools.chain_census.state_rebuild import filter_in_scope_pools

    tA = make_keccak_addr("tokA")
    tB = make_keccak_addr("tokB")
    tC = make_keccak_addr("tokC")
    tUnknown = make_keccak_addr("tokUnknown")

    universe = {
        "p1": {"pool": "p1", "token0": tA, "token1": tB, "venue": "v2", "fee": 3000},
        "p2": {"pool": "p2", "token0": tA, "token1": tB, "venue": "v3", "fee": 500},  # Shares pair (tA, tB) with p1 -> multi_pool
        "p3_ramses": {"pool": "p3_ramses", "token0": tA, "token1": tC, "venue": "ramses_v3", "fee": 100},  # Unknown fee fork -> excluded!
        "p4_nofee": {"pool": "p4_nofee", "token0": tA, "token1": tC, "venue": "v2", "fee": None},  # Fee None -> excluded!
        "p5_single": {"pool": "p5_single", "token0": tUnknown, "token1": tUnknown, "venue": "v2", "fee": 3000},
    }

    in_scope, stats = filter_in_scope_pools(universe, top_n_tokens={tA, tB}, max_top_n=2)
    assert stats["excluded_fee_unknown_count"] == 2
    assert "p3_ramses" in stats["excluded_fee_unknown"]
    assert "p4_nofee" in stats["excluded_fee_unknown"]

    assert "p1" in in_scope
    assert "p2" in in_scope
    assert "p5_single" not in in_scope  # Not multi-pool and not top-N


@pytest.mark.skip(reason="DEPRECATED (r3: superseded by rh-engine record-all): tests deprecated state_rebuild/replay/crosscheck")
def test_genesis_v3_rebuild_lifecycle():
    from tools.chain_census.state_rebuild import GenesisPoolRebuilder
    from tools.shadow.local_state import V3_MINT_TOPIC, V3_BURN_TOPIC

    pool = make_keccak_addr("v3_test_pool")
    t0 = USDG_ADDR
    t1 = WETH_ADDR
    in_scope = {
        pool: {"pool": pool, "token0": t0, "token1": t1, "venue": "v3", "fee": 500, "tick_spacing": 10}
    }
    rebuilder = GenesisPoolRebuilder(in_scope)

    # 1. Initialize event: sqrtPriceX96 = 2^96, tick = 0
    t_init = keccak.new(digest_bits=256).update(b"Initialize(uint160,int24)").hexdigest()
    log_init = {
        "address": pool,
        "topics": ["0x" + t_init],
        "data": "0x" + hex(1 << 96)[2:].zfill(64) + "00"*32,
        "blockNumber": "0x10",
        "logIndex": "0x1",
    }
    rebuilder.apply_log(log_init)
    win = rebuilder.windows[pool]
    assert win.initialized is True
    assert win.init_reason == "genesis_replay"
    assert win.sqrt_price_x96 == (1 << 96)
    assert win.tick == 0

    # 2. Mint event: tickLower = -100, tickUpper = 100, amount = 1,000,000
    log_mint = {
        "address": pool,
        "topics": [
            V3_MINT_TOPIC,
            "0x" + "00"*12 + make_keccak_addr("owner")[2:],
            "0x" + hex((-100) & ((1 << 256) - 1))[2:].zfill(64),
            "0x" + hex(100)[2:].zfill(64),
        ],
        "data": "0x" + "00"*32 + hex(1_000_000)[2:].zfill(64) + "00"*32 * 2,
        "blockNumber": "0x11",
        "logIndex": "0x2",
    }
    rebuilder.apply_log(log_mint)
    assert win.ticks[-100] == 1_000_000
    assert win.ticks[100] == -1_000_000

    # 3. Swap event: tick moves to 50, sqrtPrice = 2^96 * 1.01, liq = 1,000,000
    t_swap = keccak.new(digest_bits=256).update(b"Swap(address,address,int256,int256,uint160,uint128,int24)").hexdigest()
    new_sqrt = int((1 << 96) * 1.01)
    log_swap = {
        "address": pool,
        "topics": ["0x" + t_swap],
        "data": "0x" + "00"*32 + "00"*32 + hex(new_sqrt)[2:].zfill(64) + hex(1_000_000)[2:].zfill(64) + hex(50)[2:].zfill(64),
        "blockNumber": "0x12",
        "logIndex": "0x3",
    }
    rebuilder.apply_log(log_swap)
    st = rebuilder.states[pool]
    assert st.tick == 50
    assert st.sqrt_price_x96 == new_sqrt
    assert st.liquidity == 1_000_000


@pytest.mark.skip(reason="DEPRECATED (r3: superseded by rh-engine record-all): tests deprecated state_rebuild/replay/crosscheck")
def test_genesis_v4_rebuild_lifecycle():
    from tools.chain_census.state_rebuild import GenesisPoolRebuilder
    from tools.shadow.local_state import V4_MODIFY_LIQUIDITY_TOPIC

    pool_id = make_keccak_id("v4_pool_id")
    t0 = USDG_ADDR
    t1 = WETH_ADDR
    hook_addr = make_keccak_addr("my_hook")
    in_scope = {
        pool_id: {
            "pool": pool_id, "token0": t0, "token1": t1, "venue": "v4", "fee": 3000, "tick_spacing": 60, "hooks": hook_addr
        }
    }
    rebuilder = GenesisPoolRebuilder(in_scope)
    assert pool_id in rebuilder.hooked_pools

    # ModifyLiquidity
    delta = 500_000
    data_ml = (
        hex((-120) & ((1 << 256) - 1))[2:].zfill(64) +
        hex(120)[2:].zfill(64) +
        hex(delta)[2:].zfill(64) +
        "00"*32
    )
    log_ml = {
        "address": make_keccak_addr("pm"),
        "topics": [V4_MODIFY_LIQUIDITY_TOPIC, pool_id],
        "data": "0x" + data_ml,
        "blockNumber": "0x20",
        "logIndex": "0x1",
    }
    rebuilder.apply_log(log_ml)
    win = rebuilder.windows[pool_id]
    assert win.ticks[-120] == 500_000
    assert win.ticks[120] == -500_000


@pytest.mark.skip(reason="DEPRECATED (r3: superseded by rh-engine record-all): tests deprecated state_rebuild/replay/crosscheck")
def test_v2_backward_sync_search():
    from tools.chain_census.state_rebuild import GenesisPoolRebuilder

    pool = make_keccak_addr("v2_pool")
    in_scope = {
        pool: {"pool": pool, "token0": USDG_ADDR, "token1": WETH_ADDR, "venue": "v2", "fee": 3000}
    }
    rebuilder = GenesisPoolRebuilder(in_scope)

    t_sync = keccak.new(digest_bits=256).update(b"Sync(uint112,uint112)").hexdigest()
    pre_window_logs = [
        # Older Sync
        {
            "address": pool,
            "topics": ["0x" + t_sync],
            "data": "0x" + hex(10)[2:].zfill(64) + hex(20)[2:].zfill(64),
            "blockNumber": "0x05",
            "logIndex": "0x0",
        },
        # Latest Sync before window
        {
            "address": pool,
            "topics": ["0x" + t_sync],
            "data": "0x" + hex(100)[2:].zfill(64) + hex(200)[2:].zfill(64),
            "blockNumber": "0x09",
            "logIndex": "0x1",
        },
    ]

    rebuilder.find_v2_initial_sync(pre_window_logs)
    st = rebuilder.states[pool]
    assert st.reserve0 == 100
    assert st.reserve1 == 200


@pytest.mark.skip(reason="DEPRECATED (r3: superseded by rh-engine record-all): tests deprecated state_rebuild/replay/crosscheck")
def test_snapshot_gate_verification_pass_and_fail():
    from tools.chain_census.state_rebuild import GenesisPoolRebuilder, verify_against_snapshot

    p_v2 = make_keccak_addr("v2_pool")
    p_v3 = make_keccak_addr("v3_pool")

    in_scope = {
        p_v2: {"pool": p_v2, "token0": USDG_ADDR, "token1": WETH_ADDR, "venue": "v2", "fee": 3000},
        p_v3: {"pool": p_v3, "token0": USDG_ADDR, "token1": WETH_ADDR, "venue": "v3", "fee": 500, "tick_spacing": 10},
    }
    rebuilder = GenesisPoolRebuilder(in_scope)
    # Set V2 state
    rebuilder.states[p_v2].reserve0 = 1000
    rebuilder.states[p_v2].reserve1 = 2000

    # Set V3 state
    rebuilder.states[p_v3].sqrt_price_x96 = 1 << 96
    rebuilder.states[p_v3].tick = 0
    rebuilder.states[p_v3].liquidity = 500
    rebuilder.windows[p_v3].ticks = {-10: 500, 10: -500}

    # Pass case
    snap_good = {
        "pools": {
            p_v2: {"venue": "v2", "reserve0": 1000, "reserve1": 2000},
            p_v3: {"venue": "v3", "sqrt_price_x96": 1 << 96, "tick": 0, "liquidity": 500, "ticks": {"-10": 500, "10": -500}},
        }
    }
    verdict = verify_against_snapshot(rebuilder.states, rebuilder.windows, snap_good)
    assert verdict["venue_verdicts"]["v2"]["status"] == "VERIFIED"
    assert verdict["venue_verdicts"]["v3"]["status"] == "VERIFIED"
    assert verdict["failed_pools_count"] == 0

    # Fail case: V3 tick flipped/missing
    snap_bad = {
        "pools": {
            p_v3: {"venue": "v3", "sqrt_price_x96": 1 << 96, "tick": 0, "liquidity": 500, "ticks": {"-10": 500, "10": -999}},
        }
    }
    verdict_bad = verify_against_snapshot(rebuilder.states, rebuilder.windows, snap_bad)
    assert verdict_bad["venue_verdicts"]["v3"]["status"] == "STATE_UNVERIFIED"
    assert p_v3 in verdict_bad["failed_pools"]


@pytest.mark.skip(reason="DEPRECATED (r3: superseded by rh-engine record-all): tests deprecated state_rebuild/replay/crosscheck")
def test_crosscheck_degenerate_and_agreement():
    from tools.chain_census.crosscheck import crosscheck_orders

    p_cheap = make_keccak_addr("cheap_pool")
    p_exp = make_keccak_addr("exp_pool")
    universe = {
        p_cheap: {"token0": WETH_ADDR, "token1": USDG_ADDR, "venue": "v2", "fee": 3000},
        p_exp: {"token0": WETH_ADDR, "token1": USDG_ADDR, "venue": "v2", "fee": 3000},
    }

    # Case 1: n < 20 -> DEGENERATE
    orders_small = [
        {
            "order_id": f"ord_{i}",
            "detected_at_block": 100,
            "pool_cheap": p_cheap,
            "pool_expensive": p_exp,
            "direction": 0,
            "size_in_wei": 10**18,
            "est_net_profit_usd": 10.0,
        }
        for i in range(10)
    ]
    res_small = crosscheck_orders(orders_small, universe)
    assert res_small["is_degenerate"] is True
    assert res_small["status"] == "DEGENERATE"
    assert "DEGENERATE" in res_small["conclusion"]
    assert "10 < 20" in res_small["conclusion"]

    # Case 2: n >= 20 -> OK
    orders_large = [
        {
            "order_id": f"ord_{i}",
            "detected_at_block": 100,
            "pool_cheap": p_cheap,
            "pool_expensive": p_exp,
            "direction": 0,
            "size_in_wei": 10**18,
            "est_net_profit_usd": 10.0,
        }
        for i in range(25)
    ]
    res_large = crosscheck_orders(orders_large, universe)
    assert res_large["is_degenerate"] is False
    assert res_large["status"] == "OK"
    assert "status: OK" in res_large["conclusion"]


@pytest.mark.skip(reason="r3 rewrote report.py/attribution matching (new schema); covered by test_report_r3.py / test_attribution_r3.py")
def test_report_strict_r2_specifications():
    from tools.chain_census.report import generate_census_report, build_segment_stats

    # 1. Test missing fields not defaulted
    episodes_with_missing = [
        {"open_block": 100, "close_block": 105, "opportunity_type": "TWO_LEG"}, # duration and profit missing
        {"open_block": 106, "close_block": 110, "duration_blocks": 4, "peak_net_profit_usdg": 50.0, "opportunity_type": "TWO_LEG"},
    ]
    stats = build_segment_stats(episodes_with_missing)
    assert stats["missing_fields_count"] == 2
    assert stats["valid_duration_samples"] == 1
    assert stats["valid_profit_samples"] == 1
    assert stats["net_profit_stats"]["total_net_profit_usdg"] == 50.0

    # 2. Test unattributed episodes yield take_rate = null (None)
    assert stats["incumbent_stats"]["take_rate"] is None
    assert stats["incumbent_stats"]["taken_count"] is None

    # 3. Test from_block and to_block, unknown type, and n < 20 DEGENERATE
    episodes_diverse = [
        {
            "open_block": 1000,
            "close_block": 1010,
            "duration_blocks": 10,
            "peak_net_profit_usdg": 10.0,
            "opportunity_type": "FOUR_LEG", # Unknown type
            "in_whitelist": True,
            "tax_covered": True,
            "passed_persistence": True,
            "passed_min_excess": True,
        }
    ]
    report_json, report_md = generate_census_report(episodes_diverse)
    assert report_json["coverage"]["from_block"] == 1000
    assert report_json["coverage"]["to_block"] == 1010
    assert report_json["is_degenerate"] is True
    assert report_json["overall_status"] == "DEGENERATE"
    assert report_json["macro_summary"]["unknown_type_macro"] is not None
    assert report_json["macro_summary"]["unknown_type_macro"]["n_samples"] == 1
    assert "DEGENERATE" in report_md


# ---------------------------------------------------------------------------
# 7. Specialized Mutation Killing Tests (F-9 & Section D)
# ---------------------------------------------------------------------------

@pytest.mark.skip(reason="r3 rewrote report.py/attribution matching (new schema); covered by test_report_r3.py / test_attribution_r3.py")
def test_kill_mutation_degenerate_boundary_19_20_21_and_p90():
    from tools.chain_census.report import build_segment_stats, compute_linear_percentile

    # Kills mutation: n <= 20 threshold mutation
    s19 = [{"duration_blocks": 1, "peak_net_profit_usdg": 10.0} for _ in range(19)]
    res19 = build_segment_stats(s19)
    assert res19["is_degenerate"] is True
    assert res19["status"] == "DEGENERATE"

    s20 = [{"duration_blocks": 1, "peak_net_profit_usdg": 10.0} for _ in range(20)]
    res20 = build_segment_stats(s20)
    assert res20["is_degenerate"] is False
    assert res20["status"] == "VALID"

    s21 = [{"duration_blocks": 1, "peak_net_profit_usdg": 10.0} for _ in range(21)]
    res21 = build_segment_stats(s21)
    assert res21["is_degenerate"] is False
    assert res21["status"] == "VALID"

    # Linear percentile p90 calculation accuracy
    data = [float(i) for i in range(101)] # 0 to 100
    p90 = compute_linear_percentile(data, 90)
    assert p90 == pytest.approx(90.0, abs=1e-5)


def test_kill_mutation_collect_pagination_and_resume_done_marker(tmp_path: Path):
    from tools.chain_census.collect import collect_census_shards, RateLimiter

    # 1. Kills mutation: missing block curr = end + 2
    rpc = MockRpcClient(responses={
        "eth_getLogs:0x64-0x77": [], # 100-119
        "eth_getLogs:0x78-0x8b": [], # 120-139
        "eth_getLogs:0x8c-0x96": [], # 140-150
    })
    collect_census_shards(
        rpc_client=rpc,
        from_block=100,
        to_block=150,
        out_dir=tmp_path / "shards_contig",
        batch_blocks=20,
        shard_blocks=100,
        verbose=False,
    )
    # Check that requested ranges are strictly contiguous without any gap
    expected_calls = [
        ("0x64", "0x77"), # 100 to 119
        ("0x78", "0x8b"), # 120 to 139
        ("0x8c", "0x96"), # 140 to 150
    ]
    actual_calls = []
    for c in rpc.calls:
        p = c[1][0]
        actual_calls.append((p["fromBlock"], p["toBlock"]))
    assert actual_calls == expected_calls

    # 2. Kills mutation: resume ignores .done (only checks .jsonl.gz)
    shard_dir = tmp_path / "shards_done_test"
    shard_dir.mkdir(parents=True)
    fake_gz = shard_dir / "logs_100_199.jsonl.gz"
    with gzip.open(fake_gz, "wt", encoding="utf-8") as f:
        f.write(json.dumps({"test": 1}) + "\n")
    # Note: logs_100_199.done is deliberately NOT created (simulating partial crash)

    rpc2 = MockRpcClient(responses={
        "eth_getLogs:0x64-0x95": [],
        "eth_getLogs:0x96-0xc7": [],
    })
    summary = collect_census_shards(
        rpc_client=rpc2,
        from_block=100,
        to_block=199,
        out_dir=shard_dir,
        batch_blocks=50,
        shard_blocks=100,
        verbose=False,
    )
    # Since .done was missing, it must NOT skip the shard!
    assert summary["skipped_shards"] == 0
    assert len(rpc2.calls) > 0

    # 3. Kills mutation: rate limiter interval = 0
    import time
    limiter = RateLimiter(max_rps=20) # 0.05s interval
    t0 = time.monotonic()
    limiter.wait()
    limiter.wait()
    elapsed = time.monotonic() - t0
    assert elapsed >= 0.035, f"RateLimiter interval bypassed: elapsed={elapsed}"


def test_kill_mutation_attribution_cyclic_rules_and_decimals():
    from tools.chain_census.attribution import (
        extract_incumbent_arbitrages,
        parse_swap_leg,
    )

    pool1 = make_keccak_addr("p1")
    pool2 = make_keccak_addr("p2")
    invoker = make_keccak_addr("bot")
    tokA = make_keccak_addr("tokA")
    tokB = make_keccak_addr("tokB")
    tokC = make_keccak_addr("tokC")
    tokUSDC = make_keccak_addr("usdc")
    swap_topic = keccak.new(digest_bits=256).update(b"Swap(address,uint256,uint256,uint256,uint256,address)").hexdigest()

    meta_map = {
        pool1: {"token0": tokA, "token1": tokB, "venue": "V2"},
        pool2: {"token0": tokB, "token1": tokC, "venue": "V2"},
    }

    # 1. Kills mutation: Single swap counted as arbitrage
    meta_single = {pool1: {"token0": tokA, "token1": tokA, "venue": "V2"}}
    single_log = {
        "address": pool1,
        "topics": ["0x" + swap_topic, "0x" + "00"*12 + invoker[2:], "0x" + "00"*12 + pool2[2:]],
        "data": "0x" + hex(100)[2:].zfill(64) + "00"*32 + "00"*32 + hex(200)[2:].zfill(64),
        "transactionHash": "0xsingle",
        "blockNumber": 100,
        "transactionIndex": 0,
        "logIndex": 1,
    }
    assert len(extract_incumbent_arbitrages([single_log], pool_meta_map=meta_single)) == 0

    # 2. Kills mutation: Non-cyclic multi-hop counted (A -> B, but next is C -> D)
    meta_broken = {
        pool1: {"token0": tokA, "token1": tokB, "venue": "V2"},
        pool2: {"token0": tokC, "token1": tokA, "venue": "V2"},
    }
    log_broken1 = dict(single_log, transactionHash="0xbroken", logIndex=1)
    log_broken2 = {
        "address": pool2,
        "topics": ["0x" + swap_topic, "0x" + "00"*12 + pool1[2:], "0x" + "00"*12 + invoker[2:]],
        "data": "0x" + hex(100)[2:].zfill(64) + "00"*32 + "00"*32 + hex(120)[2:].zfill(64),
        "transactionHash": "0xbroken",
        "blockNumber": 100,
        "transactionIndex": 0,
        "logIndex": 2,
    }
    assert len(extract_incumbent_arbitrages([log_broken1, log_broken2], pool_meta_map=meta_broken)) == 0

    # 3. Kills mutation: Mixed tokens cycle counted (A -> B, B -> C, not returning to A)
    meta_mixed = {
        pool1: {"token0": tokA, "token1": tokB, "venue": "V2"},
        pool2: {"token0": tokB, "token1": tokC, "venue": "V2"},
    }
    log_mix1 = dict(single_log, transactionHash="0xmix", logIndex=1)
    log_mix2 = {
        "address": pool2,
        "topics": ["0x" + swap_topic, "0x" + "00"*12 + pool1[2:], "0x" + "00"*12 + invoker[2:]],
        "data": "0x" + hex(200)[2:].zfill(64) + "00"*32 + "00"*32 + hex(300)[2:].zfill(64),
        "transactionHash": "0xmix",
        "blockNumber": 100,
        "transactionIndex": 0,
        "logIndex": 2,
    }
    assert len(extract_incumbent_arbitrages([log_mix1, log_mix2], pool_meta_map=meta_mixed)) == 0

    # 4. Kills mutation: 6-decimal token profit divided by default 1e18
    p_usdc1 = make_keccak_addr("pusdc1")
    p_usdc2 = make_keccak_addr("pusdc2")
    meta_usdc = {
        p_usdc1: {"token0": tokUSDC, "token1": tokA, "venue": "V2"},
        p_usdc2: {"token0": tokUSDC, "token1": tokA, "venue": "V2"},
    }
    # Swap 1: in 100 USDC (100 * 10^6), out tokA
    # Swap 2: in tokA, out 110 USDC (110 * 10^6) -> Profit = 10 USDC
    l_u1 = {
        "address": p_usdc1,
        "topics": ["0x" + swap_topic, "0x" + "00"*12 + invoker[2:], "0x" + "00"*12 + p_usdc2[2:]],
        "data": "0x" + hex(100 * 10**6)[2:].zfill(64) + "00"*32 + "00"*32 + hex(50 * 10**18)[2:].zfill(64),
        "transactionHash": "0xusdc_arb",
        "blockNumber": 100,
        "transactionIndex": 0,
        "logIndex": 1,
    }
    l_u2 = {
        "address": p_usdc2,
        "topics": ["0x" + swap_topic, "0x" + "00"*12 + p_usdc1[2:], "0x" + "00"*12 + invoker[2:]],
        "data": "0x" + "00"*32 + hex(50 * 10**18)[2:].zfill(64) + hex(110 * 10**6)[2:].zfill(64) + "00"*32,
        "transactionHash": "0xusdc_arb",
        "blockNumber": 100,
        "transactionIndex": 0,
        "logIndex": 2,
    }
    incs = extract_incumbent_arbitrages(
        [l_u1, l_u2],
        pool_meta_map=meta_usdc,
        token_decimals={tokUSDC: 6, tokA: 18},
        token_prices={tokUSDC: 1.0, tokA: 2000.0},
    )
    assert len(incs) == 1
    assert incs[0].gross_profit_usd == pytest.approx(10.0, rel=1e-4)

    # 5. Kills mutation: V2 token0/token1 swapped in parse_swap_leg
    leg_v2 = parse_swap_leg(l_u1, pool_meta_map=meta_usdc)
    assert leg_v2["token_in"] == tokUSDC
    assert leg_v2["token_out"] == tokA
    assert leg_v2["amount_in"] == 100 * 10**6


@pytest.mark.skip(reason="r3 rewrote report.py/attribution matching (new schema); covered by test_report_r3.py / test_attribution_r3.py")
def test_kill_mutation_attribution_matching_lag0_and_repeat_and_overlap():
    from tools.chain_census.attribution import attribute_opportunities, IncumbentTx

    pA = make_keccak_addr("pool_match_A")
    pB = make_keccak_addr("pool_match_B")
    t0 = make_keccak_addr("tok0")
    t1 = make_keccak_addr("tok1")

    # 1. Kills mutation: Matching window start allows lag = 0 (same block)
    opp = {
        "episode_id": "EP_LAG",
        "opportunity_type": "TWO_LEG",
        "pools": [pA, pB],
        "tokens": [t0, t1],
        "open_block": 200,
        "close_block": 202,
    }
    inc_lag0 = IncumbentTx(
        tx_hash="0xlag0",
        block_number=200, # SAME BLOCK as open_block, lag=0
        transaction_index=0,
        invoker_from="0xbot",
        invoker_to="0xbot",
        swap_count=2,
        pools=[pA, pB],
        tokens=[t0, t1],
        cycle_token=t0,
        raw_profit=1000,
        gross_profit_usd=10.0,
        gross_profit_info={},
    )
    attr, summ = attribute_opportunities([opp], [inc_lag0])
    assert attr[0]["taken_by_incumbent"] is False
    assert summ["matched_episodes"] == 0

    # 2. Kills mutation: One-to-one exclusivity / duplicate attribution mutation
    opp1 = dict(opp, episode_id="EP1", open_block=200, close_block=205)
    opp2 = dict(opp, episode_id="EP2", open_block=201, close_block=205)
    inc_valid = IncumbentTx(
        tx_hash="0xvalid_inc",
        block_number=202, # Valid lag
        transaction_index=0,
        invoker_from="0xbot",
        invoker_to="0xbot",
        swap_count=2,
        pools=[pA, pB],
        tokens=[t0, t1],
        cycle_token=t0,
        raw_profit=1000,
        gross_profit_usd=10.0,
        gross_profit_info={},
    )
    attr_multi, summ_multi = attribute_opportunities([opp1, opp2], [inc_valid])
    assert attr_multi[0]["taken_by_incumbent"] is True
    assert attr_multi[1]["taken_by_incumbent"] is False # Must NOT be claimed twice!
    assert summ_multi["unique_incumbents_matched"] == 1

    # 3. Kills mutation: Overlap rule constantly True mutation
    pUnrelated1 = make_keccak_addr("unrelated_1")
    pUnrelated2 = make_keccak_addr("unrelated_2")
    inc_unrelated = IncumbentTx(
        tx_hash="0xunrelated",
        block_number=202,
        transaction_index=0,
        invoker_from="0xbot",
        invoker_to="0xbot",
        swap_count=2,
        pools=[pUnrelated1, pUnrelated2],
        tokens=[t0, t1],
        cycle_token=t0,
        raw_profit=1000,
        gross_profit_usd=10.0,
        gross_profit_info={},
    )
    attr_unrel, summ_unrel = attribute_opportunities([opp], [inc_unrelated])
    assert attr_unrel[0]["taken_by_incumbent"] is False
    assert summ_unrel["matched_episodes"] == 0


def test_kill_mutation_v4_hooks_slice_and_topics():
    from tools.chain_census.universe import extract_universe_from_logs
    from tools.chain_census.collect import CENSUS_TOPICS

    # 1. Kills mutation: topics cleared or missing
    assert len(CENSUS_TOPICS) == 12

    # 2. Kills mutation: V4 hooks slice wrong
    tok0 = "0x" + "01" * 20
    tok1 = "0x" + "02" * 20
    expected_hook = "0x9999999999999999999999999999999999999999"
    fee_hex = hex(3000)[2:].zfill(64)
    tick_spacing_hex = hex(60)[2:].zfill(64)
    hook_hex = "00" * 12 + expected_hook[2:]
    sqrt_price_hex = hex(1 << 96)[2:].zfill(64)
    tick_hex = "00" * 64

    # Compute valid poolId keccak(abi.encode(currency0, currency1, fee, tickSpacing, hooks))
    encoded = (
        bytes.fromhex("00"*12 + tok0[2:]) +
        bytes.fromhex("00"*12 + tok1[2:]) +
        bytes.fromhex(fee_hex) +
        bytes.fromhex(tick_spacing_hex) +
        bytes.fromhex(hook_hex)
    )
    k = keccak.new(digest_bits=256)
    k.update(encoded)
    pool_id = "0x" + k.hexdigest()

    init_topic = keccak.new(digest_bits=256).update(b"Initialize(bytes32,address,address,uint24,int24,address,uint160,int24)").hexdigest()
    log_v4 = {
        "address": "0x" + "44"*20,
        "topics": [
            "0x" + init_topic,
            pool_id,
            "0x" + "00"*12 + tok0[2:],
            "0x" + "00"*12 + tok1[2:],
        ],
        "data": "0x" + fee_hex + tick_spacing_hex + hook_hex + sqrt_price_hex + tick_hex,
        "blockNumber": 100,
        "transactionHash": "0xinit",
    }
    univ_pools, _ = extract_universe_from_logs([log_v4])
    assert pool_id.lower() in univ_pools
    assert univ_pools[pool_id.lower()]["hooks"].lower() == expected_hook.lower()




