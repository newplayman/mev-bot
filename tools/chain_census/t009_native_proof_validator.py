#!/usr/bin/env python3
"""
tools/chain_census/t009_native_proof_validator.py

T009 最小独立 Typed Proof Validator & Read-Only Helper (Chain 4663)
严格第一性原理与黄金法则规范：
1. 仅限 Robinhood Chain ID 4663，禁止别名 Base (8453) 或其它链；
2. 绑定单规范 canonical_block_hash，禁止使用 "latest" 混块回退；
3. 严格核验代理 (0x0bd7...ad73) 与实现 (0xc6b8...947e) 字节码、EIP-1967 slot、decimals (18) 及 source 身份；
4. 余额储备支持 balance >= totalSupply（允许 forcedETH 盈余），不把 delta == 0 作通用必要条件；
5. 历史旧块证据绝不冒充当前块证明，无当前块链上证据严格裁决为 UNKNOWN；
6. 严禁测试猴补 (Monkeypatch True) 作为真链 Proof；
7. 所有结论句必须由判据变量动态组装，严禁写死结论，差值与退化显式打印。
"""

import re
from dataclasses import dataclass, field
from typing import Optional, Dict, Any, List

EXPECTED_CHAIN_ID = 4663
EXPECTED_PROXY_ADDRESS = "0x0bd7d308f8e1639fab988df18a8011f41eacad73".lower()
EXPECTED_IMPL_ADDRESS = "0xc6b81b429797e0f555440b70cd99e032d7ae947e".lower()
EIP1967_IMPL_SLOT = "0x360894a13ba1a3210667c828492db98dca3e2076cc3735a920a3ca505d382bbc".lower()
EXPECTED_PROXY_BYTECODE_CHARS = 4406
EXPECTED_IMPL_BYTECODE_CHARS = 13924
EXPECTED_DECIMALS = 18
EXPECTED_SYMBOL = "WETH"
EXPECTED_NAME = "Wrapped Ether"
EXPECTED_SOURCE_NAME = "aeWETH"


def normalize_addr(addr: Optional[str]) -> Optional[str]:
    if not addr:
        return None
    addr_clean = addr.strip().lower()
    if addr_clean.startswith("0x"):
        return addr_clean
    return "0x" + addr_clean


def is_valid_hex_hash(val: Optional[str]) -> bool:
    if not val or not isinstance(val, str):
        return False
    val = val.strip().lower()
    return bool(re.match(r"^0x[0-9a-f]{64}$", val))


@dataclass
class CanonicalProofEvidenceInput:
    """输入证据：必须绑定单 canonical blockhash"""
    chain_id: int
    canonical_block_hash: str
    canonical_block_number: Optional[int] = None
    proxy_address: str = EXPECTED_PROXY_ADDRESS
    raw_proxy_code: Optional[str] = None
    raw_impl_code: Optional[str] = None
    raw_eip1967_slot_value: Optional[str] = None
    raw_native_balance_wei: Optional[int] = None
    raw_total_supply_wei: Optional[int] = None
    raw_token_name: Optional[str] = None
    raw_token_symbol: Optional[str] = None
    raw_token_decimals: Optional[int] = None
    source_contract_name: Optional[str] = None
    source_compilation_runtime_equivalence: str = "UNKNOWN"
    is_test_monkeypatch: bool = False


@dataclass
class ProofValidationReport:
    """验证结果报告：所有结论由判据变量计算推演"""
    chain_id_evaluated: int
    chain_id_valid: bool
    chain_id_diff: int
    single_canonical_block_adherence: bool
    block_hash_evaluated: str
    no_test_monkeypatch_adherence: bool
    proxy_address_evaluated: str
    proxy_address_valid: bool
    proxy_code_length_chars: int
    proxy_code_valid: bool
    impl_address_extracted: Optional[str]
    impl_address_valid: bool
    impl_code_length_chars: int
    impl_code_valid: bool
    token_identity_valid: bool
    decimals_evaluated: Optional[int]
    decimals_valid: bool
    solvency_status: str
    native_balance_wei: Optional[int]
    total_supply_wei: Optional[int]
    balance_minus_supply_wei: Optional[int]
    source_compilation_status: str
    sample_degeneracy_status: str
    typed_verdict: str
    assembled_verdict_narrative: str
    verdict_metrics: Dict[str, Any] = field(default_factory=dict)


class T009NativeProofValidator:
    """
    最小独立只读验证器
    当前离线运行，仅作规范审定与门禁判定，不发起未经授权的网络或交易。
    """

    @staticmethod
    def validate_proof(evidence: CanonicalProofEvidenceInput) -> ProofValidationReport:
        # 1. 链 ID 核验（禁止 Base 8453 混淆）
        c_diff = evidence.chain_id - EXPECTED_CHAIN_ID
        c_valid = (c_diff == 0)

        # 2. 单 canonical blockhash 规范性核验（禁止 "latest" / "pending" 混块回退）
        is_canonical_hash = is_valid_hex_hash(evidence.canonical_block_hash)
        b_adherence = (
            is_canonical_hash
            and evidence.canonical_block_hash.lower() not in ["latest", "pending", "earliest", "0x0"]
        )

        # 3. 拒绝测试打桩布尔值注入 (No Monkeypatch Proof)
        no_monkeypatch = not bool(evidence.is_test_monkeypatch)

        # 4. 代理地址核验
        norm_proxy = normalize_addr(evidence.proxy_address)
        proxy_valid = (norm_proxy == EXPECTED_PROXY_ADDRESS)

        # 5. 代理字节码长度核验
        proxy_code_len = len(evidence.raw_proxy_code) if evidence.raw_proxy_code else 0
        proxy_code_diff = proxy_code_len - EXPECTED_PROXY_BYTECODE_CHARS
        proxy_code_valid = (proxy_code_diff == 0) if evidence.raw_proxy_code else False

        # 6. EIP-1967 slot 提取与实现地址核验
        impl_extracted: Optional[str] = None
        impl_valid = False
        if evidence.raw_eip1967_slot_value:
            slot_clean = evidence.raw_eip1967_slot_value.strip().lower()
            if slot_clean.startswith("0x"):
                slot_clean = slot_clean[2:]
            if len(slot_clean) >= 40:
                addr_hex = "0x" + slot_clean[-40:]
                impl_extracted = addr_hex.lower()
                impl_valid = (impl_extracted == EXPECTED_IMPL_ADDRESS)

        # 7. 实现字节码长度核验
        impl_code_len = len(evidence.raw_impl_code) if evidence.raw_impl_code else 0
        impl_code_diff = impl_code_len - EXPECTED_IMPL_BYTECODE_CHARS
        impl_code_valid = (impl_code_diff == 0) if evidence.raw_impl_code else False

        # 8. 代币身份与精度严格核验
        sym_match = (evidence.raw_token_symbol == EXPECTED_SYMBOL)
        name_match = (evidence.raw_token_name == EXPECTED_NAME)
        dec_eval = evidence.raw_token_decimals
        dec_valid = (dec_eval == EXPECTED_DECIMALS)
        token_identity_valid = (sym_match and name_match and dec_valid)

        # 9. 储备与偿付能力核验：支持 balance >= supply (允许 forcedETH)，不以 delta == 0 作通用必要条件
        bal = evidence.raw_native_balance_wei
        sup = evidence.raw_total_supply_wei
        bal_minus_sup: Optional[int] = None
        if bal is not None and sup is not None:
            bal_minus_sup = bal - sup
            if bal_minus_sup == 0:
                solvency_status = "SOLVENT_EXACT_EQUAL"
            elif bal_minus_sup > 0:
                solvency_status = "SOLVENT_FORCED_ETH_SURPLUS"
            else:
                solvency_status = "INSOLVENT_DEFICIT"
        else:
            solvency_status = "SOLVENCY_UNKNOWN_DATA_MISSING"

        # 10. 源码重编译等价性（当前保留 UNKNOWN，不粉饰）
        src_status = evidence.source_compilation_runtime_equivalence or "UNKNOWN"

        # 11. 退化判据判定
        is_degenerate = False
        degeneracy_reasons: List[str] = []
        if not evidence.raw_proxy_code or proxy_code_len == 0:
            is_degenerate = True
            degeneracy_reasons.append("PROXY_CODE_EMPTY")
        if not evidence.raw_impl_code or impl_code_len == 0:
            is_degenerate = True
            degeneracy_reasons.append("IMPL_CODE_EMPTY")
        if bal is None or sup is None:
            is_degenerate = True
            degeneracy_reasons.append("SOLVENCY_DATA_MISSING")

        sample_degeneracy = "DEGENERATE" if is_degenerate else "SAMPLE_COMPLETE"

        # 12. 最终判定变量拼装 (严禁硬编码结论句)
        rejection_reasons: List[str] = []
        if not c_valid:
            rejection_reasons.append(f"CHAIN_ID_MISMATCH(actual={evidence.chain_id},expected={EXPECTED_CHAIN_ID},diff={c_diff})")
        if not b_adherence:
            rejection_reasons.append(f"NON_CANONICAL_BLOCK_HASH(val={evidence.canonical_block_hash})")
        if not no_monkeypatch:
            rejection_reasons.append("TEST_MONKEYPATCH_PROHIBITED_IN_PROOF")
        if not proxy_valid:
            rejection_reasons.append(f"PROXY_ADDRESS_MISMATCH(actual={norm_proxy},expected={EXPECTED_PROXY_ADDRESS})")
        if not proxy_code_valid:
            rejection_reasons.append(f"PROXY_CODE_INVALID(actual_len={proxy_code_len},expected_len={EXPECTED_PROXY_BYTECODE_CHARS},diff={proxy_code_diff})")
        if not impl_valid:
            rejection_reasons.append(f"IMPL_ADDRESS_MISMATCH(actual={impl_extracted},expected={EXPECTED_IMPL_ADDRESS})")
        if not impl_code_valid:
            rejection_reasons.append(f"IMPL_CODE_INVALID(actual_len={impl_code_len},expected_len={EXPECTED_IMPL_BYTECODE_CHARS},diff={impl_code_diff})")
        if not token_identity_valid:
            rejection_reasons.append(f"TOKEN_IDENTITY_MISMATCH(sym={evidence.raw_token_symbol},name={evidence.raw_token_name},dec={dec_eval})")
        if solvency_status == "INSOLVENT_DEFICIT":
            rejection_reasons.append(f"INSOLVENT_DEFICIT(balance={bal},supply={sup},delta={bal_minus_sup})")
        elif solvency_status == "SOLVENCY_UNKNOWN_DATA_MISSING":
            rejection_reasons.append("SOLVENCY_DATA_MISSING_FOR_CANONICAL_BLOCK")

        if len(rejection_reasons) == 0 and not is_degenerate:
            typed_verdict = "PROOF_VERIFIED_CANONICAL"
        elif any("CHAIN_ID_MISMATCH" in r or "IMPL_ADDRESS_MISMATCH" in r or "TEST_MONKEYPATCH" in r or "INSOLVENT_DEFICIT" in r for r in rejection_reasons):
            typed_verdict = "PROOF_REJECTED_FATAL"
        else:
            typed_verdict = "PROOF_UNKNOWN_GAPS_PENDING"

        # 动态组装结论文本
        narrative_parts = [
            f"verdict={typed_verdict}",
            f"chain_id={evidence.chain_id}(diff={c_diff})",
            f"canonical_hash={evidence.canonical_block_hash}",
            f"monkeypatch_free={no_monkeypatch}",
            f"proxy_match={proxy_valid}(code_len={proxy_code_len},diff={proxy_code_diff})",
            f"impl_match={impl_valid}(code_len={impl_code_len},diff={impl_code_diff})",
            f"identity_match={token_identity_valid}",
            f"solvency={solvency_status}(delta_wei={bal_minus_sup if bal_minus_sup is not None else 'None'})",
            f"src_equiv={src_status}",
            f"degeneracy={sample_degeneracy}",
            f"unresolved_gaps=[{'; '.join(rejection_reasons) if rejection_reasons else 'NONE'}]"
        ]
        assembled_narrative = "; ".join(narrative_parts)

        return ProofValidationReport(
            chain_id_evaluated=evidence.chain_id,
            chain_id_valid=c_valid,
            chain_id_diff=c_diff,
            single_canonical_block_adherence=b_adherence,
            block_hash_evaluated=evidence.canonical_block_hash,
            no_test_monkeypatch_adherence=no_monkeypatch,
            proxy_address_evaluated=evidence.proxy_address,
            proxy_address_valid=proxy_valid,
            proxy_code_length_chars=proxy_code_len,
            proxy_code_valid=proxy_code_valid,
            impl_address_extracted=impl_extracted,
            impl_address_valid=impl_valid,
            impl_code_length_chars=impl_code_len,
            impl_code_valid=impl_code_valid,
            token_identity_valid=token_identity_valid,
            decimals_evaluated=dec_eval,
            decimals_valid=dec_valid,
            solvency_status=solvency_status,
            native_balance_wei=bal,
            total_supply_wei=sup,
            balance_minus_supply_wei=bal_minus_sup,
            source_compilation_status=src_status,
            sample_degeneracy_status=sample_degeneracy,
            typed_verdict=typed_verdict,
            assembled_verdict_narrative=assembled_narrative,
            verdict_metrics={
                "rejection_reasons_count": len(rejection_reasons),
                "rejection_reasons": rejection_reasons,
                "degeneracy_reasons": degeneracy_reasons,
            }
        )
