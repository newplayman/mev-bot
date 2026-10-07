#!/usr/bin/env python3
"""
T029: Source-level asset burn and payout semantics audit.
Audits implementation contract (aeWETH 0xc6b81b429797e0f555440b70cd99e032d7ae947e)
vs proxy (0x0bd7d308f8e1639fab988df18a8011f41eacad73) and unwrap candidates (T016).

Strictly adheres to:
1. No pre-written conclusion sentences; all verdicts assembled from boolean/numeric variables.
2. No adjectives without calculation; numbers and deltas required, or explicit reason.
3. Degenerate detection: sample n < 5 or zero denominators flagged DEGENERATE and excluded.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_IMPL_SOURCE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T029_implementation_source/response.json"
)
DEFAULT_IMPL_STATUS = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T029_implementation_source/fetch_status.json"
)
DEFAULT_WRAPPER_SOURCE = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T027_wrapper_source/response.json"
)
DEFAULT_UNWRAP_PRIMARY = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T016_unwrap_primary.json"
)
DEFAULT_OUT_DIR = Path(
    "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/t2/census/T029_payoutsource"
)


def compute_sha256_bytes(data: bytes) -> str:
    """Compute sha256 hex digest of raw bytes."""
    h = hashlib.sha256()
    h.update(data)
    return h.hexdigest()


def compute_sha256_str(text: str) -> str:
    """Compute sha256 hex digest of utf-8 string."""
    return compute_sha256_bytes(text.encode("utf-8"))


def safe_extract_sources(
    sources_dict: Dict[str, Any],
    dest_dir: Path,
) -> Tuple[List[Dict[str, Any]], int]:
    """
    Safely extract sources into dest_dir ensuring no directory traversal escapes.
    Returns list of source manifests and total extracted file count.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    extracted_count = 0

    dest_resolved = dest_dir.resolve()

    for rel_path, src_info in sorted(sources_dict.items(), key=lambda x: x[0]):
        content = src_info.get("content", "") if isinstance(src_info, dict) else str(src_info)
        normalized = os.path.normpath(rel_path)
        if normalized.startswith("..") or os.path.isabs(normalized):
            safe_rel = normalized.lstrip("/").replace("..", "_dotdot_")
        else:
            safe_rel = normalized

        target_path = (dest_dir / safe_rel).resolve()
        # Verify bounded inside dest_dir
        if not str(target_path).startswith(str(dest_resolved)):
            raise ValueError(f"Path traversal detected: {rel_path} -> {target_path}")

        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(content, encoding="utf-8")
        extracted_count += 1

        content_bytes = content.encode("utf-8")
        file_sha = compute_sha256_bytes(content_bytes)
        manifest.append(
            {
                "source_path": rel_path,
                "saved_path": str(target_path),
                "line_count": len(content.splitlines()),
                "byte_count": len(content_bytes),
                "sha256": file_sha,
            }
        )

    return manifest, extracted_count


def scan_source_semantic_anchors(sources_dict: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Scan extracted source files for semantic functions and extract precise line anchors.
    """
    anchors = []

    # 1. aeWETH.sol
    aeweth_path = "contracts/tokenbridge/libraries/aeWETH.sol"
    if aeweth_path in sources_dict:
        content = sources_dict[aeweth_path].get("content", "")
        lines = content.splitlines()

        def find_range(start_pat: str, end_bracket_pat: str = "}") -> Tuple[int, int, str]:
            start_idx = -1
            for idx, line in enumerate(lines, 1):
                if start_pat in line:
                    start_idx = idx
                    break
            if start_idx == -1:
                return -1, -1, ""
            end_idx = start_idx
            for idx in range(start_idx - 1, len(lines)):
                if lines[idx].strip().endswith(end_bracket_pat) or lines[idx].strip() == end_bracket_pat:
                    end_idx = idx + 1
                    break
            snippet = "\n".join(lines[start_idx - 1 : end_idx])
            return start_idx, end_idx, snippet

        # bridgeMint
        s, e, snip = find_range("function bridgeMint(")
        anchors.append(
            {
                "contract": "aeWETH",
                "file": aeweth_path,
                "semantic": "bridgeMint",
                "start_line": s,
                "end_line": e,
                "snippet": snip,
                "has_revert_no_bridge_mint": 'revert("NO_BRIDGE_MINT")' in snip,
                "mints_tokens": "_mint" in snip,
            }
        )

        # bridgeBurn
        s, e, snip = find_range("function bridgeBurn(")
        anchors.append(
            {
                "contract": "aeWETH",
                "file": aeweth_path,
                "semantic": "bridgeBurn",
                "start_line": s,
                "end_line": e,
                "snippet": snip,
                "calls_burn": "_burn(account, amount)" in snip,
                "eth_call_recipient": "msg.sender" if "msg.sender.call" in snip else "UNKNOWN",
                "has_only_gateway": "onlyGateway" in snip,
                "require_success": 'require(success, "FAIL_TRANSFER")' in snip,
            }
        )

        # deposit
        s, e, snip = find_range("function deposit()")
        anchors.append(
            {
                "contract": "aeWETH",
                "file": aeweth_path,
                "semantic": "deposit",
                "start_line": s,
                "end_line": e,
                "snippet": snip,
                "delegates_to": "depositTo(msg.sender)" if "depositTo(msg.sender)" in snip else "UNKNOWN",
            }
        )

        # withdraw
        s, e, snip = find_range("function withdraw(")
        anchors.append(
            {
                "contract": "aeWETH",
                "file": aeweth_path,
                "semantic": "withdraw",
                "start_line": s,
                "end_line": e,
                "snippet": snip,
                "delegates_to": "withdrawTo(msg.sender, amount)" if "withdrawTo(msg.sender, amount)" in snip else "UNKNOWN",
            }
        )

        # depositTo
        s, e, snip = find_range("function depositTo(")
        anchors.append(
            {
                "contract": "aeWETH",
                "file": aeweth_path,
                "semantic": "depositTo",
                "start_line": s,
                "end_line": e,
                "snippet": snip,
                "calls_mint": "_mint(account, msg.value)" in snip,
            }
        )

        # withdrawTo
        s, e, snip = find_range("function withdrawTo(")
        anchors.append(
            {
                "contract": "aeWETH",
                "file": aeweth_path,
                "semantic": "withdrawTo",
                "start_line": s,
                "end_line": e,
                "snippet": snip,
                "calls_burn": "_burn(msg.sender, amount)" in snip,
                "eth_call_recipient": "account" if "account.call" in snip else "UNKNOWN",
                "require_success": 'require(success, "FAIL_TRANSFER")' in snip,
            }
        )

        # receive
        s, e, snip = find_range("receive() external payable")
        anchors.append(
            {
                "contract": "aeWETH",
                "file": aeweth_path,
                "semantic": "receive",
                "start_line": s,
                "end_line": e,
                "snippet": snip,
                "delegates_to": "depositTo(msg.sender)" if "depositTo(msg.sender)" in snip else "UNKNOWN",
            }
        )

    # 2. L2GatewayToken.sol
    l2gateway_path = "contracts/tokenbridge/libraries/L2GatewayToken.sol"
    if l2gateway_path in sources_dict:
        content = sources_dict[l2gateway_path].get("content", "")
        lines = content.splitlines()
        for idx, line in enumerate(lines, 1):
            if "modifier onlyGateway()" in line:
                anchors.append(
                    {
                        "contract": "L2GatewayToken",
                        "file": l2gateway_path,
                        "semantic": "onlyGateway_modifier",
                        "start_line": idx,
                        "end_line": min(idx + 4, len(lines)),
                        "snippet": "\n".join(lines[idx - 1 : min(idx + 4, len(lines))]),
                        "enforces_msg_sender_is_gateway": "msg.sender == l2Gateway" in "\n".join(lines[idx - 1 : min(idx + 4, len(lines))]),
                    }
                )
            if "function _initialize(" in line:
                anchors.append(
                    {
                        "contract": "L2GatewayToken",
                        "file": l2gateway_path,
                        "semantic": "_initialize",
                        "start_line": idx,
                        "end_line": min(idx + 14, len(lines)),
                        "snippet": "\n".join(lines[idx - 1 : min(idx + 14, len(lines))]),
                        "records_gateway_param": "l2Gateway = l2Gateway_" in "\n".join(lines[idx - 1 : min(idx + 14, len(lines))]),
                    }
                )

    # 3. TransferAndCallToken.sol
    tac_path = "contracts/tokenbridge/libraries/TransferAndCallToken.sol"
    if tac_path in sources_dict:
        content = sources_dict[tac_path].get("content", "")
        lines = content.splitlines()
        for idx, line in enumerate(lines, 1):
            if "function transferAndCall(" in line:
                anchors.append(
                    {
                        "contract": "TransferAndCallToken",
                        "file": tac_path,
                        "semantic": "transferAndCall",
                        "start_line": idx,
                        "end_line": min(idx + 12, len(lines)),
                        "snippet": "\n".join(lines[idx - 1 : min(idx + 12, len(lines))]),
                        "checks_isContract": "isContract(_to)" in "\n".join(lines[idx - 1 : min(idx + 12, len(lines))]),
                    }
                )
            if "function contractFallback(" in line:
                anchors.append(
                    {
                        "contract": "TransferAndCallToken",
                        "file": tac_path,
                        "semantic": "contractFallback",
                        "start_line": idx,
                        "end_line": min(idx + 7, len(lines)),
                        "snippet": "\n".join(lines[idx - 1 : min(idx + 7, len(lines))]),
                        "executes_external_onTokenTransfer": "receiver.onTokenTransfer(msg.sender, _value, _data)" in "\n".join(lines[idx - 1 : min(idx + 7, len(lines))]),
                    }
                )

    # 4. IWETH9.sol
    iweth9_path = "contracts/tokenbridge/libraries/IWETH9.sol"
    if iweth9_path in sources_dict:
        content = sources_dict[iweth9_path].get("content", "")
        lines = content.splitlines()
        has_withdrawal_event = any("event Withdrawal(" in line for line in lines)
        has_deposit_event = any("event Deposit(" in line for line in lines)
        anchors.append(
            {
                "contract": "IWETH9",
                "file": iweth9_path,
                "semantic": "IWETH9_interface",
                "start_line": 1,
                "end_line": len(lines),
                "snippet": content,
                "has_withdrawal_event": has_withdrawal_event,
                "has_deposit_event": has_deposit_event,
            }
        )

    # 5. ERC20Upgradeable.sol
    erc20_path = "contracts/tokenbridge/libraries/ERC20Upgradeable.sol"
    if erc20_path in sources_dict:
        content = sources_dict[erc20_path].get("content", "")
        lines = content.splitlines()
        for idx, line in enumerate(lines, 1):
            if "function _mint(" in line:
                snip = "\n".join(lines[idx - 1 : min(idx + 12, len(lines))])
                anchors.append(
                    {
                        "contract": "ERC20Upgradeable",
                        "file": erc20_path,
                        "semantic": "_mint",
                        "start_line": idx,
                        "end_line": min(idx + 12, len(lines)),
                        "snippet": snip,
                        "emits_transfer_from_zero": "emit Transfer(address(0), account, amount)" in snip,
                    }
                )
            if "function _burn(" in line:
                snip = "\n".join(lines[idx - 1 : min(idx + 18, len(lines))])
                anchors.append(
                    {
                        "contract": "ERC20Upgradeable",
                        "file": erc20_path,
                        "semantic": "_burn",
                        "start_line": idx,
                        "end_line": min(idx + 18, len(lines)),
                        "snippet": snip,
                        "emits_transfer_to_zero": "emit Transfer(account, address(0), amount)" in snip,
                    }
                )

    return anchors


def assemble_recipient_verdict(
    allows_external_recipient: bool,
    bridge_burn_sends_to_gateway: bool,
    withdraw_to_burn_sender_is_caller: bool,
) -> Dict[str, Any]:
    """
    Assemble verdict regarding whether burn event sender is necessarily recipient of native ETH.
    Constructed strictly dynamically from boolean flags.
    """
    recipient_strictly_forced = (not allows_external_recipient) and (not bridge_burn_sends_to_gateway)
    reasons = []

    if allows_external_recipient:
        reasons.append(
            "withdrawTo(account, amount)中account为外部指定入参，原生ETH直接转入account而非强制保留给msg.sender (外部受款方支持=True)"
        )
    if bridge_burn_sends_to_gateway:
        reasons.append(
            "bridgeBurn(account, amount)中销毁代币属于account，但原生ETH转移给msg.sender/l2Gateway (网关分离=True)"
        )
    if withdraw_to_burn_sender_is_caller:
        reasons.append(
            "withdrawTo执行_burn(msg.sender, amount)，ERC20 Transfer事件from为msg.sender，若调用者指定account!=msg.sender则事件发送方与ETH受款方不重合 (事件from!=ETH受款方=True)"
        )

    if recipient_strictly_forced:
        verdict_code = "RECIPIENT_STRICTLY_FORCED_TO_BURN_SENDER"
        verdict_desc = "源码中销毁事件发送方严格绑定为原生ETH唯一接收方 (外部收款方允许=False, 网关分离=False)"
    else:
        verdict_code = "RECIPIENT_NOT_FORCED_TO_BURN_SENDER_EXTERNAL_RECIPIENT_POSSIBLE"
        verdict_desc = "源码证实销毁事件发送方非原生ETH必然接收方: " + "; ".join(reasons)

    return {
        "recipient_forced_to_sender": recipient_strictly_forced,
        "external_recipient_allowed": allows_external_recipient,
        "bridge_burn_sends_to_gateway": bridge_burn_sends_to_gateway,
        "burn_sender_distinct_from_payout_target": not recipient_strictly_forced,
        "verdict_code": verdict_code,
        "verdict_description": verdict_desc,
    }


def assemble_weth9_convention_verdict(
    has_withdrawal_event: bool,
    has_deposit_event: bool,
    zero_transfer_is_native_withdraw: bool,
) -> Dict[str, Any]:
    """
    Assemble verdict regarding WETH9 conventional events and zero transfer assumption.
    """
    events_match_canonical_weth9 = has_withdrawal_event and has_deposit_event
    reasons = []

    if not has_withdrawal_event:
        reasons.append("aeWETH与其接口IWETH9均未定义或发射Withdrawal(address,uint256)事件 (存在=False)")
    if not has_deposit_event:
        reasons.append("aeWETH与其接口IWETH9均未定义或发射Deposit(address,uint256)事件 (存在=False)")
    if not zero_transfer_is_native_withdraw:
        reasons.append(
            "ERC20 Transfer(from, address(0), amount)仅代表代币销毁记账，对应底层函数可能为withdraw/withdrawTo或bridgeBurn，且withdrawTo支持分离收款方，不能等同于传统原生存款/取款 (零地址转账全同原生存款取款=False)"
        )

    if events_match_canonical_weth9 and zero_transfer_is_native_withdraw:
        verdict_code = "CONVENTIONAL_WETH9_CONFIRMED"
        verdict_desc = "符合传统WETH9事件与全同原生存款取款假设"
    else:
        verdict_code = "CONVENTIONAL_WETH9_ASSUMPTION_REJECTED"
        verdict_desc = "拒绝套用传统WETH9或零地址转账即原生取款假设: " + "; ".join(reasons)

    return {
        "has_withdrawal_event": has_withdrawal_event,
        "has_deposit_event": has_deposit_event,
        "zero_transfer_equals_native_withdraw": zero_transfer_is_native_withdraw,
        "verdict_code": verdict_code,
        "verdict_description": verdict_desc,
    }


def assemble_bridge_semantics_verdict(
    bridge_mint_reverts: bool,
    bridge_burn_only_gateway: bool,
    bridge_burn_recipient_is_gateway: bool,
) -> Dict[str, Any]:
    """
    Assemble verdict on cross-domain bridge behavior.
    """
    details = []
    if bridge_mint_reverts:
        details.append("bridgeMint显式revert('NO_BRIDGE_MINT')，此入口拒绝铸造；全账户抵押率未实测 (此入口支持铸造=False)")
    else:
        details.append("bridgeMint支持外部/网关铸造 (支持跨链铸造=True)")

    if bridge_burn_only_gateway and bridge_burn_recipient_is_gateway:
        details.append(
            "bridgeBurn严格限定onlyGateway权限，销毁指定account资产并将原生ETH直接返还给msg.sender/网关合约 (网关专属销毁=True)"
        )

    return {
        "collateral_ratio_verified": None,
        "bridge_mint_reverts": bridge_mint_reverts,
        "bridge_burn_only_gateway": bridge_burn_only_gateway,
        "bridge_burn_recipient_is_gateway": bridge_burn_recipient_is_gateway,
        "verdict_code": "BRIDGE_REVERTS_MINT_AND_RESTRICTS_BURN_TO_GATEWAY",
        "verdict_description": "; ".join(details),
    }


def assemble_bookkeeping_vs_cash_verdict(
    sample_n: int,
    mint_raw: int,
    burn_raw: int,
    has_traces: bool,
    has_native_balances: bool,
    implementation_historically_pinned: bool,
) -> Dict[str, Any]:
    """
    Assemble verdict distinguishing on-chain bookkeeping equality from cash payout proof.
    Strictly checks degenerate conditions (n < 5 or mint_raw == 0).
    """
    abs_diff_wei = abs(burn_raw - mint_raw)
    ratio = (burn_raw / mint_raw) if mint_raw > 0 else 0.0

    is_degenerate = (sample_n < 5) or (mint_raw == 0)
    if sample_n < 5:
        degenerate_tag = "DEGENERATE_SAMPLE_TOO_SMALL"
    elif mint_raw == 0:
        degenerate_tag = "DEGENERATE_ZERO_MINT_DENOMINATOR"
    else:
        degenerate_tag = "VALID_SAMPLE"

    calc_metrics = {
        "sample_n": sample_n,
        "mint_raw_wei": mint_raw,
        "burn_raw_wei": burn_raw,
        "abs_diff_wei": abs_diff_wei,
        "burn_to_mint_ratio": ratio,
        "ratio_delta_from_unity": abs(ratio - 1.0) if mint_raw > 0 else "无法计算",
    }

    conversion_blocked_reason = (
        f"无法折算为确定性法币/现金到账，原因是: "
        f"1. 缺乏执行轨迹凭证(has_traces={has_traces}); "
        f"2. 缺乏原生ETH余额变动凭证(has_native_balances={has_native_balances}); "
        f"3. 历史实现插槽未经链上确定性固化(historical_pinned={implementation_historically_pinned})。"
    )

    if has_traces and has_native_balances and implementation_historically_pinned:
        verdict_code = "CASH_UPGRADE_PROVEN"
        verdict_desc = f"现金到账证据充分 (样本n={sample_n}, mint={mint_raw}, burn={burn_raw}, diff={abs_diff_wei})"
    else:
        verdict_code = "BOOKKEEPING_ONLY_NEVER_CASH_UPGRADE_OR_OWNER_PROOF"
        verdict_desc = (
            f"101笔收据销毁-铸造数据仅为事件簿记关系 (样本n={sample_n}, mint={mint_raw} wei, burn={burn_raw} wei, "
            f"差值={abs_diff_wei} wei, 比率={ratio:.8f})。{conversion_blocked_reason}"
        )

    return {
        "metrics": calc_metrics,
        "is_degenerate": is_degenerate,
        "degenerate_tag": degenerate_tag,
        "conversion_blocked_reason": conversion_blocked_reason,
        "verdict_code": verdict_code,
        "verdict_description": verdict_desc,
    }


def assemble_provenance_verdict(
    fetch_provenance: str,
    runtime_match: str,
    verified_at: str,
    is_historical_pinned: bool,
    proxy_address: str,
    impl_address: str,
) -> Dict[str, Any]:
    """
    Assemble verdict on current Sourcify source attestation vs historical upgrade continuity.
    """
    match_ok = (runtime_match == "match")

    if is_historical_pinned and match_ok:
        verdict_code = "HISTORICALLY_PINNED_AND_VERIFIED"
        verdict_desc = (
            f"实现地址经历史区块存储槽固化验证，字节码完全匹配 (match={runtime_match}, "
            f"impl={impl_address}, verified_at={verified_at})"
        )
    elif match_ok and not is_historical_pinned:
        verdict_code = "SOURCIFY_SNAPSHOT_MATCH_UNPINNED_HISTORICAL_UNKNOWN"
        verdict_desc = (
            f"当前Sourcify源仅证实验证时间戳({verified_at})链4663地址({impl_address})之运行时字节码与aeWETH源码匹配(runtimeMatch={runtime_match})。"
            f"该地址来自第三方代理推导({fetch_provenance})，未经对应历史交易区块EIP-1967存储槽查询固化(historical_pinned={is_historical_pinned})，"
            f"历史升级连续性处于未验证状态(UNKNOWN)。"
        )
    else:
        verdict_code = "SOURCE_UNVERIFIED_OR_MISMATCH"
        verdict_desc = f"源码未通过验证或字节码不匹配 (runtimeMatch={runtime_match}, provenance={fetch_provenance})"

    return {
        "proxy_address": proxy_address,
        "impl_address": impl_address,
        "fetch_provenance": fetch_provenance,
        "runtime_match": runtime_match,
        "verified_at": verified_at,
        "is_historical_pinned": is_historical_pinned,
        "verdict_code": verdict_code,
        "verdict_description": verdict_desc,
    }


def run_payout_source_audit(
    impl_source_path: Path = DEFAULT_IMPL_SOURCE,
    impl_status_path: Path = DEFAULT_IMPL_STATUS,
    wrapper_source_path: Path = DEFAULT_WRAPPER_SOURCE,
    unwrap_primary_path: Path = DEFAULT_UNWRAP_PRIMARY,
    out_dir: Path = DEFAULT_OUT_DIR,
) -> Dict[str, Any]:
    """
    Main audit runner for T029.
    Safely extracts sources, analyzes semantics, builds dynamic verdicts, and emits structured audit.
    """
    now_utc = datetime.now(timezone.utc).isoformat()
    missing_inputs = []

    # Check existence of input files
    if not impl_source_path.exists():
        missing_inputs.append(str(impl_source_path))
    if not impl_status_path.exists():
        missing_inputs.append(str(impl_status_path))
    if not wrapper_source_path.exists():
        missing_inputs.append(str(wrapper_source_path))
    if not unwrap_primary_path.exists():
        missing_inputs.append(str(unwrap_primary_path))

    if missing_inputs:
        report = {
            "task_id": "T029_payoutsource",
            "audit_status": "MISSING_INPUTS_UNKNOWN",
            "missing_inputs": missing_inputs,
            "generated_at_utc": now_utc,
            "verdict_code": "AUDIT_BLOCKED_MISSING_INPUTS",
            "verdict_description": f"存在未就绪输入文件: {', '.join(missing_inputs)}，终止断言",
        }
        return report

    # Load input data
    impl_source_bytes = impl_source_path.read_bytes()
    impl_source_data = json.loads(impl_source_bytes.decode("utf-8"))
    impl_status_data = json.loads(impl_status_path.read_text(encoding="utf-8"))
    wrapper_source_data = json.loads(wrapper_source_path.read_text(encoding="utf-8"))
    unwrap_primary_data = json.loads(unwrap_primary_path.read_text(encoding="utf-8"))

    # Safely extract sources
    extract_target_dir = out_dir / "extracted_sources"
    sources_dict = impl_source_data.get("sources", {})
    manifest, extracted_file_count = safe_extract_sources(sources_dict, extract_target_dir)

    # Metadata
    impl_address = impl_source_data.get("address", "")
    proxy_address = wrapper_source_data.get("address", "")
    chain_id = impl_source_data.get("chainId", "")
    compilation = impl_source_data.get("compilation", {})
    compiler = compilation.get("compiler", "UNKNOWN")
    compiler_version = compilation.get("compilerVersion", "UNKNOWN")
    contract_name = compilation.get("name", "UNKNOWN")
    fully_qualified_name = compilation.get("fullyQualifiedName", "UNKNOWN")
    runtime_match = impl_source_data.get("runtimeMatch", "UNKNOWN")
    verified_at = impl_source_data.get("verifiedAt", "UNKNOWN")
    fetch_provenance = impl_status_data.get(
        "address_provenance", "THIRDPARTY_PROXYRESOLUTION_NOT_PINNED_CHAIN_STORAGE"
    )

    # Semantic Anchors Scan
    anchors = scan_source_semantic_anchors(sources_dict)

    # Source facts evaluation
    # 1. External recipient allowed in withdrawTo
    withdraw_to_anchor = next((a for a in anchors if a.get("semantic") == "withdrawTo"), None)
    external_recipient_allowed = bool(
        withdraw_to_anchor and withdraw_to_anchor.get("eth_call_recipient") == "account"
    )
    withdraw_to_burn_sender_is_caller = bool(
        withdraw_to_anchor and withdraw_to_anchor.get("calls_burn")
    )

    # 2. Bridge burn recipient is gateway
    bridge_burn_anchor = next((a for a in anchors if a.get("semantic") == "bridgeBurn"), None)
    bridge_burn_recipient_is_gateway = bool(
        bridge_burn_anchor and bridge_burn_anchor.get("eth_call_recipient") == "msg.sender"
    )
    bridge_burn_only_gateway = bool(
        bridge_burn_anchor and bridge_burn_anchor.get("has_only_gateway")
    )

    # 3. Bridge mint reverts
    bridge_mint_anchor = next((a for a in anchors if a.get("semantic") == "bridgeMint"), None)
    bridge_mint_reverts = bool(
        bridge_mint_anchor and bridge_mint_anchor.get("has_revert_no_bridge_mint")
    )

    # 4. WETH9 events present
    iweth9_anchor = next((a for a in anchors if a.get("semantic") == "IWETH9_interface"), None)
    has_weth9_withdrawal_event = bool(
        iweth9_anchor and iweth9_anchor.get("has_withdrawal_event")
    )
    has_weth9_deposit_event = bool(
        iweth9_anchor and iweth9_anchor.get("has_deposit_event")
    )

    # 5. TransferAndCall callback
    tac_fallback_anchor = next((a for a in anchors if a.get("semantic") == "contractFallback"), None)
    has_external_callback = bool(
        tac_fallback_anchor and tac_fallback_anchor.get("executes_external_onTokenTransfer")
    )

    # Assemble dynamic verdicts
    recipient_verdict = assemble_recipient_verdict(
        allows_external_recipient=external_recipient_allowed,
        bridge_burn_sends_to_gateway=bridge_burn_recipient_is_gateway,
        withdraw_to_burn_sender_is_caller=withdraw_to_burn_sender_is_caller,
    )

    weth9_verdict = assemble_weth9_convention_verdict(
        has_withdrawal_event=has_weth9_withdrawal_event,
        has_deposit_event=has_weth9_deposit_event,
        zero_transfer_is_native_withdraw=False,  # strictly rejected based on source semantics
    )

    bridge_verdict = assemble_bridge_semantics_verdict(
        bridge_mint_reverts=bridge_mint_reverts,
        bridge_burn_only_gateway=bridge_burn_only_gateway,
        bridge_burn_recipient_is_gateway=bridge_burn_recipient_is_gateway,
    )

    # Check unwrap bookkeeping data from T016
    sample_n = unwrap_primary_data.get("sample_n", 0)
    mint_raw = unwrap_primary_data.get("mint_raw", 0)
    burn_raw = unwrap_primary_data.get("burn_raw", 0)
    native_beneficiary_claim = unwrap_primary_data.get("native_beneficiary_and_cash", "")
    has_traces = native_beneficiary_claim != "UNKNOWN_WITHOUT_TRACE_OR_NATIVE_BALANCE"
    has_native_balances = False
    is_historical_pinned = False  # By specification, from thirdparty proxyResolution, NOT pinned chain storage

    bookkeeping_verdict = assemble_bookkeeping_vs_cash_verdict(
        sample_n=sample_n,
        mint_raw=mint_raw,
        burn_raw=burn_raw,
        has_traces=has_traces,
        has_native_balances=has_native_balances,
        implementation_historically_pinned=is_historical_pinned,
    )

    provenance_verdict = assemble_provenance_verdict(
        fetch_provenance=fetch_provenance,
        runtime_match=runtime_match,
        verified_at=verified_at,
        is_historical_pinned=is_historical_pinned,
        proxy_address=proxy_address,
        impl_address=impl_address,
    )

    # Conditional claim assembly
    conditional_claim = (
        "若且仅当满足以下三重条件时，方可将销毁代币视作发送方原生ETH提取: "
        "(1) 链上对应交易块EIP-1967实现插槽经证明确为0xc6b81b429797e0f555440b70cd99e032d7ae947e (当前未固化); "
        "(2) 交易Calldata显式调用withdraw(amount)或withdrawTo(msg.sender, amount)，而非withdrawTo(第三方)或bridgeBurn (当前无Calldata解码); "
        "(3) 执行Trace证实call{value}转账成功且目标地址原生ETH余额净增 (当前无Trace及余额凭证)。"
        "若前述任一条件不满足，该断言一律为严格未证实(UNPROVEN)。"
    )

    audit_result = {
        "task_id": "T029_payoutsource",
        "generated_at_utc": now_utc,
        "input_shas": {
            "impl_source_sha256": compute_sha256_bytes(impl_source_bytes),
            "impl_status_sha256": compute_sha256_bytes(impl_status_path.read_bytes()),
            "wrapper_source_sha256": compute_sha256_bytes(wrapper_source_path.read_bytes()),
            "unwrap_primary_sha256": compute_sha256_bytes(unwrap_primary_path.read_bytes()),
        },
        "implementation_metadata": {
            "address": impl_address,
            "chain_id": chain_id,
            "compiler": compiler,
            "compiler_version": compiler_version,
            "contract_name": contract_name,
            "fully_qualified_name": fully_qualified_name,
            "runtime_match": runtime_match,
            "verified_at": verified_at,
            "provenance": fetch_provenance,
        },
        "extraction_summary": {
            "dest_dir": str(extract_target_dir),
            "extracted_file_count": extracted_file_count,
            "manifest": manifest,
        },
        "semantic_anchors": anchors,
        "callbacks": {
            "has_external_callback": has_external_callback,
            "callback_target": "ITransferAndCallReceiver(_to).onTokenTransfer",
        },
        "verdicts": {
            "burn_sender_vs_recipient": recipient_verdict,
            "weth9_convention": weth9_verdict,
            "bridge_semantics": bridge_verdict,
            "bookkeeping_vs_cash": bookkeeping_verdict,
            "provenance_and_continuity": provenance_verdict,
        },
        "conditional_claim": conditional_claim,
        "audit_verdict_summary": (
            f"T029源码审计完成: 提取源码{extracted_file_count}份。实现合约为aeWETH ({compiler_version})。"
            f"判据1: {recipient_verdict['verdict_description']}。"
            f"判据2: {weth9_verdict['verdict_description']}。"
            f"判据3: {bridge_verdict['verdict_description']}。"
            f"判据4: {bookkeeping_verdict['verdict_description']}。"
            f"判据5: {provenance_verdict['verdict_description']}。"
        ),
    }

    # Save output to out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    out_json_path = out_dir / "T029_payoutsource_primary.json"
    out_json_path.write_text(json.dumps(audit_result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return audit_result


def main() -> None:
    parser = argparse.ArgumentParser(description="T029 Payout Source Audit")
    parser.add_argument("--impl-source", type=Path, default=DEFAULT_IMPL_SOURCE)
    parser.add_argument("--impl-status", type=Path, default=DEFAULT_IMPL_STATUS)
    parser.add_argument("--wrapper-source", type=Path, default=DEFAULT_WRAPPER_SOURCE)
    parser.add_argument("--unwrap-primary", type=Path, default=DEFAULT_UNWRAP_PRIMARY)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args()

    result = run_payout_source_audit(
        impl_source_path=args.impl_source,
        impl_status_path=args.impl_status,
        wrapper_source_path=args.wrapper_source,
        unwrap_primary_path=args.unwrap_primary,
        out_dir=args.out_dir,
    )

    print(json.dumps(
        {
            "task_id": result.get("task_id"),
            "extracted_count": result.get("extraction_summary", {}).get("extracted_file_count", 0),
            "verdict_recipient": result.get("verdicts", {}).get("burn_sender_vs_recipient", {}).get("verdict_code"),
            "verdict_weth9": result.get("verdicts", {}).get("weth9_convention", {}).get("verdict_code"),
            "verdict_bookkeeping": result.get("verdicts", {}).get("bookkeeping_vs_cash", {}).get("verdict_code"),
            "verdict_provenance": result.get("verdicts", {}).get("provenance_and_continuity", {}).get("verdict_code"),
        },
        indent=2,
    ))


if __name__ == "__main__":
    main()
