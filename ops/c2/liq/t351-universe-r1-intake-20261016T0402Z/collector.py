#!/usr/bin/env python3
"""
T349 K1 Pool Universe: RPC Collector
Safely queries 127.0.0.1:8547 with strict rate pacing, socket restriction, health checks,
batching <= 16, append-only raw request/response logging, and strict checkpoint continuity.
No delete operations. No file replacement/overwrite. Pure append-only.
"""
import sys, os, json, time, hashlib, socket, urllib.request, urllib.parse
from datetime import datetime, timezone
from eth_utils import to_checksum_address

# Pacer import
sys.path.insert(0, '/data2/liq-m3-four-gates-20261016T003232Z')
try:
    import rpc_pacer
except ImportError:
    # Local fallback for dry-run
    class MockPacer:
        @staticmethod
        def claim(task):
            time.sleep(0.205)
    rpc_pacer = MockPacer()

ALLOWED_HOST = "127.0.0.1"
ALLOWED_PORT = 8547
ENDPOINT = f"http://{ALLOWED_HOST}:{ALLOWED_PORT}"
MAX_BATCH_SIZE = 16
MAX_SINGLE_RESP_BYTES = 16 * 1024 * 1024
MAX_TOTAL_RESP_BYTES = 1024 * 1024 * 1024

class RestrictedHTTPConnection:
    """Ensures socket connections ONLY go to 127.0.0.1:8547"""
    @staticmethod
    def validate_target(url):
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname
        port = parsed.port or (80 if parsed.scheme == 'http' else 443)
        if host != ALLOWED_HOST or port != ALLOWED_PORT:
            raise PermissionError(f"Network call blocked: {host}:{port} is not allowed")

def safe_rpc_request(payload_bytes, task_name="T349_k1_universe"):
    RestrictedHTTPConnection.validate_target(ENDPOINT)
    rpc_pacer.claim(task_name)
    req = urllib.request.Request(
        ENDPOINT,
        data=payload_bytes,
        headers={"Content-Type": "application/json"}
    )
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = resp.read()
    elapsed = time.monotonic() - t0
    return body, elapsed

def check_health():
    """Checks eth_syncing == false and block age <= 30s. Pauses if unhealthy."""
    healthy_consecutive = 0
    start_unhealthy = None
    
    while True:
        try:
            # 1. eth_syncing
            p1 = json.dumps({"jsonrpc": "2.0", "method": "eth_syncing", "params": [], "id": 1}).encode()
            r1_body, _ = safe_rpc_request(p1, "health_check")
            r1 = json.loads(r1_body.decode())
            is_syncing = (r1.get("result") is not False)

            # 2. eth_getBlockByNumber latest
            p2 = json.dumps({"jsonrpc": "2.0", "method": "eth_getBlockByNumber", "params": ["latest", False], "id": 2}).encode()
            r2_body, _ = safe_rpc_request(p2, "health_check")
            r2 = json.loads(r2_body.decode())
            block_data = r2.get("result") or {}
            block_ts = int(block_data.get("timestamp", "0x0"), 16)
            block_num = int(block_data.get("number", "0x0"), 16)
            now = time.time()
            age = now - block_ts

            if not is_syncing and age <= 30.0:
                healthy_consecutive += 1
                if healthy_consecutive >= 2 or start_unhealthy is None:
                    return block_num, age
            else:
                healthy_consecutive = 0
                if start_unhealthy is None:
                    start_unhealthy = time.time()
                elif time.time() - start_unhealthy > 900: # 15 minutes
                    raise TimeoutError(f"Node unhealthy for >15 minutes: syncing={is_syncing}, age={age:.1f}s")
                print(f"[HEALTH PAUSE] Node syncing={is_syncing}, block_age={age:.1f}s. Waiting 60s...")
                time.sleep(60)
        except Exception as e:
            healthy_consecutive = 0
            if start_unhealthy is None:
                start_unhealthy = time.time()
            elif time.time() - start_unhealthy > 900:
                raise TimeoutError(f"Node unhealthy / RPC failure for >15 minutes: {e}")
            print(f"[HEALTH PAUSE] Exception: {e}. Waiting 60s...")
            time.sleep(60)

class Collector:
    def __init__(self, out_dir):
        self.out_dir = out_dir
        self.resp_dir = os.path.join(out_dir, "resp")
        os.makedirs(self.resp_dir, exist_ok=True)
        self.req_path = os.path.join(out_dir, "requests.jsonl")
        self.ckpt_path = os.path.join(out_dir, "checkpoints.jsonl")
        self.total_bytes = 0
        self.seq = 0
        self.prev_sha = "0" * 64
        self.load_checkpoint()

    def load_checkpoint(self):
        if os.path.exists(self.ckpt_path):
            with open(self.ckpt_path, "r", encoding="utf-8") as f:
                last_line = None
                for line in f:
                    if line.strip():
                        last_line = line
                if last_line:
                    ckpt = json.loads(last_line)
                    self.seq = ckpt.get("seq", 0)
                    self.prev_sha = ckpt.get("last_resp_sha", "0" * 64)
                    self.total_bytes = ckpt.get("total_bytes", 0)
                    print(f"Loaded checkpoint at seq={self.seq}, total_bytes={self.total_bytes}")
        else:
            print("No checkpoint found; starting fresh at seq=0")

    def execute_batch(self, batch_calls):
        """
        batch_calls: list of {"id": int, "method": str, "params": list, "meta": dict}
        len(batch_calls) <= MAX_BATCH_SIZE
        """
        assert len(batch_calls) <= MAX_BATCH_SIZE
        self.seq += 1
        seq = self.seq
        utc_now = datetime.now(timezone.utc).isoformat()

        req_payload = [
            {"jsonrpc": "2.0", "method": c["method"], "params": c["params"], "id": c["id"]}
            for c in batch_calls
        ]
        req_bytes = json.dumps(req_payload).encode()
        req_sha = hashlib.sha256(req_bytes).hexdigest()

        # Send request
        resp_bytes, elapsed = safe_rpc_request(req_bytes)
        resp_len = len(resp_bytes)
        if resp_len > MAX_SINGLE_RESP_BYTES:
            raise ValueError(f"Single response size {resp_len} exceeds limit {MAX_SINGLE_RESP_BYTES}")
        self.total_bytes += resp_len
        if self.total_bytes > MAX_TOTAL_RESP_BYTES:
            raise ValueError(f"Total response bytes {self.total_bytes} exceeds cap {MAX_TOTAL_RESP_BYTES}")

        resp_sha = hashlib.sha256(resp_bytes).hexdigest()

        # Save response raw
        resp_file = os.path.join(self.resp_dir, f"{seq:06d}.json")
        with open(resp_file, "wb") as f:
            f.write(resp_bytes)

        # Append to requests.jsonl
        req_entry = {
            "seq": seq,
            "prev_sha": self.prev_sha,
            "req_sha256": req_sha,
            "resp_sha256": resp_sha,
            "resp_bytes": resp_len,
            "elapsed_s": round(elapsed, 4),
            "utc": utc_now,
            "call_count": len(batch_calls),
            "calls": [
                {"id": c["id"], "method": c["method"], "params": c["params"], "meta": c.get("meta", {})}
                for c in batch_calls
            ]
        }
        with open(self.req_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(req_entry) + "\n")

        # Append to checkpoints.jsonl (Strictly append-only)
        ckpt_entry = {
            "seq": seq,
            "prev_sha": self.prev_sha,
            "last_req_sha": req_sha,
            "last_resp_sha": resp_sha,
            "total_bytes": self.total_bytes,
            "utc": utc_now
        }
        with open(self.ckpt_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(ckpt_entry) + "\n")

        self.prev_sha = resp_sha
        return json.loads(resp_bytes.decode()), req_entry

def build_collector_queries(candidates, anchor_block):
    """
    Builds queries for each candidate pool:
    - eth_getCode
    - token0()
    - token1()
    - factory()
    - fee()
    - tickSpacing()
    """
    tag = hex(anchor_block)
    queries = []
    call_id = 1

    # Pool Manager code query
    pm_addr = "0x8366a39CC670B4001A1121B8F6A443A643e40951"
    queries.append({
        "id": call_id,
        "method": "eth_getCode",
        "params": [pm_addr, tag],
        "meta": {"target": pm_addr, "field": "code", "kind": "V4_PM"}
    })
    call_id += 1

    # Pools
    all_addrs = set()
    for addr in candidates.get("v3_pools", {}):
        all_addrs.add(addr)
    for addr in candidates.get("v2_pools", {}):
        all_addrs.add(addr)

    for addr in sorted(all_addrs):
        addr_chk = to_checksum_address(addr)
        
        # 1. code
        queries.append({
            "id": call_id,
            "method": "eth_getCode",
            "params": [addr_chk, tag],
            "meta": {"target": addr_chk, "field": "code"}
        })
        call_id += 1

        # 2. token0()
        queries.append({
            "id": call_id,
            "method": "eth_call",
            "params": [{"to": addr_chk, "data": "0x0dfe1681"}, tag],
            "meta": {"target": addr_chk, "field": "token0"}
        })
        call_id += 1

        # 3. token1()
        queries.append({
            "id": call_id,
            "method": "eth_call",
            "params": [{"to": addr_chk, "data": "0xd21220a7"}, tag],
            "meta": {"target": addr_chk, "field": "token1"}
        })
        call_id += 1

        # 4. factory()
        queries.append({
            "id": call_id,
            "method": "eth_call",
            "params": [{"to": addr_chk, "data": "0xc45a0155"}, tag],
            "meta": {"target": addr_chk, "field": "factory"}
        })
        call_id += 1

        # 5. fee()
        queries.append({
            "id": call_id,
            "method": "eth_call",
            "params": [{"to": addr_chk, "data": "0xddca3f43"}, tag],
            "meta": {"target": addr_chk, "field": "fee"}
        })
        call_id += 1

        # 6. tickSpacing()
        queries.append({
            "id": call_id,
            "method": "eth_call",
            "params": [{"to": addr_chk, "data": "0xd0c93a7c"}, tag],
            "meta": {"target": addr_chk, "field": "tickSpacing"}
        })
        call_id += 1

    return queries

if __name__ == '__main__':
    out_dir = "/data2/liq-k1-pool-universe-20261016T032725Z"
    os.makedirs(out_dir, exist_ok=True)
    
    print("[1] Checking node health...")
    anchor_block, age = check_health()
    print(f"Node healthy at anchor_block={anchor_block}, age={age:.2f}s")
    
    import pool_extractor
    print("[2] Extracting candidate pools...")
    k1 = '/data2/c2-nevm-k1-7d-sonnet-20261015T2255Z'
    fastline = '/data2/t1-fastline-capacity-20261015T100509Z'
    cands = pool_extractor.extract_all(k1, fastline)
    
    print(f"[3] Building query list for {len(cands['v3_pools'])} V3 candidates and {len(cands['v2_pools'])} V2 candidates...")
    queries = build_collector_queries(cands, anchor_block)
    print(f"Total logical queries: {len(queries)}")
    
    collector = Collector(out_dir)
    print(f"[4] Executing queries in batches of {MAX_BATCH_SIZE}...")
    
    # Slice queries into batches of MAX_BATCH_SIZE
    n_batches = (len(queries) + MAX_BATCH_SIZE - 1) // MAX_BATCH_SIZE
    for b_idx in range(n_batches):
        batch = queries[b_idx * MAX_BATCH_SIZE : (b_idx + 1) * MAX_BATCH_SIZE]
        if (b_idx + 1) % 10 == 0 or b_idx == n_batches - 1:
            print(f"Progress: batch {b_idx + 1}/{n_batches} (seq {collector.seq + 1})...")
            # Periodically verify health
            check_health()
        collector.execute_batch(batch)
        
    print(f"[5] All queries completed. Final seq={collector.seq}, total_bytes={collector.total_bytes}")
