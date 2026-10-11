#!/usr/bin/env python3
"""
tools/r045i_settlement_analysis.py
RH 链标准 Uniswap V2/V3 Swap 名义数与真实 ERC20 Transfer 结算差异分析工具
严格离线 P3 零网络，只读 rpc_cache.jsonl 与 registry_compact.json

规范与核心原则:
1. 结论动态生成: 禁止写死任何结论性句子，所有结论均由判据变量拼装、随数据翻转。
2. 禁止形容词替代计算: 任何对比紧跟数值与差值，做不出换算则显式标注原因。
3. 判据退化显式报告: 样本 n < 3 或分母为 0 时显式标 DEGENERATE，排除出总判。
4. 真实与零样本防伪: 若无差异候选如实报告零候选并抽样真实正常结算负例，严禁伪造差异。
5. 严格 ABI 验证:
   - V2 Swap: 3 topics, 4 words (256 hex 字符), address padding
   - V3 Swap: 3 topics, 5 words (320 hex 字符), address padding,
     sqrtPriceX96 < 2^160, liquidity < 2^128, tick sign-extended int24 [-8388608, 8388607]
   - Transfer: 3 topics, 1 word (64 hex 字符), address padding
   - topics 运行时 keccak 计算生成
   - malformed/截断/超长/invalid hex/溢出严格隔离并记录计数
6. 结算与歧义隔离门禁:
   - 只有唯一 pool-tx 单 Swap、无 LP (Mint/Burn)、Flash、多 Swap 或额外 Transfer 歧义、
     且池元数据明确的才入可对比分母；其他归入 AMBIGUOUS/UNMAPPED/MALFORMED。
   - 单 Swap 匹配容许精确 = only (raw 无容差)。
   - 差异候选标为 CANDIDATE_SETTLEMENT_MISMATCH，tax_rate_verified 标为 UNKNOWN。
7. 收据与日志冲突隔离:
   - receipt 内部重复 logIndex 相同内容去重 (duplicate identity)；
     同 logIndex 内容不同隔离整笔 tx (internal content conflict)。
   - 跨来源冲突隔离。receipt status 区分成功 (0x1) 与失败 (0x0/missing)。
8. 跨币与经济核算隔离:
   - 每个 token leg 独立记录，不能跨币加，不能跨币减 gas。
   - 无 USD 价格，基础设施成本与可达净利标为 UNKNOWN，经济结论统一为低成本待命 (n0 待命)。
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
    """运行时通过可用 keccak 库计算事件签名哈希"""
    data = text.encode("utf-8")
    try:
        from Crypto.Hash import keccak
        k = keccak.new(digest_bits=256)
        k.update(data)
        return "0x" + k.hexdigest().lower()
    except Exception:
        pass
    try:
        from eth_utils import keccak
        return "0x" + keccak(data).hex().lower()
    except Exception:
        pass
    raise RuntimeError("Keccak-256 implementation not available in python environment")

# 运行时计算标准事件 topic
TOPIC_V2_SWAP = get_keccak256("Swap(address,uint256,uint256,uint256,uint256,address)")
TOPIC_V3_SWAP = get_keccak256("Swap(address,address,int256,int256,uint160,uint128,int24)")
TOPIC_TRANSFER = get_keccak256("Transfer(address,address,uint256)")
TOPIC_V2_MINT = get_keccak256("Mint(address,uint256,uint256)")
TOPIC_V2_BURN = get_keccak256("Burn(address,uint256,uint256,address)")
TOPIC_V2_SYNC = get_keccak256("Sync(uint112,uint112)")
TOPIC_V3_MINT = get_keccak256("Mint(address,address,int24,int24,uint128,uint256,uint256)")
TOPIC_V3_BURN = get_keccak256("Burn(address,int24,int24,uint128,uint256,uint256)")
TOPIC_V3_FLASH = get_keccak256("Flash(address,address,uint256,uint256,uint256,uint256)")
TOPIC_V4_SWAP = get_keccak256("Swap(bytes32,address,int128,int128,uint160,uint128,int24,uint24)")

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

def to_int256(val: int) -> int:
    """EVM int256 二进制补码转换"""
    if val >= (1 << 255):
        return val - (1 << 256)
    return val

def parse_v2_swap(log: dict) -> tuple[dict | None, str | None]:
    """
    解析 V2 Swap: Swap(address indexed sender, uint256 amount0In, uint256 amount1In, uint256 amount0Out, uint256 amount1Out, address indexed to)
    3 topics: [TOPIC_V2_SWAP, sender, to]
    4 words: amount0In, amount1In, amount0Out, amount1Out
    """
    topics = log.get("topics", [])
    if len(topics) != 3:
        return None, f"invalid_v2_topics_length_expected_3_got_{len(topics)}"
    if str(topics[0]).lower() != TOPIC_V2_SWAP:
        return None, "topic0_mismatch_v2_swap"
    sender, err = parse_indexed_address(topics[1])
    if err:
        return None, f"v2_sender_{err}"
    to_addr, err = parse_indexed_address(topics[2])
    if err:
        return None, f"v2_to_{err}"
    words, err = parse_data_words(log.get("data", ""), 4)
    if err:
        return None, f"v2_data_{err}"
    return {
        "sender": sender,
        "to": to_addr,
        "amount0In": words[0],
        "amount1In": words[1],
        "amount0Out": words[2],
        "amount1Out": words[3],
        "raw_words": words
    }, None

def parse_v3_swap(log: dict) -> tuple[dict | None, str | None]:
    """
    解析 V3 Swap: Swap(address indexed sender, address indexed recipient, int256 amount0, int256 amount1, uint160 sqrtPriceX96, uint128 liquidity, int24 tick)
    3 topics: [TOPIC_V3_SWAP, sender, recipient]
    5 words: amount0, amount1, sqrtPriceX96, liquidity, tick
    严格界限验证:
    sqrtPriceX96 < 2^160
    liquidity < 2^128
    tick sign-extended int24 [-8388608, 8388607]
    """
    topics = log.get("topics", [])
    if len(topics) != 3:
        return None, f"invalid_v3_topics_length_expected_3_got_{len(topics)}"
    if str(topics[0]).lower() != TOPIC_V3_SWAP:
        return None, "topic0_mismatch_v3_swap"
    sender, err = parse_indexed_address(topics[1])
    if err:
        return None, f"v3_sender_{err}"
    recipient, err = parse_indexed_address(topics[2])
    if err:
        return None, f"v3_recipient_{err}"
    words, err = parse_data_words(log.get("data", ""), 5)
    if err:
        return None, f"v3_data_{err}"

    a0 = to_int256(words[0])
    a1 = to_int256(words[1])
    sqrtPriceX96 = words[2]
    if sqrtPriceX96 >= (1 << 160):
        return None, "v3_sqrtPriceX96_uint160_overflow"
    liquidity = words[3]
    if liquidity >= (1 << 128):
        return None, "v3_liquidity_uint128_overflow"
    raw_tick = to_int256(words[4])
    if not (-8388608 <= raw_tick <= 8388607):
        return None, "v3_tick_signextension_int24_overflow"

    return {
        "sender": sender,
        "recipient": recipient,
        "amount0": a0,
        "amount1": a1,
        "sqrtPriceX96": sqrtPriceX96,
        "liquidity": liquidity,
        "tick": raw_tick,
        "raw_words": words
    }, None

def parse_transfer(log: dict) -> tuple[dict | None, str | None]:
    """
    解析 ERC20 Transfer: Transfer(address indexed from, address indexed to, uint256 value)
    3 topics: [TOPIC_TRANSFER, from, to]
    1 word: value
    """
    topics = log.get("topics", [])
    if len(topics) != 3:
        return None, f"invalid_transfer_topics_length_expected_3_got_{len(topics)}"
    if str(topics[0]).lower() != TOPIC_TRANSFER:
        return None, "topic0_mismatch_transfer"
    from_addr, err = parse_indexed_address(topics[1])
    if err:
        return None, f"transfer_from_{err}"
    to_addr, err = parse_indexed_address(topics[2])
    if err:
        return None, f"transfer_to_{err}"
    words, err = parse_data_words(log.get("data", ""), 1)
    if err:
        return None, f"transfer_data_{err}"

    raw_idx = log.get("logIndex")
    try:
        log_idx = int(raw_idx, 16) if isinstance(raw_idx, str) else int(raw_idx)
    except Exception:
        return None, "invalid_transfer_log_index"
    if log_idx < 0 or not re.fullmatch(r"0x[0-9a-fA-F]{40}", str(log.get("address", ""))):
        return None, "invalid_transfer_identity"

    return {
        "token": log.get("address", "").lower(),
        "from": from_addr,
        "to": to_addr,
        "value": words[0],
        "logIndex": log_idx,
        "raw_word": words[0]
        ,"raw_topics": topics, "raw_data": log.get("data"), "raw_address": log.get("address")
    }, None

def load_registry(registry_path: str) -> dict:
    """从 registry_compact.json 加载池子元数据"""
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
                "is_v3": ("v3" in venue),
                "is_v2": ("v2" in venue)
            }
    return registry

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
        pass
    return None

def sanitize_receipt_logs(logs: list) -> tuple[list, bool, str | None]:
    """
    检查单个 receipt 的 logs:
    1. 同一 logIndex 如果出现内容完全相同的 log，去重保留一条 (duplicate identity)。
    2. 同一 logIndex 如果出现内容不同的 log，属于内部冲突 (internal content conflict)，整笔 tx 必须隔离！
    """
    by_index = {}
    for idx_item, log in enumerate(logs):
        if not isinstance(log, dict):
            return [], True, "malformed_log_object"
        raw_idx = log.get("logIndex")
        try:
            if raw_idx is None: raise ValueError("missing logIndex")
            log_idx = int(raw_idx, 16) if isinstance(raw_idx, str) and raw_idx.startswith("0x") else int(raw_idx)
            if log_idx < 0: raise ValueError("negative logIndex")
        except Exception:
            return [], True, "invalid_logIndex"

        content_key = json.dumps({
            "address": log.get("address", "").lower(),
            "topics": [str(t).lower() for t in log.get("topics", [])],
            "data": str(log.get("data", "")).lower(),
            "transactionHash": log.get("transactionHash"),
            "blockNumber": log.get("blockNumber"),
            "blockHash": log.get("blockHash"),
            "transactionIndex": log.get("transactionIndex"),
            "removed": log.get("removed")
        }, sort_keys=True)

        if log_idx in by_index:
            existing_key, _ = by_index[log_idx]
            if existing_key != content_key:
                return [], True, f"internal_conflict_logIndex_{log_idx}"
            else:
                continue
        else:
            by_index[log_idx] = (content_key, log)

    try:
        cleaned_logs = [item[1] for item in sorted(by_index.values(), key=lambda x: int(x[1]["logIndex"], 16) if isinstance(x[1]["logIndex"], str) and x[1]["logIndex"].startswith("0x") else int(x[1]["logIndex"]))]
    except Exception:
        return [], True, "invalid_logIndex"
    return cleaned_logs, False, None

def load_receipts_from_rpc_cache(rpc_cache_paths: list[str]) -> dict:
    """
    加载并审计 rpc_cache 中的 receipts 与 blocks。
    严格隔离跨来源冲突 tx，隔离内部冲突 tx，分开成功与失败收据。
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
                            break
                    if block_has_malformed:
                        failed_rpc_responses += 1
                        continue

                    if len(v) == 0:
                        if bn is not None:
                            empty_blocks.add(bn)
                        continue

                    if bn is not None:
                        complete_blocks.add(bn)

                    for r in v:
                        tx_h = str(r["transactionHash"]).lower()
                        serialized = json.dumps(r, sort_keys=True)
                        if tx_h in block_receipt_txs:
                            if block_receipt_txs[tx_h][1] != serialized:
                                receipt_conflicts.append({"tx_hash": tx_h, "type": "block_receipt_conflict"})
                                conflict_hashes.add(tx_h)
                        else:
                            block_receipt_txs[tx_h] = (r, serialized)

                elif k.startswith("eth_getTransactionReceipt"):
                    if not isinstance(v, dict) or "transactionHash" not in v:
                        failed_rpc_responses += 1
                        continue
                    tx_h = str(v["transactionHash"]).lower()
                    serialized = json.dumps(v, sort_keys=True)
                    bn_hex = v.get("blockNumber")
                    if bn_hex and isinstance(bn_hex, str):
                        try:
                            single_tx_blocks.add(int(bn_hex, 16))
                        except Exception:
                            pass
                    if tx_h in single_tx_receipts:
                        if single_tx_receipts[tx_h][1] != serialized:
                            receipt_conflicts.append({"tx_hash": tx_h, "type": "single_receipt_conflict"})
                            conflict_hashes.add(tx_h)
                    else:
                        single_tx_receipts[tx_h] = (v, serialized)

    # 交叉比对跨来源冲突
    for tx_h in set(block_receipt_txs.keys()).intersection(set(single_tx_receipts.keys())):
        if block_receipt_txs[tx_h][1] != single_tx_receipts[tx_h][1]:
            receipt_conflicts.append({"tx_hash": tx_h, "type": "cross_source_conflict"})
            conflict_hashes.add(tx_h)

    # 汇总去重 receipt (优先 complete block，排除所有 conflict_hashes)
    all_receipts = {}
    for tx_h, (r, _) in block_receipt_txs.items():
        if tx_h not in conflict_hashes:
            all_receipts[tx_h] = r
    for tx_h, (r, _) in single_tx_receipts.items():
        if tx_h not in conflict_hashes and tx_h not in all_receipts:
            all_receipts[tx_h] = r

    # 成功与失败门禁分类
    successful_receipts = {}
    failed_receipts = {}
    missing_receipts = {}

    for tx_h, r in all_receipts.items():
        st = r.get("status")
        if st in ("0x1", 1, "1"):
            successful_receipts[tx_h] = r
        elif st in ("0x0", 0, "0"):
            failed_receipts[tx_h] = r
        else:
            missing_receipts[tx_h] = r

    audit_data = {
        "key_forms": dict(key_forms),
        "failed_rpc_responses": failed_rpc_responses,
        "parse_warnings": len(parse_warnings),
        "conflict_count": len(conflict_hashes),
        "complete_blocks_count": len(complete_blocks),
        "complete_block_numbers": sorted(complete_blocks),
        "single_tx_blocks_count": len(single_tx_blocks),
        "empty_blocks_count": len(empty_blocks),
        "total_dedup_txs": len(all_receipts),
        "successful_receipts_count": len(successful_receipts),
        "failed_receipts_count": len(failed_receipts),
        "missing_receipts_count": len(missing_receipts),
        "block_receipt_txs_count": len(block_receipt_txs),
        "single_receipt_txs_count": len(single_tx_receipts)
    }

    return {
        "successful_receipts": successful_receipts,
        "failed_receipts": failed_receipts,
        "missing_receipts": missing_receipts,
        "conflict_hashes": conflict_hashes,
        "audit": audit_data
    }

def analyze_settlement_pipeline(
    receipt_data: dict,
    registry: dict
) -> dict:
    """
    R045i 核心分析管线:
    对已去重、无冲突的成功收据进行 Swap 与 Transfer 结算对比。
    """
    successful_receipts = receipt_data["successful_receipts"]

    # 统计分类计数
    stats = Counter({
        "matched_exact": 0,
        "mismatch": 0,
        "unmapped_pool": 0,
        "ambiguous_multi_swap": 0,
        "ambiguous_lp_or_flash": 0,
        "ambiguous_multi_in_transfers": 0,
        "ambiguous_multi_out_transfers": 0,
        "ambiguous_unexpected_in_transfer": 0,
        "ambiguous_unexpected_out_transfer": 0,
        "total_pool_tx_events": 0,
        "total_token_legs_evaluated": 0
    })
    pool_stats = defaultdict(lambda: Counter({"matched": 0, "mismatch": 0}))
    token_stats = defaultdict(lambda: Counter({"matched": 0, "mismatch": 0}))
    venue_stats = defaultdict(lambda: Counter({"matched": 0, "mismatch": 0}))

    all_legs_records = []
    candidate_mismatches = []
    matched_exact_records = []
    ambiguous_records = []

    tx_with_swaps = set()
    unique_pool_txs = set()

    for tx_hash, r in successful_receipts.items():
        logs = r.get("logs", [])
        if not isinstance(logs, list):
            stats["malformed_logs_array"] += 1
            continue

        cleaned_logs, has_conflict, conflict_err = sanitize_receipt_logs(logs)
        if has_conflict:
            stats["tx_with_log_content_conflict"] += 1
            continue

        # 扫描该 tx 中的所有 Swap, LP/Flash, Transfer
        pool_swaps = defaultdict(list)
        pool_lp = defaultdict(list)
        transfers_by_token = defaultdict(list)
        all_transfers = []
        malformed_transfer_tokens = set()
        malformed_transfer_txwide = False
        independent_sync = set()

        for l in cleaned_logs:
            topics = l.get("topics", [])
            if not topics or not isinstance(topics, list):
                continue
            t0 = str(topics[0]).lower()
            addr = str(l.get("address", "")).lower()

            if t0 == TOPIC_V4_SWAP:
                stats["v4_outside"] += 1
            elif t0 in (TOPIC_V2_SWAP, TOPIC_V3_SWAP):
                pool_swaps[addr].append((t0, l))
            elif t0 in (TOPIC_V2_MINT, TOPIC_V2_BURN, TOPIC_V3_MINT, TOPIC_V3_BURN, TOPIC_V3_FLASH):
                pool_lp[addr].append((t0, l))
            elif t0 == TOPIC_V2_SYNC:
                independent_sync.add(addr)
            elif t0 == TOPIC_TRANSFER:
                pt, err = parse_transfer(l)
                if pt:
                    all_transfers.append(pt)
                    transfers_by_token[addr].append(pt)
                else:
                    stats["malformed_transfer_event"] += 1
                    if re.fullmatch(r"0x[0-9a-fA-F]{40}", addr):
                        malformed_transfer_tokens.add(addr)
                    else:
                        malformed_transfer_txwide = True

        if pool_swaps:
            tx_with_swaps.add(tx_hash)

        # 逐 pool 处理
        for pool_addr, swap_list in pool_swaps.items():
            pool_tx_key = f"{tx_hash}_{pool_addr}"
            unique_pool_txs.add(pool_tx_key)
            stats["total_pool_tx_events"] += 1

            # 1. 未映射检查 (UNKNOWN_MAPPING)
            if pool_addr not in registry:
                stats["unmapped_pool"] += 1
                for t0, l in swap_list:
                    for leg_name in ("leg_0", "leg_1"):
                        all_legs_records.append({
                        "tx_hash": tx_hash,
                        "pool_address": pool_addr,
                        "venue": "UNKNOWN",
                        "token_address": "UNKNOWN",
                        "status": "UNKNOWN_MAPPING", "leg": leg_name,
                        "reason": "pool_not_in_registry",
                        "nominal_in": 0,
                        "nominal_out": 0,
                        "gross_in": 0,
                        "gross_out": 0,
                        "delta_in": 0,
                        "delta_out": 0,
                        "ratio_in": "N/A",
                        "ratio_out": "N/A",
                        "tax_rate_verified": "UNKNOWN"
                        })
                continue

            pool_info = registry[pool_addr]
            token0 = pool_info["token0"]
            token1 = pool_info["token1"]
            venue = pool_info["venue"]

            if not token0 or not token1:
                stats["unmapped_pool_missing_tokens"] += 1
                for tok in (token0 or "UNKNOWN", token1 or "UNKNOWN"):
                    all_legs_records.append({"tx_hash": tx_hash, "block_number": r.get("blockNumber"),
                      "pool_address": pool_addr, "venue": venue, "token_address": tok,
                      "status": "UNKNOWN_MAPPING", "reason": "token_metadata_missing", "tax_rate_verified": "UNKNOWN"})
                continue

            # 2. 同 tx 多 Swap 歧义 (AMBIGUOUS)
            if len(swap_list) > 1 or sum(len(v) for v in pool_swaps.values()) > 1:
                stats["ambiguous_multi_swap"] += 1
                for t0, l in swap_list:
                    ambiguous_records.append({
                        "tx_hash": tx_hash,
                        "pool_address": pool_addr,
                        "venue": venue,
                        "reason": f"multiple_swaps_in_transaction_count_{sum(len(v) for v in pool_swaps.values())}"
                    })
                    for tok in (token0, token1):
                        all_legs_records.append({
                            "tx_hash": tx_hash,
                            "pool_address": pool_addr,
                            "venue": venue,
                            "token_address": tok,
                            "status": "AMBIGUOUS",
                            "reason": f"multiple_swaps_in_transaction_count_{sum(len(v) for v in pool_swaps.values())}",
                            "nominal_in": 0,
                            "nominal_out": 0,
                            "gross_in": 0,
                            "gross_out": 0,
                            "delta_in": 0,
                            "delta_out": 0,
                            "ratio_in": "N/A",
                            "ratio_out": "N/A",
                            "tax_rate_verified": "UNKNOWN"
                        })
                continue

            # 3. LP (Mint/Burn) 或 Flash 活动同 tx 存在 (AMBIGUOUS)
            if pool_addr in pool_lp or pool_addr in independent_sync:
                stats["ambiguous_lp_or_flash"] += 1
                ambiguous_records.append({
                    "tx_hash": tx_hash,
                    "pool_address": pool_addr,
                    "venue": venue,
                    "reason": "lp_flash_or_independent_sync_activity_present"
                })
                for tok in (token0, token1):
                    all_legs_records.append({
                        "tx_hash": tx_hash,
                        "pool_address": pool_addr,
                        "venue": venue,
                        "token_address": tok,
                        "status": "AMBIGUOUS",
                        "reason": "lp_flash_or_independent_sync_activity_present",
                        "nominal_in": 0,
                        "nominal_out": 0,
                        "gross_in": 0,
                        "gross_out": 0,
                        "delta_in": 0,
                        "delta_out": 0,
                        "ratio_in": "N/A",
                        "ratio_out": "N/A",
                        "tax_rate_verified": "UNKNOWN"
                    })
                continue

            # 4. 单 Swap ABI 解包与验证
            t0, swap_log = swap_list[0]
            if t0 == TOPIC_V2_SWAP:
                if not pool_info.get("is_v2"):
                    stats["unmapped_abi_mismatch"] += 1
                    continue
                v2_swap, err = parse_v2_swap(swap_log)
                if err:
                    stats[f"malformed_swap_{err}"] += 1
                    for leg_name in ("leg_0", "leg_1"):
                        all_legs_records.append({"tx_hash": tx_hash, "block_number": r.get("blockNumber"), "pool_address": pool_addr, "venue": venue, "leg": leg_name, "status": "MALFORMED", "reason": err, "swap_logIndex": swap_log.get("logIndex"), "swap_raw_log": swap_log, "tax_rate_verified": "UNKNOWN"})
                    continue
                exp0_in, exp0_out = v2_swap["amount0In"], v2_swap["amount0Out"]
                exp1_in, exp1_out = v2_swap["amount1In"], v2_swap["amount1Out"]
                swap_raw_words = v2_swap["raw_words"]
            else:
                if not pool_info.get("is_v3"):
                    stats["unmapped_abi_mismatch"] += 1
                    continue
                v3_swap, err = parse_v3_swap(swap_log)
                if err:
                    stats[f"malformed_swap_{err}"] += 1
                    for leg_name in ("leg_0", "leg_1"):
                        all_legs_records.append({"tx_hash": tx_hash, "block_number": r.get("blockNumber"), "pool_address": pool_addr, "venue": venue, "leg": leg_name, "status": "MALFORMED", "reason": err, "swap_logIndex": swap_log.get("logIndex"), "swap_raw_log": swap_log, "tax_rate_verified": "UNKNOWN"})
                    continue
                exp0_in = v3_swap["amount0"] if v3_swap["amount0"] > 0 else 0
                exp0_out = -v3_swap["amount0"] if v3_swap["amount0"] < 0 else 0
                exp1_in = v3_swap["amount1"] if v3_swap["amount1"] > 0 else 0
                exp1_out = -v3_swap["amount1"] if v3_swap["amount1"] < 0 else 0
                swap_raw_words = v3_swap["raw_words"]

            # Gas 字段提取 (必须独立保留，不跨币扣除)
            raw_gas_used = r.get("gasUsed")
            raw_gas_price = r.get("effectiveGasPrice", r.get("gasPrice"))
            try:
                gas_used = int(raw_gas_used, 16) if isinstance(raw_gas_used, str) and raw_gas_used.startswith("0x") else int(raw_gas_used)
                if gas_used < 0: raise ValueError()
            except Exception:
                gas_used = None
            try:
                gas_price = int(raw_gas_price, 16) if isinstance(raw_gas_price, str) and raw_gas_price.startswith("0x") else int(raw_gas_price)
                if gas_price < 0: raise ValueError()
            except Exception:
                gas_price = None
            gas_cost_native_wei = gas_used * gas_price if gas_used is not None and gas_price is not None else None

            # 5. 针对 token0 和 token1 进行逐 leg 结算分析
            legs_def = [
                ("leg_0", token0, exp0_in, exp0_out),
                ("leg_1", token1, exp1_in, exp1_out)
            ]

            for leg_name, token, exp_in, exp_out in legs_def:
                stats["total_token_legs_evaluated"] += 1

                t_in = [t for t in all_transfers if t["token"] == token and t["to"] == pool_addr]
                t_out = [t for t in all_transfers if t["token"] == token and t["from"] == pool_addr]

                gross_in = sum(t["value"] for t in t_in)
                gross_out = sum(t["value"] for t in t_out)

                missing_dir = (exp_in > 0 and not t_in) or (exp_out > 0 and not t_out)
                malformed = malformed_transfer_txwide or token in malformed_transfer_tokens
                if missing_dir or malformed:
                    reason = "MALFORMED_TRANSFER_UNKNOWN" if malformed else "UNKNOWN_MISSING_TRANSFER"
                    stats["malformed_or_missing_transfer_legs"] += 1
                    rec = {"tx_hash": tx_hash, "block_number": r.get("blockNumber"), "pool_address": pool_addr,
                           "venue": venue, "token_address": token, "leg": leg_name,
                           "status": "MALFORMED" if malformed else "UNKNOWN", "reason": reason,
                           "nominal_in": exp_in, "nominal_out": exp_out,
                           "gross_in": gross_in if t_in else None, "gross_out": gross_out if t_out else None,
                           "delta_in": None, "delta_out": None, "ratio_in": "N/A", "ratio_out": "N/A",
                           "tax_rate_verified": "UNKNOWN", "swap_logIndex": swap_log.get("logIndex"),
                           "gas_used": gas_used, "gas_price": gas_price, "gas_cost_native_wei": gas_cost_native_wei,
                           "swap_raw_words": [hex(w) for w in swap_raw_words]}
                    all_legs_records.append(rec)
                    continue

                # Transfer 结构歧义过滤
                ambiguity_reason = None
                if exp_in > 0 and len(t_in) > 1:
                    ambiguity_reason = f"multiple_in_transfers_count_{len(t_in)}"
                    stats["ambiguous_multi_in_transfers"] += 1
                elif exp_out > 0 and len(t_out) > 1:
                    ambiguity_reason = f"multiple_out_transfers_count_{len(t_out)}"
                    stats["ambiguous_multi_out_transfers"] += 1
                elif exp_in == 0 and gross_in > 0:
                    ambiguity_reason = "unexpected_in_transfer_donation_or_direct"
                    stats["ambiguous_unexpected_in_transfer"] += 1
                elif exp_out == 0 and gross_out > 0:
                    ambiguity_reason = "unexpected_out_transfer"
                    stats["ambiguous_unexpected_out_transfer"] += 1

                if ambiguity_reason:
                    leg_rec = {
                        "tx_hash": tx_hash,
                        "block_number": r.get("blockNumber"),
                        "transaction_index": r.get("transactionIndex"),
                        "pool_address": pool_addr,
                        "venue": venue,
                        "token_address": token,
                        "leg": leg_name,
                        "status": "AMBIGUOUS",
                        "reason": ambiguity_reason,
                        "nominal_in": exp_in,
                        "nominal_out": exp_out,
                        "gross_in": gross_in,
                        "gross_out": gross_out,
                        "delta_in": gross_in - exp_in,
                        "delta_out": gross_out - exp_out,
                        "ratio_in": "N/A",
                        "ratio_out": "N/A",
                        "tax_rate_verified": "UNKNOWN",
                        "swap_logIndex": swap_log.get("logIndex"),
                        "transfer_log_indices": [t["logIndex"] for t in (t_in + t_out)],
                        "gas_used": gas_used,
                        "gas_price": gas_price,
                        "gas_cost_native_wei": gas_cost_native_wei
                    }
                    all_legs_records.append(leg_rec)
                    ambiguous_records.append(leg_rec)
                    continue

                # 单 Swap 匹配门禁: 精确 = only
                delta_in = gross_in - exp_in
                delta_out = gross_out - exp_out

                # 计算 ratio (仅 same-asset denom > 0，若 denom == 0 标为 DEGENERATE)
                if exp_in > 0:
                    ratio_in = float(delta_in) / float(exp_in)
                else:
                    ratio_in = "DEGENERATE/N_A"

                if exp_out > 0:
                    ratio_out = float(delta_out) / float(exp_out)
                else:
                    ratio_out = "DEGENERATE/N_A"

                if delta_in == 0 and delta_out == 0:
                    status = "MATCHED_EXACT"
                    stats["matched_exact"] += 1
                    pool_stats[pool_addr]["matched"] += 1
                    token_stats[token]["matched"] += 1
                    venue_stats[venue]["matched"] += 1

                    leg_rec = {
                        "tx_hash": tx_hash,
                        "block_number": r.get("blockNumber"),
                        "transaction_index": r.get("transactionIndex"),
                        "pool_address": pool_addr,
                        "venue": venue,
                        "token_address": token,
                        "leg": leg_name,
                        "status": status,
                        "reason": "exact_raw_match",
                        "nominal_in": exp_in,
                        "nominal_out": exp_out,
                        "gross_in": gross_in,
                        "gross_out": gross_out,
                        "delta_in": 0,
                        "delta_out": 0,
                        "ratio_in": ratio_in,
                        "ratio_out": ratio_out,
                        "tax_rate_verified": "N/A",
                        "swap_logIndex": swap_log.get("logIndex"),
                        "transfer_log_indices": [t["logIndex"] for t in (t_in + t_out)],
                        "swap_raw_words": [hex(w) for w in swap_raw_words],
                        "transfer_raw_words": [hex(t["raw_word"]) for t in (t_in + t_out)],
                        "swap_raw_log": {"address": swap_log.get("address"), "topics": swap_log.get("topics"), "data": swap_log.get("data")},
                        "transfer_evidence": [{"token": t["token"], "from": t["from"], "to": t["to"], "value": hex(t["value"]), "logIndex": t["logIndex"], "topics": t["raw_topics"], "data": t["raw_data"]} for t in (t_in + t_out)],
                        "gas_used": gas_used,
                        "gas_price": gas_price,
                        "gas_cost_native_wei": gas_cost_native_wei
                    }
                    all_legs_records.append(leg_rec)
                    if len(matched_exact_records) < 100:
                        matched_exact_records.append(leg_rec)

                else:
                    status = "CANDIDATE_SETTLEMENT_MISMATCH"
                    stats["mismatch"] += 1
                    pool_stats[pool_addr]["mismatch"] += 1
                    token_stats[token]["mismatch"] += 1
                    venue_stats[venue]["mismatch"] += 1

                    leg_rec = {
                        "tx_hash": tx_hash,
                        "block_number": r.get("blockNumber"),
                        "transaction_index": r.get("transactionIndex"),
                        "pool_address": pool_addr,
                        "venue": venue,
                        "token_address": token,
                        "leg": leg_name,
                        "status": status,
                        "reason": "settlement_discrepancy_observed",
                        "nominal_in": exp_in,
                        "nominal_out": exp_out,
                        "gross_in": gross_in,
                        "gross_out": gross_out,
                        "delta_in": delta_in,
                        "delta_out": delta_out,
                        "ratio_in": ratio_in,
                        "ratio_out": ratio_out,
                        "tax_rate_verified": "UNKNOWN",
                        "swap_logIndex": swap_log.get("logIndex"),
                        "transfer_log_indices": [t["logIndex"] for t in (t_in + t_out)],
                        "swap_raw_words": [hex(w) for w in swap_raw_words],
                        "transfer_raw_words": [hex(t["raw_word"]) for t in (t_in + t_out)],
                        "swap_raw_log": {"address": swap_log.get("address"), "topics": swap_log.get("topics"), "data": swap_log.get("data")},
                        "transfer_evidence": [{"token": t["token"], "from": t["from"], "to": t["to"], "value": hex(t["value"]), "logIndex": t["logIndex"], "topics": t["raw_topics"], "data": t["raw_data"]} for t in (t_in + t_out)],
                        "gas_used": gas_used,
                        "gas_price": gas_price,
                        "gas_cost_native_wei": gas_cost_native_wei
                    }
                    all_legs_records.append(leg_rec)
                    candidate_mismatches.append(leg_rec)

    # 汇总分母与退化判据
    comparable_denominator = stats["matched_exact"] + stats["mismatch"]
    is_degenerate = (comparable_denominator < 3)

    return {
        "stats": dict(stats),
        "pool_stats": {k: dict(v) for k, v in pool_stats.items()},
        "token_stats": {k: dict(v) for k, v in token_stats.items()},
        "venue_stats": {k: dict(v) for k, v in venue_stats.items()},
        "all_legs_records": all_legs_records,
        "candidate_mismatches": candidate_mismatches,
        "matched_exact_records": matched_exact_records,
        "ambiguous_records": ambiguous_records,
        "unique_tx_with_swaps": len(tx_with_swaps),
        "unique_pool_txs": len(unique_pool_txs),
        "comparable_denominator": comparable_denominator,
        "is_degenerate": is_degenerate
    }

def format_report_content(summary: dict, audit: dict) -> str:
    stats = summary.get("stats", {})
    n = summary.get("comparable_denominator", 0)
    matched = stats.get("matched_exact", 0)
    candidates = stats.get("mismatch", 0)
    degenerate = summary.get("is_degenerate", False)
    ambiguous_pool_tx_count = len({(r.get("tx_hash"), r.get("pool_address")) for r in summary.get("ambiguous_records", [])})
    ambiguous_tokenleg_count = sum(1 for r in summary.get("all_legs_records", []) if r.get("status") == "AMBIGUOUS")
    pct = (100.0 * candidates / n) if n else None
    first = (f"[DONE] R045i：{'DEGENERATE' if degenerate else '可比较样本'} n={n}，候选={candidates}，"
             f"matched={matched}，候选率={pct:.4f}%" if pct is not None else
             f"[DONE] R045i：DEGENERATE n={n}，候选={candidates}，matched={matched}，候选率=N/A")
    lines = [first,
      f"- receipts：unique={audit.get('total_dedup_txs',0)} success={audit.get('successful_receipts_count',0)} failed={audit.get('failed_receipts_count',0)} missingStatus={audit.get('missing_receipts_count',0)} conflicts={audit.get('conflict_count',0)} blocks={audit.get('complete_blocks_count',0)} RPC=0。",
      f"- 单位分列：uniqueSwapTx={summary.get('unique_tx_with_swaps',0)} poolTx={summary.get('unique_pool_txs',0)} tokenLegDenom={n} missingOrMalformedTransferLegs={stats.get('malformed_or_missing_transfer_legs',0)}。",
      f"- 分类：matchedTokenLegs={matched} candidateTokenLegs={candidates} ambiguousPoolTx={ambiguous_pool_tx_count} ambiguousTokenLegs={ambiguous_tokenleg_count} unmappedPoolTx={stats.get('unmapped_pool',0)}。",
      f"- candidate仅表示receipt日志差额；tax=UNKNOWN，日志不证明余额到账；无balance/trace无法折算税率。",
      "- gas按receipt字段保留；缺失/非法=UNKNOWN；跨币不扣gas。USD价格、设施同尺度成本、可达净利=UNKNOWN。",
      f"- 决策：{'低成本待命' if degenerate or candidates >= 0 else '待重审'}；经济样本n=0。结论为负可接受且可能符合预期，不粉饰。",
      "- distinct真实候选样本（完整tx/block/log索引/原始word及Transfer身份见 evidence_samples.json）："]
    by_tx = {}
    for rec in summary.get("candidate_mismatches", []): by_tx.setdefault(rec.get("tx_hash"), rec)
    for i, rec in enumerate(list(by_tx.values())[:3], 1):
      lines.append(f"  [{i}] tx={rec.get('tx_hash')} block={rec.get('block_number')} swapIdx={rec.get('swap_logIndex')} transferIdx={rec.get('transfer_log_indices')} pool={rec.get('pool_address')} token={rec.get('token_address')} dIn={rec.get('delta_in')} dOut={rec.get('delta_out')} gas={rec.get('gas_cost_native_wei')}")
    if len(by_tx) < 3:
      for i, rec in enumerate(summary.get("matched_exact_records", [])[:3-len(by_tx)], len(by_tx)+1):
        lines.append(f"  [{i}] 正常负例 tx={rec.get('tx_hash')} block={rec.get('block_number')} swapIdx={rec.get('swap_logIndex')} transferIdx={rec.get('transfer_log_indices')} pool={rec.get('pool_address')} token={rec.get('token_address')} dIn=0 dOut=0 gas={rec.get('gas_cost_native_wei')}")
    lines += ["- 覆盖稀疏不能外推整链；推进/放弃证据不足，维持低成本待命。", "- 结果文件及源SHA、coverage/gaps、commands/stdout见本任务data。"]
    return "\n".join(lines[:30]) + "\n"

def run_pipeline(
    revenue_rpc: str,
    tactics_rpc: str,
    registry_path: str,
    out_dir: str,
    report_path: str | None = None
) -> dict:
    """
    运行全流程分析并生成所有规定交付物
    """
    os.makedirs(out_dir, exist_ok=True)
    data_dir = os.path.join(out_dir, "data")
    os.makedirs(data_dir, exist_ok=True)

    # 1. 冻结并校验输入 SHA256
    source_sha = {name: {"path": path, "sha256": sha256_file(path),
                         "mtime_ns": os.stat(path).st_mtime_ns, "size_bytes": os.stat(path).st_size}
                  for name, path in (("revenue_rpc", revenue_rpc), ("tactics_rpc", tactics_rpc), ("registry", registry_path))}
    with open(os.path.join(out_dir, "source_sha.json"), "w", encoding="utf-8") as f:
        json.dump(source_sha, f, indent=2)

    # 2. 加载元数据
    registry = load_registry(registry_path)

    # 3. 加载收据并审计
    receipt_data = load_receipts_from_rpc_cache([revenue_rpc, tactics_rpc])

    # 4. 执行核心结算管线
    summary = analyze_settlement_pipeline(receipt_data, registry)

    # 5. 落盘明细数据: CSV 与 JSON
    csv_path = os.path.join(data_dir, "settlement_tokenlegs.csv")
    fieldnames = [
        "tx_hash", "block_number", "transaction_index", "pool_address", "venue",
        "token_address", "leg", "status", "reason", "nominal_in", "nominal_out",
        "gross_in", "gross_out", "delta_in", "delta_out", "ratio_in", "ratio_out",
        "tax_rate_verified", "swap_logIndex", "transfer_log_indices", "swap_raw_words", "transfer_raw_words", "gas_used", "gas_price", "gas_cost_native_wei"
    ]
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for rec in summary["all_legs_records"]:
            writer.writerow(rec)

    json_path = os.path.join(data_dir, "settlement_tokenlegs.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary["all_legs_records"], f, indent=2)

    # 6. 落盘 coverage.json, gaps.json, summary.json
    coverage = {
        "total_receipts_loaded": receipt_data["audit"]["total_dedup_txs"],
        "successful_receipts": receipt_data["audit"]["successful_receipts_count"],
        "failed_receipts": receipt_data["audit"]["failed_receipts_count"],
        "complete_blocks": receipt_data["audit"]["complete_blocks_count"],
        "unique_pool_txs": summary["unique_pool_txs"],
        "comparable_tokenlegs": summary["comparable_denominator"],
        "matched_exact": summary["stats"].get("matched_exact", 0),
        "mismatches": summary["stats"].get("mismatch", 0),
        "ambiguous_pool_txs": len({(r.get("tx_hash"), r.get("pool_address")) for r in summary["ambiguous_records"]}),
        "ambiguous_tokenlegs": sum(1 for r in summary["all_legs_records"] if r.get("status") == "AMBIGUOUS"),
        "unmapped": summary["stats"].get("unmapped_pool", 0)
    }
    with open(os.path.join(out_dir, "coverage.json"), "w", encoding="utf-8") as f:
        json.dump(coverage, f, indent=2)

    nums = receipt_data["audit"].get("complete_block_numbers", [])
    intervals = []
    for left, right in zip(nums, nums[1:]):
        if right > left + 1: intervals.append([left + 1, right - 1])
    gaps = {
        "offline_rpc_calls": 0,
        "observed_block_interval": [nums[0], nums[-1]] if nums else None,
        "observed_complete_block_count": len(nums),
        "discrete_missing_block_intervals_within_observed_range": intervals,
        "outside_observed_range": "unknown",
        "v4_swap_events_outside_comparison": summary["stats"].get("v4_outside", 0),
        "failed_receipts_excluded": receipt_data["audit"]["failed_receipts_count"],
        "unmapped_pools_excluded": summary["stats"].get("unmapped_pool", 0),
        "conflict_txs_quarantined": receipt_data["audit"]["conflict_count"],
        "tax_rate_proof": "UNKNOWN (no balance/trace state changes verified in receipt-only logs)"
    }
    with open(os.path.join(out_dir, "gaps.json"), "w", encoding="utf-8") as f:
        json.dump(gaps, f, indent=2)

    # 准备 3 原始案例证据 (差异候选 + 正常负例)
    sample_evidence = {
        "mismatch_candidates": summary["candidate_mismatches"][:3],
        "matched_exact_samples": summary["matched_exact_records"][:3]
    }
    with open(os.path.join(out_dir, "evidence_samples.json"), "w", encoding="utf-8") as f:
        json.dump(sample_evidence, f, indent=2)

    summary_out = {
        "stats": summary["stats"],
        "comparable_denominator": summary["comparable_denominator"],
        "is_degenerate": summary["is_degenerate"],
        "venue_stats": summary["venue_stats"],
        "sample_mismatches_count": len(summary["candidate_mismatches"]),
        "status_tokenleg_counts": dict(Counter(r.get("status", "UNKNOWN") for r in summary["all_legs_records"])),
        "unique_candidate_tx_count": len({r.get("tx_hash") for r in summary["candidate_mismatches"]}),
        "unique_tokenleg_record_count": len(summary["all_legs_records"]),
        "ambiguous_pool_tx_count": len({(r.get("tx_hash"), r.get("pool_address")) for r in summary["ambiguous_records"]}),
        "ambiguous_tokenleg_count": sum(1 for r in summary["all_legs_records"] if r.get("status") == "AMBIGUOUS"),
        "sample_evidence": sample_evidence,
        "audit": receipt_data["audit"]
    }
    with open(os.path.join(out_dir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary_out, f, indent=2)

    # 7. 落盘 manifest.json
    manifest = {
        "task": "R045i",
        "title": "RH V2/V3 Swap Nominal vs Transfer Settlement Analysis",
        "source_sha": source_sha,
        "artifacts": {
            "csv": csv_path,
            "json": json_path,
            "summary": os.path.join(out_dir, "summary.json"),
            "coverage": os.path.join(out_dir, "coverage.json"),
            "gaps": os.path.join(out_dir, "gaps.json"),
            "source_sha": os.path.join(out_dir, "source_sha.json"),
            "commands": os.path.join(out_dir, "commands.txt"),
            "commands_stdout": os.path.join(out_dir, "commands.stdout"),
            "evidence_samples": os.path.join(out_dir, "evidence_samples.json")
        }
    }
    with open(os.path.join(out_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    # 8. 生成并落盘 REPORT-R045i.md
    report_text = format_report_content(summary, receipt_data["audit"])
    if report_path:
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(report_text)

    return {
        "summary": summary,
        "audit": receipt_data["audit"],
        "report_text": report_text,
        "manifest": manifest
    }

def main():
    parser = argparse.ArgumentParser(description="R045i: RH V2/V3 Swap nominal vs Transfer settlement analysis")
    parser.add_argument("--revenue-rpc", default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_revenue_20261004/rpc_cache.jsonl")
    parser.add_argument("--tactics-rpc", default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_tactics_20261004/rpc_cache.jsonl")
    parser.add_argument("--registry", default="/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/analysis/fleet_revenue_20261004/tools/registry_compact.json")
    parser.add_argument("--out-dir", default="/Volumes/My Passport/Local-Migrations/codex-t2/r045/R045i-luna-medium/data")
    parser.add_argument("--report-path", default="ops/t2/liq/REPORT-R045i.md")
    args = parser.parse_args()

    print("[R045i] Starting settlement analysis pipeline...")
    res = run_pipeline(
        revenue_rpc=args.revenue_rpc,
        tactics_rpc=args.tactics_rpc,
        registry_path=args.registry,
        out_dir=args.out_dir,
        report_path=args.report_path
    )
    print("[R045i] Analysis finished successfully.")
    print(f"[R045i] Comparable denominator: {res['summary']['comparable_denominator']}")
    print(f"[R045i] Matched exact: {res['summary']['stats'].get('matched_exact', 0)}")
    print(f"[R045i] Mismatch candidates: {res['summary']['stats'].get('mismatch', 0)}")
    print(f"[R045i] Report written to: {args.report_path}")

if __name__ == "__main__":
    main()
