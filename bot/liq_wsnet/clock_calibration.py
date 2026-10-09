"""Read-only host/NTP and latest-block clock observer; consumes existing pooled RPC snapshots."""
from __future__ import annotations

from pathlib import Path
from typing import Any
import hashlib
import json
import math
import re
import statistics
import subprocess
import time


def parse_chrony_tracking(output: str, captured_at_ns: int) -> dict[str, Any]:
    def match(pattern: str) -> str | None:
        found = re.search(pattern, output, re.IGNORECASE | re.MULTILINE)
        return found.group(1).strip() if found else None

    try:
        stratum = int(match(r"^Stratum\s*:\s*(\d+)") or "")
        system = re.search(r"^System time\s*:\s*([+-]?[0-9.eE+-]+)\s+seconds\s+(slow|fast)\s+of NTP time",
                           output, re.IGNORECASE | re.MULTILINE)
        root_dispersion = float(match(r"^Root dispersion\s*:\s*([0-9.eE+-]+)\s+seconds") or "")
        leap = match(r"^Leap status\s*:\s*(.+)") or ""
        if not system:
            raise ValueError("system offset missing")
        magnitude = float(system.group(1)) * 1000
        adjustment = magnitude if system.group(2).lower() == "slow" else -magnitude
        status = "SYNCED" if 1 <= stratum < 16 and leap.lower() == "normal" else "UNKNOWN"
        return {"status": status, "captured_at_ns": captured_at_ns, "stratum": stratum,
                "leap_status": leap, "ntp_adjustment_ms": adjustment,
                "root_dispersion_ms": root_dispersion * 1000,
                "tracking_sha256": hashlib.sha256(output.encode()).hexdigest()}
    except (TypeError, ValueError):
        return {"status": "UNKNOWN", "captured_at_ns": captured_at_ns,
                "reason": "chrony tracking fields missing or invalid",
                "tracking_sha256": hashlib.sha256(output.encode()).hexdigest()}


def read_chrony_tracking(runner=subprocess.run) -> dict[str, Any]:
    captured = time.time_ns()
    try:
        result = runner(["chronyc", "tracking"], capture_output=True, text=True,
                        timeout=2, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "UNKNOWN", "captured_at_ns": captured,
                "reason": f"chronyc unavailable ({type(exc).__name__})"}
    if result.returncode != 0:
        return {"status": "UNKNOWN", "captured_at_ns": captured,
                "reason": f"chronyc tracking exit {result.returncode}"}
    return parse_chrony_tracking(result.stdout, captured)


def valid_clock_observations(observations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the single validated sample set used by every calibration consumer."""
    valid = []
    for row in observations:
        if not isinstance(row, dict):
            continue
        ntp = row.get("ntp") or {}
        if not isinstance(ntp, dict):
            continue
        try:
            block = int(row["block_number"])
            block_ts = int(row["block_timestamp"])
            block_hash = str(row["block_hash"]).lower()
            start = int(row["request_started_ns"])
            end = int(row["response_received_ns"])
            correction = float(ntp["ntp_adjustment_ms"])
            dispersion = float(ntp["root_dispersion_ms"])
            if (block < 0 or len(block_hash) != 66 or not block_hash.startswith("0x")
                    or any(char not in "0123456789abcdef" for char in block_hash[2:])
                    or end < start or ntp.get("status") != "SYNCED"
                    or int(ntp["stratum"]) not in range(1, 16)
                    or str(ntp.get("leap_status", "")).lower() != "normal"
                    or dispersion < 0 or dispersion > 1000):
                continue
            midpoint_ns = (start + end) / 2
            wall_epoch = midpoint_ns / 1e9 + correction / 1000
            rtt_ms = (end - start) / 1e6
            if not math.isfinite(correction) or not math.isfinite(dispersion):
                continue
            valid.append({"block": block, "block_ts": block_ts, "wall": wall_epoch,
                          "response_ns": end, "rtt_ms": rtt_ms, "dispersion_ms": dispersion,
                          "phase": wall_epoch % 1.0})
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    return sorted(valid, key=lambda row: row["wall"])


def calibrate_observations(observations: list[dict[str, Any]], *, max_uncertainty_ms: float = 1000.0,
                           min_samples: int = 30, min_span_seconds: float = 60.0) -> dict[str, Any]:
    valid = valid_clock_observations(observations)
    latest_valid_ns = max((row["response_ns"] for row in valid), default=None)
    valid.sort(key=lambda row: row["wall"])
    if len(valid) < 2:
        return {"status": "UNKNOWN", "reason": "insufficient synchronized block snapshots",
                "sample_count": len(valid), "resolution_ms": 1000,
                "clock_offset_ms": None, "offset_estimate_ms": None,
                "offset_interval_ms": None, "uncertainty_ms": None,
                "latest_valid_observation_ns": latest_valid_ns}
    cadence = []
    for before, after in zip(valid, valid[1:]):
        elapsed = after["wall"] - before["wall"]
        blocks = after["block"] - before["block"]
        if elapsed > 0 and blocks > 0:
            cadence.append(elapsed / blocks)
    cadence_s = statistics.median(cadence) if cadence else None
    # Model integer block timestamps as floor-quantized to one second. Add the
    # 0.5 s quantization midpoint and half a measured block interval (latest-block
    # age midpoint); report the 1 s resolution and its sampling uncertainty below.
    raw_offsets = [((row["block_ts"] + 0.5 - row["wall"]) + (cadence_s or 0) / 2) * 1000
                   for row in valid]
    offset_ms = statistics.median(raw_offsets)
    deviations = [abs(value - offset_ms) for value in raw_offsets]
    mad_ms = statistics.median(deviations)
    n = len(valid)
    timestamp_term_ms = 1000 / math.sqrt(12 * n)
    sampling_term_ms = 1.96 * 1.4826 * mad_ms / math.sqrt(n)
    cadence_term_ms = ((cadence_s or 0) * 1000 / math.sqrt(12 * n))
    rtt_term_ms = statistics.median(row["rtt_ms"] for row in valid) / 2
    ntp_term_ms = max(row["dispersion_ms"] for row in valid)
    uncertainty = math.sqrt(timestamp_term_ms**2 + sampling_term_ms**2 + cadence_term_ms**2
                            + rtt_term_ms**2 + ntp_term_ms**2)
    phase_bins = len({min(9, int(row["phase"] * 10)) for row in valid})
    span = valid[-1]["wall"] - valid[0]["wall"]
    status = "LEARNED"
    reason = None
    if n < min_samples or span < min_span_seconds or cadence_s is None:
        status, reason = "UNKNOWN", "insufficient sample count, span, or block cadence"
    elif phase_bins < 8:
        status, reason = "UNKNOWN", "latest-block samples do not cover timestamp phases"
    elif uncertainty > max_uncertainty_ms:
        status, reason = "UNKNOWN", "clock uncertainty exceeds configured bound"
    return {"status": status, "reason": reason, "method": "pooled_latest_block_plus_chrony_tracking",
            "clock_offset_ms": round(offset_ms, 3) if status == "LEARNED" else None,
            "offset_estimate_ms": round(offset_ms, 3),
            "offset_interval_ms": [round(offset_ms - uncertainty, 3), round(offset_ms + uncertainty, 3)],
            "uncertainty_ms": round(uncertainty, 3), "max_uncertainty_ms": max_uncertainty_ms,
            "timestamp_resolution_ms": 1000, "sample_count": n,
            "latest_valid_observation_ns": latest_valid_ns,
            "span_seconds": round(span, 3), "phase_bins": phase_bins,
            "estimated_block_interval_ms": round((cadence_s or 0) * 1000, 3),
            "ntp_status": "SYNCED", "ntp_max_root_dispersion_ms": round(ntp_term_ms, 3),
            "request_rtt_median_ms": round(statistics.median(row["rtt_ms"] for row in valid), 3)}


class ClockCalibrationObserver:
    def __init__(self, observations_path: Path, calibration_path: Path,
                 initial_offset_bytes: int = 0, max_uncertainty_ms: float = 1000.0,
                 ntp_reader=read_chrony_tracking):
        self.observations_path = observations_path
        self.calibration_path = calibration_path
        self.initial_offset_bytes = initial_offset_bytes
        self.max_uncertainty_ms = max_uncertainty_ms
        self.ntp_reader = ntp_reader
        self.observations_path.parent.mkdir(parents=True, exist_ok=True)

    def observe(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        row = {"observed_at_ns": time.time_ns(), "block_number": snapshot.get("block_number"),
               "block_hash": snapshot.get("block_hash"), "block_timestamp": snapshot.get("block_timestamp"),
               "request_started_ns": snapshot.get("request_started_ns"),
               "response_received_ns": snapshot.get("response_received_ns"),
               "ntp": self.ntp_reader()}
        with self.observations_path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, sort_keys=True) + "\n")
            stream.flush()
            import os
            os.fsync(stream.fileno())
        raw = self.observations_path.read_bytes()[self.initial_offset_bytes:]
        observations = []
        for line in raw.decode("utf-8").splitlines():
            try:
                candidate = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(candidate, dict):
                observations.append(candidate)
        result = calibrate_observations(observations, max_uncertainty_ms=self.max_uncertainty_ms)
        computed_at_ns = time.time_ns()
        latest_valid_ns = result.get("latest_valid_observation_ns")
        if (result.get("status") == "LEARNED" and
                (not isinstance(latest_valid_ns, int) or computed_at_ns < latest_valid_ns
                 or computed_at_ns - latest_valid_ns > 20_000_000_000)):
            result.update({"status": "UNKNOWN", "reason": "latest valid synchronized sample is stale",
                           "clock_offset_ms": None})
        result.update({"computed_at_ns": computed_at_ns,
                       "observations_sha256": hashlib.sha256(raw).hexdigest(),
                       "observations_offset_bytes": self.initial_offset_bytes,
                       "observations_end_bytes": self.initial_offset_bytes + len(raw)})
        with self.calibration_path.open("w", encoding="utf-8") as stream:
            json.dump(result, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            import os
            os.fsync(stream.fileno())
        return result


def read_calibration(path: Path | None, observations_path: Path | None = None,
                     max_uncertainty_ms: float = 1000.0,
                     expected_offset_bytes: int | None = None,
                     max_age_seconds: float = 20.0) -> dict[str, Any]:
    if path is None or observations_path is None:
        return {"status": "UNKNOWN", "reason": "clock calibration and observation paths are required"}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        raw = observations_path.read_bytes()
        offset = int(data.get("observations_offset_bytes", -1))
        if not 0 <= offset <= len(raw):
            raise ValueError("invalid observation offset")
        window = raw[offset:]
        rows = [json.loads(line) for line in window.decode("utf-8").splitlines() if line.strip()]
        computed = calibrate_observations(rows, max_uncertainty_ms=max_uncertainty_ms)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError, TypeError, ValueError):
        return {"status": "UNKNOWN", "reason": "clock calibration evidence is unavailable or invalid"}
    computed_at_ns = data.get("computed_at_ns")
    age_seconds = (time.time_ns() - int(computed_at_ns)) / 1e9 if isinstance(computed_at_ns, (int, float)) else float("inf")
    evidence_hash = hashlib.sha256(window).hexdigest()
    latest_valid_ns = computed.get("latest_valid_observation_ns")
    latest_age_seconds = ((time.time_ns() - int(latest_valid_ns)) / 1e9
                          if isinstance(latest_valid_ns, int) else float("inf"))
    if (data.get("method") != "pooled_latest_block_plus_chrony_tracking"
            or data.get("status") != "LEARNED"
            or computed.get("status") != "LEARNED"
            or age_seconds < 0 or age_seconds > max_age_seconds
            or latest_age_seconds < 0 or latest_age_seconds > max_age_seconds
            or not isinstance(data.get("clock_offset_ms"), (int, float))
            or not isinstance(data.get("uncertainty_ms"), (int, float))
            or data["uncertainty_ms"] > max_uncertainty_ms
            or data.get("observations_sha256") != evidence_hash
            or data.get("observations_end_bytes") != offset + len(window)
            or data.get("latest_valid_observation_ns") != computed.get("latest_valid_observation_ns")
            or data.get("clock_offset_ms") != computed.get("clock_offset_ms")
            or data.get("uncertainty_ms") != computed.get("uncertainty_ms")
            or (expected_offset_bytes is not None and offset != expected_offset_bytes)):
        return {"status": "UNKNOWN", "reason": data.get("reason", "clock calibration evidence failed validation"),
                "uncertainty_ms": data.get("uncertainty_ms")}
    return data


def verify_calibration_proof(proof: dict[str, Any], observation_raw: bytes,
                             expected_offset_bytes: int, signed_at_ns: int,
                             max_age_seconds: float = 20.0,
                             max_uncertainty_ms: float = 1000.0) -> bool:
    try:
        start = int(proof["observations_offset_bytes"])
        end = int(proof["observations_end_bytes"])
        computed_at = int(proof["computed_at_ns"])
        latest = int(proof["latest_valid_observation_ns"])
        if start != expected_offset_bytes or not start <= end <= len(observation_raw):
            return False
        if computed_at < latest or computed_at > signed_at_ns or signed_at_ns - computed_at > max_age_seconds * 1e9:
            return False
        if latest > signed_at_ns or signed_at_ns - latest > max_age_seconds * 1e9:
            return False
        window = observation_raw[start:end]
        if not window.endswith(b"\n") or hashlib.sha256(window).hexdigest() != proof["observations_sha256"]:
            return False
        rows = [json.loads(line) for line in window.decode("utf-8").splitlines() if line.strip()]
        learned = calibrate_observations(rows, max_uncertainty_ms=max_uncertainty_ms)
        raw_latest = learned.get("latest_valid_observation_ns")
        if not isinstance(raw_latest, int) or latest != raw_latest:
            return False
        if computed_at < raw_latest or signed_at_ns - raw_latest < 0 or signed_at_ns - raw_latest > max_age_seconds * 1e9:
            return False
        return (proof.get("status") == "LEARNED"
                and proof.get("method") == "pooled_latest_block_plus_chrony_tracking"
                and learned.get("status") == "LEARNED"
                and int(proof.get("sample_count", -1)) == learned.get("sample_count")
                and proof.get("clock_offset_ms") == learned.get("clock_offset_ms")
                and proof.get("uncertainty_ms") == learned.get("uncertainty_ms")
                and proof.get("offset_interval_ms") == learned.get("offset_interval_ms")
                and float(proof["uncertainty_ms"]) <= max_uncertainty_ms)
    except (KeyError, TypeError, ValueError, OverflowError, UnicodeDecodeError, json.JSONDecodeError):
        return False
