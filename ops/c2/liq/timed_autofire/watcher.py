#!/usr/bin/env python3
"""Fail-closed C006 timed probe watcher. No feed connections are made here."""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat().replace("+00:00", "Z")


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        dfd = os.open(path.parent, os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def append_jsonl(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
        f.flush()
        os.fsync(f.fileno())


def notify(cfg: dict, message: str, probe_result: dict | None = None) -> None:
    # Notifications are local append-only events; a separate Mac transport may tail this file.
    event = {"ts": iso_now(), "message": message}
    if probe_result is not None:
        event["probe_result"] = probe_result
    append_jsonl(Path(cfg["notification_log"]), event)


def stop(cfg: dict, state: dict, why: str) -> None:
    state["stopped"] = True
    state["stop_reason"] = why
    state["updated_at"] = iso_now()
    atomic_json(Path(cfg["state_file"]), state)
    notify(cfg, "[BLOCKED] " + why)


def load_state(path: Path) -> dict:
    if not path.exists():
        return {"version": 1, "cursor": 0, "source_identity": None,
                "plans": {}, "pending": {}, "attempts": [], "stopped": False}
    return json.loads(path.read_text())


def file_identity(path: Path) -> dict:
    st = path.stat()
    return {"dev": st.st_dev, "ino": st.st_ino, "size": st.st_size}


def mirror_append(source: Path, mirror: Path, state: dict, cfg: dict) -> None:
    """Mirror exact source bytes by append only, rejecting replacement/truncation/prefix drift."""
    ident = file_identity(source)
    prior = state.get("source_identity")
    cursor = int(state.get("cursor", 0))
    if prior and (ident["dev"], ident["ino"]) != (prior["dev"], prior["ino"]):
        raise RuntimeError("source inode changed")
    if prior and ident["size"] < cursor:
        raise RuntimeError("source truncated")
    expected = cfg.get("source_prefix", "")
    if expected and not str(source).startswith(expected):
        raise RuntimeError("source path prefix mismatch")
    mirror.parent.mkdir(parents=True, exist_ok=True)
    if not mirror.exists():
        if cursor:
            raise RuntimeError("mirror missing with nonzero cursor")
        mirror.touch(exist_ok=False)
    if mirror.stat().st_size != cursor:
        raise RuntimeError("mirror size/offset mismatch")
    with source.open("rb") as src, mirror.open("ab") as dst:
        src.seek(cursor)
        chunk = src.read()
        if chunk:
            dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
            cursor += len(chunk)
    state["cursor"] = cursor
    state["source_identity"] = {"dev": ident["dev"], "ino": ident["ino"], "size": cursor}
    state["mirror_lag_bytes"] = max(0, ident["size"] - cursor)


def read_complete_rows(path: Path, offset: int) -> tuple[list[dict], int]:
    with path.open("rb") as f:
        f.seek(offset)
        data = f.read()
    end = data.rfind(b"\n") + 1
    rows = []
    for raw in data[:end].splitlines():
        if not raw:
            continue
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            raise ValueError("schedule row is not an object")
        rows.append(obj)
    return rows, offset + end


def date_key(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).date().isoformat()


def attempts_today(state: dict, now: float | None = None) -> int:
    key = date_key(time.time() if now is None else now)
    return sum(1 for a in state.get("attempts", []) if a.get("date") == key)


def budget_ok(cfg: dict) -> bool:
    """Conservative ledger gate; malformed/missing or over-limit ledgers fail closed."""
    p = Path(cfg["budget_ledger"])
    try:
        obj = json.loads(p.read_text())
        if obj.get("coverage_complete") is not True:
            return False
        today = utc_now().date().isoformat()
        through = dt.datetime.fromisoformat(str(obj["through_utc"]).replace("Z", "+00:00"))
        daily = float(obj["today_settled_usd"]) if through.date().isoformat() == today else 0.0
        cumulative = float(obj["cumulative_settled_usd"])
        journal_path = Path(cfg["common_journal"])
        if journal_path.exists():
            for line in journal_path.read_text().splitlines():
                if not line:
                    continue
                event = json.loads(line)
                stamp = dt.datetime.fromisoformat(str(event["timestamp_utc"]).replace("Z", "+00:00"))
                if stamp > through and event.get("status") == "SETTLED":
                    spent = float(event.get("spend_usd", event.get("settled_spend_usd")))
                    cumulative += spent
                    if stamp.date().isoformat() == today:
                        daily += spent
        cap_date = dt.date.fromisoformat(cfg.get("cumulative_cap_date", "2026-10-16"))
        return daily <= 1.0 and (utc_now().date() > cap_date or cumulative <= 3.0)
    except (OSError, KeyError, ValueError, TypeError, json.JSONDecodeError):
        return False


def eligible(row: dict, now: float) -> tuple[bool, str]:
    status = str(row.get("status", "")).upper()
    if status == "CANCELLED":
        return False, "CANCELLED"
    if status not in ("NEW", "UPDATED"):
        return False, "unsupported status"
    try:
        target = float(row["ts_target"])
        lead = float(row["lead_s"])
    except (KeyError, TypeError, ValueError):
        return False, "invalid timing fields"
    delta = target - now
    if delta > 25 * 60:
        return False, ">25min"
    if delta < 3 or lead < 3:
        return False, "lead<3s"
    return True, "eligible"


def invoke(argv: list[str], timeout: int) -> subprocess.CompletedProcess:
    # argv is a structured config list; no shell, no secrets in arguments.
    return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, timeout=timeout,
                          check=False, close_fds=True)


def run_one(cfg: dict, row: dict, state: dict, runner_lock) -> bool:
    pred = str(row["pred_id"])
    plan = state["plans"].get(pred, {})
    # A plan is durably closed before a nonce can be consumed; restart never resends it.
    if plan.get("closed"):
        return True
    now = time.time()
    target = float(row["ts_target"])
    timeout = max(1, min(1800, int(target - now + 180)))
    if timeout < 1:
        state["plans"][pred] = {"closed": True, "result": "SKIPPED lead<3s"}
        atomic_json(Path(cfg["state_file"]), state)
        notify(cfg, f"[DONE] timed-run {pred} pred={pred} SKIPPED lead<3s")
        return True
    if not budget_ok(cfg):
        stop(cfg, state, "budget unknown or cap exceeded")
        return False
    if Path(cfg["probe_stop_stat"]).exists():
        stop(cfg, state, "PROBE_STOP exists before config generation")
        return False
    run_id = "c2liq-timed-" + dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:6]
    run_dir = Path(cfg["run_root"]) / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    config_path = run_dir / "r028-live-config.json"
    # The accepted helper owns config construction and key3 reference handling.
    cp = invoke(cfg["make_config_argv"] + [str(run_dir)], int(cfg.get("helper_timeout_s", 120)))
    if cp.returncode:
        state["plans"][pred] = {"closed": True, "result": "NOT_SENT config failure"}
        state["terminal_failure"] = "config helper failed"
        state["stopped"] = True
        state["stop_reason"] = "config helper failed"
        atomic_json(Path(cfg["state_file"]), state)
        notify(cfg, f"[BLOCKED] timed-run {run_id} pred={pred} NOT_SENT config failure")
        return False
    if not config_path.exists():
        stop(cfg, state, "config helper produced no config")
        return False
    config = json.loads(config_path.read_text())
    if config.get("trigger_source") != "timed" or config.get("timed_lead_mode") != "rotate":
        stop(cfg, state, "config helper did not produce timed rotate config")
        return False
    if config.get("timed_leads_ms") != [0, 50, 100, 200] or float(config.get("timed_min_lead_s", 0)) < 3:
        stop(cfg, state, "config helper timed lead fields mismatch")
        return False
    if config.get("route_arms") != ["eira_az3"]:
        stop(cfg, state, "config helper route is not EIRA-only")
        return False
    try:
        quote_asof = dt.datetime.fromisoformat(str(config["eth_usd_asof_utc"]).replace("Z", "+00:00"))
        quote_age = (utc_now() - quote_asof).total_seconds()
        if quote_age < -60 or quote_age > 3600 or float(config.get("eth_usd_max_age_seconds", 0)) > 3600:
            raise ValueError("quote age outside 0..3600 seconds")
    except (KeyError, TypeError, ValueError) as e:
        stop(cfg, state, f"config quote proof invalid/stale: {e}")
        return False
    config["timed_schedule_path"] = cfg["official_mirror"]
    config["run_timeout_seconds"] = timeout
    config["max_triggers"] = 1
    config_path.write_text(json.dumps(config, sort_keys=True) + "\n")
    config_sha = hashlib.sha256(config_path.read_bytes()).hexdigest()
    state["plans"][pred] = {"closed": True, "run_id": run_id, "config_sha256": config_sha,
                            "result": "in_progress", "created_at": iso_now()}
    atomic_json(Path(cfg["state_file"]), state)
    pf = invoke(cfg["preflight_argv"] + ["--config", str(config_path), "--preflight-only",
                "--preflight-output", str(run_dir / "preflight.json")],
                int(cfg.get("preflight_timeout_s", 180)))
    try:
        proof = json.loads((run_dir / "preflight.json").read_text())
    except (OSError, json.JSONDecodeError):
        proof = {}
    if (pf.returncode or "PREFLIGHT_PASS" not in pf.stdout or proof.get("status") != "PREFLIGHT_PASS"
            or proof.get("config_sha256") != config_sha
            or proof.get("runner_sha256") != cfg["accepted_runner_sha256"]
            or proof.get("key_opened") is not False):
        state["plans"][pred]["result"] = "NOT_SENT preflight not PASS"
        atomic_json(Path(cfg["state_file"]), state)
        notify(cfg, f"[DONE] timed-run {run_id} pred={pred} NOT_SENT preflight not PASS")
        state["terminal_failure"] = "preflight not PASS"
        state["stopped"] = True
        state["stop_reason"] = "preflight not PASS"
        atomic_json(Path(cfg["state_file"]), state)
        notify(cfg, f"[BLOCKED] timed-run {run_id} pred={pred} preflight failure; watcher halted")
        return False
    if Path(cfg["probe_stop_stat"]).exists():
        stop(cfg, state, "PROBE_STOP exists immediately before spawn")
        return False
    attempts = state["attempts"]
    if attempts_today(state) >= 20:
        stop(cfg, state, "daily run attempt cap 20 reached")
        return False
    if not cfg.get("root_live_activation", False):
        state["plans"][pred]["result"] = "NOT_SENT root activation disabled"
        state["terminal_failure"] = "root activation disabled"
        state["stopped"] = True
        state["stop_reason"] = "root activation disabled"
        atomic_json(Path(cfg["state_file"]), state)
        notify(cfg, f"[BLOCKED] timed-run {run_id} pred={pred} NOT_SENT root activation disabled")
        return False
    # PROBE_STOP and budget are checked once more while holding the shared full-run lock.
    if Path(cfg["probe_stop_stat"]).exists() or not budget_ok(cfg):
        stop(cfg, state, "STOP/budget gate failed immediately before runner")
        return False
    attempts.append({"date": date_key(time.time()), "pred_id": pred, "run_id": run_id})
    state["attempts"] = attempts
    atomic_json(Path(cfg["state_file"]), state)
    argv = cfg["runner_argv"] + ["--live", "--ack-live-risk", "--accepted-runner-sha256",
             cfg["accepted_runner_sha256"], "--config", str(config_path), "--preflight-proof",
             str(run_dir / "preflight.json"), "--journal", cfg["common_journal"], "--results-output",
             str(run_dir / "results.json"), "--task-run-id", run_id, "--target-pool-evidence",
             cfg["target_pool_evidence"], "--budget-ledger", cfg["budget_ledger"], "--max-triggers",
             "1"]
    try:
        proc = invoke(argv, timeout + int(cfg.get("outer_grace_s", 30)))
        output = proc.stdout[-4000:]
        try:
            payload = json.loads((run_dir / "results.json").read_text())
            results = payload.get("results") if isinstance(payload, dict) else payload
            if not isinstance(results, list) or not results:
                raise ValueError("results absent/empty")
        except (OSError, ValueError, json.JSONDecodeError) as e:
            results = []
            output += f" results_error={e}"
        unresolved = proc.returncode != 0 or "UNKNOWN" in output or "unresolved" in output.lower() or not results
        if not unresolved:
            for result_row in results:
                own = result_row.get("own_canonical_position") or {}
                probe = {
                    "pred_id": result_row.get("pred_id", pred),
                    "delta_ms": result_row.get("lead_ms"),
                    "send_wallclock_utc": result_row.get("send_wallclock_utc"),
                    "tx_hash": result_row.get("tx_hash"),
                    "landed_block": result_row.get("block_number", own.get("block_number")),
                    "landed_ts": result_row.get("landed_ts"),
                    "tx_index": own.get("transaction_index"),
                    "rpc_ack_ms": result_row.get("rpc_ack_ms"),
                    "gas_usd": result_row.get("settled_spend_usd", result_row.get("spend_usd")),
                }
                if result_row.get("sample_quality") == "UNKNOWN" or probe["tx_hash"] is None:
                    unresolved = True
                    break
                landed = f"{probe['landed_block']}/{probe['tx_index']}"
                notify(cfg, f"[DONE] timed-run {run_id} pred={pred} lead={probe['delta_ms']} landed={landed}", probe)
        result = "UNKNOWN/unresolved" if unresolved else "settled results recorded"
        state["plans"][pred]["result"] = result
        state["plans"][pred]["runner_exit"] = proc.returncode
        atomic_json(Path(cfg["state_file"]), state)
        if unresolved:
            notify(cfg, f"[BLOCKED] timed-run {run_id} pred={pred} {result}")
        if unresolved:
            stop(cfg, state, "UNKNOWN/unresolved runner outcome")
            return False
        return True
    except subprocess.TimeoutExpired:
        state["plans"][pred]["result"] = "UNKNOWN timeout"
        atomic_json(Path(cfg["state_file"]), state)
        stop(cfg, state, "runner outer timeout; nonce/outcome unknown")
        return False


def process(cfg: dict, state: dict, now: float | None = None) -> None:
    source = Path(cfg["source_schedule"])
    mirror = Path(cfg["official_mirror"])
    try:
        if cfg.get("external_mirror"):
            if source != mirror or not source.exists():
                raise RuntimeError("external mirror path mismatch or missing")
            ident = file_identity(source)
            prior = state.get("mirror_identity")
            if prior and (ident["dev"], ident["ino"]) != (prior["dev"], prior["ino"]):
                raise RuntimeError("official mirror inode changed")
            if ident["size"] < int(state.get("read_offset", 0)):
                raise RuntimeError("official mirror truncated")
            prefix = cfg.get("mirror_prefix", "")
            if prefix and not str(source).startswith(prefix):
                raise RuntimeError("official mirror path prefix mismatch")
            state["mirror_identity"] = {"dev": ident["dev"], "ino": ident["ino"]}
            state["mirror_lag_bytes"] = 0
        else:
            mirror_append(source, mirror, state, cfg)
        rows, new_offset = read_complete_rows(mirror, int(state.get("read_offset", 0)))
    except Exception as e:
        stop(cfg, state, f"schedule/mirror validation failed: {type(e).__name__}: {e}")
        return
    state["read_offset"] = new_offset
    state.setdefault("pending", {})
    for row in rows:
        pred = str(row.get("pred_id", ""))
        if pred and not pred.startswith("dryrun-") and not state["plans"].get(pred, {}).get("closed"):
            state["pending"][pred] = row
    if not cfg.get("external_mirror"):
        state["mirror_lag_bytes"] = max(0, source.stat().st_size - int(state["cursor"]))
    atomic_json(Path(cfg["state_file"]), state)
    now = time.time() if now is None else now
    for pred, row in list(state["pending"].items()):
        if state["plans"].get(str(pred), {}).get("closed"):
            state["pending"].pop(pred, None)
            continue
        ok, reason = eligible(row, now)
        if not ok:
            if reason == ">25min":
                continue
            # CANCELLED, invalid, and too-late rows are closed idempotently.
            state["plans"][str(pred)] = {"closed": True, "result": "SKIPPED " + reason}
            state["pending"].pop(pred, None)
            atomic_json(Path(cfg["state_file"]), state)
            if reason != "CANCELLED":
                notify(cfg, f"[DONE] timed-run pred={pred} SKIPPED {reason}")
            continue
        with Path(cfg["runner_lock"]).open("a+") as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            if Path(cfg["probe_stop_stat"]).exists():
                stop(cfg, state, "PROBE_STOP exists before runner lock dispatch")
                return
            state["pending"].pop(str(pred), None)
            if not run_one(cfg, row, state, lock):
                return


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--config", required=True)
    p.add_argument("--once", action="store_true")
    p.add_argument("--round-deadline-epoch", type=float)
    args = p.parse_args()
    cfg = json.loads(Path(args.config).read_text())
    if args.round_deadline_epoch is not None:
        cfg["deadline_epoch"] = min(float(cfg["deadline_epoch"]), args.round_deadline_epoch)
    if cfg.get("feed_frozen") is not True or not isinstance(cfg.get("root_live_activation"), bool):
        print("configuration must keep feed frozen and declare root activation explicitly", file=sys.stderr)
        return 2
    if Path(cfg["common_journal"]).resolve() == Path(cfg["budget_ledger"]).resolve():
        print("common journal must remain separate from carry-in budget ledger", file=sys.stderr)
        return 2
    state_path = Path(cfg["state_file"])
    guard = Path(cfg["guard_lock"])
    guard.parent.mkdir(parents=True, exist_ok=True)
    with guard.open("a+") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("watcher already active", file=sys.stderr)
            return 4
        pid_file = Path(cfg["pid_file"])
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(str(os.getpid()) + "\n")
        state = load_state(state_path)
        state.pop("round_exit", None)
        atomic_json(state_path, state)
        if "activation_started_at" not in state:
            state["activation_started_at"] = time.time()
            atomic_json(state_path, state)
        deadline = (float(cfg["deadline_epoch"]) if args.round_deadline_epoch is not None else
                    min(float(cfg["deadline_epoch"]), float(state["activation_started_at"]) +
                        min(2700, int(cfg.get("max_runtime_seconds", 2700)))))
        while time.time() < deadline:
            state = load_state(state_path)
            if state.get("stopped"):
                return 3
            process(cfg, state)
            if args.once or load_state(state_path).get("stopped"):
                return 0 if not load_state(state_path).get("stopped") else 3
            time.sleep(max(1, min(10, int(cfg.get("poll_seconds", 2)), int(deadline-time.time()))))
        state = load_state(state_path)
        state["round_exit"] = {"kind": "NORMAL_DEADLINE", "at": iso_now()}
        atomic_json(state_path, state)
        notify(cfg, "[DONE] watcher normal deadline reached")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
