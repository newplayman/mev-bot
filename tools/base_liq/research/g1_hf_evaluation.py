#!/usr/bin/env python3
"""G1(4) S0 Health Factor < 1 Evaluation Ledger & Coverage Helper.

Provides durable, fail-closed evaluation recording for every HF < 1 observation
entering observer -> S0 before any dust, minProfit, whitelist, route, fee, or
budget filtration.

Maintains strict Candidate Invariance: this ledger is purely observational and
never filters or gates candidates emitted by the S0 pipeline.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

# Excluded / Filtered reason constants
REASON_B0_CENSORED = "b0_censored"
REASON_FILTERED_MIN_PROFIT = "filtered_min_profit"
REASON_NO_ROUTE = "no_route"
REASON_DUST = "dust"
REASON_TOKEN_UNALLOWED = "token_unallowed"
REASON_DEPTH_INSUFFICIENT = "depth_insufficient"
REASON_REPAY_CAP_EXCEEDED = "repay_cap_exceeded"
REASON_QUOTE_AGE_EXCEEDED = "quote_age_exceeded"
REASON_REGISTRY_UNAPPROVED = "registry_unapproved"
REASON_REGISTRY_S0_DISALLOWED = "registry_s0_disallowed"
REASON_ORACLE_NOT_ALLOWED = "oracle_not_allowed"
REASON_BUDGET_EXHAUSTED = "budget_exhausted"
REASON_RPC_FAILURE = "rpc_failure"
REASON_INVALID_SCHEMA = "invalid_schema"
REASON_HEALTHY_AT_STATE = "healthy_at_state"
REASON_NO_DEBT = "no_debt"

BORROW_WHITELIST = frozenset({"usdc", "weth", "eurc", "cbbtc"})
ALLOWED_ORACLES = frozenset({"chainlink", "morpho_official_adapter", "morpho_chainlink_v2"})

# Morpho constants matching position_pricer_a:
VIRTUAL_SHARES = 10**6
VIRTUAL_ASSETS = 1
WAD = 10**18
ORACLE_PRICE_SCALE = 10**36


class LedgerWriteError(IOError):
    """Raised when reading from or writing to the HF evaluation ledger fails."""
    pass


def make_record_id(
    market_id: Any,
    borrower: Any,
    state_block: Any,
    source_sha: str,
    source_offset: int,
) -> str:
    """Generate deterministic idempotent record ID.
    
    Includes state_block so re-evaluations across blocks at the same file location
    are preserved rather than swallowed.
    """
    sb_str = str(state_block) if state_block is not None else "UNKNOWN"
    return f"{str(market_id).lower()}:{str(borrower).lower()}:{sb_str}:{source_sha}:{source_offset}"


def _validate_uint(val: Any) -> int | None:
    """Validate that val represents a non-negative integer.
    
    Rejects bool, float (or NaN/Inf), negative, None, or unparseable.
    """
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, float):
        if math.isnan(val) or math.isinf(val):
            return None
        if not val.is_integer() or val < 0:
            return None
        return int(val)
    if isinstance(val, int):
        return val if val >= 0 else None
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return None
        try:
            if s.startswith("0x") or s.startswith("0X"):
                v = int(s, 16)
            else:
                v = int(s)
            return v if v >= 0 else None
        except (ValueError, TypeError):
            return None
    return None


def compute_current_state_hf(
    market_data: dict[str, Any] | None,
    position_data: dict[str, Any] | None,
    params_dict: dict[str, Any] | None,
    oracle_price: Any,
) -> float | str:
    """Compute current state HF from block S state data using standard Morpho arithmetic.
    
    Strictly verifies all required fields without defaulting missing values to 0.
    Returns float HF value or 'UNKNOWN'.
    """
    if not isinstance(position_data, dict) or not isinstance(params_dict, dict):
        return "UNKNOWN"

    # Collateral validation: MUST be explicitly provided, never default to 0!
    raw_col = position_data.get("collateral_raw")
    if raw_col is None:
        raw_col = position_data.get("collateral")
    if raw_col is None:
        return "UNKNOWN"
    collateral = _validate_uint(raw_col)
    if collateral is None:
        return "UNKNOWN"

    # Borrow shares validation
    raw_shares = position_data.get("borrow_shares")
    if raw_shares is None:
        return "UNKNOWN"
    borrow_shares = _validate_uint(raw_shares)
    if borrow_shares is None:
        return "UNKNOWN"

    # If borrow_shares == 0: no debt
    if borrow_shares == 0:
        return "UNKNOWN"

    # LLTV validation
    raw_lltv = params_dict.get("lltv")
    if raw_lltv is None:
        return "UNKNOWN"
    lltv = _validate_uint(raw_lltv)
    if lltv is None or lltv == 0:
        return "UNKNOWN"

    # Oracle price validation
    price = _validate_uint(oracle_price)
    if price is None or price == 0:
        return "UNKNOWN"

    # Accrued borrowed assets calculation
    borrowed: int | None = None
    raw_borrowed = position_data.get("borrow_assets_accrued")
    if raw_borrowed is not None:
        borrowed = _validate_uint(raw_borrowed)

    if borrowed is None:
        if not isinstance(market_data, dict):
            return "UNKNOWN"
        tot_assets = _validate_uint(market_data.get("total_borrow_assets"))
        tot_shares = _validate_uint(market_data.get("total_borrow_shares"))
        if tot_assets is None or tot_shares is None:
            return "UNKNOWN"
        # Morpho to_assets_up with VIRTUAL_ASSETS and VIRTUAL_SHARES
        borrowed = (
            borrow_shares * (tot_assets + VIRTUAL_ASSETS) + (tot_shares + VIRTUAL_SHARES - 1)
        ) // (tot_shares + VIRTUAL_SHARES)

    if borrowed <= 0:
        return "UNKNOWN"

    # Morpho max_borrow calculation:
    # max_borrow = w_mul_down(mul_div_down(collateral, price, ORACLE_PRICE_SCALE), lltv)
    collateral_quoted = (collateral * price) // ORACLE_PRICE_SCALE
    max_borrow = (collateral_quoted * lltv) // WAD

    hf = max_borrow / borrowed
    return float(round(hf, 6))


def extract_state_hf_from_checkpoint(
    checkpoint_dir: Path,
    state_block: int | str,
    market_id: str,
    borrower: str,
) -> tuple[float | str, str]:
    """Read checkpoint JSON from state_block to extract current state HF and status.
    
    Returns (current_state_hf, status).
    """
    if not checkpoint_dir.is_dir() or state_block == "UNKNOWN" or state_block is None:
        return "UNKNOWN", "unknown"

    mid = str(market_id).lower()
    borr = str(borrower).lower()

    # Try position-level checkpoint first
    cp_file = checkpoint_dir / f"checkpoint_{state_block}_{mid[:10]}_{borr[:10]}.json"
    if not cp_file.is_file():
        # Fall back to block-level checkpoint
        cp_file = checkpoint_dir / f"checkpoint_{state_block}.json"

    if not cp_file.is_file():
        return "UNKNOWN", "unknown"

    try:
        state = json.loads(cp_file.read_text(encoding="utf-8"))
        if state.get("state_block") != state_block:
            return "UNKNOWN", "unknown"
        for p in state.get("positions", []):
            if str(p.get("market_id", "")).lower() == mid and str(p.get("borrower", "")).lower() == borr:
                status = p.get("status", "unknown")
                # If checkpoint already has verified current_state_hf, use it
                if "current_state_hf" in p:
                    c_val = p["current_state_hf"]
                    if isinstance(c_val, (int, float)) and not isinstance(c_val, bool) and math.isfinite(c_val) and c_val >= 0:
                        return float(c_val), status

                market = p.get("market") or {}
                params = market.get("params") or {}
                price = p.get("price")
                hf = compute_current_state_hf(market, p, params, price)
                return hf, status
    except Exception:
        pass

    return "UNKNOWN", "unknown"


def get_market_from_registry(registry: Any, market_id: str) -> dict[str, Any] | None:
    """Look up market dictionary by market_id from registry data structure.
    
    Correctly indexes wrapper lists (such as reg['markets']) as well as direct maps.
    """
    if not registry or not market_id:
        return None
    target_mid = str(market_id).lower()

    # Case 1: registry is dict containing "markets" list (schema_validation.read_registry)
    if isinstance(registry, dict) and isinstance(registry.get("markets"), list):
        for m in registry["markets"]:
            if isinstance(m, dict) and str(m.get("market_id", "")).lower() == target_mid:
                return m
        return None

    # Case 2: registry is a list of market dicts
    if isinstance(registry, list):
        for m in registry:
            if isinstance(m, dict) and str(m.get("market_id", "")).lower() == target_mid:
                return m
        return None

    # Case 3: registry is a dict mapping market_id -> market dict
    if isinstance(registry, dict):
        if target_mid in registry and isinstance(registry[target_mid], dict):
            return registry[target_mid]
        for k, v in registry.items():
            if str(k).lower() == target_mid and isinstance(v, dict):
                return v

    return None


def evaluate_filter_reasons(
    pos: dict[str, Any],
    quote: dict[str, Any] | None,
    registry_row: dict[str, Any] | None,
    min_profit_usd: float = 0.0,
    max_quote_age_blocks: int = 5,
    state_status: str | None = None,
    current_state_hf: float | str | None = None,
) -> tuple[list[str], bool]:
    """Pure rule evaluator checking all filters and thresholds.
    
    Returns (exclusion_reasons, is_sendable).
    """
    reasons: list[str] = []

    # 1. Observer censorship
    if pos.get("b0_censored") is True:
        reasons.append(REASON_B0_CENSORED)

    # 2. State status from on-chain block S read
    if state_status == "healthy":
        reasons.append(REASON_HEALTHY_AT_STATE)
    elif state_status == "no_debt":
        reasons.append(REASON_NO_DEBT)
    elif isinstance(current_state_hf, (int, float)) and not isinstance(current_state_hf, bool) and current_state_hf >= 1.0:
        reasons.append(REASON_HEALTHY_AT_STATE)

    # 3. Registry checks
    if registry_row is None:
        reasons.append(REASON_REGISTRY_UNAPPROVED)
    else:
        if registry_row.get("s0_shadow_allowed") is False:
            reasons.append(REASON_REGISTRY_S0_DISALLOWED)
        if registry_row.get("review_status") is not None and registry_row.get("review_status") != "approved":
            reasons.append(REASON_REGISTRY_UNAPPROVED)

        col_policy = registry_row.get("collateral_policy") or {}
        raw_oracle_type = col_policy.get("oracle_type")
        if raw_oracle_type is not None:
            oracle_type = str(raw_oracle_type).strip().lower()
            if oracle_type and oracle_type != "none" and oracle_type not in ALLOWED_ORACLES:
                reasons.append(REASON_ORACLE_NOT_ALLOWED)

    # 4. Quote & route economics
    if quote is None:
        reasons.append(REASON_NO_ROUTE)
    else:
        quote_status = quote.get("quote_status")
        if quote_status != "quoted":
            if quote_status == "unknown":
                reasons.append("quote_unknown")
            else:
                reasons.append(REASON_NO_ROUTE)

        route = quote.get("route")
        if not isinstance(route, list) or not route:
            if REASON_NO_ROUTE not in reasons:
                reasons.append(REASON_NO_ROUTE)

        # Token whitelist
        params = quote.get("market_params") or (registry_row.get("market_params") if registry_row else {}) or {}
        symbol = str(params.get("loan_token_symbol", "")).lower()
        if symbol and symbol not in BORROW_WHITELIST:
            reasons.append(REASON_TOKEN_UNALLOWED)

        # Repay cap and dust
        repay_usd = quote.get("repay_usd", pos.get("repay_usd"))
        depth_usd = quote.get("route_depth_usd", pos.get("route_depth_usd"))
        profit_usd = quote.get("est_profit_usd", pos.get("est_profit_usd"))

        if repay_usd is not None:
            try:
                r_val = float(repay_usd)
                tier = str((registry_row.get("collateral_policy") if registry_row else {}).get("tier", "secondary")).lower()
                cap = 500.0 if tier == "mainstream" else 200.0
                if r_val > cap:
                    reasons.append(REASON_REPAY_CAP_EXCEEDED)
                if r_val <= 0.01:
                    reasons.append(REASON_DUST)
            except (ValueError, TypeError):
                pass

        # Depth sufficiency
        if depth_usd is not None and repay_usd is not None:
            try:
                d_val = float(depth_usd)
                r_val = float(repay_usd)
                if d_val + 1e-9 < 2 * r_val:
                    reasons.append(REASON_DEPTH_INSUFFICIENT)
            except (ValueError, TypeError):
                pass

        # Quote age
        quote_block = int(quote.get("quote_block", -1))
        head_block = int(quote.get("head_block", quote_block))
        if quote_block < 0 or head_block < quote_block or head_block - quote_block > max_quote_age_blocks:
            reasons.append(REASON_QUOTE_AGE_EXCEEDED)

        # Profit threshold (min_profit_usd)
        if profit_usd is not None:
            try:
                p_val = float(profit_usd)
                if p_val < min_profit_usd:
                    reasons.append(REASON_FILTERED_MIN_PROFIT)
            except (ValueError, TypeError):
                pass
        else:
            reasons.append("profit_unavailable")

    is_sendable = (len(reasons) == 0)
    return sorted(list(set(reasons))), is_sendable


class HFEvaluationLedger:
    """Durable append-only ledger for all HF < 1 evaluations.
    
    Fail-closed: validates WAL integrity on startup, rejects corrupted lines,
    flushes and fsyncs upon append, and supports status upgrades for existing records.
    """

    def __init__(self, ledger_file: Path) -> None:
        self.ledger_file = ledger_file
        self._seen_records: dict[str, str] = {}
        self._seen_record_ids: set[str] = set()
        self._load_existing_ids()

    def _load_existing_ids(self) -> None:
        if not self.ledger_file.is_file():
            return
        try:
            with self.ledger_file.open("r", encoding="utf-8") as f:
                for line_no, line in enumerate(f, start=1):
                    if not line.endswith("\n"):
                        raise LedgerWriteError("Fail-closed: unterminated WAL record")
                    stripped = line.strip()
                    if not stripped:
                        continue
                    try:
                        rec = json.loads(stripped)
                    except Exception as exc:
                        raise LedgerWriteError(
                            f"Fail-closed: Corrupt WAL line {line_no} in ledger {self.ledger_file}: {exc}"
                        ) from exc

                    if not isinstance(rec, dict):
                        raise LedgerWriteError(
                            f"Fail-closed: Corrupt record type at line {line_no} in ledger {self.ledger_file}"
                        )

                    rid = rec.get("record_id")
                    if not isinstance(rid, str) or not rid or rec.get("evaluation_status") not in {"IN_PROGRESS", "EVALUATED", "FILTERED", "UNKNOWN", "CENSORED"} or not isinstance(rec.get("sendable"), bool):
                        raise LedgerWriteError(
                            f"Fail-closed: Missing record_id at line {line_no} in ledger {self.ledger_file}"
                        )

                    st = rec.get("evaluation_status", "UNKNOWN")
                    self._seen_records[rid] = st
                    self._seen_record_ids.add(rid)
        except (IOError, OSError) as exc:
            if isinstance(exc, LedgerWriteError):
                raise
            raise LedgerWriteError(
                f"Fail-closed: Cannot read ledger {self.ledger_file}: {exc}"
            ) from exc

    def record_exists(self, record_id: str) -> bool:
        return record_id in self._seen_record_ids

    def append_record(self, record: dict[str, Any]) -> None:
        """Write evaluation record fail-closed with immediate fsync."""
        if not isinstance(record, dict):
            raise LedgerWriteError("Fail-closed: record must be a dict")

        rid = record.get("record_id")
        if not rid:
            raise LedgerWriteError("Fail-closed: record missing record_id")

        new_status = record.get("evaluation_status", "UNKNOWN")

        # Idempotence and status upgrade
        if rid in self._seen_records:
            cur_status = self._seen_records[rid]
            # Exact status match: idempotent skip
            if cur_status == new_status:
                return
            # Do not downgrade finalized status to IN_PROGRESS
            if cur_status != "IN_PROGRESS" and new_status == "IN_PROGRESS":
                return

        self.ledger_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            with self.ledger_file.open("a", encoding="utf-8") as f:
                f.write(json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n")
                f.flush()
                os.fsync(f.fileno())

            # Seen status is updated ONLY after fsync succeeds
            self._seen_records[rid] = new_status
            self._seen_record_ids.add(rid)
        except Exception as exc:
            raise LedgerWriteError(
                f"Fail-closed: cannot persist HF evaluation to {self.ledger_file}: {exc}"
            ) from exc


class HFEvaluationTracker:
    """Tracks a single position evaluation lifecycle from observer line to final verdict."""

    def __init__(
        self,
        ledger: HFEvaluationLedger | None,
        observer_row: dict[str, Any],
        source_file: str,
        source_line: int,
        source_offset: int,
        source_sha: str,
        budget_limit: int = 120,
        strategy_thresholds: dict[str, Any] | None = None,
    ) -> None:
        self.ledger = ledger
        self.market_id = str(observer_row.get("market_id", "")).lower()
        self.borrower = str(observer_row.get("borrower", "")).lower()
        self.observer_block = observer_row.get("first_liq_block_B0")
        self.source_file = source_file
        self.source_line = source_line
        self.source_offset = source_offset
        self.source_sha = source_sha
        self.budget_limit = budget_limit
        self.strategy_thresholds = copy.deepcopy(strategy_thresholds or {})

        # HF at B0 (observer historical observation)
        raw_hf = observer_row.get("hf_at_b0")
        try:
            self.observer_hf_at_b0: float | str = (
                float(raw_hf) if raw_hf is not None and not isinstance(raw_hf, bool) else "UNKNOWN"
            )
        except (ValueError, TypeError):
            self.observer_hf_at_b0 = "UNKNOWN"

        # Current state values to be populated (initially observer block if known)
        self.state_block: int | str = observer_row.get("first_liq_block_B0", "UNKNOWN")
        self.current_state_hf: float | str = "UNKNOWN"
        self.repay_usd: float | str = "UNKNOWN"
        self.route_depth_usd: float | str = "UNKNOWN"
        self.est_profit_usd: float | str = "UNKNOWN"
        self.loan_token_usd: float | str = "UNKNOWN"
        self.gas_cost_usd: float | str = "UNKNOWN"
        self.quote_status: str = "unknown"
        self.budget_requested: int | str = "UNKNOWN"
        self.budget_used: int | str = "UNKNOWN"
        self.sendable: bool = False
        self.exclusion_reasons: list[str] = []
        self.evaluation_status: str = "IN_PROGRESS"
        self.finalized: bool = False

    def record_intent(self) -> None:
        """Persist evaluation intent prior to filtration fail-closed."""
        if self.ledger is not None:
            self.evaluation_status = "IN_PROGRESS"
            record = self.build_record()
            self.ledger.append_record(record)

    def add_exclusion_reason(self, reason: str) -> None:
        if reason and reason not in self.exclusion_reasons:
            self.exclusion_reasons.append(reason)

    def set_state_details(
        self,
        state_block: int | str,
        current_state_hf: float | str,
    ) -> None:
        self.state_block = state_block
        self.current_state_hf = current_state_hf

    def set_quote_economics(
        self,
        quote_status: str,
        repay_usd: float | str = "UNKNOWN",
        route_depth_usd: float | str = "UNKNOWN",
        est_profit_usd: float | str = "UNKNOWN",
        loan_token_usd: float | str = "UNKNOWN",
        gas_cost_usd: float | str = "UNKNOWN",
        budget_used: int | str = "UNKNOWN",
    ) -> None:
        self.quote_status = quote_status
        self.repay_usd = repay_usd
        self.route_depth_usd = route_depth_usd
        self.est_profit_usd = est_profit_usd
        self.loan_token_usd = loan_token_usd
        self.gas_cost_usd = gas_cost_usd
        self.budget_used = budget_used

    def mark_sendable(self, is_sendable: bool) -> None:
        self.sendable = is_sendable

    def finalize(self, status: str | None = None) -> dict[str, Any]:
        """Finalize record and commit to ledger fail-closed."""
        if self.finalized:
            return self.build_record()

        if status is not None:
            self.evaluation_status = status
        else:
            self.evaluation_status = "FILTERED" if self.exclusion_reasons else "EVALUATED"

        if self.exclusion_reasons:
            self.sendable = False

        record = self.build_record()
        if self.ledger is not None:
            self.ledger.append_record(record)
        self.finalized = True
        return record

    def build_record(self) -> dict[str, Any]:
        record_id = make_record_id(
            self.market_id,
            self.borrower,
            self.state_block,
            self.source_sha,
            self.source_offset,
        )
        return {
            "schema_version": SCHEMA_VERSION,
            "record_id": record_id,
            "market_id": self.market_id,
            "borrower": self.borrower,
            "observer_block": self.observer_block if self.observer_block is not None else "UNKNOWN",
            "source_file": self.source_file,
            "source_line": self.source_line,
            "source_offset": self.source_offset,
            "source_sha": self.source_sha,
            "observer_hf_at_b0": self.observer_hf_at_b0,
            "state_block": self.state_block,
            "current_state_hf": self.current_state_hf,
            "repay_usd": self.repay_usd,
            "route_depth_usd": self.route_depth_usd,
            "est_profit_usd": self.est_profit_usd,
            "loan_token_usd": self.loan_token_usd,
            "gas_cost_usd": self.gas_cost_usd,
            "strategy_thresholds": self.strategy_thresholds,
            "exclusion_reasons": sorted(list(set(self.exclusion_reasons))),
            "quote_status": self.quote_status,
            "budget_requested": self.budget_requested,
            "budget_used": self.budget_used,
            "budget_limit": self.budget_limit,
            "sendable": self.sendable,
            "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
            "evaluation_status": self.evaluation_status,
        }


def generate_coverage_summary(
    ledger_file: Path,
    total_observed_hf_below_1: int | str = "UNKNOWN",
    diagnostic_counts: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Generate structured coverage summary distinguishing observed vs 241 full markets."""
    diagnostics = dict(diagnostic_counts or {})
    evaluated_total = 0
    sendable_count = 0
    filtered_count = 0
    unknown_count = 0
    censored_count = 0

    reasons_breakdown: dict[str, int] = {}
    market_breakdown: dict[str, dict[str, int]] = {}
    latest_records_by_id: dict[str, dict[str, Any]] = {}

    if hasattr(ledger_file, "path"):
        ledger_path = getattr(ledger_file, "path")
    else:
        ledger_path = Path(ledger_file)

    if ledger_path.is_file():
        HFEvaluationLedger(ledger_path)
        try:
            with ledger_path.open("r", encoding="utf-8") as f:
                for line in f:
                    stripped = line.strip()
                    if not stripped:
                        continue
                    rec = json.loads(stripped)
                    rid = rec.get("record_id")
                    if rid:
                        latest_records_by_id[rid] = rec
                    else:
                        latest_records_by_id[f"anonymous_{len(latest_records_by_id)}"] = rec

            for rec in latest_records_by_id.values():
                evaluated_total += 1
                status = rec.get("evaluation_status", "")
                mid = rec.get("market_id", "unknown")
                if mid not in market_breakdown:
                    market_breakdown[mid] = {"total": 0, "sendable": 0, "filtered": 0, "unknown": 0}

                market_breakdown[mid]["total"] += 1
                if rec.get("sendable") is True:
                    sendable_count += 1
                    market_breakdown[mid]["sendable"] += 1
                else:
                    if status == "FILTERED":
                        filtered_count += 1
                        market_breakdown[mid]["filtered"] += 1
                    elif status == "UNKNOWN":
                        unknown_count += 1
                        market_breakdown[mid]["unknown"] += 1
                    elif status == "CENSORED":
                        censored_count += 1
                        market_breakdown[mid]["filtered"] += 1
                    elif status == "IN_PROGRESS":
                        unknown_count += 1
                        market_breakdown[mid]["unknown"] += 1

                for r in rec.get("exclusion_reasons", []):
                    reasons_breakdown[r] = reasons_breakdown.get(r, 0) + 1
        except Exception as exc:
            raise LedgerWriteError("Fail-closed: cannot summarize HF ledger") from exc

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "coverage_scope": {
            "type": "observed_stream_hf_below_1",
            "market_241_full_coverage_active": False,
            "market_241_status_note": (
                "Coverage reflects all actual observed HF < 1 entries from the observer stream. "
                "Full 241-market scanning will be enabled per B0 batch after smoke test closure. "
                "Unobserved / unindexed markets are not padded with zeroes."
            ),
        },
        "metrics": {
            "total_observed_hf_below_1": total_observed_hf_below_1,
            "evaluated_total": evaluated_total,
            "sendable_candidates": sendable_count,
            "filtered_candidates": filtered_count,
            "censored_positions": censored_count,
            "unknown_records": unknown_count,
            "diagnostics": diagnostics,
            "exclusion_reasons_breakdown": reasons_breakdown,
        },
        "market_breakdown": market_breakdown,
    }
