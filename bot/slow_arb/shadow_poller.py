"""
bot/slow_arb/shadow_poller.py -- Read-only Shadow Poller and Heartbeat Driver.

Hard Boundaries:
- READ-ONLY ONLY: Zero signing, zero transaction submission, zero private keys.
- Rate-limited to <= 2.0 rps total budget (default 1.0 rps) with 429 backoff.
- Maintains heartbeat.json and opportunity lifecycle attribution logs.
- Supports FakeRpcTransport for deterministic offline testing.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from bot.slow_arb.attribution import AttributionVerdict, OpportunityTracker
from bot.slow_arb.quoter import (
    USDG_ADDR,
    WETH_ADDR,
    EvaluatedQuote,
    PrecisionQuoter,
    RawQuoteResult,
)
from bot.slow_arb.rate_limiter import RpcRateLimiter


class BaseTransport:
    def eth_call(self, to: str, data: str, block: str, state_override: Optional[Dict[str, Any]] = None) -> str:
        raise NotImplementedError

    def eth_block_number(self) -> int:
        raise NotImplementedError

    def get_transport_tag(self) -> str:
        raise NotImplementedError


class FakeRpcTransport(BaseTransport):
    """Hermetic deterministic transport for offline unit and integration tests."""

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

        # Returns a mock ABI response for RoundtripResult
        # size=1000e6, dir=1, out1=100e18, out2=1001e6, gp=1e6 ($1 profit), mA=1, mB=3
        from eth_abi import encode
        res_bytes = encode(
            ["uint256", "uint8", "uint256", "uint256", "int256", "uint8", "uint8"],
            [1000_000_000, 1, 100 * 10**18, 1001_000_000, 1_000_000, 1, 3],
        )
        return "0x" + res_bytes.hex()


class RealHttpJsonRpcTransport(BaseTransport):
    """Read-only JSON-RPC transport for Ohio deployment with official public RPC."""

    def __init__(self, rpc_url: str, rate_limiter: RpcRateLimiter) -> None:
        self.rpc_url = rpc_url
        self.rate_limiter = rate_limiter
        import urllib.request
        self.request_mod = urllib.request

    def get_transport_tag(self) -> str:
        return "REAL_READONLY_HTTP_RPC"

    def _post(self, method: str, params: list) -> Any:
        self.rate_limiter.acquire()
        payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
        req = self.request_mod.Request(
            self.rpc_url,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "RH-SlowArb-Shadow/1.0"},
        )
        try:
            with self.request_mod.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if "error" in data:
                    err_msg = str(data["error"])
                    if "429" in err_msg or "rate limit" in err_msg.lower():
                        self.rate_limiter.handle_rate_limit_error(err_msg)
                    raise RuntimeError(f"RPC Error: {err_msg}")
                self.rate_limiter.handle_success()
                return data.get("result")
        except Exception as e:
            err_str = str(e)
            if "429" in err_str:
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
        max_rps: float = 1.0,
        quoter: Optional[PrecisionQuoter] = None,
    ) -> None:
        self.output_dir = output_dir
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.transport = transport
        self.rate_limiter = RpcRateLimiter(max_rps=max_rps)
        self.quoter = quoter or PrecisionQuoter()

        with open(whitelist_path, "r", encoding="utf-8") as f:
            w_data = json.load(f)
        self.whitelist_entries = w_data.get("entries", [])

        self.heartbeat_path = self.output_dir / "heartbeat.json"
        self.observations_log = self.output_dir / "shadow_observations.jsonl"
        self.start_time = time.time()
        self.loop_count = 0
        self.active_trackers: Dict[str, OpportunityTracker] = {}
        self.closed_trackers: List[OpportunityTracker] = []

    def update_heartbeat(self, latest_block: int) -> None:
        hb_data = {
            "t": int(time.time()),
            "loops": self.loop_count,
            "pid": os.getpid(),
            "started": int(self.start_time),
            "latest_block": latest_block,
            "transport_tag": self.transport.get_transport_tag(),
            "budget_rps": self.rate_limiter.max_rps,
            "active_positive_runs": len(self.active_trackers),
            "closed_opportunities_count": len(self.closed_trackers),
            "rate_limiter_stats": self.rate_limiter.get_stats_dict(),
        }
        with open(self.heartbeat_path, "w", encoding="utf-8") as f:
            json.dump(hb_data, f, indent=2)

    def poll_once(self) -> Dict[str, Any]:
        self.loop_count += 1
        current_block = self.transport.eth_block_number()

        positive_quotes = []

        # Check each whitelisted opportunity (can batch or sample per block)
        for item in self.whitelist_entries:
            opp_id = f"rank{item['rank']}_{item['token_symbol']}_{item['pool_pair_type']}"
            p_a_meta = item.get("pool_a_meta", {})
            p_b_meta = item.get("pool_b_meta", {})

            # Keybytes resolution
            v_a = item["venue_a"].lower()
            v_b = item["venue_b"].lower()

            # Encode keybytes
            from eth_abi import encode
            if v_a == "v4":
                # PoolKey struct
                key_a = encode(
                    ["address", "address", "uint24", "int24", "address"],
                    [
                        p_a_meta.get("t0", WETH_ADDR),
                        p_a_meta.get("t1", USDG_ADDR),
                        p_a_meta.get("fee", 3000),
                        p_a_meta.get("ts", 60),
                        p_a_meta.get("hooks", "0x0000000000000000000000000000000000000000"),
                    ],
                )
            elif v_a == "v2":
                key_a = encode(["uint24"], [30])
            else:
                key_a = b""

            if v_b == "v4":
                key_b = encode(
                    ["address", "address", "uint24", "int24", "address"],
                    [
                        p_b_meta.get("t0", WETH_ADDR),
                        p_b_meta.get("t1", USDG_ADDR),
                        p_b_meta.get("fee", 3000),
                        p_b_meta.get("ts", 60),
                        p_b_meta.get("hooks", "0x0000000000000000000000000000000000000000"),
                    ],
                )
            elif v_b == "v2":
                key_b = encode(["uint24"], [30])
            else:
                key_b = b""

            # Input amounts testing
            test_amounts = [int(amt * 1e6) for amt in item.get("amounts_tested", [500.0, 1000.0])]
            calldata = self.quoter.build_quote_calldata(
                pool_a=item["pool_a"] or "0x0000000000000000000000000000000000000000",
                pool_a_keybytes=key_a,
                pool_b=item["pool_b"] or "0x0000000000000000000000000000000000000000",
                pool_b_keybytes=key_b,
                token_quote=item["quote_token"] or USDG_ADDR,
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
                        venue_a=item["venue_a"],
                        venue_b=item["venue_b"],
                    )
                else:
                    eval_q = None
            except Exception as e:
                eval_q = None

            # Track lifecycle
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
                        peak_net_profit_usd=eval_q.net_profit_usd,
                        recommended_size_usd=eval_q.size_usd,
                    )
                    self.active_trackers[opp_id] = tracker
                else:
                    self.active_trackers[opp_id].record_positive_block(
                        block_number=current_block,
                        gross_profit_usd=eval_q.gross_profit_usd,
                        net_profit_usd=eval_q.net_profit_usd,
                        size_usd=eval_q.size_usd,
                    )

                positive_record = {
                    "block": current_block,
                    "opp_id": opp_id,
                    "symbol": item["token_symbol"],
                    "pairs": item["pool_pair_type"],
                    "consecutive_blocks": self.active_trackers[opp_id].consecutive_positive_blocks,
                    "size_usd": eval_q.size_usd,
                    "gross_profit_usd": eval_q.gross_profit_usd,
                    "estimated_gas_cost_usd": eval_q.estimated_gas_cost_usd,
                    "net_profit_usd": eval_q.net_profit_usd,
                    "evidence_status": item["tax_evidence_status"],
                }
                positive_quotes.append(positive_record)
            else:
                # Opportunity disappeared or negative
                if opp_id in self.active_trackers:
                    tracker = self.active_trackers.pop(opp_id)
                    tracker.close_with_attribution(
                        current_block=current_block,
                        pool_events_in_gap=[],
                        has_negative_quote=(eval_q is not None and not eval_q.is_positive),
                    )
                    self.closed_trackers.append(tracker)

        # Log observations to JSONL
        with open(self.observations_log, "a", encoding="utf-8") as f:
            record = {
                "timestamp": int(time.time()),
                "block": current_block,
                "loop": self.loop_count,
                "transport": self.transport.get_transport_tag(),
                "positive_quotes": positive_quotes,
            }
            f.write(json.dumps(record) + "\n")

        self.update_heartbeat(latest_block=current_block)
        return {
            "block": current_block,
            "loop": self.loop_count,
            "positive_count": len(positive_quotes),
            "active_runs": len(self.active_trackers),
        }
