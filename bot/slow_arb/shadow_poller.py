"""
bot/slow_arb/shadow_poller.py -- Read-only Shadow Poller and Heartbeat Driver.

Hard Boundaries:
- READ-ONLY ONLY: Zero signing, zero transaction submission, zero private keys.
- Read-only RPC allowlist includes block metadata, gas price, and eth_call only.
- Forbidden node blocklist (18.191.158.48 strictly prohibited).
- Rate-limited to shared strict limiter (default 0.2 rps, <= 2.0 rps total budget) with 429 backoff.
- Shared limiter instance between transport and poller for accurate heartbeat stats.
- Token-native decimal precision (USDG 6, WETH 18).
- V4 PoolKey native currency0 address(0) normalization.
- V2 unverified fee pools blocked from quoting.
- OK_CACHE_ONLY disabled for executable/positive classification by default.
- Attribution strictly assigned as UNKNOWN when getLogs/receipt evidence is absent.
- Coverage gaps and duplicate blocks tracked accurately.
- Duration and disk space/log size safety guards (preserves logs, never deletes).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from bot.slow_arb.attribution import AttributionVerdict, OpportunityTracker
from bot.slow_arb.quoter import (
    DEFAULT_QUOTER_OVERRIDE_ADDR,
    POOL_MANAGER_V4,
    SELECTOR_QUOTE_RT,
    USDG_ADDR,
    WETH_ADDR,
    EvaluatedQuote,
    PrecisionQuoter,
    RawQuoteResult,
)
from bot.slow_arb.rate_limiter import RpcRateLimiter

FORBIDDEN_HOSTS = {"18.191.158.48"}
READONLY_RPC_ALLOWLIST = {"eth_getBlockByNumber", "eth_gasPrice", "eth_call"}
ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"


class BaseTransport:
    def eth_call(self, to: str, data: str, block: Any, state_override: Optional[Dict[str, Any]] = None) -> str:
        raise NotImplementedError

    def eth_block_number(self) -> int:
        raise NotImplementedError

    def latest_block_metadata(self) -> Dict[str, Any]:
        raise NotImplementedError

    def eth_gas_price_wei(self) -> int:
        raise NotImplementedError

    def get_transport_tag(self) -> str:
        raise NotImplementedError


class FakeRpcTransport(BaseTransport):
    """
    Hermetic deterministic transport for offline unit and integration tests.
    Strictly validates calldata selector against known contract ABI to prevent
    masking invalid selectors in offline test environments.
    """

    def __init__(self, start_block: int = 82000000) -> None:
        self.current_block = start_block
        self.call_count = 0
        self.simulated_429_blocks: set[int] = set()

    def get_transport_tag(self) -> str:
        return "OFFLINE_TEST / FAKE_TRANSPORT"

    def eth_block_number(self) -> int:
        self.call_count += 1
        return self.current_block

    def latest_block_metadata(self) -> Dict[str, Any]:
        self.call_count += 1
        number = self.current_block
        block_hash = "0x" + format(number, "064x")
        timestamp = int(time.time())
        return {"number": number, "hash": block_hash, "timestamp": timestamp, "raw": {"number": hex(number), "hash": block_hash, "timestamp": hex(timestamp)}}

    def eth_gas_price_wei(self) -> int:
        self.call_count += 1
        return 1_000_000_000

    def eth_call(self, to: str, data: str, block: Any, state_override: Optional[Dict[str, Any]] = None) -> str:
        self.call_count += 1
        if self.current_block in self.simulated_429_blocks:
            raise RuntimeError("HTTP 429 Too Many Requests (Simulated)")

        # Validate selector strictly against contract ABI
        sel = data[:10].lower()
        expected_sel = SELECTOR_QUOTE_RT.lower()
        if sel != expected_sel:
            # Revert deterministically if selector does not match the actual contract ABI
            raise RuntimeError(
                f"EVM execution reverted: invalid function selector '{sel}' (expected '{expected_sel}')"
            )

        from eth_abi import decode, encode

        # Decode input amounts from calldata to produce realistic native quote outputs
        try:
            calldata_bytes = bytes.fromhex(data[10:])
            decoded_args = decode(
                ["address", "bytes", "address", "bytes", "address", "address", "uint256[]"],
                calldata_bytes,
            )
            amounts_in = decoded_args[6]
            best_size = amounts_in[0] if amounts_in else 1000_000_000
        except Exception:
            best_size = 1000_000_000

        # Scale mock profit proportionally to input amount: ~0.1% gross profit
        mock_gp = max(1, best_size // 1000)
        leg1_out = best_size * 2
        leg2_out = best_size + mock_gp

        # Returns a mock ABI response for RoundtripResult
        res_bytes = encode(
            ["uint256", "uint8", "uint256", "uint256", "int256", "uint8", "uint8"],
            [best_size, 1, leg1_out, leg2_out, mock_gp, 1, 3],
        )
        return "0x" + res_bytes.hex()


class RealHttpJsonRpcTransport(BaseTransport):
    """
    Read-only JSON-RPC transport with strict security boundaries:
    - Only allowed read-only methods: eth_getBlockByNumber, eth_gasPrice, eth_call.
    - Prohibited IP blocklist: 18.191.158.48.
    - Shared strict rate limiter without double-counting 429s.
    """

    def __init__(self, rpc_url: str, rate_limiter: RpcRateLimiter) -> None:
        self.rpc_url = rpc_url
        self.rate_limiter = rate_limiter

        # Security check on RPC URL
        for forbidden in FORBIDDEN_HOSTS:
            if forbidden in self.rpc_url:
                raise PermissionError(f"Security Violation: Target RPC URL contains forbidden host {forbidden}!")

        import urllib.request
        self.request_mod = urllib.request

    def get_transport_tag(self) -> str:
        return "REAL_READONLY_HTTP_RPC"

    def _post(self, method: str, params: list) -> Any:
        # Enforce read-only allowlist
        if method not in READONLY_RPC_ALLOWLIST:
            raise PermissionError(f"Security Violation: Method '{method}' is not in read-only allowlist {READONLY_RPC_ALLOWLIST}!")

        self.rate_limiter.acquire()
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
        req = self.request_mod.Request(
            self.rpc_url,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "RH-SlowArb-Shadow/1.0"},
        )

        is_429 = False
        try:
            with self.request_mod.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if "error" in data:
                    err_msg = str(data["error"])
                    if "429" in err_msg or "rate limit" in err_msg.lower():
                        is_429 = True
                        self.rate_limiter.handle_rate_limit_error(err_msg)
                    raise RuntimeError(f"RPC Error: {err_msg}")
                self.rate_limiter.handle_success()
                return data.get("result")
        except Exception as e:
            err_str = str(e)
            # Only record 429 if not already recorded above
            if not is_429 and ("429" in err_str or "too many requests" in err_str.lower()):
                self.rate_limiter.handle_rate_limit_error(err_str)
            raise

    def eth_block_number(self) -> int:
        res = self._post("eth_blockNumber", [])
        return int(res, 16)

    def latest_block_metadata(self) -> Dict[str, Any]:
        block = self._post("eth_getBlockByNumber", ["latest", False])
        if not isinstance(block, dict) or not block.get("number") or not block.get("hash") or not block.get("timestamp"):
            raise RuntimeError("RPC_ERROR_INVALID_BLOCK_METADATA")
        return {"number": int(block["number"], 16), "hash": block["hash"], "timestamp": int(block["timestamp"], 16), "raw": block}

    def eth_gas_price_wei(self) -> int:
        result = self._post("eth_gasPrice", [])
        if not isinstance(result, str) or not result.startswith("0x"):
            raise RuntimeError("RPC_ERROR_INVALID_GASPRICE")
        return int(result, 16)

    def eth_call(self, to: str, data: str, block: Any, state_override: Optional[Dict[str, Any]] = None) -> str:
        params = [{"to": to, "data": data}, block]
        if state_override:
            params.append(state_override)
        res = self._post("eth_call", params)
        return res or "0x"


class SlowArbShadowPoller:
    """Orchestrates shadow polling, heartbeat maintenance, and attribution tracking."""

    def __init__(
        self,
        whitelist_path: Path,
        output_dir: Path,
        transport: BaseTransport,
        rate_limiter: Optional[RpcRateLimiter] = None,
        max_rps: float = 0.2,
        quoter: Optional[PrecisionQuoter] = None,
        max_log_bytes: int = 256 * 1024 * 1024,  # 256 MiB limit
        min_disk_avail_mb: int = 500,           # 500 MB disk guard
        duration_seconds: Optional[int] = None, # hard deadline
        eth_price_usd: Optional[float] = None,
        eth_price_source: Optional[str] = None,
        usdg_price_usd: Optional[float] = None,
        usdg_price_source: Optional[str] = None,
        max_quote_age_seconds: int = 180,
        only_rank: Optional[int] = None,
    ) -> None:
        self.output_dir = output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.transport = transport
        # Use shared rate limiter if provided, otherwise create with default 0.2 rps
        self.rate_limiter = rate_limiter or RpcRateLimiter(max_rps=max_rps)
        self.quoter = quoter or PrecisionQuoter()

        self.max_log_bytes = max_log_bytes
        self.min_disk_avail_mb = min_disk_avail_mb
        self.duration_seconds = duration_seconds
        self.eth_price_usd = eth_price_usd
        self.eth_price_source = eth_price_source
        self.usdg_price_usd = usdg_price_usd
        self.usdg_price_source = usdg_price_source
        self.max_quote_age_seconds = max_quote_age_seconds
        self.only_rank = only_rank
        self.latest_block_hash: Optional[str] = None
        self.latest_block_timestamp: Optional[int] = None
        self.disk_guard_tripped = False

        with open(whitelist_path, "r", encoding="utf-8") as f:
            w_data = json.load(f)
        self.whitelist_entries = w_data.get("entries", [])
        self.source_manifest_hashes = w_data.get("source_manifest_hashes", {})

        self.heartbeat_path = self.output_dir / "heartbeat.json"
        self.observations_log = self.output_dir / "shadow_observations.jsonl"
        self.start_time = time.time()
        self.loop_count = 0
        self.completed_loops = 0
        self.progress_phase = "INITIALIZED"
        self.last_progress_timestamp = self.start_time
        self.last_sampled_rank: Optional[int] = None
        self.current_loop_started_at: Optional[float] = None
        self.active_trackers: Dict[str, OpportunityTracker] = {}
        self.closed_trackers: List[OpportunityTracker] = []
        self.gross_positive_tracks: Dict[str, Dict[str, Any]] = {}
        self.gross_positive_sample_total = 0
        self.model_positive_sample_total = 0
        self.update_heartbeat(latest_block=None)

    def is_duration_expired(self) -> bool:
        if self.duration_seconds and (time.time() - self.start_time) >= self.duration_seconds:
            return True
        return False

    def check_disk_and_log_guard(self) -> bool:
        """Checks available disk and observation log size. Never deletes files."""
        try:
            total, used, free = shutil.disk_usage(self.output_dir)
            free_mb = free / (1024 * 1024)
            if free_mb < self.min_disk_avail_mb:
                self.disk_guard_tripped = True
                return False

            if self.observations_log.exists():
                if self.observations_log.stat().st_size >= self.max_log_bytes:
                    self.disk_guard_tripped = True
                    return False
        except Exception:
            pass
        return True

    def update_heartbeat(self, latest_block: Optional[int]) -> None:
        self.last_progress_timestamp = time.time()
        hb_data = {
            "t": int(time.time()),
            "loops": self.loop_count,
            "loops_started": self.loop_count,
            "loops_completed": self.completed_loops,
            "progress_phase": self.progress_phase,
            "last_progress_timestamp": self.last_progress_timestamp,
            "last_sampled_rank": self.last_sampled_rank,
            "current_loop_started_at": self.current_loop_started_at,
            "rpc_requests_total": self.rate_limiter.get_stats_dict().get("total_requests", 0),
            "pid": os.getpid(),
            "started": int(self.start_time),
            "elapsed_seconds": int(time.time() - self.start_time),
            "duration_limit_seconds": self.duration_seconds,
            "latest_block": latest_block,
            "latest_block_hash": self.latest_block_hash,
            "latest_block_timestamp": self.latest_block_timestamp,
            "transport_tag": self.transport.get_transport_tag(),
            "budget_rps": self.rate_limiter.max_rps,
            "active_positive_runs": len(self.active_trackers),
            "gross_positive_sample_total": self.gross_positive_sample_total,
            "model_positive_sample_total": self.model_positive_sample_total,
            "gross_positive_tracks": len(self.gross_positive_tracks),
            "closed_opportunities_count": len(self.closed_trackers),
            "disk_guard_tripped": self.disk_guard_tripped,
            "rate_limiter_stats": self.rate_limiter.get_stats_dict(),
        }
        with open(self.heartbeat_path, "w", encoding="utf-8") as f:
            json.dump(hb_data, f, indent=2)

    def summarize_gross_positive_tracks(self) -> Dict[str, Dict[str, Any]]:
        """Return bounded per-track summaries; quote JSONL records retain reconstructable samples."""
        summaries: Dict[str, Dict[str, Any]] = {}
        for opp_id, track in self.gross_positive_tracks.items():
            gaps = track.get("sampled_block_gaps", [])
            summaries[opp_id] = {
                "track_status": track.get("track_status"),
                "attribution": "UNKNOWN",
                "first_positive_block": track.get("first_positive_block"),
                "last_positive_block": track.get("last_positive_block"),
                "positive_block_span": track.get("positive_block_span"),
                "positive_samples": track.get("positive_samples", 0),
                "positive_sample_blocks_count": len(track.get("positive_sample_blocks", [])),
                "successful_observed_blocks_count": len(track.get("successful_observed_blocks", [])),
                "sampled_block_gap_count": len(gaps),
                "last_sampled_block_gap": gaps[-1] if gaps else None,
                "disappearance_observed_block": track.get("disappearance_observed_block"),
                "last_unknown_observation_block": track.get("last_unknown_observation_block"),
                "last_unknown_reason": track.get("last_unknown_reason"),
            }
        return summaries

    def poll_once(self) -> Dict[str, Any]:
        self.loop_count += 1
        poll_started = time.time()
        self.current_loop_started_at = poll_started
        self.progress_phase = "FETCH_BLOCK_METADATA"
        self.last_sampled_rank = None
        self.update_heartbeat(latest_block=None)
        errors: List[Dict[str, str]] = []
        quote_records: List[Dict[str, Any]] = []
        block_requested_at = time.time()
        try:
            block_meta = self.transport.latest_block_metadata()
            block_returned_at = time.time()
            current_block = int(block_meta["number"])
            self.latest_block_hash = str(block_meta["hash"])
            self.latest_block_timestamp = int(block_meta["timestamp"])
        except Exception as exc:
            block_returned_at = time.time()
            current_block = None
            block_meta = {}
            self.latest_block_hash = None
            self.latest_block_timestamp = None
            errors.append({"stage": "latest_block", "error": str(exc)})
        self.progress_phase = "FETCH_GAS_PRICE"
        self.update_heartbeat(latest_block=current_block)

        gas_price_wei: Optional[int] = None
        gas_started = time.time()
        try:
            gas_price_wei = self.transport.eth_gas_price_wei()
            gas_returned_at = time.time()
            gas_timing = {"request_time": gas_started, "return_time": gas_returned_at, "latency_seconds": gas_returned_at - gas_started}
        except Exception as exc:
            gas_returned_at = time.time()
            gas_timing = {"request_time": gas_started, "return_time": gas_returned_at, "latency_seconds": None}
            errors.append({"stage": "gas_price", "error": str(exc)})
        self.progress_phase = "QUOTING"
        self.update_heartbeat(latest_block=current_block)

        positive_quotes = []
        gross_positive_quotes = []
        model_positive_quotes = []
        eligible_unknown_quotes = []
        skipped_quotes = 0
        if current_block is not None:
            for item in self.whitelist_entries:
                if self.only_rank is not None and int(item["rank"]) != self.only_rank:
                    continue
                opp_id = f"rank{item['rank']}_{item['token_symbol']}_{item['pool_pair_type']}"
                p_a_meta = item.get("pool_a_meta", {})
                p_b_meta = item.get("pool_b_meta", {})
                if not item.get("can_quote", True):
                    skipped_quotes += 1
                    continue
                v_a = item["venue_a"].lower()
                v_b = item["venue_b"].lower()
                from eth_abi import encode
                if v_a == "v4":
                    key_a = encode(["address", "address", "uint24", "int24", "address"], [p_a_meta.get("currency0", ZERO_ADDRESS), p_a_meta.get("currency1", ZERO_ADDRESS), p_a_meta.get("fee", 3000), p_a_meta.get("ts", 60), p_a_meta.get("hooks", ZERO_ADDRESS)])
                elif v_a == "v2":
                    key_a = encode(["uint24"], [p_a_meta.get("fee_bps", 30)])
                else:
                    key_a = b""
                if v_b == "v4":
                    key_b = encode(["address", "address", "uint24", "int24", "address"], [p_b_meta.get("currency0", ZERO_ADDRESS), p_b_meta.get("currency1", ZERO_ADDRESS), p_b_meta.get("fee", 3000), p_b_meta.get("ts", 60), p_b_meta.get("hooks", ZERO_ADDRESS)])
                elif v_b == "v2":
                    key_b = encode(["uint24"], [p_b_meta.get("fee_bps", 30)])
                else:
                    key_b = b""
                test_amounts = item.get("raw_amounts_in", [])
                if not test_amounts:
                    test_amounts = [int(100 * 10 ** item.get("quote_decimals", 6))]
                calldata = self.quoter.build_quote_calldata(
                    pool_a=item["pool_a"] or ZERO_ADDRESS, pool_a_keybytes=key_a,
                    pool_b=item["pool_b"] or ZERO_ADDRESS, pool_b_keybytes=key_b,
                    token_quote=item["quote_token"] or (WETH_ADDR if item["quote_symbol"] == "WETH" else USDG_ADDR),
                    token_base=item["base_token"] or WETH_ADDR, amounts_in=test_amounts,
                )
                requested_at = time.time()
                self.progress_phase = "QUOTE_REQUEST"
                self.last_sampled_rank = int(item["rank"])
                self.update_heartbeat(latest_block=current_block)
                raw_hex = None
                error_text = None
                try:
                    raw_hex = self.transport.eth_call(to=self.quoter.override_address, data=calldata, block={"blockHash": self.latest_block_hash, "requireCanonical": True}, state_override=self.quoter.get_state_override())
                    returned_at = time.time()
                    gas_price_age = returned_at - gas_returned_at
                    gas_price_fresh = gas_price_wei is not None and 0 <= gas_price_age <= self.max_quote_age_seconds
                    raw_quote = self.quoter.decode_quote_response(raw_hex)
                    if raw_quote is None:
                        error_text = "RPC_RESPONSE_UNDECODABLE_OR_EMPTY"
                        eval_q = None
                    else:
                        eval_q = self.quoter.evaluate_quote(
                            raw=raw_quote, quote_symbol=item["quote_symbol"], quote_decimals=item["quote_decimals"],
                            venue_a=item["venue_a"], venue_b=item["venue_b"], eth_price_usd=self.eth_price_usd,
                            eth_price_source=self.eth_price_source, usdg_price_usd=self.usdg_price_usd,
                            usdg_price_source=self.usdg_price_source, gas_price_wei=gas_price_wei if gas_price_fresh else None,
                        )
                except Exception as exc:
                    returned_at = time.time()
                    error_text = str(exc)
                    errors.append({"stage": "quote", "opp_id": opp_id, "error": error_text})
                    eval_q = None
                self.progress_phase = "QUOTE_RECORDED"
                self.update_heartbeat(latest_block=current_block)
                quote_age = returned_at - self.latest_block_timestamp if self.latest_block_timestamp is not None else None
                gas_price_age = returned_at - gas_returned_at
                fresh = quote_age is not None and 0 <= quote_age <= self.max_quote_age_seconds
                gas_price_fresh = gas_price_wei is not None and 0 <= gas_price_age <= self.max_quote_age_seconds
                if eval_q and not item.get("is_cache_only", False) and eval_q.eligible and fresh:
                    positive_record = {
                        "block": current_block, "opp_id": opp_id, "symbol": item["token_symbol"],
                        "pairs": item["pool_pair_type"], "quote_symbol": item["quote_symbol"],
                        "gross_profit_token": eval_q.gross_profit_token, "eligible": True,
                    }
                    positive_quotes.append(positive_record)
                is_cache_only = bool(item.get("is_cache_only", False))
                is_gross_positive = bool(eval_q and eval_q.gross_positive)
                is_model_positive = bool(eval_q and eval_q.model_positive is True and fresh and gas_price_fresh and not is_cache_only)
                counted_gross_positive = is_gross_positive and not is_cache_only
                eligible_status = eval_q.eligible_status if eval_q else "UNKNOWN_QUOTE_ERROR"
                if counted_gross_positive:
                    self.gross_positive_sample_total += 1
                    gross_positive_quotes.append(opp_id)
                if counted_gross_positive and fresh:
                    if opp_id not in self.gross_positive_tracks:
                        self.gross_positive_tracks[opp_id] = {
                            "first_positive_block": current_block,
                            "last_positive_block": current_block,
                            "positive_samples": 0,
                            "positive_sample_blocks": [],
                            "successful_observed_blocks": [],
                            "sampled_block_gaps": [],
                            "duplicate_block_samples": 0,
                            "track_status": "GROSS_POSITIVE_OBSERVED",
                            "attribution": "UNKNOWN",
                        }
                    track = self.gross_positive_tracks[opp_id]
                    previous_sampled = track["successful_observed_blocks"][-1] if track["successful_observed_blocks"] else None
                    if previous_sampled is not None and current_block > previous_sampled + 1:
                        track["sampled_block_gaps"].append([previous_sampled + 1, current_block - 1])
                    if previous_sampled != current_block:
                        track["successful_observed_blocks"].append(current_block)
                    if not track["positive_sample_blocks"]:
                        track["last_positive_block"] = current_block
                        track["positive_sample_blocks"].append(current_block)
                    elif current_block == track["last_positive_block"]:
                        track["duplicate_block_samples"] += 1
                    elif current_block > track["last_positive_block"]:
                        track["last_positive_block"] = current_block
                        track["positive_sample_blocks"].append(current_block)
                    track["positive_samples"] += 1
                    track["positive_block_span"] = [track["first_positive_block"], track["last_positive_block"]]
                    track["track_status"] = "GROSS_POSITIVE_OBSERVED"
                    track["last_observed_block"] = current_block
                    track["last_observed_at"] = returned_at
                    track["last_gross_profit_token"] = eval_q.gross_profit_token
                    track["last_positive_block_hash"] = self.latest_block_hash
                    track["last_positive_block_timestamp"] = self.latest_block_timestamp
                    track["attribution"] = "UNKNOWN"
                elif opp_id in self.gross_positive_tracks:
                    track = self.gross_positive_tracks[opp_id]
                    track["last_observed_block"] = current_block
                    track["attribution"] = "UNKNOWN"
                    if eval_q is not None and fresh and not is_gross_positive:
                        previous_sampled = track["successful_observed_blocks"][-1] if track["successful_observed_blocks"] else None
                        if previous_sampled is not None and current_block > previous_sampled + 1:
                            track["sampled_block_gaps"].append([previous_sampled + 1, current_block - 1])
                        if previous_sampled != current_block:
                            track["successful_observed_blocks"].append(current_block)
                        track["track_status"] = "OBSERVED_GROSS_NONPOSITIVE"
                        track["disappearance_observed_block"] = current_block
                        track["last_observed_gross_profit_token"] = eval_q.gross_profit_token
                    else:
                        track["track_status"] = "OBSERVATION_UNKNOWN"
                        track["last_unknown_observation_block"] = current_block
                        track["last_unknown_reason"] = error_text or ("STALE_QUOTE" if not fresh else "EMPTY_OR_INVALID_QUOTE")
                if is_model_positive:
                    self.model_positive_sample_total += 1
                    model_positive_quotes.append(opp_id)
                if counted_gross_positive and not eval_q.eligible:
                    eligible_unknown_quotes.append(opp_id)
                quote_records.append({
                    "opp_id": opp_id, "block": current_block, "input_block_hash": self.latest_block_hash,
                    "rpc_block_identifier": {"blockHash": self.latest_block_hash, "requireCanonical": True},
                    "gross_positive": is_gross_positive, "gross_positive_counted": counted_gross_positive,
                    "model_positive": is_model_positive if eval_q else None, "eligible": bool(eval_q and eval_q.eligible and fresh),
                    "eligible_status": eligible_status, "is_cache_only": is_cache_only,
                    "abi_decode_success": eval_q is not None, "raw_response_bytes": len(bytes.fromhex(raw_hex[2:])) if raw_hex and raw_hex.startswith("0x") else 0,
                    "input_block_timestamp": self.latest_block_timestamp, "quote_requested_at": requested_at,
                    "quote_returned_at": returned_at, "quote_latency_seconds": returned_at - requested_at,
                    "quote_age_seconds": quote_age, "quote_fresh": fresh, "gas_price_age_seconds": gas_price_age, "gas_price_fresh": gas_price_fresh, "raw_response_sha256": hashlib.sha256((raw_hex or "").encode()).hexdigest() if raw_hex is not None else None,
                    "error": error_text, "gross_profit_token": eval_q.gross_profit_token if eval_q else None,
                    "raw_response": raw_hex,
                    "model_net_native_low": eval_q.model_net_native_low if eval_q else None,
                    "model_net_native_high": eval_q.model_net_native_high if eval_q else None,
                    "model_net_profit_usd_low": eval_q.model_net_profit_usd_low if eval_q else None,
                    "model_net_profit_usd_high": eval_q.model_net_profit_usd_high if eval_q else None,
                    "gas_price_wei": gas_price_wei, "gas_source": eval_q.gas_source if eval_q else "UNKNOWN",
                    "valuation_source": eval_q.valuation_source if eval_q else "UNKNOWN", "eligible": bool(eval_q and eval_q.eligible and fresh),
                    "eth_usd_input": self.eth_price_usd, "eth_usd_source": self.eth_price_source,
                    "usdg_usd_input": self.usdg_price_usd, "usdg_usd_source": self.usdg_price_source,
                    "valuation_input_block_hash": self.latest_block_hash, "valuation_input_block_timestamp": self.latest_block_timestamp,
                    "error_sha256": hashlib.sha256(error_text.encode()).hexdigest() if error_text else None,
                    "net_profit_status": eval_q.net_profit_status if eval_q else "UNKNOWN_QUOTE_ERROR",
                })
                if (eval_q is None or not fresh) and opp_id in self.active_trackers:
                    tracker = self.active_trackers.pop(opp_id)
                    tracker.close_with_attribution(current_block=current_block, pool_events_in_gap=[], exhaustive_receipts_checked=False)
                    self.closed_trackers.append(tracker)

        if self.check_disk_and_log_guard():
            completed = time.time()
            latencies = [float(record["quote_latency_seconds"]) for record in quote_records]
            with open(self.observations_log, "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "timestamp": completed, "poll_started_at": poll_started, "poll_returned_at": completed,
                    "poll_latency_seconds": completed - poll_started, "block": current_block,
                    "block_hash": self.latest_block_hash, "block_timestamp": self.latest_block_timestamp,
                    "block_request": {"request_time": block_requested_at, "return_time": block_returned_at, "latency_seconds": block_returned_at - block_requested_at},
                    "gas_price_request": gas_timing, "gas_price_wei": gas_price_wei,
                    "raw_gas_price_response": hex(gas_price_wei) if gas_price_wei is not None else None,
                    "raw_block_response": block_meta.get("raw"),
                    "loop": self.loop_count, "transport": self.transport.get_transport_tag(),
                    "eligible_positive_count": len(positive_quotes), "eligible_positive_quotes": positive_quotes,
                    "gross_positive_count": len(gross_positive_quotes), "gross_positive_quotes": gross_positive_quotes,
                    "model_positive_count": len(model_positive_quotes), "model_positive_quotes": model_positive_quotes,
                    "eligible_unknown_count": len(eligible_unknown_quotes), "eligible_unknown_quotes": eligible_unknown_quotes,
                    "gross_positive_track_summary": self.summarize_gross_positive_tracks(),
                    "quote_records": quote_records, "skipped_unquotable_count": skipped_quotes,
                    "coverage": {"configured_quotable": sum(1 for x in self.whitelist_entries if x.get("can_quote", True) and (self.only_rank is None or int(x["rank"]) == self.only_rank)), "sampled": len(quote_records), "errors": len(errors), "skipped_unquotable": skipped_quotes, "quote_latency_mean_seconds": sum(latencies) / len(latencies) if latencies else None, "quote_latency_max_seconds": max(latencies) if latencies else None},
                    "errors": errors,
                }) + "\n")
        self.completed_loops += 1
        self.progress_phase = "IDLE"
        self.current_loop_started_at = None
        self.update_heartbeat(latest_block=current_block)
        return {"block": current_block, "loop": self.loop_count, "positive_count": len(positive_quotes), "gross_positive_count": len(gross_positive_quotes), "model_positive_count": len(model_positive_quotes), "eligible_unknown_count": len(eligible_unknown_quotes), "active_runs": len(self.active_trackers), "skipped_unquotable_count": skipped_quotes, "disk_guard_tripped": self.disk_guard_tripped, "errors": len(errors), "quote_count": len(quote_records)}
