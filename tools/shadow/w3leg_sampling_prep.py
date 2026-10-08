#!/usr/bin/env python3
"""T010W forward sampling preparation and offline eligibility audit."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

REPO_ROOT = str(Path(__file__).resolve().parents[2])
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)
from tools.shadow.w3leg_state_reader import (
    TAX_CACHE_SCHEMA_VERSION, TAX_RESULT_TTL_SECONDS, _validate_tax_evidence,
    normalize_address,
)

DEFAULT_INPUT_DIR = "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/p4/T002-logs"
POLICY_VERSION = "t010w-sampling-eligibility/3"


def calculate_sha256(filepath: Path | str) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_json_sha256(value: Any) -> str:
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def finite_fee(value: Any) -> bool:
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(float(value)) and 0 < float(value) < 10000)

def has_sha256(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdefABCDEF" for c in value)

def load_verified_policy(wrapper: Any, *, fixture_context: bool = False, trusted_sha256s: Optional[Set[str]] = None) -> Optional[dict]:
    """Read policy evidence bytes and bind declarations to their actual SHA256."""
    if not isinstance(wrapper, dict):
        return None
    path = wrapper.get("source_path")
    if not isinstance(path, str) or not path:
        return None
    try:
        raw = Path(path).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if not has_sha256(wrapper.get("source_sha256")) or wrapper["source_sha256"] != digest:
            return None
        if wrapper.get("manifest_sha256") != digest:
            return None
        document = json.loads(raw)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return None
    if not isinstance(document, dict) or document.get("schema") != "w3leg-v2-source-policy/1":
        return None
    if wrapper.get("policy_version") != document.get("policy_version"):
        return None
    mode = document.get("evidence_mode")
    if mode == "FIXTURE":
        return document if fixture_context else None
    if mode != "INDEPENDENTLY_VERIFIED":
        return None
    if digest not in (trusted_sha256s or set()):
        return None
    return document


@dataclass
class PoolAudit:
    pool_id: str
    token0: str
    token1: str
    factory: Optional[str]
    fee_bps: Any
    in_whitelist: bool
    factory_trusted: bool
    fee_closed: bool
    tax0_status: str
    tax0_deficit_bps: Any
    tax1_status: str
    tax1_deficit_bps: Any
    is_qualified: bool
    rejection_reasons: List[str]


@dataclass
class Cycle:
    cycle_id: str
    tokens: List[str]
    pools: List[str]
    quote_token: str
    is_qualified: bool
    rejection_diagnostics: List[str]


class W3LegSamplingPrepEngine:
    def __init__(self, input_base_dir: str | Path, *, tax_ttl_seconds: float = TAX_RESULT_TTL_SECONDS,
                 now_provider=None, factory_policy: Optional[dict] = None, fee_policy: Optional[dict] = None,
                 trusted_policy_sha256s: Optional[Set[str]] = None):
        self.input_base_dir = Path(input_base_dir)
        self.assembled_dir = self.input_base_dir / "assembled"
        self.formal_manifest_file = self.input_base_dir / "FORMAL_INPUT_MANIFEST_T002_FINAL.json"
        self.tax_ttl_seconds = tax_ttl_seconds
        self.now_provider = now_provider or (lambda: datetime.now(timezone.utc).timestamp())
        self.factory_policy = factory_policy or {}
        self.fee_policy = fee_policy or {}
        self.trusted_policy_sha256s = set(trusted_policy_sha256s or ())
        self.sha_verifications: List[dict] = []
        self.expected_sha_matches = 0
        self.expected_sha_count = 0
        self.all_input_shas_matched = False
        self.source_files_sha256: Dict[str, str] = {}
        self.watchlist_data: Dict[str, Any] = {}
        self.tax_cache_data: Dict[str, Any] = {}
        self.pool_whitelist_set: Set[str] = set()
        self.plan_config_data: Dict[str, Any] = {}
        self.audited_pools: List[PoolAudit] = []
        self.qualified_pools: List[PoolAudit] = []
        self.rejected_pools: List[PoolAudit] = []
        self.rejection_reason_counts: Counter = Counter()
        self.qualified_cycles: List[Cycle] = []
        self.unqualified_cycles: List[Cycle] = []

    def verify_inputs(self, expected_sha_overrides: Optional[dict] = None) -> bool:
        with self.formal_manifest_file.open(encoding="utf-8") as f:
            formal = json.load(f)
        expected = formal.get("assembled_files_sha256", {})
        expected = {**expected, **(expected_sha_overrides or {})}
        files = [
            ("assembled/watchlist.json", self.assembled_dir / "watchlist.json", expected.get("watchlist.json")),
            ("assembled/tax_cache.json", self.assembled_dir / "tax_cache.json", expected.get("tax_cache.json")),
            ("assembled/pool_whitelist.json", self.assembled_dir / "pool_whitelist.json", expected.get("pool_whitelist.json")),
            ("assembled/pair_persistence.json", self.assembled_dir / "pair_persistence.json", expected.get("pair_persistence.json")),
            ("assembled/plan_config.json", self.assembled_dir / "plan_config.json", expected.get("plan_config.json")),
            ("assembled/manifest.json", self.assembled_dir / "manifest.json", None),
            ("FORMAL_INPUT_MANIFEST_T002_FINAL.json", self.formal_manifest_file, None),
        ]
        self.sha_verifications = []
        self.expected_sha_count = 0
        self.expected_sha_matches = 0
        all_ok = True
        for rel, path, expected_sha in files:
            actual = calculate_sha256(path)
            if expected_sha is not None:
                self.expected_sha_count += 1
                matched = actual == expected_sha
                self.expected_sha_matches += int(matched)
                all_ok = all_ok and matched
            else:
                matched = None
            self.source_files_sha256[rel] = actual
            self.sha_verifications.append({"file_rel_path": rel, "absolute_path": str(path),
                "actual_sha256_bytes": actual, "expected_sha256": expected_sha,
                "expected_hash_matched": matched, "hash_status": "MATCHED_EXPECTED" if matched is True else "MISMATCH" if matched is False else "RECORDED_NO_EXPECTED"})
        self.all_input_shas_matched = all_ok and self.expected_sha_count > 0
        return self.all_input_shas_matched

    def load_artifacts(self) -> None:
        for attr, name in (("watchlist_data", "watchlist.json"), ("tax_cache_data", "tax_cache.json"), ("plan_config_data", "plan_config.json")):
            with (self.assembled_dir / name).open(encoding="utf-8") as f:
                setattr(self, attr, json.load(f))
        with (self.assembled_dir / "pool_whitelist.json").open(encoding="utf-8") as f:
            self.pool_whitelist_set = {str(x).lower() for x in json.load(f)}

    def audit_pool_records(self, watchlist: dict, tax_cache: dict, *, now: float,
                           pool_whitelist: Optional[Set[str]] = None,
                           factory_policy: Optional[dict] = None, fee_policy: Optional[dict] = None,
                           fixture_context: bool = False,
                           trusted_policy_sha256s: Optional[Set[str]] = None) -> List[PoolAudit]:
        """Audit source records. Policy entries require explicit source-bound evidence."""
        pools = watchlist.get("pools", {})
        whitelist = pool_whitelist or set()
        factories = factory_policy or {}
        fees = fee_policy or {}
        results = []
        for raw_id, meta in pools.items():
            if meta.get("is_v3") or meta.get("is_v4"):
                continue
            pool = normalize_address(raw_id)
            t0 = normalize_address(meta.get("token0", ""))
            t1 = normalize_address(meta.get("token1", ""))
            raw_factory = meta.get("factory")
            factory = normalize_address(raw_factory) if isinstance(raw_factory, str) else None
            fee = meta.get("fee_bps")
            reasons = []
            in_whitelist = pool.lower() in whitelist
            if not in_whitelist:
                reasons.append("REJECT_NOT_IN_POOL_WHITELIST")
            factory_doc = load_verified_policy(factories, fixture_context=fixture_context,
                trusted_sha256s=trusted_policy_sha256s)
            fproof = factory_doc.get("factories", {}).get(factory) if factory_doc and factory else None
            factory_trusted = bool(isinstance(fproof, dict) and fproof.get("chain_id") == 4663
                and fproof.get("protocol") == "V2" and fproof.get("standard_factory") is True
                and fproof.get("abi") == "uniswap-v2-pair-v1")
            if not factory_trusted:
                reasons.append("REJECT_FACTORY_SOURCE_UNPROVEN")
            fee_doc = load_verified_policy(fees, fixture_context=fixture_context,
                trusted_sha256s=trusted_policy_sha256s)
            fee_proof = fee_doc.get("pools", {}).get(pool) if fee_doc else None
            fee_closed = bool(isinstance(fee_proof, dict) and fee_proof.get("chain_id") == 4663
                and fee_proof.get("factory") == factory and fee_proof.get("fee_model") == "constant-product-v2"
                and finite_fee(fee) and fee_proof.get("fee_bps") == fee)
            if not finite_fee(fee):
                reasons.append("REJECT_FEE_INVALID")
            elif not fee_closed:
                reasons.append("REJECT_FEE_SOURCE_UNPROVEN")
            tax_states = []
            tax_deficits = []
            for token in (t0, t1):
                key = f"{token}|V2_PAIR|{pool}"
                ok, why, entry = _validate_tax_evidence(tax_cache, key, now, self.tax_ttl_seconds)
                status = entry.get("status", "MISS") if entry else "MISS"
                deficit = entry.get("deficit_bps") if entry else None
                tax_states.append(status if ok else why.split(":", 1)[0])
                tax_deficits.append(deficit)
                if not ok:
                    reasons.append(f"REJECT_TAX_{0 if len(tax_states)==1 else 1}_{why.split(':',1)[0]}")
            row = PoolAudit(pool, t0, t1, factory, fee, in_whitelist, factory_trusted,
                fee_closed, tax_states[0], tax_deficits[0], tax_states[1], tax_deficits[1], not reasons, reasons)
            results.append(row)
        return results

    def audit_v2_pools(self, *, now: Optional[float] = None) -> None:
        timestamp = float(self.now_provider() if now is None else now)
        self.audited_pools = self.audit_pool_records(self.watchlist_data, self.tax_cache_data, now=timestamp,
            pool_whitelist=self.pool_whitelist_set, factory_policy=self.factory_policy, fee_policy=self.fee_policy,
            trusted_policy_sha256s=self.trusted_policy_sha256s)
        if not self.all_input_shas_matched:
            for p in self.audited_pools:
                p.rejection_reasons.append("REJECT_INPUT_SHA_UNVERIFIED")
                p.is_qualified = False
        self.qualified_pools = [p for p in self.audited_pools if p.is_qualified]
        self.rejected_pools = [p for p in self.audited_pools if not p.is_qualified]
        self.rejection_reason_counts = Counter(r for p in self.rejected_pools for r in p.rejection_reasons)

    def enumerate_3leg_cycles(self) -> None:
        quote = {normalize_address(k) for k in self.plan_config_data.get("quote_tokens", {})}
        self.qualified_cycles, self.unqualified_cycles = [], []
        def enumerate_from(rows, qualified):
            adj = defaultdict(dict)
            for p in rows:
                adj[p.token0][p.token1] = p.pool_id
                adj[p.token1][p.token0] = p.pool_id
            cycles = {}
            for a in adj:
                for b in adj[a]:
                    for c in adj[b]:
                        if c != a and a in adj.get(c, {}):
                            key = tuple(sorted((a,b,c)))
                            cycles[key] = [adj[key[0]][key[1]], adj[key[1]][key[2]], adj[key[2]][key[0]]]
            return [Cycle(f"CYCLE_{'QUAL' if qualified else 'GRAPH'}_{i+1}", list(k), v,
                next(iter(set(k)&quote), k[0]), qualified, [] if qualified else ["GRAPH_ONLY_NOT_ELIGIBLE_FOR_QUOTE"])
                for i,(k,v) in enumerate(sorted(cycles.items()))]
        self.qualified_cycles = enumerate_from(self.qualified_pools, True)
        self.unqualified_cycles = enumerate_from(self.audited_pools, False)

    def generate_prep_spec(self) -> dict:
        return {"target_node_endpoint":"ws://127.0.0.1:8548",
            "receiver_mode":"SINGLE_WS_INDEPENDENT_RECEIVER_NEWHEADS_AND_LOGS",
            "getter_mode":"PARALLEL_ASYNC_READONLY_EIP1898_GETTERS", "nice_priority":19,
            "governance_gate":"P4_READONLY_NO_SIGNER", "host_root_disk_warning_pct":80.0,
            "data_disk_warning_pct":85.0, "host_root_disk_stop_pct":85.0,
            "max_loop_lag_ms":500.0, "per_node_call_budget_rps":5,
            "canonical_state_mode":"CANONICAL_SAME_HASH_BLOCK_PARAM",
            "reorg_guardrail":"PARENT_HASH_CONTINUITY_CHECK_FAIL_CLOSED",
            "common_valid_window_required":True,
            "terminal_states_required":["CANDIDATE","REQUOTE_OK","REQUOTE_FAIL","UNSUPPORTED","DROPPED"],
            "unsupported_and_drop_counts_required":True,
            "gross_profit_convention":"MUTUALLY_EXCLUSIVE_QB_PLUS_1_REALIZED_CALLS_ONLY",
            "three_hop_contract_implemented":False,
            "qb_plus_1_requote_is_not_execution":True,
            "contract_fill_rate":"UNKNOWN", "node_schedule_status":"WAITING_FOR_BRAIN_P4_GATE_APPROVAL",
            "node_execution":"NOT_RUN"}

    def assemble_verdicts_and_metrics(self) -> dict:
        total = len(self.audited_pools)
        q = len(self.qualified_pools)
        cycles = len(self.qualified_cycles)
        graph_cycles = len(self.unqualified_cycles)
        tax_rej = sum(1 for p in self.rejected_pools for r in p.rejection_reasons if r.startswith("REJECT_TAX"))
        pool_degenerate = total < 30
        cycle_degenerate = cycles < 30
        market_verdict = "DEGENERATE_INPUT_COVERAGE" if q == 0 or cycles == 0 else "PENDING_OBSERVATION"
        statements = [
            f"输入摘要：expected SHA 匹配 {self.expected_sha_matches}/{self.expected_sha_count}；无 expected 的条目仅记录实际字节 SHA，不计为匹配。",
            f"标准 V2 来源资格：判据合格池数={q}、审计池数={total}、拒绝原因条目={sum(self.rejection_reason_counts.values())}；pool_sample={'DEGENERATE' if pool_degenerate else 'ELIGIBLE_FOR_REVIEW'}。",
            f"闭环计算：符合全部来源政策的 3 环={cycles}；原始图诊断环={graph_cycles}，图环只用于诊断、不代表可报价候选；cycle_sample={'DEGENERATE' if cycle_degenerate else 'ELIGIBLE_FOR_REVIEW'}。",
            "候选/h、gross/h、重新报价率和合约成交率=UNKNOWN；无法折算，原因是尚无共同有效实测观察窗口、真实报价终态及成交证据。",
            f"结论={market_verdict}；负向结果可接受且可能出现；资格计数为零时仅标输入覆盖 DEGENERATE，不据此证伪市场路线。",
            "三跳合同尚未实现；qb+1重新报价不等同链上成交，节点/RPC/官方 feed 均 NOT_RUN。",
        ]
        return {"verdicts":{"input_sha_verification":"PASS" if self.all_input_shas_matched else "FAIL_OR_UNVERIFIED",
            "pool_sample_status":"DEGENERATE" if pool_degenerate else "REVIEWABLE",
            "cycle_sample_status":"DEGENERATE" if cycle_degenerate else "REVIEWABLE",
            "market_route_verdict":market_verdict,
            "candidate_rate":"UNKNOWN","gross_per_hour":"UNKNOWN","requote_rate":"UNKNOWN","contract_fill_rate":"UNKNOWN"},
            "metrics":{"total_input_files":len(self.sha_verifications), "expected_sha_count":self.expected_sha_count,
                "matched_expected_shas":self.expected_sha_matches,
                "recorded_only_sha_count":sum(v["expected_sha_matched"] is None if "expected_sha_matched" in v else v["expected_hash_matched"] is None for v in self.sha_verifications),
                "total_v2_pools":total,"qualified_v2_pools":q,"rejected_v2_pools":len(self.rejected_pools),
                "pool_qualification_rate_pct":(100*q/total if total else None),
                "raw_graph_cycles_diagnostic_only":graph_cycles,"qualified_3leg_cycles":cycles,
                "observed_window_seconds":"UNKNOWN","candidates_per_hour":"UNKNOWN","gross_profit_per_hour":"UNKNOWN",
                "requote_rate":"UNKNOWN","contract_fill_rate":"UNKNOWN","tax_rejection_reason_count":tax_rej},
            "rejection_breakdown":dict(self.rejection_reason_counts),"statements":statements}

    def run_full_preparation(self) -> dict:
        self.verify_inputs(); self.load_artifacts(); self.audit_v2_pools(); self.enumerate_3leg_cycles()
        assessment=self.assemble_verdicts_and_metrics()
        policy={"policy_version":POLICY_VERSION,"tax_schema":TAX_CACHE_SCHEMA_VERSION,
            "tax_cache_canonical_json_sha256":canonical_json_sha256(self.tax_cache_data),
            "tax_ttl_seconds":self.tax_ttl_seconds,"tax_rule_version":1,
            "factory_policy_sha256":canonical_json_sha256(self.factory_policy),
            "fee_policy_sha256":canonical_json_sha256(self.fee_policy),
            "unsupported_without_evidence":"factory and pool fee source proof are required"}
        return {"task":"T010W-F forward sampling preparation","status":"OFFLINE_PREPARATION_READY",
            "timestamp_utc":utc_now_iso(),"source_files_sha256":self.source_files_sha256,
            "policy":policy,"sha_verifications":self.sha_verifications,"prep_spec":self.generate_prep_spec(),
            "assessment":assessment,"qualified_pools":[asdict(p) for p in self.qualified_pools],
            "rejected_pools":[asdict(p) for p in self.rejected_pools],
            "qualified_cycles":[asdict(c) for c in self.qualified_cycles],
            "graph_cycles_diagnostic_only":[asdict(c) for c in self.unqualified_cycles]}


def make_policy_wrapper(path_str: str) -> dict:
    raw = Path(path_str).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    doc = json.loads(raw)
    return {
        "source_path": path_str,
        "source_sha256": digest,
        "manifest_sha256": digest,
        "policy_version": doc.get("policy_version", POLICY_VERSION),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", default=DEFAULT_INPUT_DIR)
    parser.add_argument("--output-json")
    parser.add_argument("--factory-policy")
    parser.add_argument("--fee-policy")
    parser.add_argument("--trusted-policy-sha256", action="append", default=[])
    args = parser.parse_args()

    factory_policy = make_policy_wrapper(args.factory_policy) if args.factory_policy else None
    fee_policy = make_policy_wrapper(args.fee_policy) if args.fee_policy else None
    trusted_shas = set(args.trusted_policy_sha256) if args.trusted_policy_sha256 else None

    engine = W3LegSamplingPrepEngine(
        args.input_dir,
        factory_policy=factory_policy,
        fee_policy=fee_policy,
        trusted_policy_sha256s=trusted_shas,
    )
    result = engine.run_full_preparation()
    if args.output_json:
        path = Path(args.output_json)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        print(f"output={path}")
    else:
        print(json.dumps(result["assessment"], indent=2, ensure_ascii=False))
    return 0

if __name__=="__main__": raise SystemExit(main())
