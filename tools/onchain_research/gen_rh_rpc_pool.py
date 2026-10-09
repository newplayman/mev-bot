#!/usr/bin/env python3
"""Shared verified public HTTP RH RPC pool client.

Features:
- Pure Python standard library (urllib, sqlite3, json, time).
- Method allowlist for safe read-only operations.
- Cross-process endpoint rate pacing via SQLite:
  * Timestamps captured AFTER acquiring exclusive lock.
  * Future slot reservation coordinates exact spacing across multiple processes.
  * Fails closed on SQLite errors (no silent degradation to in-process memory).
  * In-process pacing only when db_path is explicitly None (not concurrency-safe).
- Cross-process cooldown & 429 exponential backoff tracking in SQLite.
- Strict capability-aware routing (historical state, getLogs span).
  * Never bypasses capabilities or cooldown on empty candidates.
  * Explicitly waits for earliest capable cooled endpoint or raises clear error without RPC.
- Research priority: prefers Pocket and dRPC over official production RPC.
- Alchemy explicit opt-in and chainId verification (never auto-enabled by env existence).
- Strict secret redaction on URLs and exceptions (sanitizes urllib errors to type/alias/code).
- Conservative rate limits: <= 2.0 rps default budget, hard cap <= 5.0 rps.
"""

import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ALLOWED_METHODS = frozenset({
    "eth_chainId",
    "eth_blockNumber",
    "eth_call",
    "eth_getCode",
    "eth_getLogs",
    "eth_getBalance",
    "eth_getTransactionReceipt",
    "eth_getTransactionByHash",
    "eth_getBlockByNumber",
    "eth_estimateGas",
})

DEFAULT_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "rh_rpc_pool.json")
DEFAULT_PACING_DB = "/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/pacing.db"


class PacerError(RuntimeError):
    """Raised when SQLite pacer fails closed."""
    pass


class NoCapableEndpointError(RuntimeError):
    """Raised when no enabled endpoint matches required capabilities."""
    pass


class AllEndpointsInCooldownError(RuntimeError):
    """Raised when all capable endpoints are currently in cooldown."""
    pass


class AlchemyEnvFileError(ValueError):
    """A designated plain-text env file did not contain one safe target value."""

    def __init__(self, reason_code: str):
        super().__init__(reason_code)
        self.reason_code = reason_code


def read_single_env_value(env_file: str, variable: str) -> str:
    """Read one simple assignment without evaluating any env-file content.

    Other lines and values are ignored. The target must occur exactly once and
    have a single-line URL value, optionally wrapped in one matching quote pair.
    """
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", variable):
        raise AlchemyEnvFileError("invalid_variable_name")
    try:
        lines = Path(env_file).expanduser().read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        raise AlchemyEnvFileError("env_file_unreadable") from None

    values: List[str] = []
    target_prefix = re.compile(rf"^(?:export[ \t]+)?{re.escape(variable)}(?=$|[ \t=])")
    for line in lines:
        text = line.strip()
        if not text or text.startswith("#"):
            continue
        match = re.fullmatch(r"(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*=(.*)", text)
        if not match:
            if target_prefix.match(text):
                raise AlchemyEnvFileError("target_assignment_ambiguous")
            # This is not shell input: unrelated or malformed lines are never executed.
            continue
        if match.group(1) != variable:
            continue

        rhs = match.group(2).strip()
        if not rhs:
            raise AlchemyEnvFileError("target_value_empty")
        if rhs[0] in "'\"":
            quote = rhs[0]
            if len(rhs) < 2 or rhs[-1] != quote or quote in rhs[1:-1]:
                raise AlchemyEnvFileError("target_value_ambiguous")
            value = rhs[1:-1]
            if any(ch.isspace() for ch in value) or any(ch in value for ch in "\\$`"):
                raise AlchemyEnvFileError("target_value_ambiguous")
        else:
            if (any(ch.isspace() for ch in rhs) or any(ch in rhs for ch in "'\"\\$`")):
                raise AlchemyEnvFileError("target_value_ambiguous")
            value = rhs
        if not value.startswith(("https://", "http://")):
            raise AlchemyEnvFileError("target_value_invalid_scheme")
        values.append(value)

    if not values:
        raise AlchemyEnvFileError("target_missing")
    if len(values) != 1:
        raise AlchemyEnvFileError("target_duplicate")
    return values[0]


def redact_secret_url(url: Optional[str]) -> str:
    """Redact sensitive API keys, tokens, or credentials from URL strings."""
    if not url:
        return ""
    # Redact user:pass@ credentials
    redacted = re.sub(r"(https?://)[^:@/]+:[^@/]+@", r"\1<REDACTED>@", url)
    # Redact path segments like /v2/<key> or /v3/<key> or /api/<key>
    redacted = re.sub(r"(/(?:v2|v3|api)/)[a-zA-Z0-9_\-]+", r"\1<REDACTED>", redacted)
    # Redact query params like ?key=... or ?apiKey=... or ?token=... or ?secret=...
    redacted = re.sub(r"([?&](?:key|apiKey|token|secret|auth)=)[^&]+", r"\1<REDACTED>", redacted, flags=re.IGNORECASE)
    return redacted


def sanitize_exception(e: Exception, alias: str) -> str:
    """Sanitize exception representation to type/alias/code without secret URLs."""
    if isinstance(e, urllib.error.HTTPError):
        return f"HTTPError_{e.code}:{alias}"
    elif isinstance(e, urllib.error.URLError):
        reason_type = type(e.reason).__name__ if hasattr(e, "reason") and e.reason else "UnknownReason"
        return f"URLError_{reason_type}:{alias}"
    else:
        return f"{type(e).__name__}:{alias}"


class EndpointPacer:
    """Cross-process rate pacer coordinating endpoint pacing and cooldown in SQLite.

    Fail-closed policy:
    If db_path is configured, all operations MUST succeed against SQLite.
    If a database error occurs (lock failure, busy timeout, disk error), it fails closed
    by raising PacerError. It NEVER secretly degrades to in-process memory.
    """

    def __init__(
        self,
        db_path: Optional[str] = DEFAULT_PACING_DB,
        hard_cap_rps: float = 5.0,
        timeout_s: float = 5.0,
    ):
        self.db_path = db_path
        self.hard_cap_rps = min(float(hard_cap_rps), 5.0)
        self.timeout_s = float(timeout_s)
        self._in_process_timestamps: Dict[str, float] = {}
        self._in_process_cooldown: Dict[str, float] = {}
        self._in_process_errors: Dict[str, int] = {}
        self.is_cross_process_safe = (db_path is not None)

        if self.db_path:
            self._init_sqlite()

    def _init_sqlite(self) -> None:
        """Initialize SQLite schema. Avoid changing journal mode on every process start."""
        try:
            os.makedirs(os.path.dirname(os.path.abspath(self.db_path)), exist_ok=True)
            with sqlite3.connect(self.db_path, timeout=self.timeout_s) as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS endpoint_state (
                        alias TEXT PRIMARY KEY,
                        last_request_time REAL NOT NULL,
                        cooldown_until REAL NOT NULL DEFAULT 0.0,
                        consecutive_errors INTEGER NOT NULL DEFAULT 0
                    );
                """)
                conn.commit()
        except Exception as e:
            raise PacerError(f"EndpointPacer failed to initialize SQLite DB at '{self.db_path}': {type(e).__name__}") from e

    def wait_and_mark(self, alias: str, target_rps: float) -> float:
        """Enforces rate limit gap. Timestamps captured AFTER acquiring lock.

        Schedules next slot to enforce inter-request gap across multiple processes.
        Fails closed on SQLite errors.
        """
        effective_rps = min(float(target_rps), self.hard_cap_rps)
        if effective_rps <= 0:
            effective_rps = 1.0
        gap_s = 1.0 / effective_rps

        if self.db_path:
            return self._wait_sqlite(alias, gap_s)
        else:
            return self._wait_in_process(alias, gap_s)

    def _wait_sqlite(self, alias: str, gap_s: float) -> float:
        """Reserve slot under EXCLUSIVE lock, commit slot, and sleep outside DB lock."""
        conn = None
        scheduled_time = None
        try:
            conn = sqlite3.connect(self.db_path, timeout=self.timeout_s)
            conn.isolation_level = None  # Autocommit mode to manage BEGIN EXCLUSIVE manually
            cursor = conn.cursor()
            cursor.execute("BEGIN EXCLUSIVE")

            # Timestamp captured AFTER lock acquisition
            now = time.time()
            cursor.execute("SELECT last_request_time FROM endpoint_state WHERE alias = ?", (alias,))
            row = cursor.fetchone()
            if row:
                last_time = float(row[0])
                scheduled_time = max(now, last_time + gap_s)
            else:
                scheduled_time = now

            cursor.execute("""
                INSERT INTO endpoint_state (alias, last_request_time, cooldown_until, consecutive_errors)
                VALUES (?, ?, 0.0, 0)
                ON CONFLICT(alias) DO UPDATE SET last_request_time = excluded.last_request_time
            """, (alias, scheduled_time))
            cursor.execute("COMMIT")
        except sqlite3.OperationalError as e:
            if conn:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
            # FAIL CLOSED: Never fall back to in-process memory when db_path is specified!
            raise PacerError(f"EndpointPacer fail-closed: SQLite lock error on '{alias}': {type(e).__name__}") from e
        except Exception as e:
            if conn:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
            raise PacerError(f"EndpointPacer fail-closed: SQLite error on '{alias}': {type(e).__name__}") from e
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

        # Sleep outside DB lock until scheduled time
        now_after_commit = time.time()
        sleep_duration = scheduled_time - now_after_commit
        if sleep_duration > 0:
            time.sleep(sleep_duration)

        return scheduled_time

    def _wait_in_process(self, alias: str, gap_s: float) -> float:
        now = time.time()
        last_time = self._in_process_timestamps.get(alias, 0.0)
        scheduled_time = max(now, last_time + gap_s)
        self._in_process_timestamps[alias] = scheduled_time
        sleep_duration = scheduled_time - now
        if sleep_duration > 0:
            time.sleep(sleep_duration)
        return scheduled_time

    def get_cooldown_until(self, alias: str) -> float:
        """Get expiration timestamp of endpoint cooldown. Fails closed on DB error."""
        if not self.db_path:
            return self._in_process_cooldown.get(alias, 0.0)

        try:
            with sqlite3.connect(self.db_path, timeout=self.timeout_s) as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT cooldown_until FROM endpoint_state WHERE alias = ?", (alias,))
                row = cursor.fetchone()
                return float(row[0]) if row else 0.0
        except Exception as e:
            raise PacerError(f"EndpointPacer fail-closed: get_cooldown error on '{alias}': {type(e).__name__}") from e

    def record_cooldown(
        self,
        alias: str,
        base_s: float = 5.0,
        multiplier: float = 2.0,
        is_429: bool = False,
    ) -> float:
        """Record failure and advance exponential cooldown. Coordinates cross-process."""
        if not self.db_path:
            err_count = self._in_process_errors.get(alias, 0) + 1
            self._in_process_errors[alias] = err_count
            backoff = base_s * (multiplier ** min(err_count - 1, 4))
            if is_429:
                backoff = max(backoff, 10.0)
            until = time.time() + backoff
            self._in_process_cooldown[alias] = until
            return until

        conn = None
        try:
            conn = sqlite3.connect(self.db_path, timeout=self.timeout_s)
            conn.isolation_level = None
            cursor = conn.cursor()
            cursor.execute("BEGIN EXCLUSIVE")

            now = time.time()
            cursor.execute("SELECT consecutive_errors FROM endpoint_state WHERE alias = ?", (alias,))
            row = cursor.fetchone()
            err_count = (int(row[0]) if row else 0) + 1

            backoff = base_s * (multiplier ** min(err_count - 1, 4))
            if is_429:
                backoff = max(backoff, 10.0)
            until = now + backoff

            cursor.execute("""
                INSERT INTO endpoint_state (alias, last_request_time, cooldown_until, consecutive_errors)
                VALUES (?, 0.0, ?, ?)
                ON CONFLICT(alias) DO UPDATE SET
                    cooldown_until = excluded.cooldown_until,
                    consecutive_errors = excluded.consecutive_errors
            """, (alias, until, err_count))
            cursor.execute("COMMIT")
            return until
        except Exception as e:
            if conn:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
            raise PacerError(f"EndpointPacer fail-closed: record_cooldown error on '{alias}': {type(e).__name__}") from e
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

    def record_success(self, alias: str) -> None:
        """Reset consecutive errors count upon successful response."""
        if not self.db_path:
            self._in_process_errors[alias] = 0
            return

        conn = None
        try:
            conn = sqlite3.connect(self.db_path, timeout=self.timeout_s)
            conn.isolation_level = None
            cursor = conn.cursor()
            cursor.execute("BEGIN EXCLUSIVE")
            cursor.execute("""
                INSERT INTO endpoint_state (alias, last_request_time, cooldown_until, consecutive_errors)
                VALUES (?, 0.0, 0.0, 0)
                ON CONFLICT(alias) DO UPDATE SET consecutive_errors = 0
            """, (alias,))
            cursor.execute("COMMIT")
        except Exception as e:
            if conn:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
            raise PacerError(f"EndpointPacer fail-closed: record_success error on '{alias}': {type(e).__name__}") from e
        finally:
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass


class RhRpcPool:
    """Verified RPC Pool for Robinhood Chain (chainId 4663)."""

    def __init__(
        self,
        config_path: Optional[str] = None,
        config_dict: Optional[Dict[str, Any]] = None,
        pacing_db: Optional[str] = DEFAULT_PACING_DB,
        opt_in_alchemy: bool = False,
        alchemy_env_file: Optional[str] = None,
        wait_for_cooldown: bool = False,
        max_cooldown_wait_s: float = 30.0,
    ):
        if config_dict:
            # Deepcopy-like dictionary
            self.config = json.loads(json.dumps(config_dict))
        else:
            path = config_path or DEFAULT_CONFIG_PATH
            with open(path, "r", encoding="utf-8") as f:
                self.config = json.load(f)

        self.chain_id = int(self.config.get("chain_id", 4663))
        self.chain_id_hex = self.config.get("chain_id_hex", "0x1237").lower()
        self.defaults = self.config.get("defaults", {})
        self.hard_cap_rps = min(float(self.defaults.get("hard_cap_rps", 5.0)), 5.0)
        self.default_rps = float(self.defaults.get("default_rps", 2.0))
        self.timeout_s = float(self.defaults.get("timeout_s", 10.0))
        self.max_retries = int(self.defaults.get("max_retries", 3))
        self.cooldown_base_s = float(self.defaults.get("cooldown_base_s", 5.0))
        self.cooldown_multiplier = float(self.defaults.get("cooldown_multiplier", 2.0))
        self.user_agent = self.config.get("user_agent", "mev-research-rg02/1.0 (read-only)")

        self.wait_for_cooldown = wait_for_cooldown
        self.max_cooldown_wait_s = max_cooldown_wait_s
        self.alchemy_env_file = alchemy_env_file

        self.pacer = EndpointPacer(db_path=pacing_db, hard_cap_rps=self.hard_cap_rps)

        # Internal state tracking
        self.endpoints = list(self.config.get("endpoints", []))

        # Telemetry / metrics tracking
        self.stats = {
            "total_requests": 0,
            "successful_requests": 0,
            "fallback_events": 0,
            "fallback_reasons": {},  # reason -> count
            "endpoint_attempts": {},  # alias -> count
            "endpoint_successes": {},  # alias -> count
            "alchemy_attempts": 0,
            "alchemy_successes": 0,
            "alchemy_attempt_reasons": {},  # sanitized reason -> count
            "alchemy_probe_attempts": 0,
            "alchemy_probe_successes": 0,
            "alchemy_probe_reasons": {},  # startup capability probe -> count
            "alchemy_probe_failures": {},  # sanitized failure category -> count
            "alchemy_source_failures": {},  # sanitized env/config source failure -> count
        }

        # Check Alchemy configuration (explicit opt-in only)
        self._init_alchemy_endpoint(opt_in=opt_in_alchemy)

    def _init_alchemy_endpoint(self, opt_in: bool = False) -> None:
        """Inspect environment for Alchemy ONLY if explicitly opted in.

        Never auto-enables based solely on env existence.
        Reads only a configured env variable or one explicitly designated env file.
        Gated by chainId verification; unsupported/unavailable stays UNKNOWN.
        """
        for ep in self.endpoints:
            if ep.get("tier") == 2 and "alchemy" in ep.get("alias", "").lower():
                is_opted_in = opt_in or ep.get("opt_in", False)
                if not is_opted_in:
                    ep["_resolved_url"] = None
                    ep["enabled"] = False
                    ep["status"] = "UNKNOWN"
                    continue

                env_var = ep.get("env", "RPC_RH_ALCHEMY_HTTP")
                key_url = os.environ.get(env_var, "").strip()
                if not key_url and env_var not in os.environ:
                    env_file = self.alchemy_env_file or ep.get("env_file")
                    if env_file:
                        try:
                            key_url = read_single_env_value(env_file, env_var)
                        except AlchemyEnvFileError as exc:
                            failures = self.stats["alchemy_source_failures"]
                            failures[exc.reason_code] = failures.get(exc.reason_code, 0) + 1

                if not key_url:
                    ep["_resolved_url"] = None
                    ep["enabled"] = False
                    ep["status"] = "UNKNOWN"
                    continue

                # Verify chainId before enabling
                if self._verify_alchemy_chain(key_url, ep["alias"]):
                    ep["_resolved_url"] = key_url
                    ep["enabled"] = True
                    ep["status"] = "HEAD_VERIFIED"
                    caps = ep.setdefault("capabilities", {})
                    # Startup verifies only chain identity and current head.
                    caps["head_state"] = True
                    caps["eth_chainId"] = True
                    # Preserve independently verified capabilities only when
                    # they are literal True; UNKNOWN and other values fail closed.
                    caps["archive_state"] = caps.get("archive_state") is True
                    caps["eth_call"] = caps.get("eth_call") is True
                    caps["eth_getLogs"] = caps.get("eth_getLogs") is True
                else:
                    ep["_resolved_url"] = None
                    ep["enabled"] = False
                    ep["status"] = "UNKNOWN"

    def _record_alchemy_probe_failure(self, alias: str, reason: str, is_429: bool = False) -> None:
        self.pacer.record_cooldown(
            alias=alias,
            base_s=self.cooldown_base_s,
            multiplier=self.cooldown_multiplier,
            is_429=is_429,
        )
        failures = self.stats["alchemy_probe_failures"]
        failures[reason] = failures.get(reason, 0) + 1

    def _probe_cooldown_ready(self, alias: str) -> bool:
        """Honor shared cooldown; optional waits are always bounded by caller policy."""
        cooldown_until = self.pacer.get_cooldown_until(alias)
        wait_s = cooldown_until - time.time()
        if wait_s <= 0:
            return True
        if not self.wait_for_cooldown or wait_s > self.max_cooldown_wait_s:
            failures = self.stats["alchemy_probe_failures"]
            failures["shared_cooldown_skip"] = failures.get("shared_cooldown_skip", 0) + 1
            return False
        time.sleep(wait_s)
        return self.pacer.get_cooldown_until(alias) <= time.time()

    def _alchemy_probe(self, url: str, alias: str, method: str) -> Optional[str]:
        """Run one shared-paced read-only probe and honor cross-process backoff."""
        if not self._probe_cooldown_ready(alias):
            return None
        probe_reason = f"startup_capability_probe:{method}"
        self.pacer.wait_and_mark(alias, self.default_rps)
        # A peer may have recorded a cooldown while this process waited for its slot.
        if not self._probe_cooldown_ready(alias):
            return None
        self.stats["alchemy_probe_attempts"] += 1
        probe_reasons = self.stats["alchemy_probe_reasons"]
        probe_reasons[probe_reason] = probe_reasons.get(probe_reason, 0) + 1
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": []}).encode("utf-8")
        try:
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": "application/json", "User-Agent": self.user_agent},
            )
            with urllib.request.urlopen(req, timeout=5.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if not isinstance(data, dict):
                self._record_alchemy_probe_failure(alias, f"{method}:invalid_response")
                return None
            if "error" in data:
                raw_code = data["error"].get("code") if isinstance(data["error"], dict) else None
                code = raw_code if isinstance(raw_code, int) and not isinstance(raw_code, bool) else "unknown"
                is_429 = code == 429
                self._record_alchemy_probe_failure(alias, f"{method}:rpc_error_{code}", is_429=is_429)
                return None
            result = data.get("result")
            if isinstance(result, str):
                self.pacer.record_success(alias)
                self.stats["alchemy_probe_successes"] += 1
                return result
            self._record_alchemy_probe_failure(alias, f"{method}:missing_result")
            return None
        except urllib.error.HTTPError as e:
            self._record_alchemy_probe_failure(alias, f"{method}:HTTPError_{e.code}", is_429=e.code == 429)
            return None
        except Exception as e:
            self._record_alchemy_probe_failure(alias, f"{method}:{sanitize_exception(e, alias)}")
            return None

    def _verify_alchemy_chain(self, url: str, alias: str) -> bool:
        """Require chain identity and an actual head read; never infer archive/log support."""
        chain_id = self._alchemy_probe(url, alias, "eth_chainId")
        if not chain_id:
            return False
        if chain_id.lower() != self.chain_id_hex:
            self._record_alchemy_probe_failure(alias, "eth_chainId:wrong_chain_id")
            return False
        block_number = self._alchemy_probe(url, alias, "eth_blockNumber")
        if not block_number:
            return False
        if not re.fullmatch(r"0x[0-9a-fA-F]+", block_number):
            self._record_alchemy_probe_failure(alias, "eth_blockNumber:invalid_result")
            return False
        return True

    def is_method_allowed(self, method: str) -> bool:
        return method in ALLOWED_METHODS

    def get_candidate_endpoints(
        self,
        method: str,
        params: Optional[List[Any]] = None,
        block_param: Optional[Any] = None,
        span_blocks: Optional[int] = None,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Filter eligible endpoints by capability, returning (capable_endpoints, active_candidates).

        capable_endpoints: all enabled endpoints supporting required capabilities.
        active_candidates: capable endpoints not currently in cooldown, sorted by priority.
        """
        now = time.time()

        # Determine required capabilities
        is_historical = False
        if method in ("eth_call", "eth_getBalance", "eth_getCode", "eth_getStorageAt", "eth_getBlockByNumber"):
            target_block = block_param
            if method == "eth_getBlockByNumber" and params:
                target_block = params[0]
            if target_block is None and params and len(params) > 1:
                target_block = params[1]
            if target_block and isinstance(target_block, str) and target_block not in ("latest", "pending"):
                is_historical = True
            elif isinstance(target_block, int):
                is_historical = True

        is_getlogs = (method == "eth_getLogs")
        req_span = span_blocks or 0
        if is_getlogs and not span_blocks and params and len(params) > 0 and isinstance(params[0], dict):
            filter_obj = params[0]
            fb = filter_obj.get("fromBlock")
            tb = filter_obj.get("toBlock")
            if isinstance(fb, str) and fb.startswith("0x") and isinstance(tb, str) and tb.startswith("0x"):
                try:
                    req_span = int(tb, 16) - int(fb, 16)
                except ValueError:
                    pass

        capable_endpoints = []
        active_candidates = []

        for ep in self.endpoints:
            if not ep.get("enabled", True):
                continue

            caps = ep.get("capabilities", {})

            if ep.get("tier") == 2 and "alchemy" in ep.get("alias", "").lower():
                alchemy_capability = {
                    "eth_chainId": "eth_chainId",
                    "eth_blockNumber": "head_state",
                    "eth_call": "eth_call",
                    "eth_getCode": "eth_call",
                    "eth_getBalance": "eth_call",
                    "eth_getLogs": "eth_getLogs",
                    "eth_getTransactionReceipt": "eth_getTransactionReceipt",
                    "eth_getTransactionByHash": "eth_getTransactionByHash",
                    "eth_estimateGas": "eth_estimateGas",
                }.get(method)
                if alchemy_capability is None or caps.get(alchemy_capability) is not True:
                    continue

            # Capabilities must be literal True. Values like "UNKNOWN" are data,
            # not permission to route a request.
            if method == "eth_blockNumber" and caps.get("head_state") is not True:
                continue
            if method == "eth_getBlockByNumber" and not is_historical and caps.get("head_state") is not True:
                continue
            if method in ("eth_call", "eth_getCode", "eth_getBalance") and caps.get("eth_call") is not True:
                continue
            # Historical state check
            if is_historical and caps.get("archive_state") is not True:
                continue

            # getLogs check
            if is_getlogs:
                if caps.get("eth_getLogs") is not True:
                    continue
                max_span = caps.get("max_getlogs_span", 0)
                if req_span > max_span and max_span > 0:
                    continue

            capable_endpoints.append(ep)

            # Check cooldown via pacer (cross-process or in-process)
            alias = ep["alias"]
            cd_until = self.pacer.get_cooldown_until(alias)
            if now >= cd_until:
                active_candidates.append(ep)

        # Sort active candidates by priority ascending
        active_candidates.sort(key=lambda x: (x.get("tier", 0), x.get("priority", 999)))
        return capable_endpoints, active_candidates

    def record_cooldown(self, alias: str, error_reason: str, is_429: bool = False) -> None:
        """Apply exponential cooldown on error or rate-limiting via pacer."""
        self.pacer.record_cooldown(
            alias=alias,
            base_s=self.cooldown_base_s,
            multiplier=self.cooldown_multiplier,
            is_429=is_429,
        )
        self.stats["fallback_events"] += 1
        self.stats["fallback_reasons"][error_reason] = self.stats["fallback_reasons"].get(error_reason, 0) + 1

    def record_success(self, alias: str) -> None:
        """Reset consecutive error count on successful query via pacer."""
        self.pacer.record_success(alias)
        self.stats["endpoint_successes"][alias] = self.stats["endpoint_successes"].get(alias, 0) + 1

    def request(
        self,
        method: str,
        params: Optional[List[Any]] = None,
        block_param: Optional[Any] = None,
        span_blocks: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Perform a safe read-only RPC call with allowlisting, pacing, and fallback.

        Strict safety:
        - NEVER bypasses capabilities or cooldown on empty candidates.
        - Raises NoCapableEndpointError if no endpoint matches capabilities.
        - Waits explicitly or raises AllEndpointsInCooldownError if all capable are cooled.
        - Sanitizes all exceptions to avoid secret leaks.
        """
        if not self.is_method_allowed(method):
            raise ValueError(f"Method '{method}' is not in allowed read-only RPC methods.")

        params = params or []
        self.stats["total_requests"] += 1

        capable_endpoints, candidates = self.get_candidate_endpoints(method, params, block_param, span_blocks)

        if not capable_endpoints:
            raise NoCapableEndpointError(
                f"No capable RPC endpoint available for '{method}' (archive_state or getLogs span mismatch)."
            )

        if not candidates:
            # All capable endpoints are in cooldown
            earliest_time = min(self.pacer.get_cooldown_until(ep["alias"]) for ep in capable_endpoints)
            now = time.time()
            wait_time = earliest_time - now
            if self.wait_for_cooldown and 0 < wait_time <= self.max_cooldown_wait_s:
                time.sleep(wait_time)
                # Re-fetch active candidates
                _, candidates = self.get_candidate_endpoints(method, params, block_param, span_blocks)

            if not candidates:
                raise AllEndpointsInCooldownError(
                    f"All capable endpoints for '{method}' are currently in cooldown until {earliest_time:.2f} (now={now:.2f})."
                )

        last_error = None
        cooldown_skipped_until = 0.0
        prior_failures = []
        for ep in candidates:
            alias = ep["alias"]
            url = ep.get("_resolved_url") or ep.get("url")
            if not url:
                continue

            self.stats["endpoint_attempts"][alias] = self.stats["endpoint_attempts"].get(alias, 0) + 1
            rps = ep.get("rps", self.default_rps)

            # Cross-process pacing (fails closed if SQLite errors)
            self.pacer.wait_and_mark(alias, rps)
            # Another process may have recorded a 429 while this process was
            # waiting for its shared request slot. Recheck immediately before
            # opening the socket so a stale candidate cannot bypass cooldown.
            cooldown_until = self.pacer.get_cooldown_until(alias)
            if cooldown_until > time.time():
                cooldown_skipped_until = max(cooldown_skipped_until, cooldown_until)
                prior_failures.append("higher_priority_cooldown")
                continue

            is_alchemy = ep.get("tier") == 2 and "alchemy" in alias.lower()
            if is_alchemy:
                reason = "no_higher_priority_candidate" if not prior_failures else "after_" + ",".join(prior_failures)
                self.stats["alchemy_attempts"] += 1
                reasons = self.stats["alchemy_attempt_reasons"]
                reasons[reason] = reasons.get(reason, 0) + 1

            try:
                body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode("utf-8")
                req = urllib.request.Request(
                    url,
                    data=body,
                    headers={"Content-Type": "application/json", "User-Agent": self.user_agent},
                )
                with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                    raw_data = resp.read().decode("utf-8")
                    data = json.loads(raw_data)

                if "error" in data:
                    raw_err_code = data["error"].get("code")
                    err_code = raw_err_code if isinstance(raw_err_code, int) and not isinstance(raw_err_code, bool) else "unknown"
                    sanitized_reason = f"rpc_error_{err_code}:{alias}"
                    self.record_cooldown(alias, sanitized_reason)
                    # Provider messages may echo credential-bearing URLs or request data.
                    last_error = f"RPC error {err_code} on {alias}"
                    prior_failures.append(f"{alias}:rpc_error_{err_code}")
                    continue

                self.record_success(alias)
                self.stats["successful_requests"] += 1
                if is_alchemy:
                    self.stats["alchemy_successes"] += 1
                return data

            except urllib.error.HTTPError as e:
                is_429 = (e.code == 429)
                reason = f"http_{e.code}:{alias}"
                self.record_cooldown(alias, reason, is_429=is_429)
                last_error = f"HTTP {e.code} on {alias}"
                prior_failures.append(f"{alias}:http_{e.code}")
                continue
            except Exception as e:
                reason = sanitize_exception(e, alias)
                self.record_cooldown(alias, reason)
                last_error = reason
                prior_failures.append(reason)
                continue

        if last_error is None and cooldown_skipped_until:
            raise AllEndpointsInCooldownError(
                f"All remaining candidates for '{method}' entered cooldown before request; "
                f"earliest retry at {cooldown_skipped_until:.2f}."
            )
        raise RuntimeError(f"All candidate endpoints failed for {method}. Last error: {last_error}")

    def get_fallback_share(self) -> float:
        """Legacy generic endpoint-failure events per request; this is not Alchemy usage."""
        total = self.stats["total_requests"]
        if total == 0:
            return 0.0
        return self.stats["fallback_events"] / float(total)

    def get_alchemy_attempt_share(self) -> float:
        """Alchemy RPC attempts per logical request (may exceed 1 with retries)."""
        total = self.stats["total_requests"]
        return self.stats["alchemy_attempts"] / float(total) if total else 0.0


def main():
    """CLI smoke test and capability inspection."""
    pool = RhRpcPool()
    print(f"RhRpcPool initialized. Chain ID: {pool.chain_id} ({pool.chain_id_hex})")
    print(f"Cross-process SQLite safe: {pool.pacer.is_cross_process_safe}")
    print(f"Active endpoints: {[ep['alias'] for ep in pool.endpoints if ep.get('enabled')]}")

    try:
        res = pool.request("eth_blockNumber")
        bn = int(res["result"], 16)
        print(f"Latest RH blockNumber: {bn} (hex {res['result']})")
    except Exception as e:
        print(f"Query error: {e}")


if __name__ == "__main__":
    main()
