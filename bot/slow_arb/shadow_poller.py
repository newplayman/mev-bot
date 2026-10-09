"""
bot/slow_arb/shadow_poller.py -- Read-only Shadow Poller and Heartbeat Driver.

Hard Boundaries:
- READ-ONLY ONLY: Zero signing, zero transaction submission, zero private keys.
- Read-only method allowlist (eth_blockNumber, eth_call only).
- Forbidden node blocklist (18.191.158.48 strictly prohibited).
- Rate-limited to shared strict limiter (default 0.3 rps, <= 2.0 rps total budget) with 429 backoff.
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
READONLY_RPC_ALLOWLIST = {"eth_blockNumber", "eth_call"}
ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"


class BaseTransport:
    def eth_call(self, to: str, data: str, block: str, state_override: Optional[Dict[str, Any]] = None) -> str:
        raise NotImplementedError

    def eth_block_number(self) -> int:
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

    def eth_call(self, to: str, data: str, block: str, state_override: Optional[Dict[str, Any]] = None) -> str:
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
    - Only allowed read-only methods: eth_blockNumber, eth_call.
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

    def eth_call(self, to: str, data: str, block: str, state_override: Optional[Dict[str, Any]] = None) -> str:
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
        max_rps: float = 0.3,
        quoter: Optional[PrecisionQuoter] = None,
        max_log_bytes: int = 10 * 1024 * 1024,  # 10 MB limit
        min_disk_avail_mb: int = 500,           # 500 MB disk guard
        duration_seconds: Optional[int] = None, # hard deadline
    ) -> None:
        self.output_dir = output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.transport = transport
        # Use shared rate limiter if provided, otherwise create with default 0.3 rps
        self.rate_limiter = rate_limiter or RpcRateLimiter(max_rps=max_rps)
        self.quoter = quoter or PrecisionQuoter()

        self.max_log_bytes = max_log_bytes
        self.min_disk_avail_mb = min_disk_avail_mb
        self.duration_seconds = duration_seconds
        self.disk_guard_tripped = False

        with open(whitelist_path, "r", encoding="utf-8") as f:
            w_data = json.load(f)
        self.whitelist_entries = w_data.get("entries", [])
        self.source_manifest_hashes = w_data.get("source_manifest_hashes", {})

        self.heartbeat_path = self.output_dir / "heartbeat.json"
        self.observations_log = self.output_dir / "shadow_observations.jsonl"
        self.start_time = time.time()
        self.loop_count = 0
        self.active_trackers: Dict[str, OpportunityTracker] = {}
        self.closed_trackers: List[OpportunityTracker] = []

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

    def update_heartbeat(self, latest_block: int) -> None:
        hb_data = {
            "t": int(time.time()),
            "loops": self.loop_count,
            "pid": os.getpid(),
            "started": int(self.start_time),
            "elapsed_seconds": int(time.time() - self.start_time),
            "duration_limit_seconds": self.duration_seconds,
            "latest_block": latest_block,
            "transport_tag": self.transport.get_transport_tag(),
            "budget_rps": self.rate_limiter.max_rps,
            "active_positive_runs": len(self.active_trackers),
            "closed_opportunities_count": len(self.closed_trackers),
            "disk_guard_tripped": self.disk_guard_tripped,
            "rate_limiter_stats": self.rate_limiter.get_stats_dict(),
        }
        with open(self.heartbeat_path, "w", encoding="utf-8") as f:
            json.dump(hb_data, f, indent=2)

    def poll_once(self) -> Dict[str, Any]:
        self.loop_count += 1
        current_block = self.transport.eth_block_number()

        positive_quotes = []
        skipped_quotes = 0

        # Check each whitelisted opportunity
        for item in self.whitelist_entries:
            opp_id = f"rank{item['rank']}_{item['token_symbol']}_{item['pool_pair_type']}"
            p_a_meta = item.get("pool_a_meta", {})
            p_b_meta = item.get("pool_b_meta", {})

            # Rule: Pool must be capable of quoting (verified fee, complete key)
            if not item.get("can_quote", True):
                skipped_quotes += 1
                continue

            v_a = item["venue_a"].lower()
            v_b = item["venue_b"].lower()

            # Encode keybytes with address(0) for native V4 currencies
            from eth_abi import encode
            if v_a == "v4":
                key_a = encode(
                    ["address", "address", "uint24", "int24", "address"],
                    [
                        p_a_meta.get("currency0", ZERO_ADDRESS),
                        p_a_meta.get("currency1", ZERO_ADDRESS),
                        p_a_meta.get("fee", 3000),
                        p_a_meta.get("ts", 60),
                        p_a_meta.get("hooks", ZERO_ADDRESS),
                    ],
                )
            elif v_a == "v2":
                key_a = encode(["uint24"], [p_a_meta.get("fee_bps", 30)])
            else:
                key_a = b""

            if v_b == "v4":
                key_b = encode(
                    ["address", "address", "uint24", "int24", "address"],
                    [
                        p_b_meta.get("currency0", ZERO_ADDRESS),
                        p_b_meta.get("currency1", ZERO_ADDRESS),
                        p_b_meta.get("fee", 3000),
                        p_b_meta.get("ts", 60),
                        p_b_meta.get("hooks", ZERO_ADDRESS),
                    ],
                )
            elif v_b == "v2":
                key_b = encode(["uint24"], [p_b_meta.get("fee_bps", 30)])
            else:
                key_b = b""

            # Input amounts respecting native token decimals
            test_amounts = item.get("raw_amounts_in", [])
            if not test_amounts:
                scale = 10 ** item.get("quote_decimals", 6)
                test_amounts = [int(100 * scale)]

            calldata = self.quoter.build_quote_calldata(
                pool_a=item["pool_a"] or ZERO_ADDRESS,
                pool_a_keybytes=key_a,
                pool_b=item["pool_b"] or ZERO_ADDRESS,
                pool_b_keybytes=key_b,
                token_quote=item["quote_token"] or (WETH_ADDR if item["quote_symbol"] == "WETH" else USDG_ADDR),
                token_base=item["base_token"] or WETH_ADDR,
                amounts_in=test_amounts,
            )

            try:
                raw_hex = self.transport.eth_call(
                    to=self.quoter.override_address,
                    data=calldata,
                    block=hex(current_block),
                    state_override=self.quoter.get_state_override(),
                )
                raw_quote = self.quoter.decode_quote_response(raw_hex)
                if raw_quote:
                    eval_q = self.quoter.evaluate_quote(
                        raw=raw_quote,
                        quote_symbol=item["quote_symbol"],
                        quote_decimals=item["quote_decimals"],
                        venue_a=item["venue_a"],
                        venue_b=item["venue_b"],
                    )
                else:
                    eval_q = None
            except Exception as e:
                eval_q = None

            # OK_CACHE_ONLY guard: default disabled for execution/positive observation
            is_cache_only = item.get("is_cache_only", False)
            if is_cache_only:
                # Do not register as active opportunity
                continue

            # Track lifecycle for confirmed evidence clusters
            if eval_q and eval_q.is_positive:
                if opp_id not in self.active_trackers:
                    tracker = OpportunityTracker(
                        opportunity_id=opp_id,
                        token_symbol=item["token_symbol"],
                        quote_symbol=item["quote_symbol"],
                        pool_a=item["pool_a"] or "",
                        pool_b=item["pool_b"] or "",
                        first_seen_block=current_block,
                        last_positive_block=current_block,
                        peak_gross_profit_usd=eval_q.gross_profit_usd,
                        peak_net_profit_usd=eval_q.net_profit_usd if eval_q.net_profit_usd is not None else 0.0,
                        recommended_size_usd=eval_q.size_usd,
                    )
                    self.active_trackers[opp_id] = tracker
                else:
                    self.active_trackers[opp_id].record_positive_block(
                        block_number=current_block,
                        gross_profit_usd=eval_q.gross_profit_usd,
                        net_profit_usd=eval_q.net_profit_usd if eval_q.net_profit_usd is not None else 0.0,
                        size_usd=eval_q.size_usd,
                    )

                positive_record = {
                    "block": current_block,
                    "opp_id": opp_id,
                    "symbol": item["token_symbol"],
                    "pairs": item["pool_pair_type"],
                    "quote_symbol": item["quote_symbol"],
                    "consecutive_blocks": self.active_trackers[opp_id].consecutive_positive_blocks,
                    "coverage_gaps": self.active_trackers[opp_id].coverage_gaps,
                    "size_token": eval_q.size_token,
                    "gross_profit_token": eval_q.gross_profit_token,
                    "net_profit_token": eval_q.net_profit_token,
                    "net_profit_usd": eval_q.net_profit_usd,
                    "net_profit_status": eval_q.net_profit_status,
                    "gas_source": eval_q.gas_source,
                    "evidence_status": item["tax_evidence_status"],
                }
                positive_quotes.append(positive_record)
            else:
                # Opportunity dissipated or negative: close with attribution
                if opp_id in self.active_trackers:
                    tracker = self.active_trackers.pop(opp_id)
                    tracker.close_with_attribution(
                        current_block=current_block,
                        pool_events_in_gap=[],
                        has_negative_quote=(eval_q is not None and not eval_q.is_positive),
                        exhaustive_receipts_checked=False,  # strictly False in shadow mode without getLogs
                    )
                    self.closed_trackers.append(tracker)

        # Log observations to JSONL guarded by disk/log limits
        if self.check_disk_and_log_guard():
            with open(self.observations_log, "a", encoding="utf-8") as f:
                record = {
                    "timestamp": int(time.time()),
                    "block": current_block,
                    "loop": self.loop_count,
                    "transport": self.transport.get_transport_tag(),
                    "positive_quotes": positive_quotes,
                    "skipped_unquotable_count": skipped_quotes,
                }
                f.write(json.dumps(record) + "\n")

        self.update_heartbeat(latest_block=current_block)
        return {
            "block": current_block,
            "loop": self.loop_count,
            "positive_count": len(positive_quotes),
            "active_runs": len(self.active_trackers),
            "skipped_unquotable_count": skipped_quotes,
            "disk_guard_tripped": self.disk_guard_tripped,
        }
