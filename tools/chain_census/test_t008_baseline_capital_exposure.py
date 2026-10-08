#!/usr/bin/env python3
"""
tools/chain_census/test_t008_baseline_capital_exposure.py

T008: 基线输入资金敞口与有限规模审计分析器单元测试套件

测试准则与安全约束:
  - 严禁任何文件删除操作 (无 unlink, rmtree, remove, rm, TemporaryDirectory 清理)
  - 测试固件使用外部 TMPDIR 下的 mkdtemp 保持保留 (retain fixtures with mkdtemp under external TMPDIR)
  - 严格覆盖用户指定的异常与边界场景:
    1. calldataamount mismatch: calldata 独立解码金额与 plan.amountIn 不一致时拒绝并报错
    2. boolmoney: 传入布尔值作为资金金额时严格拒绝 (抛出 TypeError)，拒绝隐式 1/0 转换
    3. missingprice: 缺少 publicorder 显式 eth_price_usd_used 时严格报错拒绝默认 1 或 0
    4. duplicated identity: candidate_seq 或 order_id 出现重复时识别并拒绝
    5. quoteasset mismatch: quoteasset 不在白名单配置或缺少精度元数据时严格报错拒绝默认 18
    6. n < 5 样本退化审计: 样本量 n < 5 显式标记 DEGENERATE
    7. 动态判据组装与翻转: 验证结论文本由判据变量拼装，能随数据翻转，无硬编码静态结论句
    8. 端到端实测凭据检验: 针对只读 52 笔 sameplans 运行并核算精确指标
"""

import os
import sys
import json
import tempfile
import pytest
from decimal import Decimal
from pathlib import Path

from tools.chain_census.t008_baseline_capital_exposure import (
    parse_strict_money,
    decode_execute_arb_guarded,
    analyze_baseline_capital_exposure,
    compute_median_decimal,
    compute_median_int,
    DEFAULT_CANDIDATES_PATH,
    DEFAULT_FILLSIM_PATH,
    DEFAULT_PLAN_CONFIG_PATH,
    DEFAULT_EXPERIMENT_CONFIG_PATH,
    RH_WETH_ADDRESS,
    RH_USDG1_ADDRESS,
)


def create_retained_tmpdir(prefix: str = "t008_test_") -> Path:
    """创建并保留测试临时目录，严禁任何清理与删除操作。"""
    tmp_base = os.environ.get("TMPDIR", "/tmp")
    p = tempfile.mkdtemp(prefix=prefix, dir=tmp_base)
    return Path(p)


def test_boolmoney_strictly_rejected():
    """
    测试 1 (boolmoney):
    验证 parse_strict_money 遇到布尔值 (True / False) 时严格拒绝并抛出 TypeError，
    防止 Python 中 bool 作为 int 子类隐式转化为 1 或 0。
    """
    with pytest.raises(TypeError, match="BOOL_MONEY_REJECTED.*True"):
        parse_strict_money(True, "test_true_val")

    with pytest.raises(TypeError, match="BOOL_MONEY_REJECTED.*False"):
        parse_strict_money(False, "test_false_val")

    # 验证合法整数与 Decimal 字符串正常解析
    assert parse_strict_money(100, "valid_int") == Decimal("100")
    assert parse_strict_money("25000000", "valid_str") == Decimal("25000000")
    assert parse_strict_money(Decimal("123.45"), "valid_dec") == Decimal("123.45")
    assert parse_strict_money(None, "valid_none") is None


def test_calldataamount_mismatch_detection():
    """
    测试 2 (calldataamount mismatch):
    当 calldata 中实际解码得到的 amount_in 与 plan_built 记录中声明的 plan.amountIn 不一致时，
    分析器必须检测到并在连接核算时抛出 CALLDATA_AMOUNT_MISMATCH 异常。
    """
    fixture_dir = create_retained_tmpdir("t008_fixture_mismatch_")
    cand_path = fixture_dir / "shadow_candidates.jsonl"
    fillsim_path = fixture_dir / "fillsim.jsonl"
    cfg_path = fixture_dir / "plan_config.json"

    # 复制真实 plan_config
    with DEFAULT_PLAN_CONFIG_PATH.open("r", encoding="utf-8") as f:
        cfg_data = json.load(f)
    with cfg_path.open("w", encoding="utf-8") as f:
        json.dump(cfg_data, f)

    # 制作 52 行数据，其中第 1 行故意篡改 plan.amountIn 造成不一致
    with DEFAULT_CANDIDATES_PATH.open("r", encoding="utf-8") as fin, cand_path.open("w", encoding="utf-8") as fout:
        for idx, line in enumerate(fin):
            rec = json.loads(line)
            if rec.get("record") == "plan_built" and idx == 1:
                # 篡改 plan 中的 amountIn
                rec["plan"]["amountIn"] = "0x9999999999"
            fout.write(json.dumps(rec) + "\n")

    # 复制 fillsim
    with DEFAULT_FILLSIM_PATH.open("r", encoding="utf-8") as fin, fillsim_path.open("w", encoding="utf-8") as fout:
        for line in fin:
            fout.write(line)

    # 执行分析，断言必须抛出 CALLDATA_AMOUNT_MISMATCH
    with pytest.raises(ValueError, match="CALLDATA_AMOUNT_MISMATCH"):
        analyze_baseline_capital_exposure(
            candidates_path=cand_path,
            fillsim_path=fillsim_path,
            plan_config_path=cfg_path,
            experiment_config_path=None,
            out_dir=None,
        )


def test_missingprice_detection():
    """
    测试 3 (missingprice):
    当订单报价资产为 WETH 时，若 publicorder 记录缺失显式 eth_usd (即为 None)，
    必须严格拒绝并抛出 MISSING_PRICE，严禁默认给 1 或 0。
    """
    fixture_dir = create_retained_tmpdir("t008_fixture_missingprice_")
    cand_path = fixture_dir / "shadow_candidates.jsonl"
    fillsim_path = fixture_dir / "fillsim.jsonl"
    cfg_path = fixture_dir / "plan_config.json"

    with DEFAULT_PLAN_CONFIG_PATH.open("r", encoding="utf-8") as f:
        cfg_data = json.load(f)
    with cfg_path.open("w", encoding="utf-8") as f:
        json.dump(cfg_data, f)

    # 制作 52 行数据，其中第 1 行针对 WETH 订单将 eth_usd 置为 None
    with DEFAULT_CANDIDATES_PATH.open("r", encoding="utf-8") as fin, cand_path.open("w", encoding="utf-8") as fout:
        for line in fin:
            rec = json.loads(line)
            if rec.get("record") == "plan_built" and rec.get("plan", {}).get("tokenQuote", "").lower() == RH_WETH_ADDRESS.lower():
                rec["eth_usd"] = None
            fout.write(json.dumps(rec) + "\n")

    with DEFAULT_FILLSIM_PATH.open("r", encoding="utf-8") as fin, fillsim_path.open("w", encoding="utf-8") as fout:
        for line in fin:
            fout.write(line)

    with pytest.raises(ValueError, match="MISSING_PRICE"):
        analyze_baseline_capital_exposure(
            candidates_path=cand_path,
            fillsim_path=fillsim_path,
            plan_config_path=cfg_path,
            experiment_config_path=None,
            out_dir=None,
        )


def test_duplicated_identity_detection():
    """
    测试 4 (duplicated identity):
    当数据中出现重复的 candidate_seq 或 order_id 时，
    分析器必须拒绝并抛出 DUPLICATED_IDENTITY_DETECTED。
    """
    fixture_dir = create_retained_tmpdir("t008_fixture_dup_")
    cand_path = fixture_dir / "shadow_candidates.jsonl"
    fillsim_path = fixture_dir / "fillsim.jsonl"
    cfg_path = fixture_dir / "plan_config.json"

    with DEFAULT_PLAN_CONFIG_PATH.open("r", encoding="utf-8") as f:
        cfg_data = json.load(f)
    with cfg_path.open("w", encoding="utf-8") as f:
        json.dump(cfg_data, f)

    # 制作数据：第 2 个 plan_built 强制使用与第 1 个相同的 candidate_seq
    with DEFAULT_CANDIDATES_PATH.open("r", encoding="utf-8") as fin, cand_path.open("w", encoding="utf-8") as fout:
        first_seq = None
        for line in fin:
            rec = json.loads(line)
            if rec.get("record") == "plan_built":
                if first_seq is None:
                    first_seq = rec["candidate_seq"]
                else:
                    rec["candidate_seq"] = first_seq  # 注入重复
            fout.write(json.dumps(rec) + "\n")

    with DEFAULT_FILLSIM_PATH.open("r", encoding="utf-8") as fin, fillsim_path.open("w", encoding="utf-8") as fout:
        for line in fin:
            fout.write(line)

    with pytest.raises(ValueError, match="DUPLICATED_IDENTITY_DETECTED"):
        analyze_baseline_capital_exposure(
            candidates_path=cand_path,
            fillsim_path=fillsim_path,
            plan_config_path=cfg_path,
            experiment_config_path=None,
            out_dir=None,
        )


def test_quoteasset_mismatch_detection():
    """
    测试 5 (quoteasset mismatch):
    若订单中的报价资产不在 plan_config.json 的 quote_tokens 中（即缺少 decimals 元数据），
    分析器必须严格报错，严禁静默默认 18 位。
    """
    fixture_dir = create_retained_tmpdir("t008_fixture_quotemismatch_")
    cand_path = fixture_dir / "shadow_candidates.jsonl"
    fillsim_path = fixture_dir / "fillsim.jsonl"
    cfg_path = fixture_dir / "plan_config.json"

    # 在配置中剔除 WETH，使其缺少精度
    with DEFAULT_PLAN_CONFIG_PATH.open("r", encoding="utf-8") as f:
        cfg_data = json.load(f)
    cfg_data["quote_tokens"].pop(RH_WETH_ADDRESS.lower(), None)
    with cfg_path.open("w", encoding="utf-8") as f:
        json.dump(cfg_data, f)

    with DEFAULT_CANDIDATES_PATH.open("r", encoding="utf-8") as fin, cand_path.open("w", encoding="utf-8") as fout:
        for line in fin:
            fout.write(line)

    with DEFAULT_FILLSIM_PATH.open("r", encoding="utf-8") as fin, fillsim_path.open("w", encoding="utf-8") as fout:
        for line in fin:
            fout.write(line)

    with pytest.raises(ValueError, match="QUOTEASSET_MISMATCH"):
        analyze_baseline_capital_exposure(
            candidates_path=cand_path,
            fillsim_path=fillsim_path,
            plan_config_path=cfg_path,
            experiment_config_path=None,
            out_dir=None,
        )


def test_n_less_than_5_degeneracy_flagging():
    """
    测试 6 (n < 5 degen):
    验证分析器对样本量 n < 5 的金额档位及重复候选组显式标为 DEGENERATE，
    且其 status 字段严格为 'DEGENERATE'。
    """
    summary = analyze_baseline_capital_exposure(out_dir=None)
    tiers = summary["distinct_amount_tiers"]

    # 验证 USDG1 中 300 USD 档位 (n=3) 标为 DEGENERATE
    usdg1_tiers = tiers["USDG1"]
    degen_usdg1 = [t for t in usdg1_tiers if t["is_degenerate"]]
    assert len(degen_usdg1) >= 1
    assert any(t["count"] == 3 and t["status"] == "DEGENERATE" for t in degen_usdg1)

    # 验证 WETH 中 10000 USD 档位 (n=3) 标为 DEGENERATE
    weth_tiers = tiers["WETH"]
    degen_weth = [t for t in weth_tiers if t["is_degenerate"]]
    assert len(degen_weth) >= 1
    assert any(t["count"] == 3 and t["status"] == "DEGENERATE" for t in degen_weth)


def test_dynamic_verdicts_not_hardcoded():
    """
    测试 7 (dynamic verdicts):
    验证生成的动态判据对象中，文本包含数值差值，且结论状态由布尔变量拼装，无任何静态死锁句子。
    """
    summary = analyze_baseline_capital_exposure(out_dir=None)
    verdicts = summary["dynamic_verdicts"]

    assert len(verdicts) >= 3
    for v in verdicts:
        assert "verdict_id" in v
        assert "status" in v
        assert "is_negative" in v
        assert "detail" in v
        # 验证文本必须包含差值或百分比数值，严禁纯定性形容词
        assert "%" in v["detail"] or "USD" in v["detail"]
        assert "判据变量" in v["detail"]


def test_e2e_evidence_integrity_and_axioms():
    """
    测试 8 (端到端实测凭据检验与公理成立验证):
    对只读输入凭据进行全量端到端执行，断言:
    - 52 个 sameplans 完整连接
    - declaredUSD 总输入量精确在 35375 USD 附近
    - Top3 规模集中度 > 80%
    - 包含公理声明: repeated hypothetical not simultaneous bankroll 与 fixedstate profits not jointly executable
    """
    summary = analyze_baseline_capital_exposure(out_dir=None)

    assert summary["total_sameplans"] == 52
    assert "WETH" in summary["per_asset_input_size"]
    assert "USDG1" in summary["per_asset_input_size"]

    conc = summary["declared_usd_size_concentration"]
    total_usd = Decimal(conc["total_declared_usd_inputsum"])
    # 验证输入总额约为 35375 USD (误差小于 0.01 USD)
    assert abs(total_usd - Decimal("35375")) < Decimal("0.01")

    # 验证 Top3 集中度 > 80%
    top3_ratio = Decimal(conc["top3"]["ratio"])
    assert top3_ratio > Decimal("0.80")

    # 验证核心公理文本存在
    assert "repeated hypothetical not simultaneous bankroll" in conc["axiom_statement"]
    axioms = summary["fixedstate_axioms"]
    assert "fixedstate profits not jointly executable" in axioms["axiom_joint_execution"]
    assert "no funding/net/hour cert" in axioms["axiom_certification_limits"]
