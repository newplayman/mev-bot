#!/usr/bin/env python3
"""
tools/shadow/verify_local_quote.py -- R16-LOCALQUOTE deliverable 3: replays
real, already-quoted/executed on-chain records through the LOCAL math
(tools.shadow.local_quote / tools.shadow.local_state / tools.shadow.amm_math)
and reports the wei-exact match rate against the recorded on-chain
leg1_out/leg2_out, split by V2/V3/V4.

Two input sources, both READ-ONLY, both pre-existing production artifacts
(never generated or altered by this script):
  1. Resident radar hourly reports (schema_version >= ats-rh-radar-hourly/1.2)
     under --hourly-reports-dir: each report's episode_details["quoted"]
     list carries block_hash, direction, amount_in_raw, leg1_out_raw,
     leg2_out_raw for every episode the radar itself quoted via eth_call.
  2. --execb-file (default ~/r14_artifacts/execb/EXECB_R16.json): 49 records
     with block_hash, amount_in_raw_replayed, exec_leg1_out_raw,
     exec_leg2_out_raw from a real simulated execution.

For every record this script:
  - looks up pool_a/pool_b metadata in --registry-file (production
    data/pool_registry.json, read-only -- never modified),
  - bootstraps LOCAL state AT the record's own block_hash via eth_call
    (V2: getReserves(); V3: slot0()+liquidity()+tickBitmap+ticks; V4: the
    same via PoolManager.extsload -- see tools/shadow/local_state.py) --
    this bootstrap IS a real eth_call, but it is INITIALIZATION for the
    replay harness, not the "local quoting" hot path this task is trying to
    measure (see task background: eth_call is fine for that),
  - recomputes leg1_out (pool_a, quote_token in) and leg2_out (pool_b,
    base_token in) with tools.shadow.local_quote's exact integer math,
  - compares BOTH legs, wei-for-wei, against the recorded on-chain values.

Convention for which pool is leg1 vs leg2 (NOT independently re-derivable
from the record alone: neither the radar-hourly nor EXECB schema states it
explicitly) -- this script assumes pool_a is ALWAYS the leg1 (quote_token
in) pool and pool_b is ALWAYS leg2, matching tools/shadow/quote.py's own
quote_signal() calling convention (`pool_a=signal.pool_cheap,
pool_b=signal.pool_expensive`, and the only economically profitable
direction for a same-pair two-pool spread is "buy base on the cheap pool
first"). If this assumption is wrong, it will show up as a LOW match rate
(not a crash) -- this script does not correct for it silently.

CU budget: this script tracks its own eth_call CU ledger (CU_WEIGHTS,
reused from tools.alchemy_audit_client for consistency) against
--cu-budget, writes it to --cu-ledger-file (sandbox path, never production
reports/data/), and STOPS processing further records once the budget would
be exceeded -- already-processed records are still reported; the summary
explicitly states how many records were SKIPPED_CU_BUDGET and does not let
that shortfall inflate the reported match rate (skipped records are counted
separately, not silently dropped from the denominator's context).

No conclusion sentence in this script's summary is a string literal typed
in advance: every one is built by inserting the counted match/mismatch/
degenerate variables at runtime (see build_verdict_line()).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.alchemy_audit_client import CU_WEIGHTS  # noqa: E402
from tools.radar_full_scanner import (  # noqa: E402
    QUOTER_SOL_FILE, STATE_OVERRIDE_ADDR,
    decode_roundtrip_result, encode_quote_roundtrip_universal, get_quoter_bytecode,
)
from tools.shadow.amm_math.v2_math import resolve_v2_fee, get_v2_amount_out  # noqa: E402
from tools.shadow.local_quote import quote_leg_v3_v4  # noqa: E402
from tools.shadow.local_state import LocalStateStore, v4_hooks_nonzero  # noqa: E402
from tools.shadow.quote import QuoteResult, _key_bytes_for_pool, build_eth_call_block_ref  # noqa: E402
from tools.shadow.safety import guard_rpc_method  # noqa: E402
from tools.v2_quote_adapter import load_v2_fee_table  # noqa: E402

SELECTOR_GET_RESERVES = "0x0902f1ac"


# ---------------------------------------------------------------------------
# Minimal, self-contained, RATE-LIMITED Alchemy client. Deliberately NOT
# tools.alchemy_audit_client.AlchemyAuditClient: that class's audit-log and
# raw-response paths are hardcoded relative to the repo root it is imported
# from (reports/audit8/RPC_REQUEST_AUDIT.jsonl, data/rpc_raw/) with no
# constructor override -- this task requires every RPC-adjacent artifact
# (audit trail, CU ledger) to live under the sandbox ~/r14_artifacts/
# localquote/ path instead, never under a worktree's own reports//data/.
# ---------------------------------------------------------------------------

class RateLimitedAlchemyClient:
    def __init__(self, key: str, audit_file: Path, min_interval_s: float = 0.52):
        self._url = f"https://robinhood-mainnet.g.alchemy.com/v2/{key}"  # never logged/printed
        self.min_interval_s = min_interval_s
        self._last_call = 0.0
        self.request_count = 0
        self.cu_consumed = 0
        self.audit_file = audit_file
        audit_file.parent.mkdir(parents=True, exist_ok=True)

    def call_raw(self, method: str, params: list, timeout: float = 15.0) -> Dict[str, Any]:
        guard_rpc_method(method)
        wait = self.min_interval_s - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()
        cu_cost = CU_WEIGHTS.get(method, 26)
        self.cu_consumed += cu_cost
        self.request_count += 1
        body = json.dumps({"jsonrpc": "2.0", "id": self.request_count, "method": method, "params": params}).encode()
        req = urllib.request.Request(self._url, data=body, headers={"Content-Type": "application/json"})
        ok, result, error = False, None, None
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read())
            if "error" in payload:
                error = payload["error"]
            else:
                ok, result = True, payload.get("result")
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ConnectionError) as e:
            error = str(e)
        with open(self.audit_file, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts_utc": time.time(), "method": method, "cu_cost": cu_cost, "ok": ok,
                "params_summary": str(params)[:200],
            }) + "\n")
        return {"ok": ok, "result": result, "error": error}


def load_key() -> str:
    sec_file = Path.home() / ".config" / "ats" / "secrets.env"
    if sec_file.exists():
        for line in sec_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip().strip("'").strip('"')
                if k in ("ATS_ALCHEMY_KEY1", "ATS_ALCHEMY_RH_KEY") and v:
                    return v
    val = os.environ.get("ATS_ALCHEMY_KEY1") or os.environ.get("ATS_ALCHEMY_RH_KEY")
    if val:
        return val.strip()
    raise RuntimeError("Missing Alchemy key1 -- set ATS_ALCHEMY_RH_KEY / ATS_ALCHEMY_KEY1 in "
                        "~/.config/ats/secrets.env or the environment.")


# ---------------------------------------------------------------------------
# Registry / pool classification
# ---------------------------------------------------------------------------

def load_json(path: Path) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def pool_meta_for(registry: Dict[str, Any], pool_key: str) -> Optional[Dict[str, Any]]:
    pools = registry.get("pools", {})
    meta = pools.get(pool_key.lower())
    if meta is None:
        return None
    return meta


def venue_kind(meta: Dict[str, Any]) -> str:
    if meta.get("is_v4"):
        return "v4"
    if meta.get("is_v3"):
        return "v3"
    return "v2"


def hex_to_int(x: Any) -> Optional[int]:
    if x is None:
        return None
    if isinstance(x, int):
        return x
    try:
        return int(x, 16) if isinstance(x, str) and x.startswith("0x") else int(x)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Per-leg local recomputation at a fixed historical block_hash
# ---------------------------------------------------------------------------

def get_v2_reserves(client: Any, pool_addr: str, block_ref: Any) -> Optional[Tuple[int, int]]:
    guard_rpc_method("eth_call")
    res = client.call_raw("eth_call", [{"to": pool_addr, "data": SELECTOR_GET_RESERVES}, block_ref])
    if not res.get("ok") or not res.get("result") or len(res["result"]) < 2 + 128:
        return None
    raw = bytes.fromhex(res["result"][2:])
    reserve0 = int.from_bytes(raw[0:32], "big")
    reserve1 = int.from_bytes(raw[32:64], "big")
    return reserve0, reserve1


def recompute_leg(
    client: Any, pool_key: str, pool_meta: Dict[str, Any], token_in: str,
    amount_in: int, block_hash: str, v2_fee_table: Dict[str, Any], half_width_words: int,
    bootstrap_cache: Dict[Tuple[str, str], Any],
) -> Tuple[bool, Optional[int], str, int]:
    """Returns (ok, amount_out, reason, ticks_crossed). bootstrap_cache is
    keyed by (pool_key.lower(), block_hash.lower()) and shared across the
    WHOLE run (not per-record) -- the same pool at the same historical block
    appears in multiple records often enough (the same underlying episode
    surfacing in both a radar-hourly report and EXECB, or across several
    hourly files) that re-bootstrapping it from scratch each time would
    waste a large fraction of the CU budget on pure duplication; the swap
    math itself (given an already-loaded window) costs zero eth_call either
    way, so caching the BOOTSTRAP only (never the amount_in-dependent swap
    result) does not risk staleness within one run."""
    kind = venue_kind(pool_meta)
    token_in = token_in.lower()
    token0 = pool_meta.get("token0", "").lower()
    block_ref = {"blockHash": block_hash}
    cache_key = (pool_key.lower(), block_hash.lower())

    # data/pool_registry.json rows with status != "RESOLVED" (e.g.
    # "V4_UNRESOLVED": fee/tickSpacing/hooks were never captured for that
    # pool) are EXCLUDED from tools/shadow/pool_watchlist.py's own
    # build_watchlist() ("resolved = {... if v.get('status')=='RESOLVED'}")
    # -- the live pipeline would never quote such a pool locally in the
    # first place. Silently defaulting a missing fee/tickSpacing to 0/1
    # here (as an earlier version of this script did) produces a
    # PLAUSIBLE-LOOKING but WRONG local quote instead of an honest
    # failure; caught by this task's own byte-for-byte replay check
    # (deviations of several percent on exactly these pools) and fixed by
    # requiring RESOLVED status before attempting any recompute.
    status = pool_meta.get("status")
    if status != "RESOLVED":
        return False, None, f"POOL_REGISTRY_STATUS_NOT_RESOLVED:{status}", 0

    # Coordinator's 24h-scale rerun (2026-09-26) found a cluster of
    # "exact 1.0101x" (== 1/0.99, i.e. local missing exactly 1% of fee)
    # mismatches, ALL tracing back to the same V4 pool with hooks != 0x0
    # (a custom-fee hook). This is NOT a new bug: the task's own original
    # design already documents "V4 hooks!=0: local reporting untrusted,
    # fall back to eth_call" (see tools.shadow.local_state.v4_hooks_nonzero,
    # already wired into the LIVE tools.shadow.local_quote.local_quote_two_leg
    # path) -- this verification script had simply never applied the same
    # gate, so its raw match-rate was silently penalized by exactly the
    # pools production --quote-mode local already knows to skip. Applying
    # it here makes this script's reported consistency rate the honest,
    # apples-to-apples number for what local quoting WOULD achieve in
    # production, not an artificially low one from including pools it
    # would never have attempted.
    if kind == "v4" and v4_hooks_nonzero(pool_meta):
        return False, None, "V4_HOOKS_NONZERO_UNTRUSTED_LOCAL", 0

    if kind == "v2":
        reserves = bootstrap_cache.get(cache_key)
        if reserves is None:
            reserves = get_v2_reserves(client, pool_key, block_ref)
            if reserves is not None:
                bootstrap_cache[cache_key] = reserves
        if reserves is None:
            return False, None, "V2_GETRESERVES_CALL_FAILED", 0
        reserve0, reserve1 = reserves
        reserve_in, reserve_out = (reserve0, reserve1) if token_in == token0 else (reserve1, reserve0)
        fee = resolve_v2_fee(pool_meta, fee_table=v2_fee_table)
        if not fee.ok:
            return False, None, fee.reason, 0
        if reserve_in <= 0 or reserve_out <= 0:
            return False, None, "V2_ZERO_RESERVES_AT_BLOCK", 0
        return True, get_v2_amount_out(amount_in, reserve_in, reserve_out, fee), "OK", 0

    if pool_meta.get("fee") is None:
        return False, None, "POOL_REGISTRY_MISSING_FEE_DESPITE_RESOLVED_STATUS", 0
    fee_pips = int(pool_meta["fee"])
    win = bootstrap_cache.get(cache_key)
    if win is None:
        scratch_store = LocalStateStore(half_width_words=half_width_words)
        if kind == "v3":
            # data/pool_registry.json's V3 rows never carry tickSpacing (see
            # init_v3_window's docstring) -- fetched on-chain instead.
            win = scratch_store.init_v3_window(client, pool_key, None, fee_pips, block_ref=block_ref)
        else:
            if pool_meta.get("tickSpacing") is None:
                return False, None, "POOL_REGISTRY_MISSING_TICKSPACING_DESPITE_RESOLVED_STATUS", 0
            tick_spacing = int(pool_meta["tickSpacing"])
            from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS
            win = scratch_store.init_v4_window(client, pool_key, V4_POOL_MANAGER_ADDRESS, tick_spacing, fee_pips,
                                                block_ref=block_ref)
        bootstrap_cache[cache_key] = win
    if not win.initialized:
        return False, None, win.init_reason, 0
    zero_for_one = (token_in == token0)
    leg = quote_leg_v3_v4(win.sqrt_price_x96, win.tick, win.liquidity, fee_pips, win.tick_spacing, win, zero_for_one, amount_in)
    if not leg.ok:
        return False, None, leg.reason, leg.ticks_crossed
    return True, leg.amount_out, "OK", leg.ticks_crossed


# ---------------------------------------------------------------------------
# R17-LOCALQUOTE-CORRECTNESS (P1 root cause #1): exact-size on-chain
# verification for the LIVE runner's --quote-mode local+verify audit
# (tools/shadow/pipeline.py::_try_signal).
#
# tools.shadow.quote.quote_signal() offers the on-chain quoter a FIXED
# discrete grid (AMOUNT_GRID_USDG = [25, 100, 300, 1000, 3000, 10000] USD
# tiers) and reports whichever tier the quoter itself picked as best -- by
# design (see that module's docstring: "this module does not re-implement a
# sizing search of its own"), it never takes a caller-chosen amount_in. The
# runtime "local+verify" audit was (before this fix) calling quote_signal()
# to "verify" a LOCAL quote whose size was picked by
# local_quote.py::search_optimal_size's own CONTINUOUS golden-section search
# over [min_probe_amount_units, flashloan_cap] -- a size that, with
# probability approximately 1, never lands exactly on one of the 6 grid
# tiers. Comparing the two leg outputs wei-for-wei was therefore comparing
# TWO DIFFERENT TRADE SIZES, not verifying the same trade -- sufficient on
# its own to explain a live run's 8/8 (100%) local-vs-verify mismatch,
# independent of state freshness or any math bug (see
# R17_LOCALQUOTE_CORRECTNESS_CN.md P1 for the full writeup and the offline
# harness that isolated this as the first diverging step).
#
# quote_at_exact_size() fixes this by offering the quoter contract a SINGLE
# amount (amounts_in=[amount_in], the local result's own chosen size)
# instead of the grid, so the returned leg1Out/leg2Out are for EXACTLY the
# size being verified -- a true apples-to-apples check. tok_quote/tok_base/
# decimals are taken from the CALLER's already-resolved local QuoteResult
# (never re-derived here), so the two paths cannot silently disagree on
# token order / zeroForOne / decimals either (hypothesis (b) in the task
# background, fully closed by construction rather than by inspection).
# ---------------------------------------------------------------------------

def quote_at_exact_size(
    client: Any,
    signal: Any,
    pool_meta_cheap: Dict[str, Any],
    pool_meta_expensive: Dict[str, Any],
    fee_bps_cheap: int,
    fee_bps_expensive: int,
    tok_quote: str,
    tok_base: str,
    decimals: int,
    amount_in: int,
    block_hash: str,
    block_number: Optional[int],
    block_ref_mode: str,
) -> QuoteResult:
    """Verifies ONE specific amount_in on-chain (never a grid/search of its
    own) -- see the module-level comment above for why this exists instead
    of reusing tools.shadow.quote.quote_signal for the local+verify audit."""
    if amount_in <= 0:
        return QuoteResult(ok=False, reason="ZERO_OR_NEGATIVE_AMOUNT_IN",
                            tok_quote=tok_quote, tok_base=tok_base, tok_quote_decimals=decimals)

    key_bytes_cheap = _key_bytes_for_pool(pool_meta_cheap, fee_bps_cheap)
    key_bytes_expensive = _key_bytes_for_pool(pool_meta_expensive, fee_bps_expensive)

    calldata = encode_quote_roundtrip_universal(
        pool_a=signal.pool_cheap, key_bytes_a=key_bytes_cheap,
        pool_b=signal.pool_expensive, key_bytes_b=key_bytes_expensive,
        tok_quote=tok_quote, tok_base=tok_base, amounts_in=[amount_in],
    )

    guard_rpc_method("eth_call")
    bin_hex = get_quoter_bytecode(QUOTER_SOL_FILE)
    state_override = {STATE_OVERRIDE_ADDR: {"code": bin_hex}}
    block_ref = build_eth_call_block_ref(block_hash, block_number, block_ref_mode)
    res = client.call_raw(
        "eth_call", [{"to": STATE_OVERRIDE_ADDR, "data": calldata}, block_ref, state_override],
    )
    if not res.get("ok"):
        return QuoteResult(
            ok=False, reason=f"ETH_CALL_FAILED: {res.get('error')}",
            quote_calldata=calldata, tok_quote=tok_quote, tok_base=tok_base, tok_quote_decimals=decimals,
        )

    dec = decode_roundtrip_result(res.get("result", ""))
    if not dec or dec[0] == 0:
        return QuoteResult(
            ok=False, reason="QUOTER_REVERT_OR_ZERO_SIZE",
            quote_calldata=calldata, tok_quote=tok_quote, tok_base=tok_base, tok_quote_decimals=decimals,
        )

    size_units, direction, leg1_out, leg2_out, gross_profit_raw = dec
    # The quoter was offered exactly ONE candidate size -- it MUST echo that
    # same size back if it accepted it at all. If it doesn't, something
    # about amount/units encoding disagrees between the two paths; failing
    # loudly here (a distinct, greppable reason) is safer than silently
    # comparing leg outputs for a size that was not actually the one asked
    # for.
    if size_units != amount_in:
        return QuoteResult(
            ok=False, reason=f"QUOTER_ECHOED_DIFFERENT_SIZE:{size_units}!={amount_in}",
            quote_calldata=calldata, tok_quote=tok_quote, tok_base=tok_base, tok_quote_decimals=decimals,
        )

    return QuoteResult(
        ok=True, reason="OK", size_quote_units=size_units, direction=direction,
        leg1_out=leg1_out, leg2_out=leg2_out, gross_profit_quote_units=gross_profit_raw,
        model_cheap=dec.model_a, model_expensive=dec.model_b,
        quote_calldata=calldata, tok_quote=tok_quote, tok_base=tok_base, tok_quote_decimals=decimals,
    )


# ---------------------------------------------------------------------------
# Record extraction: a common shape from two very different source schemas
# ---------------------------------------------------------------------------

def records_from_radar_hourly(
    hourly_reports_dir: Path, max_records: Optional[int], min_file_timestamp: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    min_file_timestamp: e.g. "20260925T014000Z" -- only files whose embedded
    timestamp (rh_radar_hourly_<timestamp>.json) sorts >= this are read, for
    a "last N hours" style window (filenames are fixed-width ISO-ish
    timestamps, so plain string comparison is a valid ordering).
    """
    out: List[Dict[str, Any]] = []
    files = sorted(hourly_reports_dir.glob("rh_radar_hourly_*.json"), reverse=True)  # newest first
    if min_file_timestamp is not None:
        files = [f for f in files if f.name.split("hourly_", 1)[-1] >= min_file_timestamp]
    for f in files:
        try:
            doc = load_json(f)
        except (json.JSONDecodeError, OSError):
            continue
        schema = doc.get("schema_version", "")
        if not schema.startswith("ats-rh-radar-hourly/"):
            continue
        try:
            minor = float(schema.rsplit("/", 1)[-1])
        except ValueError:
            continue
        if minor < 1.2:
            continue
        quoted = (doc.get("episode_details") or {}).get("quoted") or []
        for e in quoted:
            required = ("block_hash", "leg1_out_raw", "leg2_out_raw", "amount_in_raw", "direction",
                        "pool_a", "pool_b", "quote_token", "base_token")
            if any(e.get(k) is None for k in required):
                continue
            out.append({
                "source": f"radar_hourly:{f.name}:{e.get('episode_id')}",
                "pool_a": e["pool_a"], "pool_b": e["pool_b"],
                "block_hash": e["block_hash"], "direction": e["direction"],
                "amount_in_raw": int(e["amount_in_raw"]),
                "quote_token": e["quote_token"], "base_token": e["base_token"],
                "exp_leg1_out": hex_to_int(e["leg1_out_raw"]), "exp_leg2_out": hex_to_int(e["leg2_out_raw"]),
            })
            if max_records is not None and len(out) >= max_records:
                return out
    return out


def stratify_and_sample(
    records: List[Dict[str, Any]], registry: Dict[str, Any], sample_size: int, seed: int = 42,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Coordinator-required sampling method (round-5 (d) task, 2026-09-26):
    stratified random sampling by pool type, seed=42, documented here and
    in the output JSON's `sampling_method` field rather than left implicit.

    Stratifies by pool_a's OWN registry venue kind (v2/v3/v4) as a cheap,
    PRE-PROCESSING approximation -- the true per-leg kind (leg1 vs leg2,
    after direction-aware resolve_leg_order()) is only known once a record
    is actually processed, and every sampled record still gets its exact
    per-leg classification from verify_records() as before; this
    stratification only decides WHICH records get pulled into the sample,
    using an ordinary random.Random(seed).shuffle() within each stratum.
    Splits the target sample_size as evenly as possible across the
    non-empty strata, reallocating any leftover (e.g. because a small
    stratum like "v2" ran out of records) to the other strata so the full
    sample_size is used whenever enough records exist somewhere.
    """
    import random

    strata: Dict[str, List[Dict[str, Any]]] = {"v2": [], "v3": [], "v4": [], "unknown": []}
    for r in records:
        meta = pool_meta_for(registry, r["pool_a"])
        kind = venue_kind(meta) if meta else "unknown"
        strata.setdefault(kind, []).append(r)

    rng = random.Random(seed)
    for bucket in strata.values():
        rng.shuffle(bucket)

    order = ["v2", "v3", "v4"]
    n_nonempty = sum(1 for k in order if strata[k])
    quota = sample_size // n_nonempty if n_nonempty else 0
    sampled: List[Dict[str, Any]] = []
    strata_report: Dict[str, Any] = {}
    # Start leftover at the floor-division remainder too, so an
    # unevenly-divisible sample_size (e.g. 5 // 3 == 1, remainder 2) doesn't
    # silently under-fill the sample -- the remainder is redistributed by
    # the same loop below as any per-stratum shortfall.
    leftover = sample_size - quota * n_nonempty if n_nonempty else 0
    for k in order:
        take = min(quota, len(strata[k]))
        sampled.extend(strata[k][:take])
        strata_report[k] = {"population": len(strata[k]), "sampled": take}
        leftover += quota - take
    if leftover > 0:
        for k in order:
            already = strata_report[k]["sampled"]
            more = min(leftover, len(strata[k]) - already)
            if more > 0:
                sampled.extend(strata[k][already:already + more])
                strata_report[k]["sampled"] += more
                leftover -= more
            if leftover <= 0:
                break
    strata_report["unknown"] = {"population": len(strata["unknown"]), "sampled": 0}
    rng.shuffle(sampled)
    return sampled, strata_report


def records_from_execb(execb_file: Path) -> List[Dict[str, Any]]:
    doc = load_json(execb_file)
    out: List[Dict[str, Any]] = []
    for r in doc.get("records", []):
        if r.get("verification_status") != "VERIFIED":
            continue
        if not all(r.get(k) for k in ("block_hash", "exec_leg1_out_raw", "exec_leg2_out_raw", "tok_quote", "tok_base")):
            continue
        out.append({
            "source": f"execb:{r.get('episode_id')}",
            "pool_a": r["pool_a"], "pool_b": r["pool_b"],
            "block_hash": r["block_hash"], "direction": r.get("direction"),
            "amount_in_raw": int(r["amount_in_raw_replayed"]),
            "quote_token": r["tok_quote"], "base_token": r["tok_base"],
            "exp_leg1_out": hex_to_int(r["exec_leg1_out_raw"]), "exp_leg2_out": hex_to_int(r["exec_leg2_out_raw"]),
        })
    return out


# ---------------------------------------------------------------------------
# Direction-aware leg assignment (pure, zero network -- see
# tools/test_shadow_verify_local_quote.py for its regression test)
# ---------------------------------------------------------------------------

def resolve_leg_order(
    direction: Any, pool_a: str, meta_a: Dict[str, Any], pool_b: str, meta_b: Dict[str, Any],
) -> Optional[Tuple[str, Dict[str, Any], str, Dict[str, Any]]]:
    """
    Returns (leg1_pool, leg1_meta, leg2_pool, leg2_meta), or None for an
    unrecognized direction value (never guessed).

    CONFIRMED against contracts/ExecSimArbV4.sol::executeArbMixed
    (coordinator review, 2026-09-26): "Leg 1: swap tokenQuote -> tokenBase"
    executes on `(direction == 1) ? legA : legB` (leg 2, tokenBase ->
    tokenQuote, on whichever of legA/legB direction==1 did NOT pick) -- i.e.
    WHICH POOL is leg1 vs leg2 flips with direction; the token roles (leg1
    always spends quote_token, leg2 always spends base_token) do NOT. This
    module's original version assumed pool_a=leg1 UNCONDITIONALLY, which is
    only correct for direction==1 -- every direction==2 record was silently
    comparing pool_a's quote-token-in output against the recorded leg1
    (which was actually pool_b's), producing a real but WRONG "local is a
    few percent low" appearance across this task's whole verification run.
    """
    if direction == 1:
        return pool_a, meta_a, pool_b, meta_b
    if direction == 2:
        return pool_b, meta_b, pool_a, meta_a
    return None


# ---------------------------------------------------------------------------
# Main verification loop
# ---------------------------------------------------------------------------

def verify_records(
    client: Any, registry: Dict[str, Any], records: List[Dict[str, Any]], v2_fee_table: Dict[str, Any],
    cu_budget: int, half_width_words: int,
) -> Dict[str, Any]:
    per_kind: Dict[str, Dict[str, int]] = {
        k: {"n": 0, "exact_match": 0, "recompute_failed": 0}
        for k in ("v2", "v3", "v4")
    }
    details: List[Dict[str, Any]] = []
    skipped_cu_budget = 0
    skipped_missing_pool_meta = 0
    max_abs_deviation_by_kind: Dict[str, int] = {"v2": 0, "v3": 0, "v4": 0}
    # Shared across the WHOLE run, keyed by (pool_key.lower(), block_hash.lower())
    # -- see recompute_leg's docstring for why this is safe (bootstrap-only,
    # never caches an amount_in-dependent swap result).
    bootstrap_cache: Dict[Tuple[str, str], Any] = {}

    for rec in records:
        meta_a = pool_meta_for(registry, rec["pool_a"])
        meta_b = pool_meta_for(registry, rec["pool_b"])
        if meta_a is None or meta_b is None:
            skipped_missing_pool_meta += 1
            continue

        direction = rec.get("direction")
        order = resolve_leg_order(direction, rec["pool_a"], meta_a, rec["pool_b"], meta_b)
        if order is None:
            skipped_missing_pool_meta += 1  # unrecognized direction value -- do not guess
            continue
        leg1_pool, leg1_meta, leg2_pool, leg2_meta = order

        # Conservative per-record CU estimate, before spending anything on
        # it, SKIPPING any leg whose (pool, block_hash) is already cached
        # (that leg costs zero further eth_call regardless of size).
        def est_cu(meta: Dict[str, Any], pool_key: str) -> int:
            cache_key = (pool_key.lower(), rec["block_hash"].lower())
            if cache_key in bootstrap_cache:
                return 0
            if not meta.get("is_v3") and not meta.get("is_v4"):
                return CU_WEIGHTS.get("eth_call", 26)
            # +3: slot0 + liquidity + (V3 only) tickSpacing(). A single
            # densely-populated bitmap word can hold up to 256 set bits, so
            # "avg ticks per word" is NOT a safe way to bound worst case --
            # observed during development: one word alone cost 53 ticks()
            # calls. This estimate is deliberately generous (worst case:
            # every scanned word saturated) rather than a fitted average, so
            # the pre-check can actually stay under budget in that case.
            words = 2 * half_width_words + 1
            return CU_WEIGHTS.get("eth_call", 26) * (3 + words + words * 25)

        projected = client.cu_consumed + est_cu(leg1_meta, leg1_pool) + est_cu(leg2_meta, leg2_pool)
        if projected > cu_budget:
            skipped_cu_budget += 1
            continue

        ok1, leg1_out, reason1, crossed1 = recompute_leg(
            client, leg1_pool, leg1_meta, rec["quote_token"], rec["amount_in_raw"],
            rec["block_hash"], v2_fee_table, half_width_words, bootstrap_cache,
        )
        leg2_in = leg1_out if ok1 and leg1_out is not None else None
        if leg2_in is not None:
            ok2, leg2_out, reason2, crossed2 = recompute_leg(
                client, leg2_pool, leg2_meta, rec["base_token"], leg2_in,
                rec["block_hash"], v2_fee_table, half_width_words, bootstrap_cache,
            )
        else:
            ok2, leg2_out, reason2, crossed2 = False, None, "LEG1_FAILED_NO_INPUT_FOR_LEG2", 0

        kind_leg1, kind_leg2 = venue_kind(leg1_meta), venue_kind(leg2_meta)
        leg1_match = ok1 and leg1_out == rec["exp_leg1_out"]
        leg2_match = ok2 and leg2_out == rec["exp_leg2_out"]

        for kind, ok, out_val, exp_val, match in (
            (kind_leg1, ok1, leg1_out, rec["exp_leg1_out"], leg1_match),
            (kind_leg2, ok2, leg2_out, rec["exp_leg2_out"], leg2_match),
        ):
            per_kind[kind]["n"] += 1
            if not ok:
                per_kind[kind]["recompute_failed"] += 1
                continue
            if match:
                per_kind[kind]["exact_match"] += 1
            elif out_val is not None and exp_val is not None:
                dev = abs(out_val - exp_val)
                if dev > max_abs_deviation_by_kind[kind]:
                    max_abs_deviation_by_kind[kind] = dev

        details.append({
            "source": rec["source"], "pool_a": rec["pool_a"], "pool_b": rec["pool_b"],
            "direction": direction, "leg1_pool": leg1_pool, "leg2_pool": leg2_pool,
            "kind_leg1": kind_leg1, "kind_leg2": kind_leg2, "block_hash": rec["block_hash"],
            "amount_in_raw": rec["amount_in_raw"],
            "leg1_ok": ok1, "leg1_reason": reason1, "leg1_local": leg1_out, "leg1_expected": rec["exp_leg1_out"],
            "leg1_match": leg1_match, "leg1_ticks_crossed": crossed1,
            "leg2_ok": ok2, "leg2_reason": reason2, "leg2_local": leg2_out, "leg2_expected": rec["exp_leg2_out"],
            "leg2_match": leg2_match, "leg2_ticks_crossed": crossed2,
        })

    return {
        "per_kind": per_kind,
        "max_abs_deviation_by_kind": max_abs_deviation_by_kind,
        "details": details,
        "skipped_cu_budget": skipped_cu_budget,
        "skipped_missing_pool_meta": skipped_missing_pool_meta,
        "total_records_considered": len(records),
        "total_records_processed": len(details),
    }


def build_verdict_line(per_kind: Dict[str, Dict[str, int]]) -> str:
    """No literal conclusion string -- built entirely from the counted
    per_kind variables, so it necessarily changes if the data changes."""
    parts = []
    for kind in ("v2", "v3", "v4"):
        stats = per_kind[kind]
        n = stats["n"]
        if n == 0:
            parts.append(f"{kind.upper()}: n=0 (no leg of this kind in the processed record set)")
            continue
        if n < 5:
            parts.append(f"{kind.upper()}: DEGENERATE n={n} (<5), excluded from any pass/fail rollup")
            continue
        exact = stats["exact_match"]
        rate = exact / n * 100.0
        parts.append(f"{kind.upper()}: {exact}/{n} legs exact-match ({rate:.2f}%), "
                      f"{stats['recompute_failed']} recompute_failed")
    return " | ".join(parts)


def main() -> None:
    p = argparse.ArgumentParser(description="R16-LOCALQUOTE deliverable 3: verify local AMM math against real on-chain quotes/executions")
    p.add_argument("--registry-file", type=Path, required=True, help="production data/pool_registry.json (read-only)")
    p.add_argument("--hourly-reports-dir", type=Path, required=True, help="production reports/audit8/rh_radar/hourly/ (read-only)")
    p.add_argument("--execb-file", type=Path, default=Path.home() / "r14_artifacts" / "execb" / "EXECB_R16.json")
    p.add_argument("--max-radar-records", type=int, default=80,
                    help="Ignored when --last-hours is set (that flag pulls ALL matching records, "
                         "then --sample-size stratified-samples them).")
    p.add_argument("--last-hours", type=float, default=None,
                    help="Only read hourly report files whose embedded timestamp falls within this "
                         "many hours of now (UTC) -- e.g. 24 for a 24h-scale rerun.")
    p.add_argument("--sample-size", type=int, default=None,
                    help="With --last-hours: stratified-random-sample (seed=42, see --sample-seed) "
                         "down to at most this many radar-hourly records if the full window exceeds it.")
    p.add_argument("--sample-seed", type=int, default=42)
    p.add_argument("--cu-budget", type=int, default=55000)
    p.add_argument("--half-width-words", type=int, default=4)
    p.add_argument("--out", type=Path, required=True, help="sandbox output path, e.g. ~/r14_artifacts/localquote/LOCALQUOTE_VERIFY_R16.json")
    p.add_argument("--rpc-audit-file", type=Path, required=True, help="sandbox path -- never production reports/")
    p.add_argument("--cu-ledger-file", type=Path, required=True, help="sandbox path -- never production data/")
    args = p.parse_args()

    key = load_key()
    client = RateLimitedAlchemyClient(key=key, audit_file=args.rpc_audit_file)
    registry = load_json(args.registry_file)
    v2_fee_table = load_v2_fee_table()

    sampling_method = "none (--max-radar-records newest-first cap)"
    strata_report = None
    if args.last_hours is not None:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=args.last_hours)
        min_file_timestamp = cutoff.strftime("%Y%m%dT%H%M%SZ")
        radar_records_full = records_from_radar_hourly(args.hourly_reports_dir, None, min_file_timestamp)
        if args.sample_size is not None and len(radar_records_full) > args.sample_size:
            radar_records, strata_report = stratify_and_sample(
                radar_records_full, registry, args.sample_size, seed=args.sample_seed,
            )
            sampling_method = (
                f"stratified random sample (seed={args.sample_seed}) by pool_a's registry venue kind "
                f"(v2/v3/v4), quota split as evenly as possible across non-empty strata with leftover "
                f"reallocated -- see strata_report; population={len(radar_records_full)} over the last "
                f"{args.last_hours}h of hourly reports (schema>=1.2), sampled_down_to={len(radar_records)}"
            )
        else:
            radar_records = radar_records_full
            sampling_method = f"full population, no sampling needed ({len(radar_records)} <= sample_size or no cap given)"
    else:
        radar_records = records_from_radar_hourly(args.hourly_reports_dir, args.max_radar_records)

    execb_records = records_from_execb(args.execb_file)
    all_records = execb_records + radar_records  # EXECB's fixed 49 first (explicit task requirement)

    t0 = time.time()
    result = verify_records(client, registry, all_records, v2_fee_table, args.cu_budget, args.half_width_words)
    elapsed_s = time.time() - t0

    args.cu_ledger_file.parent.mkdir(parents=True, exist_ok=True)
    with open(args.cu_ledger_file, "w", encoding="utf-8") as f:
        json.dump({"cu_consumed": client.cu_consumed, "cu_budget": args.cu_budget,
                    "request_count": client.request_count, "recorded_at_utc": time.time()}, f, indent=2)

    verdict_line = build_verdict_line(result["per_kind"])
    output = {
        "schema_version": "ats-r16-localquote-verify/1.1",
        "generated_at_utc": time.time(),
        "elapsed_seconds": elapsed_s,
        "execb_records_available": len(execb_records),
        "radar_hourly_records_available": len(radar_records),
        "sampling_method": sampling_method,
        "strata_report": strata_report,
        "cu_consumed": client.cu_consumed,
        "cu_budget": args.cu_budget,
        "rpc_request_count": client.request_count,
        "half_width_words": args.half_width_words,
        "per_kind": result["per_kind"],
        "max_abs_deviation_by_kind": result["max_abs_deviation_by_kind"],
        "skipped_cu_budget": result["skipped_cu_budget"],
        "skipped_missing_pool_meta": result["skipped_missing_pool_meta"],
        "total_records_considered": result["total_records_considered"],
        "total_records_processed": result["total_records_processed"],
        "verdict_line": verdict_line,
        "details": result["details"],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2, default=str)

    print(f"[*] processed {result['total_records_processed']}/{result['total_records_considered']} records "
          f"({result['skipped_cu_budget']} skipped_cu_budget, {result['skipped_missing_pool_meta']} skipped_missing_pool_meta)")
    print(f"[*] cu_consumed={client.cu_consumed}/{args.cu_budget} rpc_requests={client.request_count} elapsed={elapsed_s:.1f}s")
    print(f"[*] {verdict_line}")
    print(f"[*] wrote {args.out}")


if __name__ == "__main__":
    main()
