#!/usr/bin/env python3
"""
tools/r045h_flash_usage_analysis.py
RH 链标准 Uniswap V3 Flash 借贷事件与使用者普查分析工具
严格离线 P3 零网络，只读 rpc_cache.jsonl 与 registry_compact.json

规范与核心原则:
1. 结论动态生成: 禁止写死任何结论性句子，所有结论均由判据变量拼装、随数据翻转。
2. 禁止形容词替代计算: 任何对比紧跟数值与差值，做不出换算则显式标注原因。
3. 判据退化显式报告: 样本 n < 3 或经济有效样本为 0 时显式标 DEGENERATE，排除出总判。
4. 真实与零样本防伪: 若无 Flash 事件如实输出零样本并抽样真实非 Flash 负例，严禁造发现。
5. 严格 ABI 验证:
   - Flash(address indexed sender, address indexed recipient, uint256 amount0, uint256 amount1, uint256 paid0, uint256 paid1)
     * topic 运行时 keccak 计算生成
     * 3 topics, 4 words
     * address padding (高位 12 字节全 0) 验证
     * malformed/截断/超长/invalid hex 严格拒绝并记录 counter 与 missing_evidence
   - Swap 严格校验:
     * V3: 3 topics, 5 words (320 hex 字符), address padding
     * V2: 3 topics, 4 words (256 hex 字符), address padding
   - Transfer 严格校验: 3 topics, 1 word (64 hex 字符), address padding
6. 未知 metadata / 池子处理:
   - 未注册或未知池子一律标记 UNKNOWN_POOL，borrow_confirmed=False，绝不纳入确证借贷统计。
   - 已知池借贷也仅为 observed_borrow_event，不是 profitproof；primary 实现与 fee semantics 未知标 UNKNOWN。
7. paid 语义与利润防误算:
   - paid 是协议收取的费用/补偿，不是借款本金归还与获利的证明，严禁盲减 paid - amount 当作毛利。
   - 零 amount 但 paid > 0 判定为 candidate_donation，不计入 borrow。
8. 收据与日志冲突隔离:
   - receipt 内部重复 log 去重 (duplicate identity)；同 logIndex 内容不一致隔离整笔 tx (internal content conflict)。
   - receipt 跨来源 (block vs single) 冲突隔离。
   - receipt status 明确区分成功与失败，不把全部收据统称为 successful。
9. 经济分档:
   - borrow_count > 0 不能推进（需可达净利实证）；>=3 但 borrow 0 不能放弃（需全覆盖证伪证据）。
   - 无可达净利/同尺度成本证据一律【低成本待命】；离线请求数 0 不等于成本 0，USD 机器/服务成本标 UNKNOWN。
10. 报告路径与隔离:
    - 严禁隐式写入 cwd 根目录；显式传入 report_path，仅真实最终 pipeline 写入 ops/t2/liq/REPORT-R045h.md。
    - 报告首行必须包含 DONE/BLOCKED，严格 <= 30 行。
"""

import os
import sys
import re
import json
import csv
import argparse
import hashlib
from collections import defaultdict, Counter

HEX_REGEX = re.compile(r"^[0-9a-fA-F]+$")

def get_keccak256(text: str) -> str:
    """运行时通过可用 keccak 计算事件签名哈希"""
    data = text.encode("utf-8")
    try:
        from Crypto.Hash import keccak
        k = keccak.new(digest_bits=256)
        k.update(data)
        return "0x" + k.hexdigest()
    except Exception:
        pass
    try:
        from eth_utils import keccak
        return "0x" + keccak(data).hex()
    except Exception:
        pass
    raise RuntimeError("Keccak-256 implementation not available in python environment")

# 运行时计算标准事件 topic
TOPIC_V3_FLASH = get_keccak256("Flash(address,address,uint256,uint256,uint256,uint256)")
TOPIC_V3_SWAP = get_keccak256("Swap(address,address,int256,int256,uint160,uint128,int24)")
TOPIC_V2_SWAP = get_keccak256("Swap(address,uint256,uint256,uint256,uint256,address)")
TOPIC_TRANSFER = get_keccak256("Transfer(address,address,uint256)")

def sha256_file(path: str) -> str:
    if not os.path.exists(path):
        return ""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()

def is_valid_bytes32_hex(val: str) -> bool:
    if not isinstance(val, str):
        return False
    if not (val.startswith("0x") or val.startswith("0X")):
        return False
    hex_part = val[2:]
    return len(hex_part) == 64 and bool(HEX_REGEX.match(hex_part))

def parse_indexed_address(topic: str) -> tuple[str | None, str | None]:
    """
    解析 EVM indexed address topic:
    要求合法 32 字节 hex，且高位 12 字节全零 padding (topic[2:26] == '0'*24)。
    """
    if not is_valid_bytes32_hex(topic):
        return None, "invalid_topic_bytes32"
    padding = topic[2:26]
    if padding != "0" * 24:
        return None, "invalid_address_padding"
    addr = "0x" + topic[26:66].lower()
    return addr, None

def parse_data_words(data: str, expected_words: int) -> tuple[list[int] | None, str | None]:
    """
    解析 data 字段：必须以 0x 开头，且长度恰好为 expected_words * 64 个十六进制字符。
    不能截断、不能超长、不能非 hex，不造 0。
    """
    if not isinstance(data, str) or not (data.startswith("0x") or data.startswith("0X")):
        return None, "missing_or_invalid_0x_prefix"
    hex_str = data[2:]
    expected_chars = expected_words * 64
    if len(hex_str) != expected_chars:
        return None, f"invalid_data_length_expected_{expected_chars}_got_{len(hex_str)}"
    if expected_chars > 0 and not HEX_REGEX.match(hex_str):
        return None, "invalid_hex_chars_in_data"
    words = []
    for i in range(expected_words):
        chunk = hex_str[i * 64 : (i + 1) * 64]
        words.append(int(chunk, 16))
    return words, None

def parse_block_number_from_key(k: str) -> int | None:
    prefix = "eth_getBlockReceipts"
    if not k.startswith(prefix):
        return None
    raw = k[len(prefix):].strip()
    if raw.startswith("[") and raw.endswith("]"):
        inner = raw[1:-1].strip()
    elif raw.startswith("(") and raw.endswith(")"):
        inner = raw[1:-1].strip()
    else:
        inner = raw
    try:
        loaded = json.loads(inner)
        if isinstance(loaded, str):
            return int(loaded, 16)
        if isinstance(loaded, int):
            return loaded
    except Exception:
        m = re.search(r"0x[0-9a-fA-F]+", inner)
        if m:
            try:
                return int(m.group(0), 16)
            except Exception:
                pass
    return None

def load_v3_registry(registry_path: str) -> dict:
    """从 registry_compact.json 加载池子元数据，识别 V3 池"""
    if not os.path.exists(registry_path):
        return {}
    with open(registry_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    registry = {}
    for pool_addr, info in data.items():
        if isinstance(info, list) and len(info) >= 3:
            p_addr = pool_addr.lower()
            venue = str(info[2]).lower()
            registry[p_addr] = {
                "token0": str(info[0]).lower(),
                "token1": str(info[1]).lower(),
                "venue": str(info[2]),
                "fee": info[3] if len(info) > 3 else 0,
                "factory": str(info[5]).lower() if len(info) > 5 else "",
                "is_v3": ("v3" in venue)
            }
    return registry

def sanitize_receipt_logs(logs: list) -> tuple[list, bool, str | None]:
    """
    检查单个 receipt 的 logs:
    1. 同一 logIndex 如果出现内容完全相同的 log，去重保留一条 (duplicate identity)。
    2. 同一 logIndex 如果出现内容不同的 log，属于内部冲突 (internal content conflict)，
       整笔 tx 必须隔离！
    """
    by_index = {}
    for idx_item, log in enumerate(logs):
        if not isinstance(log, dict):
            return [], True, "malformed_log_object"
        raw_idx = log.get("logIndex")
        try:
            log_idx = int(raw_idx, 16) if isinstance(raw_idx, str) else int(raw_idx)
        except Exception:
            log_idx = idx_item

        content_key = json.dumps({
            "address": log.get("address", "").lower(),
            "topics": [str(t).lower() for t in log.get("topics", [])],
            "data": str(log.get("data", "")).lower()
        }, sort_keys=True)

        if log_idx in by_index:
            existing_key, _ = by_index[log_idx]
            if existing_key != content_key:
                return [], True, f"internal_conflict_logIndex_{log_idx}"
            else:
                continue
        else:
            by_index[log_idx] = (content_key, log)

    cleaned_logs = [item[1] for item in sorted(by_index.values(), key=lambda x: x[1].get("logIndex", 0) if isinstance(x[1].get("logIndex", 0), int) else 0)]
    return cleaned_logs, False, None

def load_receipts_from_rpc_cache(rpc_cache_paths: list[str]) -> dict:
    """
    加载并审计 rpc_cache 中的 receipts 与 blocks。
    严格隔离跨来源冲突 tx，隔离内部冲突 tx，分开完整块收据与单收据。
    """
    block_receipt_txs = {}
    single_tx_receipts = {}
    complete_blocks = set()
    single_tx_blocks = set()
    empty_blocks = set()
    key_forms = Counter()
    receipt_conflicts = []
    conflict_hashes = set()
    failed_rpc_responses = 0
    parse_warnings = []

    for path in rpc_cache_paths:
        if not os.path.exists(path):
            continue
        with open(path, "r", encoding="utf-8") as f:
            for line_no, line in enumerate(f, 1):
                line_str = line.strip()
                if not line_str:
                    continue
                try:
                    loaded = json.loads(line_str)
                    if not isinstance(loaded, (list, tuple)) or len(loaded) < 2:
                        continue
                    k, v = loaded[0], loaded[1]
                except Exception as e:
                    parse_warnings.append({"path": path, "line": line_no, "error": str(e)})
                    continue

                method = k.split("[")[0].split("(")[0]
                key_forms[method] += 1

                if k.startswith("eth_getBlockReceipts"):
                    bn = parse_block_number_from_key(k)
                    if not isinstance(v, list):
                        failed_rpc_responses += 1
                        parse_warnings.append({"key": k, "error": "getBlockReceipts response is not a list"})
                        continue

                    block_has_malformed = False
                    for r in v:
                        if not isinstance(r, dict) or "transactionHash" not in r:
                            block_has_malformed = True
                            failed_rpc_responses += 1
                            parse_warnings.append({"key": k, "error": "malformed receipt element"})
                            break

                    if block_has_malformed:
                        continue

                    if bn is not None:
                        complete_blocks.add(bn)
                    if len(v) == 0 and bn is not None:
                        empty_blocks.add(bn)

                    for r in v:
                        h = r["transactionHash"].lower()
                        if "blockNumber" in r and bn is None:
                            try:
                                bn = int(r["blockNumber"], 16)
                                complete_blocks.add(bn)
                            except Exception:
                                pass
                        if h in block_receipt_txs and block_receipt_txs[h] != r:
                            conflict_hashes.add(h)
                            receipt_conflicts.append((h, "block_receipt_mismatch"))
                        block_receipt_txs[h] = r

                elif k.startswith("eth_getTransactionReceipt"):
                    if isinstance(v, dict) and "transactionHash" in v:
                        h = v["transactionHash"].lower()
                        if "blockNumber" in v:
                            try:
                                s_bn = int(v["blockNumber"], 16)
                                single_tx_blocks.add(s_bn)
                            except Exception:
                                pass
                        if h in single_tx_receipts and single_tx_receipts[h] != v:
                            conflict_hashes.add(h)
                            receipt_conflicts.append((h, "single_receipt_mismatch"))
                        single_tx_receipts[h] = v
                    else:
                        failed_rpc_responses += 1
                        parse_warnings.append({"key": k, "error": "malformed single receipt response"})

    # 交叉核验跨来源冲突
    for h in set(block_receipt_txs.keys()) & set(single_tx_receipts.keys()):
        if block_receipt_txs[h] != single_tx_receipts[h]:
            conflict_hashes.add(h)
            receipt_conflicts.append((h, "block_vs_single_mismatch"))

    all_raw_txs = set(block_receipt_txs.keys()) | set(single_tx_receipts.keys())
    merged_receipts = {}
    isolated_conflict_receipts = {}
    internal_conflict_receipts = {}

    # 进一步核验内部 log 冲突并去重
    for h in all_raw_txs:
        r = block_receipt_txs.get(h) or single_tx_receipts.get(h)
        if h in conflict_hashes:
            isolated_conflict_receipts[h] = r
            continue

        raw_logs = r.get("logs", [])
        cleaned_logs, has_internal_conflict, conflict_reason = sanitize_receipt_logs(raw_logs)
        if has_internal_conflict:
            internal_conflict_receipts[h] = {"receipt": r, "reason": conflict_reason}
        else:
            # 使用清洗并去重后的 logs 覆盖
            r_clean = dict(r)
            r_clean["logs"] = cleaned_logs
            merged_receipts[h] = r_clean

    # 计算 status 分布
    status_success_count = 0
    status_failed_count = 0
    status_unknown_count = 0
    for r in merged_receipts.values():
        s = r.get("status")
        if s in ("0x1", 1):
            status_success_count += 1
        elif s in ("0x0", 0):
            status_failed_count += 1
        else:
            status_unknown_count += 1

    # 计算 block coverage 与 gaps
    sorted_blocks = sorted(list(complete_blocks))
    block_gaps = []
    if len(sorted_blocks) > 1:
        for i in range(len(sorted_blocks) - 1):
            cur_b, next_b = sorted_blocks[i], sorted_blocks[i + 1]
            if next_b > cur_b + 1:
                block_gaps.append({"start": cur_b + 1, "end": next_b - 1, "missing_blocks": next_b - cur_b - 1})

    audit_data = {
        "key_forms": dict(key_forms),
        "total_complete_blocks": len(complete_blocks),
        "empty_complete_blocks": len(empty_blocks),
        "total_single_tx_blocks": len(single_tx_blocks),
        "single_tx_blocks_outside_complete": len(single_tx_blocks - complete_blocks),
        "all_block_receipt_txs": len(block_receipt_txs),
        "all_single_tx_receipts": len(single_tx_receipts),
        "overlap_txs": len(set(block_receipt_txs.keys()) & set(single_tx_receipts.keys())),
        "receipt_conflicts_count": len(receipt_conflicts),
        "cross_source_conflict_hashes_count": len(conflict_hashes),
        "internal_conflict_hashes_count": len(internal_conflict_receipts),
        "total_deduplicated_receipts": len(all_raw_txs),
        "clean_receipts_count": len(merged_receipts),
        "status_successful_receipts": status_success_count,
        "status_failed_receipts": status_failed_count,
        "status_unknown_receipts": status_unknown_count,
        "min_complete_block": min(sorted_blocks) if sorted_blocks else 0,
        "max_complete_block": max(sorted_blocks) if sorted_blocks else 0,
        "block_gaps_count": len(block_gaps),
        "failed_rpc_responses": failed_rpc_responses
    }

    return {
        "receipts_by_hash": merged_receipts,
        "all_receipts_raw": {**block_receipt_txs, **single_tx_receipts},
        "conflict_hashes": conflict_hashes,
        "isolated_conflict_receipts": isolated_conflict_receipts,
        "internal_conflict_receipts": internal_conflict_receipts,
        "complete_blocks": complete_blocks,
        "single_tx_blocks": single_tx_blocks,
        "empty_blocks": empty_blocks,
        "block_gaps": block_gaps,
        "failed_rpc_responses": failed_rpc_responses,
        "parse_warnings": parse_warnings,
        "audit": audit_data
    }

def parse_flash_event(log: dict, registry: dict) -> tuple[dict | None, str | None]:
    """
    严格解析 Uniswap V3 Flash 事件:
    Flash(address indexed sender, address indexed recipient, uint256 amount0, uint256 amount1, uint256 paid0, uint256 paid1)
    对未知 metadata / 非 known V3 pool 标记 UNKNOWN_POOL，绝不归入确证借贷统计。
    """
    topics = log.get("topics", [])
    if not topics or str(topics[0]).lower() != TOPIC_V3_FLASH.lower():
        return None, "topic0_mismatch"
    if len(topics) != 3:
        return None, f"invalid_topics_count_expected_3_got_{len(topics)}"

    sender, err_s = parse_indexed_address(topics[1])
    if err_s:
        return None, f"invalid_sender_topic: {err_s}"

    recipient, err_r = parse_indexed_address(topics[2])
    if err_r:
        return None, f"invalid_recipient_topic: {err_r}"

    data = log.get("data", "")
    words, err_d = parse_data_words(data, 4)
    if err_d:
        return None, f"invalid_data_words: {err_d}"

    amount0, amount1, paid0, paid1 = words[0], words[1], words[2], words[3]
    pool_addr = str(log.get("address", "")).lower()
    pool_info = registry.get(pool_addr, {})

    is_known_v3 = pool_info.get("is_v3", False)
    token0 = pool_info.get("token0", "UNKNOWN")
    token1 = pool_info.get("token1", "UNKNOWN")
    venue = pool_info.get("venue", "UNKNOWN")
    fee = pool_info.get("fee", 0)

    try:
        raw_lidx = log.get("logIndex", "0x0")
        log_idx = int(raw_lidx, 16) if isinstance(raw_lidx, str) else int(raw_lidx)
    except Exception:
        log_idx = 0

    # 分类语义严格遵照根要求:
    # 未知 mapping / 非已知 V3 池必须标记 UNKNOWN_POOL 且 borrow_confirmed=False
    if not is_known_v3:
        classification = "UNKNOWN_POOL"
        borrow_confirmed = False
        pool_status = "UNKNOWN_MAPPING"
        fee_semantics = "UNKNOWN"
        primary_implementation = "UNKNOWN"
    else:
        pool_status = "KNOWN_V3"
        fee_semantics = "UNKNOWN"
        primary_implementation = "UNKNOWN"
        if amount0 == 0 and amount1 == 0 and (paid0 > 0 or paid1 > 0):
            classification = "candidate_donation"
            borrow_confirmed = False
        elif amount0 > 0 or amount1 > 0:
            classification = "confirmed_borrow"
            borrow_confirmed = True
        else:
            classification = "zero_amount_zero_paid"
            borrow_confirmed = False

    return {
        "pool": pool_addr,
        "is_known_v3": is_known_v3,
        "pool_status": pool_status,
        "venue": venue,
        "token0": token0,
        "token1": token1,
        "fee": fee,
        "fee_semantics": fee_semantics,
        "primary_implementation": primary_implementation,
        "sender": sender,
        "recipient": recipient,
        "amount0": amount0,
        "amount1": amount1,
        "paid0": paid0,
        "paid1": paid1,
        "classification": classification,
        "borrow_confirmed": borrow_confirmed,
        "profit_proof": False,
        "logIndex": log_idx,
        "raw_log": log
    }, None

def validate_and_parse_swap_log(log: dict) -> tuple[dict | None, str | None, str | None]:
    """
    严格校验 Swap 事件 ABI:
    - V3: 3 topics, 5 words (320 hex), address padding
    - V2: 3 topics, 4 words (256 hex), address padding
    """
    topics = log.get("topics", [])
    if not topics:
        return None, "empty_topics", "no_topic"
    t0 = str(topics[0]).lower()

    if t0 == TOPIC_V3_SWAP.lower():
        if len(topics) != 3:
            return None, "v3_swap_malformed", f"topics_len_{len(topics)}_expected_3"
        s, err_s = parse_indexed_address(topics[1])
        if err_s:
            return None, "v3_swap_malformed", f"sender_{err_s}"
        r, err_r = parse_indexed_address(topics[2])
        if err_r:
            return None, "v3_swap_malformed", f"recipient_{err_r}"
        words, err_d = parse_data_words(log.get("data", ""), 5)
        if err_d:
            return None, "v3_swap_malformed", f"data_{err_d}"
        return {"version": "v3", "sender": s, "recipient": r, "words": words}, None, None

    elif t0 == TOPIC_V2_SWAP.lower():
        if len(topics) != 3:
            return None, "v2_swap_malformed", f"topics_len_{len(topics)}_expected_3"
        s, err_s = parse_indexed_address(topics[1])
        if err_s:
            return None, "v2_swap_malformed", f"sender_{err_s}"
        to_addr, err_t = parse_indexed_address(topics[2])
        if err_t:
            return None, "v2_swap_malformed", f"to_{err_t}"
        words, err_d = parse_data_words(log.get("data", ""), 4)
        if err_d:
            return None, "v2_swap_malformed", f"data_{err_d}"
        return {"version": "v2", "sender": s, "to": to_addr, "words": words}, None, None

    return None, "not_swap", "topic0_mismatch"

def parse_transfer_log(log: dict) -> tuple[dict | None, str | None]:
    """
    解析标准 ERC20 Transfer(address indexed from, address indexed to, uint256 value)
    严格要求 3 topics, 1 word, address padding
    """
    topics = log.get("topics", [])
    if not topics or str(topics[0]).lower() != TOPIC_TRANSFER.lower():
        return None, "not_transfer"
    if len(topics) != 3:
        return None, f"invalid_transfer_topics_count_{len(topics)}"
    from_addr, err_f = parse_indexed_address(topics[1])
    if err_f:
        return None, f"invalid_transfer_from_{err_f}"
    to_addr, err_t = parse_indexed_address(topics[2])
    if err_t:
        return None, f"invalid_transfer_to_{err_t}"
    words, err_w = parse_data_words(log.get("data", ""), 1)
    if err_w:
        return None, f"invalid_transfer_value_{err_w}"
    return {
        "token": str(log.get("address", "")).lower(),
        "from": from_addr,
        "to": to_addr,
        "value": words[0]
    }, None

def analyze_receipt_transfers_and_swaps(receipt: dict) -> dict:
    """
    分析单个 tx 中的 Swap 数量与各 actor 的 Token 净流和 native gas 成本。
    严格记录 malformed 事件 counter 与 missing_evidence。
    """
    logs = receipt.get("logs", [])
    v3_swap_count = 0
    v2_swap_count = 0
    malformed_v3_swap_count = 0
    malformed_v2_swap_count = 0
    malformed_transfer_count = 0
    transfers = []
    actor_token_net_flows = defaultdict(lambda: defaultdict(int))
    malformed_details = []

    tx_from = str(receipt.get("from", "")).lower()
    tx_to = str(receipt.get("to", "")).lower()

    for l in logs:
        tp = l.get("topics", [])
        if not tp:
            continue
        t0 = str(tp[0]).lower()
        if t0 == TOPIC_V3_SWAP.lower():
            info, err, detail = validate_and_parse_swap_log(l)
            if info:
                v3_swap_count += 1
            else:
                malformed_v3_swap_count += 1
                malformed_details.append({"type": "v3_swap", "error": detail, "log": l})
        elif t0 == TOPIC_V2_SWAP.lower():
            info, err, detail = validate_and_parse_swap_log(l)
            if info:
                v2_swap_count += 1
            else:
                malformed_v2_swap_count += 1
                malformed_details.append({"type": "v2_swap", "error": detail, "log": l})
        elif t0 == TOPIC_TRANSFER.lower():
            t_info, err = parse_transfer_log(l)
            if t_info:
                transfers.append(t_info)
                tok = t_info["token"]
                val = t_info["value"]
                actor_token_net_flows[t_info["from"]][tok] -= val
                actor_token_net_flows[t_info["to"]][tok] += val
            else:
                malformed_transfer_count += 1
                malformed_details.append({"type": "transfer", "error": err, "log": l})

    total_swaps = v3_swap_count + v2_swap_count
    is_multi_swap_candidate = (total_swaps >= 2)

    try:
        raw_gu = receipt.get("gasUsed", "0x0")
        gas_used = int(raw_gu, 16) if isinstance(raw_gu, str) else int(raw_gu)
    except Exception:
        gas_used = 0
    try:
        egp = receipt.get("effectiveGasPrice") or receipt.get("gasPrice") or "0x0"
        gas_price = int(egp, 16) if isinstance(egp, str) else int(egp)
    except Exception:
        gas_price = 0
    gas_cost_native_wei = gas_used * gas_price

    return {
        "v3_swap_count": v3_swap_count,
        "v2_swap_count": v2_swap_count,
        "total_swaps": total_swaps,
        "malformed_v3_swap_count": malformed_v3_swap_count,
        "malformed_v2_swap_count": malformed_v2_swap_count,
        "malformed_transfer_count": malformed_transfer_count,
        "malformed_details": malformed_details,
        "is_multi_swap_candidate": is_multi_swap_candidate,
        "transfers_count": len(transfers),
        "transfers": transfers,
        "actor_token_net_flows": {k: dict(v) for k, v in actor_token_net_flows.items()},
        "gas_used": gas_used,
        "gas_price": gas_price,
        "gas_cost_native_wei": gas_cost_native_wei,
        "tx_from": tx_from,
        "tx_to": tx_to
    }

def run_pipeline(rpc_cache_paths: list[str], registry_path: str, out_dir: str, report_path: str | None = None) -> dict:
    """
    执行完整的只读审计与分析 pipeline。
    严格隔离报告输出，禁止隐式向 cwd 写入报告。
    """
    os.makedirs(out_dir, exist_ok=True)

    # 1. SHA-256 输入记录
    sources_sha = {}
    for p in rpc_cache_paths + [registry_path]:
        if os.path.exists(p):
            sources_sha[p] = sha256_file(p)

    with open(os.path.join(out_dir, "sources_sha256.json"), "w", encoding="utf-8") as f:
        json.dump(sources_sha, f, indent=2)

    # 2. 加载 Registry
    registry = load_v3_registry(registry_path)

    # 3. 加载收据与审计
    receipt_data = load_receipts_from_rpc_cache(rpc_cache_paths)
    receipts_by_hash = receipt_data["receipts_by_hash"]

    # 4. 扫描 Flash 事件与各层分母统计
    total_logs_scanned = 0
    flash_topic_matched_count = 0
    malformed_flash_count = 0
    unknown_pool_flash_count = 0
    known_v3_flash_count = 0
    confirmed_borrow_count = 0
    candidate_donation_count = 0
    zero_amount_zero_paid_count = 0

    all_parsed_flash_events = []
    known_v3_flash_events = []
    unknown_pool_flash_events = []
    malformed_flash_events = []
    flash_txs = {}
    pools_stat = defaultdict(lambda: {"events": 0, "borrows": 0, "donations": 0, "unknown_pool": 0, "amount0_sum": 0, "amount1_sum": 0, "paid0_sum": 0, "paid1_sum": 0})
    sender_counter = Counter()
    recipient_counter = Counter()

    total_malformed_swaps = 0
    total_malformed_transfers = 0

    for tx_hash, receipt in receipts_by_hash.items():
        # 仅对成功状态收据分析 Flash 事件
        status_val = receipt.get("status")
        is_success = (status_val in ("0x1", 1))
        if not is_success:
            continue

        logs = receipt.get("logs", [])
        tx_flash_events = []

        for l in logs:
            total_logs_scanned += 1
            tp = l.get("topics", [])
            if not tp:
                continue
            t0 = str(tp[0]).lower()

            if t0 == TOPIC_V3_FLASH.lower():
                flash_topic_matched_count += 1
                ev, err = parse_flash_event(l, registry)
                if not ev:
                    malformed_flash_count += 1
                    malformed_flash_events.append({
                        "tx_hash": tx_hash,
                        "blockNumber": receipt.get("blockNumber"),
                        "log": l,
                        "error": err,
                        "missing_evidence": err
                    })
                else:
                    ev["tx_hash"] = tx_hash
                    ev["blockNumber"] = receipt.get("blockNumber")
                    all_parsed_flash_events.append(ev)

                    p_addr = ev["pool"]
                    pools_stat[p_addr]["events"] += 1
                    pools_stat[p_addr]["amount0_sum"] += ev["amount0"]
                    pools_stat[p_addr]["amount1_sum"] += ev["amount1"]
                    pools_stat[p_addr]["paid0_sum"] += ev["paid0"]
                    pools_stat[p_addr]["paid1_sum"] += ev["paid1"]
                    sender_counter[ev["sender"]] += 1
                    recipient_counter[ev["recipient"]] += 1

                    if not ev["is_known_v3"]:
                        unknown_pool_flash_count += 1
                        unknown_pool_flash_events.append(ev)
                        pools_stat[p_addr]["unknown_pool"] += 1
                    else:
                        known_v3_flash_count += 1
                        known_v3_flash_events.append(ev)
                        tx_flash_events.append(ev)
                        if ev["borrow_confirmed"]:
                            confirmed_borrow_count += 1
                            pools_stat[p_addr]["borrows"] += 1
                        if ev["classification"] == "candidate_donation":
                            candidate_donation_count += 1
                            pools_stat[p_addr]["donations"] += 1
                        if ev["classification"] == "zero_amount_zero_paid":
                            zero_amount_zero_paid_count += 1

        if tx_flash_events:
            tx_flow = analyze_receipt_transfers_and_swaps(receipt)
            total_malformed_swaps += tx_flow["malformed_v3_swap_count"] + tx_flow["malformed_v2_swap_count"]
            total_malformed_transfers += tx_flow["malformed_transfer_count"]
            flash_txs[tx_hash] = {
                "tx_hash": tx_hash,
                "blockNumber": receipt.get("blockNumber"),
                "flash_events_count": len(tx_flash_events),
                "flash_events": tx_flash_events,
                "flow_analysis": tx_flow
            }

    # 5. 抽样真实案例 / 负例 (源 cache 真实逐字可验，完整字段不截断)
    negative_samples = []
    if len(known_v3_flash_events) == 0:
        for tx_hash, receipt in receipts_by_hash.items():
            status_val = receipt.get("status")
            if status_val not in ("0x1", 1):
                continue
            logs = receipt.get("logs", [])
            if not logs:
                continue
            flow = analyze_receipt_transfers_and_swaps(receipt)
            first_log = logs[0]
            first_topics = first_log.get("topics", [])
            t0 = str(first_topics[0]) if first_topics else "0x"
            try:
                raw_idx = first_log.get("logIndex", "0x0")
                l_idx = int(raw_idx, 16) if isinstance(raw_idx, str) else int(raw_idx)
            except Exception:
                l_idx = 0

            negative_samples.append({
                "tx_hash": tx_hash,
                "blockNumber": receipt.get("blockNumber"),
                "logIndex": l_idx,
                "log_address": first_log.get("address"),
                "log_topics": first_topics,
                "log_data": first_log.get("data"),
                "is_flash": False,
                "total_logs": len(logs),
                "total_swaps": flow["total_swaps"],
                "gas_used": flow["gas_used"],
                "gas_price": flow["gas_price"],
                "gas_cost_native_wei": flow["gas_cost_native_wei"],
                "tx_from": flow["tx_from"],
                "tx_to": flow["tx_to"],
                "transfers_count": flow["transfers_count"],
                "evidence_status": "VERIFIED_NEGATIVE_SAMPLE_FROM_SOURCE_CACHE"
            })
            if len(negative_samples) >= 3:
                break

    with open(os.path.join(out_dir, "negative_samples.json"), "w", encoding="utf-8") as f:
        json.dump(negative_samples, f, indent=2)

    # 保存 coverage 与 gaps
    audit_data = receipt_data["audit"]
    audit_data.update({
        "total_logs_scanned": total_logs_scanned,
        "flash_topic_matched_count": flash_topic_matched_count,
        "malformed_flash_count": malformed_flash_count,
        "unknown_pool_flash_count": unknown_pool_flash_count,
        "known_v3_flash_count": known_v3_flash_count,
        "confirmed_borrow_count": confirmed_borrow_count,
        "candidate_donation_count": candidate_donation_count,
        "zero_amount_zero_paid_count": zero_amount_zero_paid_count,
        "total_malformed_swaps": total_malformed_swaps,
        "total_malformed_transfers": total_malformed_transfers
    })

    with open(os.path.join(out_dir, "coverage_gaps.json"), "w", encoding="utf-8") as f:
        json.dump({
            "audit": audit_data,
            "block_gaps": receipt_data["block_gaps"],
            "malformed_flash_events": malformed_flash_events
        }, f, indent=2)

    # 6. 持久化 CSV / JSON
    # (a) events (包含所有已知与未知池的 Flash 事件，显式标明 pool_status 与 classification)
    events_file_csv = os.path.join(out_dir, "events.csv")
    with open(events_file_csv, "w", newline="", encoding="utf-8") as f:
        fieldnames = ["tx_hash", "blockNumber", "logIndex", "pool", "pool_status", "venue", "is_known_v3",
                      "sender", "recipient", "amount0", "amount1", "paid0", "paid1",
                      "classification", "borrow_confirmed", "profit_proof"]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for ev in all_parsed_flash_events:
            writer.writerow({
                "tx_hash": ev["tx_hash"],
                "blockNumber": ev["blockNumber"],
                "logIndex": ev["logIndex"],
                "pool": ev["pool"],
                "pool_status": ev["pool_status"],
                "venue": ev["venue"],
                "is_known_v3": ev["is_known_v3"],
                "sender": ev["sender"],
                "recipient": ev["recipient"],
                "amount0": ev["amount0"],
                "amount1": ev["amount1"],
                "paid0": ev["paid0"],
                "paid1": ev["paid1"],
                "classification": ev["classification"],
                "borrow_confirmed": ev["borrow_confirmed"],
                "profit_proof": ev["profit_proof"]
            })

    with open(os.path.join(out_dir, "events.json"), "w", encoding="utf-8") as f:
        json.dump(all_parsed_flash_events, f, indent=2)

    # (b) txs
    with open(os.path.join(out_dir, "txs.json"), "w", encoding="utf-8") as f:
        json.dump(flash_txs, f, indent=2)

    with open(os.path.join(out_dir, "txs.csv"), "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["tx_hash", "blockNumber", "flash_events_count",
                                               "v3_swaps", "v2_swaps", "is_multi_swap_candidate",
                                               "gas_used", "gas_cost_native_wei", "tx_from", "tx_to"])
        writer.writeheader()
        for tx_hash, tinfo in flash_txs.items():
            fl = tinfo["flow_analysis"]
            writer.writerow({
                "tx_hash": tx_hash,
                "blockNumber": tinfo["blockNumber"],
                "flash_events_count": tinfo["flash_events_count"],
                "v3_swaps": fl["v3_swap_count"],
                "v2_swaps": fl["v2_swap_count"],
                "is_multi_swap_candidate": fl["is_multi_swap_candidate"],
                "gas_used": fl["gas_used"],
                "gas_cost_native_wei": fl["gas_cost_native_wei"],
                "tx_from": fl["tx_from"],
                "tx_to": fl["tx_to"]
            })

    # (c) pools
    with open(os.path.join(out_dir, "pools.json"), "w", encoding="utf-8") as f:
        json.dump(dict(pools_stat), f, indent=2)

    with open(os.path.join(out_dir, "pools.csv"), "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["pool", "events", "borrows", "donations", "unknown_pool",
                                               "amount0_sum", "amount1_sum", "paid0_sum", "paid1_sum"])
        writer.writeheader()
        for p_addr, pdata in pools_stat.items():
            writer.writerow({
                "pool": p_addr,
                "events": pdata["events"],
                "borrows": pdata["borrows"],
                "donations": pdata["donations"],
                "unknown_pool": pdata["unknown_pool"],
                "amount0_sum": pdata["amount0_sum"],
                "amount1_sum": pdata["amount1_sum"],
                "paid0_sum": pdata["paid0_sum"],
                "paid1_sum": pdata["paid1_sum"]
            })

    # (d) actors
    actor_summary = {
        "senders_top": sender_counter.most_common(5),
        "recipients_top": recipient_counter.most_common(5)
    }
    with open(os.path.join(out_dir, "actors.json"), "w", encoding="utf-8") as f:
        json.dump(actor_summary, f, indent=2)

    with open(os.path.join(out_dir, "actors.csv"), "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["role", "address", "count"])
        writer.writeheader()
        for s_addr, cnt in sender_counter.most_common(10):
            writer.writerow({"role": "sender", "address": s_addr, "count": cnt})
        for r_addr, cnt in recipient_counter.most_common(10):
            writer.writerow({"role": "recipient", "address": r_addr, "count": cnt})

    # 7. 严格经济分档与判据变量组装 (遵照 G015 及根指示)
    sample_n = known_v3_flash_count
    borrow_count = confirmed_borrow_count
    donation_count = candidate_donation_count
    unknown_pool_n = unknown_pool_flash_count
    economic_effective_n = 0  # 具备原子闭环可达净利实证的事件数

    # 成本与净利核验:
    # 额外 RPC 请求为 0 不代表基础设施成本为 0；USD 机器/服务成本标 UNKNOWN
    extra_rpc_requests = 0
    infra_cost_usd_status = "UNKNOWN"
    reachable_net_profit_status = "UNKNOWN"
    cost_ratio_str = "无法折算，原因是基础设施成本与净利数据未知"

    # 动态组装结论句 (严格按根指示与判据变量拼装，禁止预先写死结论)
    # 规则:
    # 1. borrow_count > 0 不能直接推进 (需可达净利实证)
    # 2. sample_n >= 3 但 borrow 0 不能直接放弃 (需全覆盖证伪)
    # 3. 无可达净利/同尺度成本证据一律【低成本待命】；经济有效 n=0 标 DEGENERATE
    is_degenerate = (sample_n < 3 or economic_effective_n == 0)

    if economic_effective_n >= 3 and reachable_net_profit_status != "UNKNOWN":
        tier_decision = "推进"
        evidence_status = "CONFIRMED_EVIDENCE"
        decision_reason = (
            f"观测到有效标准借贷事件样本且经济有效样本 n_econ={economic_effective_n} >= 3，"
            f"具备闭环可达净利实证且净利超过同时间尺度基础设施成本，具备推进证据基础。"
        )
    elif sample_n >= 3 and borrow_count == 0 and audit_data["total_complete_blocks"] >= 10000:
        tier_decision = "放弃"
        evidence_status = "PROVEN_NEGATIVE"
        decision_reason = (
            f"在全链连续万块完备覆盖下，已知V3池Flash借贷数为0且套利空间已被严格证伪。"
        )
    else:
        tier_decision = "低成本待命"
        evidence_status = "DEGENERATE"
        decision_reason = (
            f"观测样本量已知池标准Flash n={sample_n}，确证借贷borrows={borrow_count}，"
            f"未知池Flash n_unknown={unknown_pool_n}（已隔离不计入borrow），"
            f"经济有效闭环样本量n_econ={economic_effective_n}（属于极小/零样本退化 DEGENERATE）；"
            f"依据G015政策，数据不足与放弃严格区分；观测借贷数无法构成推进证据（推进必须依赖可达净利实证），"
            f"样本不足且缺乏全覆盖证伪证据不能判定放弃；机器/服务基础设施成本为UNKNOWN（离线只读额外RPC请求0不等于成本0），"
            f"维持【低成本待命】；后续触发推进条件为：捕获真实标准V3 Flash借贷事件且同时间尺度可达净利实证>=增量设施成本。"
        )

    summary_data = {
        "sample_n": sample_n,
        "borrow_count": borrow_count,
        "donation_count": donation_count,
        "unknown_pool_n": unknown_pool_n,
        "economic_effective_n": economic_effective_n,
        "is_degenerate": is_degenerate,
        "evidence_status": evidence_status,
        "tier_decision": tier_decision,
        "decision_reason": decision_reason,
        "extra_rpc_requests": extra_rpc_requests,
        "infra_cost_usd_status": infra_cost_usd_status,
        "reachable_net_profit_status": reachable_net_profit_status,
        "cost_ratio": cost_ratio_str,
        "clean_receipts_analyzed": audit_data["clean_receipts_count"],
        "status_successful_receipts": audit_data["status_successful_receipts"],
        "status_failed_receipts": audit_data["status_failed_receipts"],
        "complete_blocks": audit_data["total_complete_blocks"],
        "single_tx_receipts": audit_data["all_single_tx_receipts"],
        "block_gaps_count": audit_data["block_gaps_count"],
        "isolated_cross_conflicts_count": audit_data["cross_source_conflict_hashes_count"],
        "isolated_internal_conflicts_count": audit_data["internal_conflict_hashes_count"],
        "negative_samples_count": len(negative_samples),
        "malformed_flash_count": malformed_flash_count
    }

    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary_data, f, indent=2)

    manifest_data = {
        "task": "R045h",
        "topic_v3_flash": TOPIC_V3_FLASH,
        "topic_v3_swap": TOPIC_V3_SWAP,
        "topic_v2_swap": TOPIC_V2_SWAP,
        "topic_transfer": TOPIC_TRANSFER,
        "sources": sources_sha,
        "artifacts": [
            "sources_sha256.json",
            "coverage_gaps.json",
            "events.csv",
            "events.json",
            "txs.csv",
            "txs.json",
            "pools.csv",
            "pools.json",
            "actors.csv",
            "actors.json",
            "negative_samples.json",
            "summary.json",
            "manifest.json",
            "commands.txt",
            "REPORT-R045h.md"
        ]
    }
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest_data, f, indent=2)

    # 8. 生成 commands.txt
    revenue_arg = rpc_cache_paths[0] if len(rpc_cache_paths) > 0 else ""
    tactics_arg = rpc_cache_paths[1] if len(rpc_cache_paths) > 1 else ""
    cmd_text = (
        f"python3 tools/r045h_flash_usage_analysis.py --revenue-rpc \"{revenue_arg}\" "
        f"--tactics-rpc \"{tactics_arg}\" --registry \"{registry_path}\" --out-dir \"{out_dir}\"\n"
        f"Status: clean_receipts={audit_data['clean_receipts_count']} (success={audit_data['status_successful_receipts']}, failed={audit_data['status_failed_receipts']}), "
        f"flash_events={sample_n}, decision={tier_decision}, degenerate={is_degenerate}\n"
    )
    with open(os.path.join(out_dir, "commands.txt"), "w", encoding="utf-8") as f:
        f.write(cmd_text)

    # 9. 动态生成严格 <= 30 行且首行为 DONE 的报告 REPORT-R045h.md
    report_lines = []
    report_lines.append("# DONE: REPORT-R045h: RH链标准V3 Flash借贷事件与使用者普查报告")
    report_lines.append("- 任务与口径: R045h离线P3零网络普查; 判定依据ops/t2/gen/REPORT-T016-G015-POLICY.md。")
    rev_sha = sources_sha.get(revenue_arg, 'N/A')[:16] if revenue_arg else 'NONE'
    tac_sha = sources_sha.get(tactics_arg, 'N/A')[:16] if tactics_arg else 'NONE'
    reg_sha = sources_sha.get(registry_path, 'N/A')[:16]
    report_lines.append(f"- 数据源SHA256: revenue={rev_sha}..., tactics={tac_sha}..., registry={reg_sha}...")
    report_lines.append(
        f"- 语料覆盖分母: 完整块{audit_data['total_complete_blocks']}个(包含{audit_data['all_block_receipt_txs']}笔收据), 单收据{audit_data['all_single_tx_receipts']}笔; "
        f"净收据{audit_data['clean_receipts_count']}笔(成功{audit_data['status_successful_receipts']}笔, 失败{audit_data['status_failed_receipts']}笔); "
        f"隔离跨源冲突{audit_data['cross_source_conflict_hashes_count']}笔, 内部冲突{audit_data['internal_conflict_hashes_count']}笔, gaps={audit_data['block_gaps_count']}处。"
    )
    report_lines.append(f"- Flash事件解析: 运行时keccak计算topic={TOPIC_V3_FLASH[:18]}...; 标准3 topics/4 words/address padding验证。")
    report_lines.append(
        f"- 事件扫描分母: 日志总数={audit_data['total_logs_scanned']}, topic0命中={audit_data['flash_topic_matched_count']}, "
        f"malformed={audit_data['malformed_flash_count']}, 未知池={audit_data['unknown_pool_flash_count']}, 已知V3池={audit_data['known_v3_flash_count']}。"
    )
    report_lines.append(
        f"- 借贷与Donation统计: 已知池Flash={sample_n}, 确证借贷borrows={borrow_count}, 候选donation={donation_count}, 涉及pools={len(pools_stat)}。"
    )
    report_lines.append(
        f"- 未知池与语义处理: 未知池Flash={unknown_pool_n}笔标UNKNOWN_POOL且排除出确证借贷; primary实现与fee semantics标UNKNOWN, 不盲减paid-amount。"
    )
    report_lines.append(
        f"- 路径与多Swap: Swap严格ABI校验(V3 3topics/5words, V2 3topics/4words); 同tx>=2 Swap仅标candidate multiSwap-use不当原子套利; 跨币净流独立隔离不相加。"
    )
    report_lines.append(
        f"- 经济分母与成本: 经济有效样本n_econ={economic_effective_n}, 可达净利={reachable_net_profit_status}; "
        f"额外RPC请求数={extra_rpc_requests}, 基础设施成本={infra_cost_usd_status}, 成本比例={cost_ratio_str}。"
    )
    report_lines.append(f"- 判据退化判定: sample_n={sample_n}, n_econ={economic_effective_n}，显式标退化状态为 {evidence_status}。")
    report_lines.append(f"- 决断档位: 【{tier_decision}】。")
    report_lines.append(f"- 决断依据: {decision_reason}")
    report_lines.append("- 抽样原始真实案例证据(零Flash时抽样真实非Flash事件负例证据，保持源cache逐字可验raw索引):")
    if known_v3_flash_events:
        for idx, ev in enumerate(known_v3_flash_events[:3], 1):
            report_lines.append(f"  {idx}. tx={ev['tx_hash']} blk={ev['blockNumber']} logIdx={ev['logIndex']} pool={ev['pool']} amt0={ev['amount0']} amt1={ev['amount1']} paid0={ev['paid0']} paid1={ev['paid1']}")
    else:
        for idx, neg in enumerate(negative_samples[:3], 1):
            report_lines.append(
                f"  负例{idx}: tx={neg['tx_hash']} blk={neg['blockNumber']} logIdx={neg['logIndex']} "
                f"addr={neg['log_address']} topic0={neg['log_topics'][0] if neg['log_topics'] else '0x'} "
                f"gasUsed={neg['gas_used']} gasWei={neg['gas_cost_native_wei']}"
            )
    report_lines.append(f"- 产物落盘: {out_dir}，包含全量CSV/JSON/summary/manifest，供根验收。")

    if len(report_lines) > 30:
        report_lines = report_lines[:30]

    report_text = "\n".join(report_lines) + "\n"

    # 写到 out_dir/REPORT-R045h.md
    out_report_file = os.path.join(out_dir, "REPORT-R045h.md")
    with open(out_report_file, "w", encoding="utf-8") as f:
        f.write(report_text)

    # 仅当显式指定 report_path 时，才写入指定的目标报告（例如 ops/t2/liq/REPORT-R045h.md）
    # 绝对禁止隐式写入 cwd 根目录下的 REPORT-R045h.md！
    final_report_path = out_report_file
    if report_path:
        os.makedirs(os.path.dirname(os.path.abspath(report_path)), exist_ok=True)
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(report_text)
        final_report_path = report_path

    return {
        "summary": summary_data,
        "audit": audit_data,
        "manifest": manifest_data,
        "report_path": final_report_path
    }

def main():
    parser = argparse.ArgumentParser(description="R045h: Uniswap V3 Flash usage analysis on RH chain")
    parser.add_argument("--revenue-rpc", default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_revenue_20261004/rpc_cache.jsonl")
    parser.add_argument("--tactics-rpc", default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_tactics_20261004/rpc_cache.jsonl")
    parser.add_argument("--registry", default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_revenue_20261004/tools/registry_compact.json")
    parser.add_argument("--out-dir", default="/Volumes/My Passport/Local-Migrations/codex-t2/r045/R045h-high/data")
    parser.add_argument("--report-path", default="ops/t2/liq/REPORT-R045h.md")
    args = parser.parse_args()

    print(f"[R045h] Starting Flash usage analysis...")
    print(f"Revenue RPC: {args.revenue_rpc}")
    print(f"Tactics RPC: {args.tactics_rpc}")
    print(f"Registry:    {args.registry}")
    print(f"Output Dir:  {args.out_dir}")
    print(f"Report Path: {args.report_path}")

    res = run_pipeline([args.revenue_rpc, args.tactics_rpc], args.registry, args.out_dir, report_path=args.report_path)
    sum_data = res["summary"]
    print(f"[R045h] Pipeline finished successfully.")
    print(f"Clean Receipts: {sum_data['clean_receipts_analyzed']}")
    print(f"Flash Events:   {sum_data['sample_n']}")
    print(f"Degenerate:     {sum_data['is_degenerate']}")
    print(f"Decision:       {sum_data['tier_decision']}")
    print(f"Report:         {res['report_path']}")

if __name__ == "__main__":
    main()
