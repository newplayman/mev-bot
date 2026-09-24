#!/usr/bin/env python3
"""
tools/bsc_alchemy_client.py: BSC Alchemy Audit-Compliant RPC Client (R14-BSCRADAR)

Mirrors the audit/rate-limit/CU-accounting discipline already reviewed and shipped in
tools/alchemy_audit_client.py (RH mainnet key1 client), adapted for the SEPARATE BSC key
(ATS_ALCHEMY_KEY2 / ATS_ALCHEMY_BSC_KEY) so the two keys' monthly quotas are never
conflated in one audit ledger:

- Loads ONLY the BSC key (ATS_ALCHEMY_BSC_KEY, falling back to ATS_ALCHEMY_KEY2) from
  ~/.config/ats/secrets.env or the environment. Never KEY1/KEY3. Hard error (raises
  RuntimeError) if neither is present -- no silent fallback to a different key.
- The key value is NEVER printed, logged, or written to the audit file. Only the fixed
  alias string "alchemy-bsc-key2" appears in audit records.
- Host allowlist: the request URL's host must be exactly ALLOWED_HOST
  ("bnb-mainnet.g.alchemy.com"). Any other host (e.g. a mis-set ATS_ALCHEMY_BSC_HOST or a
  future refactor pointing this client at the RH endpoint by mistake) raises before any
  request is sent.
- Parametrized rate limit, default <= 5 req/sec (min_interval_sec = 1/5 = 0.2s), passed
  as a constructor argument -- not silently changed by any caller.
- Every call appends one line to reports/audit8/BSC_ALCHEMY_AUDIT.jsonl (created if
  missing), weighted by Alchemy Compute Unit (CU) cost per method. The per-method CU
  weight table mirrors tools/alchemy_audit_client.py's own CU_WEIGHTS (that table is the
  only CU-weight precedent already reviewed in this repo; this file does not invent a
  new one).
- Single-run CU hard cap: `run_cu_cap` constructor argument (required, no implicit
  default that could silently permit an unbounded run) enforced BEFORE each call is
  dispatched (raises RunBudgetExceeded, not after the CU is spent).
- Monthly guard: `check_monthly_guard()` sums this key's OWN audit ledger
  (BSC_ALCHEMY_AUDIT.jsonl, endpoint_alias == "alchemy-bsc-key2" only) for the current
  UTC calendar month, linearly extrapolates that usage to month-end
  (used_so_far / elapsed_days_inclusive * days_in_month), and raises
  MonthlyBudgetExceeded if the projection (plus any `planned_additional_cu` the caller
  is about to spend) would exceed `threshold_frac` (default 0.55) of
  MONTHLY_CU_TOTAL_ALCHEMY_FREE_TIER (30,000,000). This is a STARTUP gate a caller
  invokes once before a large batch of quotes, not a per-call check -- summing the whole
  ledger on every eth_call would be needlessly slow and is not what "外推到月底" (project
  to month-end) means operationally.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
AUDIT_LOG_FILE = ROOT / "reports" / "audit8" / "BSC_ALCHEMY_AUDIT.jsonl"
RPC_RAW_DIR = ROOT / "data" / "rpc_raw_bsc"

SECRETS_ENV_PATH = Path.home() / ".config" / "ats" / "secrets.env"

# BSC key env var names, in the order they are tried. KEY1/KEY3 and the RH-specific
# ATS_ALCHEMY_RH_KEY are deliberately NOT in this list -- this client must only ever be
# able to authenticate as the BSC-dedicated key.
BSC_KEY_ENV_NAMES: Tuple[str, ...] = ("ATS_ALCHEMY_BSC_KEY", "ATS_ALCHEMY_KEY2")

ALLOWED_HOST = "bnb-mainnet.g.alchemy.com"
ENDPOINT_ALIAS = "alchemy-bsc-key2"

# Mirrors tools/alchemy_audit_client.py's CU_WEIGHTS table (the only CU-weight precedent
# already reviewed in this repo). Same values, same fallback-to-26 default for any
# unlisted method.
CU_WEIGHTS: Dict[str, int] = {
    "eth_call": 26,
    "eth_getTransactionReceipt": 20,
    "eth_getTransactionByHash": 20,
    "eth_getBlockByNumber": 20,
    "eth_blockNumber": 10,
    "eth_getLogs": 60,
    "eth_chainId": 10,
    "eth_getCode": 26,
    "eth_getStorageAt": 17,
}
DEFAULT_CU_WEIGHT = 26

# Alchemy free-tier monthly CU allowance (per key), and the project hard line: a key is
# never allowed to be steered toward more than this fraction of its monthly allowance by
# a batch this tool starts.
MONTHLY_CU_TOTAL_ALCHEMY_FREE_TIER = 30_000_000
MONTHLY_GUARD_THRESHOLD_FRAC_DEFAULT = 0.55

DEFAULT_RATE_PER_SEC = 5.0

# Alchemy free-tier eth_getLogs is capped at a 10-block span; this client does not call
# eth_getLogs at all (BSC-forward collector's sealed WS/HTTP segments are the log
# source), but the constant is kept here as documented provenance for why
# tools/bsc_radar_scanner.py never issues eth_getLogs through this client.
ETH_GET_LOGS_MAX_BLOCK_SPAN_FREE_TIER = 10


class RunBudgetExceeded(RuntimeError):
    pass


class MonthlyBudgetExceeded(RuntimeError):
    pass


class DisallowedHostError(RuntimeError):
    pass


def _load_bsc_key_from_secrets_file(path: Path) -> Optional[str]:
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            found: Dict[str, str] = {}
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip("'").strip('"')
                if k in BSC_KEY_ENV_NAMES and v:
                    found[k] = v
            for name in BSC_KEY_ENV_NAMES:
                if name in found:
                    return found[name]
    except OSError:
        return None
    return None


def load_bsc_key() -> str:
    """Resolves the BSC Alchemy key from secrets.env first, then the environment.
    Raises RuntimeError (does not fall back to any other key) if neither has it."""
    from_file = _load_bsc_key_from_secrets_file(SECRETS_ENV_PATH)
    if from_file:
        return from_file
    for name in BSC_KEY_ENV_NAMES:
        val = os.environ.get(name)
        if val and val.strip():
            return val.strip()
    raise RuntimeError(
        "Missing BSC Alchemy key: none of "
        f"{', '.join(BSC_KEY_ENV_NAMES)} found in {SECRETS_ENV_PATH} or the environment. "
        "Refusing to start (this client must never fall back to ATS_ALCHEMY_KEY1/KEY3)."
    )


class BSCAlchemyClient:
    def __init__(
        self,
        run_cu_cap: int,
        key: Optional[str] = None,
        rate_per_sec: float = DEFAULT_RATE_PER_SEC,
        allowed_host: str = ALLOWED_HOST,
        audit_log_file: Path = AUDIT_LOG_FILE,
        raw_dir: Path = RPC_RAW_DIR,
        http_opener: Optional[Callable[[urllib.request.Request, float], Tuple[int, bytes]]] = None,
    ):
        if run_cu_cap is None or run_cu_cap <= 0:
            raise ValueError("run_cu_cap must be a positive integer (single-run CU hard cap)")
        self.key = key if key is not None else load_bsc_key()
        # The allowlist is the fixed module constant ALLOWED_HOST, not whatever value a
        # caller happens to pass as `allowed_host` -- checking a self-constructed URL's
        # host against the same value used to build it would be vacuous (it can never
        # fail). This guards against a future refactor accidentally pointing the BSC
        # client at a different Alchemy endpoint (e.g. the RH one) by changing the
        # `allowed_host` default or call site.
        if allowed_host != ALLOWED_HOST:
            raise DisallowedHostError(
                f"BSCAlchemyClient host allowlist violation: allowed_host={allowed_host!r} "
                f"is not the sanctioned BSC endpoint host {ALLOWED_HOST!r}"
            )
        self.allowed_host = allowed_host
        self.url = f"https://{allowed_host}/v2/{self.key}"
        host = urlsplit(self.url).hostname
        if host != allowed_host:
            raise DisallowedHostError(
                f"BSCAlchemyClient host allowlist violation: constructed URL host {host!r} "
                f"!= allowed_host {allowed_host!r}"
            )
        if rate_per_sec <= 0:
            raise ValueError("rate_per_sec must be > 0")
        self.min_interval_sec = 1.0 / rate_per_sec
        self.run_cu_cap = run_cu_cap
        self.run_cu_used = 0
        self.last_call_time = 0.0
        self.req_counter = 0
        self.audit_log_file = Path(audit_log_file)
        self.raw_dir = Path(raw_dir)
        self.audit_log_file.parent.mkdir(parents=True, exist_ok=True)
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        # Injected transport for zero-network tests. Default performs the real HTTP call.
        self._http_opener = http_opener or self._real_http_opener
        self._block_cache: Dict[str, Dict[str, Any]] = {}

    # -- transport -----------------------------------------------------------------
    @staticmethod
    def _real_http_opener(req: urllib.request.Request, timeout: float) -> Tuple[int, bytes]:
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    # -- CU / budget accounting ------------------------------------------------------
    def get_monthly_cu_used(self, now: Optional[datetime] = None) -> Tuple[int, int, int]:
        """Sums cu_cost for THIS key's audit entries (endpoint_alias == ENDPOINT_ALIAS)
        whose timestamp_utc falls in the current UTC calendar month.
        Returns (used_cu_this_month, elapsed_days_inclusive, days_in_month)."""
        now = now or datetime.now(timezone.utc)
        year, month = now.year, now.month
        days_in_month = calendar.monthrange(year, month)[1]
        elapsed_days_inclusive = now.day
        used = 0
        if self.audit_log_file.exists():
            with open(self.audit_log_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if rec.get("endpoint_alias") != ENDPOINT_ALIAS:
                        continue
                    ts = rec.get("timestamp_utc")
                    if not ts:
                        continue
                    try:
                        rec_dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                    except Exception:
                        continue
                    if rec_dt.year == year and rec_dt.month == month:
                        used += int(rec.get("cu_cost", 0))
        return used, elapsed_days_inclusive, days_in_month

    def check_monthly_guard(
        self,
        planned_additional_cu: int = 0,
        threshold_frac: float = MONTHLY_GUARD_THRESHOLD_FRAC_DEFAULT,
        monthly_total: int = MONTHLY_CU_TOTAL_ALCHEMY_FREE_TIER,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """Startup guard for a large batch run (NOT a per-call check). Extrapolates this
        key's own CU usage to month-end and refuses (raises MonthlyBudgetExceeded) if the
        projection plus planned_additional_cu would exceed threshold_frac of
        monthly_total. Returns the computed projection dict when it passes, so callers
        can log the exact numbers that let the run proceed."""
        used, elapsed_days, days_in_month = self.get_monthly_cu_used(now=now)
        projected_month_end_cu = (used / elapsed_days) * days_in_month if elapsed_days > 0 else float(used)
        threshold_cu = threshold_frac * monthly_total
        projected_with_plan = projected_month_end_cu + planned_additional_cu
        result = {
            "used_cu_this_month": used,
            "elapsed_days_inclusive": elapsed_days,
            "days_in_month": days_in_month,
            "projected_month_end_cu": round(projected_month_end_cu, 2),
            "planned_additional_cu": planned_additional_cu,
            "projected_with_plan_cu": round(projected_with_plan, 2),
            "threshold_frac": threshold_frac,
            "monthly_total": monthly_total,
            "threshold_cu": round(threshold_cu, 2),
            "passed": projected_with_plan <= threshold_cu,
        }
        if not result["passed"]:
            raise MonthlyBudgetExceeded(
                f"MONTHLY_CU_GUARD_TRIPPED: used_so_far={used} CU over {elapsed_days}/{days_in_month} days "
                f"of the month projects to {projected_month_end_cu:.0f} CU by month-end; adding this run's "
                f"planned {planned_additional_cu} CU -> {projected_with_plan:.0f} CU, which exceeds "
                f"{threshold_frac:.0%} of the {monthly_total:,} CU monthly allowance "
                f"({threshold_cu:.0f} CU). Refusing to start."
            )
        return result

    # -- core RPC --------------------------------------------------------------------
    def call_raw(self, method: str, params: list, timeout: float = 15.0) -> Dict[str, Any]:
        cu_cost = CU_WEIGHTS.get(method, DEFAULT_CU_WEIGHT)

        if self.run_cu_used + cu_cost > self.run_cu_cap:
            raise RunBudgetExceeded(
                f"RUN_CU_CAP_EXCEEDED: {self.run_cu_used} + {cu_cost} ({method}) > {self.run_cu_cap}"
            )

        now = time.time()
        elapsed = now - self.last_call_time
        if elapsed < self.min_interval_sec:
            time.sleep(self.min_interval_sec - elapsed)
        self.last_call_time = time.time()

        self.req_counter += 1
        payload_obj = {"jsonrpc": "2.0", "id": self.req_counter, "method": method, "params": params}
        payload_bytes = json.dumps(payload_obj).encode("utf-8")
        req = urllib.request.Request(
            self.url,
            data=payload_bytes,
            headers={"Content-Type": "application/json", "User-Agent": "ATS-R14-BSCRADAR-Client/1.0"},
        )

        t0 = time.time()
        http_status, raw_bytes = self._http_opener(req, timeout)
        latency_ms = (time.time() - t0) * 1000.0

        result_data = None
        error_data = None
        try:
            parsed = json.loads(raw_bytes.decode("utf-8", errors="replace"))
            result_data = parsed.get("result")
            error_data = parsed.get("error")
        except Exception as exc:
            error_data = f"non-JSON response: {exc}"

        resp_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        self.run_cu_used += cu_cost

        raw_path_rel = None
        if len(raw_bytes) > 8192:
            raw_file = self.raw_dir / f"{resp_sha256}.json"
            if not raw_file.exists():
                with open(raw_file, "wb") as rf:
                    rf.write(raw_bytes)
            raw_path_rel = str(raw_file.relative_to(ROOT))

        result_preview = None
        if result_data is not None:
            preview_str = str(result_data)
            result_preview = preview_str[:120] if len(preview_str) > 120 else preview_str

        audit_entry = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "endpoint_alias": ENDPOINT_ALIAS,
            "method": method,
            "params": params,
            "cu_cost": cu_cost,
            "run_cu_used_after": self.run_cu_used,
            "latency_ms": round(latency_ms, 2),
            "http_status": http_status,
            "error": error_data,
            "response_sha256": resp_sha256,
            "raw_storage_path": raw_path_rel,
            "result_preview": result_preview,
        }
        with open(self.audit_log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(audit_entry) + "\n")

        return {
            "ok": (http_status == 200 and error_data is None),
            "http_status": http_status,
            "latency_ms": latency_ms,
            "result": result_data,
            "error": error_data,
            "sha256": resp_sha256,
            "cu_cost": cu_cost,
        }

    # -- convenience wrappers ---------------------------------------------------------
    def get_block_by_number(self, block_num: int) -> Optional[Dict[str, Any]]:
        hex_b = hex(block_num)
        if hex_b in self._block_cache:
            return self._block_cache[hex_b]
        res = self.call_raw("eth_getBlockByNumber", [hex_b, False])
        if res.get("ok") and res.get("result"):
            self._block_cache[hex_b] = res["result"]
            return res["result"]
        return None

    def eth_call(self, to_addr: str, data_hex: str, block_ref: Any, state_override: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        params: list = [{"to": to_addr.lower(), "data": data_hex}, block_ref]
        if state_override is not None:
            params.append(state_override)
        return self.call_raw("eth_call", params)

    def eth_chain_id(self) -> Dict[str, Any]:
        return self.call_raw("eth_chainId", [])

    def eth_get_code(self, addr: str, block_ref: Any = "latest") -> Dict[str, Any]:
        return self.call_raw("eth_getCode", [addr.lower(), block_ref])

    def eth_block_number(self) -> Dict[str, Any]:
        return self.call_raw("eth_blockNumber", [])

    def eth_get_transaction_by_hash(self, tx_hash: str) -> Dict[str, Any]:
        return self.call_raw("eth_getTransactionByHash", [tx_hash.lower()])
