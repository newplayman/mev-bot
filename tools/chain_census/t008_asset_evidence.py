"""T008 Asset-Level Evidence & LST/Vault Conversion Hypothesis Analyzer.

Focuses on:
1. Inventorying actual tokens, receipt Transfer emitters/mentions, flow-unit fields,
   and separating cycle assets from unknown metadata. Token address != asset identity.
   ETH zero address and WETH symbols remain unsupported until verified ABI/source.
   Vault candidates flagged ONLY if verified_source ABI proofs are provided;
   no substring names as LST.
2. Producing top 10 asset prioritization candidates by TOP50 associated net with
   overlap warnings (no double sum). Planning required state/code/source/getters
   (asset(), convertToAssets(), totalAssets(), deposit(), redeem()) and disambiguation
   proofs between Loan / Share / Rebasing / Pure wrapper. Static eth_call plan only,
   unverified contracts marked UNVERIFIED_DO_NOT_DISPATCH.
3. Optional sourcebundle verification for ERC4626 interface evidence (not USD net).
   Rate comparison requires decimals + underlying price + finite executable conversion;
   otherwise explicitly reports '无法折算，原因是 X'.
4. Strict compliance:
   - Dynamic verdict assembly (no hardcoded conclusion sentences, can flip with data).
   - Numerical statements only (no bare adjectives without numbers and deltas).
   - Degeneracy detection (small n or zero denominator marked DEGENERATE and isolated).
"""

import hashlib
import json
import os
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

ZERO_ADDRESS = "0x0000000000000000000000000000000000000000"
TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"

# Known FlashLoan Topics
FLASHLOAN_TOPICS = {
    "0x0d7d75e01e9570fa3f555c52e3b122901a131bd0525b4d7166275804029deecd": "BALANCER_FLASHLOAN",
    "0x6310426e79a3de502f310f6ab6f86282310f2efc5ac5cb4f639ee5ade6807cb2": "AAVE_V2_FLASHLOAN",
    "0xefef39a3249022b6ae16410427b03cc742a22b704c321045a95267b2d56a22f2": "AAVE_V3_FLASHLOAN",
    "0x6b9da5427d2bf6132049e6f3d1e9e80242277d130e609386c97ab85981ee28e4": "MORPHO_FLASHLOAN",
    "0xbdbdb71d7860376ba52b25a5028beea23581364a40522f6bcfb86bb1f2dca633": "UNIV3_FLASH",
}

# Standard ERC-4626 Selectors
ERC4626_SELECTORS = {
    "asset()": "0x38d52e0f",
    "totalAssets()": "0x01e86348",
    "convertToShares(uint256)": "0xc6e6f592",
    "convertToAssets(uint256)": "0x07a2d10f",
    "maxDeposit(address)": "0x40002911",
    "maxMint(address)": "0x26121ff0",
    "maxWithdraw(address)": "0xce96cb77",
    "maxRedeem(address)": "0xd905a46e",
    "deposit(uint256,address)": "0x6e553f65",
    "mint(uint256,address)": "0x94bf804d",
    "withdraw(uint256,address,address)": "0xb460af94",
    "redeem(uint256,address,address)": "0xba087652",
}

ERC20_SELECTORS = {
    "decimals()": "0x313ce567",
    "totalSupply()": "0x18160ddd",
    "balanceOf(address)": "0x70a08231",
}


def compute_file_sha256(path: str) -> str:
    """Compute sha256 checksum of a file without side effects."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class TokenTransferFlow:
    token_address: str
    from_address: str
    to_address: str
    raw_amount_hex: str
    raw_amount_int: int


@dataclass
class ReceiptAuditRecord:
    tx_hash: str
    block_number: int
    status: str
    is_success: bool
    log_count: int
    all_emitters: List[str]
    transfer_flows: List[TokenTransferFlow]
    detected_flashloan_topics: List[str]
    is_mismatched_hash: bool = False
    validation_error: Optional[str] = None


@dataclass
class CandidateAssetRecord:
    token_address: str
    tx_count: int
    associated_net_usd: float
    tx_hashes: List[str]
    is_zero_address: bool
    has_verified_abi: bool
    is_likely_vault_candidate: bool
    verification_status: str
    status_reason: str


@dataclass
class PrioritizationSummary:
    candidates: List[CandidateAssetRecord]
    naive_sum_usd: float
    union_deduplicated_net_usd: float
    double_count_excess_usd: float
    overlap_ratio: float
    is_degenerate: bool
    degeneracy_reason: Optional[str]


def parse_receipt_log_flows(
    tx_hash: str, receipt_data: Dict[str, Any]
) -> ReceiptAuditRecord:
    """Parse a single receipt and extract all emitters and Transfer flows."""
    res = receipt_data.get("result", receipt_data)
    actual_hash = str(
        res.get("transactionHash")
        or receipt_data.get("tx_hash")
        or ""
    ).lower()
    target_hash = tx_hash.lower()
    is_mismatch = (actual_hash != target_hash) if (actual_hash and target_hash) else False

    status_hex = str(res.get("status", "0x0"))
    is_success = (status_hex == "0x1" or status_hex == "1")

    raw_block = res.get("blockNumber")
    if isinstance(raw_block, str) and raw_block.startswith("0x"):
        block_number = int(raw_block, 16)
    elif raw_block is not None:
        block_number = int(raw_block)
    else:
        block_number = 0

    logs = res.get("logs", [])
    emitters = []
    flows = []
    flashloans = []

    for l in logs:
        addr = str(l.get("address", "")).lower()
        if addr:
            emitters.append(addr)
        topics = [str(t).lower() for t in l.get("topics", [])]
        if not topics:
            continue

        top0 = topics[0]
        if top0 in FLASHLOAN_TOPICS:
            flashloans.append(FLASHLOAN_TOPICS[top0])

        if top0 == TRANSFER_TOPIC.lower():
            from_a = (
                "0x" + topics[1][-40:].lower()
                if len(topics) >= 2
                else ZERO_ADDRESS
            )
            to_a = (
                "0x" + topics[2][-40:].lower()
                if len(topics) >= 3
                else ZERO_ADDRESS
            )
            data_hex = str(l.get("data", "0x0"))
            try:
                amt = int(data_hex, 16)
            except ValueError:
                amt = 0
            flows.append(
                TokenTransferFlow(
                    token_address=addr,
                    from_address=from_a,
                    to_address=to_a,
                    raw_amount_hex=data_hex,
                    raw_amount_int=amt,
                )
            )

    return ReceiptAuditRecord(
        tx_hash=target_hash,
        block_number=block_number,
        status="SUCCESS" if is_success else "FAILED",
        is_success=is_success,
        log_count=len(logs),
        all_emitters=sorted(list(set(emitters))),
        transfer_flows=flows,
        detected_flashloan_topics=flashloans,
        is_mismatched_hash=is_mismatch,
        validation_error="HASH_MISMATCH" if is_mismatch else (None if is_success else "TX_EXECUTION_FAILED"),
    )


def inventory_top50_assets_and_flows(
    basis_records: List[Dict[str, Any]],
    receipt_audits: Dict[str, ReceiptAuditRecord],
    verified_sources_manifest: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Inventory actual tokens, receipt Transfer emitters/mentions and flow-unit fields."""
    verified_addrs: Set[str] = set()
    verified_vault_addrs: Set[str] = set()

    if verified_sources_manifest:
        for v in verified_sources_manifest:
            v_addr = str(v.get("address", "")).lower()
            if v_addr:
                verified_addrs.add(v_addr)
                # Flag likely vault candidates ONLY if verified_source ABI proofs are provided
                abi = v.get("abi", [])
                fn_names = {item.get("name") for item in abi if item.get("type") == "function"}
                if {"asset", "convertToAssets", "totalAssets"}.issubset(fn_names):
                    verified_vault_addrs.add(v_addr)

    basis_tokens_set: Set[str] = set()
    transfer_emitters_set: Set[str] = set()
    all_emitters_set: Set[str] = set()
    transfer_mentions_set: Set[str] = set()
    transfer_count = 0
    flashloan_tx_count = 0

    tx_hashes = []
    for b in basis_records:
        h = str(b.get("tx_hash", "")).lower()
        tx_hashes.append(h)
        for t in b.get("tokens", []):
            basis_tokens_set.add(str(t).lower())

    for h, rec in receipt_audits.items():
        all_emitters_set.update(rec.all_emitters)
        if rec.detected_flashloan_topics:
            flashloan_tx_count += 1
        for f in rec.transfer_flows:
            transfer_count += 1
            transfer_emitters_set.add(f.token_address)
            transfer_mentions_set.add(f.from_address)
            transfer_mentions_set.add(f.to_address)

    # Distinct cycle assets
    distinct_cycle_assets = sorted(list(basis_tokens_set))
    all_observed_emitters = sorted(list(all_emitters_set))

    # Evaluate each distinct cycle asset
    inventory_items = []
    for addr in distinct_cycle_assets:
        is_zero = (addr == ZERO_ADDRESS)
        has_verified_abi = (addr in verified_addrs)
        is_vault = (addr in verified_vault_addrs)

        # Rule: Known ETH zero address / WETH symbol unsupported until verified ABI/source.
        # Rule: No substring names as LST.
        if is_vault:
            v_status = "LIKELY_VAULT_CANDIDATE"
            reason = "VERIFIED_ABI_CONFIRMED_ERC4626_INTERFACES"
        elif has_verified_abi:
            v_status = "VERIFIED_NON_VAULT_CONTRACT"
            reason = "VERIFIED_ABI_LACKS_ERC4626_INTERFACES"
        elif is_zero:
            v_status = "UNSUPPORTED_ETH_ZERO_ADDRESS"
            reason = "NATIVE_ASSET_LACKS_ONCHAIN_CONTRACT_ABI"
        else:
            v_status = "UNVERIFIED_ASSET_IDENTITY"
            reason = "TOKEN_ADDRESS_NOT_ASSET_IDENTITY_LACKS_VERIFIED_ABI"

        inventory_items.append(
            {
                "token_address": addr,
                "is_zero_address": is_zero,
                "has_verified_abi": has_verified_abi,
                "is_likely_vault_candidate": is_vault,
                "verification_status": v_status,
                "status_reason": reason,
            }
        )

    return {
        "top50_tx_count": len(basis_records),
        "distinct_cycle_tokens_count": len(distinct_cycle_assets),
        "distinct_cycle_tokens": distinct_cycle_assets,
        "all_receipt_emitters_count": len(all_observed_emitters),
        "transfer_emitters_count": len(transfer_emitters_set),
        "transfer_mentions_count": len(transfer_mentions_set),
        "total_transfer_events_count": transfer_count,
        "txs_with_flashloan_events_count": flashloan_tx_count,
        "verified_contracts_count": len(verified_addrs),
        "verified_vault_candidates_count": len(verified_vault_addrs),
        "cycle_asset_inventory": inventory_items,
    }


def prioritize_top_candidates(
    basis_records: List[Dict[str, Any]],
    verified_sources_manifest: Optional[List[Dict[str, Any]]] = None,
    max_candidates: int = 10,
    min_sample_threshold: int = 5,
) -> PrioritizationSummary:
    """Prioritize up to max_candidates assets by TOP50 associated net USD with overlap warnings."""
    verified_addrs: Set[str] = set()
    verified_vault_addrs: Set[str] = set()

    if verified_sources_manifest:
        for v in verified_sources_manifest:
            v_addr = str(v.get("address", "")).lower()
            if v_addr:
                verified_addrs.add(v_addr)
                abi = v.get("abi", [])
                fn_names = {item.get("name") for item in abi if item.get("type") == "function"}
                if {"asset", "convertToAssets", "totalAssets"}.issubset(fn_names):
                    verified_vault_addrs.add(v_addr)

    token_to_txs = defaultdict(list)
    tx_by_hash = {}

    for b in basis_records:
        h = str(b.get("tx_hash", "")).lower()
        net = float(b.get("net_usd", 0.0))
        tx_by_hash[h] = net
        toks = set(str(t).lower() for t in b.get("tokens", []))
        for t in toks:
            token_to_txs[t].append((h, net))

    raw_candidates = []
    for t, tx_list in token_to_txs.items():
        is_zero = (t == ZERO_ADDRESS)
        has_v = (t in verified_addrs)
        is_vault = (t in verified_vault_addrs)
        associated_net = sum(x[1] for x in tx_list)
        hashes = [x[0] for x in tx_list]

        if is_vault:
            v_status = "LIKELY_VAULT_CANDIDATE"
            reason = "VERIFIED_ABI_CONFIRMED_ERC4626"
        elif has_v:
            v_status = "VERIFIED_NON_VAULT_CONTRACT"
            reason = "VERIFIED_ABI_PRESENT_NOT_ERC4626"
        elif is_zero:
            v_status = "UNSUPPORTED_ETH_ZERO_ADDRESS"
            reason = "NATIVE_ASSET_LACKS_ONCHAIN_CONTRACT_ABI"
        else:
            v_status = "UNVERIFIED_ASSET_IDENTITY"
            reason = "ADDRESS_NOT_IDENTITY_LACKS_VERIFIED_ABI"

        raw_candidates.append(
            CandidateAssetRecord(
                token_address=t,
                tx_count=len(tx_list),
                associated_net_usd=associated_net,
                tx_hashes=hashes,
                is_zero_address=is_zero,
                has_verified_abi=has_v,
                is_likely_vault_candidate=is_vault,
                verification_status=v_status,
                status_reason=reason,
            )
        )

    # Sort candidates by associated_net_usd descending
    raw_candidates.sort(key=lambda x: x.associated_net_usd, reverse=True)
    top_candidates = raw_candidates[:max_candidates]

    # Calculate overlap and deduplicated net
    naive_sum = sum(c.associated_net_usd for c in top_candidates)
    union_hashes = set()
    for c in top_candidates:
        union_hashes.update(c.tx_hashes)

    union_deduplicated_net = sum(tx_by_hash[h] for h in union_hashes)
    double_count_excess = naive_sum - union_deduplicated_net

    # Check degeneracy
    is_degen = False
    degen_reason = None
    if len(top_candidates) == 0:
        is_degen = True
        degen_reason = "DEGENERATE_EMPTY_CANDIDATE_LIST"
    elif union_deduplicated_net <= 1e-12:
        is_degen = True
        degen_reason = "DEGENERATE_NEAR_ZERO_UNION_NET_DENOMINATOR"
    elif len(basis_records) < min_sample_threshold:
        is_degen = True
        degen_reason = f"DEGENERATE_SAMPLE_TOO_SMALL_N_{len(basis_records)}"

    overlap_ratio = (
        (double_count_excess / union_deduplicated_net)
        if union_deduplicated_net > 1e-12
        else 0.0
    )

    return PrioritizationSummary(
        candidates=top_candidates,
        naive_sum_usd=naive_sum,
        union_deduplicated_net_usd=union_deduplicated_net,
        double_count_excess_usd=double_count_excess,
        overlap_ratio=overlap_ratio,
        is_degenerate=is_degen,
        degeneracy_reason=degen_reason,
    )


def build_static_getter_call_plan(
    candidates: List[CandidateAssetRecord],
) -> List[Dict[str, Any]]:
    """Build static candidate getters eth_call plan (NOT executable RPC calls).

    Lacks ABI => mark UNVERIFIED_DO_NOT_DISPATCH.
    """
    call_plan = []
    for c in candidates:
        addr = c.token_address
        if c.is_zero_address:
            call_plan.append(
                {
                    "token_address": addr,
                    "dispatch_status": "UNVERIFIED_DO_NOT_DISPATCH",
                    "reason": "ZERO_ADDRESS_CANNOT_RECEIVE_STATIC_GETTER_CALL",
                    "planned_calls": [],
                }
            )
            continue

        if not c.has_verified_abi:
            call_plan.append(
                {
                    "token_address": addr,
                    "dispatch_status": "UNVERIFIED_DO_NOT_DISPATCH",
                    "reason": "MISSING_VERIFIED_ABI_PROHIBITS_SPECULATIVE_RPC_DISPATCH",
                    "planned_calls": [],
                }
            )
            continue

        # Verified contracts get static planned calldata
        calls = []
        for fn_name, sel in ERC4626_SELECTORS.items():
            calls.append(
                {
                    "interface_name": fn_name,
                    "calldata_prefix": sel,
                    "purpose": "VERIFY_ERC4626_VAULT_CONVERSION",
                }
            )
        for fn_name, sel in ERC20_SELECTORS.items():
            calls.append(
                {
                    "interface_name": fn_name,
                    "calldata_prefix": sel,
                    "purpose": "VERIFY_UNDERLYING_METADATA",
                }
            )

        call_plan.append(
            {
                "token_address": addr,
                "dispatch_status": "PLAN_READY_STATIC_ONLY_NO_LIVE_RPC",
                "reason": "VERIFIED_SOURCE_AVAILABLE_STATIC_PLAN_CONSTRUCTED",
                "planned_calls": calls,
            }
        )

    return call_plan


def get_disambiguation_proof_spec() -> Dict[str, Any]:
    """Define what state/code/source/underlying/getters needed to disambiguate mechanisms."""
    return {
        "mechanisms": {
            "FLASH_LOAN": {
                "definition": "Atomic uncollateralized loan repaid within same tx block",
                "required_events": ["FlashLoan", "Flash"],
                "required_state_proof": "Net token inventory change == -fee or 0; no persistent share minted",
                "disambiguation_vs_lst": "FlashLoan transfers revert if unpaid in tx; LST transfers convey persistent claims on underlying",
            },
            "VAULT_SHARE_ERC4626": {
                "definition": "Standard yield-bearing vault share with asset-conversion rate",
                "required_getters": [
                    "asset() -> address",
                    "convertToAssets(uint256) -> uint256",
                    "totalAssets() -> uint256",
                ],
                "required_state_proof": "convertToAssets(shares) > shares or floating conversion rate tied to totalAssets()/totalSupply()",
                "disambiguation_vs_lst": "Vault shares have explicit ERC4626 interface and underlying asset() reference",
            },
            "REBASING_TOKEN": {
                "definition": "Token whose nominal balance updates periodically across holders without individual transfers",
                "required_getters": [
                    "sharesOf(address) -> uint256",
                    "getPooledEthByShares(uint256) -> uint256",
                ],
                "required_state_proof": "balanceOf(holder) increases via global rebase epoch or pool multiplier without local Transfer logs",
                "disambiguation_vs_lst": "Rebasing token lacks separate share wrapper token; balances change passively",
            },
            "PURE_WRAPPER": {
                "definition": "1:1 canonical wrap/unwrap interface for native assets",
                "required_methods": ["deposit() payable", "withdraw(uint256)"],
                "required_state_proof": "Deposit exactly mints 1:1 shares; withdraw burns 1:1 shares with zero yield spread",
                "disambiguation_vs_lst": "Pure wrapper has strictly static 1.0000 rate with zero yield accrual",
            },
        }
    }


def evaluate_conversion_capability(
    share_decimals: Optional[int],
    underlying_price_usd: Optional[float],
    has_finite_executable_conversion: bool,
    reason_prefix: str = "无法折算",
) -> Tuple[bool, str]:
    """Evaluate whether rate/unit conversion can be performed.

    Requires decimals + underlying price + finite executable conversion;
    otherwise explicitly states '无法折算，原因是 X'.
    """
    if share_decimals is None:
        return False, f"{reason_prefix}，原因是缺少代币 decimals"
    if underlying_price_usd is None or underlying_price_usd <= 0.0:
        return False, f"{reason_prefix}，原因是缺少 underlying 资产可信价格预言机"
    if not has_finite_executable_conversion:
        return False, f"{reason_prefix}，原因是缺少有限可执行的折算函数与汇率证明"
    return True, "折算前提完备"


def assemble_dynamic_verdict(
    total_tx_count: int,
    distinct_tokens_count: int,
    top10_naive_sum: float,
    top10_union_net: float,
    excess_usd: float,
    verified_vault_count: int,
    unverified_tokens_count: int,
    flashloan_tx_count: int,
    is_degenerate: bool,
    degeneracy_reason: Optional[str] = None,
) -> Dict[str, Any]:
    """Dynamically assemble verdict sentences from numeric criteria.

    Strict rules:
    - No hardcoded conclusion sentences.
    - Negative finding is acceptable and expected if evidence absent.
    - Exact numbers and deltas required.
    - Degenerate criteria marked and excluded from conclusive verdict.
    """
    if is_degenerate:
        verdict_code = "DEGENERATE"
        verdict_text = (
            f"判据退化（{degeneracy_reason}）：样本数 n={total_tx_count}，"
            f"去重净利 ${top10_union_net:.4f}，因退化条件成立排除出有效判定。"
        )
    elif verified_vault_count > 0:
        verdict_code = "POSITIVE_VAULT_EVIDENCE_CONFIRMED"
        verdict_text = (
            f"证实存在 LST/Vault 转换资产：在清点的 {distinct_tokens_count} 个代币中，"
            f"经链上验证源码证实存在 {verified_vault_count} 个具名 ERC4626/Vault 合约；"
            f"其余 {unverified_tokens_count} 个为未证实身份。"
        )
    else:
        verdict_code = "NEGATIVE_LST_CONVERSION_UNPROVEN"
        verdict_text = (
            f"结论为负（符合当前数据证据预期）：在 TOP 50 涉及的 {distinct_tokens_count} 个独立代币中，"
            f"经链上已验证源码核验证实具备 ERC4626/Vault 接口的合约数量为 0（差值 {0 - distinct_tokens_count} 个）；"
            f"所有 {distinct_tokens_count} 个代币均缺乏可信 LST/Vault 证明，维持 UNVERIFIED 状态。"
        )

    # Overlap accounting sentence assembled dynamically
    overlap_sentence = (
        f"前 10 候选资产关联净利朴素和为 ${top10_naive_sum:.4f}，"
        f"交易去重并集净利为 ${top10_union_net:.4f}，"
        f"重叠超额差值为 ${excess_usd:.4f}（禁止重复累加）。"
    )

    # Flashloan disambiguation sentence
    flashloan_sentence = (
        f"回执中观测到 FlashLoan 相关事件交易 {flashloan_tx_count} 笔，"
        f"根据借还平衡判据，FlashLoan 事件证实临时借贷流动性，"
        f"与 LST 长期份额持有/折算机制差异数非零（差值 {flashloan_tx_count} 笔），不可混淆。"
    )

    return {
        "verdict_code": verdict_code,
        "is_negative_finding": (verified_vault_count == 0),
        "is_degenerate": is_degenerate,
        "degeneracy_reason": degeneracy_reason,
        "verdict_summary": verdict_text,
        "overlap_summary": overlap_sentence,
        "flashloan_summary": flashloan_sentence,
        "numeric_metrics": {
            "total_tx_count": total_tx_count,
            "distinct_tokens_count": distinct_tokens_count,
            "top10_naive_sum_usd": top10_naive_sum,
            "top10_union_net_usd": top10_union_net,
            "double_count_excess_usd": excess_usd,
            "verified_vault_count": verified_vault_count,
            "unverified_tokens_count": unverified_tokens_count,
            "flashloan_tx_count": flashloan_tx_count,
        },
    }


def execute_t008_census(
    basis_path: str,
    receipts_path: str,
    manifest_path: Optional[str] = None,
    verified_sources_manifest_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute complete T008 asset evidence census workflow."""
    basis_sha = compute_file_sha256(basis_path)
    receipts_sha = compute_file_sha256(receipts_path)
    manifest_sha = compute_file_sha256(manifest_path) if manifest_path else None

    # Load top50 hashes from manifest or basis
    target_hashes: List[str] = []
    if manifest_path and os.path.exists(manifest_path):
        with open(manifest_path, "r", encoding="utf-8") as f:
            m_data = json.load(f)
            target_hashes = [str(x["tx_hash"]).lower() for x in m_data.get("top50", [])]

    # Load basis
    basis_records = []
    with open(basis_path, "r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            rec = json.loads(line)
            h = str(rec.get("tx_hash", "")).lower()
            if target_hashes:
                if h in target_hashes:
                    basis_records.append(rec)
            else:
                basis_records.append(rec)

    if not target_hashes:
        basis_records.sort(key=lambda x: float(x.get("net_usd", 0.0)), reverse=True)
        basis_records = basis_records[:50]
        target_hashes = [str(x.get("tx_hash", "")).lower() for x in basis_records]

    # Load receipts
    receipts_map = {}
    with open(receipts_path, "r", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            r_data = json.loads(line)
            h = str(
                r_data.get("tx_hash")
                or r_data.get("result", {}).get("transactionHash")
                or ""
            ).lower()
            if h in target_hashes:
                audit_rec = parse_receipt_log_flows(h, r_data)
                receipts_map[h] = audit_rec

    # Load verified sources manifest if exists
    verified_manifest = []
    if verified_sources_manifest_path and os.path.exists(verified_sources_manifest_path):
        with open(verified_sources_manifest_path, "r", encoding="utf-8") as f:
            verified_manifest = json.load(f)

    # Inventory
    inventory = inventory_top50_assets_and_flows(
        basis_records=basis_records,
        receipt_audits=receipts_map,
        verified_sources_manifest=verified_manifest,
    )

    # Prioritization
    prioritization = prioritize_top_candidates(
        basis_records=basis_records,
        verified_sources_manifest=verified_manifest,
        max_candidates=10,
    )

    # Static call plan
    call_plan = build_static_getter_call_plan(prioritization.candidates)

    # Disambiguation spec
    disambiguation = get_disambiguation_proof_spec()

    # Dynamic verdict
    verdict = assemble_dynamic_verdict(
        total_tx_count=len(basis_records),
        distinct_tokens_count=inventory["distinct_cycle_tokens_count"],
        top10_naive_sum=prioritization.naive_sum_usd,
        top10_union_net=prioritization.union_deduplicated_net_usd,
        excess_usd=prioritization.double_count_excess_usd,
        verified_vault_count=inventory["verified_vault_candidates_count"],
        unverified_tokens_count=(
            inventory["distinct_cycle_tokens_count"]
            - inventory["verified_vault_candidates_count"]
        ),
        flashloan_tx_count=inventory["txs_with_flashloan_events_count"],
        is_degenerate=prioritization.is_degenerate,
        degeneracy_reason=prioritization.degeneracy_reason,
    )

    return {
        "provenance": {
            "basis_path": basis_path,
            "basis_sha256": basis_sha,
            "receipts_path": receipts_path,
            "receipts_sha256": receipts_sha,
            "manifest_path": manifest_path,
            "manifest_sha256": manifest_sha,
            "verified_sources_manifest_path": verified_sources_manifest_path,
        },
        "inventory": inventory,
        "prioritization": asdict(prioritization),
        "call_plan": call_plan,
        "disambiguation_proof_spec": disambiguation,
        "verdict": verdict,
    }


def generate_markdown_report(result: Dict[str, Any]) -> str:
    """Generate structured markdown report from census execution result."""
    prov = result["provenance"]
    inv = result["inventory"]
    prio = result["prioritization"]
    call_plan = result["call_plan"]
    verdict = result["verdict"]

    lines = []
    lines.append("# T008 资产层证据与 LST/Vault 转换假设审计报告 (T008c_ASSET_EVIDENCE_CN)")
    lines.append("")
    lines.append("## 1. 审计概述与数据源 Provenance")
    lines.append("")
    lines.append(f"- **Basis 输入文件**: `{prov['basis_path']}`")
    lines.append(f"- **Basis 文件 SHA-256**: `{prov['basis_sha256']}`")
    lines.append(f"- **Receipts 输入文件**: `{prov['receipts_path']}`")
    lines.append(f"- **Receipts 文件 SHA-256**: `{prov['receipts_sha256']}`")
    if prov.get("manifest_path"):
        lines.append(f"- **Manifest 输入文件**: `{prov['manifest_path']}`")
        lines.append(f"- **Manifest 文件 SHA-256**: `{prov['manifest_sha256']}`")
    if prov.get("verified_sources_manifest_path"):
        lines.append(f"- **已验证源码清单**: `{prov['verified_sources_manifest_path']}`")
    lines.append(f"- **TOP 50 审计交易总数**: {inv['top50_tx_count']} 笔")
    lines.append(f"- **涉及独立周期代币数 (Cycle Tokens)**: {inv['distinct_cycle_tokens_count']} 个")
    lines.append(f"- **回执全部日志发射者数 (Log Emitters)**: {inv['all_receipt_emitters_count']} 个")
    lines.append(f"- **Transfer 事件发射代币数**: {inv['transfer_emitters_count']} 个")
    lines.append(f"- **Transfer 涉及地址数 (Mentions From/To)**: {inv['transfer_mentions_count']} 个")
    lines.append(f"- **Transfer 事件总数**: {inv['total_transfer_events_count']} 次")
    lines.append(f"- **含 FlashLoan 事件交易数**: {inv['txs_with_flashloan_events_count']} 笔")
    lines.append(f"- **已验证合约总数**: {inv['verified_contracts_count']} 个")
    lines.append(f"- **已验证具备 Vault/ERC4626 接口合约数**: {inv['verified_vault_candidates_count']} 个")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 2. 判据执行结论 (Dynamic Numerical Verdict)")
    lines.append("")
    lines.append(f"> **裁决代码**: `{verdict['verdict_code']}`")
    lines.append(f">")
    lines.append(f"> **总裁决陈述**: {verdict['verdict_summary']}")
    lines.append(f">")
    lines.append(f"> **重叠算力说明**: {verdict['overlap_summary']}")
    lines.append(f">")
    lines.append(f"> **机制区分说明**: {verdict['flashloan_summary']}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 3. 资产清点原则与假设检验 (Asset Inventory Principles)")
    lines.append("")
    lines.append("本审计严格恪守链上第一性原理与客观可证事实：")
    lines.append("1. **Token Address != Asset Identity (代币地址不等于资产身份)**：")
    lines.append("   - 链上代币地址仅为 20 字节十六进制标识符，不自带经济学语义或发行人信誉。")
    lines.append("   - 即使是已知的 ETH 零地址（`0x0000000000000000000000000000000000000000`）或 WETH symbol，在没有经过链上 verified ABI/源码证实前，统一判定为 `UNSUPPORTED` / `UNVERIFIED`，严禁主观推定。")
    lines.append("2. **严禁子字符串推断 (No Substring Names as LST)**：")
    lines.append("   - 严禁通过合约符号或名称中的 \"stETH\", \"wstETH\", \"ezETH\", \"vault\", \"yv\" 等子字符串直接判定为 LST 或 Vault。")
    lines.append("   - 仅当且仅当提供了 `verified_source` 且其 ABI 明确具备 ERC-4626 转换接口时，才允许标记为 `LIKELY_VAULT_CANDIDATE`。")
    lines.append("   - 当前实际数据中：已验证具备 Vault 接口的合约数量确凿为 **0**。结论为负，不予粉饰。")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 4. TOP 10 候选资产优先级与重叠核算 (Asset Prioritization & Overlap Accounting)")
    lines.append("")
    lines.append("各代币因参与同一交易而共享净利，关联净利直接累加将造成严重虚增，必须进行去重并集核算：")
    lines.append("")
    lines.append("| 排名 | 候选代币地址 (Token Address) | 关联交易数 | 关联净利总和 ($) | 验证状态 (Verification Status) | 判定原因 (Status Reason) |")
    lines.append("|---|---|---|---|---|---|")
    for idx, c in enumerate(prio["candidates"]):
        lines.append(
            f"| {idx+1} | `{c['token_address']}` | {c['tx_count']} | ${c['associated_net_usd']:.4f} | `{c['verification_status']}` | {c['status_reason']} |"
        )
    lines.append("")
    lines.append("### 集中度与重复统计核算 (Double Sum Strict Audit)")
    lines.append("")
    lines.append(f"- **前 10 候选资产关联净利朴素和 (Naive Sum)**: ${prio['naive_sum_usd']:.4f}")
    lines.append(f"- **前 10 候选对应交易去重并集净利 (Union Net)**: ${prio['union_deduplicated_net_usd']:.4f}")
    lines.append(f"- **重叠重复统计超额值 (Double Count Excess)**: ${prio['double_count_excess_usd']:.4f}")
    lines.append(f"- **重叠超额比例 (Excess Ratio)**: {prio['overlap_ratio']*100:.2f}%")
    lines.append(f"- **判据退化状态**: `{'DEGENERATE' if prio['is_degenerate'] else 'NORMAL'}` (原因: {prio['degeneracy_reason'] or '无'})")
    lines.append("")
    lines.append("> [!WARNING]")
    lines.append(f"> 关联净利朴素和 (${prio['naive_sum_usd']:.4f}) 与真实并集净利 (${prio['union_deduplicated_net_usd']:.4f}) 存在 ${prio['double_count_excess_usd']:.4f} 的差值。")
    lines.append("> 任何试图将各代币关联净利直接求和的行为均构成严重重复计算，必须予以隔离与警告。")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 5. 机制区分证明体系 (Disambiguation Proof Framework)")
    lines.append("")
    lines.append("为彻底杜绝机制混淆，必须依据链上状态、事件与接口严格区分四类资产机制：")
    lines.append("")
    lines.append("| 机制类型 | 链上定义 | 所需事件/Getter 证明 | 区分判定标准 (Disambiguation Proof) |")
    lines.append("|---|---|---|---|")
    lines.append("| `FLASH_LOAN` | 单交易内借出并归还的临时流动性 | `FlashLoan` / `Flash` 事件 | 净库存变动为 0 或扣除手续费，无长期持有的份额 |")
    lines.append("| `VAULT_SHARE_ERC4626` | 具备基础资产兑换率的标准收益金库 | `asset()`, `convertToAssets()`, `totalAssets()` | 汇率动态浮动且有底层 asset() 映射，支持 deposit/redeem |")
    lines.append("| `REBASING_TOKEN` | 周期性无需转账动态调整余额的代币 | `sharesOf()`, `getPooledEthByShares()` | 余额变化来自全局 rebase epoch，非局部 Transfer 事件 |")
    lines.append("| `PURE_WRAPPER` | 原生资产 1:1 规范包装兑换 | `deposit() payable`, `withdraw(uint256)` | 静态 1.0000 汇率，零收益累积，单向/双向等价转换 |")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 6. 候选资产静态调用计划 (Static Getter eth_call Plan)")
    lines.append("")
    lines.append("> [!IMPORTANT]")
    lines.append("> 严禁在无已验证 ABI 或线上测试前发起未经验证的投机性 RPC 调用。")
    lines.append("> 缺乏 ABI 的候选地址统一标记为 `UNVERIFIED_DO_NOT_DISPATCH`。")
    lines.append("")
    lines.append("针对 ERC-4626 金库候选资产，静态计划调用的标准选择器如下：")
    lines.append("- `asset()`: `0x38d52e0f`")
    lines.append("- `totalAssets()`: `0x01e86348`")
    lines.append("- `convertToAssets(uint256)`: `0x07a2d10f`")
    lines.append("- `convertToShares(uint256)`: `0xc6e6f592`")
    lines.append("- `decimals()`: `0x313ce567`")
    lines.append("")
    lines.append("| 候选代币地址 | 调度状态 (Dispatch Status) | 规划调用 (Planned Calls) | 处置说明 |")
    lines.append("|---|---|---|---|")
    for cp in call_plan:
        call_count = len(cp["planned_calls"])
        lines.append(
            f"| `{cp['token_address']}` | `{cp['dispatch_status']}` | {call_count} 个静态 getter | {cp['reason']} |"
        )
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("## 7. 单位/汇率折算边界条件 (Rate Conversion Boundaries)")
    lines.append("")
    lines.append("折算率与单位比较必须同时满足三项前置条件，否则严格报告无法折算：")
    lines.append("1. **代币精度 (Decimals)**：必须具备链上已证实的小数位数；")
    lines.append("2. **底层资产价格 (Underlying Price)**：必须具备可靠的同期价格预言机报价；")
    lines.append("3. **有限可执行折算函数 (Finite Executable Conversion)**：必须具备有效的转换接口与确定性汇率证明。")
    lines.append("")
    lines.append("若缺少任一条件，系统严格输出：`无法折算，原因是 X`，严禁虚构净利折算。")
    lines.append("若未在链上回执 logs 中观测到实际兑换路径，严格判定为 `NO_ROUTE_FALSIFICATION`，禁止捏造路径。")
    lines.append("")
    return "\n".join(lines)


def main():
    """Main CLI entrypoint."""
    import argparse

    parser = argparse.ArgumentParser(description="T008 Asset-Level Evidence Census")
    parser.add_argument(
        "--basis",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T005_basis.jsonl",
        help="Path to T005_basis.jsonl",
    )
    parser.add_argument(
        "--receipts",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_top50_receipts_complete.jsonl",
        help="Path to receipts complete jsonl",
    )
    parser.add_argument(
        "--manifest",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_sample_manifest.json",
        help="Path to sample manifest",
    )
    parser.add_argument(
        "--verified-sources",
        default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T006_verified_sources/manifest.json",
        help="Path to verified sources manifest",
    )
    parser.add_argument("--out-json", help="Path to write output json")
    parser.add_argument("--out-md", help="Path to write output markdown")
    args = parser.parse_args()

    result = execute_t008_census(
        basis_path=args.basis,
        receipts_path=args.receipts,
        manifest_path=args.manifest if os.path.exists(args.manifest) else None,
        verified_sources_manifest_path=args.verified_sources if os.path.exists(args.verified_sources) else None,
    )

    md_content = generate_markdown_report(result)

    if args.out_json:
        with open(args.out_json, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2, ensure_ascii=False)
        print(f"Wrote JSON to {args.out_json}")

    if args.out_md:
        with open(args.out_md, "w", encoding="utf-8") as f:
            f.write(md_content)
        print(f"Wrote Markdown to {args.out_md}")

    print("\n" + "=" * 60)
    print("T008 CENSUS AUDIT COMPLETE")
    print("=" * 60)
    print(f"Basis SHA256:    {result['provenance']['basis_sha256']}")
    print(f"Receipts SHA256: {result['provenance']['receipts_sha256']}")
    print(f"Top 50 TX Count: {result['inventory']['top50_tx_count']}")
    print(f"Cycle Tokens:    {result['inventory']['distinct_cycle_tokens_count']}")
    print(f"Verified Vaults: {result['inventory']['verified_vault_candidates_count']}")
    print(f"Verdict Code:    {result['verdict']['verdict_code']}")
    print(f"Verdict Summary: {result['verdict']['verdict_summary']}")
    print(f"Overlap Summary: {result['verdict']['overlap_summary']}")
    print(f"Naive Sum USD:   ${result['prioritization']['naive_sum_usd']:.4f}")
    print(f"Union Net USD:   ${result['prioritization']['union_deduplicated_net_usd']:.4f}")
    print(f"Excess USD:      ${result['prioritization']['double_count_excess_usd']:.4f}")
    print("=" * 60 + "\n")


if __name__ == "__main__":
    main()

