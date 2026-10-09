#!/usr/bin/env python3
"""
测试 T-007 采集适配器 (Collector Adapter)。
覆盖：
1. 提取 root gasUsed（拒绝与 calls cumulative 子调用累加混淆）；
2. 负 gas / 非法 gas 拒绝；
3. 反事实模拟绝不命名为 receiptgas / receipt_gas；
4. 缺 gasPrice / baseFee 时保持 None/UNKNOWN，禁止使用 9.3e-7 ETH 常数；
5. Actual vs Synthetic 分表隔离；
6. 18600 研究端口白名单要求。
"""

from __future__ import annotations

import sys
from pathlib import Path
import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from tools.chain_census.t007_netmetrics_collector_adapter import (
    PORT_18600_REQUIRED_METHODS,
    adapt_fillsim_trace,
    extract_fee_context,
    extract_trace_root_gas,
    parse_non_negative_int,
)


def test_root_gas_vs_cumulative_no_confusion():
    """测试根调用 gasUsed 提取，确保不与嵌套调用的子 gasUsed 累加混淆。"""
    trace_with_nested = {
        "type": "CALL",
        "from": "0xowner",
        "to": "0xexecutor",
        "gas": "0x100000",
        "gasUsed": "0x25000",  # 151552 root gas
        "calls": [
            {
                "type": "DELEGATECALL",
                "gasUsed": "0x10000",  # 子调用 65536
                "calls": [
                    {"type": "STATICCALL", "gasUsed": "0x5000"}  # 孙调用 20480
                ],
            },
            {
                "type": "CALL",
                "gasUsed": "0x8000",  # 另一个子调用 32768
            },
        ],
    }

    root_gas = extract_trace_root_gas(trace_with_nested)
    assert root_gas == 151552
    # 验证绝不是累加值 (151552 + 65536 + 20480 + 32768 = 270336)
    assert root_gas != 270336


def test_negative_and_invalid_gas_rejected():
    """测试负数 gas 或非法格式，必须返回 None。"""
    assert extract_trace_root_gas({"gasUsed": -500}) is None
    assert extract_trace_root_gas({"gasUsed": "-0x100"}) is None
    assert extract_trace_root_gas({"gasUsed": "invalid_hex"}) is None
    assert extract_trace_root_gas({"gasUsed": None}) is None
    assert extract_trace_root_gas("not_a_dict") is None


def test_no_receipt_gas_naming_and_actual_vs_synthetic():
    """验证适配结果中绝不出现 receipt_gas / receiptgas 命名，且分表标记清晰。"""
    rpc_resp = {
        "ok": True,
        "result": {
            "gasUsed": "0x12000",
            "calls": [],
            "logs": [],
        },
    }

    # Actual 分表
    actual_rec = adapt_fillsim_trace(
        trace_rpc_response=rpc_resp,
        executor_address="0x742a5a4734c8fd002c7d0a4a6c868873cb34718d",
        is_synthetic=False,
    )
    assert actual_rec["table_partition"] == "actual_recorded"
    assert actual_rec["is_synthetic"] is False
    assert "receipt_gas" not in actual_rec
    assert "receiptgas" not in actual_rec
    assert actual_rec["trace_root_gas_used"] == 73728

    # Synthetic 分表
    synth_rec = adapt_fillsim_trace(
        trace_rpc_response=rpc_resp,
        executor_address="0x742a5a4734c8fd002c7d0a4a6c868873cb34718d",
        is_synthetic=True,
    )
    assert synth_rec["table_partition"] == "synthetic"
    assert synth_rec["is_synthetic"] is True
    assert "receipt_gas" not in synth_rec


def test_missing_fee_context_no_constant_estimation():
    """测试费用上下文缺失时，严格返回 None/UNKNOWN，禁止写死 9.3e-7 ETH。"""
    fee_empty = extract_fee_context(candidate_row=None, block_header=None)
    assert fee_empty["effective_gas_price"] is None
    assert fee_empty["base_fee_per_gas"] is None
    assert fee_empty["fee_source"] == "UNKNOWN"
    assert fee_empty["has_exact_gas_price"] is False

    # 仅有 candidate max_fee，无 block base_fee
    cand_row = {"max_fee_per_gas": "0x3b9aca00"}  # 1 Gwei
    fee_cand = extract_fee_context(candidate_row=cand_row, block_header=None)
    assert fee_cand["effective_gas_price"] == 1000000000
    assert fee_cand["fee_source"] == "max_fee_upper_bound"
    assert fee_cand["has_exact_gas_price"] is False

    # 完整 block base_fee + candidate max_priority_fee
    block_hdr = {"baseFeePerGas": "0x1dcd6500"}  # 0.5 Gwei
    cand_full = {"max_fee_per_gas": "0x3b9aca00", "max_priority_fee_per_gas": "0x5f5e100"}  # 0.1 Gwei
    fee_full = extract_fee_context(candidate_row=cand_full, block_header=block_hdr)
    assert fee_full["effective_gas_price"] == 500000000 + 100000000
    assert fee_full["has_exact_gas_price"] is True


def test_port_18600_allowlist_spec():
    """验证 18600 研究端口白名单规范。"""
    assert "debug_traceCall" in PORT_18600_REQUIRED_METHODS
    assert "eth_call" in PORT_18600_REQUIRED_METHODS
