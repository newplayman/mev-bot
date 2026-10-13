#!/usr/bin/env python3
"""S1 Live Monitor: Periodic health & safety checks for S1 sender on Base.

Runs every 60s (or in daemon mode):
- Heartbeat / process liveness of sender
- Circuit breaker & crash_gate status files
- Hot wallet balance (<$45 warning, <$40 halted)
- Daily gas usage vs the S1 normal/crash/combined caps
- Daily attempt count vs 20
- Alerts via t2-notify (T2_NAME=cgen)
- Daily 00:05Z triggers run_reconcile_daily.sh and notifies summary
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable
from s1_gates import (NORMAL_DAILY_GAS_CAP_USD,CRASH_TIER_DAILY_GAS_CAP_USD,
                      TOTAL_DAILY_GAS_CAP_USD,CRASH_TIER_ATTEMPT_WINDOW_SECONDS,
                      CRASH_TIER_ATTEMPT_WINDOW_LIMIT)

USER_AGENT = "c112-s1-monitor/1.0"
DEFAULT_RPC = "https://mainnet.base.org"


def t2_notify_cgen(message: str, t2_name: str = "cgen") -> None:
    """Notify via t2-notify with explicit T2_NAME=cgen."""
    configured = os.environ.get("C112_T2_NOTIFY", "")
    candidate = configured or shutil.which("t2-notify")
    if not candidate:
        t2_root = os.environ.get("T2_ROOT", "")
        if t2_root:
            candidate = str(Path(t2_root) / "bin" / "t2-notify")
    if not candidate:
        default_path = Path("/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify")
        if default_path.is_file():
            candidate = str(default_path)

    if candidate and Path(candidate).is_file():
        env = dict(os.environ)
        env["T2_NAME"] = t2_name
        subprocess.run(
            [candidate, message],
            env=env,
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def rpc_call(rpc_url: str, method: str, params: list[Any], timeout: float = 10.0) -> Any:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
    req = urllib.request.Request(
        rpc_url,
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        res = json.loads(response.read().decode("utf-8"))
    if "error" in res:
        raise RuntimeError(f"RPC {method} error: {res['error']}")
    return res["result"]


class S1Monitor:
    def __init__(
        self,
        config_path: Path,
        work_dir: Path | None = None,
        notifier: Callable[[str], None] = t2_notify_cgen,
        rpc_client: Callable[[str, list[Any]], Any] | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.config_path = config_path
        self.config = json.loads(config_path.read_text(encoding="utf-8"))
        if work_dir is not None:
            self.work_dir = work_dir
        else:
            self.work_dir = Path(self.config.get("work_dir", "~/base/c112-s1")).expanduser()
        self.notifier = notifier
        self.rpc_client = rpc_client
        self.clock = clock

    def _rpc(self, method: str, params: list[Any]) -> Any:
        if self.rpc_client is not None:
            return self.rpc_client(method, params)
        endpoints = self.config.get("rpc_endpoints") or [DEFAULT_RPC]
        return rpc_call(endpoints[0], method, params)

    def check_process_liveness(self) -> dict[str, Any]:
        """Check if sender process is running by reading pid file or ps."""
        pid_file = self.work_dir / "sender.pid"
        if pid_file.exists():
            try:
                pid = int(pid_file.read_text().strip())
                # os.kill(pid, 0) checks if process exists without sending signal
                os.kill(pid, 0)
                return {"running": True, "pid": pid, "method": "pid_file"}
            except (ValueError, OSError):
                return {"running": False, "pid": None, "method": "pid_file_stale"}

        # Fallback to ps inspection
        try:
            res = subprocess.run(
                ["pgrep", "-f", "tools/base_liq/sender/sender.py"],
                capture_output=True,
                text=True,
                check=False,
            )
            pids = [int(p.strip()) for p in res.stdout.splitlines() if p.strip()]
            if pids:
                return {"running": True, "pid": pids[0], "method": "pgrep"}
        except Exception:
            pass

        return {"running": False, "pid": None, "method": "not_found"}

    def check_heartbeat(self, max_lag_s: float = 120.0) -> dict[str, Any]:
        """Check sender events / heartbeat file for activity within max_lag_s."""
        events_file = self.work_dir / "events.jsonl"
        now = self.clock()
        if not events_file.exists():
            return {"alive": False, "reason": "events.jsonl not found", "lag_s": None}

        last_ts: float | None = None
        try:
            with open(events_file, "r", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                        # events recorded in sender have utc_ns or timestamp
                        if "utc_ns" in row:
                            last_ts = float(row["utc_ns"]) / 1e9
                        elif "timestamp" in row:
                            last_ts = float(row["timestamp"])
                    except Exception:
                        continue
        except Exception as exc:
            return {"alive": False, "reason": f"error reading events: {exc}", "lag_s": None}

        if last_ts is None:
            # Fallback to file mtime
            last_ts = events_file.stat().st_mtime

        lag = now - last_ts
        is_alive = lag <= max_lag_s
        return {"alive": is_alive, "lag_s": lag, "last_timestamp": last_ts}

    def check_circuit_breaker(self) -> dict[str, Any]:
        """Check circuit_breaker.json."""
        cb_file = self.work_dir / "circuit_breaker.json"
        if not cb_file.exists():
            return {"latched": False}
        try:
            data = json.loads(cb_file.read_text(encoding="utf-8"))
            return {"latched": True, "data": data}
        except Exception as exc:
            return {"latched": True, "error": f"corrupt circuit_breaker.json: {exc}"}

    def check_crash_gate(self) -> dict[str, Any]:
        """Check morpho_crash_state.json."""
        state_file = Path(
            self.config.get("morpho_crash_state_file", self.work_dir / "morpho_crash_state.json")
        ).expanduser()
        if not state_file.exists():
            return {"paused": False}
        try:
            data = json.loads(state_file.read_text(encoding="utf-8"))
            remaining=max(0.0,float(data.get("cooldown_until",0) or 0)-self.clock()) if data.get("crash_tier")=="cooling" else 0.0
            return {"paused": data.get("paused") is True, "reason": data.get("reason"),
                    "crash_tier":data.get("crash_tier","off"),"window_id":data.get("crash_window_id"),
                    "cooldown_remaining_s":remaining,"data": data}
        except Exception as exc:
            return {"paused": True, "error": f"corrupt crash_gate state: {exc}"}

    def check_hot_wallet_balance(self) -> dict[str, Any]:
        """Check hot wallet ETH balance: <$45 warning, <$40 halted."""
        wallet = self.config.get("hot_wallet") or self.config.get("wallet_address")
        if not wallet:
            # Default to known S1 hot wallet if not in config
            wallet = "0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3"

        eth_usd = float(self.config.get("eth_usd", 2500.0))
        raw_bal = self._rpc("eth_getBalance", [wallet, "latest"])
        balance_wei = int(raw_bal, 16) if isinstance(raw_bal, str) else int(raw_bal)
        balance_eth = balance_wei / 1e18
        balance_usd = balance_eth * eth_usd

        status = "OK"
        if balance_usd < 40.0:
            status = "HALTED"
        elif balance_usd < 45.0:
            status = "WARNING"

        return {
            "wallet": wallet,
            "balance_wei": str(balance_wei),
            "balance_eth": balance_eth,
            "balance_usd": balance_usd,
            "status": status,
        }

    def check_daily_gas_and_attempts(self, today_str: str | None = None) -> dict[str, Any]:
        """Check normal/crash tier ledgers and the combined $50 daily gas cap."""
        if today_str is None:
            today_str = datetime.datetime.now(datetime.timezone.utc).date().isoformat()

        # 1. Daily gas from fees.jsonl
        fees_file = self.work_dir / "fees.jsonl"
        daily_gas_usd = 0.0
        fee_crash_gas_usd=0.0
        if fees_file.exists():
            try:
                for line in fees_file.read_text(encoding="utf-8").splitlines():
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    if row.get("utc_day") == today_str:
                        cost=float(row.get("cost_usd", 0.0))
                        daily_gas_usd += cost
                        if row.get("tier")=="crash":fee_crash_gas_usd+=cost
            except Exception:
                pass

        crash_gas_usd=0.0
        crash_ledger=self.work_dir/"crash_tier_ledger.jsonl"
        try:
            if crash_ledger.exists():
                for line in crash_ledger.read_text(encoding="utf-8").splitlines():
                    if not line.strip():continue
                    row=json.loads(line)
                    if row.get("kind")=="settlement" and row.get("utc_day")==today_str:
                        crash_gas_usd+=float(row.get("gas_cost_usd",0))
        except Exception:
            crash_gas_usd=float("inf")
        if abs(crash_gas_usd-fee_crash_gas_usd)>1e-6:
            crash_gas_usd=float("inf")
        normal_gas_usd=max(0.0,daily_gas_usd-crash_gas_usd)

        # 2. Daily attempts from attempts.jsonl
        attempts_file = self.work_dir / "attempts.jsonl"
        daily_attempts = 0
        if attempts_file.exists():
            try:
                rows = [json.loads(line) for line in attempts_file.read_text(encoding="utf-8").splitlines() if line.strip()]
                early = {r.get("tx_hash") for r in rows if r.get("kind") == "outcome" and r.get("early_health_check_revert")}
                daily_attempts = sum(
                    1 for r in rows
                    if r.get("utc_day") == today_str and r.get("kind", "attempt") == "attempt" and r.get("tx_hash") not in early
                )
            except Exception:
                pass

        normal_exceeded=normal_gas_usd>NORMAL_DAILY_GAS_CAP_USD
        crash_exceeded=crash_gas_usd>CRASH_TIER_DAILY_GAS_CAP_USD
        combined_exceeded=daily_gas_usd>TOTAL_DAILY_GAS_CAP_USD
        gas_exceeded=normal_exceeded or crash_exceeded or combined_exceeded
        attempts_exceeded = daily_attempts >= 20

        tier_state=self.check_crash_gate()
        recent_crash_attempts=0
        try:
            now=self.clock()
            if crash_ledger.exists():
                recent_crash_attempts=sum(1 for line in crash_ledger.read_text(encoding="utf-8").splitlines() if line.strip()
                    and (lambda row:row.get("kind")=="attempt" and 0<=now-float(row.get("timestamp",0))<CRASH_TIER_ATTEMPT_WINDOW_SECONDS)(json.loads(line)))
        except Exception:
            recent_crash_attempts=CRASH_TIER_ATTEMPT_WINDOW_LIMIT

        return {
            "utc_day": today_str,
            "daily_gas_usd": daily_gas_usd,
            "gas_limit_usd": TOTAL_DAILY_GAS_CAP_USD,
            "gas_exceeded": gas_exceeded,
            "normal_daily_gas_usd":normal_gas_usd,
            "normal_gas_limit_usd":NORMAL_DAILY_GAS_CAP_USD,
            "normal_gas_exceeded":normal_exceeded,
            "crash_tier_daily_gas_usd":crash_gas_usd,
            "crash_tier_gas_limit_usd":CRASH_TIER_DAILY_GAS_CAP_USD,
            "crash_tier_gas_exceeded":crash_exceeded,
            "combined_gas_exceeded":combined_exceeded,
            "crash_tier":tier_state.get("crash_tier","off"),
            "crash_tier_cooldown_remaining_s":tier_state.get("cooldown_remaining_s",0),
            "crash_tier_attempts_10m":recent_crash_attempts,
            "crash_tier_attempt_limit_10m":CRASH_TIER_ATTEMPT_WINDOW_LIMIT,
            "crash_tier_attempts_exceeded":recent_crash_attempts>=CRASH_TIER_ATTEMPT_WINDOW_LIMIT,
            "daily_attempts": daily_attempts,
            "attempt_limit": 20,
            "attempts_exceeded": attempts_exceeded,
        }

    def run_check_cycle(self) -> dict[str, Any]:
        """Perform one 60s monitoring check cycle and notify on anomalies."""
        issues: list[str] = []

        proc = self.check_process_liveness()
        hb = self.check_heartbeat()
        cb = self.check_circuit_breaker()
        cg = self.check_crash_gate()
        bal = self.check_hot_wallet_balance()
        limits = self.check_daily_gas_and_attempts()

        # Sender running & heartbeat
        # If live=true is expected, process should be alive
        is_live = self.config.get("live", False) is True
        if is_live:
            if not proc["running"]:
                issues.append(f"Sender process is NOT running ({proc['method']})")
            if not hb["alive"]:
                issues.append(f"Sender heartbeat stale: lag={hb['lag_s']}s")

        if cb["latched"]:
            issues.append(f"Circuit breaker is LATCHED: {cb.get('data', {}).get('reason', cb.get('error'))}")

        if cg["paused"] and cg.get("crash_tier") not in {"armed","active"}:
            issues.append(f"P7 Morpho crash gate is PAUSED: {cg.get('reason', cg.get('error'))}")

        if bal["status"] == "HALTED":
            issues.append(f"Wallet balance ${bal['balance_usd']:.2f} < $40 (HALTED)")
        elif bal["status"] == "WARNING":
            issues.append(f"Wallet balance ${bal['balance_usd']:.2f} < $45 (WARNING)")

        if limits["gas_exceeded"]:
            issues.append(f"Daily gas normal=${limits['normal_daily_gas_usd']:.2f}/${NORMAL_DAILY_GAS_CAP_USD:g}, crash=${limits['crash_tier_daily_gas_usd']:.2f}/${CRASH_TIER_DAILY_GAS_CAP_USD:g}, total=${limits['daily_gas_usd']:.2f}/${TOTAL_DAILY_GAS_CAP_USD:g}")

        if limits["crash_tier_attempts_exceeded"]:
            issues.append(f"Crash-tier rolling 10-minute attempts reached {limits['crash_tier_attempts_10m']}/10")

        if limits["attempts_exceeded"]:
            issues.append(f"Daily attempts {limits['daily_attempts']} reached cap 20")

        if issues:
            msg = "[ESCALATE] S1 Monitor Alert:\n" + "\n".join(f"- {issue}" for issue in issues)
            self.notifier(msg)

        return {
            "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "process": proc,
            "heartbeat": hb,
            "circuit_breaker": cb,
            "crash_gate": cg,
            "crash_tier":cg.get("crash_tier","off"),
            "balance": bal,
            "limits": limits,
            "issues": issues,
            "status": "ALERT" if issues else "OK",
        }

    def run_daily_reconcile_and_notify(self, script_path: Path | None = None) -> dict[str, Any]:
        """Trigger run_reconcile_daily.sh and send summary via t2-notify."""
        if script_path is None:
            script_path = Path(__file__).resolve().parent / "run_reconcile_daily.sh"

        yesterday = (datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(days=1)).isoformat()
        cmd = [str(script_path), "--day", yesterday]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, check=False)
            rc = res.returncode
            summary_msg = f"[DONE] S1 Daily Reconcile {yesterday} (rc={rc}):\n{res.stdout.strip()[:300]}"
            if rc != 0:
                summary_msg = f"[BLOCKED] S1 Daily Reconcile {yesterday} failed (rc={rc}):\n{res.stderr.strip()[:300]}"
            self.notifier(summary_msg)
            return {"status": "SUCCESS" if rc == 0 else "FAIL", "rc": rc, "day": yesterday, "output": res.stdout}
        except Exception as exc:
            err_msg = f"[BLOCKED] S1 Daily Reconcile invocation failed: {exc}"
            self.notifier(err_msg)
            return {"status": "ERROR", "error": str(exc), "day": yesterday}


def main() -> int:
    parser = argparse.ArgumentParser(description="S1 Live Monitor daemon and single-check runner.")
    parser.add_argument("--config", default="tools/base_liq/sender/s1_config.live.json", help="Sender config file")
    parser.add_argument("--work-dir", default=None, help="Sender work directory")
    parser.add_argument("--daily-reconcile", action="store_true", help="Run daily reconciliation job")
    parser.add_argument("--once", action="store_true", help="Run check once and exit")
    args = parser.parse_args()

    cfg_p = Path(args.config)
    work_p = Path(args.work_dir) if args.work_dir else None
    monitor = S1Monitor(config_path=cfg_p, work_dir=work_p)

    if args.daily_reconcile:
        res = monitor.run_daily_reconcile_and_notify()
        print(json.dumps(res, indent=2))
        return 0 if res.get("status") == "SUCCESS" else 1

    if args.once:
        res = monitor.run_check_cycle()
        print(json.dumps(res, indent=2))
        return 0 if res["status"] == "OK" else 2

    # Loop mode (default every 60s)
    print("Starting S1 Monitor loop (every 60s)...")
    try:
        while True:
            res = monitor.run_check_cycle()
            print(f"[{res['timestamp_utc']}] S1 Monitor check status: {res['status']}")
            time.sleep(60)
    except KeyboardInterrupt:
        print("S1 Monitor stopped.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
