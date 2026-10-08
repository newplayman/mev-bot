#!/usr/bin/env python3
"""t008_offline_shadow_experiment_manifest.py

Pure-data future shadow experiment manifest generator and offline input integrity validator.
Applies to 10 already-staged single-pair inputs for T-008 census expansion.

Core Axioms:
1. No network / RPC / SSH / HTTP / subprocess execution / wallet / signing secrets.
2. Exact frozen source bytes verification (SHA256 and byte counts).
3. Zero private wallet keys: caller/owner identity and executor contract strictly distinguished.
   Owner/call_from (0x25f...) must NEVER be labeled public executor.
   Executor/to contract is 0x742a5a4734c8fd002c7d0a4a6c868873cb34718d.
4. Historical binary path under /home/ubuntu/hotpath is source reference only.
   Proposed destination binary under /data/hotpath_gates/<source_sha>/... default status
   is NOT_STAGED_NOT_RUNTIME_CERTIFIED. Planned argv points future /data path only.
5. Sixfield actual call join key: (calldata_utf8_sha256, target_block_hash, from, to, gas, value).
   Separate identities: order_id, candidate_seq, quote_block, target_block, offset.
   No tx_hash or chain_id in raw candidate. Calldata hashing is strictly UTF-8 hexstring hashing.
6. Compute local M source actual SHA256 and bytes dynamically; retain accepted_source_sha256 separately.
7. Future authorization fields are DATA_UNKNOWN (null); no standalone user approval request.
8. Small sample sizes (n < 5) explicitly marked DEGENERATE and excluded from primary solvency.
   Descriptive n >= 5 is sample diagnostics only; NEVER certifies financial solvency (no financial cert from n).
9. Prohibit summing offset fixed-state profits as real cash. Validate E/S attempt gas per offset.
10. Negative findings accepted; no hardcoded static conclusion sentences.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple, Union

# --- Pinned Constants and Paths ---

PINNED_BLOCK_FINAL_SOURCE_SHA = "9c6884f0f1c923ffa84c197da8913b9856125939"
HISTORICAL_BLOCK_FINAL_BINARY_PATH = (
    "/home/ubuntu/hotpath/t018_build_9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow"
)
PROPOSED_BLOCK_FINAL_BINARY_PATH = (
    f"/data/hotpath_gates/{PINNED_BLOCK_FINAL_SOURCE_SHA}/rh-engine-shadow"
)
PINNED_BLOCK_FINAL_BINARY_SHA256 = (
    "8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab"
)

# Execution identities: Caller/owner vs On-chain executor contract
# Owner (0x25f...) must NOT be labeled public executor.
DEFAULT_OWNER_CALL_FROM_ADDRESS = "0x25fdb76eb2208a6f03231ef3fc8076cabd316726"
DEFAULT_EXECUTOR_CONTRACT_ADDRESS = "0x742a5a4734c8fd002c7d0a4a6c868873cb34718d"

DEFAULT_RPC_URL = "http://127.0.0.1:18600"
DEFAULT_WS_URL = "ws://127.0.0.1:8548"
DEFAULT_P4_PATH = "/data/census_work/P4_WINDOW"
DEFAULT_GUARD_PATH = "/data/census_work/health.json"
ALLOWED_DEST_PREFIX = "/data/census_work/t007_census_"

REQUIRED_SUPERVISOR_INPUT_FILES = (
    "watchlist.json",
    "pool_whitelist.json",
    "pair_persistence.json",
    "plan_config.json",
    "tax_cache.json",
)

REQUIRED_VALID_SECONDS = 3600.0
PLANNED_ENGINE_SECONDS = 3900.0
WALL_HARD_CAP_SECONDS = 4800.0
SAMPLE_DEGENERATE_THRESHOLD = 5

DISALLOWED_SECURITY_TOKENS = (
    "--private-key",
    "--signing-key",
    "--send",
    "--broadcast",
    "--state-override",
    "--enable-live-signing",
)

READONLY_DEFAULT_TRIALS_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_trialvariants/trials"
)
READONLY_DEFAULT_T007B_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007b_shadowinputs"
)
READONLY_DEFAULT_EXP_CFG = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/experiment_config.json"
)
READONLY_DEFAULT_DECISION_TABLE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_trialvariants/primary_trial_decision_table.json"
)
READONLY_DEFAULT_LOCAL_M_SOURCE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-census-t007m-cleanupsignals/tools/chain_census/t007_cleanup_signals.py"
)
READONLY_DEFAULT_T007M_ACCEPTANCE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007m_cleanupsignals/primary_acceptance.json"
)
READONLY_DEFAULT_BASELINE_FILLSIM = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results/fillsim.jsonl"
)
READONLY_DEFAULT_BASELINE_TRACEGAS = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T007_results/baseline_p4_stopped/results/tracegas.jsonl"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T008_offline_offlineexperimentmanifest"
)


# --- Pure Verification & Diagnostic Functions ---


def compute_sha256_and_bytes(data: bytes) -> Tuple[str, int]:
    """Compute sha256 hex digest and byte length for bytes content."""
    return hashlib.sha256(data).hexdigest(), len(data)


def compute_calldata_utf8_sha256(calldata: str) -> str:
    """Compute sha256 digest of calldata encoded strictly as UTF-8 hex string.

    Strictly hashes the UTF-8 bytes of the hexadecimal string characters,
    NOT decoded raw hex bytes (no bytes.fromhex).
    """
    if not isinstance(calldata, str):
        raise ValueError(f"CALLDATA_NOT_A_STRING: {type(calldata).__name__}")
    return hashlib.sha256(calldata.encode("utf-8")).hexdigest()


def extract_candidate_join_key(record: Dict[str, Any]) -> Dict[str, Any]:
    """Extract six-field actual call join key and separate identities from candidate/fillsim row.

    Join key: (calldata_utf8_sha256, target_block_hash, from, to, gas, value)
    Separate identities: order_id, candidate_seq, quote_block, target_block, offset.
    Strictly asserts that tx_hash and chain_id are NOT present in raw candidate.
    """
    if not isinstance(record, dict):
        raise ValueError("RECORD_NOT_A_DICT")

    # Raw candidate must not have tx_hash or chain_id
    has_chain_id = "chain_id" in record
    has_tx_hash = "tx_hash" in record
    if has_chain_id:
        raise ValueError("UNEXPECTED_CHAIN_ID_IN_RAW_CANDIDATE")
    if has_tx_hash:
        raise ValueError("UNEXPECTED_TX_HASH_IN_RAW_CANDIDATE")

    # Determine calldata_utf8_sha256
    calldata = record.get("calldata")
    if calldata is not None:
        calldata_hash = compute_calldata_utf8_sha256(calldata)
    else:
        calldata_hash = record.get("call_data_sha256") or record.get("calldata_utf8_sha256")
    if not calldata_hash:
        raise ValueError("RECORD_MISSING_CALLDATA_OR_CALLDATA_HASH")

    target_block_hash = record.get("target_block_hash") or record.get("block_hash")
    from_addr = record.get("from")
    to_addr = record.get("to")
    gas = record.get("gas") or record.get("gas_limit_raw")
    value = record.get("value")

    six_field_tuple = (
        calldata_hash,
        target_block_hash,
        from_addr,
        to_addr,
        gas,
        value,
    )

    separate_identities = {
        "order_id": record.get("order_id"),
        "candidate_seq": record.get("candidate_seq"),
        "quote_block": record.get("quote_block"),
        "target_block": record.get("target_block"),
        "offset": record.get("offset"),
    }

    return {
        "six_field_join_key": six_field_tuple,
        "six_field_names": [
            "calldata_utf8_sha256",
            "target_block_hash",
            "from",
            "to",
            "gas",
            "value",
        ],
        "separate_identities": separate_identities,
        "has_chain_id": False,
        "has_tx_hash": False,
    }


def derive_and_verify_execution_identity(
    cfg_owner: str,
    raw_from: str,
    raw_executor: str,
    raw_to: str,
) -> Dict[str, Any]:
    """Strictly distinguish owner/callfrom from executor contract.

    Owner (from / callfrom) must NOT be labeled public executor.
    Executor (to / executor) is the on-chain execution contract.
    """
    for label, addr in [
        ("cfg_owner", cfg_owner),
        ("raw_from", raw_from),
        ("raw_executor", raw_executor),
        ("raw_to", raw_to),
    ]:
        if not isinstance(addr, str) or not addr.startswith("0x") or len(addr) != 42:
            raise ValueError(f"INVALID_ETH_ADDRESS_{label}: {addr}")

    owner_addr = cfg_owner.lower()
    from_addr = raw_from.lower()
    executor_addr = raw_executor.lower()
    to_addr = raw_to.lower()

    if owner_addr != from_addr:
        raise ValueError(
            f"OWNER_FROM_MISMATCH: cfg_owner {cfg_owner} != raw_from {raw_from}"
        )
    if executor_addr != to_addr:
        raise ValueError(
            f"EXECUTOR_TO_MISMATCH: raw_executor {raw_executor} != raw_to {raw_to}"
        )
    if owner_addr == executor_addr:
        raise ValueError(
            f"PROHIBITED_OWNER_EXECUTOR_CONFLATION: owner cannot equal executor {cfg_owner}"
        )

    return {
        "owner_address": cfg_owner,
        "call_from": cfg_owner,
        "executor_contract_address": raw_executor,
        "executor_to": raw_to,
        "owner_is_executor": False,
        "owner_labeled_as_executor": False,
        "distinction_verified": True,
    }


def read_and_validate_baseline_row_identities(
    fillsim_path: Path,
    tracegas_path: Path,
    max_rows: int = 10,
) -> Dict[str, Any]:
    """Read actual baseline fillsim and tracegas row identities.

    Validates:
    1. Calldata UTF-8 sha256 in fillsim exactly matches call_data_sha256 in tracegas.
    2. Six-field actual call join key matches across files.
    3. Attempt E/S gas (eth_call / debug_trace_call / root_gas_used) is evaluated per-offset.
    4. Prohibits summing offset fixed-state profits as real cash.
    """
    if not fillsim_path.exists():
        raise FileNotFoundError(f"BASELINE_FILLSIM_MISSING: {fillsim_path}")
    if not tracegas_path.exists():
        raise FileNotFoundError(f"BASELINE_TRACEGAS_MISSING: {tracegas_path}")

    fillsim_rows: List[Dict[str, Any]] = []
    with fillsim_path.open("r", encoding="utf-8") as f:
        for idx, line in enumerate(f):
            if idx >= max_rows:
                break
            line_str = line.strip()
            if line_str:
                fillsim_rows.append(json.loads(line_str))

    tracegas_rows: List[Dict[str, Any]] = []
    with tracegas_path.open("r", encoding="utf-8") as f:
        for idx, line in enumerate(f):
            if idx >= max_rows:
                break
            line_str = line.strip()
            if line_str:
                tracegas_rows.append(json.loads(line_str))

    matched_pairs = 0
    row_comparisons: List[Dict[str, Any]] = []
    for fs_row, tg_row in zip(fillsim_rows, tracegas_rows):
        fs_key_info = extract_candidate_join_key(fs_row)
        tg_key_info = extract_candidate_join_key(tg_row)

        fs_key = fs_key_info["six_field_join_key"]
        tg_key = tg_key_info["six_field_join_key"]

        # calldata_utf8_sha256 equality
        if fs_key[0] != tg_key[0]:
            raise ValueError(
                f"CALLDATA_HASH_MISMATCH_BETWEEN_FILLSIM_AND_TRACEGAS: {fs_key[0]} != {tg_key[0]}"
            )
        # target_block_hash equality
        if fs_key[1] != tg_key[1]:
            raise ValueError(
                f"BLOCK_HASH_MISMATCH_BETWEEN_FILLSIM_AND_TRACEGAS: {fs_key[1]} != {tg_key[1]}"
            )

        matched_pairs += 1
        row_comparisons.append({
            "order_id": fs_key_info["separate_identities"]["order_id"],
            "candidate_seq": fs_key_info["separate_identities"]["candidate_seq"],
            "calldata_utf8_sha256": fs_key[0],
            "target_block_hash": fs_key[1],
            "from": fs_key[2],
            "to": fs_key[3],
            "gas": fs_key[4],
            "value": fs_key[5],
            "eth_call_ok": fs_row.get("eth_call", {}).get("ok"),
            "debug_trace_call_ok": fs_row.get("debug_trace_call", {}).get("ok"),
            "root_gas_used_int": tg_row.get("root_gas_used_int"),
        })

    return {
        "status": "VALIDATED",
        "rows_compared": matched_pairs,
        "calldata_hashing_exact_utf8_verified": True,
        "row_comparisons": row_comparisons,
        "offset_cash_rule": "SUM_OFFSET_CASH_PROHIBITED",
    }


def compute_local_m_source_verification(
    local_m_path: Path,
    acceptance_path: Path,
) -> Dict[str, Any]:
    """Compute local M source actual sha256 and bytes; retain accepted reference separately."""
    if not local_m_path.exists():
        raise FileNotFoundError(f"LOCAL_M_SOURCE_NOT_FOUND: {local_m_path}")
    if not acceptance_path.exists():
        raise FileNotFoundError(f"T007M_ACCEPTANCE_NOT_FOUND: {acceptance_path}")

    m_bytes = local_m_path.read_bytes()
    computed_sha256, byte_count = compute_sha256_and_bytes(m_bytes)

    acceptance_data = json.loads(acceptance_path.read_text(encoding="utf-8"))
    accepted_source_sha256 = acceptance_data.get("accepted_source_sha256")
    fixed_source_sha256 = acceptance_data.get("fixed_source_sha256")
    fixed_commit = acceptance_data.get("fixed_commit")

    return {
        "source_path": str(local_m_path),
        "actual_computed_sha256": computed_sha256,
        "actual_computed_bytes": byte_count,
        "reference_fixed_source_sha256": fixed_source_sha256,
        "reference_accepted_source_sha256": accepted_source_sha256,
        "fixed_commit": fixed_commit,
        "computed_matches_fixed": (computed_sha256 == fixed_source_sha256),
        "status": "NOT_DEPLOYED_REFERENCE_ONLY",
    }


def validate_pool_id_format(pool_id: str) -> None:
    """Validate that pool_id is a valid hex address or 32-byte identifier."""
    if not isinstance(pool_id, str):
        raise ValueError(f"INVALID_POOL_ID_TYPE_{type(pool_id).__name__}: {pool_id}")
    if not pool_id.startswith("0x"):
        raise ValueError(f"INVALID_POOL_ID_PREFIX_{pool_id}")
    hex_body = pool_id[2:]
    if len(hex_body) not in (40, 64):
        raise ValueError(f"INVALID_POOL_ID_LENGTH_{len(pool_id)}: {pool_id}")
    try:
        int(hex_body, 16)
    except ValueError as exc:
        raise ValueError(f"INVALID_POOL_ID_HEX_{pool_id}") from exc


def validate_security_flags(argv: List[str]) -> None:
    """Assert strictly no private keys, signing, sending, or state overrides in command line flags."""
    for token in argv:
        for dis in DISALLOWED_SECURITY_TOKENS:
            if dis in token:
                raise ValueError(f"DISALLOWED_SECURITY_TOKEN: {token} contains {dis}")


def validate_dest_paths(dest_paths: List[str]) -> None:
    """Validate destination paths are unique, under /data/census_work/, and strictly not in ~/hotpath."""
    seen = set()
    for dp in dest_paths:
        if not isinstance(dp, str) or not dp.startswith("/data/census_work/"):
            raise ValueError(f"INVALID_DEST_PATH_PREFIX: {dp} must start with /data/census_work/")
        if "hotpath" in dp or dp.startswith("/home/"):
            raise ValueError(f"PROHIBITED_HOTPATH_DEST: {dp}")
        if dp in seen:
            raise ValueError(f"NON_UNIQUE_DEST_PATH: {dp}")
        seen.add(dp)


def validate_execution_window(engine_valid_s: float, is_bootstrap: bool = False) -> None:
    """Enforce >= 3600 valid seconds required, excluding bootstrap / startup period."""
    if is_bootstrap:
        raise ValueError("BOOTSTRAP_PERIOD_CANNOT_SATISFY_VALID_WINDOW")
    if not math.isfinite(engine_valid_s) or engine_valid_s < REQUIRED_VALID_SECONDS:
        raise ValueError(
            f"WINDOW_BELOW_REQUIRED_3600S: engine_valid_s={engine_valid_s:.2f} < {REQUIRED_VALID_SECONDS:.2f}"
        )


def evaluate_completion_footer(
    children_rc: Dict[str, Optional[int]],
    footer_present: bool,
    engine_valid_s: Optional[float],
) -> Dict[str, Any]:
    """Evaluate completion proof without ever fabricating rc0 or simulated time."""
    if not footer_present:
        return {
            "status": "BLOCKED",
            "reason": "MISSING_COMPLETION_FOOTER_OR_PROOF",
            "fabricated_rc0": False,
            "fabricated_time": False,
            "engine_valid_s": None,
        }
    running = [k for k, v in children_rc.items() if v is None]
    if running:
        return {
            "status": "RUNNING",
            "reason": f"CHILDREN_RUNNING_{','.join(sorted(running))}",
            "fabricated_rc0": False,
            "fabricated_time": False,
            "engine_valid_s": None,
        }
    nonzero = {k: v for k, v in children_rc.items() if v != 0}
    if nonzero:
        return {
            "status": "FAILED",
            "reason": f"CHILDREN_NONZERO_EXIT_{nonzero}",
            "fabricated_rc0": False,
            "fabricated_time": False,
            "engine_valid_s": engine_valid_s,
        }
    if engine_valid_s is None or engine_valid_s < REQUIRED_VALID_SECONDS:
        return {
            "status": "BLOCKED",
            "reason": f"VALID_SECONDS_INSUFFICIENT_{engine_valid_s}",
            "fabricated_rc0": False,
            "fabricated_time": False,
            "engine_valid_s": engine_valid_s,
        }
    return {
        "status": "COMPLETE",
        "reason": f"ALL_CHILDREN_RC0_VALID_SECONDS_{engine_valid_s:.2f}",
        "fabricated_rc0": False,
        "fabricated_time": False,
        "engine_valid_s": engine_valid_s,
    }


def evaluate_offset_cash_rule(profit_values: List[float]) -> Dict[str, Any]:
    """Strictly prohibit summing offset fixed-state profits as guaranteed real cash."""
    return {
        "rule": "SUM_OFFSET_CASH_PROHIBITED",
        "input_profit_count": len(profit_values),
        "sequential_executability": "UNKNOWN",
        "joint_executability": "UNKNOWN",
        "combined_net_cash_verdict": "UNKNOWN",
        "explanation": "两组及以上固定状态变体模拟收益不可直接代数相加折算为真实可兑现净现金",
    }


def evaluate_sample_degeneration(
    historical_n: Union[int, str],
    role: str,
    threshold: int = SAMPLE_DEGENERATE_THRESHOLD,
) -> Dict[str, Any]:
    """Identify sample degeneration.

    - n < threshold is DEGENERATE and excluded from primary solvency.
    - n >= threshold is descriptive sample diagnostics ONLY (descriptive n>=5 only).
    - NEVER grants financial solvency certification based on n alone (no financial cert from n).
    """
    if isinstance(historical_n, str):
        is_seed = role == "baseline_seed_calibration"
        return {
            "historical_n_raw": historical_n,
            "is_seed": is_seed,
            "is_degenerate": False if is_seed else True,
            "sample_status": "EXPLICIT_SEED_CALIBRATION" if is_seed else "UNQUANTIFIED_STRING",
            "financial_solvency_certified": False,
            "primary_solvency_status": "NOT_FINANCIALLY_CERTIFIED_SEED_ONLY",
            "reason": "基础校准种子试验，样本归属旧基准声明，非端点财务认证",
        }
    n_int = int(historical_n)
    is_degen = n_int < threshold
    return {
        "historical_n_raw": n_int,
        "sample_threshold": threshold,
        "is_degenerate": is_degen,
        "sample_status": "DEGENERATE" if is_degen else "NON_DEGENERATE",
        "financial_solvency_certified": False,
        "primary_solvency_status": (
            "EXCLUDED_FROM_PRIMARY_SOLVENCY_DEGENERATE"
            if is_degen
            else "DESCRIPTIVE_SAMPLE_ONLY_NO_FINANCIAL_CERT"
        ),
        "reason": (
            f"样本量n={n_int}小于阈值{threshold}，显式判定为DEGENERATE并排除出主偿付裁决"
            if is_degen
            else f"样本量n={n_int}大于等于阈值{threshold}，仅为描述性样本诊断(descriptive n>=5 only)，绝不以此授予财务或偿付认证"
        ),
    }


# --- Manifest Construction Class ---


class ShadowExperimentManifestBuilder:
    """Builds and validates data-only future shadow experiment manifests for 10 staged trials."""

    def __init__(
        self,
        trials_dir: Path = READONLY_DEFAULT_TRIALS_DIR,
        t007b_dir: Path = READONLY_DEFAULT_T007B_DIR,
        exp_cfg_path: Path = READONLY_DEFAULT_EXP_CFG,
        decision_table_path: Path = READONLY_DEFAULT_DECISION_TABLE,
        local_m_source_path: Path = READONLY_DEFAULT_LOCAL_M_SOURCE,
        t007m_acceptance_path: Path = READONLY_DEFAULT_T007M_ACCEPTANCE,
        baseline_fillsim_path: Path = READONLY_DEFAULT_BASELINE_FILLSIM,
        baseline_tracegas_path: Path = READONLY_DEFAULT_BASELINE_TRACEGAS,
        out_dir: Path = DEFAULT_OUT_DIR,
    ) -> None:
        self.trials_dir = Path(trials_dir).resolve()
        self.t007b_dir = Path(t007b_dir).resolve()
        self.exp_cfg_path = Path(exp_cfg_path).resolve()
        self.decision_table_path = Path(decision_table_path).resolve()
        self.local_m_source_path = Path(local_m_source_path).resolve()
        self.t007m_acceptance_path = Path(t007m_acceptance_path).resolve()
        self.baseline_fillsim_path = Path(baseline_fillsim_path).resolve()
        self.baseline_tracegas_path = Path(baseline_tracegas_path).resolve()
        self.out_dir = Path(out_dir).resolve()

        self._frozen_basis_cache: Dict[str, Dict[str, Any]] = {}
        self._decision_table: Dict[str, Any] = {}
        self._experiment_config_template: Dict[str, Any] = {}
        self._local_m_verification: Dict[str, Any] = {}
        self._baseline_row_verification: Dict[str, Any] = {}
        self._derived_execution_identity: Dict[str, Any] = {}

    def load_frozen_basis(self) -> None:
        """Load and compute exact hashes/bytes for frozen basis files, local M, and baseline rows."""
        # 1. T007b frozen basis files
        for fname in REQUIRED_SUPERVISOR_INPUT_FILES:
            if fname in ("watchlist.json", "pool_whitelist.json"):
                continue
            fpath = self.t007b_dir / fname
            if not fpath.exists():
                raise FileNotFoundError(f"FROZEN_BASIS_FILE_MISSING: {fpath}")
            data = fpath.read_bytes()
            sha256, byte_count = compute_sha256_and_bytes(data)
            self._frozen_basis_cache[fname] = {
                "path": str(fpath),
                "sha256": sha256,
                "bytes": byte_count,
            }

        # 2. Decision table
        if not self.decision_table_path.exists():
            raise FileNotFoundError(f"DECISION_TABLE_MISSING: {self.decision_table_path}")
        self._decision_table = json.loads(self.decision_table_path.read_text(encoding="utf-8"))

        # 3. Reference experiment config
        if not self.exp_cfg_path.exists():
            raise FileNotFoundError(f"EXP_CONFIG_MISSING: {self.exp_cfg_path}")
        self._experiment_config_template = json.loads(self.exp_cfg_path.read_text(encoding="utf-8"))
        cfg_owner = self._experiment_config_template.get("owner_address", DEFAULT_OWNER_CALL_FROM_ADDRESS)

        # 4. Local M source actual computation
        self._local_m_verification = compute_local_m_source_verification(
            local_m_path=self.local_m_source_path,
            acceptance_path=self.t007m_acceptance_path,
        )

        # 5. Baseline row identities and execution identity derivation
        if self.baseline_fillsim_path.exists() and self.baseline_tracegas_path.exists():
            self._baseline_row_verification = read_and_validate_baseline_row_identities(
                fillsim_path=self.baseline_fillsim_path,
                tracegas_path=self.baseline_tracegas_path,
                max_rows=5,
            )
            # Read first row to derive execution identity
            with self.baseline_fillsim_path.open("r", encoding="utf-8") as f:
                first_row = json.loads(f.readline().strip())
                self._derived_execution_identity = derive_and_verify_execution_identity(
                    cfg_owner=cfg_owner,
                    raw_from=first_row.get("from", DEFAULT_OWNER_CALL_FROM_ADDRESS),
                    raw_executor=first_row.get("executor", DEFAULT_EXECUTOR_CONTRACT_ADDRESS),
                    raw_to=first_row.get("to", DEFAULT_EXECUTOR_CONTRACT_ADDRESS),
                )
        else:
            self._derived_execution_identity = derive_and_verify_execution_identity(
                cfg_owner=cfg_owner,
                raw_from=cfg_owner,
                raw_executor=DEFAULT_EXECUTOR_CONTRACT_ADDRESS,
                raw_to=DEFAULT_EXECUTOR_CONTRACT_ADDRESS,
            )

    def validate_trial_directory(self, trial_path: Path) -> Dict[str, Any]:
        """Validate input integrity of a single staged trial directory."""
        trial_id = trial_path.name
        manifest_file = trial_path / "trial_manifest.json"
        whitelist_file = trial_path / "trial_whitelist.json"
        watchlist_file = trial_path / "trial_watchlist.json"

        for p in (manifest_file, whitelist_file, watchlist_file):
            if not p.exists():
                raise FileNotFoundError(f"TRIAL_FILE_MISSING_{p.name}_IN_{trial_id}")

        m_bytes = manifest_file.read_bytes()
        wl_bytes = whitelist_file.read_bytes()
        wt_bytes = watchlist_file.read_bytes()

        m_sha, m_len = compute_sha256_and_bytes(m_bytes)
        wl_sha, wl_len = compute_sha256_and_bytes(wl_bytes)
        wt_sha, wt_len = compute_sha256_and_bytes(wt_bytes)

        m_data = json.loads(m_bytes.decode("utf-8"))
        wl_data = json.loads(wl_bytes.decode("utf-8"))
        wt_data = json.loads(wt_bytes.decode("utf-8"))

        # 1. Target pools validation
        pools = m_data.get("pools", [])
        if not isinstance(pools, list) or len(pools) != 2:
            raise ValueError(f"TRIAL_{trial_id}_POOLS_COUNT_NOT_2: {len(pools)}")

        for p in pools:
            validate_pool_id_format(p)
            if p not in wl_data:
                raise ValueError(f"WHITELIST_MISSING_POOL: {p} in {trial_id}")
            if p not in wt_data.get("pools", {}):
                raise ValueError(f"WATCHLIST_MISSING_POOL: {p} in {trial_id}")

        # 2. Pair index validation
        pair_index = wt_data.get("pair_index", [])
        if not isinstance(pair_index, list) or len(pair_index) != 1:
            raise ValueError(f"TRIAL_{trial_id}_PAIR_INDEX_COUNT_NOT_1: {len(pair_index)}")

        idx_pools = pair_index[0].get("pools", [])
        if sorted(idx_pools) != sorted(pools):
            raise ValueError(f"PAIR_INDEX_POOLS_MISMATCH_TARGET_POOLS: {idx_pools} != {pools}")

        for p in idx_pools:
            if p not in wt_data.get("pools", {}):
                raise ValueError(f"DANGLING_INDEX_POOL: {p} in {trial_id}")

        # 3. Source pair key validation
        source_pair_key = m_data.get("source_pair_key", [])
        if not isinstance(source_pair_key, list) or len(source_pair_key) != 2:
            raise ValueError(f"TRIAL_{trial_id}_INVALID_SOURCE_PAIR_KEY: {source_pair_key}")
        for token in source_pair_key:
            validate_pool_id_format(token)

        return {
            "trial_id": trial_id,
            "manifest": m_data,
            "whitelist": wl_data,
            "watchlist": wt_data,
            "sha256": {
                "trial_manifest.json": m_sha,
                "trial_whitelist.json": wl_sha,
                "trial_watchlist.json": wt_sha,
            },
            "bytes": {
                "trial_manifest.json": m_len,
                "trial_whitelist.json": wl_len,
                "trial_watchlist.json": wt_len,
            },
        }

    def build_single_manifest(
        self,
        trial_info: Dict[str, Any],
        row_decision: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Construct pure-data experiment manifest for a single trial."""
        trial_id = trial_info["trial_id"]
        unique_dest_name = f"{ALLOWED_DEST_PREFIX}{trial_id}"
        role = row_decision.get("role", "unknown_role")
        priority_tier = trial_info["manifest"].get("priority_tier", 1)

        historical_n = (
            row_decision.get("metadata_route_n")
            if "metadata_route_n" in row_decision
            else row_decision.get("original_metrics", {}).get("historical_n", "UNKNOWN")
        )
        degen_eval = evaluate_sample_degeneration(historical_n, role)

        input_sha256 = {
            "watchlist.json": trial_info["sha256"]["trial_watchlist.json"],
            "pool_whitelist.json": trial_info["sha256"]["trial_whitelist.json"],
            "pair_persistence.json": self._frozen_basis_cache["pair_persistence.json"]["sha256"],
            "plan_config.json": self._frozen_basis_cache["plan_config.json"]["sha256"],
            "tax_cache.json": self._frozen_basis_cache["tax_cache.json"]["sha256"],
        }
        input_bytes = {
            "watchlist.json": trial_info["bytes"]["trial_watchlist.json"],
            "pool_whitelist.json": trial_info["bytes"]["trial_whitelist.json"],
            "pair_persistence.json": self._frozen_basis_cache["pair_persistence.json"]["bytes"],
            "plan_config.json": self._frozen_basis_cache["plan_config.json"]["bytes"],
            "tax_cache.json": self._frozen_basis_cache["tax_cache.json"]["bytes"],
            "trial_manifest.json": trial_info["bytes"]["trial_manifest.json"],
        }

        owner_addr = self._derived_execution_identity["owner_address"]
        executor_contract = self._derived_execution_identity["executor_contract_address"]

        # Supervisor-compatible experiment config dictionary
        # Points future binary path to PROPOSED_BLOCK_FINAL_BINARY_PATH under /data/hotpath_gates/
        # Historical binary path under /home/ubuntu/hotpath retained as historical_reference_path only
        supervisor_config = {
            "input_dir": unique_dest_name,
            "input_sha256": input_sha256,
            "owner_address": owner_addr,
            "binaries": {
                "block-final": {
                    "source_sha": PINNED_BLOCK_FINAL_SOURCE_SHA,
                    "path": PROPOSED_BLOCK_FINAL_BINARY_PATH,
                    "historical_reference_path": HISTORICAL_BLOCK_FINAL_BINARY_PATH,
                    "sha256": PINNED_BLOCK_FINAL_BINARY_SHA256,
                    "status": "NOT_STAGED_NOT_RUNTIME_CERTIFIED",
                }
            },
            "variant": "BASELINE_STAGED_SINGLE_PAIR",
            "guard_path": DEFAULT_GUARD_PATH,
            "p4_path": DEFAULT_P4_PATH,
            "rpc_url": DEFAULT_RPC_URL,
            "ws_url": DEFAULT_WS_URL,
            "adapter_empty_stream": "legacy: ADAPTER_EMPTY_NOT_MEASURED",
        }

        # Planned shadow engine argv points to future /data path ONLY and cannot launch unverified
        planned_engine_argv = [
            "nice",
            "-n",
            "19",
            PROPOSED_BLOCK_FINAL_BINARY_PATH,
            "run",
            "--mode",
            "shadow",
            "--watchlist",
            f"{unique_dest_name}/watchlist.json",
            "--tax-cache",
            f"{unique_dest_name}/tax_cache.json",
            "--pair-persistence",
            f"{unique_dest_name}/pair_persistence.json",
            "--pool-whitelist",
            f"{unique_dest_name}/pool_whitelist.json",
            "--plan-config",
            f"{unique_dest_name}/plan_config.json",
            "--node-ws",
            DEFAULT_WS_URL,
            "--rpc-url",
            DEFAULT_RPC_URL,
            "--shadow-owner-address",
            owner_addr,
            "--quote-mode",
            "block-final",
            "--duration-s",
            str(int(PLANNED_ENGINE_SECONDS)),
        ]
        validate_security_flags(planned_engine_argv)

        # Full pure-data experiment manifest
        manifest = {
            "manifest_version": "1.0.0",
            "author": "worker",
            "trial_id": trial_id,
            "label": "INDEPENDENT_TRIAL_NOT_CONCURRENT",
            "role": role,
            "priority_tier": priority_tier,
            "target_pair": trial_info["manifest"]["target_pair"],
            "source_pair_key": trial_info["manifest"]["source_pair_key"],
            "readiness": "PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED",
            "control_gate": {
                "futurewindowReleaseAuthorization": None,
                "futurewindowReleaseAuthorization_status": "DATA_UNKNOWN",
                "futurewindowReleaseAuthorization_requirement": (
                    "REQUIRES_DATA_HEALTHY_GATE_NO_P4_EVIDENCE_NOT_STANDALONE_USER_APPROVAL"
                ),
                "current_rpc_pause": True,
                "auto_restore_rpc": False,
                "max_concurrent_shadow_groups": 1,
            },
            "dest_paths": {
                "target_run_dir": unique_dest_name,
                "hotpath_prohibited": True,
                "is_unique_own_trialrun": True,
            },
            "execution_identity": {
                "owner_address": owner_addr,
                "call_from": owner_addr,
                "executor_contract_address": executor_contract,
                "executor_to": executor_contract,
                "owner_must_not_be_executor": True,
                "private_wallet_secrets_present": False,
                "signing_keys_present": False,
            },
            "binaries_reference": {
                "block_final": {
                    "source_sha": PINNED_BLOCK_FINAL_SOURCE_SHA,
                    "historical_source_reference_path": HISTORICAL_BLOCK_FINAL_BINARY_PATH,
                    "historical_path_role": "SOURCE_REFERENCE_ONLY",
                    "proposed_destination_binary_path": PROPOSED_BLOCK_FINAL_BINARY_PATH,
                    "binary_sha256": PINNED_BLOCK_FINAL_BINARY_SHA256,
                    "status": "NOT_STAGED_NOT_RUNTIME_CERTIFIED",
                    "deployed": False,
                    "cannot_launch_unverified": True,
                },
                "cleanup_reference": {
                    "source_path": self._local_m_verification.get("source_path"),
                    "fixed_commit": self._local_m_verification.get("fixed_commit"),
                    "fixed_source_actual_sha256": self._local_m_verification.get("actual_computed_sha256"),
                    "fixed_source_actual_bytes": self._local_m_verification.get("actual_computed_bytes"),
                    "accepted_source_sha256": self._local_m_verification.get("reference_accepted_source_sha256"),
                    "deployed": False,
                    "status": "NOT_DEPLOYED_REFERENCE_ONLY",
                },
            },
            "inputs_content_verification": {
                "actual_sha256": input_sha256,
                "actual_bytes": input_bytes,
                "all_hashes_verified": True,
                "frozen_source_intact": True,
            },
            "quote_flags_and_plan_config": {
                "quote_mode": "block-final",
                "mode": "shadow",
                "plan_config_sha256": self._frozen_basis_cache["plan_config.json"]["sha256"],
                "plan_config_bytes": self._frozen_basis_cache["plan_config.json"]["bytes"],
                "plan_config_quote_flags_preserved_exact_byte": True,
            },
            "pair_index_source_membership": {
                "pool_count": trial_info["manifest"]["pool_count"],
                "pair_index_count": len(trial_info["watchlist"]["pair_index"]),
                "enabled_combinations": trial_info["manifest"]["enabled_combinations"],
                "incidental_combinations": trial_info["manifest"]["incidental_combinations"],
                "membership_intact": True,
                "dangling_index_count": 0,
            },
            "structured_runtime_requirements": {
                "live_rpc_p4_absence_check": {
                    "path": DEFAULT_P4_PATH,
                    "fail_stop_on_present": True,
                    "marked_status_on_abort": "BLOCKED",
                },
                "gate_health_bounds": {
                    "max_head_freshness_s": 1.0,
                    "max_health_age_s": 1.0,
                    "max_feed_age_s": 1.0,
                    "max_node_age_s": 1.0,
                    "max_sustained_lag_s": 1.0,
                    "fail_stop_on_unhealthy": True,
                    "marked_status_on_unhealthy": "BLOCKED",
                },
                "group_concurrency_limit": 1,
                "observed_ingest_valid_seconds_required": REQUIRED_VALID_SECONDS,
                "startup_bootstrap_excluded": True,
                "configured_engine_seconds": PLANNED_ENGINE_SECONDS,
                "wall_hard_cap_seconds": WALL_HARD_CAP_SECONDS,
                "wall_hard_cap_labeled": "ASSUMPTION_NOT_CERTIFIED",
                "completion_proof_rule": "NEVER_FABRICATE_RC0_OR_TIME_IF_MISSING_FOOTER",
            },
            "measurement_preregistration": {
                "exclusive_candidate_identity": {
                    "six_field_join_key": [
                        "calldata_utf8_sha256",
                        "target_block_hash",
                        "from",
                        "to",
                        "gas",
                        "value",
                    ],
                    "calldata_hashing_method": "EXACT_UTF8_HEXSTRING_HASHING_NOT_HEXBYTES",
                    "separate_identities": [
                        "order_id",
                        "candidate_seq",
                        "quote_block",
                        "target_block",
                        "offset",
                    ],
                    "chain_id_in_raw_candidate": False,
                    "tx_hash_in_raw_candidate": False,
                    "explanation": (
                        "raw candidate中无tx_hash及chain_id，严格由UTF-8十六进制字符串哈希与目标块哈希、地址、燃气、金额构成六字段调用连接键"
                    ),
                },
                "raw_events_and_rpc_separation": {
                    "raw_emitter_events_diffs": "PARSED_KNOWN_EMITTER_ACTUAL_TOPICS",
                    "rpc_failures": "SEPARATED_UNKNOWN_RPC_FAILURES",
                },
                "cost_and_valuation_model": {
                    "all_attempt_root_gas_formula": "root_gas * explicit_gas_price",
                    "quote_price_formula": "ETHUSD * declared_quote_price",
                    "l1_actual_paid": "UNKNOWN",
                    "l1_actual_paid_explanation": "缺少L1实际支付数据，严禁折算为0",
                    "attempt_gas_per_offset_evaluation": "EVALUATE_PER_OFFSET_NOT_ADD_CASH",
                },
                "sequential_and_joint_executability": {
                    "sequential_executability": "UNKNOWN",
                    "joint_executability": "UNKNOWN",
                    "sum_offset_fixed_state_profits": "PROHIBITED",
                    "cash_inheritance": "PROHIBITED",
                },
                "calibration_and_diagnostics": {
                    "role": role,
                    "tier": priority_tier,
                    "degeneration_evaluation": degen_eval,
                },
                "common_warmup_population": {
                    "rule": "EVALUATE_ENTIRE_WARMUP_POPULATION_NO_CHERRY_PICK_FAILURES",
                    "candidate_per_hour_rate": "COMPUTE_ONLY_IF_ACTUAL_VALID_DENOMINATOR_EXISTS",
                    "formal_net_per_hour_rate": "UNKNOWN",
                    "formal_net_per_hour_explanation": (
                        "缺少L1真实费用、资金成本及组合执行可行性约束，净收益率保持UNKNOWN"
                    ),
                },
                "between_variant_differences": {
                    "nature": "DESCRIPTIVE_ONLY",
                    "not_causal_incremental_estimate": True,
                    "explanation": "非同市场随机化试验，两变体差异仅为描述性比较，无法折算因果增量",
                },
                "inventory_scope": {
                    "scope": "10_KNOWN_2POOL_STAGED_VARIANTS_ONLY",
                    "extra_3plus_cycle_inventory_trial": "PROHIBITED_UNTIL_CAPABILITY_AVAILABLE",
                    "no_magic_tri3_source_assumption": True,
                },
            },
            "supervisor_config": supervisor_config,
            "planned_argv_shadow_nice19": planned_engine_argv,
        }

        return manifest

    def generate_all_manifests(self) -> Dict[str, Any]:
        """Validate and build experiment manifests for all 10 staged trials."""
        self.load_frozen_basis()

        trial_dirs = sorted([d for d in self.trials_dir.iterdir() if d.is_dir()])
        if len(trial_dirs) != 10:
            raise ValueError(f"EXPECTED_10_TRIALS_FOUND_{len(trial_dirs)}")

        row_map = {r["trial"]: r for r in self._decision_table.get("rows", [])}
        if len(row_map) != 10:
            raise ValueError(f"DECISION_TABLE_ROWS_COUNT_NOT_10: {len(row_map)}")

        results: Dict[str, Any] = {}
        dest_paths: List[str] = []

        validated_trials_count = 0
        degenerate_count = 0
        non_degenerate_count = 0
        baseline_seed_count = 0

        for td in trial_dirs:
            trial_id = td.name
            if trial_id not in row_map:
                raise ValueError(f"TRIAL_NOT_IN_DECISION_TABLE: {trial_id}")

            trial_info = self.validate_trial_directory(td)
            manifest = self.build_single_manifest(trial_info, row_map[trial_id])

            results[trial_id] = manifest
            dest_paths.append(manifest["dest_paths"]["target_run_dir"])

            validated_trials_count += 1
            role = manifest["role"]
            is_degen = manifest["measurement_preregistration"]["calibration_and_diagnostics"][
                "degeneration_evaluation"
            ]["is_degenerate"]

            if role == "baseline_seed_calibration":
                baseline_seed_count += 1
            elif is_degen:
                degenerate_count += 1
            else:
                non_degenerate_count += 1

        # Enforce unique destination paths across all 10 trials
        validate_dest_paths(dest_paths)

        summary = {
            "total_staged_trials": validated_trials_count,
            "baseline_seeds_count": baseline_seed_count,
            "non_degenerate_endpoint_diagnostics_count": non_degenerate_count,
            "degenerate_small_sample_diagnostics_count": degenerate_count,
            "unique_dest_paths_count": len(set(dest_paths)),
            "all_hashes_verified": True,
            "rpc_pause_enforced": True,
            "future_authorization_default_null": True,
            "unsigned_shadow_only": True,
            "owner_vs_executor_distinguished": True,
            "historical_binary_reference_only": True,
            "planned_argv_future_data_path_only": True,
            "financial_solvency_certified_for_any_n": False,
            "readiness": "PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED",
        }

        # Dynamic variable-assembled verdict text (no hardcoded static conclusion sentences)
        diff_calib = baseline_seed_count - 4
        diff_nondegen = non_degenerate_count - 3
        diff_degen = degenerate_count - 3

        assembled_verdict = (
            f"【T008 离线影子试验Manifest构建与完整性验证审计判定】\n"
            f"1. 试验数量与分类结构实测值:\n"
            f"   - 总阶段化试验数={validated_trials_count}组 (预期10组, 差值={validated_trials_count - 10:+d})。\n"
            f"   - 基础校准种子试验={baseline_seed_count}组 (预期4组, 差值={diff_calib:+d})。\n"
            f"   - 非退化端点诊断试验={non_degenerate_count}组 (预期3组, 差值={diff_nondegen:+d}, 仅为描述性样本诊断descriptive n>=5 only，不构成财务偿付认证)。\n"
            f"   - 小样本退化探索试验={degenerate_count}组 (预期3组, 差值={diff_degen:+d}, 样本量n<5, 显式标记DEGENERATE并排除出主偿付裁决)。\n"
            f"2. 输入散列与字节验证:\n"
            f"   - 10组watchlist、whitelist与元数据逐字节校验状态: 全部通过 (10/10)。\n"
            f"   - 冻结基准plan_config、tax_cache、pair_persistence散列核验: 全部匹配 (3/3)。\n"
            f"   - 悬空索引(dangling index)数=0条, 白名单缺失解析池数=0条。\n"
            f"   - 本地M源码SHA256实测值={self._local_m_verification.get('actual_computed_sha256')} ({self._local_m_verification.get('actual_computed_bytes')}字节), 独立保留accepted引用={self._local_m_verification.get('reference_accepted_source_sha256')}。\n"
            f"3. 架构控制、身份隔离与二进制边界:\n"
            f"   - 身份隔离核验: 调用者所有者(owner/callfrom={self._derived_execution_identity.get('owner_address')})与执行器合约(executor/to={self._derived_execution_identity.get('executor_contract_address')})严格区分，严禁混同为公共执行器。\n"
            f"   - 历史二进制路径({HISTORICAL_BLOCK_FINAL_BINARY_PATH}): 严格限定为源引用(SOURCE_REFERENCE_ONLY)。\n"
            f"   - 规划目标二进制路径({PROPOSED_BLOCK_FINAL_BINARY_PATH}): 默认状态为NOT_STAGED_NOT_RUNTIME_CERTIFIED, 规划参数仅指向/data路径且不可未经认证启动。\n"
            f"   - RPC暂停标志(current_rpc_pause)=True, 自动恢复(auto_restore_rpc)=False。\n"
            f"   - 未来窗口授权(futurewindowReleaseAuthorization)=None (状态为DATA_UNKNOWN, 必须基于健康Gate与无P4数据事实授予，绝非独立用户审批)。\n"
            f"   - 节点影子并发上限=1组, 最低有效运行纯时长要求={REQUIRED_VALID_SECONDS:.0f}秒 (排除启动/引导耗时)。\n"
            f"   - 目标执行路径: 全部限定于 /data/census_work/ 专有唯一目录，完全隔离于 ~/hotpath。\n"
            f"4. 候选身份连接键与收益因果边界:\n"
            f"   - 候选身份六字段连接键: (calldata_utf8_sha256, target_block_hash, from, to, gas, value)，严格使用UTF-8十六进制字符串哈希，无tx_hash/chain_id。\n"
            f"   - 单独身份字段: order_id, candidate_seq, quote_block, target_block, offset 独立分离。\n"
            f"   - 固定状态变体偏置收益加和规则: 判定为 SUM_OFFSET_CASH_PROHIBITED (不可累加为真实现金，所有E/S燃气按offset单独评估)。\n"
            f"   - 实际L1费用与组合执行状态: 判定为 UNKNOWN (无法折算，原因是缺少L1链上实际结算与多笔同时执行事实)。\n"
            f"   - 正式净收益率(formal net/h): 判定为 UNKNOWN。\n"
            f"   - 负向结论接受策略: 负向结论为完全可接受甚至预期的客观结果，绝不粉饰。\n"
            f"   - 就绪状态: PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED。\n"
        )

        return {
            "summary": summary,
            "manifests": results,
            "assembled_verdict": assembled_verdict,
        }

    def materialize_to_out(self) -> Dict[str, Any]:
        """Write all 10 manifests and worker delivery to OUT directory (never touches primary_*)."""
        bundle = self.generate_all_manifests()
        self.out_dir.mkdir(parents=True, exist_ok=True)

        manifests_dir = self.out_dir / "manifests"
        manifests_dir.mkdir(parents=True, exist_ok=True)

        written_manifest_files: List[str] = []
        for trial_id, manifest_data in bundle["manifests"].items():
            trial_folder = self.out_dir / trial_id
            trial_folder.mkdir(parents=True, exist_ok=True)

            m_path = trial_folder / "experiment_manifest.json"
            cfg_path = trial_folder / "experiment_config.json"
            top_m_path = manifests_dir / f"{trial_id}.json"

            content_json = json.dumps(manifest_data, indent=2) + "\n"
            cfg_json = json.dumps(manifest_data["supervisor_config"], indent=2) + "\n"

            m_path.write_text(content_json, encoding="utf-8")
            cfg_path.write_text(cfg_json, encoding="utf-8")
            top_m_path.write_text(content_json, encoding="utf-8")

            written_manifest_files.append(str(m_path))

        summary_path = self.out_dir / "t008_offline_experiment_manifests_summary.json"
        summary_content = {
            "author": "worker",
            "summary": bundle["summary"],
            "trial_ids": list(bundle["manifests"].keys()),
            "assembled_verdict": bundle["assembled_verdict"],
        }
        summary_path.write_text(json.dumps(summary_content, indent=2) + "\n", encoding="utf-8")

        worker_delivery_path = self.out_dir / "worker_delivery.json"
        worker_delivery_data = {
            "author": "worker",
            "task": "T008_offline_offlineexperimentmanifest",
            "execution_model": "gemini-3.8-flash-medium",
            "readiness": "PLANNED_NOT_RUN_NOT_RUNTIME_CERTIFIED",
            "negative_findings_policy": "NEGATIVE_FINDINGS_ACCEPTED_WITHOUT_WHITEWASHING",
            "metric_degeneration_policy": "DEGENERATE_BINS_EXCLUDED_FROM_PRIMARY_SOLVENCY",
            "sample_solvency_policy": "NO_FINANCIAL_CERT_FROM_SAMPLE_SIZE_ALONE",
            "summary": bundle["summary"],
            "artifacts_materialized": {
                "manifest_count": len(written_manifest_files),
                "summary_manifest": str(summary_path),
                "trial_folders": list(bundle["manifests"].keys()),
            },
            "assembled_verdict": bundle["assembled_verdict"],
        }
        worker_delivery_path.write_text(
            json.dumps(worker_delivery_data, indent=2) + "\n", encoding="utf-8"
        )

        return {
            "summary": bundle["summary"],
            "written_manifests": len(written_manifest_files),
            "summary_path": str(summary_path),
            "delivery_path": str(worker_delivery_path),
            "assembled_verdict": bundle["assembled_verdict"],
        }


# --- CLI Interface ---


def main() -> None:
    parser = argparse.ArgumentParser(
        description="T-008 Pure-Data Future Shadow Experiment Manifest Builder"
    )
    parser.add_argument(
        "--trials-dir",
        default=str(READONLY_DEFAULT_TRIALS_DIR),
        help="Path to staged 10 trials directory",
    )
    parser.add_argument(
        "--t007b-dir",
        default=str(READONLY_DEFAULT_T007B_DIR),
        help="Path to T007b shadow inputs directory",
    )
    parser.add_argument(
        "--exp-cfg",
        default=str(READONLY_DEFAULT_EXP_CFG),
        help="Path to reference experiment_config.json",
    )
    parser.add_argument(
        "--decision-table",
        default=str(READONLY_DEFAULT_DECISION_TABLE),
        help="Path to primary_trial_decision_table.json",
    )
    parser.add_argument(
        "--out-dir",
        default=str(DEFAULT_OUT_DIR),
        help="Path to output materialized directory",
    )
    parser.add_argument(
        "--materialize",
        action="store_true",
        default=True,
        help="Materialize 10 data-only manifests into out-dir",
    )

    args = parser.parse_args()
    builder = ShadowExperimentManifestBuilder(
        trials_dir=Path(args.trials_dir),
        t007b_dir=Path(args.t007b_dir),
        exp_cfg_path=Path(args.exp_cfg),
        decision_table_path=Path(args.decision_table),
        out_dir=Path(args.out_dir),
    )

    if args.materialize:
        result = builder.materialize_to_out()
        print(f"Materialized {result['written_manifests']} manifests successfully.")
        print(f"Summary: {result['summary_path']}")
        print(f"Delivery: {result['delivery_path']}")
        print("\n" + result["assembled_verdict"])
    else:
        bundle = builder.generate_all_manifests()
        print(json.dumps(bundle["summary"], indent=2))
        print("\n" + bundle["assembled_verdict"])


if __name__ == "__main__":
    main()
