#!/usr/bin/env python3
"""
R14-BSCMETA2: BSC Pool Metadata Completion via Alchemy BSC (Multicall3).

Scans sealed BSC forward-capture segments (read-only) for every V2/V3 pool
address and every PancakeV4 / PancakeInfinity-CL poolId (topics[1]) that
appears in a Swap log, then:

  1. Batch-fetches token0()/token1()/factory()/fee() for newly-seen V2/V3 pool
     addresses via Multicall3.aggregate3(allowFailure=true), and
     decimals()/symbol() for newly-seen token addresses, writing a merged
     superset of the existing data/bsc_pool_meta.json to
     data/bsc_pool_meta_v2.json (adds "source":"alchemy_multicall" and
     "resolved_at_block" on every newly-added entry; pre-existing entries are
     copied through unchanged).

  2. Attempts to resolve PancakeV4 / PancakeInfinity-CL poolId -> PoolKey by
     empirically probing a small set of candidate view-function ABIs (whose
     selectors are computed dynamically via keccak256, never hardcoded) on
     both the PoolManager singleton and "transaction entry-point" candidate
     addresses discovered from real eth_getTransactionByHash lookups of
     observed swap tx hashes (NOT from memory / NOT hardcoded). Every
     candidate PoolKey is only accepted if recomputing the protocol's poolId
     hash formula over its decoded fields reproduces the original poolId
     exactly; a mismatch is counted as KEY_MISMATCH and discarded, never
     silently kept. Accepted V4/Infinity pool keys are written into the same
     merged JSON, keyed by the full 32-byte poolId hex string (this is how
     tools/bsc_realized_arb.py's build_leg() looks up V4/Infinity legs).

All RPC access goes through tools.bsc_alchemy_client.BSCAlchemyClient (the one
audited BSC Alchemy client already reviewed and shipped in R14-BSCRADAR) --
this module does not define its own client. The two PoolManager singleton
addresses are read at runtime from config/bsc_http_whitelist.toml (which
already carries their on-chain eth_getCode verification provenance), never
hardcoded as string literals here.

All results are honest about failure: if a category resolves to zero, that is
reported as zero, not omitted or backfilled.
"""

import argparse
import collections
import json
import os
import sys
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

try:
    import tomllib
except ImportError:  # pragma: no cover
    import tomli as tomllib  # type: ignore

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tools.bsc_alchemy_client import (  # noqa: E402
    BSCAlchemyClient,
    MonthlyBudgetExceeded,
    RunBudgetExceeded,
)
from tools.bsc_event_topics import EVENT_BY_NAME  # noqa: E402
from tools.bsc_pool_meta_fetch import (  # noqa: E402
    MULTICALL3_ADDRESS,
    compute_selector,
    decode_address_result,
    decode_uint_result,
    decode_string_result,
    encode_aggregate3_calldata,
    decode_aggregate3_result,
)

try:
    from Crypto.Hash import keccak
except ImportError:  # pragma: no cover
    keccak = None

# R14-BSCMETA2: the sealed-segment corpus and the v1 pool-metadata file both
# live in OTHER worktrees (R14-BSCINT's capture data dir, R14-BSCFWD's data
# dir respectively), not this one. Per tools/check_no_synthetic.py's
# host-path-literal gate (and the underlying principle -- a worktree path is
# per-checkout, never a portable constant), these are required CLI arguments
# with no hardcoded default; ATS_BSC_SEGMENTS_DIR / ATS_BSC_POOL_META_V1_FILE
# env vars are accepted as a convenience fallback.
DEFAULT_SEGMENTS_DIR = os.environ.get("ATS_BSC_SEGMENTS_DIR")
DEFAULT_META_V1_FILE = os.environ.get("ATS_BSC_POOL_META_V1_FILE")
DEFAULT_OUTPUT_FILE = ROOT / "data" / "bsc_pool_meta_v2.json"
DEFAULT_PROBE_EVIDENCE_FILE = ROOT / "reports" / "audit8" / "BSC_V4_INFINITY_POOLKEY_PROBE.json"
DEFAULT_HTTP_WHITELIST_FILE = ROOT / "config" / "bsc_http_whitelist.toml"

V2_SWAP_T0 = EVENT_BY_NAME["PancakeV2_Swap"].topic0
V2_SYNC_T0 = EVENT_BY_NAME["PancakeV2_Sync"].topic0
V3U_SWAP_T0 = EVENT_BY_NAME["UniswapV3_Swap"].topic0
V3P_SWAP_T0 = EVENT_BY_NAME["PancakeV3_Swap"].topic0
V4_SWAP_T0 = EVENT_BY_NAME["PancakeV4_Swap"].topic0
INF_SWAP_T0 = EVENT_BY_NAME["PancakeInfinity_CL_Swap"].topic0
V2V3_TOPICS = {V2_SWAP_T0, V2_SYNC_T0, V3U_SWAP_T0, V3P_SWAP_T0}

SELECTOR_TOKEN0 = compute_selector("token0()")
SELECTOR_TOKEN1 = compute_selector("token1()")
SELECTOR_FACTORY = compute_selector("factory()")
SELECTOR_FEE = compute_selector("fee()")
SELECTOR_DECIMALS = compute_selector("decimals()")
SELECTOR_SYMBOL = compute_selector("symbol()")

DEFAULT_POOL_BATCH_SIZE = 150
DEFAULT_TOKEN_BATCH_SIZE = 300


def load_singleton_addresses(whitelist_path: Path) -> Tuple[str, str]:
    """Reads the PancakeInfinity-CL and PancakeV4 PoolManager singleton
    addresses from config/bsc_http_whitelist.toml's [singleton_addresses]
    table (already carries on-chain eth_getCode verification provenance in
    its comments) instead of hardcoding them as literals in this module.

    Returns (infinity_cl_pool_manager, pancake_v4_pool_manager), both
    lowercased. Raises ValueError if either entry is missing or empty."""
    with open(whitelist_path, "rb") as f:
        data = tomllib.load(f)
    singleton_addresses = data.get("singleton_addresses", {})
    infinity_list = singleton_addresses.get("PancakeInfinity_CL_Swap") or []
    v4_list = singleton_addresses.get("PancakeV4_Swap") or []
    if not infinity_list or not v4_list:
        raise ValueError(
            f"{whitelist_path}: [singleton_addresses] must have non-empty "
            "PancakeInfinity_CL_Swap and PancakeV4_Swap entries."
        )
    return infinity_list[0].lower(), v4_list[0].lower()


# ---------------------------------------------------------------------------
# Step 1: segment scanning (read-only, tolerant of truncated gzip)
# ---------------------------------------------------------------------------

def stream_jsonl_gz_tolerant(path: Path):
    """Yields decoded JSON objects from a possibly-truncated gzip file."""
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    buf = b""
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            try:
                out = d.decompress(chunk)
            except (zlib.error, OSError, EOFError):
                break
            if out:
                buf += out
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line.strip():
                        try:
                            yield json.loads(line)
                        except Exception:
                            pass


class SegmentScanResult:
    def __init__(self):
        self.v2v3_pool_addresses: Set[str] = set()
        # poolId (lowercase 0x+64hex) -> sample of up to SAMPLE_TX_PER_POOLID tx hashes
        self.v4_poolid_txs: Dict[str, List[str]] = collections.defaultdict(list)
        self.infinity_poolid_txs: Dict[str, List[str]] = collections.defaultdict(list)
        self.max_block_seen: int = 0
        self.total_log_records: int = 0
        self.segment_files_scanned: List[str] = []


SAMPLE_TX_PER_POOLID = 3


def scan_segments(
    segments_dir: Path,
    infinity_addr: str,
    v4_addr: str,
    segment_files: Optional[List[Path]] = None,
) -> SegmentScanResult:
    result = SegmentScanResult()
    files = segment_files if segment_files is not None else (
        sorted(segments_dir.glob("*.sealed")) + sorted(segments_dir.glob("*.jsonl.gz"))
    )
    for fp in files:
        result.segment_files_scanned.append(fp.name)
        for obj in stream_jsonl_gz_tolerant(fp):
            if not isinstance(obj, dict) or obj.get("record_type") != "log":
                continue
            topics = obj.get("topics") or []
            if not topics:
                continue
            t0 = topics[0].lower()
            addr = (obj.get("address") or "").lower()
            result.total_log_records += 1

            bn_raw = obj.get("blockNumber")
            try:
                bn = int(bn_raw, 16) if isinstance(bn_raw, str) else int(bn_raw or 0)
            except Exception:
                bn = 0
            if bn > result.max_block_seen:
                result.max_block_seen = bn

            if t0 in V2V3_TOPICS:
                result.v2v3_pool_addresses.add(addr)
            elif t0 == V4_SWAP_T0 and addr == v4_addr and len(topics) > 1:
                pid = topics[1].lower()
                tx = (obj.get("transactionHash") or "").lower()
                if tx and len(result.v4_poolid_txs[pid]) < SAMPLE_TX_PER_POOLID and tx not in result.v4_poolid_txs[pid]:
                    result.v4_poolid_txs[pid].append(tx)
                elif pid not in result.v4_poolid_txs:
                    result.v4_poolid_txs[pid] = []
            elif t0 == INF_SWAP_T0 and addr == infinity_addr and len(topics) > 1:
                pid = topics[1].lower()
                tx = (obj.get("transactionHash") or "").lower()
                if tx and len(result.infinity_poolid_txs[pid]) < SAMPLE_TX_PER_POOLID and tx not in result.infinity_poolid_txs[pid]:
                    result.infinity_poolid_txs[pid].append(tx)
                elif pid not in result.infinity_poolid_txs:
                    result.infinity_poolid_txs[pid] = []
    return result


# ---------------------------------------------------------------------------
# Client wrapper: per-method call/CU accounting for reporting only.
# tools.bsc_alchemy_client.BSCAlchemyClient itself only tracks a single
# cumulative run_cu_used counter; this thin proxy adds the per-method
# breakdown this task's report asks for, without modifying the shared client.
# ---------------------------------------------------------------------------

class MethodCountingClient:
    def __init__(self, client: BSCAlchemyClient):
        self._client = client
        self.calls_by_method: collections.Counter = collections.Counter()
        self.cu_by_method: collections.Counter = collections.Counter()

    def _track(self, method: str, res: Dict[str, Any]) -> Dict[str, Any]:
        self.calls_by_method[method] += 1
        self.cu_by_method[method] += res.get("cu_cost", 0)
        return res

    def eth_call(self, to_addr: str, data_hex: str, block_ref: Any = "latest") -> Dict[str, Any]:
        return self._track("eth_call", self._client.eth_call(to_addr, data_hex, block_ref))

    def eth_get_code(self, addr: str, block_ref: Any = "latest") -> Dict[str, Any]:
        return self._track("eth_getCode", self._client.eth_get_code(addr, block_ref))

    def eth_block_number(self) -> Dict[str, Any]:
        return self._track("eth_blockNumber", self._client.eth_block_number())

    def eth_get_transaction_by_hash(self, tx_hash: str) -> Dict[str, Any]:
        return self._track("eth_getTransactionByHash", self._client.eth_get_transaction_by_hash(tx_hash))

    @property
    def run_cu_used(self) -> int:
        return self._client.run_cu_used

    @property
    def run_cu_cap(self) -> int:
        return self._client.run_cu_cap

    def cu_report(self) -> Dict[str, Any]:
        return {
            "run_cu_cap": self.run_cu_cap,
            "run_cu_used": self.run_cu_used,
            "run_cu_remaining": self.run_cu_cap - self.run_cu_used,
            "calls_by_method": dict(self.calls_by_method),
            "cu_by_method": dict(self.cu_by_method),
        }


# ---------------------------------------------------------------------------
# Step 2: V2/V3 pool + token metadata via Multicall3
# ---------------------------------------------------------------------------

def load_pool_meta_v1(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return {k.lower(): v for k, v in data.items() if not k.startswith("_")}
    except Exception:
        pass
    return {}


def chunked(seq: List[Any], size: int) -> List[List[Any]]:
    return [seq[i : i + size] for i in range(0, len(seq), size)]


def multicall_aggregate3(
    client, calls: List[Tuple[str, bool, str]], block_ref: str = "latest"
) -> Optional[List[Tuple[bool, str]]]:
    """Executes one Multicall3.aggregate3 eth_call and decodes the result.
    Returns None if the call itself failed (not the same as individual
    sub-call failures, which are represented per-item as success=False)."""
    calldata = encode_aggregate3_calldata(calls)
    res = client.eth_call(MULTICALL3_ADDRESS, calldata, block_ref)
    if not res.get("ok") or not res.get("result"):
        return None
    return decode_aggregate3_result(res.get("result"))


def fetch_new_pool_metadata(
    client,
    new_pool_addrs: List[str],
    block_ref: str,
    batch_size: int = DEFAULT_POOL_BATCH_SIZE,
) -> Dict[str, Dict[str, Any]]:
    """Batch-fetches token0/token1/factory/fee for pool addresses not already
    in the v1 metadata file. Returns dict pool_addr -> partial metadata
    (version/token0/token1/factory/fee/pool_status), token decimals/symbol are
    filled in separately by fetch_new_token_metadata()."""
    out: Dict[str, Dict[str, Any]] = {}
    for batch in chunked(new_pool_addrs, batch_size):
        calls: List[Tuple[str, bool, str]] = []
        for addr in batch:
            calls.append((addr, True, SELECTOR_TOKEN0))
            calls.append((addr, True, SELECTOR_TOKEN1))
            calls.append((addr, True, SELECTOR_FACTORY))
            calls.append((addr, True, SELECTOR_FEE))
        decoded = multicall_aggregate3(client, calls, block_ref)
        if decoded is None:
            for addr in batch:
                out[addr] = {"address": addr, "pool_status": "MULTICALL_BATCH_FAILED"}
            continue
        for i, addr in enumerate(batch):
            base = i * 4
            ok_t0, r_t0 = decoded[base] if base < len(decoded) else (False, None)
            ok_t1, r_t1 = decoded[base + 1] if base + 1 < len(decoded) else (False, None)
            ok_f, r_f = decoded[base + 2] if base + 2 < len(decoded) else (False, None)
            ok_fee, r_fee = decoded[base + 3] if base + 3 < len(decoded) else (False, None)

            token0 = decode_address_result(r_t0) if ok_t0 else None
            token1 = decode_address_result(r_t1) if ok_t1 else None
            factory = decode_address_result(r_f) if ok_f else None
            fee = decode_uint_result(r_fee) if ok_fee else None

            if not token0 or not token1:
                out[addr] = {"address": addr, "pool_status": "NOT_A_PAIR"}
                continue

            # fee() success + a plausible uint24 fee tier value distinguishes V3
            # from V2 (which has no fee() selector at all and returns
            # allowFailure=false-equivalent empty/failed result here).
            version = "V3" if (ok_fee and fee is not None and fee <= 16_777_215) else "V2"
            out[addr] = {
                "address": addr,
                "version": version,
                "token0": token0,
                "token1": token1,
                "factory": factory,
                "fee": fee if version == "V3" else (fee if fee is not None else 2500),
                "pool_status": "OK",
            }
    return out


def fetch_new_token_metadata(
    client,
    new_token_addrs: List[str],
    block_ref: str,
    batch_size: int = DEFAULT_TOKEN_BATCH_SIZE,
) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for batch in chunked(new_token_addrs, batch_size):
        calls: List[Tuple[str, bool, str]] = []
        for addr in batch:
            calls.append((addr, True, SELECTOR_DECIMALS))
            calls.append((addr, True, SELECTOR_SYMBOL))
        decoded = multicall_aggregate3(client, calls, block_ref)
        if decoded is None:
            for addr in batch:
                out[addr] = {"decimals": None, "symbol": None}
            continue
        for i, addr in enumerate(batch):
            base = i * 2
            ok_d, r_d = decoded[base] if base < len(decoded) else (False, None)
            ok_s, r_s = decoded[base + 1] if base + 1 < len(decoded) else (False, None)
            decimals = decode_uint_result(r_d) if ok_d else None
            symbol = decode_string_result(r_s) if ok_s else None
            out[addr] = {"decimals": decimals if decimals is not None else 18, "symbol": symbol}
    return out


def assemble_merged_meta(
    v1_meta: Dict[str, Any],
    new_pools: Dict[str, Dict[str, Any]],
    token_meta: Dict[str, Dict[str, Any]],
    v1_token_cache: Dict[str, Dict[str, Any]],
    block_number: int,
) -> Dict[str, Any]:
    merged: Dict[str, Any] = dict(v1_meta)  # copy through unchanged
    now = datetime.now(timezone.utc).isoformat()

    def token_lookup(addr: Optional[str]) -> Dict[str, Any]:
        if not addr:
            return {"decimals": None, "symbol": None}
        a = addr.lower()
        if a in token_meta:
            return token_meta[a]
        if a in v1_token_cache:
            return v1_token_cache[a]
        return {"decimals": None, "symbol": None}

    for addr, meta in new_pools.items():
        if meta.get("pool_status") != "OK":
            merged[addr] = {**meta, "source": "alchemy_multicall", "resolved_at_block": block_number, "updated_at_utc": now}
            continue
        t0 = token_lookup(meta.get("token0"))
        t1 = token_lookup(meta.get("token1"))
        merged[addr] = {
            "address": addr,
            "version": meta["version"],
            "token0": meta["token0"],
            "token1": meta["token1"],
            "factory": meta.get("factory"),
            "fee": meta.get("fee"),
            "token0_decimals": t0.get("decimals"),
            "token0_symbol": t0.get("symbol"),
            "token1_decimals": t1.get("decimals"),
            "token1_symbol": t1.get("symbol"),
            "updated_at_utc": now,
            "pool_status": "OK",
            "source": "alchemy_multicall",
            "resolved_at_block": block_number,
        }
    return merged


# ---------------------------------------------------------------------------
# Step 3: V4 / PancakeInfinity-CL poolId -> PoolKey resolution
# ---------------------------------------------------------------------------

def keccak256(data: bytes) -> bytes:
    if keccak is None:
        raise RuntimeError("pycryptodome not available for keccak256")
    k = keccak.new(digest_bits=256)
    k.update(data)
    return k.digest()


def _pad_left(hexstr: str) -> str:
    return hexstr.rjust(64, "0")


def encode_bytes_fixed_right_pad(value_bytes: bytes) -> str:
    """ABI-encodes a fixed-size bytesN value as a right-padded 32-byte word."""
    return value_bytes.hex().ljust(64, "0")


def encode_address_word(addr: str) -> str:
    return _pad_left(addr.lower().replace("0x", ""))


def encode_uint_word(value: int) -> str:
    return _pad_left(f"{value:x}")


# Candidate view-function probes: (name, signature, arg_encoder(poolid_bytes32_hex) -> calldata_hex)
def _arg_bytes25(poolid_hex: str) -> str:
    raw = bytes.fromhex(poolid_hex[2:] if poolid_hex.startswith("0x") else poolid_hex)
    return "0x" + encode_bytes_fixed_right_pad(raw[:25])


def _arg_bytes32(poolid_hex: str) -> str:
    raw = bytes.fromhex(poolid_hex[2:] if poolid_hex.startswith("0x") else poolid_hex)
    return "0x" + raw.hex().rjust(64, "0")


CANDIDATE_PROBES: List[Tuple[str, str, Callable[[str], str]]] = [
    ("poolKeys_bytes25", "poolKeys(bytes25)", _arg_bytes25),
    ("poolKeys_bytes32", "poolKeys(bytes32)", _arg_bytes32),
    ("poolIdToPoolKey_bytes32", "poolIdToPoolKey(bytes32)", _arg_bytes32),
    ("getPoolKey_bytes32", "getPoolKey(bytes32)", _arg_bytes32),
    ("pools_bytes32", "pools(bytes32)", _arg_bytes32),
]


def decode_layout_uniswap_v4(raw_hex: str) -> Optional[Dict[str, Any]]:
    """(address currency0, address currency1, uint24 fee, int24 tickSpacing, address hooks) -> 5 words."""
    raw = raw_hex[2:] if raw_hex.startswith("0x") else raw_hex
    if len(raw) < 64 * 5:
        return None
    words = [raw[i * 64 : (i + 1) * 64] for i in range(5)]
    try:
        c0 = "0x" + words[0][-40:]
        c1 = "0x" + words[1][-40:]
        fee = int(words[2], 16)
        tick_spacing_raw = int(words[3], 16)
        tick_spacing = tick_spacing_raw - (1 << 256) if tick_spacing_raw >= (1 << 255) else tick_spacing_raw
        hooks = "0x" + words[4][-40:]
    except Exception:
        return None
    return {"layout": "uniswap_v4_5word", "currency0": c0, "currency1": c1, "fee": fee, "tickSpacing": tick_spacing, "hooks": hooks}


def hash_layout_uniswap_v4(fields: Dict[str, Any]) -> bytes:
    tick_spacing = fields["tickSpacing"]
    tick_spacing_word = tick_spacing & ((1 << 256) - 1)
    encoded = bytes.fromhex(
        encode_address_word(fields["currency0"])
        + encode_address_word(fields["currency1"])
        + encode_uint_word(fields["fee"])
        + f"{tick_spacing_word:064x}"
        + encode_address_word(fields["hooks"])
    )
    return keccak256(encoded)


def decode_layout_pancake_infinity(raw_hex: str) -> Optional[Dict[str, Any]]:
    """(address currency0, address currency1, address hooks, address poolManager,
    uint24 fee, bytes32 parameters) -> 6 words (Pancake Infinity CL PoolKey
    struct field order per its published interfaces; probed empirically here,
    not assumed to be correct until the hash check below confirms it)."""
    raw = raw_hex[2:] if raw_hex.startswith("0x") else raw_hex
    if len(raw) < 64 * 6:
        return None
    words = [raw[i * 64 : (i + 1) * 64] for i in range(6)]
    try:
        c0 = "0x" + words[0][-40:]
        c1 = "0x" + words[1][-40:]
        hooks = "0x" + words[2][-40:]
        pm = "0x" + words[3][-40:]
        fee = int(words[4], 16)
        parameters_hex = "0x" + words[5]
    except Exception:
        return None
    return {
        "layout": "pancake_infinity_6word",
        "currency0": c0,
        "currency1": c1,
        "hooks": hooks,
        "poolManager": pm,
        "fee": fee,
        "parameters": parameters_hex,
    }


def hash_layout_pancake_infinity(fields: Dict[str, Any]) -> bytes:
    encoded = bytes.fromhex(
        encode_address_word(fields["currency0"])
        + encode_address_word(fields["currency1"])
        + encode_address_word(fields["hooks"])
        + encode_address_word(fields["poolManager"])
        + encode_uint_word(fields["fee"])
        + fields["parameters"][2:].rjust(64, "0")
    )
    return keccak256(encoded)


DECODE_LAYOUTS = [
    (decode_layout_uniswap_v4, hash_layout_uniswap_v4),
    (decode_layout_pancake_infinity, hash_layout_pancake_infinity),
]


def find_entrypoint_candidates(client, tx_hashes: List[str], sample_limit: int) -> collections.Counter:
    """Real on-chain evidence for periphery-contract discovery: looks up the
    `to` field of a sample of real observed swap transactions and tallies
    frequency. This is NOT a memorized/hardcoded address -- every candidate
    comes from an actual eth_getTransactionByHash response."""
    counter: collections.Counter = collections.Counter()
    for tx in tx_hashes[:sample_limit]:
        res = client.eth_get_transaction_by_hash(tx)
        if res.get("ok") and res.get("result"):
            to_addr = (res["result"].get("to") or "").lower()
            if to_addr:
                counter[to_addr] += 1
    return counter


def probe_and_resolve_poolkeys(
    client,
    poolid_txs: Dict[str, List[str]],
    pool_manager_addr: str,
    venue_label: str,
    entrypoint_sample_limit: int,
    verify_sample_size: int,
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """Returns (resolved_poolid_to_meta, evidence_report) for one venue."""
    evidence: Dict[str, Any] = {"venue": venue_label, "pool_manager": pool_manager_addr}
    all_poolids = list(poolid_txs.keys())
    resolved: Dict[str, Dict[str, Any]] = {}

    all_tx_hashes = [tx for txs in poolid_txs.values() for tx in txs]
    entrypoint_counts = find_entrypoint_candidates(client, all_tx_hashes, entrypoint_sample_limit)
    evidence["entrypoint_candidates_by_frequency"] = entrypoint_counts.most_common(10)

    candidate_contracts = [pool_manager_addr] + [addr for addr, _ in entrypoint_counts.most_common(5)]
    candidate_contracts = list(dict.fromkeys(candidate_contracts))  # de-dup, keep order

    sample_poolids = all_poolids[:verify_sample_size]
    working_method: Optional[Tuple[str, str]] = None  # (contract, probe_name)
    probe_attempts: List[Dict[str, Any]] = []

    for contract in candidate_contracts:
        for probe_name, sig, arg_encoder in CANDIDATE_PROBES:
            selector = compute_selector(sig)
            matched_any = False
            for pid in sample_poolids:
                calldata = selector + arg_encoder(pid)[2:]
                res = client.eth_call(contract, calldata, "latest")
                attempt = {"contract": contract, "probe": probe_name, "poolid": pid, "ok": bool(res.get("ok")), "http_status": res.get("http_status")}
                if not res.get("ok") or not res.get("result") or res["result"] in ("0x", None):
                    probe_attempts.append(attempt)
                    continue
                raw = res["result"]
                verified = False
                for decode_fn, hash_fn in DECODE_LAYOUTS:
                    fields = decode_fn(raw)
                    if fields is None:
                        continue
                    try:
                        computed_hash = hash_fn(fields)
                    except Exception:
                        continue
                    computed_hex = "0x" + computed_hash.hex()
                    if computed_hex == pid:
                        verified = True
                        attempt["verified_layout"] = fields["layout"]
                        matched_any = True
                        resolved[pid] = {**fields, "verification": "HASH_MATCH"}
                        break
                attempt["verified"] = verified
                probe_attempts.append(attempt)
            if matched_any:
                working_method = (contract, probe_name)
                break
        if working_method:
            break

    evidence["probe_attempts_sample"] = probe_attempts
    evidence["working_method"] = working_method
    # "verified" is only set (True or False) on attempts that returned decodable
    # non-empty data (see the loop above); reverted/empty-result attempts never
    # get that key at all, so this only counts genuine decode-but-wrong-hash cases.
    key_mismatch_count = sum(1 for a in probe_attempts if a.get("verified") is False)

    # If we found a working method, apply it to ALL remaining poolids too.
    if working_method:
        contract, probe_name = working_method
        sig = next(s for n, s, _ in CANDIDATE_PROBES if n == probe_name)
        arg_encoder = next(f for n, _, f in CANDIDATE_PROBES if n == probe_name)
        selector = compute_selector(sig)
        for pid in all_poolids:
            if pid in resolved:
                continue
            calldata = selector + arg_encoder(pid)[2:]
            res = client.eth_call(contract, calldata, "latest")
            if not res.get("ok") or not res.get("result") or res["result"] in ("0x", None):
                continue
            pid_verified = False
            for decode_fn, hash_fn in DECODE_LAYOUTS:
                fields = decode_fn(res["result"])
                if fields is None:
                    continue
                try:
                    computed_hash = hash_fn(fields)
                except Exception:
                    continue
                if "0x" + computed_hash.hex() == pid:
                    resolved[pid] = {**fields, "verification": "HASH_MATCH"}
                    pid_verified = True
                    break
            if not pid_verified:
                key_mismatch_count += 1

    evidence["resolved_count"] = len(resolved)
    evidence["key_mismatch_count"] = key_mismatch_count
    evidence["unresolved_count"] = len(all_poolids) - len(resolved)
    evidence["total_poolids"] = len(all_poolids)
    return resolved, evidence


def poolkey_meta_entries(resolved: Dict[str, Dict[str, Any]], venue: str, block_number: int) -> Dict[str, Any]:
    now = datetime.now(timezone.utc).isoformat()
    out = {}
    for pid, fields in resolved.items():
        out[pid] = {
            "pool_id": pid,
            "version": venue,
            "token0": fields.get("currency0"),
            "token1": fields.get("currency1"),
            "fee": fields.get("fee"),
            "layout": fields.get("layout"),
            "pool_status": "OK",
            "source": "alchemy_poolkey_probe",
            "resolved_at_block": block_number,
            "updated_at_utc": now,
        }
    return out


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--segments-dir",
        default=DEFAULT_SEGMENTS_DIR,
        required=DEFAULT_SEGMENTS_DIR is None,
        help="Directory of sealed *.sealed / *.jsonl.gz segments (lives in a different worktree; "
        "no portable default -- pass explicitly or set ATS_BSC_SEGMENTS_DIR).",
    )
    parser.add_argument(
        "--pool-meta-v1",
        default=DEFAULT_META_V1_FILE,
        required=DEFAULT_META_V1_FILE is None,
        help="Path to the existing v1 data/bsc_pool_meta.json (lives in a different worktree; "
        "no portable default -- pass explicitly or set ATS_BSC_POOL_META_V1_FILE).",
    )
    parser.add_argument("--http-whitelist", default=str(DEFAULT_HTTP_WHITELIST_FILE))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT_FILE))
    parser.add_argument("--probe-evidence-output", default=str(DEFAULT_PROBE_EVIDENCE_FILE))
    parser.add_argument("--run-cu-cap", type=int, default=50_000)
    parser.add_argument("--rate-per-sec", type=float, default=5.0)
    parser.add_argument("--entrypoint-sample-limit", type=int, default=40)
    parser.add_argument("--verify-sample-size", type=int, default=5)
    parser.add_argument("--skip-monthly-guard", action="store_true", help="Skip the shared BSC key's monthly-projection guard (debugging only)")
    parser.add_argument(
        "--skip-v4-infinity-probe",
        action="store_true",
        help="R15-BSCMETA3: skip step [5/5] (PancakeV4 / Infinity-CL poolId->PoolKey probing) entirely -- "
        "no RPC calls made for it and probe-evidence-output is written with empty v4/infinity_cl sections. "
        "Use this when the run's only goal is filling V2/V3 pool_meta gaps (POOL_METADATA_MISSING) and "
        "V4/Infinity poolId resolution is out of scope / owned by a different concurrent task, so this run's "
        "CU budget is not spent probing pools this run does not need.",
    )
    parser.add_argument(
        "--sealed-segments-only",
        action="store_true",
        help="R15-BSCMETA3: restrict segment discovery to *.sealed files only, explicitly excluding scan_segments()'s "
        "default *.jsonl.gz fallback glob. Default (this flag omitted) preserves the original behavior unchanged. "
        "Without this flag, a still-open (actively being written by the live bsc-forward-capture production service) "
        "*.jsonl.gz segment can be listed at scan start and then get rotated/renamed away by the service before this "
        "read-only scan reaches it minutes later, raising FileNotFoundError after burning the whole scan pass with "
        "zero RPC/CU spent yet (observed in practice: a ~25min single-threaded scan over ~500MB of segments crossed "
        "an hourly segment-rotation boundary of the live capture service). This flag has no effect on the CU spent -- "
        "it only changes which files scan_segments() is given to read.",
    )
    parser.add_argument("--live", action="store_true", help="Perform real Alchemy network calls (required; omission is a safety no-op)")
    args = parser.parse_args()

    if not args.live:
        print("Refusing to run without --live (no network calls would be made; this would silently write nothing).", file=sys.stderr)
        sys.exit(2)

    infinity_addr, v4_addr = load_singleton_addresses(Path(args.http_whitelist))
    print(f"[0/5] Singleton addresses from {args.http_whitelist}: infinity_cl={infinity_addr} pancake_v4={v4_addr}")

    print(f"[1/5] Scanning sealed segments in {args.segments_dir} ...")
    if args.sealed_segments_only:
        sealed_files = sorted(Path(args.segments_dir).glob("*.sealed"))
        print(f"  --sealed-segments-only: restricting to {len(sealed_files)} *.sealed file(s) (excluding any open segment)")
        scan = scan_segments(Path(args.segments_dir), infinity_addr, v4_addr, segment_files=sealed_files)
    else:
        scan = scan_segments(Path(args.segments_dir), infinity_addr, v4_addr)
    print(
        f"  total_log_records={scan.total_log_records} v2v3_pools={len(scan.v2v3_pool_addresses)} "
        f"v4_poolids={len(scan.v4_poolid_txs)} infinity_poolids={len(scan.infinity_poolid_txs)} "
        f"max_block_seen={scan.max_block_seen}"
    )

    v1_meta = load_pool_meta_v1(Path(args.pool_meta_v1))
    v1_token_cache: Dict[str, Dict[str, Any]] = {}
    for pool, meta in v1_meta.items():
        if not isinstance(meta, dict):
            continue
        t0 = meta.get("token0")
        if t0 and "token0_decimals" in meta:
            v1_token_cache[t0.lower()] = {"decimals": meta.get("token0_decimals"), "symbol": meta.get("token0_symbol")}
        t1 = meta.get("token1")
        if t1 and "token1_decimals" in meta:
            v1_token_cache[t1.lower()] = {"decimals": meta.get("token1_decimals"), "symbol": meta.get("token1_symbol")}

    new_pool_addrs = sorted(a for a in scan.v2v3_pool_addresses if a not in v1_meta)
    print(f"  new (not in v1 meta) v2v3 pool addresses: {len(new_pool_addrs)}")

    real_client = BSCAlchemyClient(run_cu_cap=args.run_cu_cap, rate_per_sec=args.rate_per_sec)
    if not args.skip_monthly_guard:
        try:
            guard_result = real_client.check_monthly_guard(planned_additional_cu=args.run_cu_cap)
            print(f"  monthly guard OK: {json.dumps(guard_result)}")
        except MonthlyBudgetExceeded as e:
            print(f"FATAL: {e}", file=sys.stderr)
            sys.exit(1)
    client = MethodCountingClient(real_client)

    print("[2/5] Verifying Multicall3 code + fetching latest block ...")
    code_res = client.eth_get_code(MULTICALL3_ADDRESS)
    if not code_res.get("ok") or not code_res.get("result") or code_res["result"] in ("0x", "0x0"):
        print("FATAL: Multicall3 has no code at the expected address. Aborting.", file=sys.stderr)
        sys.exit(1)
    bn_res = client.eth_block_number()
    block_number = int(bn_res["result"], 16) if bn_res.get("ok") and bn_res.get("result") else scan.max_block_seen
    block_ref = hex(block_number)
    print(f"  latest_block={block_number}")

    try:
        print("[3/5] Fetching new pool metadata via Multicall3 ...")
        new_pools = fetch_new_pool_metadata(client, new_pool_addrs, block_ref)
        ok_pools = {a: m for a, m in new_pools.items() if m.get("pool_status") == "OK"}
        new_token_addrs = sorted(
            {m["token0"] for m in ok_pools.values()} | {m["token1"] for m in ok_pools.values()}
        )
        new_token_addrs = [t for t in new_token_addrs if t not in v1_token_cache]
        print(f"  resolved_pools_ok={len(ok_pools)}/{len(new_pool_addrs)} new_tokens_to_fetch={len(new_token_addrs)}")

        print("[4/5] Fetching new token metadata (decimals/symbol) via Multicall3 ...")
        token_meta = fetch_new_token_metadata(client, new_token_addrs, block_ref)

        merged = assemble_merged_meta(v1_meta, new_pools, token_meta, v1_token_cache, block_number)

        if args.skip_v4_infinity_probe:
            print("[5/5] Skipping PancakeV4 / Infinity-CL poolId -> PoolKey probing (--skip-v4-infinity-probe): "
                  "0 RPC calls made for this step.")
            v4_resolved, v4_evidence = {}, {"skipped": True, "reason": "--skip-v4-infinity-probe"}
            inf_resolved, inf_evidence = {}, {"skipped": True, "reason": "--skip-v4-infinity-probe"}
        else:
            print("[5/5] Probing PancakeV4 / Infinity-CL poolId -> PoolKey resolution ...")
            v4_resolved, v4_evidence = probe_and_resolve_poolkeys(
                client, dict(scan.v4_poolid_txs), v4_addr, "V4",
                args.entrypoint_sample_limit, args.verify_sample_size,
            )
            inf_resolved, inf_evidence = probe_and_resolve_poolkeys(
                client, dict(scan.infinity_poolid_txs), infinity_addr, "Infinity_CL",
                args.entrypoint_sample_limit, args.verify_sample_size,
            )
    except RunBudgetExceeded as e:
        print(f"STOPPED (run CU cap reached): {e}", file=sys.stderr)
        print(json.dumps(client.cu_report(), indent=2))
        sys.exit(1)

    merged.update(poolkey_meta_entries(v4_resolved, "V4", block_number))
    merged.update(poolkey_meta_entries(inf_resolved, "Infinity_CL", block_number))

    merged["_summary"] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "v1_pool_count": len([k for k in v1_meta if not k.startswith("_")]),
        "new_v2v3_pool_addresses_seen": len(new_pool_addrs),
        "new_v2v3_pools_resolved_ok": len(ok_pools),
        "new_tokens_resolved": len(token_meta),
        "v4_poolids_seen": len(scan.v4_poolid_txs),
        "v4_poolids_resolved": len(v4_resolved),
        "infinity_poolids_seen": len(scan.infinity_poolid_txs),
        "infinity_poolids_resolved": len(inf_resolved),
        "resolved_at_block": block_number,
        "cu_report": client.cu_report(),
        "segment_files_scanned": scan.segment_files_scanned,
    }

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(merged, f, indent=2, sort_keys=True)
    tmp.replace(out_path)
    print(f"Wrote {out_path} ({len(merged)} entries)")

    evidence_path = Path(args.probe_evidence_output)
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    with open(evidence_path, "w", encoding="utf-8") as f:
        json.dump({"v4": v4_evidence, "infinity_cl": inf_evidence, "cu_report": client.cu_report()}, f, indent=2, default=str)
    print(f"Wrote {evidence_path}")

    print("=== CU REPORT ===")
    print(json.dumps(client.cu_report(), indent=2))


if __name__ == "__main__":
    main()
