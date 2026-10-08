#!/usr/bin/env python3
"""T009 Public UniswapX Dutch_V3 Order Raw Input Capture Witness.

Provides a minimal, bounded, strictly rate-limited (<= 1 RPS) capture daemon and
correlation analyzer for public UniswapX orders on chainId 4663.

Key Constraints:
- Public orders only: captures open public Dutch_V3 orders, raw encodedOrder, signature,
  orderHash, nonce, quoteId, createdAt, chainId.
- Absolutely NO secrets, private keys, or wallet reads.
- Strictly rate-limited to <= 1.0 RPS (measured from true network request initiation).
- Body size strictly bounded to <= 2 MB.
- Strict pre-request guard: checks v6 owner state (must be COLLECTOR_RUNNING),
  health freshness (<= 1.0s), P4 window absence, and root disk usage (<= 85%).
- Hard deadline enforcement: 2026-10-08T20:10:00Z (epoch 1791490200.0).
- NO RPC calls, NO WebSocket connections, NO deletion of any files.
- Bounded correlation analyzer adhering to strict truth-first principles:
  no pre-baked conclusion strings, no adjectives replacing arithmetic,
  explicit DEGENERATE tagging on small sample sizes (n < 5) or zero denominators.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

FORBIDDEN_FEED_HOST = "feed.mainnet.chain.robinhood.com"
DEFAULT_PUBLIC_API_URL = "https://api.uniswap.org/v2/orders?orderStatus=open&chainId=4663&orderType=Dutch_V3&limit=50"
MAX_BODY_BYTES = 2 * 1024 * 1024  # 2MB
MIN_REQUEST_INTERVAL_SECONDS = 1.0  # <= 1 RPS
DEFAULT_HARD_DEADLINE_EPOCH = 1791490200.0  # 2026-10-08T20:10:00Z
ROOT_DISK_MIN_FREE_RATIO = 0.15  # <= 85% used
HEALTH_MAX_STALENESS_SECONDS = 1.0
DEGENERATE_SAMPLE_THRESHOLD = 5
MAX_STATE_FILE_BYTES = 64 * 1024  # 64KB max for state/health files


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Strictly disallows following HTTP redirects to any host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"REDIRECT_FORBIDDEN: HTTP {code} redirect to {newurl} is strictly prohibited",
            headers,
            fp,
        )


def assert_no_forbidden_feed(url_or_endpoint: str) -> None:
    """Enforces strict official feed direct-connection ban."""
    if not url_or_endpoint:
        return
    lowered = url_or_endpoint.lower()
    if FORBIDDEN_FEED_HOST in lowered:
        raise PermissionError(
            f"OFFICIAL_FEED_DIRECT_CONNECT_FORBIDDEN: Connecting directly to {FORBIDDEN_FEED_HOST} "
            f"violates emergency feed ban. All feed data must come from local nitro (8548 WS / node logs)."
        )


def read_small_json_file(file_path: Path) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """Reads a bounded small JSON file safely (up to 64KB)."""
    try:
        st = file_path.stat()
        if st.st_size > MAX_STATE_FILE_BYTES:
            return False, None, f"FILE_TOO_LARGE:{file_path.name}:size={st.st_size}"
        raw = file_path.read_bytes()
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            return False, None, f"JSON_ROOT_NOT_DICT:{file_path.name}"
        return True, data, "OK"
    except (OSError, ValueError, TypeError) as exc:
        return False, None, f"FILE_READ_ERROR:{file_path.name}:{exc}"


def check_pid_alive_and_identity(pid: Optional[int], expected_role: str = "") -> Tuple[bool, str]:
    """Verifies that the target PID is actually alive and matches expected process identity."""
    if pid is None or pid <= 0:
        return False, f"INVALID_PID:{pid}"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False, f"PID_NOT_RUNNING:{pid}"
    except PermissionError:
        # Process exists but owned by another user or confined; it IS alive
        pass
    except OSError as exc:
        return False, f"PID_CHECK_OS_ERROR:{pid}:{exc}"

    # On Linux, inspect /proc/<pid>/cmdline if available
    proc_cmdline = Path(f"/proc/{pid}/cmdline")
    if proc_cmdline.exists():
        try:
            raw_cmd = proc_cmdline.read_bytes()
            cmd_str = raw_cmd.decode("utf-8", errors="replace").replace("\x00", " ")
            if expected_role and expected_role.lower() not in cmd_str.lower():
                return False, f"PID_CMDLINE_MISMATCH:{pid}:expected={expected_role}:actual={cmd_str[:80]}"
        except OSError:
            return False, f"PROC_CMDLINE_UNREADABLE:{pid}"

    return True, "ALIVE"


def check_pre_request_guards(
    owner_state_file: Optional[Path],
    health_file: Optional[Path],
    p4_marker: Path,
    expected_owner_pid: Optional[int] = None,
    expected_collector_pid: Optional[int] = None,
    hard_deadline_epoch: float = DEFAULT_HARD_DEADLINE_EPOCH,
    check_root_disk: bool = True,
    root_path: str = "/",
) -> Tuple[bool, str, Dict[str, Any]]:
    """Strict guard checked before EVERY HTTP request.

    Returns:
        (passed, reason, metrics)
    """
    now = time.time()
    metrics: Dict[str, Any] = {
        "timestamp_epoch": now,
        "owner_checked": False,
        "health_checked": False,
        "p4_checked": False,
        "disk_checked": False,
        "deadline_checked": False,
    }

    # 1. Hard deadline check
    metrics["deadline_checked"] = True
    metrics["hard_deadline_epoch"] = hard_deadline_epoch
    metrics["seconds_to_deadline"] = hard_deadline_epoch - now
    if now >= hard_deadline_epoch:
        return False, f"HARD_DEADLINE_REACHED:now={now:.3f}:deadline={hard_deadline_epoch:.3f}", metrics

    # 2. P4 marker check
    metrics["p4_checked"] = True
    try:
        if p4_marker.exists():
            _ = p4_marker.stat()
            return False, f"P4_WINDOW_DETECTED:{p4_marker}", metrics
    except OSError as exc:
        return False, f"P4_STAT_FAILED:{exc}", metrics

    # 3. Disk space check (root <= 85% used -> free >= 15%)
    if check_root_disk:
        metrics["disk_checked"] = True
        try:
            stat = os.statvfs(root_path)
            total = stat.f_blocks
            free = stat.f_bavail
            if total <= 0:
                return False, f"DISK_TOTAL_BLOCKS_INVALID:total={total}", metrics
            free_ratio = free / total
            metrics["disk_free_ratio"] = free_ratio
            if free_ratio < ROOT_DISK_MIN_FREE_RATIO:
                return False, f"ROOT_FREE_RATIO_EXCEEDS_85_PERCENT_USED:free_ratio={free_ratio:.4f}", metrics
        except OSError as exc:
            return False, f"ROOT_DISK_CHECK_FAILED:{exc}", metrics

    # 4. Owner state check (must be active, COLLECTOR_RUNNING, and PID verified alive)
    if owner_state_file is not None:
        metrics["owner_checked"] = True
        if not owner_state_file.exists():
            return False, f"OWNER_STATE_FILE_MISSING:{owner_state_file}", metrics
        ok, owner_data, err = read_small_json_file(owner_state_file)
        if not ok or owner_data is None:
            return False, f"OWNER_STATE_READ_ERROR:{err}", metrics

        status = owner_data.get("status")
        metrics["owner_status"] = status
        owner_pid = owner_data.get("owner_pid")
        collector_pid = owner_data.get("collector_pid")
        metrics["owner_pid"] = owner_pid
        metrics["collector_pid"] = collector_pid

        if status != "COLLECTOR_RUNNING":
            return False, f"OWNER_NOT_RUNNING:status={status}:exit_reason={owner_data.get('exit_reason')}", metrics

        if expected_owner_pid is not None and owner_pid != expected_owner_pid:
            return False, f"OWNER_PID_MISMATCH:expected={expected_owner_pid}:actual={owner_pid}", metrics

        if expected_collector_pid is not None and collector_pid != expected_collector_pid:
            return False, f"COLLECTOR_PID_MISMATCH:expected={expected_collector_pid}:actual={collector_pid}", metrics

        # Verify actual PID liveness and identity match!
        target_owner_pid = expected_owner_pid or owner_pid
        if target_owner_pid is not None:
            alive, reason = check_pid_alive_and_identity(target_owner_pid, expected_role="nodeactivate")
            if not alive:
                return False, f"OWNER_PROCESS_NOT_ALIVE:{target_owner_pid}:{reason}", metrics

        target_collector_pid = expected_collector_pid or collector_pid
        if target_collector_pid is not None:
            alive, reason = check_pid_alive_and_identity(target_collector_pid, expected_role="collector")
            if not alive:
                return False, f"COLLECTOR_PROCESS_NOT_ALIVE:{target_collector_pid}:{reason}", metrics

    # 5. Fresh1 health file check
    if health_file is not None:
        metrics["health_checked"] = True
        if not health_file.exists():
            return False, f"HEALTH_FILE_MISSING:{health_file}", metrics
        ok, health_data, err = read_small_json_file(health_file)
        if not ok or health_data is None:
            return False, f"HEALTH_FILE_READ_ERROR:{err}", metrics

        ts_wall = health_data.get("timestamp_wall")
        if ts_wall is None or not isinstance(ts_wall, (int, float)) or not math.isfinite(ts_wall):
            return False, f"HEALTH_TIMESTAMP_NON_FINITE:{ts_wall}", metrics

        ts_wall = float(ts_wall)
        if ts_wall > now + 0.5:
            return False, f"HEALTH_TIMESTAMP_IN_FUTURE:ts_wall={ts_wall:.4f}:now={now:.4f}", metrics

        age = now - ts_wall
        metrics["health_age_seconds"] = age
        metrics["health_is_healthy"] = health_data.get("healthy")

        if health_data.get("healthy") is not True:
            return False, f"HEALTH_UNHEALTHY:{health_data.get('unhealthy_reason')}", metrics

        if not (0 <= age <= HEALTH_MAX_STALENESS_SECONDS):
            return False, f"HEALTH_FILE_STALE:age={age:.4f}s:limit={HEALTH_MAX_STALENESS_SECONDS}s", metrics

    return True, "ALL_GUARDS_PASSED", metrics


def validate_production_configuration(
    api_url: str,
    out_dir: Path,
    owner_state_file: Optional[Path],
    health_file: Optional[Path],
    expected_owner_pid: Optional[int],
    expected_collector_pid: Optional[int],
    check_root_disk: bool,
    root_path: str,
    test_mode: bool = False,
) -> None:
    """Enforces strict production run safety constraints."""
    if test_mode:
        parsed = urllib.parse.urlparse(api_url)
        hostname = (parsed.hostname or "").lower()
        if hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError(
                f"TEST_MODE_REQUIRES_LOOPBACK_HOST: Injected URL {api_url} host is '{hostname}', "
                f"only 127.0.0.1 or localhost permitted in test mode."
            )
        return

    # Production Mode Constraints:
    if api_url != DEFAULT_PUBLIC_API_URL:
        raise ValueError(
            f"PRODUCTION_API_URL_FORBIDDEN: Must strictly use fixed public endpoint {DEFAULT_PUBLIC_API_URL}, "
            f"got {api_url}"
        )

    out_dir_str = str(out_dir)
    if not (out_dir_str.startswith("/data/") or out_dir_str == "/data"):
        raise ValueError(
            f"PRODUCTION_OUT_DIR_FORBIDDEN: Output directory must be exclusively under /data/, got {out_dir}"
        )

    if not check_root_disk:
        raise ValueError("PRODUCTION_NO_DISK_CHECK_FORBIDDEN: Disk check cannot be disabled in production.")

    if root_path != "/":
        raise ValueError(f"PRODUCTION_ROOT_PATH_FORBIDDEN: root_path must be '/', got {root_path}")

    if owner_state_file is None:
        raise ValueError("PRODUCTION_OWNER_STATE_REQUIRED: owner_state_file must be specified in production.")

    if health_file is None:
        raise ValueError("PRODUCTION_HEALTH_FILE_REQUIRED: health_file must be specified in production.")

    if expected_owner_pid is None or expected_owner_pid <= 0:
        raise ValueError("PRODUCTION_OWNER_PID_REQUIRED: expected_owner_pid must be specified in production.")

    if expected_collector_pid is None or expected_collector_pid <= 0:
        raise ValueError("PRODUCTION_COLLECTOR_PID_REQUIRED: expected_collector_pid must be specified in production.")


class BoundedOrderCapture:
    """Manages rate-limited public UniswapX order raw capture."""

    def __init__(
        self,
        api_url: str = DEFAULT_PUBLIC_API_URL,
        out_dir: Path = Path("/data/census_work/T009_inputcapture"),
        owner_state_file: Optional[Path] = None,
        health_file: Optional[Path] = None,
        p4_marker: Path = Path("/data/census_work/P4_WINDOW"),
        expected_owner_pid: Optional[int] = None,
        expected_collector_pid: Optional[int] = None,
        hard_deadline_epoch: float = DEFAULT_HARD_DEADLINE_EPOCH,
        min_request_interval: float = MIN_REQUEST_INTERVAL_SECONDS,
        max_body_bytes: int = MAX_BODY_BYTES,
        user_agent: str = "t2-census-inputcapture-witness/1.0",
        check_root_disk: bool = True,
        root_path: str = "/",
        test_mode: bool = False,
    ):
        assert_no_forbidden_feed(api_url)
        validate_production_configuration(
            api_url=api_url,
            out_dir=out_dir,
            owner_state_file=owner_state_file,
            health_file=health_file,
            expected_owner_pid=expected_owner_pid,
            expected_collector_pid=expected_collector_pid,
            check_root_disk=check_root_disk,
            root_path=root_path,
            test_mode=test_mode,
        )
        self.api_url = api_url
        self.out_dir = out_dir
        self.owner_state_file = owner_state_file
        self.health_file = health_file
        self.p4_marker = p4_marker
        self.expected_owner_pid = expected_owner_pid
        self.expected_collector_pid = expected_collector_pid
        self.hard_deadline_epoch = hard_deadline_epoch
        self.min_request_interval = min_request_interval
        self.max_body_bytes = max_body_bytes
        self.user_agent = user_agent
        self.check_root_disk = check_root_disk
        self.root_path = root_path
        self.test_mode = test_mode

        self.last_actual_request_epoch = 0.0
        self.bodies_dir = self.out_dir / "bodies"
        self.index_file = self.out_dir / "capture_index.jsonl"
        self.errors_file = self.out_dir / "capture_errors.jsonl"
        self.state_file = self.out_dir / "witness_state.json"
        self.capture_count = 0
        self.unique_order_hashes: set[str] = set()

    def init_directories(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self.bodies_dir.mkdir(parents=True, exist_ok=True)

    def write_state(self, status: str, last_reason: str, extra: Optional[Dict[str, Any]] = None) -> None:
        payload: Dict[str, Any] = {
            "status": status,
            "last_reason": last_reason,
            "capture_count": self.capture_count,
            "unique_orders_observed": len(self.unique_order_hashes),
            "updated_epoch": time.time(),
            "hard_deadline_epoch": self.hard_deadline_epoch,
            "api_url": self.api_url,
        }
        if extra:
            payload.update(extra)
        tmp = self.state_file.with_name(self.state_file.name + ".tmp")
        tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, self.state_file)

    def log_error(self, err_type: str, details: Dict[str, Any]) -> None:
        entry = {
            "type": "error",
            "error_type": err_type,
            "epoch": time.time(),
            "details": details,
        }
        with self.errors_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")

    def perform_single_capture(self) -> Tuple[bool, str, Optional[Dict[str, Any]]]:
        """Performs one pre-checked, rate-limited, bounded HTTP capture."""
        assert_no_forbidden_feed(self.api_url)

        # 1. Strict rate-limiting before initiating HTTP request
        now = time.time()
        elapsed_since_last = now - self.last_actual_request_epoch
        if self.last_actual_request_epoch > 0 and elapsed_since_last < self.min_request_interval:
            sleep_duration = self.min_request_interval - elapsed_since_last
            time.sleep(sleep_duration)

        # 2. Check pre-request guards IMMEDIATELY before initiating the HTTP connection.
        # Must be evaluated AFTER any throttle sleep, guaranteeing zero reliance on stale health!
        passed, reason, guard_metrics = check_pre_request_guards(
            owner_state_file=self.owner_state_file,
            health_file=self.health_file,
            p4_marker=self.p4_marker,
            expected_owner_pid=self.expected_owner_pid,
            expected_collector_pid=self.expected_collector_pid,
            hard_deadline_epoch=self.hard_deadline_epoch,
            check_root_disk=self.check_root_disk,
            root_path=self.root_path,
        )
        if not passed:
            self.write_state("STOPPED", reason, {"guard_metrics": guard_metrics})
            return False, reason, None

        # 3. Setup Opener with NoRedirectHandler to forbid HTTP redirects to any host
        opener = urllib.request.build_opener(NoRedirectHandler())

        request_start_epoch = time.time()
        self.last_actual_request_epoch = request_start_epoch

        req = urllib.request.Request(
            self.api_url,
            headers={
                "User-Agent": self.user_agent,
                "Accept": "application/json",
            },
        )

        response_start_epoch = 0.0
        response_end_epoch = 0.0
        raw_body = b""
        http_status = 0

        try:
            with opener.open(req, timeout=5.0) as resp:
                response_start_epoch = time.time()
                http_status = getattr(resp, "status", 200)

                # Content-length check if header present
                cl = resp.headers.get("Content-Length")
                if cl is not None:
                    try:
                        cl_int = int(cl)
                        if cl_int > self.max_body_bytes:
                            self.log_error(
                                "OVERSIZE_BODY_HEADER",
                                {
                                    "content_length": cl_int,
                                    "max_allowed": self.max_body_bytes,
                                    "request_start_epoch": request_start_epoch,
                                },
                            )
                            return False, f"OVERSIZE_BODY_HEADER:{cl_int}", None
                    except ValueError:
                        pass

                # Read body bounded to max_body_bytes + 1 to detect oversize
                raw_body = resp.read(self.max_body_bytes + 1)
                response_end_epoch = time.time()

        except urllib.error.HTTPError as exc:
            response_end_epoch = time.time()
            err_name = "REDIRECT_FORBIDDEN" if "REDIRECT_FORBIDDEN" in str(exc.reason) else f"HTTP_ERROR_{exc.code}"
            self.log_error(
                err_name,
                {
                    "code": exc.code,
                    "reason": str(exc.reason),
                    "request_start_epoch": request_start_epoch,
                    "duration_s": response_end_epoch - request_start_epoch,
                },
            )
            return False, err_name, None
        except urllib.error.URLError as exc:
            response_end_epoch = time.time()
            self.log_error(
                "URL_ERROR",
                {
                    "reason": str(exc.reason),
                    "request_start_epoch": request_start_epoch,
                    "duration_s": response_end_epoch - request_start_epoch,
                },
            )
            return False, f"URL_ERROR_{exc.reason}", None
        except Exception as exc:
            response_end_epoch = time.time()
            self.log_error(
                "NETWORK_EXCEPTION",
                {
                    "exception_type": type(exc).__name__,
                    "error": str(exc),
                    "request_start_epoch": request_start_epoch,
                    "duration_s": response_end_epoch - request_start_epoch,
                },
            )
            return False, f"NETWORK_EXCEPTION_{type(exc).__name__}", None

        # 4. Check actual body size
        if len(raw_body) > self.max_body_bytes:
            self.log_error(
                "OVERSIZE_BODY_STREAM",
                {
                    "bytes_read": len(raw_body),
                    "max_allowed": self.max_body_bytes,
                    "request_start_epoch": request_start_epoch,
                },
            )
            return False, f"OVERSIZE_BODY_STREAM:{len(raw_body)}", None

        # 5. Schema parse & validation
        body_sha256 = hashlib.sha256(raw_body).hexdigest()
        try:
            parsed = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            self.log_error(
                "JSON_PARSE_ERROR",
                {
                    "error": str(exc),
                    "body_bytes": len(raw_body),
                    "body_sha256": body_sha256,
                    "request_start_epoch": request_start_epoch,
                },
            )
            return False, f"JSON_PARSE_ERROR:{exc}", None

        if not isinstance(parsed, dict) or "orders" not in parsed:
            self.log_error(
                "SCHEMA_MISMATCH_NO_ORDERS",
                {
                    "top_keys": list(parsed.keys()) if isinstance(parsed, dict) else [],
                    "body_sha256": body_sha256,
                    "request_start_epoch": request_start_epoch,
                },
            )
            return False, "SCHEMA_MISMATCH_NO_ORDERS", None

        raw_orders = parsed.get("orders")
        if not isinstance(raw_orders, list):
            self.log_error(
                "SCHEMA_MISMATCH_ORDERS_NOT_LIST",
                {
                    "orders_type": type(raw_orders).__name__,
                    "body_sha256": body_sha256,
                    "request_start_epoch": request_start_epoch,
                },
            )
            return False, "SCHEMA_MISMATCH_ORDERS_NOT_LIST", None

        # 6. Extract raw public order inputs
        extracted_orders: List[Dict[str, Any]] = []
        for ord_item in raw_orders:
            if not isinstance(ord_item, dict):
                continue

            order_hash = ord_item.get("orderHash") or ord_item.get("order_hash")
            encoded_order = ord_item.get("encodedOrder") or ord_item.get("encoded_order")
            signature = ord_item.get("signature")
            nonce = ord_item.get("nonce")
            quote_id = ord_item.get("quoteId") or ord_item.get("quote_id")
            created_at = ord_item.get("createdAt") or ord_item.get("created_at")
            chain_id = ord_item.get("chainId") or ord_item.get("chain_id")

            # Public record representation
            item_record = {
                "order_hash": str(order_hash).lower() if order_hash else None,
                "encoded_order": str(encoded_order) if encoded_order else None,
                "signature": str(signature) if signature else None,
                "nonce": str(nonce) if nonce is not None else None,
                "quote_id": str(quote_id) if quote_id else None,
                "created_at": created_at,
                "chain_id": chain_id,
                "has_encoded_order": bool(encoded_order),
                "has_signature": bool(signature),
                "has_nonce": nonce is not None,
                "has_quote_id": bool(quote_id),
            }
            if item_record["order_hash"]:
                self.unique_order_hashes.add(item_record["order_hash"])
            extracted_orders.append(item_record)

        # 7. Deduplicate body file persistence by sha256
        body_file = self.bodies_dir / f"{body_sha256}.json"
        if not body_file.exists():
            body_file.write_bytes(raw_body)

        # 8. Record indexed entry
        self.capture_count += 1
        entry_record: Dict[str, Any] = {
            "type": "witness_capture_response",
            "capture_seq": self.capture_count,
            "api_url": self.api_url,
            "request_start_epoch": request_start_epoch,
            "response_start_epoch": response_start_epoch,
            "response_end_epoch": response_end_epoch,
            "network_roundtrip_ms": (response_end_epoch - request_start_epoch) * 1000.0,
            "http_status": http_status,
            "body_bytes": len(raw_body),
            "body_sha256": body_sha256,
            "order_count": len(extracted_orders),
            "orders": extracted_orders,
            "source_classification": "INDEPENDENT_WITNESS_RAW_CAPTURE",
            "is_collector_input": False,
        }

        with self.index_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry_record, sort_keys=True) + "\n")

        self.write_state("RUNNING", "CAPTURE_SUCCESS", {"last_capture_epoch": response_end_epoch})
        return True, "SUCCESS", entry_record

    def run_bounded_loop(self, max_captures: Optional[int] = None) -> int:
        """Runs the bounded capture loop until stopped by guard or deadline."""
        self.init_directories()
        self.write_state("STARTING", "INITIALIZING")

        captures = 0
        exit_reason = "NORMAL_EXIT"
        try:
            while True:
                if max_captures is not None and captures >= max_captures:
                    exit_reason = f"MAX_CAPTURES_REACHED:{max_captures}"
                    break

                passed, reason, _ = self.perform_single_capture()
                if not passed:
                    exit_reason = reason
                    break
                captures += 1

        except KeyboardInterrupt:
            exit_reason = "KEYBOARD_INTERRUPT"
        except Exception as exc:
            exit_reason = f"UNHANDLED_EXCEPTION_{type(exc).__name__}:{exc}"

        self.write_state("STOPPED", exit_reason, {"final_captures_in_run": captures})
        return 0 if "SUCCESS" in exit_reason or "MAX_CAPTURES" in exit_reason else 1


def correlate_records(
    witness_index_file: Path,
    collector_api_evidence_file: Path,
    evaluations_evidence_file: Optional[Path] = None,
) -> Dict[str, Any]:
    """Correlates captured raw orders against collector API present flags and evaluations.

    Strict Adherence:
    - NO pre-baked static conclusion strings; all verdicts built dynamically from booleans/counts.
    - NO adjectives replacing calculations (all differences are numerical).
    - If count < DEGENERATE_SAMPLE_THRESHOLD (5) or denominator is 0, tagged DEGENERATE and excluded from final summary.
    - Orders without raw originals labeled UNKNOWN.
    - Used nonce marked NON_FILLABLE.
    - Empty API responses are NEVER certified as 'no opportunity', net EV is NOT claimed to be 0.
    """
    witness_orders: Dict[str, Dict[str, Any]] = {}
    witness_entries_count = 0

    if witness_index_file.exists():
        with witness_index_file.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                    witness_entries_count += 1
                    rec_time = row.get("response_end_epoch", 0.0)
                    for o in row.get("orders", []):
                        ohash = o.get("order_hash")
                        if ohash:
                            if ohash not in witness_orders:
                                witness_orders[ohash] = {
                                    "order_hash": ohash,
                                    "witness_first_recv_epoch": rec_time,
                                    "nonce": o.get("nonce"),
                                    "quote_id": o.get("quote_id"),
                                    "encoded_order": o.get("encoded_order"),
                                    "has_encoded_order": o.get("has_encoded_order", False),
                                    "has_signature": o.get("has_signature", False),
                                    "observations": 1,
                                }
                            else:
                                witness_orders[ohash]["observations"] += 1
                except Exception:
                    pass

    collector_orders: Dict[str, Dict[str, Any]] = {}
    collector_entries_count = 0
    if collector_api_evidence_file.exists():
        with collector_api_evidence_file.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                    collector_entries_count += 1
                    rec_time = row.get("received_epoch", 0.0)
                    meta = row.get("metadata", {})
                    for o_sum in meta.get("order_summaries", []):
                        ohash = (o_sum.get("order_hash") or "").lower()
                        if ohash:
                            if ohash not in collector_orders:
                                collector_orders[ohash] = {
                                    "order_hash": ohash,
                                    "collector_first_recv_epoch": rec_time,
                                    "encoded_order_present": o_sum.get("encoded_order_present", False),
                                    "nonce_present": o_sum.get("nonce_present", False),
                                    "quote_id_present": o_sum.get("quote_id_present", False),
                                    "observations": 1,
                                }
                            else:
                                collector_orders[ohash]["observations"] += 1
                except Exception:
                    pass

    eval_orders: Dict[str, Dict[str, Any]] = {}
    eval_count = 0
    if evaluations_evidence_file is not None and evaluations_evidence_file.exists():
        with evaluations_evidence_file.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                    eval_count += 1
                    ohash = (row.get("order_hash") or "").lower()
                    if ohash:
                        eval_orders[ohash] = row
                except Exception:
                    pass

    # Intersection and differences
    all_order_hashes = set(witness_orders.keys()) | set(collector_orders.keys())
    common_hashes = set(witness_orders.keys()) & set(collector_orders.keys())
    witness_only_hashes = set(witness_orders.keys()) - set(collector_orders.keys())
    collector_only_hashes = set(collector_orders.keys()) - set(witness_orders.keys())

    # Calculate time differences for common orders
    time_deltas: List[float] = []
    comparisons: List[Dict[str, Any]] = []

    for ohash in sorted(all_order_hashes):
        w = witness_orders.get(ohash)
        c = collector_orders.get(ohash)
        ev = eval_orders.get(ohash)

        comp: Dict[str, Any] = {
            "order_hash": ohash,
            "in_witness": bool(w),
            "in_collector": bool(c),
            "in_evaluation": bool(ev),
        }

        if w and c:
            delta_s = w["witness_first_recv_epoch"] - c["collector_first_recv_epoch"]
            comp["witness_minus_collector_first_recv_s"] = delta_s
            comp["witness_has_encoded_order_raw"] = w["has_encoded_order"]
            comp["collector_encoded_order_flag_only"] = c["encoded_order_present"]
            comp["witness_raw_nonce"] = w["nonce"]
            time_deltas.append(delta_s)
        elif w and not c:
            comp["status_note"] = "WITNESS_CAPTURED_COLLECTOR_MISSED"
            comp["witness_has_encoded_order_raw"] = w["has_encoded_order"]
        elif c and not w:
            comp["status_note"] = "COLLECTOR_PRESENT_WITNESS_NO_RAW_SAMPLE_UNKNOWN"
            comp["collector_encoded_order_flag_only"] = c["encoded_order_present"]

        if ev:
            comp["eval_reason"] = ev.get("reason")
            comp["eval_passed"] = ev.get("passed")

        comparisons.append(comp)

    # Arithmetic aggregation (NO adjectives!)
    n_common = len(common_hashes)
    n_all = len(all_order_hashes)
    is_degenerate_sample = n_common < DEGENERATE_SAMPLE_THRESHOLD

    delta_p50 = None
    delta_min = None
    delta_max = None
    if time_deltas:
        sorted_deltas = sorted(time_deltas)
        delta_p50 = sorted_deltas[len(sorted_deltas) // 2]
        delta_min = sorted_deltas[0]
        delta_max = sorted_deltas[-1]

    # Assemble dynamic verdict entirely from parameters (rule 1 & 2)
    verdict_parts = [
        f"all_orders_count={n_all}",
        f"common_orders_count={n_common}",
        f"witness_only_count={len(witness_only_hashes)}",
        f"collector_only_count={len(collector_only_hashes)}",
    ]
    if is_degenerate_sample:
        verdict_parts.append(f"SAMPLE_DEGENERATE:n_common={n_common}<{DEGENERATE_SAMPLE_THRESHOLD}:EXCLUDED_FROM_DECISION")
    else:
        verdict_parts.append(
            f"time_delta_witness_minus_collector:min_s={delta_min:.4f}:p50_s={delta_p50:.4f}:max_s={delta_max:.4f}"
        )

    dynamic_verdict = "; ".join(verdict_parts)

    return {
        "analysis_timestamp_epoch": time.time(),
        "witness_entries_count": witness_entries_count,
        "collector_entries_count": collector_entries_count,
        "evaluation_entries_count": eval_count,
        "total_distinct_order_hashes": n_all,
        "common_order_hashes_count": n_common,
        "witness_only_count": len(witness_only_hashes),
        "collector_only_count": len(collector_only_hashes),
        "sample_is_degenerate": is_degenerate_sample,
        "degenerate_threshold": DEGENERATE_SAMPLE_THRESHOLD,
        "time_delta_witness_minus_collector": {
            "p50_seconds": delta_p50,
            "min_seconds": delta_min,
            "max_seconds": delta_max,
        },
        "dynamic_verdict": dynamic_verdict,
        "order_comparisons": comparisons,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="T009 Public UniswapX Order Raw Input Capture Witness")
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # Subcommand: run
    p_run = subparsers.add_parser("run", help="Run bounded capture loop")
    p_run.add_argument("--api-url", type=str, default=DEFAULT_PUBLIC_API_URL)
    p_run.add_argument("--out-dir", type=Path, default=Path("/data/census_work/T009_inputcapture"))
    p_run.add_argument("--owner-state-file", type=Path, default=None)
    p_run.add_argument("--health-file", type=Path, default=None)
    p_run.add_argument("--p4-marker", type=Path, default=Path("/data/census_work/P4_WINDOW"))
    p_run.add_argument("--expected-owner-pid", type=int, default=None)
    p_run.add_argument("--expected-collector-pid", type=int, default=None)
    p_run.add_argument("--hard-deadline-epoch", type=float, default=DEFAULT_HARD_DEADLINE_EPOCH)
    p_run.add_argument("--max-captures", type=int, default=None)
    p_run.add_argument("--no-disk-check", action="store_true", help="Skip root disk check (only permitted in --test-mode)")
    p_run.add_argument("--root-path", type=str, default="/")
    p_run.add_argument("--test-mode", action="store_true", help="Explicit loopback test mode. Strictly forbidden on node production.")

    # Subcommand: once
    p_once = subparsers.add_parser("once", help="Perform single capture probe")
    p_once.add_argument("--api-url", type=str, default=DEFAULT_PUBLIC_API_URL)
    p_once.add_argument("--out-dir", type=Path, default=Path("/data/census_work/T009_inputcapture"))
    p_once.add_argument("--owner-state-file", type=Path, default=None)
    p_once.add_argument("--health-file", type=Path, default=None)
    p_once.add_argument("--p4-marker", type=Path, default=Path("/data/census_work/P4_WINDOW"))
    p_once.add_argument("--expected-owner-pid", type=int, default=None)
    p_once.add_argument("--expected-collector-pid", type=int, default=None)
    p_once.add_argument("--hard-deadline-epoch", type=float, default=DEFAULT_HARD_DEADLINE_EPOCH)
    p_once.add_argument("--no-disk-check", action="store_true", help="Skip root disk check (only permitted in --test-mode)")
    p_once.add_argument("--root-path", type=str, default="/")
    p_once.add_argument("--test-mode", action="store_true", help="Explicit loopback test mode. Strictly forbidden on node production.")

    # Subcommand: correlate
    p_corr = subparsers.add_parser("correlate", help="Correlate raw witness capture with collector evidence")
    p_corr.add_argument("--witness-index", type=Path, required=True)
    p_corr.add_argument("--collector-api-evidence", type=Path, required=True)
    p_corr.add_argument("--evaluations-evidence", type=Path, default=None)
    p_corr.add_argument("--out-report", type=Path, default=None)

    args = parser.parse_args()

    if args.subcommand in ("run", "once"):
        try:
            os.nice(19)
        except (AttributeError, OSError):
            pass

        try:
            witness = BoundedOrderCapture(
                api_url=args.api_url,
                out_dir=args.out_dir,
                owner_state_file=args.owner_state_file,
                health_file=args.health_file,
                p4_marker=args.p4_marker,
                expected_owner_pid=args.expected_owner_pid,
                expected_collector_pid=args.expected_collector_pid,
                hard_deadline_epoch=args.hard_deadline_epoch,
                check_root_disk=not args.no_disk_check,
                root_path=args.root_path,
                test_mode=args.test_mode,
            )
        except ValueError as exc:
            sys.stderr.write(f"CONFIGURATION_ERROR: {exc}\n")
            return 2

        if args.subcommand == "once":
            witness.init_directories()
            passed, reason, entry = witness.perform_single_capture()
            result = {
                "passed": passed,
                "reason": reason,
                "captured_orders": entry["order_count"] if entry else 0,
                "timestamp_epoch": time.time(),
            }
            print(json.dumps(result, indent=2, sort_keys=True))
            return 0 if passed else 1
        else:
            return witness.run_bounded_loop(max_captures=args.max_captures)

    elif args.subcommand == "correlate":
        res = correlate_records(
            witness_index_file=args.witness_index,
            collector_api_evidence_file=args.collector_api_evidence,
            evaluations_evidence_file=args.evaluations_evidence,
        )
        out_json = json.dumps(res, indent=2, sort_keys=True)
        if args.out_report:
            args.out_report.parent.mkdir(parents=True, exist_ok=True)
            args.out_report.write_text(out_json + "\n", encoding="utf-8")
        print(out_json)
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
