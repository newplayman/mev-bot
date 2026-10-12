#!/usr/bin/env python3
"""Offline/read-only R046 runpack helpers; no network, signer, or environment access."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import statistics
import stat
import time
import zlib
from pathlib import Path
from decimal import Decimal, InvalidOperation

from scripts.liq_wsnet.r046_scheduled_probe import pair_echoes

_HEALTH_READERS = {}
_FILE_INDEX = {}
_SEALED_FILE_SHA = {}


def _metadata_file_index(run_dir: Path) -> list[str]:
    stamp = run_dir.stat().st_mtime_ns
    cached = _FILE_INDEX.get(str(run_dir))
    if cached is None or cached[0] != stamp:
        names = [entry.name for entry in os.scandir(run_dir)
                 if entry.is_file(follow_symlinks=False) and entry.name.startswith("feed-")
                 and entry.name.endswith(".jsonl.gz")]
        if not names:
            raise ValueError("no persisted metadata file")
        cached = (stamp, sorted(names))
        _FILE_INDEX[str(run_dir)] = cached
    return cached[1]


def _metadata_proofs(run_dir: Path, names: list[str], active_path: Path,
                     active_reader: "_GzipTail") -> list[dict]:
    proofs = []
    for name in names:
        path = run_dir / name
        if path == active_path:
            current_stat = path.stat()
            active_reader._check_file_identity(current_stat)
            active_reader.file_size_after_scan = current_stat.st_size
            proofs.append({"path": str(path), "sha256_prefix": active_reader.prefix_hasher.hexdigest(),
                           "prefix_bytes": active_reader.offset, "sealed": False,
                           "device": active_reader.file_identity[0], "inode": active_reader.file_identity[1],
                           "file_size_at_scan_start": active_reader.file_size_at_scan_start,
                           "file_size_after_scan": active_reader.file_size_after_scan,
                           "unscanned_bytes_after_prefix": max(0, active_reader.file_size_after_scan - active_reader.offset)})
        else:
            digest = _SEALED_FILE_SHA.get(str(path))
            if digest is None:
                digest = sha256(path)
                _SEALED_FILE_SHA[str(path)] = digest
            proofs.append({"path": str(path), "sha256": digest, "size_bytes": path.stat().st_size,
                           "sealed": True})
    return proofs


class _GzipTail:
    """Stream one observed compressed prefix using bounded compressed/output chunks."""
    COMPRESSED_CHUNK_BYTES = 1_000_000
    DECODED_CHUNK_BYTES = 1_000_000
    MAX_PARTIAL_ROW_BYTES = 1_000_000

    def __init__(self, path: Path):
        self.path = path; self.offset = 0; self.decoder = None
        self.buffer = bytearray(); self.last_row = None; self.total_read = 0
        self.first_recv_mono_ns = None
        self.prefix_hasher = hashlib.sha256()
        self.file_identity = None; self.first_anchor = b""; self.end_anchor = b""
        self.gzip_member_count = 0
        self.file_size_at_scan_start = 0; self.file_size_after_scan = 0

    def _consume_decoded(self, decoded: bytes) -> None:
        self.buffer.extend(decoded)
        if len(self.buffer) > self.MAX_PARTIAL_ROW_BYTES and b"\n" not in self.buffer:
            raise ValueError("partial metadata JSONL row exceeds 1MB bound")
        while True:
            newline = self.buffer.find(b"\n")
            if newline < 0:
                break
            line = bytes(self.buffer[:newline])
            del self.buffer[:newline + 1]
            try:
                row = json.loads(line)
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if isinstance(row, dict) and type(row.get("recv_monotonic_ns")) is int:
                self.last_row = row
                if self.first_recv_mono_ns is None:
                    self.first_recv_mono_ns = row["recv_monotonic_ns"]

    def _decompress_bounded(self, compressed: bytes) -> None:
        pending = compressed
        while pending:
            if self.decoder is None:
                self.decoder = zlib.decompressobj(31)
            decoder = self.decoder
            decoded = decoder.decompress(pending, self.DECODED_CHUNK_BYTES)
            self._consume_decoded(decoded)
            if decoder.eof:
                # unused_data begins the next gzip member, if this file uses concatenated members.
                pending = decoder.unused_data
                self.decoder = None
                self.gzip_member_count += 1
            elif decoder.unconsumed_tail:
                remainder = decoder.unconsumed_tail
                if len(remainder) == len(pending) and not decoded:
                    raise ValueError("gzip decoder made no progress on observed prefix")
                pending = remainder
            else:
                pending = b""

    def _check_file_identity(self, stat_result) -> tuple[int, int]:
        identity = (stat_result.st_dev, stat_result.st_ino)
        if self.file_identity is None:
            self.file_identity = identity
        elif identity != self.file_identity:
            raise ValueError("active metadata file was replaced")
        if stat_result.st_size < self.offset:
            raise ValueError("active gzip file truncated")
        if self.offset:
            with self.path.open("rb") as source:
                if self.first_anchor:
                    if source.read(len(self.first_anchor)) != self.first_anchor:
                        raise ValueError("active metadata prefix was replaced")
                if self.end_anchor:
                    source.seek(self.offset - len(self.end_anchor))
                    if source.read(len(self.end_anchor)) != self.end_anchor:
                        raise ValueError("active metadata tail prefix was replaced")
        return identity

    def poll(self) -> dict | None:
        initial_stat = self.path.stat()
        identity = self._check_file_identity(initial_stat)
        target_size = initial_stat.st_size
        self.file_size_at_scan_start = target_size
        with self.path.open("rb") as source:
            opened_stat = os.fstat(source.fileno())
            if ((opened_stat.st_dev, opened_stat.st_ino) != identity
                    or opened_stat.st_size < target_size):
                raise ValueError("metadata changed before observed-prefix scan")
            while self.offset < target_size:
                source.seek(self.offset)
                chunk = source.read(min(self.COMPRESSED_CHUNK_BYTES, target_size - self.offset))
                if not chunk:
                    raise ValueError("metadata changed while scanning observed prefix")
                if self.offset == 0:
                    self.first_anchor = chunk[:64]
                self.prefix_hasher.update(chunk)
                self.offset += len(chunk)
                self.total_read += len(chunk)
                self._decompress_bounded(chunk)
        final_stat = self.path.stat()
        if (final_stat.st_dev, final_stat.st_ino) != identity or final_stat.st_size < target_size:
            raise ValueError("metadata was replaced or truncated during observed-prefix scan")
        self.file_size_after_scan = final_stat.st_size
        if self.offset:
            with self.path.open("rb") as source:
                source.seek(max(0, self.offset - 64))
                self.end_anchor = source.read(min(64, self.offset))
        return self.last_row


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _proc_argv(proc: Path) -> list[str]:
    return [part.decode(errors="replace") for part in (proc / "cmdline").read_bytes().split(b"\0") if part]


def _proc_option(argv: list[str], option: str) -> str:
    try:
        return argv[argv.index(option) + 1]
    except (ValueError, IndexError):
        raise ValueError(f"process argv missing {option}") from None


def _lock_held_by(lock_path: Path, expected_pids: set[str], locks_path: Path) -> bool:
    """Read /proc/locks only. Never acquire, unlock, or perturb the recorder lock."""
    stat = lock_path.stat()
    identity = f"{os.major(stat.st_dev):02x}:{os.minor(stat.st_dev):02x}:{stat.st_ino}"
    for row in locks_path.read_text().splitlines():
        fields = row.split()
        if len(fields) >= 6 and fields[1] == "FLOCK" and fields[4] in expected_pids and fields[5] == identity:
            return True
    return False


def health_snapshot(run_dir: Path, *, lock_path: Path, observed_ns: int | None = None,
                    proc_root: Path = Path("/proc"), locks_path: Path = Path("/proc/locks"),
                    mono_ns=time.monotonic_ns, wall_ns=time.time_ns, machine_id: str | None = None) -> dict:
    """Prove the live recorder owner, segment config, lock table, and persisted monotonic source."""
    run_dir = run_dir.resolve()
    pid_path = run_dir / "r046-runtime.pid"
    summary_path = run_dir / "r046-run-summary.json"
    now_mono = mono_ns() if observed_ns is None else observed_ns
    result = {"recording_active": False, "recording_health": "UNKNOWN", "elapsed_seconds": None,
              "health_observed_mono_ns": now_mono,
              "machine_id": machine_id or os.uname().nodename, "clock_source_id": "CLOCK_MONOTONIC",
              "source_id": None, "clock_run_id": None, "source_sha256": None,
              "evidence": {}, "reason": "required evidence missing"}
    try:
        pid = pid_path.read_text().strip()
        proc = proc_root / pid
        argv = _proc_argv(proc)
        if "r046_runtime.py" not in " ".join(argv) or Path(_proc_option(argv, "--out")).resolve() != run_dir:
            raise ValueError("runtime PID does not own this run path")
        if summary_path.exists():
            raise ValueError("terminal run summary exists")
        children = (proc / "task" / pid / "children").read_text().split()
        if not children or any(not (proc_root / child).exists() for child in children):
            raise ValueError("runtime has no live sidecar child")
        sidecar_cmdlines, segment_shas = {}, {}
        registry_path = Path(_proc_option(argv, "--registry")).resolve()
        registry_sha = sha256(registry_path)
        for child in children:
            child_proc = proc_root / child
            child_argv = _proc_argv(child_proc)
            config_path = Path(_proc_option(child_argv, "--config")).resolve()
            if config_path.parent != run_dir or not config_path.name.startswith("r046-segment-"):
                raise ValueError("sidecar config is not an owned R046 segment")
            cfg = json.loads(config_path.read_text())
            cfg_registry = Path(cfg.get("registry", "")).resolve()
            output_path = Path(cfg.get("output", "")).resolve()
            socket_path = Path(cfg.get("socket_path", "")).resolve()
            if (cfg.get("command") != "feed" or cfg.get("record_only") is not True
                    or cfg.get("lock_path") != str(lock_path)
                    or socket_path.parent != run_dir or not stat.S_ISSOCK(socket_path.stat().st_mode)
                    or cfg_registry != registry_path or output_path.parent != run_dir):
                raise ValueError("segment config does not match the owned record-only run")
            segment_shas[str(config_path)] = sha256(config_path)
            sidecar_cmdlines[child] = " ".join(child_argv)
        if not _lock_held_by(lock_path, {pid, *children}, locks_path):
            raise ValueError("global feed lock is not held by this live runtime or sidecar")
        names = _metadata_file_index(run_dir)
        latest, first_path = run_dir / names[-1], run_dir / names[0]
        reader = _HEALTH_READERS.setdefault(str(latest), _GzipTail(latest))
        tail = reader.poll()
        first_reader = _HEALTH_READERS.setdefault(str(first_path), _GzipTail(first_path))
        first_reader.poll()
        # first/latest may alias. A second poll can observe concurrent append bytes; use its updated row.
        tail = reader.last_row
        if tail is None or first_reader.first_recv_mono_ns is None:
            raise ValueError("persisted original receive timestamp unavailable")
        boot_id = (proc_root / "sys/kernel/random/boot_id").read_text().strip()
        runtime_path = Path(argv[argv.index(next(x for x in argv if x.endswith("r046_runtime.py")))])
        binary_path = Path(_proc_option(argv, "--binary"))
        runtime_sha, binary_sha = sha256(runtime_path), sha256(binary_path)
        source_sha = hashlib.sha256((runtime_sha + binary_sha + registry_sha + boot_id + str(run_dir)).encode()).hexdigest()
        source_id = hashlib.sha256(f"{boot_id}:{run_dir}:{pid}".encode()).hexdigest()
        metadata_proofs = _metadata_proofs(run_dir, names, latest, reader)
        # Observation clocks are sampled only after all bounded source scanning and proof hashing.
        now = mono_ns() if observed_ns is None else observed_ns
        wall_now = wall_ns()
        receive_age = now - tail["recv_monotonic_ns"]
        # File mtime is WALL; event arrival is MONOTONIC. Never subtract unlike clocks.
        persist_age = wall_now - latest.stat().st_mtime_ns
        if receive_age < 0 or receive_age > 5_000_000_000:
            raise ValueError("original receive timestamp is stale or from another clock run")
        if persist_age < -1_000_000_000 or persist_age > 5_000_000_000:
            raise ValueError("persisted metadata wall-clock mtime is stale")
        elapsed_ns = now - first_reader.first_recv_mono_ns
        if elapsed_ns < 0:
            raise ValueError("first receive timestamp is from another monotonic clock run")
        result["health_observed_mono_ns"] = now
        result.update(recording_active=True, recording_health="HEALTHY", elapsed_seconds=elapsed_ns / 1e9,
            source_id=source_id, clock_run_id=boot_id + ":" + pid, source_sha256=source_sha,
            evidence={"runtime_pid": int(pid), "runtime_argv": argv, "run_dir": str(run_dir),
                "runtime_sha256": runtime_sha, "binary_sha256": binary_sha, "registry_sha256": registry_sha,
                "registry_path": str(registry_path), "boot_id": boot_id,
                "segment_config_sha256": segment_shas, "sidecar_cmdlines": sidecar_cmdlines,
                "global_feed_lock_held": True, "lock_owner_candidate_pids": [pid, *children],
                "metadata_file_proofs": metadata_proofs,
                "latest_metadata_path": str(latest),
                "latest_original_recv_monotonic_ns": tail["recv_monotonic_ns"],
                "latest_metadata_mtime_wall_ns": latest.stat().st_mtime_ns,
                "metadata_persist_age_wall_ns": persist_age, "latest_original_receive_age_mono_ns": receive_age,
                "first_original_recv_monotonic_ns": first_reader.first_recv_mono_ns,
                "metadata_arrival_vs_persisted": "original receive time and persistence mtime use separate clocks"},
            reason="derived from live PID/segment, observed lock owner, and persisted metadata")
    except (OSError, ValueError, KeyError, json.JSONDecodeError, gzip.BadGzipFile, zlib.error, StopIteration) as exc:
        result["health_observed_mono_ns"] = mono_ns() if observed_ns is None else observed_ns
        result["reason"] = f"UNKNOWN: {exc}"
    return result


def budget_proof(*, dated_utc: str, config_path: Path, runner_path: Path,
                 journal_path: Path, canonical_path: Path, daily_upper_usd,
                 cumulative_upper_usd, starting_nonce, pending_nonce, balance_evidence_path: Path,
                 fee_evidence_path: Path, now_utc=None) -> dict:
    """Build a hash-bound proof only from explicitly supplied evidence; missing inputs block."""
    from scripts.liq_wsnet.r028_trigger_runner import summarize_r028_journal, validate_budget_ledger
    from datetime import datetime, timezone
    now_utc = now_utc or datetime.now(timezone.utc)
    docs = {"config": config_path, "runner": runner_path, "journal": journal_path,
            "canonical_budget": canonical_path, "balance_evidence": balance_evidence_path,
            "fee_evidence": fee_evidence_path}
    missing = [name for name, path in docs.items() if not path.is_file()]
    result = {"schema": "r046-readonly-budget-proof-v1", "sender_state": "UNARMED",
              "status": "BLOCKED", "unknown_inputs": missing,
              "daily_upper_usd": str(daily_upper_usd) if daily_upper_usd is not None else None,
              "cumulative_upper_usd": str(cumulative_upper_usd) if cumulative_upper_usd is not None else None,
              "source_sha256": {name: sha256(path) for name, path in docs.items() if path.is_file()}}
    if result["unknown_inputs"]:
        return result
    try:
        if now_utc.date().isoformat() != dated_utc:
            raise ValueError("budget proof date must match current UTC date")
        # Existing parsers enforce journal continuity and canonical carry-in schema.
        ledger = validate_budget_ledger(canonical_path, journal_path, utc_today=dated_utc)
        own = summarize_r028_journal(journal_path, utc_today=dated_utc)
        if own.get("unresolved_nonce_count", 0) != 0:
            raise ValueError("probe journal already contains an unresolved nonce")
        config_doc = json.loads(config_path.read_text())
        if type(config_doc.get("starting_nonce")) is not int or config_doc["starting_nonce"] != starting_nonce:
            raise ValueError("config starting nonce differs from current read-only nonce evidence")
        daily = Decimal(str(daily_upper_usd)); cumulative = Decimal(str(cumulative_upper_usd))
        if (not daily.is_finite() or daily < 0 or not cumulative.is_finite() or cumulative < 0):
            raise ValueError("budget upper bounds must be finite and nonnegative")
        if type(starting_nonce) is not int or starting_nonce < 0 or type(pending_nonce) is not int or pending_nonce < 0:
            raise ValueError("nonce evidence must be nonnegative integers")
        if starting_nonce != pending_nonce:
            raise ValueError("starting nonce differs from current pending/latest nonce")
        evidence_docs = {}
        for name, path in (("balance", balance_evidence_path), ("fee", fee_evidence_path)):
            proof = json.loads(path.read_text())
            if proof.get("schema") != "r046-readonly-value-v1" or not isinstance(proof.get("observed_utc"), str):
                raise ValueError(f"{name} evidence schema/observation time missing")
            observed = datetime.fromisoformat(proof["observed_utc"].replace("Z", "+00:00"))
            age_seconds = (now_utc - observed.astimezone(timezone.utc)).total_seconds() if observed.tzinfo else float("inf")
            if age_seconds < -2 or age_seconds > 60:
                raise ValueError(f"{name} evidence is stale or from the future")
            value = Decimal(str(proof.get("value")))
            if not value.is_finite() or value < 0 or proof.get("unit") not in {"wei", "USD", "gwei"}:
                raise ValueError(f"{name} evidence value/unit invalid")
            if not re.fullmatch(r"[0-9a-fA-F]{64}", str(proof.get("source_sha256", ""))):
                raise ValueError(f"{name} source SHA missing")
            source_path = Path(str(proof.get("source_path", "")))
            if not source_path.is_file() or sha256(source_path) != proof["source_sha256"]:
                raise ValueError(f"{name} source path/SHA does not resolve")
            evidence_docs[name] = {"sha256": sha256(path), "source_sha256": proof["source_sha256"],
                                   "source_path": str(source_path), "observed_utc": proof["observed_utc"],
                                   "value": str(value), "unit": proof["unit"]}
        today_total = ledger["today_spent"] + own["today_spent"]
        cumulative_total = ledger["cumulative_spent"] + own["cumulative_spent"]
        if daily < today_total or cumulative < cumulative_total:
            raise ValueError("stated upper bound is below canonical carry-in plus own journal spend")
        if daily > Decimal("1") or cumulative > Decimal("3"):
            raise ValueError("R046 daily/cumulative hard cap exceeded")
        result.update(ledger_today_spent=str(ledger["today_spent"]),
                      ledger_cumulative_spent=str(ledger["cumulative_spent"]),
                      own_today_spent=str(own["today_spent"]), own_journal_spent=str(own["cumulative_spent"]),
                      dated_today_total_usd=str(today_total), dated_cumulative_total_usd=str(cumulative_total),
                      starting_nonce=starting_nonce, pending_nonce=pending_nonce,
                      balance_evidence=evidence_docs["balance"], fee_evidence=evidence_docs["fee"])
        result["status"] = "PASS"
    except Exception as exc:
        result["status"] = "BLOCKED"
        result["reason"] = f"UNKNOWN: {type(exc).__name__}: {exc}"
    return result


def stage_budget_ledger(*, dated_utc: str, carry_journal: Path, canonical_closure: Path,
                       output_journal: Path, output_ledger: Path, validation_journal: Path) -> dict:
    """Stage dated R028 carry-in from the allowlisted settled journal and canonical closure proof."""
    try:
        from datetime import date, datetime, timezone
        if date.fromisoformat(dated_utc).isoformat() != dated_utc:
            raise ValueError("dated UTC must be YYYY-MM-DD")
        if datetime.now(timezone.utc).date().isoformat() != dated_utc:
            raise ValueError("staged budget date must be the current UTC date")
        raw = carry_journal.read_bytes()
        rows = [json.loads(line) for line in raw.splitlines() if line]
        closure = json.loads(canonical_closure.read_text())
        if not isinstance(closure.get("derived_settlements"), list):
            raise ValueError("canonical closure has no derived settlement list")
        identities = {}
        for row in rows:
            key = (row.get("task_run_id"), row.get("nonce"))
            identities.setdefault(key, []).append(row)
        for settlement in closure["derived_settlements"]:
            run_id, nonce = settlement.get("task_run_id"), settlement.get("nonce")
            matches = identities.get((run_id, nonce), [])
            if len(matches) != 1:
                raise ValueError("canonical settlement is missing or duplicated in allowlisted carry journal")
            row = matches[0]
            if (row.get("status") != "SETTLED"
                    or str(row.get("spend_usd")) != str(settlement.get("spend_usd"))
                    or str(row.get("result", row.get("transaction_hash", ""))).lower()
                       != str(settlement.get("transaction_hash", "")).lower()):
                raise ValueError("canonical settlement differs from carry journal evidence")
        unresolved = set()
        cumulative = Decimal("0"); today = Decimal("0")
        for row in rows:
            run_id, nonce = row.get("task_run_id"), row.get("nonce")
            if not isinstance(run_id, str) or not re.search(r"20\d{6}T", run_id) or type(nonce) is not int:
                raise ValueError("carry journal row lacks dated run/nonce identity")
            key = (run_id, nonce)
            if row.get("status") == "SETTLED":
                amount = Decimal(str(row.get("spend_usd", "")))
                if not amount.is_finite() or amount < 0:
                    raise ValueError("carry journal has negative/nonfinite settled spend")
                cumulative += amount
                run_day = re.search(r"(20\d{6})T", run_id).group(1)
                run_date = f"{run_day[:4]}-{run_day[4:6]}-{run_day[6:8]}"
                if run_date == dated_utc:
                    today += amount
                unresolved.discard(key)
            elif row.get("status") in {"NOT_SENT_DISCARDED", "CONFIRMED", "RECONCILED_NOT_ONCHAIN"}:
                unresolved.discard(key)
            elif row.get("status") in {"ARMED", "INTENT", "SIGNED", "PENDING", "SEND_START", "UNKNOWN",
                                        "CANONICAL_WINNER", "RECEIPT", "LOSS_ACK", "INVALID"}:
                unresolved.add(key)
        if unresolved:
            raise ValueError("carry journal has unresolved nonce/spend evidence")
        output_journal.parent.mkdir(parents=True, exist_ok=True)
        output_ledger.parent.mkdir(parents=True, exist_ok=True)
        output_journal.write_bytes(raw)
        doc = {"coverage_complete": True, "through_utc": f"{dated_utc}T00:00:00Z",
            "cumulative_settled_usd": str(cumulative), "today_settled_usd": str(today),
            "source_journal": {"path": str(output_journal), "sha256": hashlib.sha256(raw).hexdigest()},
            "provenance": {"carry_journal_sha256": sha256(carry_journal),
                           "canonical_closure_sha256": sha256(canonical_closure),
                           "canonical_closure_settlements": len(closure["derived_settlements"])} }
        output_ledger.write_text(json.dumps(doc, sort_keys=True, indent=2) + "\n")
        # Confirm the generated artifact using the exact validator used by the live runner.
        from scripts.liq_wsnet.r028_trigger_runner import validate_budget_ledger
        if not validation_journal.is_file() or validation_journal.resolve() == output_journal.resolve():
            raise ValueError("independent empty run journal required for runner budget validation")
        checked = validate_budget_ledger(output_ledger, validation_journal, utc_today=dated_utc)
        return {"status": "PASS", "sender_state": "UNARMED", "ledger": doc,
                "validator_cumulative_usd": str(checked["cumulative_spent"]),
                "validator_today_usd": str(checked["today_spent"])}
    except Exception as exc:
        return {"status": "BLOCKED", "sender_state": "UNARMED",
                "reason": f"UNKNOWN: {type(exc).__name__}: {exc}"}


def _iter_gzip_jsonl(path: Path, *, byte_limit: int | None = None):
    decoder = None; pending = bytearray(); offset = 0; members = 0
    with path.open("rb") as source:
        while byte_limit is None or offset < byte_limit:
            take = 1024 * 1024 if byte_limit is None else min(1024 * 1024, byte_limit - offset)
            raw = source.read(take)
            if not raw:
                break
            offset += len(raw)
            compressed = raw
            while compressed:
                if decoder is None:
                    decoder = zlib.decompressobj(31)
                decoded = decoder.decompress(compressed, 1_000_000)
                pending.extend(decoded)
                if len(pending) > 1_000_000 and b"\n" not in pending:
                    raise ValueError("metadata JSONL row exceeds 1MB bound")
                while True:
                    newline = pending.find(b"\n")
                    if newline < 0:
                        break
                    line = bytes(pending[:newline]); del pending[:newline + 1]
                    try:
                        row = json.loads(line)
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    if isinstance(row, dict):
                        yield row
                if decoder.eof:
                    compressed = decoder.unused_data
                    decoder = None
                    members += 1
                elif decoder.unconsumed_tail:
                    remainder = decoder.unconsumed_tail
                    if len(remainder) == len(compressed) and not decoded:
                        raise ValueError("metadata gzip decoder made no progress")
                    compressed = remainder
                else:
                    compressed = b""
    if byte_limit is None and (decoder is not None or members == 0):
        raise ValueError("sealed metadata gzip did not reach end marker")


def _read_proven_metadata(path: Path, proof: dict, manifest: dict, needed_hashes: set[str]) -> list[dict]:
    run_dir = Path(manifest["evidence"]["run_dir"]).resolve()
    resolved = path.resolve()
    if resolved.parent != run_dir:
        raise ValueError("metadata path is outside the manifest-bound recorder run")
    declared = next((row for row in manifest["evidence"]["metadata_file_proofs"]
                     if Path(row["path"]).resolve() == resolved), None)
    if declared is None or declared != proof:
        raise ValueError("metadata file is not listed by the source manifest")
    if declared.get("sealed") is True:
        if path.stat().st_size != declared.get("size_bytes") or sha256(path) != declared.get("sha256"):
            raise ValueError("sealed metadata SHA/size differs from source manifest")
    elif declared.get("sealed") is False:
        limit = declared.get("prefix_bytes")
        if type(limit) is not int or limit < 0:
            raise ValueError("active metadata prefix length invalid")
        digest = hashlib.sha256(); offset = 0
        with path.open("rb") as stream:
            while offset < limit:
                chunk = stream.read(min(1024 * 1024, limit - offset))
                if not chunk:
                    break
                digest.update(chunk); offset += len(chunk)
        if offset != limit or digest.hexdigest() != declared.get("sha256_prefix"):
            raise ValueError("active metadata prefix differs from source manifest")
    else:
        raise ValueError("metadata proof has no sealed/prefix mode")
    rows = []
    byte_limit = declared.get("prefix_bytes") if declared.get("sealed") is False else None
    try:
        iter_rows = _iter_gzip_jsonl(path, byte_limit=byte_limit)
        for row in iter_rows:
            if str(row.get("tx_hash", "")).lower() not in needed_hashes:
                continue
            recv = row.get("recv_monotonic_ns")
            if type(recv) is not int or not (manifest["evidence"]["first_original_recv_monotonic_ns"]
                                               <= recv <= manifest["evidence"]["latest_original_recv_monotonic_ns"]):
                continue
            rows.append({**row, "source_id": manifest["source_id"],
                         "machine_id": manifest["machine_id"],
                         "clock_run_id": manifest["clock_run_id"],
                         "source_sha256": manifest["source_sha256"]})
    except zlib.error as exc:
        raise ValueError(f"metadata gzip proof invalid: {exc}") from None
    return rows


def _ledger_rows(path: Path) -> tuple[list[dict], int]:
    if not path.is_file():
        raise ValueError(f"required ledger missing: {path}")
    rows, parse_errors = [], 0
    for line in path.read_text().splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            parse_errors += 1
            continue
        if isinstance(row, dict):
            rows.append(row)
        else:
            parse_errors += 1
    return rows, parse_errors


def analyze_echo_sources(journal_path: Path, metadata_paths: list[Path], unknown_ledger_path: Path,
                        gap_ledger_path: Path, manifest_path: Path, recording_gap=False) -> dict:
    sends, echoes = [], []
    manifest = json.loads(manifest_path.read_text())
    if (manifest.get("recording_active") is not True or manifest.get("recording_health") != "HEALTHY"
            or manifest.get("clock_source_id") != "CLOCK_MONOTONIC"
            or not manifest.get("source_id") or not manifest.get("source_sha256")
            or not isinstance(manifest.get("evidence", {}).get("metadata_file_proofs"), list)):
        raise ValueError("source manifest does not prove a healthy recorder run and byte provenance")
    for line in journal_path.read_text().splitlines():
        try: row = json.loads(line)
        except json.JSONDecodeError: continue
        if row.get("status") == "ROUTE_RESULT": sends.append({**row, "tx_hash": row.get("result"),
            "t_send_mono_ns": row.get("t_send_mono_ns"), "source_sha256": row.get("source_sha256")})
    needed_hashes = {str(row.get("tx_hash", "")).lower() for row in sends}
    raw_sources = []
    for path in metadata_paths:
        proof = next((row for row in manifest["evidence"]["metadata_file_proofs"]
                      if Path(row["path"]).resolve() == path.resolve()), None)
        if proof is None:
            raise ValueError("input metadata path is not source-manifest bound")
        raw_sources.append({"path": str(path), "proof": proof})
        for row in _read_proven_metadata(path, proof, manifest, needed_hashes):
            if isinstance(row.get("tx_hash"), str):
                echoes.append({"tx_hash": row["tx_hash"], "t_echo_mono_ns": row["recv_monotonic_ns"],
                    "source_id": row["source_id"], "machine_id": row["machine_id"],
                    "clock_run_id": row["clock_run_id"], "source_sha256": row["source_sha256"],
                    "seq": row.get("seq")})
    unknown_rows, unknown_parse_errors = _ledger_rows(unknown_ledger_path)
    gap_rows, gap_parse_errors = _ledger_rows(gap_ledger_path)
    unknown_hashes = {str(row.get("tx_hash", row.get("transaction_hash", ""))).lower()
                      for row in unknown_rows if row.get("tx_hash") or row.get("transaction_hash")}
    valid_gaps = []
    unrecognized_gap_rows = 0
    for row in gap_rows:
        lo = row.get("start_mono_ns", row.get("from_mono_ns"))
        hi = row.get("end_mono_ns", row.get("to_mono_ns"))
        recognized = False
        if type(lo) is int and type(hi) is int and 0 <= lo <= hi:
            valid_gaps.append({"mono": (lo, hi)})
            recognized = True
        seq_lo = row.get("seq_start", row.get("start_seq", row.get("first_missing_seq")))
        seq_hi = row.get("seq_end", row.get("end_seq", row.get("last_missing_seq")))
        if type(seq_lo) is int and type(seq_hi) is int and 0 <= seq_lo <= seq_hi:
            valid_gaps.append({"seq": (seq_lo, seq_hi)})
            recognized = True
        if not recognized and row.get("type") in {"gap", "feed_gap", "sequence_gap"}:
            unrecognized_gap_rows += 1
    def echo_gap(echo):
        recv = echo.get("t_echo_mono_ns")
        seq = echo.get("seq")
        return any(("mono" in gap and type(recv) is int and gap["mono"][0] <= recv <= gap["mono"][1])
                   or ("seq" in gap and type(seq) is int and gap["seq"][0] <= seq <= gap["seq"][1])
                   for gap in valid_gaps)
    usable_echoes = [row for row in echoes if not echo_gap(row)]
    result = pair_echoes(sends, usable_echoes, recording_gap=recording_gap)
    for paired in result["paired"]:
        if str(paired.get("tx_hash", "")).lower() in unknown_hashes:
            paired.pop("delta_ours_ms", None)
            paired.update(status="UNKNOWN", reason="matching_tx_hash_in_unknown_transaction_ledger")
        elif recording_gap:
            paired.pop("delta_ours_ms", None)
            paired.update(status="UNKNOWN", reason="caller_declared_recording_gap")
    result["n_paired"] = sum(row.get("status") == "PAIRED" for row in result["paired"])
    result["n_unknown"] = sum(row.get("status") == "UNKNOWN" for row in result["paired"])
    result["coverage"] = result["n_paired"] / result["n_sent"] if result["n_sent"] else None
    per_route = {}
    for route in ("rh_official", "blockrazor_us"):
        route_sends = [row for row in sends if row.get("route_selected") == route]
        part = pair_echoes(route_sends, usable_echoes, recording_gap=recording_gap)
        for row in part["paired"]:
            if str(row.get("tx_hash", "")).lower() in unknown_hashes or recording_gap:
                row.pop("delta_ours_ms", None); row["status"] = "UNKNOWN"
        part["n_paired"] = sum(row.get("status") == "PAIRED" for row in part["paired"])
        part["n_unknown"] = sum(row.get("status") == "UNKNOWN" for row in part["paired"])
        vals = [x["delta_ours_ms"] for x in part["paired"] if x.get("status") == "PAIRED"]
        enough = len(vals) >= 25
        denominator_enough = len(route_sends) >= 25
        per_route[route] = {"n_sent": len(route_sends), "n_paired": len(vals),
            "n_unknown": part["n_unknown"], "status": "PASS" if enough and not part["n_unknown"] else
                ("DEGENERATE" if not denominator_enough else "UNKNOWN"),
            "included_in_total": denominator_enough,
            "p10_ms": sorted(vals)[int(.1 * (len(vals)-1))] if enough else None,
            "p50_ms": statistics.median(vals) if enough else None,
            "p90_ms": sorted(vals)[int(.9 * (len(vals)-1))] if enough else None}
    result["per_route"] = per_route
    included_routes = [route for route, row in per_route.items() if row["included_in_total"]]
    excluded_routes = [route for route, row in per_route.items() if not row["included_in_total"]]
    result["included_routes"] = included_routes
    result["excluded_degenerate_routes"] = excluded_routes
    result["quantile_status"] = ("DEGENERATE" if excluded_routes or not included_routes else
        ("UNKNOWN" if unrecognized_gap_rows or gap_parse_errors or unknown_parse_errors else
         ("PASS" if all(per_route[route]["status"] == "PASS" for route in included_routes) else "UNKNOWN")))
    result["raw_sources"] = raw_sources
    result["unknown_ledger"] = {"path": str(unknown_ledger_path), "sha256": sha256(unknown_ledger_path),
        "rows": len(unknown_rows), "parse_errors": unknown_parse_errors,
        "matching_unknown_hashes": len(unknown_hashes)}
    result["gap_ledger"] = {"path": str(gap_ledger_path), "sha256": sha256(gap_ledger_path),
        "rows": len(gap_rows), "recognized_gaps": len(valid_gaps),
        "matched_echo_rows": len(echoes) - len(usable_echoes),
        "unrecognized_gap_rows": unrecognized_gap_rows, "parse_errors": gap_parse_errors}
    result["source_manifest"] = {"path": str(manifest_path), "sha256": sha256(manifest_path),
        "source_id": manifest["source_id"], "clock_run_id": manifest["clock_run_id"],
        "machine_id": manifest["machine_id"], "source_sha256": manifest["source_sha256"]}
    result["pairing_identity_status"] = "AVAILABLE_FROM_HASH_BOUND_RUN_PROVENANCE" if echoes else "UNKNOWN_NO_ECHO_ROWS"
    result["official_route_mapping"] = {"runner": "rh_official", "analysis": "Bofficial"}
    result["status"] = result["quantile_status"]
    return result


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="command", required=True)
    h = sub.add_parser("health"); h.add_argument("--run-dir", type=Path, required=True)
    h.add_argument("--lock", type=Path, default=Path("/home/ubuntu/ohio_research/liq-feed.lock"))
    h.add_argument("--output", type=Path, required=True); h.add_argument("--watch-seconds", type=int, default=0)
    e = sub.add_parser("echo"); e.add_argument("--journal", type=Path, required=True)
    e.add_argument("--metadata", type=Path, action="append", required=True)
    e.add_argument("--unknown-ledger", type=Path, required=True); e.add_argument("--gap-ledger", type=Path, required=True)
    e.add_argument("--manifest", type=Path, required=True)
    e.add_argument("--output", type=Path, required=True)
    e.add_argument("--recording-gap", action="store_true")
    b = sub.add_parser("budget"); b.add_argument("--dated-utc", required=True)
    b.add_argument("--config", type=Path, required=True); b.add_argument("--runner", type=Path, required=True)
    b.add_argument("--journal", type=Path, required=True); b.add_argument("--canonical", type=Path, required=True)
    b.add_argument("--daily-upper-usd", required=True); b.add_argument("--cumulative-upper-usd", required=True)
    b.add_argument("--starting-nonce", type=int, required=True); b.add_argument("--pending-nonce", type=int, required=True)
    b.add_argument("--balance-evidence", type=Path, required=True); b.add_argument("--fee-evidence", type=Path, required=True)
    b.add_argument("--output", type=Path, required=True)
    s = sub.add_parser("stage-budget"); s.add_argument("--dated-utc", required=True)
    s.add_argument("--carry-journal", type=Path, required=True); s.add_argument("--closure", type=Path, required=True)
    s.add_argument("--output-journal", type=Path, required=True); s.add_argument("--output-ledger", type=Path, required=True)
    s.add_argument("--validation-journal", type=Path, required=True)
    s.add_argument("--output", type=Path, required=True)
    args = p.parse_args(argv)
    if args.command == "health":
        if not 0 <= args.watch_seconds <= 86400:
            p.error("watch duration must be within one day")
        deadline = time.monotonic() + args.watch_seconds
        while True:
            result = health_snapshot(args.run_dir, lock_path=args.lock)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            tmp = args.output.with_name(args.output.name + ".tmp")
            tmp.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
            os.replace(tmp, args.output)
            if result.get("recording_health") != "HEALTHY" or time.monotonic() >= deadline:
                break
            time.sleep(min(1, max(0, deadline - time.monotonic())))
        print(json.dumps({"status": result.get("recording_health"), "sender_state": "UNARMED",
                          "output": str(args.output)}, sort_keys=True))
        return 0 if result.get("recording_health") == "HEALTHY" else 2
    else:
        if args.command == "echo":
            try:
                result = analyze_echo_sources(args.journal, args.metadata, args.unknown_ledger,
                    args.gap_ledger, args.manifest, recording_gap=args.recording_gap)
            except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
                result = {"status": "UNKNOWN", "quantile_status": "UNKNOWN",
                          "sender_state": "UNARMED", "reason": f"UNKNOWN: {type(exc).__name__}: {exc}"}
        elif args.command == "budget":
            result = budget_proof(dated_utc=args.dated_utc, config_path=args.config, runner_path=args.runner,
                journal_path=args.journal, canonical_path=args.canonical,
                daily_upper_usd=args.daily_upper_usd, cumulative_upper_usd=args.cumulative_upper_usd,
                starting_nonce=args.starting_nonce, pending_nonce=args.pending_nonce,
                balance_evidence_path=args.balance_evidence, fee_evidence_path=args.fee_evidence)
        else:
            result = stage_budget_ledger(dated_utc=args.dated_utc, carry_journal=args.carry_journal,
                canonical_closure=args.closure, output_journal=args.output_journal, output_ledger=args.output_ledger,
                validation_journal=args.validation_journal)
        if args.command == "stage-budget":
            args.output_ledger.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, sort_keys=True, indent=2) + "\n")
    print(json.dumps({"status": result.get("status", result.get("quantile_status")),
                      "sender_state": "UNARMED", "output": str(args.output)}, sort_keys=True))
    return 0 if result.get("status") == "PASS" else 2


if __name__ == "__main__": raise SystemExit(main())
