"""R20-LIVE-RUN: shared offline fixtures for test_live_runner.py (fake JSON-RPC node, order/limits/tax fixtures).
No sockets, random throw-away keys, nothing here can reach a network."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from eth_account import Account
from eth_utils import keccak

from tools.live.arbplan import LegSpec
from tools.live.governor import USDG_ADDR, WETH_ADDR
from tools.live.live_rpc import OWNER_SELECTOR, PAUSED_SELECTOR
from tools.live.live_runner import LiveRunner, RunnerConfig
from tools.live.live_submitter import SimClock, TransportResult
from tools.live._live_test_support import write_key_file
from tools.live.receipt_ledger import ARB_EXECUTED_TOPIC0
from tools.shadow.pool_watchlist import V4_POOL_MANAGER_ADDRESS

EXEC_SELECTOR = "0x5e24f239"
POOL_A = "0x1111111111111111111111111111111111111111"
POOL_B = "0x2222222222222222222222222222222222222222"
NOW = 1_790_000_000.0
L2_HEAD = 77_000_050
GAS_PRICE = 20_000_000  # 0.02 gwei
ETH_USD = 2700.0
EXECUTOR = Account.create().address  # a "deployed" executor (checksummed, throw-away)

LIMITS_TOML = """
[meta]
approved_by_user = true
status = "TEST FIXTURE"

[governor]
max_borrow_usd_per_trade = 300.0
max_gas_wei_per_trade = 2000000000000000
max_gas_wei_per_day = 10000000000000000
max_loss_usd_per_day = 5.0
max_consecutive_failures = 3
total_stop_loss_usd = 20.0
stop_loss_baseline_usd = 27.0
day_boundary_tz = "UTC"
min_eoa_balance_wei = 500000000000000
reservation_ttl_seconds = 120.0
inflight_worst_loss_usd_default = 0.0

[stages.canary]
max_orders_total = 1

[stages.window]
max_orders_total = 20

[plan]
gas_limit_est = 700000
gas_buffer = 1.5
target_net_usd = 0.03
slack_blocks = 25
slack_seconds = 3
allow_hooked_v4 = false
allow_algebra = false
"""


def v3_leg(pool: str) -> str:
    return "0x" + LegSpec(kind="v3", pool=pool).encode().hex()


def iso(unix: float) -> str:
    return datetime.fromtimestamp(unix, tz=timezone.utc).isoformat()


def tax_cache_at(now: float, *, tokens: Optional[List[str]] = None, deficit: float = 0.0, age: float = 100.0) -> Dict[str, Any]:
    res: Dict[str, Any] = {}
    for tok in tokens or [WETH_ADDR, USDG_ADDR]:
        for kind, rcpt in (("V3_POOL", POOL_A), ("V3_POOL", POOL_B), ("V2_PAIR", POOL_A), ("V4_POOLMANAGER", V4_POOL_MANAGER_ADDRESS)):
            res[f"{tok.lower()}|{kind}|{rcpt.lower()}"] = {
                "status": "OK", "deficit_bps": deficit, "sent": 10**18, "received": 10**18, "rule_version": 1,
                "probed_at_utc": iso(now - age),
            }
    return {"schema_version": "ats-tax-probe-cache/1.0", "slots": {}, "tax_results": res, "meta": {}}


def make_order(now: float = NOW, idx: int = 1, *, age_s: float = 0.1, **over: Any) -> Dict[str, Any]:
    plan = {
        "legA": v3_leg(POOL_A), "legB": v3_leg(POOL_B), "tokenQuote": USDG_ADDR, "tokenBase": WETH_ADDR,
        "direction": 1, "amountIn": 25_000_000, "minProfit": 1, "deadline": 1, "maxBlockNumber": 1,
    }
    plan.update(over.pop("plan", {}))
    order: Dict[str, Any] = {
        "run_id": "T1", "signal_log_index": idx, "detected_at_utc": now - age_s, "eth_price_usd_used": ETH_USD,
        "arb_plan": plan, "pair_token0": WETH_ADDR, "pair_token1": USDG_ADDR,
        "pool_cheap": POOL_A, "pool_expensive": POOL_B,
        "quote_raw_gross_profit_quote_units": 500_000, "gross_profit_usd": 0.5, "est_net_profit_usd": 0.4,
        "tax_cost_usd": 0.0, "detected_at_block": 77_000_000,
    }
    order.update(over)
    return order


def append_orders(path: Path, *orders: Dict[str, Any]) -> None:
    with open(path, "a") as f:
        for o in orders:
            f.write(json.dumps(o) + "\n")


class FakeNode:
    """A scriptable read endpoint (also records every call). Answers like a healthy RH node by default."""

    def __init__(self, *, executor: Optional[str] = None, runtime_code: Optional[bytes] = None, owner: Optional[str] = None,
                 paused: bool = False, balance: int = 10**16, nonce: int = 5, block: int = L2_HEAD, gas_price: int = GAS_PRICE,
                 estimate: int = 600_000) -> None:
        self.executor = executor
        self.runtime_code = runtime_code or b""
        self.owner = owner
        self.paused = paused
        self.balance, self.nonce, self.block, self.gas_price, self.estimate = balance, nonce, block, gas_price, estimate
        self.chain_id = 4663
        self.call_error: Optional[Dict[str, Any]] = None
        # scripted eth_blockNumber answers (consumed one per call; the last one repeats) -- a lagging public RPC
        self.block_seq: Optional[List[int]] = None
        self.block_ts: Optional[float] = None  # latest block timestamp (None => follow the env's simulated clock: no skew)
        self.clock: Any = None  # set by Env.runner
        # per-call override of the executeArb eth_call outcome: f(tx, block_param) -> JSON-RPC error object or None (ok)
        self.call_hook: Optional[Callable[[Dict[str, Any], Any], Optional[Dict[str, Any]]]] = None
        self.call_transport_error: Optional[str] = None
        self.estimate_error: Optional[Dict[str, Any]] = None
        self.receipts: Dict[str, Dict[str, Any]] = {}
        self.auto_receipt = False
        self.receipt_status = 1
        self.receipt_gas_used = 450_000
        self.receipt_profit = 0
        self.on_receipt_poll: Optional[Callable[[str], None]] = None
        self.calls: List[Dict[str, Any]] = []
        # admin/deploy extras
        self.pending_nonce: Optional[int] = None  # None => same as `nonce`
        self.balances: Dict[str, int] = {}  # lowercase address -> wei (default: `balance`)
        self.token_balances: Dict[str, int] = {}  # lowercase token -> executor's ERC-20 balance
        self.deploy_address: Optional[str] = None
        self.admin_call_error: Optional[Dict[str, Any]] = None
        self.estimate_creation: Optional[int] = None
        self.receipt_from: Optional[str] = None

    def methods(self) -> List[str]:
        return [c["method"] for c in self.calls]

    def _ok(self, payload: Dict[str, Any], result: Any) -> TransportResult:
        return TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "result": result}, None)

    def _err(self, payload: Dict[str, Any], err: Dict[str, Any]) -> TransportResult:
        return TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "error": err}, None)

    def post(self, payload: Dict[str, Any]) -> TransportResult:
        m, params = payload["method"], payload.get("params") or []
        self.calls.append({"method": m, "params": params})
        if m == "eth_chainId":
            return self._ok(payload, hex(self.chain_id))
        if m == "eth_blockNumber":
            if self.block_seq:
                self.block = self.block_seq.pop(0) if len(self.block_seq) > 1 else self.block_seq[0]
            return self._ok(payload, hex(self.block))
        if m == "eth_getBlockByNumber":
            ts = self.block_ts if self.block_ts is not None else (self.clock.utc_epoch() if self.clock is not None else NOW)
            return self._ok(payload, {"number": hex(self.block), "timestamp": hex(int(ts))})
        if m == "eth_gasPrice":
            return self._ok(payload, hex(self.gas_price))
        if m == "eth_getBalance":
            return self._ok(payload, hex(self.balances.get(params[0].lower(), self.balance)))
        if m == "eth_getTransactionCount":
            n = self.pending_nonce if (self.pending_nonce is not None and params[1] == "pending") else self.nonce
            return self._ok(payload, hex(n))
        if m == "eth_getCode":
            code = self.runtime_code if (self.executor and params[0].lower() == self.executor.lower()) else b""
            return self._ok(payload, "0x" + code.hex())
        if m == "eth_estimateGas":
            if self.estimate_error is not None:
                return self._err(payload, self.estimate_error)
            if "to" not in params[0] and self.estimate_creation is not None:
                return self._ok(payload, hex(self.estimate_creation))
            return self._ok(payload, hex(self.estimate))
        if m == "eth_getTransactionReceipt":
            h = params[0]
            if self.on_receipt_poll:
                self.on_receipt_poll(h)
            rc = self.receipts.get(h)
            if rc is None and self.auto_receipt:
                rc = self.build_receipt(h)
            return self._ok(payload, rc)
        if m == "eth_call":
            tx = params[0]
            data = tx.get("data", "")
            if data == OWNER_SELECTOR:
                return self._ok(payload, "0x" + (self.owner or "0x" + "00" * 20)[2:].lower().zfill(64))
            if data == PAUSED_SELECTOR:
                return self._ok(payload, "0x" + ("01" if self.paused else "00").zfill(64))
            if data[:10] == "0x70a08231":  # balanceOf(executor) on a token
                return self._ok(payload, "0x" + hex(self.token_balances.get(tx["to"].lower(), 0))[2:].zfill(64))
            if data[:10] in ("0x16c38b3c", "0xf3fef3a3"):  # setPaused / withdraw preview
                if self.admin_call_error is not None:
                    return self._err(payload, self.admin_call_error)
                return self._ok(payload, "0x")
            if data[:10] == EXEC_SELECTOR:
                if self.call_transport_error:
                    return TransportResult(None, None, self.call_transport_error)
                if self.call_hook is not None:
                    herr = self.call_hook(tx, params[1] if len(params) > 1 else None)
                    if herr is not None:
                        return self._err(payload, herr)
                    return self._ok(payload, "0x")
                if self.call_error is not None:
                    return self._err(payload, self.call_error)
                return self._ok(payload, "0x")
        return self._err(payload, {"code": -32601, "message": f"unexpected {m}"})

    def build_receipt(self, tx_hash: str) -> Dict[str, Any]:
        logs = []
        if self.receipt_profit:
            logs.append({
                "address": self.executor, "topics": [ARB_EXECUTED_TOPIC0, "0x" + USDG_ADDR[2:].zfill(64), "0x" + WETH_ADDR[2:].zfill(64)],
                "data": "0x" + b"".join(x.to_bytes(32, "big") for x in (1, 25_000_000, 111_000, self.receipt_profit)).hex(),
            })
        rc = {
            "transactionHash": tx_hash, "status": hex(self.receipt_status), "gasUsed": hex(self.receipt_gas_used),
            "effectiveGasPrice": hex(self.gas_price), "blockNumber": hex(self.block + 1), "logs": logs,
        }
        if self.deploy_address:
            rc["contractAddress"] = self.deploy_address
        if getattr(self, "receipt_from", None):
            rc["from"] = self.receipt_from
        return rc


class FakeSend:
    """Sequencer fake: replies with the hash of the raw tx (a healthy sequencer)."""

    def __init__(self, node: Optional["FakeNode"] = None, on_send: Optional[Callable[[bytes], None]] = None) -> None:
        self.payloads: List[Dict[str, Any]] = []
        self.node = node  # a successful send bumps the node's pending nonce (like a real mempool)
        self.on_send = on_send
        self.reply_hash: Optional[str] = None  # override the returned hash
        self.error: Optional[Dict[str, Any]] = None  # JSON-RPC error object to return instead
        self.transport_error: Optional[str] = None
        self.session_count: int = 1

    def reset_session(self) -> None:
        self.session_count += 1

    def post(self, payload: Dict[str, Any]) -> TransportResult:
        self.payloads.append(payload)
        if self.transport_error:
            return TransportResult(None, None, self.transport_error)
        if payload.get("method") == "eth_chainId":
            cid = hex(self.node.chain_id) if self.node is not None else "0x1237"
            return TransportResult(200, {"jsonrpc": "2.0", "id": payload.get("id", 0), "result": cid}, None)
        if self.error is not None:
            return TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "error": self.error}, None)
        if self.node is not None:
            self.node.nonce += 1
        if self.on_send is not None:
            self.on_send(bytes.fromhex(payload["params"][0][2:]))
        if self.reply_hash is not None:
            return TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "result": self.reply_hash}, None)
        raw = bytes.fromhex(payload["params"][0][2:])
        return TransportResult(200, {"jsonrpc": "2.0", "id": payload["id"], "result": "0x" + keccak(raw).hex()}, None)


class Env:
    """Everything a runner test needs on disk under tmp_path."""

    def __init__(self, tmp: Path, *, now: float = NOW, tokens: Optional[List[str]] = None, mp: Any = None) -> None:
        self.mp = mp  # pytest monkeypatch (live mode patches os.environ and the time functions)
        self.tmp = tmp
        self.now = now
        self.kill_file = tmp / "kill" / "LIVE_STOP"
        self.kill_file.parent.mkdir(parents=True, exist_ok=True)
        self.orders = tmp / "shadow_orders.jsonl"
        self.orders.write_text("")
        self.limits = tmp / "limits.toml"
        self.limits.write_text(LIMITS_TOML)
        self.tax = tmp / "tax.json"
        self.tax.write_text(json.dumps(tax_cache_at(now, tokens=tokens)))
        self.keydir = tmp / "keys"
        self.key = Path(write_key_file(str(self.keydir)))
        self.pools = tmp / "pools.json"
        self.pools.write_text(json.dumps([POOL_A, POOL_B]))
        self.out = tmp / "out"
        self.signer_address = Account.from_key(bytes.fromhex(self.key.read_text().strip())).address
        self.clock = SimClock(mono=1000.0, epoch=now)

    def cfg(self, mode: str = "simulate", **over: Any) -> RunnerConfig:
        base: Dict[str, Any] = dict(
            mode=mode, orders_path=self.orders, out_dir=self.out, tax_cache_path=self.tax, limits_file=self.limits,
            stage="canary" if mode == "live" else "window", eth_usd=ETH_USD, kill_file=str(self.kill_file),
            poll_interval_s=0.001, max_runtime_s=5.0,
            queue_policy="fifo",  # the legacy tests were written for strict arrival order; test_live_runner_speed.py covers `newest`
        )
        if mode in ("dry_sign", "refuse", "live"):
            base.update(key_file=self.key, pool_whitelist_path=self.pools)
        if mode == "live":
            base.update(
                executor_address=EXECUTOR, max_orders=1, i_understand_this_sends_real_transactions=True,
                governor_live_trading_config_flag=True, state_dir=self.tmp / "state",
            )
        base.update(over)
        if mode == "live" and "first_run" not in over and base.get("state_dir") is not None:
            base["first_run"] = not (Path(base["state_dir"]) / "runner_state.json").exists()  # the operator's first-ever run
        if mode == "live" and "first_run_marker_dir" not in over and base.get("state_dir") is not None:
            sd = Path(base["state_dir"])  # one marker dir per state dir: the tests must never touch ~/rh/secrets
            base["first_run_marker_dir"] = sd.parent / ("markers_" + sd.name)
        return RunnerConfig(**base)

    def patch_time(self) -> None:
        """Live mode accepts only the REAL clock: make time.* follow the simulated clock instead."""
        import time

        self.mp.setattr(time, "time", self.clock.utc_epoch)
        self.mp.setattr(time, "monotonic", self.clock.monotonic)
        self.mp.setattr(time, "sleep", self.clock.sleep)

    def set_live_env(self, env: Optional[Dict[str, str]] = None) -> None:
        want = {"RH_LIVE_ARMED": "1", "LIVE_TRADING": "1"} if env is None else env
        for k in ("RH_LIVE_ARMED", "LIVE_TRADING"):
            if k in want:
                self.mp.setenv(k, want[k])
            else:
                self.mp.delenv(k, raising=False)

    def runner(self, mode: str = "simulate", node: Optional[FakeNode] = None, send: Any = None, **over: Any) -> "LiveRunner":
        from tools.live.build_pins import load_build_pins

        fast_transport = over.pop("fast_transport", None)  # R20-LIVE-SPEED: replaces the HTTP part of the fast read endpoint
        head_anchor_transport = over.pop("head_anchor_transport", None)
        balance_transport = over.pop("balance_transport", None)
        gas_price_transport = over.pop("gas_price_transport", None)

        if mode == "live":
            assert self.mp is not None, "live tests need Env(..., mp=monkeypatch)"
            self.set_live_env(over.pop("env", None))
            self.patch_time()
            env: Any = None
            clock: Any = None
        else:
            env = over.pop("env", {})
            clock = over.pop("clock", self.clock)
        if mode == "live" and over.get("stage") == "window" and "state_dir" not in over \
                and not (self.tmp / "state" / "runner_state.json").exists():
            self.complete_canary()  # a window run is only legitimate on a state dir whose canary has been used up
        cfg = self.cfg(mode, env=env, **over)
        if node is None:
            node = FakeNode()
        if node.clock is None:
            node.clock = self.clock
        if cfg.executor_address and not node.executor:
            node.executor = cfg.executor_address
            node.runtime_code = load_build_pins(version=getattr(cfg, "executor_version", "v1")).runtime
            node.owner = self.signer_address
        r = LiveRunner(cfg, read_transport=node, send_transport=send, clock=clock, fast_transport=fast_transport,
                       head_anchor_transport=head_anchor_transport, balance_transport=balance_transport,
                       gas_price_transport=gas_price_transport)
        r.node = node  # type: ignore[attr-defined]
        return r

    def complete_canary(self) -> None:
        """Runs a REAL canary (one order, receipt booked) on this env's state dir, as the operator would before a window."""
        node = FakeNode(estimate=600_000)
        node.auto_receipt = True
        send = FakeSend(node)
        r = self.runner("live", node, send=send, stage="canary", max_orders=1, max_rpc_calls=500, out_dir=self.tmp / "canary_out",
                        env=None)
        r.startup()
        r.process_order(make_order(idx=900, plan={"amountIn": 24_000_000}))
        assert r.m.sent == 1 and r.m.settled, "the helper canary must complete"
        r.submitter.close()

    def write_orders(self, *orders: Dict[str, Any]) -> None:
        append_orders(self.orders, *orders)
