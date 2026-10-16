import os
import sys
import time
import json
import fcntl
import hashlib
import urllib.request
import urllib.error
from datetime import datetime, timezone
from health_gate import PAUSED, RUNNING, TERMINATED, initial_state, transition, next_recheck_delay

URL = "http://127.0.0.1:8547"
ALLOWED = {
    "eth_syncing", "eth_chainId", "eth_blockNumber", "eth_getBlockByNumber",
    "eth_getCode", "eth_getStorageAt", "eth_call", "eth_getLogs"
}

class FatalRPC(RuntimeError):
    pass

class SafeRPCClient:
    def __init__(self, outdir, min_interval=1.05, max_bad_seconds=900.0):
        self.outdir = outdir
        self.min_interval = min_interval
        self.max_bad_seconds = max_bad_seconds
        self.resp_dir = os.path.join(outdir, "resp")
        os.makedirs(self.resp_dir, exist_ok=True)
        
        self.counter_path = os.path.join(outdir, "seq.counter")
        if not os.path.exists(self.counter_path):
            with open(self.counter_path, "x") as f:
                f.write("0\n")
                f.flush()
                os.fsync(f.fileno())
                
        self.seq_lock = open(os.path.join(outdir, "seq.lock"), "a+")
        self.rate_lock = open(os.path.join(outdir, "rate.lock"), "a+")
        self.requests_log = open(os.path.join(outdir, "requests.jsonl"), "a", buffering=1)
        
        self.health_state_path = os.path.join(outdir, "health_state.json")
        self.health_events_path = os.path.join(outdir, "health_groups.jsonl")
        try:
            with open(self.health_state_path) as f:
                self.health_state = json.load(f)
        except Exception:
            self.health_state = initial_state()
            
        self._current_health_raws = []
        self.check_health(force=True)

    def _next_seq(self):
        fcntl.flock(self.seq_lock, fcntl.LOCK_EX)
        try:
            try:
                with open(self.counter_path) as f:
                    n = int(f.read().strip())
            except Exception:
                n = 0
            n += 1
            with open(self.counter_path, "w") as f:
                f.write(str(n) + "\n")
                f.flush()
                os.fsync(f.fileno())
            return n
        finally:
            fcntl.flock(self.seq_lock, fcntl.LOCK_UN)

    def _pace(self):
        fcntl.flock(self.rate_lock, fcntl.LOCK_EX)
        try:
            self.rate_lock.seek(0)
            s = self.rate_lock.read().strip()
            prev = float(s) if s else 0.0
            now = time.time()
            slot = max(now, prev + self.min_interval)
            self.rate_lock.seek(0)
            self.rate_lock.truncate()
            self.rate_lock.write(repr(slot))
            self.rate_lock.flush()
            os.fsync(self.rate_lock.fileno())
        finally:
            fcntl.flock(self.rate_lock, fcntl.LOCK_UN)
        sleep_dur = slot - now
        if sleep_dur > 0:
            time.sleep(sleep_dur)

    def _save_raw(self, seq, raw_bytes):
        filename = f"{seq:06d}.json"
        path = os.path.join(self.resp_dir, filename)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "wb") as f:
            f.write(raw_bytes)
            f.flush()
            os.fsync(f.fileno())
        return f"resp/{filename}"

    def _append_log(self, record):
        self.requests_log.write(json.dumps(record, separators=(",", ":")) + "\n")
        self.requests_log.flush()
        os.fsync(self.requests_log.fileno())

    def _persist_health(self):
        with open(self.health_state_path, "w") as f:
            json.dump(self.health_state, f, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())

    def _record_health_event(self, event):
        self.health_state["last_health_group"] = event
        with open(self.health_events_path, "a", buffering=1) as f:
            f.write(json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n")
            f.flush()
            os.fsync(f.fileno())
        self._persist_health()

    def _raw_rpc(self, method, params, is_health=False):
        if method not in ALLOWED:
            raise FatalRPC(f"Method {method} not in read whitelist")
        
        self._pace()
        seq = self._next_seq()
        req_id = seq
        req_obj = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        req_bytes = json.dumps(req_obj, separators=(",", ":")).encode("utf-8")
        req_sha256 = hashlib.sha256(req_bytes).hexdigest()
        
        utc_str = datetime.now(timezone.utc).isoformat()
        
        # Log pending request with fsync before execution
        pend_rec = {
            "seq": seq, "req_id": req_id, "method": method, "utc": utc_str,
            "req_sha256": req_sha256, "status": "PENDING"
        }
        self._append_log(pend_rec)
        
        # Execute HTTP POST
        req = urllib.request.Request(
            URL, data=req_bytes,
            headers={"Content-Type": "application/json"}
        )
        http_err = None
        raw_bytes = None
        try:
            with urllib.request.urlopen(req, timeout=15.0) as resp:
                raw_bytes = resp.read()
                http_code = resp.status
        except Exception as e:
            http_err = str(e)
            
        if http_err:
            err_rec = {
                "seq": seq, "req_id": req_id, "method": method, "utc": utc_str,
                "req_sha256": req_sha256, "status": "ERROR", "http_err": http_err
            }
            self._append_log(err_rec)
            raise FatalRPC(f"HTTP/Transport failure for seq={seq} {method}: {http_err}")
            
        resp_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        rel_path = self._save_raw(seq, raw_bytes)
        
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except Exception as e:
            err_rec = {
                "seq": seq, "req_id": req_id, "method": method, "utc": utc_str,
                "req_sha256": req_sha256, "resp_sha256": resp_sha256,
                "resp_file": rel_path, "status": "ERROR", "json_err": str(e)
            }
            self._append_log(err_rec)
            raise FatalRPC(f"Invalid JSON for seq={seq} {method}: {e}")
            
        comp_rec = {
            "seq": seq, "req_id": req_id, "method": method, "utc": utc_str,
            "req_sha256": req_sha256, "resp_sha256": resp_sha256,
            "resp_file": rel_path, "status": "COMPLETED"
        }
        self._append_log(comp_rec)
        
        if is_health:
            self._current_health_raws.append(resp_sha256)
            
        return seq, req_sha256, resp_sha256, rel_path, parsed

    def check_health(self, force=False):
        now_mono = time.monotonic()
        last_mono = self.health_state.get("last_group_monotonic")
        if not force and last_mono is not None and (now_mono - last_mono) < 30.0 and self.health_state.get("status") == RUNNING:
            return
            
        self._current_health_raws = []
        try:
            seq_sync, _, _, _, sync_resp = self._raw_rpc("eth_syncing", [], is_health=True)
            seq_chain, _, _, _, chain_resp = self._raw_rpc("eth_chainId", [], is_health=True)
            seq_head, _, _, _, head_resp = self._raw_rpc("eth_blockNumber", [], is_health=True)
            seq_latest, _, _, _, latest_resp = self._raw_rpc("eth_getBlockByNumber", ["latest", False], is_health=True)
            
            # Check syncing
            sv = sync_resp.get("result")
            if sv is not False:
                raise ValueError(f"eth_syncing is not False: {sv}")
                
            # Check chainId
            cid = int(chain_resp.get("result", "0x0"), 16)
            if cid != 4663:
                raise FatalRPC(f"Chain mismatch: expected 4663, got {cid}")
                
            # Check latest age
            latest_blk = latest_resp.get("result", {})
            ts_hex = latest_blk.get("timestamp", "0x0")
            blk_ts = int(ts_hex, 16)
            age = time.time() - blk_ts
            if age > 30.0:
                outcome = "BAD"
                reason = f"latest block age {age:.1f}s > 30s"
            else:
                outcome = "GOOD"
                reason = None
        except Exception as e:
            outcome = "BAD"
            reason = str(e)
            
        now_utc = datetime.now(timezone.utc).isoformat()
        now_epoch = time.time()
        deadline_epoch = now_epoch + 86400 # far future for this check
        
        self.health_state, event = transition(
            self.health_state, outcome, now_mono, now_utc, now_epoch, deadline_epoch,
            reason=reason, raw_sha256=list(self._current_health_raws)
        )
        self._record_health_event(event)
        
        if self.health_state["status"] == PAUSED:
            # Loop with pause until 2 normal streaks or >900s
            while self.health_state["status"] == PAUSED:
                delay = next_recheck_delay(self.health_state, time.monotonic())
                if delay > 0:
                    time.sleep(delay)
                self.check_health(force=True)
                
        if self.health_state["status"] == TERMINATED:
            raise FatalRPC(f"Health gate TERMINATED: {self.health_state.get('reason')}")

    def call(self, method, params):
        self.check_health(force=False)
        seq, req_sha, resp_sha, rel_path, resp = self._raw_rpc(method, params, is_health=False)
        if "error" in resp:
            raise FatalRPC(f"RPC returned error: {resp['error']}")
        return {
            "seq": seq,
            "req_sha256": req_sha,
            "resp_sha256": resp_sha,
            "resp_file": rel_path,
            "result": resp.get("result")
        }
