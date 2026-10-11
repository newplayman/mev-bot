#!/usr/bin/env python3
"""Bounded offline replay of frozen Gnosis evidence with public M and BA crosscheck."""
from __future__ import annotations

import copy
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATA_ROOT = Path("/Volumes/My Passport/Local-Migrations/onchain-research-data/gen")
ACCEPTED_SOURCE = DATA_ROOT / "g024h/accepted-source"
GNOSIS_DIR = ACCEPTED_SOURCE / "gnosis"
LEDGER_PATH = ACCEPTED_SOURCE / "ledger/gnosis.jsonl"
METRICS_PATH = ACCEPTED_SOURCE / "receipt_sample_metrics_v2.json"
RUN_DIR = ACCEPTED_SOURCE / "runs/G024H_20261011T225349Z"
RUN_SUMMARY_PATH = RUN_DIR / "run-summary.json"
FROZEN_SAMPLES_DIR = GNOSIS_DIR / "runs/G024H_20261011T225349Z"
DEFAULT_OUT = DATA_ROOT / "g024be/repair-offline"

MAX_FILES = 400
MAX_PAIRS = 50
MAX_EXAMPLES = 3
CHAIN = "gnosis"

from tools.onchain_research import cycle_closure as m  # noqa: E402
from tools.onchain_research import gen_g024ba_real_fixture as ba  # noqa: E402


def sha_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def sha_file(path: Path) -> str:
    return sha_bytes(path.read_bytes())


def pointer(value, ptr: str):
    if not isinstance(ptr, str) or not ptr.startswith("/"):
        raise ValueError("invalid JSON pointer")
    for part in ptr[1:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def hx(v):
    if v is None:
        return None
    try:
        val = m.hxint(v)
        return val if val >= 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


class SourceReader:
    """Single admission, read, hash, and parse gate; cached bytes count once per file."""
    def __init__(self, max_files=MAX_FILES):
        self.max_files = max_files
        self.raw: dict[str, bytes] = {}
        self.inputs: dict[str, str] = {}
        self.not_scanned: list[dict] = []
        self.parsed: set[str] = set()

    @staticmethod
    def key(path: Path) -> str:
        return str(path.resolve())

    def read(self, path: Path):
        key = self.key(path)
        if key in self.raw:
            return self.raw[key]
        if len(self.raw) >= self.max_files:
            self.not_scanned.append({"locator": key, "reason": "max_input_files_reached"})
            return None
        try:
            raw = path.read_bytes()
        except OSError as exc:
            self.not_scanned.append({"locator": key, "reason": "read_error", "error": type(exc).__name__})
            return None
        self.raw[key] = raw
        self.inputs[key] = sha_bytes(raw)
        return raw

    def json(self, path: Path):
        key = self.key(path)
        raw = self.read(path)
        if raw is None:
            return None
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            return None
        self.parsed.add(key)
        return value


def admit_original(expected_sha, actual_sha, ledger_row, original, copied):
    """A copy can only corroborate an independently located, SHA-bound original."""
    if not expected_sha or expected_sha != actual_sha:
        return False, "expected_sha_missing_or_mismatch"
    if not isinstance(ledger_row, dict) or not ledger_row.get("raw_path"):
        return False, "original_locator_missing"
    if not isinstance(original, dict) or not isinstance(copied, dict) or original != copied:
        return False, "copy_differs_from_original_body"
    return True, "body_equal_request_intent_unknown"


def canonical_tx(tx, receipt):
    """Verify namespace, hash, blockHash, blockNumber, transactionIndex, from, to.
    Strictly reject non-objects or missing fields.
    Numeric fields must decode to valid non-negative integers; two invalid numeric
    values must NEVER compare equal.
    """
    if not isinstance(tx, dict) or not isinstance(receipt, dict):
        return False, "tx_or_receipt_not_object"

    keys = ("hash", "blockHash", "blockNumber", "transactionIndex", "from", "to")
    for key in keys:
        left = tx.get(key) or (tx.get("transactionHash") if key == "hash" else None)
        right = receipt.get(key) or (receipt.get("transactionHash") if key == "hash" else None)
        if left is None or right is None:
            return False, f"{key}_missing"

        if key in ("blockNumber", "transactionIndex"):
            left_int = hx(left)
            right_int = hx(right)
            if left_int is None or right_int is None:
                return False, f"{key}_invalid_numeric"
            if left_int != right_int:
                return False, f"{key}_mismatch"
        else:
            left_s = str(left).strip().lower()
            right_s = str(right).strip().lower()
            if not left_s or not right_s:
                return False, f"{key}_empty"
            if left_s != right_s:
                return False, f"{key}_mismatch"

    return True, "all_identity_fields_match"


def pair_identity(chain, tx_hash, block_hash, block_number, tx_index):
    return (
        str(chain).lower(),
        str(tx_hash).lower() if tx_hash else "",
        str(block_hash).lower() if block_hash else "",
        hx(block_number),
        hx(tx_index)
    )


def identity_conflict(identity, seen_hash, seen_index):
    chain, tx_hash, block_hash, block_number, tx_index = identity
    if tx_hash and tx_hash in seen_hash:
        return seen_hash[tx_hash]
    if block_hash and tx_index is not None and (block_hash, tx_index) in seen_index:
        return seen_index[(block_hash, tx_index)]
    return None


def fee_wei(receipt):
    if not isinstance(receipt, dict):
        return None
    used, price = hx(receipt.get("gasUsed")), hx(receipt.get("effectiveGasPrice"))
    return used * price if used is not None and price is not None else None


def same_to_coverage(sample_count, full_window_count=None):
    if full_window_count is None:
        return {"status": "SAMPLE_ONLY", "sample_count": sample_count, "full_window_count": "UNKNOWN"}
    return {"status": "FULL_WINDOW", "sample_count": sample_count, "full_window_count": full_window_count}


def replay_pair(chain, tx, receipt):
    snapshot = copy.deepcopy((tx, receipt))
    analysis = m.analyze(tx, receipt, chain=chain)
    if snapshot != (tx, receipt):
        raise RuntimeError("M mutated frozen input")
    status = hx(receipt.get("status"))
    flows = ba.independent_flows(tx, receipt) if status == 1 else {}
    m_matches = ba._m_matches_independent(analysis, flows) if status == 1 else False

    qualifying = []
    actors = {}
    for actor, tokens in flows.items():
        actors[actor] = {token: {"gross_in": vals["in"], "gross_out": vals["out"], "delta": vals["delta"]}
                         for token, vals in tokens.items()}
        for token, vals in tokens.items():
            if (vals["in"] > 0 and vals["out"] > 0 and vals["delta"] > 0 and
                    all(other["delta"] == 0 for asset, other in tokens.items() if asset != token)):
                qualifying.append({"actor": actor, "asset": token,
                                   "gross_in": vals["in"], "gross_out": vals["out"], "delta": vals["delta"]})

    strict = (status == 1 and
              analysis.get("observed_token_cycle") is True and
              analysis.get("swap_event_count", 0) >= 2 and
              len(qualifying) == 1 and
              m_matches and
              ba._positive(analysis, flows))

    gas_used, gas_price = hx(receipt.get("gasUsed")), hx(receipt.get("effectiveGasPrice"))
    fee = fee_wei(receipt)
    fee_dict = {
        "status": "KNOWN_WEI_ONLY" if fee is not None else "UNKNOWN",
        "gas_used": gas_used,
        "effective_gas_price_wei": gas_price,
        "fee_wei": str(fee) if fee is not None else "UNKNOWN",
        "basis": "gasUsed*effectiveGasPrice" if fee is not None else "UNKNOWN"
    }

    decision_reason = "observable_positive" if strict else (
        "receipt_not_successful" if status != 1 else
        "swap_event_count_less_than_2" if analysis.get("swap_event_count", 0) < 2 else
        "independent_flow_crosscheck_mismatch" if not m_matches else
        "strict_flow_gates_not_met"
    )

    return {
        "classification": "observable_positive" if strict else "UNKNOWN",
        "strict_observable_positive": bool(strict),
        "qualifying_actor_asset": qualifying if strict else [],
        "actor": qualifying[0]["actor"] if strict else "UNKNOWN",
        "asset": qualifying[0]["asset"] if strict else "UNKNOWN",
        "actor_asset_flows": actors,
        "decision_reason": decision_reason,
        "swap_event_count": analysis.get("swap_event_count", 0),
        "flow_crosscheck": "MATCH" if m_matches else "UNKNOWN",
        "m": {
            "swap_event_count": analysis.get("swap_event_count", 0),
            "observed_token_cycle": analysis.get("observed_token_cycle"),
            "full_closure": analysis.get("full_closure"),
            "unknown_reasons": analysis.get("unknown_reasons", []),
            "evidence_errors": analysis.get("evidence_errors", [])
        },
        "fees": fee_dict,
        "same_to": same_to_coverage(1),
        "full_economics": "UNKNOWN",
        "net_fx": "UNKNOWN",
        "g015_provenance": "UNKNOWN"
    }


def load_and_bind_ledger(reader: SourceReader, path: Path, expected_chain: str = CHAIN):
    """Parse ledger and bind pre/post rows strictly on expected chain without cross-chain leakage."""
    raw = reader.read(path)
    if raw is None:
        return {}, [], []

    rows, invalid_lines = [], []
    for line_no, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            invalid_lines.append(line_no)
            continue
        if isinstance(item, dict):
            item = dict(item)
            item["_line"] = line_no
            rows.append(item)
    reader.parsed.add(reader.key(path))

    by_req_id = defaultdict(list)
    chain_mismatches = []
    for row in rows:
        chain = row.get("chain")
        if chain != expected_chain:
            chain_mismatches.append({"line": row.get("_line"), "chain": chain, "row": row})
            continue
        rid = row.get("request_id")
        if not rid:
            continue
        by_req_id[rid].append(row)

    bound_requests = {}
    conflict_requests = []

    for rid, req_rows in by_req_id.items():
        dispatched = [r for r in req_rows if r.get("state") == "dispatched"]
        complete = [r for r in req_rows if r.get("state") == "complete"]
        if len(dispatched) != 1 or len(complete) != 1:
            conflict_requests.append({
                "request_id": rid,
                "reason": "missing_or_duplicate_dispatch_complete",
                "dispatched_count": len(dispatched),
                "complete_count": len(complete)
            })
            continue

        pre, post = dispatched[0], complete[0]
        if pre.get("method") != post.get("method"):
            conflict_requests.append({
                "request_id": rid,
                "reason": "pre_post_method_mismatch",
                "pre_method": pre.get("method"),
                "post_method": post.get("method")
            })
            continue

        if post.get("status_code") != 200 or post.get("error"):
            continue

        if not post.get("raw_path") or not post.get("raw_sha256"):
            continue

        req_params = pre.get("request_params") or post.get("request_params")
        bound_requests[rid] = {
            "request_id": rid,
            "chain": expected_chain,
            "method": post.get("method"),
            "pre_state": "dispatched",
            "post_state": "complete",
            "pre_line": pre["_line"],
            "post_line": post["_line"],
            "request_utc": pre.get("request_utc"),
            "response_utc": post.get("response_utc"),
            "status_code": post.get("status_code"),
            "raw_path": post.get("raw_path"),
            "raw_sha256": post.get("raw_sha256"),
            "request_params": req_params if req_params is not None else "UNKNOWN",
            "request_intent": "UNKNOWN",
            "post_row": post,
            "pre_row": pre
        }

    return bound_requests, conflict_requests, chain_mismatches


def run(
    max_files: int = MAX_FILES,
    max_candidate_pairs: int = MAX_PAIRS,
    out_dir: Path | None = None,
    accepted_source: Path | None = None,
    ledger_path: Path | None = None,
    metrics_path: Path | None = None,
    run_summary_path: Path | None = None,
    samples_dir: Path | None = None,
):
    out = Path(out_dir) if out_dir else DEFAULT_OUT
    out.mkdir(parents=True, exist_ok=True)

    source_root = Path(accepted_source) if accepted_source else ACCEPTED_SOURCE
    l_path = Path(ledger_path) if ledger_path else (source_root / "ledger/gnosis.jsonl")
    m_path = Path(metrics_path) if metrics_path else (source_root / "receipt_sample_metrics_v2.json")
    s_path = Path(run_summary_path) if run_summary_path else (source_root / "runs/G024H_20261011T225349Z/run-summary.json")
    f_dir = Path(samples_dir) if samples_dir else (source_root / "gnosis/runs/G024H_20261011T225349Z")

    reader = SourceReader(max_files)

    # 1. Bounded admission of root metadata files (no hardcoded fallback numbers)
    metrics = reader.json(m_path)
    run_summary = reader.json(s_path)
    bound_ledger, ledger_conflicts, chain_mismatches = load_and_bind_ledger(reader, l_path, expected_chain=CHAIN)

    # Determine baseline metrics from original evidence or mark UNKNOWN
    gnosis_metric = next((m for m in (metrics or []) if isinstance(m, dict) and m.get("chain") == CHAIN), None)
    run_summary_gnosis = next((r for r in (run_summary or []) if isinstance(r, dict) and r.get("chain") == CHAIN), None)

    if run_summary_gnosis and isinstance(run_summary_gnosis.get("candidate_count"), int):
        candidate_universe_count = run_summary_gnosis["candidate_count"]
    else:
        candidate_universe_count = "UNKNOWN"

    if run_summary_gnosis and isinstance(run_summary_gnosis.get("receipt_sample_count"), int):
        receipt_sample_count = run_summary_gnosis["receipt_sample_count"]
    elif gnosis_metric and isinstance(gnosis_metric.get("sample_transaction_rows"), int):
        receipt_sample_count = gnosis_metric["sample_transaction_rows"]
    else:
        receipt_sample_count = "UNKNOWN"

    # 2. Index raw completed records aggregated by hash (NO last-write-wins)
    indexed_raw_tx = defaultdict(list)
    indexed_raw_receipt = defaultdict(list)
    conflicted_hashes = set()
    raw_admission_failures = []

    for rid, bound in bound_ledger.items():
        raw_path = (source_root / bound["raw_path"]).resolve()
        if not raw_path.is_relative_to(source_root.resolve()):
            raw_admission_failures.append({"request_id": rid, "reason": "out_of_bounds_path"})
            continue

        raw_bytes = reader.read(raw_path)
        if raw_bytes is None:
            continue

        actual_sha = sha_bytes(raw_bytes)
        expected_sha = bound["raw_sha256"]
        if not expected_sha or expected_sha != actual_sha:
            raw_admission_failures.append({"request_id": rid, "reason": "sha256_mismatch"})
            continue

        body = reader.json(raw_path)
        if not isinstance(body, dict) or "error" in body:
            raw_admission_failures.append({"request_id": rid, "reason": "rpc_error_in_body"})
            continue
        result = body.get("result")
        if not isinstance(result, (dict, list)):
            raw_admission_failures.append({"request_id": rid, "reason": "result_missing_or_not_object"})
            continue

        method = bound.get("method")
        if method == "eth_getTransactionByHash" and isinstance(result, dict):
            txhash = (result.get("hash") or "").lower()
            if txhash:
                indexed_raw_tx[txhash].append({
                    "path": raw_path, "actual_sha": actual_sha, "expected_sha": expected_sha,
                    "bound": bound, "result": result, "pointer": "/result"
                })
        elif method == "eth_getTransactionReceipt" and isinstance(result, dict):
            rhash = (result.get("transactionHash") or "").lower()
            if rhash:
                indexed_raw_receipt[rhash].append({
                    "path": raw_path, "actual_sha": actual_sha, "expected_sha": expected_sha,
                    "bound": bound, "result": result, "pointer": "/result"
                })

    # Detect duplicate/conflicted responses in aggregated raw index
    for txhash, items in indexed_raw_tx.items():
        if len(items) > 1:
            first_sha, first_res = items[0]["actual_sha"], items[0]["result"]
            if any(it["actual_sha"] != first_sha or it["result"] != first_res for it in items):
                conflicted_hashes.add(txhash)

    for rhash, items in indexed_raw_receipt.items():
        if len(items) > 1:
            first_sha, first_res = items[0]["actual_sha"], items[0]["result"]
            if any(it["actual_sha"] != first_sha or it["result"] != first_res for it in items):
                conflicted_hashes.add(rhash)

    # 3. Read frozen candidate pairs bounded by cap (cap is attempted pairs, not success)
    tx_files = sorted(f_dir.glob("*.tx.json")) if f_dir.exists() else []
    pairs = []
    excluded = []
    seen_hash = {}   # tx_hash -> pair_entry
    seen_index = {}  # (blockHash, tx_index) -> pair_entry
    rejections = Counter()
    attempted_candidate_count = 0

    for tx_path in tx_files:
        rec_path = f_dir / tx_path.name.replace(".tx.json", ".receipt.json")
        stem = tx_path.name.replace(".tx.json", "")

        # Budget gate for candidate attempts: excess files must NOT be parsed
        if attempted_candidate_count >= max_candidate_pairs:
            reader.not_scanned.append({"locator": str(tx_path.resolve()), "reason": "candidate_budget_reached"})
            if rec_path.exists():
                reader.not_scanned.append({"locator": str(rec_path.resolve()), "reason": "candidate_budget_reached"})
            continue

        attempted_candidate_count += 1

        if not rec_path.exists():
            excluded.append({"chain": CHAIN, "locator": stem, "reason": "receipt_missing"})
            rejections["receipt_missing"] += 1
            continue

        copied_tx = reader.json(tx_path)
        copied_rec = reader.json(rec_path)
        if not isinstance(copied_tx, dict) or not isinstance(copied_rec, dict):
            excluded.append({"chain": CHAIN, "locator": stem, "reason": "NOT_SCANNED_or_unparseable"})
            rejections["NOT_SCANNED_or_unparseable"] += 1
            continue

        tx_hash = (copied_tx.get("hash") or "").lower()
        rec_hash = (copied_rec.get("transactionHash") or "").lower()
        if not tx_hash or tx_hash != rec_hash:
            excluded.append({"chain": CHAIN, "locator": stem, "reason": "tx_receipt_hash_missing_or_mismatch"})
            rejections["tx_receipt_hash_missing_or_mismatch"] += 1
            continue

        # Check if hash was already marked conflicted
        if tx_hash in conflicted_hashes:
            # Revoke all previous pairs matching this hash
            revoked = [p for p in pairs if p["tx_hash"] == tx_hash]
            for rp in revoked:
                pairs.remove(rp)
                excluded.append({"chain": CHAIN, "locator": rp["locator"]["stem"], "reason": "conflicted_hash_revoked"})
                rejections["conflicted_hash_revoked"] += 1
            excluded.append({"chain": CHAIN, "locator": stem, "reason": "conflicted_hash_isolated"})
            rejections["conflicted_hash_isolated"] += 1
            continue

        # Duplicate hash / identity conflict check across candidate streams
        identity = pair_identity(
            CHAIN, tx_hash, copied_tx.get("blockHash"),
            copied_tx.get("blockNumber"), copied_tx.get("transactionIndex")
        )
        conflict = identity_conflict(identity, seen_hash, seen_index)
        if conflict:
            conflicted_hashes.add(tx_hash)
            revoked = [p for p in pairs if p["tx_hash"] == conflict["tx_hash"]]
            for rp in revoked:
                pairs.remove(rp)
                excluded.append({"chain": CHAIN, "locator": rp["locator"]["stem"], "reason": "identity_conflict_revoked"})
                rejections["identity_conflict_revoked"] += 1
            excluded.append({
                "chain": CHAIN, "locator": stem, "reason": "duplicate_tx_hash_or_index_conflict",
                "other": conflict["locator"]["stem"], "identity": list(identity)
            })
            rejections["duplicate_tx_hash_or_index_conflict"] += 1
            continue

        # Look up aggregated raw originals
        raw_tx_candidates = indexed_raw_tx.get(tx_hash, [])
        raw_rec_candidates = indexed_raw_receipt.get(tx_hash, [])
        if not raw_tx_candidates or not raw_rec_candidates:
            excluded.append({"chain": CHAIN, "locator": stem, "reason": "independent_raw_original_missing"})
            rejections["independent_raw_original_missing"] += 1
            continue

        if len(raw_tx_candidates) > 1 or len(raw_rec_candidates) > 1:
            conflicted_hashes.add(tx_hash)
            excluded.append({"chain": CHAIN, "locator": stem, "reason": "duplicate_raw_response_conflict"})
            rejections["duplicate_raw_response_conflict"] += 1
            continue

        raw_tx_info = raw_tx_candidates[0]
        raw_rec_info = raw_rec_candidates[0]

        tx_admit, tx_reason = admit_original(
            raw_tx_info["expected_sha"], raw_tx_info["actual_sha"],
            raw_tx_info["bound"]["post_row"], raw_tx_info["result"], copied_tx
        )
        rec_admit, rec_reason = admit_original(
            raw_rec_info["expected_sha"], raw_rec_info["actual_sha"],
            raw_rec_info["bound"]["post_row"], raw_rec_info["result"], copied_rec
        )
        if not tx_admit:
            excluded.append({"chain": CHAIN, "locator": stem, "reason": f"tx_{tx_reason}"})
            rejections[f"tx_{tx_reason}"] += 1
            continue
        if not rec_admit:
            excluded.append({"chain": CHAIN, "locator": stem, "reason": f"receipt_{rec_reason}"})
            rejections[f"receipt_{rec_reason}"] += 1
            continue

        # Check canonical identity fields (with strict non-negative numeric parity)
        ok_canon, canon_reason = canonical_tx(raw_tx_info["result"], raw_rec_info["result"])
        if not ok_canon:
            excluded.append({"chain": CHAIN, "locator": stem, "reason": canon_reason})
            rejections[canon_reason] += 1
            continue

        # Execute replay
        replay_res = replay_pair(CHAIN, raw_tx_info["result"], raw_rec_info["result"])

        pair_entry = {
            "chain": CHAIN,
            "locator": {
                "stem": stem,
                "copied_tx": str(tx_path),
                "copied_receipt": str(rec_path)
            },
            "identity": list(identity),
            "tx_hash": tx_hash,
            "tx_locator": str(raw_tx_info["path"]),
            "tx_sha256": raw_tx_info["actual_sha"],
            "tx_expected_sha256": raw_tx_info["expected_sha"],
            "tx_pointer": raw_tx_info["pointer"],
            "tx_ledger_line": raw_tx_info["bound"]["post_line"],
            "tx_ledger_pre_line": raw_tx_info["bound"]["pre_line"],
            "tx_request_id": raw_tx_info["bound"]["request_id"],
            "receipt_locator": str(raw_rec_info["path"]),
            "receipt_sha256": raw_rec_info["actual_sha"],
            "receipt_expected_sha256": raw_rec_info["expected_sha"],
            "receipt_pointer": raw_rec_info["pointer"],
            "receipt_ledger_line": raw_rec_info["bound"]["post_line"],
            "receipt_ledger_pre_line": raw_rec_info["bound"]["pre_line"],
            "receipt_request_id": raw_rec_info["bound"]["request_id"],
            "request_id": raw_tx_info["bound"]["request_id"],
            "request_intent": "UNKNOWN",
            "provenance_status": "SHA_MATCH_BODY_OBSERVED_INTENT_UNKNOWN",
            "identity_status": canon_reason,
            "status": "VERIFIED_PAIR",
            "receipt_status": hx(raw_rec_info["result"].get("status")),
            "replay": replay_res
        }
        pairs.append(pair_entry)
        seen_hash[tx_hash] = pair_entry
        tx_idx = hx(copied_tx.get("transactionIndex"))
        if tx_idx is not None:
            seen_index[(str(copied_tx.get("blockHash")).lower(), tx_idx)] = pair_entry

    # 4. Filter positives and enforce max 3 examples
    positives = [p for p in pairs if p["replay"]["strict_observable_positive"]]
    examples = positives[:MAX_EXAMPLES]

    # 5. Fee sampling and same_to analysis
    fee_sampling_raw = (run_summary_gnosis or {}).get("fee_sampling", {}) if isinstance(run_summary_gnosis, dict) else {}
    same_to_accounting = fee_sampling_raw.get("same_to_failure_accounting", {}) if isinstance(fee_sampling_raw, dict) else {}
    known_failure_cost_wei = same_to_accounting.get("known_failure_execution_fees_wei", "UNKNOWN")

    coverage = {
        "chain": CHAIN,
        "input_budget_max_files": max_files,
        "candidate_attempt_cap": max_candidate_pairs,
        "candidate_attempts": attempted_candidate_count,
        "actual_input_files_read": len(reader.raw),
        "actual_input_files_parsed": len(reader.parsed),
        "not_scanned_count": len(reader.not_scanned),
        "not_scanned": reader.not_scanned,
        "conservation_of_denominators": {
            "candidate_universe_count": candidate_universe_count,
            "receipt_sample_count": receipt_sample_count,
            "candidate_attempts": attempted_candidate_count,
            "verified_pairs_count": len(pairs),
            "excluded_pairs_count": len(excluded),
            "replayed_pairs_total": len(pairs) + len(excluded),
            "strict_observable_positive_total": len(positives),
            "positive_example_count": min(len(positives), MAX_EXAMPLES),
            "denominator_conserved": (len(pairs) + len(excluded) == attempted_candidate_count)
        },
        "rejections": dict(rejections),
        "strict_observable_positive_total": len(positives),
        "examples_count": len(examples),
        "examples": examples,
        "fees": {
            "sampled_transactions_fee_known": sum(p["replay"]["fees"]["status"] == "KNOWN_WEI_ONLY" for p in pairs),
            "sample_coverage": "SAMPLE_ONLY",
            "full_window_count": "UNKNOWN",
            "same_to_accounting": {
                "status": "DERIVED_UNVERIFIED",
                "verification": "DERIVED_UNVERIFIED",
                "source": "run_summary_summary_only",
                "candidate_target_addresses": same_to_accounting.get("candidate_target_addresses", []),
                "matched_transaction_denominator": same_to_accounting.get("matched_transaction_denominator", "UNKNOWN"),
                "known_failure_count": same_to_accounting.get("known_failure_count", "UNKNOWN"),
                "known_failure_execution_fees_wei": known_failure_cost_wei,
                "full_window_failure_cost": "UNKNOWN",
                "unsampled_window_fees": "UNKNOWN"
            }
        },
        "economic_closure_status": {
            "observed_token_cycle": True if len(positives) > 0 else "UNKNOWN",
            "full_closure": "NOT_ESTABLISHED",
            "native_transfers": "UNKNOWN",
            "fx_rates": "UNKNOWN",
            "net_profit": "UNKNOWN",
            "g015_provenance": "UNKNOWN",
            "statement": "Observable positives verify gross cycle without establishing reachable net profit or complete window coverage."
        }
    }

    # Write output files
    (out / "replay_pairs.json").write_text(
        json.dumps({"pairs": pairs, "positive_examples": examples}, indent=2, sort_keys=True) + "\n"
    )
    (out / "coverage_and_gaps.json").write_text(
        json.dumps(coverage, indent=2, sort_keys=True) + "\n"
    )

    admission_matrix = {
        "read_count": len(reader.raw),
        "parsed_count": len(reader.parsed),
        "actual_reads": reader.inputs,
        "not_scanned": reader.not_scanned,
        "chain_mismatches_in_ledger": len(chain_mismatches),
        "ledger_pre_post_conflicts": len(ledger_conflicts),
        "conflicted_raw_hashes": sorted(conflicted_hashes)
    }
    (out / "admission_matrix.json").write_text(
        json.dumps(admission_matrix, indent=2, sort_keys=True) + "\n"
    )

    stdout_summary = {
        "out": str(out),
        "read_count": len(reader.raw),
        "parsed_count": len(reader.parsed),
        "candidate_count": candidate_universe_count,
        "sample_count": receipt_sample_count,
        "verified_pairs": len(pairs),
        "excluded_pairs": len(excluded),
        "observable_positive": len(positives),
        "example_count": min(len(positives), MAX_EXAMPLES),
        "not_scanned": len(reader.not_scanned)
    }
    stdout_text = json.dumps(stdout_summary, indent=2, sort_keys=True) + "\n"
    (out / "stdout.txt").write_text(stdout_text)

    # Compute manifest of inputs and outputs
    output_files = ("replay_pairs.json", "coverage_and_gaps.json", "admission_matrix.json", "stdout.txt")
    output_hashes = {f: sha_file(out / f) for f in output_files}
    manifest = {
        "inputs": reader.inputs,
        "read_count": len(reader.raw),
        "parsed_count": len(reader.parsed),
        "not_scanned": reader.not_scanned,
        "outputs": output_hashes
    }
    (out / "inputoutputSHAmanifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    )

    sys.stdout.write(stdout_text)
    return stdout_summary


if __name__ == "__main__":
    run()
