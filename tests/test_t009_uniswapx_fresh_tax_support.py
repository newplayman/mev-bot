#!/usr/bin/env python3
"""
tests/test_t009_uniswapx_fresh_tax_support.py

T009 UniswapX 代币税与转账充要边界审计单元与回归测试套件
"""

import copy
import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest

from tools.chain_census.t009_uniswapx_fresh_tax_support import (
    DEFAULT_SOURCES,
    NATIVE_ADDRESS,
    SAMPLE_SIZE_THRESHOLD,
    analyze_contract_sources,
    evaluate_order,
    lookup_token_in_tax_cache,
    run_census_evaluation,
    write_artifacts,
)


@pytest.fixture
def sample_now():
    return datetime(2026, 10, 8, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture
def synthetic_tax_cache(sample_now):
    token = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    pool_recipient = "0xf2a0be59ab76b96f957bd5e5b967f2b75e8db269"
    key = f"{token}|V3_POOL|{pool_recipient}"
    return {
        "schema_version": "ats-tax-probe-cache/1.0",
        "slots": {
            token: {
                "slot": 0,
                "layout": "0xb6f5bff19c253bf1160401dab5f36b63f50f44927b40e3bbfb5dd989f9792b01",
                "probed_at_utc": sample_now.isoformat(),
            }
        },
        "tax_results": {
            key: {
                "deficit_bps": 0.0,
                "sent": 1000000000000000000,
                "received": 1000000000000000000,
                "rule_version": 1,
                "status": "OK",
                "probed_at_utc": sample_now.isoformat(),
            }
        },
    }


@pytest.fixture
def base_order_1():
    return {
        "order_hash": "0xae6a09232ea97ae9782ffeb7927b9453c4a71e7c49d3967be8278b666b2d3910",
        "head_number": 83299775,
        "head_hash": "0x1663f17b6061852b5d21adba84c6e0b2e2bbb8ee947890869bcf95c0aefbd6e8",
        "input": {
            "token": "0x5fc5360d0400a0fd4f2af552add042d716f1d168",
            "amount": "3930330475",
        },
        "outputs": [
            {
                "token": "0x45242320dbb855eea8fd36804c6487e10e97fcf9",
                "amount": "782292361378071747674661",
                "recipient": "0x55e1d60c15174e9e06d7e125169933feace1de46",
            }
        ],
    }


@pytest.fixture
def base_order_2():
    return {
        "order_hash": "0x1810589feea917f07c45c057890937175300a4952fdeec5b46a9b3edfbbab006",
        "head_number": 83299897,
        "head_hash": "0xb4134c48a78abed3b0fa57cec73da60e85203a9f8c6a9b3138f4acc1ae111d86",
        "input": {
            "token": "0x56910d4409f3a0c78c64dd8d0545ff0705389870",
            "amount": "376729490485842360445733",
        },
        "outputs": [
            {
                "token": "0x0000000000000000000000000000000000000000",
                "amount": "1839265167468428748",
                "recipient": "0xa69376f6cc35d911741f7e8c0659480a551cd1bc",
            }
        ],
    }


@pytest.fixture
def sample_fill_matches():
    return {
        "0xae6a09232ea97ae9782ffeb7927b9453c4a71e7c49d3967be8278b666b2d3910": {
            "transactionHash": "0xfc5345c1ff8e8bdfb06931be6868eb17245e0a82230ce43dd841f82c200ab1b3",
            "blockNumber": "0x4f70dc0",
            "topics": [
                "0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66",
                "0xae6a09232ea97ae9782ffeb7927b9453c4a71e7c49d3967be8278b666b2d3910",
                "0x000000000000000000000000e0763177d7e80e290fc4fea055fae11f5024f687",
                "0x00000000000000000000000055e1d60c15174e9e06d7e125169933feace1de46",
            ],
            "data": "0xaf72578c56d6a2b48ed6717ee3cca62bb45580540132c8e0d34fc1180df1d70e",
        },
        "0x1810589feea917f07c45c057890937175300a4952fdeec5b46a9b3edfbbab006": {
            "transactionHash": "0xe47b0ea23494c23f235d5681252c8d798d49e98d306cd9bb0bb1e6a7b148fb1e",
            "blockNumber": "0x4f70e3f",
            "topics": [
                "0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66",
                "0x1810589feea917f07c45c057890937175300a4952fdeec5b46a9b3edfbbab006",
                "0x000000000000000000000000e0763177d7e80e290fc4fea055fae11f5024f687",
                "0x000000000000000000000000a69376f6cc35d911741f7e8c0659480a551cd1bc",
            ],
            "data": "0x0468325ab5b7c2cd01abbe3bfa0672c4eff62e62d8bca262439a7536ef58b313",
        },
    }


# 1. 缺失缓存测试 (never missing default 0 tax)
def test_missing_cache():
    empty_cache = {"slots": {}, "tax_results": {}}
    res = lookup_token_in_tax_cache(empty_cache, "0x1111111111111111111111111111111111111111")
    assert res["tax_status"] == "UNKNOWN_NO_EXACT_MATCH"
    assert res["confidence"] == "UNKNOWN"
    assert res["exact_match_found"] is False
    assert "TOKEN_NOT_IN_TAX_RESULTS_CACHE" in res["mismatch_reasons"]


# 2. 过期缓存测试
def test_expired_cache(sample_now):
    token = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    recipient = "0xe0763177d7e80e290fc4fea055fae11f5024f687"
    key = f"{token}|FILLER|{recipient}"
    old_time = sample_now - timedelta(seconds=90000)  # 超出 86400s
    cache = {
        "slots": {},
        "tax_results": {
            key: {
                "deficit_bps": 0.0,
                "sent": 3930330475,
                "received": 3930330475,
                "rule_version": 1,
                "status": "OK",
                "probed_at_utc": old_time.isoformat(),
            }
        },
    }
    res = lookup_token_in_tax_cache(
        cache,
        token,
        target_recipient=recipient,
        target_amount=3930330475,
        now_utc=sample_now,
    )
    assert res["exact_match_found"] is False
    assert res["tax_status"] == "UNKNOWN_NO_EXACT_MATCH"
    assert any("CACHE_EXPIRED" in r for r in res["mismatch_reasons"])


# 3. 错误 Key / 规则版本不匹配
def test_wrong_key_and_rule_version(sample_now):
    token = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    recipient = "0xe0763177d7e80e290fc4fea055fae11f5024f687"
    key = f"{token}|FILLER|{recipient}"
    cache = {
        "slots": {},
        "tax_results": {
            key: {
                "deficit_bps": 0.0,
                "sent": 3930330475,
                "received": 3930330475,
                "rule_version": 2,  # 错误版本
                "status": "OK",
                "probed_at_utc": sample_now.isoformat(),
            }
        },
    }
    res = lookup_token_in_tax_cache(
        cache,
        token,
        target_recipient=recipient,
        target_amount=3930330475,
        now_utc=sample_now,
    )
    assert res["exact_match_found"] is False
    assert any("RULE_VERSION_MISMATCH" in r for r in res["mismatch_reasons"])


# 4. 显式 0 税与缺失 UNKNOWN 的严格区分
def test_zero_as_actual_different_from_missing(sample_now):
    token = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    recipient = "0xe0763177d7e80e290fc4fea055fae11f5024f687"
    key = f"{token}|FILLER|{recipient}"
    cache = {
        "slots": {},
        "tax_results": {
            key: {
                "deficit_bps": 0.0,
                "sent": 3930330475,
                "received": 3930330475,
                "rule_version": 1,
                "status": "OK",
                "probed_at_utc": sample_now.isoformat(),
            }
        },
    }
    res_hit = lookup_token_in_tax_cache(
        cache,
        token,
        target_recipient=recipient,
        target_amount=3930330475,
        now_utc=sample_now,
    )
    assert res_hit["exact_match_found"] is True
    assert res_hit["tax_status"] == "CERTIFIED_ZERO_TAX"
    assert res_hit["confidence"] == "HIGH_EXACT_MATCH"

    # 对比 missing:
    res_miss = lookup_token_in_tax_cache(
        cache,
        "0x9999999999999999999999999999999999999999",
        now_utc=sample_now,
    )
    assert res_miss["exact_match_found"] is False
    assert res_miss["tax_status"] == "UNKNOWN_NO_EXACT_MATCH"
    assert res_miss["tax_status"] != res_hit["tax_status"]


# 5. 方向与接收者不匹配 (池合约 vs 用户/填单人)
def test_direction_and_recipient_mismatch(synthetic_tax_cache, sample_now):
    token = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    # 尝试以实际填单人查找，但在缓存中仅有 V3_POOL
    filler = "0xe0763177d7e80e290fc4fea055fae11f5024f687"
    res = lookup_token_in_tax_cache(
        synthetic_tax_cache,
        token,
        target_recipient=filler,
        now_utc=sample_now,
    )
    assert res["exact_match_found"] is False
    assert res["tax_status"] == "UNKNOWN_NO_EXACT_MATCH"
    assert any("RECIPIENT_MISMATCH" in r for r in res["mismatch_reasons"])


# 6. 金额不匹配 (1e18 vs 订单实际金额)
def test_amount_mismatch(synthetic_tax_cache, sample_now):
    token = "0x5fc5360d0400a0fd4f2af552add042d716f1d168"
    pool_recipient = "0xf2a0be59ab76b96f957bd5e5b967f2b75e8db269"
    # 接收者匹配，但金额为 3930330475 (非 1e18)
    res = lookup_token_in_tax_cache(
        synthetic_tax_cache,
        token,
        target_recipient=pool_recipient,
        target_amount=3930330475,
        now_utc=sample_now,
    )
    assert res["exact_match_found"] is False
    assert any("AMOUNT_MISMATCH" in r for r in res["mismatch_reasons"])


# 7. 原始单位与精度未知性 (Raw Units and Decimals Unknown)
def test_raw_units_and_unknown_decimals(base_order_1, sample_fill_matches, synthetic_tax_cache):
    ev = evaluate_order(base_order_1, sample_fill_matches, synthetic_tax_cache)
    assert ev["input"]["decimals_status"] == "UNKNOWN_NO_ONCHAIN_GETTER"
    assert ev["output"]["decimals_status"] == "UNKNOWN_NO_ONCHAIN_GETTER"
    assert ev["input"]["raw_amount"] == 3930330475
    assert ev["output"]["raw_amount"] == 782292361378071747674661


# 8. 原生币与包装币不等价性 (Native != Wrapped aeWETH)
def test_native_wrapper_and_aeWETH(base_order_2, sample_fill_matches, synthetic_tax_cache):
    ev = evaluate_order(base_order_2, sample_fill_matches, synthetic_tax_cache)
    assert ev["output"]["token"] == NATIVE_ADDRESS
    assert ev["output"]["is_native"] is True
    assert ev["boundary_verdicts"]["native_equals_wrapped"] is False
    assert "CurrencyLibrary" in ev["boundary_verdicts"]["native_vs_wrapped_reason"]
    assert "aeWETH" in ev["boundary_verdicts"]["native_vs_wrapped_reason"]


# 9. 费用代币余额变化未检测 (Fee on Transfer BalanceDiff Unknown)
def test_fee_on_transfer_balance_diff_unknown(base_order_1, sample_fill_matches, synthetic_tax_cache):
    ev = evaluate_order(base_order_1, sample_fill_matches, synthetic_tax_cache)
    assert ev["boundary_verdicts"]["quoter_implies_tax_free"] is False
    assert "actualBalanceDiff" in ev["boundary_verdicts"]["quoter_tax_free_reason"]


# 10. 名义事件凭证 vs 存储/余额证明
def test_nominal_events_vs_storage_proof(base_order_1, sample_fill_matches, synthetic_tax_cache):
    ev = evaluate_order(base_order_1, sample_fill_matches, synthetic_tax_cache)
    assert ev["fill_receipt_evidence"]["has_fill_event"] is True
    assert ev["fill_receipt_evidence"]["event_label"] == "EVENT_LOG_NOMINAL"
    assert ev["fill_receipt_evidence"]["has_storage_balance_proof"] is False
    assert "storage slot balance diff" in ev["fill_receipt_evidence"]["proof_explanation"]


# 11. 不能从 Quote 结果推导 AMM 可用性或最终输出交付
def test_notax_cannot_infer_from_quote(base_order_1, sample_fill_matches, synthetic_tax_cache):
    ev = evaluate_order(base_order_1, sample_fill_matches, synthetic_tax_cache)
    assert ev["boundary_verdicts"]["quoter_implies_funds_usable_for_amm"] is False
    assert ev["boundary_verdicts"]["quoter_implies_final_output_delivery"] is False


# 12. 真实 2 样本退化判定与禁止每小时预期收益换算
def test_actual_2sample_degeneracy_and_no_hourly_inference(
    base_order_1, base_order_2, sample_fill_matches, synthetic_tax_cache, sample_now
):
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        qfile = tmp_path / "qfile.json"
        qfile.write_text(json.dumps({"rows": [base_order_1, base_order_2]}))
        fills = tmp_path / "fills.json"
        fills.write_text(json.dumps({
            "fills": [
                {
                    "topics": [
                        "0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66",
                        base_order_1["order_hash"],
                        "0x000000000000000000000000e0763177d7e80e290fc4fea055fae11f5024f687",
                        "0x00000000000000000000000055e1d60c15174e9e06d7e125169933feace1de46",
                    ],
                    "transactionHash": "0xfc5345c1ff8e8bdfb06931be6868eb17245e0a82230ce43dd841f82c200ab1b3",
                    "blockNumber": "0x4f70dc0",
                    "data": "0xaf72578c56d6a2b48ed6717ee3cca62bb45580540132c8e0d34fc1180df1d70e",
                },
                {
                    "topics": [
                        "0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66",
                        base_order_2["order_hash"],
                        "0x000000000000000000000000e0763177d7e80e290fc4fea055fae11f5024f687",
                        "0x000000000000000000000000a69376f6cc35d911741f7e8c0659480a551cd1bc",
                    ],
                    "transactionHash": "0xe47b0ea23494c23f235d5681252c8d798d49e98d306cd9bb0bb1e6a7b148fb1e",
                    "blockNumber": "0x4f70e3f",
                    "data": "0x0468325ab5b7c2cd01abbe3bfa0672c4eff62e62d8bca262439a7536ef58b313",
                },
            ]
        }))
        tax_path = tmp_path / "tax.json"
        tax_path.write_text(json.dumps(synthetic_tax_cache))

        res = run_census_evaluation(
            qfile_path=qfile,
            fill_matches_path=fills,
            tax_cache_path=tax_path,
            now_utc=sample_now,
        )

        stats = res["stats"]
        assert stats["total_orders_evaluated"] == 2
        assert stats["is_sample_size_degenerate"] is True
        assert stats["delta_to_sample_threshold"] == -3
        assert stats["degenerate_reason"] == "SAMPLE_SIZE_BELOW_5"
        assert res["economic_verdict"]["hourly_revenue_status"] == "REFUSED_NO_TIMING_BOUNDS"
        assert res["economic_verdict"]["ev_per_hour"] == "DEGENERATE"
        assert "无法折算" in res["economic_verdict"]["explanation"]


# 13. 动态数据翻转测试 (Dataflip Verdict Reversal Test - 验证结论非预先写死)
def test_dataflip_verdict_reversal(
    base_order_1, base_order_2, sample_fill_matches, synthetic_tax_cache, sample_now
):
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp_path = Path(tmpdir)
        # 构建 6 笔合成订单（超过阈值 5）
        synthetic_orders = []
        synthetic_fills = []
        for i in range(6):
            h = f"0x{'%02x' % i}" * 32
            o = copy.deepcopy(base_order_1)
            o["order_hash"] = h
            synthetic_orders.append(o)
            synthetic_fills.append({
                "topics": [
                    "0x78ad7ec0e9f89e74012afa58738b6b661c024cb0fd185ee2f616c0a28924bd66",
                    h,
                    "0x000000000000000000000000e0763177d7e80e290fc4fea055fae11f5024f687",
                    "0x00000000000000000000000055e1d60c15174e9e06d7e125169933feace1de46",
                ],
                "transactionHash": f"0x{'%02x' % i}" * 32,
                "blockNumber": "0x4f70dc0",
                "data": "0x0",
            })

        qfile = tmp_path / "qfile_flip.json"
        qfile.write_text(json.dumps({"rows": synthetic_orders}))
        fills = tmp_path / "fills_flip.json"
        fills.write_text(json.dumps({"fills": synthetic_fills}))
        tax_path = tmp_path / "tax_flip.json"
        tax_path.write_text(json.dumps(synthetic_tax_cache))

        res_flip = run_census_evaluation(
            qfile_path=qfile,
            fill_matches_path=fills,
            tax_cache_path=tax_path,
            now_utc=sample_now,
        )

        # 验证退化状态与裁决句子随数据成功翻转
        stats = res_flip["stats"]
        assert stats["total_orders_evaluated"] == 6
        assert stats["is_sample_size_degenerate"] is False
        assert stats["delta_to_sample_threshold"] == 1
        assert stats["degenerate_reason"] == "NONE"
        assert "样本容量判定为 SUFFICIENT" in res_flip["dynamic_verdict"]
        assert "差值为 1" in res_flip["dynamic_verdict"]


# 14. 源码边界深度分析审查
def test_source_code_analysis():
    sources_analysis = analyze_contract_sources(DEFAULT_SOURCES)
    assert "OrderQuoter" in sources_analysis
    assert "BaseReactor" in sources_analysis
    assert "SignatureTransfer" in sources_analysis
    assert "CurrencyLibrary" in sources_analysis
    assert "aeWETH" in sources_analysis

    assert sources_analysis["OrderQuoter"]["reports_nominal_amount_only"] is True
    assert sources_analysis["BaseReactor"]["fills_outputs_after_callback"] is True
    assert sources_analysis["SignatureTransfer"]["is_fee_on_transfer_agnostic"] is True
    assert sources_analysis["CurrencyLibrary"]["dispatches_call_value"] is True
    assert sources_analysis["aeWETH"]["has_deposit_and_withdraw"] is True


# 15. 端到端执行与文件产物生成测试
def test_e2e_run_and_artifact_generation():
    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / "out_artifacts"
        res = run_census_evaluation()
        write_artifacts(res, out_dir=out_path)

        assert (out_path / "t009_uniswapx_fresh_tax_support_evaluation.json").is_file()
        assert (out_path / "t009_uniswapx_fresh_tax_support_summary.json").is_file()
        assert (out_path / "t009_uniswapx_fresh_tax_support_source_boundary.json").is_file()
        assert (out_path / "worker_delivery.json").is_file()

        delivery = json.loads((out_path / "worker_delivery.json").read_text())
        assert delivery["task"] == "T009_uniswapxfreshtaxsupport"
        assert delivery["degenerate"] is True
        assert delivery["order_count"] == 2
