"""R20-LIVE-SPEED --live-fast-path: scenario runner for the "fast path OFF == f6acf31, byte for byte" regression test.

``collect(tmp_path, monkeypatch)`` runs a fixed set of offline scenarios (simulate / dry_sign / refuse / live, with and without the
fast read endpoint, with a dead final gate, a revert on N, a head that lags N ...) against the runner in its DEFAULT configuration and returns
everything observable, normalised (throw-away paths replaced; the key and the executor are FIXED so signed txs are deterministic):
every RPC call the runner made (method + params), every payload sent to the sequencer, the journal, simulate.jsonl, the dry-sign files,
the Governor state and the summary (minus the keys the fast path ADDED to it).

``tools/live/golden/live_runner_f6acf31.json`` was produced by this very module run against the f6acf31 tree (the commit before
--live-fast-path existed): ``python3 -m tools.live._fastpath_golden --write PATH`` from an extracted f6acf31 tree plus this file.
Only helpers that already exist at f6acf31 are used. Nothing here touches a network.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List

from eth_account import Account

from tools.live import _live_run_test_support as S
from tools.live import live_runner as lr
from tools.live._live_run_test_support import L2_HEAD, FakeNode, FakeSend, make_order

FIXED_KEY = bytes.fromhex("11" * 31 + "22")
_SIGNER = Account.from_key(FIXED_KEY).address
FIXED_EXECUTOR = Account.from_key(bytes.fromhex("33" * 31 + "44")).address
N0 = L2_HEAD + 3
GOLDEN_PATH = Path(__file__).resolve().parent / "golden" / "live_runner_f6acf31.json"
ADDED_SUMMARY_KEYS = (
    "fast_path", "durability",
    "send_keepalive_pings", "send_keepalive_failures", "send_reconnects_idle",
    "send_uncertain_recovered", "send_uncertain_unrecovered",
)  # keys added to runner_summary.json (everything else must be unchanged)
FAST_FLAG_FIELD = "live_fast_path"

REV = lambda msg: {"code": 3, "message": "execution reverted: " + msg}  # noqa: E731


def lag_order(n: int = N0, idx: int = 1, **over: Any) -> Dict[str, Any]:
    return make_order(idx=idx, quote_block_number_used=n, detected_at_block=n, **over)


def _fix_env(env: Any) -> None:
    env.key.write_text(FIXED_KEY.hex() + "\n")
    env.signer_address = _SIGNER


def _read_jsonl(p: Path) -> List[Any]:
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def _shrink(obj: Any) -> Any:
    """Long strings (the injected runtime bytecode of the state override) are replaced by their length + sha256: still byte-exact evidence."""
    if isinstance(obj, str) and len(obj) > 1000:
        return f"<{len(obj)} chars sha256={hashlib.sha256(obj.encode()).hexdigest()}>"
    if isinstance(obj, dict):
        return {k: _shrink(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_shrink(v) for v in obj]
    return obj


def _norm(obj: Any, tmp: Path) -> Any:
    text = json.dumps(obj, sort_keys=True, default=str).replace(str(tmp), "<TMP>")
    text = re.sub(r"/private<TMP>", "<TMP>", text)
    return _shrink(json.loads(text))


def _snapshot(r: Any, node: Any, send: Any, tmp: Path) -> Dict[str, Any]:
    r.write_summary()
    summ = json.loads((r.out_dir / "runner_summary.json").read_text())
    for k in ADDED_SUMMARY_KEYS:
        summ.pop(k, None)
    signed = {p.name: json.loads(p.read_text()) for p in sorted((r.out_dir / "submitter").glob("signed_*.json"))} \
        if (r.out_dir / "submitter").exists() else {}
    gov = None
    if r.governor is not None:
        gov = {"orders_total": r.governor.state.orders_total, "pending": sorted(r.governor.state.pending_orders),
               "daily_gas_wei_used": r.governor.state.daily_gas_wei_used, "daily_gas_wei_reserved": r.governor.state.daily_gas_wei_reserved}
    snap = {
        "rpc_calls": [[c["method"], c["params"]] for c in node.calls],
        "sent_payloads": list(send.payloads) if send is not None else [],
        "journal": _read_jsonl(r.out_dir / "runner_orders.jsonl"),
        "simulate": _read_jsonl(r.out_dir / "simulate.jsonl"),
        "events": _read_jsonl(r.out_dir / "runner_events.jsonl"),
        "signed_files": signed,
        "governor": gov,
        "summary": summ,
        "stop_reason": r.stop_reason, "exit_code": r.exit_code,
    }
    return _norm(snap, tmp)


def _runner(env: Any, mode: str, node: Any, send: Any, **over: Any) -> Any:
    return env.runner(mode, node, send=send, **over)


def collect(tmp_path: Path, monkeypatch: Any, extra_cfg: Any = None, only: Any = None) -> Dict[str, Any]:
    """Run every scenario (or just the named ones); `extra_cfg` (dict) is merged into every runner config (the regression test passes nothing)."""
    extra = dict(extra_cfg or {})
    want = None if only is None else set(only)
    monkeypatch.setattr(S, "EXECUTOR", FIXED_EXECUTOR)
    out: Dict[str, Any] = {}

    def fresh(name: str) -> Any:
        d = tmp_path / name
        d.mkdir()
        env = S.Env(d, mp=monkeypatch)
        _fix_env(env)
        return env

    def sc_simulate() -> Any:
        # 1. simulate: head lags N by 3 (catches up on the 2nd poll), then a revert on N, then a stale order
        env = fresh("sim")
        node = FakeNode()
        node.block_seq = [L2_HEAD, L2_HEAD + 1, N0]
        r = _runner(env, "simulate", node, None, **extra)
        r.startup()
        r.process_order(lag_order(n=N0, idx=1))
        node.call_error = REV("INSUFFICIENT_QUOTE_FOR_REPAY")
        r.process_order(lag_order(n=N0, idx=2, plan={"amountIn": 24_000_000}))
        r.process_order(lag_order(n=N0, idx=3, age_s=5.0, plan={"amountIn": 23_000_000}))
        return _snapshot(r, node, None, env.tmp)

    def sc_dry_sign() -> Any:
        # 2. dry_sign: ok order (signed file written), then an order whose final gate is dead
        env = fresh("dry")
        node = FakeNode()
        send = FakeSend(node)
        r = _runner(env, "dry_sign", node, send, **extra)
        r.startup()
        r.process_order(lag_order(n=L2_HEAD, idx=1))
        seen = {"calls": 0}

        def dead_gate(tx, blk):
            seen["calls"] += 1
            return REV("INSUFFICIENT_QUOTE_FOR_REPAY") if seen["calls"] >= 3 else None

        node.call_hook = dead_gate
        r.process_order(lag_order(n=L2_HEAD, idx=2, plan={"amountIn": 24_000_000}))
        return _snapshot(r, node, send, env.tmp)

    def sc_refuse() -> Any:
        # 3. refuse: ok order (refused at send_raw), head already above N
        env = fresh("refuse")
        node = FakeNode()
        send = FakeSend(node)
        r = _runner(env, "refuse", node, send, **extra)
        r.startup()
        r.process_order(lag_order(n=L2_HEAD, idx=1))
        return _snapshot(r, node, send, env.tmp)

    def sc_refuse_dead_gate() -> Any:
        # 4. refuse with a dead gate and a lagging head
        env = fresh("refuse_dead")
        node = FakeNode()
        node.block_seq = [L2_HEAD, L2_HEAD + 2, N0]
        send = FakeSend(node)
        seen2 = {"calls": 0}

        def dead_gate2(tx, blk):
            seen2["calls"] += 1
            return REV("INSUFFICIENT_QUOTE_FOR_REPAY") if seen2["calls"] >= 3 else None

        node.call_hook = dead_gate2
        r = _runner(env, "refuse", node, send, **extra)
        r.startup()
        r.process_order(lag_order(n=N0, idx=1))
        return _snapshot(r, node, send, env.tmp)

    def sc_live() -> Any:
        # 5. live: one real(fake) send, receipt booked
        env = fresh("live")
        node = FakeNode(estimate=600_000)
        node.auto_receipt = True
        node.receipt_profit = 400_000
        send = FakeSend(node)
        r = _runner(env, "live", node, send, max_rpc_calls=500, **extra)
        r.startup()
        r.process_order(lag_order(n=L2_HEAD, idx=1))
        snap = _snapshot(r, node, send, env.tmp)
        r.submitter.close()
        return snap

    def sc_refuse_fast_read_endpoint() -> Any:
        # 6. refuse through the (default, sliding-window) fast READ endpoint
        env = fresh("refuse_fastread")
        fast = FakeNode()
        fast.clock = env.clock
        send = FakeSend(fast)
        r = env.runner("refuse", FakeNode(), send=send, fast_transport=fast, env={"FAST_RH_URL": "https://rh-mainnet-123.core.chainstack.com/SK9f3a7c1d5e8b2046a1c3e5f7091b2d4"},
                       fast_read_endpoint_env="FAST_RH_URL", **extra)
        r.startup()
        r.process_order(lag_order(n=L2_HEAD, idx=1))
        snap = _snapshot(r, fast, send, env.tmp)
        snap["limiter"] = {"http_requests": r.fast_limiter.http_requests, "slot_waits": r.fast_limiter.slot_waits}
        return snap

    for name, fn in (("simulate", sc_simulate), ("dry_sign", sc_dry_sign), ("refuse", sc_refuse), ("refuse_dead_gate", sc_refuse_dead_gate), ("live", sc_live), ("refuse_fast_read_endpoint", sc_refuse_fast_read_endpoint)):
        if want is None or name in want:
            out[name] = fn()
    return out


def main() -> int:  # pragma: no cover -- golden generation helper
    import argparse
    import tempfile

    import pytest

    ap = argparse.ArgumentParser()
    ap.add_argument("--write", required=True)
    args = ap.parse_args()
    mp = pytest.MonkeyPatch()
    try:
        with tempfile.TemporaryDirectory() as d:
            data = collect(Path(d).resolve(), mp)
    finally:
        mp.undo()
    Path(args.write).parent.mkdir(parents=True, exist_ok=True)
    Path(args.write).write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    print("wrote", args.write)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
