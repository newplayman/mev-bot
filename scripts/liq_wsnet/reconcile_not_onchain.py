#!/usr/bin/env python3
"""Read-only two-endpoint proof and append-only journal reconciliation CLI."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
import urllib.error
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from scripts.liq_wsnet.r028_funds_path import AppendOnlyJournal, GateError
from scripts.liq_wsnet.r011_send_prepare import redact as _r011_redact

READ_METHODS = {"eth_getTransactionByHash", "eth_getTransactionReceipt",
                "eth_getTransactionCount", "eth_blockNumber"}
TX_RE = re.compile(r"0x[0-9a-fA-F]{64}")
ADDR_RE = re.compile(r"0x[0-9a-fA-F]{40}")
APPROVED_HOSTS = {"rh_official": "rpc.mainnet.chain.robinhood.com",
                  "alchemy": "robinhood-mainnet.g.alchemy.com"}
RECORDING_WINDOW_BEFORE_S = 5
RECORDING_WINDOW_AFTER_S = 20
RECORDING_MAX_GAP_S = 2.0
RPC_USER_AGENT = "rh-probe/1.0"
RPC_RETRY_DELAYS_S = (0.5, 1.0)


class RPCRequestError(ValueError):
    """Safe RPC failure evidence; never includes the endpoint URL or auth value."""
    def __init__(self, endpoint: str, method: str, *, http_status: int | None,
                 response_prefix: str, error_type: str):
        super().__init__(f"{endpoint} {method} {error_type}")
        self.endpoint = endpoint
        self.method = method
        self.http_status = http_status
        self.response_prefix = response_prefix
        self.error_type = error_type

    def evidence(self) -> dict:
        return {"error_type": self.error_type, "endpoint": self.endpoint,
                "method": self.method, "http_status": self.http_status,
                "response_prefix": self.response_prefix}


def _safe_response_prefix(body: bytes, *, secret: str = "") -> str:
    text = body.decode("utf-8", "replace")
    if secret:
        text = text.replace(secret, "[REDACTED]")
    text = _r011_redact(text)
    text = re.sub(r"0x[0-9a-fA-F]{32,}", "[HEX_REDACTED]", text)
    return text.encode("utf-8")[:200].decode("utf-8", "replace")


def parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include UTC offset")
    return parsed.astimezone(timezone.utc)


def rpc_call(url: str, method: str, params: list, *, endpoint_label: str = "unknown",
             bearer_file: str | None = None,
             sleep: Callable[[float], None] = time.sleep) -> object:
    if method not in READ_METHODS:
        raise ValueError("RPC method is outside the read-only allowlist")
    headers = {"Content-Type": "application/json"}
    if bearer_file:
        token = Path(bearer_file).read_text(encoding="utf-8").strip()
        if not token or "\n" in token:
            raise ValueError("Alchemy auth file is empty or malformed")
        headers["Authorization"] = "Bearer " + token
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    headers["User-Agent"] = RPC_USER_AGENT
    secret = headers.get("Authorization", "").removeprefix("Bearer ")
    request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    for attempt in range(len(RPC_RETRY_DELAYS_S) + 1):
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                raw = response.read()
            break
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read(4096)
            except Exception:
                raw = b""
            if exc.code == 429 and attempt < len(RPC_RETRY_DELAYS_S):
                sleep(RPC_RETRY_DELAYS_S[attempt])
                continue
            raise RPCRequestError(endpoint_label, method, http_status=exc.code,
                                  response_prefix=_safe_response_prefix(raw, secret=secret),
                                  error_type="HTTPError") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            reason_text = _safe_response_prefix(str(reason).encode(), secret=secret)
            raise RPCRequestError(endpoint_label, method, http_status=None,
                                  response_prefix=reason_text,
                                  error_type=type(exc).__name__) from None
    try:
        body = json.loads(raw)
    except (UnicodeError, json.JSONDecodeError):
        raise RPCRequestError(endpoint_label, method, http_status=200,
                              response_prefix=_safe_response_prefix(raw, secret=secret),
                              error_type="InvalidJSON") from None
    if not isinstance(body, dict) or body.get("error") or "result" not in body:
        raise ValueError("read-only RPC returned an invalid response")
    return body["result"]


def _recording_evidence(paths: list[Path], *, start: datetime, end: datetime,
                        tx_hash: str, sender: str) -> dict:
    """Prove sealed recorder files continuously cover the bounded SEND_START window."""
    if not paths:
        raise ValueError("at least one sealed recording is required")
    start_ns, end_ns = _epoch_ns(start), _epoch_ns(end)
    lower_hash, lower_sender = tx_hash.lower(), sender.lower()
    file_evidence, all_times = [], []
    hits = 0
    for path in paths:
        digest = hashlib.sha256()
        with path.open("rb") as raw_file:
            for chunk in iter(lambda: raw_file.read(1024 * 1024), b""):
                digest.update(chunk)
        opener = gzip.open if path.name.endswith(".gz") else open
        times, row_count, file_hits = [], 0, 0
        try:
            with opener(path, "rt", encoding="utf-8") as recording:
                for line in recording:
                    if not line:
                        continue
                    if not line.endswith("\n"):
                        raise ValueError("recording has an unsealed final JSONL row")
                    if len(line) > 1_000_000:
                        raise ValueError("recording row exceeds size limit")
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise ValueError("recording contains a non-object row")
                    recv_wall_ns = row.get("recv_wall_ns")
                    if type(recv_wall_ns) is not int or recv_wall_ns < 0:
                        raise ValueError("recording row lacks valid recv_wall_ns")
                    row_count += 1
                    times.append(recv_wall_ns)
                    if start_ns <= recv_wall_ns <= end_ns:
                        if (str(row.get("tx_hash", "")).lower() == lower_hash
                                or str(row.get("from", "")).lower() == lower_sender):
                            file_hits += 1
        except (EOFError, OSError, gzip.BadGzipFile, UnicodeError, zlib.error) as exc:
            raise ValueError("recording is truncated, unreadable, or not sealed") from exc
        except json.JSONDecodeError as exc:
            raise ValueError("recording contains malformed or truncated JSONL") from exc
        if not times:
            raise ValueError("recording contains no timed rows")
        if times != sorted(times):
            raise ValueError("recording timestamps are not monotonic")
        if times[-1] < start_ns or times[0] > end_ns:
            raise ValueError("recording file is unrelated to the required SEND_START window")
        hits += file_hits
        all_times.extend(times)
        file_evidence.append({"path": str(path), "sha256": digest.hexdigest(),
                              "row_count": row_count,
                              "first_recv_wall_ns": times[0],
                              "last_recv_wall_ns": times[-1],
                              "max_adjacent_gap_seconds": max(
                                  ((b - a) / 1e9 for a, b in zip(times, times[1:])),
                                  default=0.0),
                              "tx_hash_or_sender_hit_count": file_hits})

    # Equal timestamps from overlapping sealed files represent the same sampling instant.
    merged = sorted(set(all_times))
    if merged[0] > start_ns or merged[-1] < end_ns:
        raise ValueError("recordings do not cover the required SEND_START window")
    overlapping_gaps = [(b - a) / 1e9 for a, b in zip(merged, merged[1:])
                        if a <= end_ns and b >= start_ns]
    max_gap = max(overlapping_gaps, default=float("inf"))
    if max_gap > RECORDING_MAX_GAP_S:
        raise ValueError("recording coverage has an adjacent gap above limit")
    return {"files": file_evidence,
            "merged": {"row_count": len(all_times), "unique_timestamp_count": len(merged),
                       "first_recv_wall_ns": merged[0], "last_recv_wall_ns": merged[-1],
                       "max_adjacent_gap_seconds": max_gap},
            "coverage_policy": {"start": start.isoformat(), "end": end.isoformat(),
                                "inclusive": True, "time_field": "recv_wall_ns",
                                "before_send_start_seconds": RECORDING_WINDOW_BEFORE_S,
                                "after_send_start_seconds": RECORDING_WINDOW_AFTER_S,
                                "max_adjacent_gap_seconds": RECORDING_MAX_GAP_S},
            "tx_hash_or_sender_hit_count": hits}


def _epoch_ns(value: datetime) -> int:
    delta = value.astimezone(timezone.utc) - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return delta.days * 86_400_000_000_000 + delta.seconds * 1_000_000_000 + delta.microseconds * 1_000


def _validate_endpoint(url: str, label: str) -> None:
    try:
        parts = urlsplit(url)
        host = parts.hostname.lower() if parts.hostname else ""
        port = parts.port
    except ValueError:
        raise ValueError(f"{label} endpoint URL is malformed") from None
    expected_path = "/v2" if label == "alchemy" else ""
    if (label not in APPROVED_HOSTS or parts.scheme != "https"
            or host != APPROVED_HOSTS[label] or parts.username or parts.password
            or port not in (None, 443) or parts.query or parts.fragment
            or parts.path not in (expected_path, expected_path + "/")):
        raise ValueError(f"{label} endpoint host/scheme/path is not approved")


def _verify_send_start(journal_path: Path, *, run_id: str, nonce: int,
                       tx_hash: str, send_start: datetime) -> None:
    matches = []
    for line in Path(journal_path).read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        row = json.loads(line)
        row_hash = row.get("tx_hash") or row.get("result") or row.get("transaction_hash", "")
        if (row.get("task_run_id", row.get("run_id")) == run_id
                and row.get("nonce") == nonce and row.get("status") == "SEND_START"
                and str(row_hash).lower() == tx_hash.lower()):
            matches.append(row)
    if not matches:
        raise ValueError("journal lacks SEND_START for target tx/nonce")
    starts = [parse_utc(row.get("send_start_utc") or row.get("timestamp_utc", "")) for row in matches]
    latest = max(starts)
    if latest != send_start:
        raise ValueError("supplied SEND_START time is not the latest journal send attempt")


def reconcile(*, run_id: str, nonce: int, tx_hash: str, sender: str, send_start_utc: str,
              recording_paths: list[Path], rh_url: str, alchemy_url: str,
              alchemy_auth_file: str, journal_path: Path,
              call: Callable[..., object] = rpc_call,
              now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> dict:
    if not TX_RE.fullmatch(tx_hash) or not ADDR_RE.fullmatch(sender):
        raise ValueError("tx hash or sender address is malformed")
    _validate_endpoint(rh_url, "rh_official")
    _validate_endpoint(alchemy_url, "alchemy")
    if urlsplit(rh_url).hostname.lower() == urlsplit(alchemy_url).hostname.lower():
        raise ValueError("independent RPC endpoint hosts are required")
    sent = parse_utc(send_start_utc)
    _verify_send_start(Path(journal_path), run_id=run_id, nonce=nonce,
                       tx_hash=tx_hash, send_start=sent)
    if (now().astimezone(timezone.utc) - sent).total_seconds() < 120:
        raise ValueError("SEND_START age is below 120 seconds")

    endpoints = {}
    for label, url, auth_file in (("rh_official", rh_url, None),
                                  ("alchemy", alchemy_url, alchemy_auth_file)):
        tx = call(url, "eth_getTransactionByHash", [tx_hash], bearer_file=auth_file,
                  endpoint_label=label)
        receipt = call(url, "eth_getTransactionReceipt", [tx_hash], bearer_file=auth_file,
                       endpoint_label=label)
        block = call(url, "eth_blockNumber", [], bearer_file=auth_file,
                     endpoint_label=label)
        pending = call(url, "eth_getTransactionCount", [sender, "pending"], bearer_file=auth_file,
                       endpoint_label=label)
        latest = call(url, "eth_getTransactionCount", [sender, "latest"], bearer_file=auth_file,
                      endpoint_label=label)
        queried_at = now().astimezone(timezone.utc)
        if tx is not None or receipt is not None:
            raise ValueError(f"{label} reports transaction or receipt present")
        try:
            block_number = int(block, 16)
            pending_nonce = int(pending, 16)
            latest_nonce = int(latest, 16)
        except (TypeError, ValueError):
            raise ValueError(f"{label} returned malformed block or nonce") from None
        if pending_nonce != nonce or latest_nonce != nonce:
            raise ValueError(f"{label} pending/latest nonce does not match target nonce")
        endpoints[label] = {
            "transaction": None, "receipt": None,
            "query_utc": queried_at.isoformat(), "block_number": block_number,
            "pending_nonce": pending_nonce, "latest_nonce": latest_nonce,
        }

    query_time = now().astimezone(timezone.utc)
    age_s = (query_time - sent).total_seconds()
    if age_s < 120:
        raise ValueError("SEND_START age is below 120 seconds")
    recording = _recording_evidence([Path(path) for path in recording_paths],
                                    start=sent - timedelta(seconds=RECORDING_WINDOW_BEFORE_S),
                                    end=sent + timedelta(seconds=RECORDING_WINDOW_AFTER_S),
                                    tx_hash=tx_hash, sender=sender)
    if recording["tx_hash_or_sender_hit_count"] != 0:
        raise ValueError("recording window contains tx hash or probe EOA activity")
    evidence = {"status": "PASS", "endpoints": endpoints,
                "send_start_utc": sent.isoformat(), "send_start_age_seconds": age_s,
                "recording": recording}
    journal = AppendOnlyJournal(Path(journal_path), run_id, reconcile_key=(run_id, nonce))
    try:
        # Recheck under the journal's exclusive lock so a concurrent sender cannot
        # append a later SEND_START between proof collection and the terminal row.
        _verify_send_start(Path(journal_path), run_id=run_id, nonce=nonce,
                           tx_hash=tx_hash, send_start=sent)
        if (now().astimezone(timezone.utc) - sent).total_seconds() < 120:
            raise ValueError("SEND_START age is below 120 seconds")
        journal.append_reconciled_not_onchain(nonce=nonce, tx_hash=tx_hash, evidence=evidence)
    finally:
        journal.close()
    return {"status": "RECONCILED_NOT_ONCHAIN", "run_id": run_id,
            "nonce": nonce, "spend_usd": "0", "evidence": evidence}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--nonce", required=True, type=int)
    parser.add_argument("--tx-hash", required=True)
    parser.add_argument("--sender", required=True)
    parser.add_argument("--send-start-utc", required=True)
    parser.add_argument("--recording", required=True, action="append", type=Path,
                        help="sealed JSONL recorder file; repeat for adjacent segments")
    parser.add_argument("--journal", required=True, type=Path)
    parser.add_argument("--rh-url-env", default="RH_OFFICIAL_RPC_URL")
    parser.add_argument("--alchemy-url-env", default="ALCHEMY_RPC_URL")
    parser.add_argument("--alchemy-auth-file", required=True,
                        help="path to bearer token file; contents are never printed")
    args = parser.parse_args(argv)
    try:
        rh_url, alchemy_url = os.environ.get(args.rh_url_env), os.environ.get(args.alchemy_url_env)
        if not rh_url or not alchemy_url:
            missing = args.rh_url_env if not rh_url else args.alchemy_url_env
            raise ValueError(f"RPC endpoint environment variable {missing} is unset")
        _validate_endpoint(rh_url, "rh_official")
        _validate_endpoint(alchemy_url, "alchemy")
        auth_path = Path(args.alchemy_auth_file)
        try:
            auth_value = auth_path.read_text(encoding="utf-8").strip()
        except OSError:
            raise ValueError("Alchemy auth file reference is unreadable") from None
        if not auth_value or "\n" in auth_value:
            raise ValueError("Alchemy auth file reference is empty or malformed")
        result = reconcile(run_id=args.run_id, nonce=args.nonce, tx_hash=args.tx_hash,
                           sender=args.sender, send_start_utc=args.send_start_utc,
                           recording_paths=args.recording, rh_url=rh_url,
                           alchemy_url=alchemy_url, alchemy_auth_file=args.alchemy_auth_file,
                           journal_path=args.journal)
        print(json.dumps(result, sort_keys=True))
        return 0
    except RPCRequestError as exc:
        print(json.dumps({"status": "BLOCKED", **exc.evidence()}, sort_keys=True))
        return 2
    except Exception as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
