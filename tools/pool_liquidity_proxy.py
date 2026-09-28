#!/usr/bin/env python3
"""
tools/pool_liquidity_proxy.py: R14-LIQRANK -- USD-notional trading-volume
proxy for pools, computed incrementally from raw_capture segments.

Motivation (see reviewer's R14-LIQRANK brief): ranking radar candidates by
peak_excess_bps alone lets the queue fill up with mispricings on starved /
near-dead pools (V4 "garbage" pools with a handful of dust-sized swaps ever
recorded) -- e.g. the resident radar's first cold-start run reported 167
quoted candidates at net_positive_count=0, and an independent V4-full-
coverage tail re-run showed 1,976 already-quoted tail episodes at
net_positive_count=0 (median net_profit_usdg=-25.06, 1,975/1,976 a
uniswap_v4-uniswap_v4 pair). A cheap, zero-RPC liquidity proxy -- USD
trading volume actually observed for a pool in the raw capture -- lets the
radar filter those out BEFORE spending CU on a doomed quote.

This module deliberately does NOT modify tools/radar_full_scanner.py (a
separate task owns that file for this same milestone window) -- every
decode/pricing building block that already exists there is imported, never
copy-pasted-and-diverged:
  - normalize_token_addr, parse_pool_price_from_log, decode_v4_swap_log
  - WETH_ADDR / USDG_ADDR / USDC_ADDR / POOL_WETH_USDG

radar_full_scanner.py has no importable function for decoding a Swap
event's traded *amounts* (as opposed to its *price* -- parse_pool_price_from_log
only returns a price ratio). decode_v3_swap_amounts()/decode_v2_swap_amounts()
below fill that gap, using the exact same byte-offset layout constants
parse_pool_price_from_log() already uses for the same event topics (verified
against that function's source, not guessed):
  - V3 Swap: amount0 at data[0:64], amount1 at data[64:128] (same offsets
    parse_pool_price_from_log uses for sqrtPriceX96 at data[128:192]).
  - V2 Swap (legacy 4-field ABI): amount0In/amount1In/amount0Out/amount1Out
    at data[0:64]/[64:128]/[128:192]/[192:256] -- identical offsets to
    parse_pool_price_from_log's V2-Swap-legacy-fallback branch.
  - V4 Swap: reuses decode_v4_swap_log() directly (already returns signed
    amount0/amount1).

USD pricing rule (matches radar_full_scanner.estimate_v2_leg_usd_depth()'s
existing, already-reviewed convention -- reused for consistency, not
reinvented): a swap's USD notional is priced from whichever leg is USDG or
USDC (1 USD/unit, 6 decimals, no eth_price dependency) in preference to a
WETH leg (18 decimals, converted via the same-block WETH/USDG main-pool
price). A swap where NEITHER leg is USDG/USDC/WETH is UNPRICED -- counted
separately (pool_unpriced_swap_count), never guessed at a fabricated price.

"Same-block WETH/USDG price" operational definition: the LAST OBSERVED
WETH/USDG (POOL_WETH_USDG) tick at or before the current log, tracked while
scanning chronologically-sorted segments. This mirrors scan_episodes()'s own
"last known price" compromise for its pool_prices dict (radar_full_scanner.py
has no per-block-indexed price lookup either) -- not a new, stricter
assumption invented here. eth_price = raw_ratio * 10**12, the exact same
WETH(18dec)-USDG(6dec) decimal-correction constant
radar_full_scanner.py's execute_precision_quotes() uses (`eth_price =
((sqrt_p ** 2) / (2 ** 192)) * 10**12`), since parse_pool_price_from_log()
already returns that same raw (sqrt_p/2**96)**2 ratio for the
(WETH_ADDR, USDG_ADDR) pair. FALLBACK_ETH_PRICE (2750.0) is reused
verbatim from radar_full_scanner.py's own fallback literal for the case no
WETH/USDG tick has been observed yet at all (e.g. cold start on a segment
window with no WETH/USDG activity).

State persistence: a single JSON file (see STATE_SCHEMA_VERSION) holding
per-pool cumulative usd_volume/swap_count/unpriced_swap_count, the last
known eth_price, and a processed-segments cursor
({rel_or_abs_path: {sha256, size}}) so repeated calls (e.g. from a resident
hourly runner) never double-count an already-applied segment file. This is
intentionally a SEPARATE state file from rh_radar_hourly.py's own episode
cursor (data/rh_radar_cursor.json) -- stored beside it by convention -- so
the two incremental processes can be inspected/reset independently.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.segment_io import (
    compute_uncompressed_sha256,
    iter_segment_files,
    normalized_segment_key,
    open_segment_text,
)
from tools.radar_full_scanner import (  # import only -- radar_full_scanner.py is frozen
    DEFAULT_RAW_DIR,
    REGISTRY_FILE,
    normalize_token_addr,
    decode_v4_swap_log,
    parse_pool_price_from_log,
    WETH_ADDR,
    USDG_ADDR,
    USDC_ADDR,
    POOL_WETH_USDG,
)

STATE_SCHEMA_VERSION = "ats-pool-liquidity-proxy/1.0"
DEFAULT_STATE_FILE = ROOT / "data" / "rh_radar_liquidity_state.json"

# Same fallback literal radar_full_scanner.py uses when no WETH/USDG tick is
# available (see module docstring).
FALLBACK_ETH_PRICE = 2750.0

V4_SWAP_TOPIC = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"
V3_SWAP_TOPICS = (
    "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67",
    "0x19b47279256b2a23a1665c810c8d55a1758940ee09377d4f8d26497a3577dc83",
)
V2_SWAP_TOPIC = "0xd78ad95fa46c994b6551d0da85fc275fe613ce37657fb8d5e3d130840159d822"

PAIR_WETH_USDG = (min(WETH_ADDR, USDG_ADDR), max(WETH_ADDR, USDG_ADDR))


def decode_v3_swap_amounts(log: Dict[str, Any]) -> Optional[Tuple[int, int]]:
    """int256 amount0, int256 amount1 -- same byte offsets
    parse_pool_price_from_log() uses for this event's sqrtPriceX96 field
    (data[128:192]), i.e. amount0 at data[0:64], amount1 at data[64:128]."""
    data_hex = log.get("data", "")
    if data_hex.startswith("0x"):
        data_hex = data_hex[2:]
    if len(data_hex) < 128:
        return None
    a0 = int.from_bytes(bytes.fromhex(data_hex[0:64]), "big", signed=True)
    a1 = int.from_bytes(bytes.fromhex(data_hex[64:128]), "big", signed=True)
    return a0, a1


def decode_v2_swap_amounts(log: Dict[str, Any]) -> Optional[Tuple[int, int]]:
    """uint256 amount0In, amount1In, amount0Out, amount1Out -- same byte
    offsets parse_pool_price_from_log()'s V2-Swap-legacy-fallback branch
    uses. Returns (trade_amount0, trade_amount1), each the nonzero side of
    the pair (one of In/Out is always 0 for a given token in a single-hop
    V2 swap)."""
    data_hex = log.get("data", "")
    if data_hex.startswith("0x"):
        data_hex = data_hex[2:]
    if len(data_hex) < 256:
        return None
    a0_in = int(data_hex[0:64], 16)
    a1_in = int(data_hex[64:128], 16)
    a0_out = int(data_hex[128:192], 16)
    a1_out = int(data_hex[192:256], 16)
    return max(a0_in, a0_out), max(a1_in, a1_out)


def swap_leg_usd_volume(
    norm_t0: str, norm_t1: str, a0_abs: int, a1_abs: int, eth_price: Optional[float]
) -> Optional[float]:
    """Prices a decoded swap's USD notional from whichever leg has a pricing
    rule -- USDG/USDC (1:1, 6 decimals) preferred over WETH (18 decimals,
    via eth_price) since it needs no second variable. Returns None
    (UNPRICED) if neither side is USDG/USDC/WETH: this function never
    guesses a price for a token it has no conversion rule for (mirrors
    radar_full_scanner.estimate_v2_leg_usd_depth()'s own contract)."""
    if norm_t0 in (USDG_ADDR, USDC_ADDR):
        return a0_abs / 10**6
    if norm_t1 in (USDG_ADDR, USDC_ADDR):
        return a1_abs / 10**6
    if norm_t0 == WETH_ADDR and eth_price is not None:
        return (a0_abs / 10**18) * eth_price
    if norm_t1 == WETH_ADDR and eth_price is not None:
        return (a1_abs / 10**18) * eth_price
    return None


def _file_fingerprint(path: Path) -> Dict[str, Any]:
    st = path.stat()
    clean_sha = compute_uncompressed_sha256(path).lower().replace("0x", "")
    return {"sha256": clean_sha, "size": st.st_size}


def new_state() -> Dict[str, Any]:
    return {
        "schema_version": STATE_SCHEMA_VERSION,
        "pool_usd_volume": {},
        "pool_swap_count": {},
        "pool_unpriced_swap_count": {},
        "eth_price_last": None,
        "processed_segments": {},
    }


def load_state(state_path: Path) -> Dict[str, Any]:
    path = Path(state_path)
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict) and "pool_usd_volume" in data:
                    if "processed_segments" in data and isinstance(data["processed_segments"], dict):
                        data["processed_segments"] = {
                            normalized_segment_key(k): v
                            for k, v in data["processed_segments"].items()
                        }
                    return data
        except Exception as e:
            print(f"[!] Warning reading liquidity-proxy state {path}: {e}")
    return new_state()


def save_state(state: Dict[str, Any], state_path: Path) -> None:
    path = Path(state_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)


def apply_segment_file(
    seg_path: Path,
    resolved_pools: Dict[str, Any],
    state: Dict[str, Any],
    pool_filter: Optional[set] = None,
) -> int:
    """Applies one raw_capture segment file's Swap-event volume to `state`
    IN PLACE. Returns the number of priced-or-unpriced swap-volume updates
    made (0 if the segment is already recorded as processed in `state`, so
    this is safe to call more than once with the same segment). `pool_filter`,
    if given, restricts accounting to that pool-address/pool-id set (used by
    the offline research scan to bound cost to a handful of comparison
    pools; omitted in production incremental use, where every RESOLVED pool
    is tracked)."""
    seg_path = Path(seg_path)
    rel_key = normalized_segment_key(str(seg_path.resolve()))
    fp = _file_fingerprint(seg_path)
    prior = state["processed_segments"].get(rel_key)
    if prior is not None and prior.get("sha256") == fp["sha256"] and prior.get("size") == fp["size"]:
        return 0

    pool_usd_volume: Dict[str, float] = state["pool_usd_volume"]
    pool_swap_count: Dict[str, int] = state["pool_swap_count"]
    pool_unpriced_swap_count: Dict[str, int] = state["pool_unpriced_swap_count"]
    eth_price: Optional[float] = state.get("eth_price_last")

    weth_usdg_meta = resolved_pools.get(POOL_WETH_USDG)
    updates = 0

    with open_segment_text(seg_path, "r", encoding="utf-8") as f:
        for line in f:
            if "eth_getLogs" not in line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            logs = rec.get("payload_json", {}).get("result", [])
            for log in logs:
                topics = log.get("topics", [])
                if not topics:
                    continue
                t0hex = topics[0].lower()

                if t0hex == V4_SWAP_TOPIC:
                    if len(topics) < 2:
                        continue
                    p_id = topics[1].lower()
                else:
                    p_id = log.get("address", "").lower()

                if weth_usdg_meta is not None and p_id == POOL_WETH_USDG:
                    px = parse_pool_price_from_log(log, weth_usdg_meta, PAIR_WETH_USDG)
                    if px is not None and px > 0:
                        eth_price = px * 10**12

                if p_id not in resolved_pools:
                    continue
                if pool_filter is not None and p_id not in pool_filter:
                    continue

                meta = resolved_pools[p_id]
                norm_t0 = normalize_token_addr(meta.get("token0", ""))
                norm_t1 = normalize_token_addr(meta.get("token1", ""))

                amounts: Optional[Tuple[int, int]] = None
                if t0hex == V4_SWAP_TOPIC:
                    dec = decode_v4_swap_log(log)
                    if dec:
                        amounts = (abs(dec["amount0"]), abs(dec["amount1"]))
                elif t0hex in V3_SWAP_TOPICS:
                    dec = decode_v3_swap_amounts(log)
                    if dec:
                        amounts = (abs(dec[0]), abs(dec[1]))
                elif t0hex == V2_SWAP_TOPIC:
                    amounts = decode_v2_swap_amounts(log)
                else:
                    continue  # Sync or unrelated topic: no trade size to extract

                if amounts is None:
                    continue
                a0_abs, a1_abs = amounts
                if a0_abs == 0 and a1_abs == 0:
                    continue

                eff_price = eth_price if eth_price is not None else FALLBACK_ETH_PRICE
                vol = swap_leg_usd_volume(norm_t0, norm_t1, a0_abs, a1_abs, eff_price)
                pool_swap_count[p_id] = pool_swap_count.get(p_id, 0) + 1
                if vol is None:
                    pool_unpriced_swap_count[p_id] = pool_unpriced_swap_count.get(p_id, 0) + 1
                else:
                    pool_usd_volume[p_id] = pool_usd_volume.get(p_id, 0.0) + vol
                updates += 1

    state["eth_price_last"] = eth_price
    state["processed_segments"][rel_key] = fp
    return updates


def apply_segment_files(
    segment_paths: Iterable[Path],
    resolved_pools: Dict[str, Any],
    state: Dict[str, Any],
    pool_filter: Optional[set] = None,
) -> Dict[str, Any]:
    """Applies a list of segment files to `state` IN PLACE (no I/O to disk
    for `state` itself -- caller decides whether/when to save_state()).
    Returns a small summary dict for logging/reporting."""
    total_updates = 0
    files_applied = 0
    files_already_processed = 0
    for seg_path in segment_paths:
        n = apply_segment_file(seg_path, resolved_pools, state, pool_filter=pool_filter)
        if n > 0:
            files_applied += 1
            total_updates += n
        else:
            files_already_processed += 1
    return {
        "files_applied": files_applied,
        "files_already_processed": files_already_processed,
        "swap_volume_updates": total_updates,
        "eth_price_last": state.get("eth_price_last"),
    }


def get_pool_usd_volume(state: Dict[str, Any], pool_addr: str) -> float:
    return float(state.get("pool_usd_volume", {}).get(str(pool_addr).lower(), 0.0))


def get_pool_swap_count(state: Dict[str, Any], pool_addr: str) -> int:
    return int(state.get("pool_swap_count", {}).get(str(pool_addr).lower(), 0))


def min_pool_usd_volume_for_episode(state: Dict[str, Any], episode: Dict[str, Any]) -> float:
    """min(poolA_usd_volume, poolB_usd_volume) for an episode dict carrying
    pool_a/pool_b fields (radar_full_scanner.scan_episodes()'s own episode
    shape) -- the liquidity-proxy judgment criterion this task specifies."""
    vol_a = get_pool_usd_volume(state, episode.get("pool_a", ""))
    vol_b = get_pool_usd_volume(state, episode.get("pool_b", ""))
    return min(vol_a, vol_b)


def enumerate_all_segment_files(raw_dir: Path) -> List[Path]:
    """Same two glob shapes radar_full_scanner.scan_episodes() and
    rh_radar_hourly.enumerate_all_segment_files() use."""
    raw_dir = Path(raw_dir)
    res: List[Path] = []
    if raw_dir.exists():
        for r_sub in sorted(p for p in raw_dir.iterdir() if p.is_dir()):
            res.extend(iter_segment_files(r_sub))
        res.extend(iter_segment_files(raw_dir))
    return sorted(set(res))


def load_resolved_pools(registry_file: Path) -> Dict[str, Any]:
    """Same one-line RESOLVED-pool filter radar_full_scanner.py duplicates
    inline at its own two call sites (see rh_radar_hourly.load_resolved_pools()'s
    identical docstring rationale: radar_full_scanner.py is frozen and does
    not expose this as an importable function)."""
    with open(registry_file, "r", encoding="utf-8") as f:
        reg_data = json.load(f)
    return {
        p.lower(): m for p, m in reg_data.get("pools", {}).items() if m.get("status") == "RESOLVED"
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="R14-LIQRANK: standalone incremental USD-volume-proxy updater for pools"
    )
    parser.add_argument("--raw-dir", type=str, default=str(DEFAULT_RAW_DIR))
    parser.add_argument("--registry", type=str, default=str(REGISTRY_FILE))
    parser.add_argument("--state", type=str, default=str(DEFAULT_STATE_FILE))
    args = parser.parse_args()

    raw_dir = Path(args.raw_dir)
    registry_file = Path(args.registry)
    state_path = Path(args.state)

    resolved_pools = load_resolved_pools(registry_file)
    state = load_state(state_path)
    segment_files = enumerate_all_segment_files(raw_dir)
    print(f"[*] {len(segment_files)} segment file(s) found under {raw_dir}")
    summary = apply_segment_files(segment_files, resolved_pools, state)
    save_state(state, state_path)
    print(f"[✓] {json.dumps(summary, indent=2)}")
    print(f"[✓] state written to {state_path} ({len(state['pool_usd_volume'])} priced pools tracked)")


if __name__ == "__main__":
    main()
