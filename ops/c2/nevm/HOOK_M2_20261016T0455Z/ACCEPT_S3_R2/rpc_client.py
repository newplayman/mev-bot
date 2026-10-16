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

# Fixed absolute deadline for this round: 2026-10-16 10:55:06Z
DEADLINE_TS = 1792148106

class FatalRPC(RuntimeError):
    pass

class SafeRPCClient:
    def __init__(self, outdir, min_interval=1.05, deadline_ts=DEADLINE_TS):
        self.outdir = outdir
        self.min_interval = min_interval
        self.deadline_ts = deadline_ts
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
        self.last_health = 0.0
        try:
            with open(self.health_state_path) as f:
                self.health_state = json.load(f)
        except Exception:
            self.health_state = initial_state()
            
        self._current_health_raws = []
        if not self.health_state.get("last_group_monotonic"):
            self.check_health(force=True)

    def _next_seq(self):
        fcntl.flock(self.seq_lock, fcntl.LOCK_EX)
        try:
            try:
                with open(self.counter_path) as f:
                    n = int(f.read().strip())
            except Exception:
                n = 0
            while True:
                n += 1
                p = os.path.join(self.resp_dir, f"{n:06d}.json")
                if not os.path.exists(p):
                    break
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
        now_ts = time.time()
        if now_ts >= self.deadline_ts:
            raise FatalRPC("absolute deadline reached")
        if os.path.exists("/data/census_work/P4_WINDOW"):
            raise FatalRPC("P4_WINDOW present; all RPC halted")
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
            "seq": seq, "req_id": req_id, "method": method, "params": params, "utc": utc_str,
            "req_sha256": req_sha256, "status": "PENDING", "is_health": is_health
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
        except urllib.error.HTTPError as e:
            try:
                raw_bytes = e.read()
            except Exception:
                raw_bytes = b""
            http_err = f"HTTPError {e.code} {e.reason}"
        except Exception as e:
            http_err = repr(e)
            
        if http_err:
            err_rec = {
                "seq": seq, "req_id": req_id, "method": method, "utc": utc_str,
                "req_sha256": req_sha256, "status": "ERROR", "http_err": http_err, "is_health": is_health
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
                "resp_file": rel_path, "status": "ERROR", "json_err": str(e), "is_health": is_health
            }
            self._append_log(err_rec)
            raise FatalRPC(f"Invalid JSON for seq={seq} {method}: {e}")
            
        comp_rec = {
            "seq": seq, "req_id": req_id, "method": method, "utc": utc_str,
            "req_sha256": req_sha256, "resp_sha256": resp_sha256,
            "resp_file": rel_path, "status": "COMPLETED", "is_health": is_health
        }
        self._append_log(comp_rec)
        
        if is_health:
            self._current_health_raws.append(resp_sha256)
            
        return seq, req_sha256, resp_sha256, rel_path, parsed

    def _deadline_stop(self):
        self.health_state.update({
            "status": TERMINATED,
            "reason": "absolute_deadline",
            "state_since_monotonic": time.monotonic(),
            "state_since_utc": datetime.now(timezone.utc).isoformat()
        })
        self._persist_health()
        raise FatalRPC("absolute deadline reached; health gate terminated")

    def _unknown_health(self, reason):
        now_mono = time.monotonic()
        now_utc = datetime.now(timezone.utc).isoformat()
        now_epoch = time.time()
        self.health_state, event = transition(
            self.health_state, "UNKNOWN", now_mono, now_utc, now_epoch, self.deadline_ts,
            reason=str(reason), raw_sha256=list(self._current_health_raws)
        )
        self._record_health_event(event)
        raise FatalRPC(f"unknown health / fatal condition; fail-closed: {reason}")

    def _health_group(self):
        self._current_health_raws = []
        seq_sync, _, _, _, sync_resp = self._raw_rpc("eth_syncing", [], is_health=True)
        seq_chain, _, _, _, chain_resp = self._raw_rpc("eth_chainId", [], is_health=True)
        seq_head, _, _, _, head_resp = self._raw_rpc("eth_blockNumber", [], is_health=True)
        seq_latest, _, _, _, latest_resp = self._raw_rpc("eth_getBlockByNumber", ["latest", False], is_health=True)
        
        replies = (("eth_syncing", seq_sync, sync_resp),
                   ("eth_chainId", seq_chain, chain_resp),
                   ("eth_blockNumber", seq_head, head_resp),
                   ("eth_getBlockByNumber", seq_latest, latest_resp))
                   
        for m, s, reply in replies:
            if not isinstance(reply, dict) or "error" in reply or "result" not in reply:
                raise ValueError(f"unknown health JSON-RPC shape method={m} seq={s}")
                
        # 1. Syncing check
        sv = sync_resp.get("result")
        if sv is False:
            syncing_bad = False
        elif sv is True or isinstance(sv, dict):
            syncing_bad = True
        else:
            raise ValueError(f"unknown eth_syncing result type={type(sv).__name__}")
            
        # 2. Chain ID check: MUST be 4663, mismatch is FATAL (not BAD)
        try:
            cid = int(chain_resp["result"], 16)
        except Exception:
            raise ValueError("unknown chainId result")
        if cid != 4663:
            raise FatalRPC(f"health chain mismatch: chainId={cid} expected=4663 seq={seq_chain}")
            
        # 3. Head block number
        try:
            head_num = int(head_resp["result"], 16)
        except Exception:
            raise ValueError("unknown eth_blockNumber result")
            
        # 4. Latest execution header age
        b = latest_resp.get("result")
        if not isinstance(b, dict) or "timestamp" not in b or "number" not in b:
            raise ValueError("unknown latest execution header")
        try:
            latest_num = int(b["number"], 16)
            timestamp = int(b["timestamp"], 16)
        except Exception:
            raise ValueError("malformed latest execution header")
            
        age = time.time() - timestamp
        if age < -5.0:
            raise ValueError(f"execution latest timestamp is unexpectedly in the future: {age:.3f}s")
        stale = (age > 30.0)
        
        reasons = []
        if syncing_bad:
            reasons.append("eth_syncing_not_false")
        if stale:
            reasons.append(f"execution_latest_age_over_30s ({age:.1f}s)")
            
        now_mono = time.monotonic()
        now_epoch = time.time()
        now_utc = datetime.now(timezone.utc).isoformat()
        
        outcome = "BAD" if reasons else "GOOD"
        reason = ",".join(reasons) if reasons else None
        
        self.health_state, event = transition(
            self.health_state, outcome, now_mono, now_utc, now_epoch, self.deadline_ts,
            reason=reason, raw_sha256=list(self._current_health_raws)
        )
        event.update({
            "chain_id": cid, "syncing_result": sv, "eth_block_number": head_num,
            "latest_block_number": latest_num, "latest_timestamp": timestamp,
            "latest_age_seconds": age, "group_methods": [x[0] for x in replies],
            "header": b
        })
        self._record_health_event(event)
        if self.health_state.get("status") == RUNNING and outcome == "GOOD":
            self.last_health = now_mono
        return outcome, reason, b

    def check_health(self, force=False):
        while True:
            if time.time() >= self.deadline_ts:
                self._deadline_stop()
            status = self.health_state.get("status", RUNNING)
            if status == TERMINATED:
                raise FatalRPC(f"health gate terminated: {self.health_state.get('reason')}")
                
            now_mono = time.monotonic()
            # Cache health for <= 10.0 seconds
            if status == RUNNING and not force and self.last_health and (now_mono - self.last_health <= 10.0):
                return None
                
            if status == PAUSED:
                delay = next_recheck_delay(self.health_state, time.monotonic())
                while delay > 0:
                    if time.time() >= self.deadline_ts:
                        self._deadline_stop()
                    time.sleep(min(delay, 1.0))
                    delay = next_recheck_delay(self.health_state, time.monotonic())
                    
            try:
                outcome, reason, header = self._health_group()
            except FatalRPC as e:
                self._unknown_health(e)
            except Exception as e:
                self._unknown_health(e)
                
            force = False
            status = self.health_state.get("status")
            if status == TERMINATED:
                raise FatalRPC(f"health gate terminated: {self.health_state.get('reason')}")
            if status == RUNNING and outcome == "GOOD":
                return header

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
