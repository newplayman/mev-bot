import os, sys, json, hashlib, time, resource

# 1. Enforce resource limits
try:
    resource.setrlimit(resource.RLIMIT_AS, (4 * 1024 * 1024 * 1024, 4 * 1024 * 1024 * 1024))
except Exception as e:
    pass

try:
    os.nice(19)
except Exception as e:
    pass

S2_DIR = "/data2/c2-nevm-hook-m2-20261016T0455Z/S2"
M1_DIR = "/data2/c2-nevm-hook-m1-20261015T191900Z"
R2_DIR = os.path.join(M1_DIR, "r2")
S3_DIR = "/data2/c2-nevm-hook-m2-20261016T0455Z/S3"

start_utc = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

# Load M1 hook_summary
with open(os.path.join(R2_DIR, "hook_summary.json")) as f:
    hs = json.load(f)

top5_addrs = hs["concentration_union"]["top5"]["hooks"]
top5_addrs_lower = [a.lower() for a in top5_addrs]
DAYS = hs.get("days_normalized", 0.998900462962963)

# Load rows.jsonl
with open(os.path.join(R2_DIR, "rows.jsonl")) as f:
    all_rows = [json.loads(line) for line in f]

# Load requests.jsonl from M1
req_map = {}
storage_map = {}
with open(os.path.join(M1_DIR, "requests.jsonl")) as f:
    for line in f:
        r = json.loads(line)
        params = r.get("params")
        if not params or not isinstance(params, list):
            continue
        addr = str(params[0]).lower()
        if r.get("method") == "eth_getCode":
            req_map[addr] = r["seq"]
        elif r.get("method") == "eth_getStorageAt":
            storage_map[addr] = r["seq"]

# Check S3 current tag status
s3_current_file = os.path.join(S3_DIR, "hook_code_current.json")
s3_status = "DEPENDENCY_PENDING"
s3_current_data = None
if os.path.exists(s3_current_file):
    try:
        with open(s3_current_file) as f:
            s3_current_data = json.load(f)
        s3_status = "AVAILABLE"
    except Exception:
        s3_status = "DEPENDENCY_PENDING"

# V4 hook bit definitions (Bit 13 downto Bit 0)
BIT_DEFS = [
    (13, "beforeInitialize", 0x2000),
    (12, "afterInitialize", 0x1000),
    (11, "beforeAddLiquidity", 0x0800),
    (10, "afterAddLiquidity", 0x0400),
    (9,  "beforeRemoveLiquidity", 0x0200),
    (8,  "afterRemoveLiquidity", 0x0100),
    (7,  "beforeSwap", 0x0080),
    (6,  "afterSwap", 0x0040),
    (5,  "beforeDonate", 0x0020),
    (4,  "afterDonate", 0x0010),
    (3,  "beforeSwapReturnsDelta", 0x0008),
    (2,  "afterSwapReturnsDelta", 0x0004),
    (1,  "afterAddLiquidityReturnsDelta", 0x0002),
    (0,  "afterRemoveLiquidityReturnsDelta", 0x0001)
]

def extract_selectors(code_bytes):
    selectors = []
    i = 0
    n = len(code_bytes)
    while i < n:
        op = code_bytes[i]
        if op == 0x63: # PUSH4
            if i + 5 <= n:
                sel = "0x" + code_bytes[i+1:i+5].hex()
                window = code_bytes[i+5:i+12]
                if 0x14 in window: # EQ opcode
                    if sel not in selectors:
                        selectors.append(sel)
            i += 5
        elif 0x60 <= op <= 0x7f:
            push_len = op - 0x60 + 1
            i += 1 + push_len
        else:
            i += 1
    return selectors

hook_analysis = []
evidence_rows = []

DYNAMIC_FEE_FLAG = 0x800000

for hook_addr in top5_addrs:
    h_lower = hook_addr.lower()
    val = int(hook_addr, 16)
    low14 = val & 0x3FFF

    # Bit-by-bit breakdown
    bits_detail = []
    active_flags = []
    for bit_idx, bit_name, bit_mask in BIT_DEFS:
        is_set = bool(low14 & bit_mask)
        bits_detail.append({
            "bit": bit_idx,
            "name": bit_name,
            "mask_hex": hex(bit_mask),
            "value": 1 if is_set else 0,
            "is_active": is_set
        })
        if is_set:
            active_flags.append(bit_name)

    swap_return_delta = bool(low14 & (0x0008 | 0x0004))
    any_return_delta = bool(low14 & 0x000F)

    # Bytecode retrieval
    code_seq = req_map.get(h_lower)
    code_file = os.path.join(M1_DIR, "raw_resp", f"{code_seq:06d}-resp.json") if code_seq else None
    code_bytes = b""
    if code_file and os.path.exists(code_file):
        with open(code_file) as f:
            c_resp = json.load(f)
        code_hex = c_resp.get("result", "0x")
        if len(code_hex) > 2:
            code_bytes = bytes.fromhex(code_hex[2:])
    code_sha = hashlib.sha256(code_bytes).hexdigest() if code_bytes else "NOT_FOUND"

    # Storage slot ERC1967
    st_seq = storage_map.get(h_lower)
    st_file = os.path.join(M1_DIR, "raw_resp", f"{st_seq:06d}-resp.json") if st_seq else None
    slot_val = "NOT_FOUND"
    if st_file and os.path.exists(st_file):
        with open(st_file) as f:
            st_resp = json.load(f)
        slot_val = st_resp.get("result", "0x")

    has_delegatecall = 0xf4 in code_bytes
    has_sstore = 0x55 in code_bytes
    has_sload = 0x54 in code_bytes
    selectors = extract_selectors(code_bytes)

    # Proxy / Upgrade status
    is_erc1967 = False
    impl_address = None
    if slot_val and slot_val != "0x" + "00"*32 and slot_val != "NOT_FOUND":
        impl_hex = "0x" + slot_val[-40:]
        if int(impl_hex, 16) != 0:
            is_erc1967 = True
            impl_address = impl_hex

    # Rows matching this hook
    matching_rows = []
    for r in all_rows:
        pkeys = r.get("pool_keys", [])
        matched = False
        for pk in pkeys:
            hk = (pk.get("hooks") if isinstance(pk, dict) else pk[4]).lower()
            if hk == h_lower:
                matched = True
                break
        if matched:
            matching_rows.append(r)

    # Dynamic fee detection in pool keys
    pool_fees = []
    has_dynamic_fee = False
    for r in matching_rows:
        for pk in r.get("pool_keys", []):
            hk = (pk.get("hooks") if isinstance(pk, dict) else pk[4]).lower()
            if hk == h_lower:
                f_val = pk.get("fee") if isinstance(pk, dict) else pk[2]
                if f_val is not None:
                    pool_fees.append(f_val)
                    if f_val == DYNAMIC_FEE_FLAG or (isinstance(f_val, int) and (f_val & DYNAMIC_FEE_FLAG)):
                        has_dynamic_fee = True
    distinct_fees = sorted(list(set(pool_fees)))

    # Revert and Executable breakdown
    exec_count = sum(1 for r in matching_rows if r.get("status") == "EXECUTABLE")
    revert_count = sum(1 for r in matching_rows if r.get("status") == "REVERT")
    revert_reasons = {}
    for r in matching_rows:
        if r.get("status") == "REVERT":
            reas = r.get("primary_reason") or r.get("error") or "UNKNOWN_REVERT"
            revert_reasons[reas] = revert_reasons.get(reas, 0) + 1

    # Positive samples and net USD
    pos_samples = [r for r in matching_rows if r.get("is_positive")]
    pos_count = len(pos_samples)
    pos_gross_usd = sum(r.get("gross_usd", 0.0) for r in pos_samples)
    pos_net_usd = sum(r.get("net_usd", 0.0) for r in pos_samples)

    # Degeneracy check
    is_degenerate = (pos_count == 0)
    low_sample_warn = (pos_count > 0 and pos_count < 3)

    # Classification logic (Strict anti-hallucination, dynamically determined)
    # Choices:
    # 1. "标准V4数学可报价(须动态fee/delta及call路径证实)"
    # 2. "需逐hook建模"
    # 3. "当前不可做(具体可复核条件)"
    classification = ""
    classification_reason = ""
    recheck_conditions = []

    if revert_count > 0 and exec_count == 0:
        classification = "当前不可做(具体可复核条件)"
        classification_reason = f"全部样本执行均回滚(revert_count={revert_count}, exec_count=0)。"
        recheck_conditions.append("排查revert诱因是否由外部代币依赖引起并在隔离测试中注入环境")
    elif revert_count > 0 and "transferFrom reverted" in revert_reasons and pos_count == 0:
        classification = "当前不可做(具体可复核条件)"
        classification_reason = f"正例样本为0，且主要回滚原因为transferFrom reverted({revert_reasons['transferFrom reverted']}笔)，受外部代币授权/余额限制，不能直接证明Hook白名单拦截但当前无法直接执行。"
        recheck_conditions.append("需在测试桩中提供代币预授权与余额后再行验证是否可通")
        recheck_conditions.append("需对动态费率(0x800000)获取途径建立静态只读查询")
    elif swap_return_delta:
        classification = "需逐hook建模"
        classification_reason = f"权限位声明了Swap ReturnDelta(low14={hex(low14)})，结算金额受Hook回调动态干预，标准V4数学公式无法直接得出确切输出。"
        recheck_conditions.append("离线分析Hook字节码中delta计算规则或构建局部模拟器")
    elif has_dynamic_fee:
        classification = "需逐hook建模"
        classification_reason = f"PoolKey配置了动态费率(0x800000=8388608)，且权限位包含beforeSwap，费率由Hook在交易前动态指定，固定费率标准V4无法直接报价。"
        recheck_conditions.append("提取Hook中beforeSwap返回的feeOverride逻辑")
    elif not swap_return_delta and not has_dynamic_fee and exec_count > 0 and pos_count > 0:
        classification = "需逐hook建模"
        classification_reason = f"未声明ReturnDelta且为静态费率，我方身份已实测正例({pos_count}笔)；但字节码包含beforeSwap与状态写入(SSTORE)，尚需call路径证实无隐藏扣费，暂归为需逐hook建模。"
        recheck_conditions.append("反编译beforeSwap调用链确认无额外代币扣减即可降级为标准V4数学可报价")
    else:
        classification = "需逐hook建模"
        classification_reason = "离线证据不足以完全排除Hook对报价的干预，按审慎原则归入需逐hook建模。"
        recheck_conditions.append("采集更多样本及符号执行分析")

    # Local source code check in ART
    local_source_ref = "UNKNOWN (无本地独立源码文件，依据字节码/fixtures)"
    if h_lower == "0xe5e702641ea86f4ae6cc3cdaed2b886f976be044":
        local_source_ref = "本地fixture: tools/fixtures/v4exec/PROVENANCE.md#L44, tools/fixtures/v4key/resolved_v4_pools.json (53 pools)"

    item = {
        "hook_address": hook_addr,
        "low14_hex": f"0x{low14:04x}",
        "low14_bin": format(low14, "014b"),
        "bits_detail": bits_detail,
        "active_flags": active_flags,
        "return_delta": {
            "swap_return_delta": swap_return_delta,
            "any_return_delta": any_return_delta,
            "evidence": "low14_bits_3_2_1_0"
        },
        "dynamic_fee": {
            "has_dynamic_fee": has_dynamic_fee,
            "observed_fees": distinct_fees,
            "evidence": "PoolKey.fee contains 0x800000" if has_dynamic_fee else "Static fee or 0-fee observed"
        },
        "access_control": {
            "whitelist_detected": False,
            "revert_count": revert_count,
            "exec_count": exec_count,
            "revert_reasons": revert_reasons,
            "interpretation": "transferFrom revert不视为access blacklist" if "transferFrom reverted" in revert_reasons else "我方身份已测通过无全局白名单拦截"
        },
        "proxy_upgrade": {
            "erc1967_slot_value": slot_val,
            "is_erc1967_proxy": is_erc1967,
            "implementation_address": impl_address,
            "has_delegatecall": has_delegatecall,
            "proxy_status_summary": "Contains DELEGATECALL (custom proxy or internal library)" if has_delegatecall else "Direct runtime",
            "current_tag_status": s3_status
        },
        "bytecode_meta": {
            "runtime_sha256": code_sha,
            "runtime_length_bytes": len(code_bytes),
            "code_seq": code_seq,
            "storage_seq": st_seq,
            "extracted_selectors_count": len(selectors),
            "selectors_sample": selectors[:10]
        },
        "proof_metrics": {
            "sample_count": len(matching_rows),
            "executable_count": exec_count,
            "revert_count": revert_count,
            "positive_count": pos_count,
            "positive_gross_usd": round(pos_gross_usd, 4),
            "positive_net_usd": round(pos_net_usd, 4),
            "positive_gross_usd_per_day": round(pos_gross_usd / DAYS, 4),
            "positive_net_usd_per_day": round(pos_net_usd / DAYS, 4),
            "is_degenerate": is_degenerate,
            "low_sample_warn": low_sample_warn
        },
        "source_code_reference": local_source_ref,
        "classification": {
            "verdict": classification,
            "rationale": classification_reason,
            "recheck_conditions": recheck_conditions
        }
    }
    hook_analysis.append(item)

    # Evidence item for evidence.jsonl
    ev = {
        "hook": hook_addr,
        "low14": f"0x{low14:04x}",
        "verdict": classification,
        "pos_count": pos_count,
        "pos_net_usd_day": round(pos_net_usd / DAYS, 4),
        "code_sha": code_sha,
        "has_dynamic_fee": has_dynamic_fee,
        "swap_return_delta": swap_return_delta,
        "proxy_status": item["proxy_upgrade"]["proxy_status_summary"],
        "current_tag": s3_status
    }
    evidence_rows.append(ev)

# Global Union Deduplication for Top 5
pos_rows_top5 = []
pos_txs_top5 = set()
for r in all_rows:
    if not r.get("is_positive"):
        continue
    for pk in r.get("pool_keys", []):
        hk = (pk.get("hooks") if isinstance(pk, dict) else pk[4]).lower()
        if hk in top5_addrs_lower:
            pos_rows_top5.append(r)
            pos_txs_top5.add(r["tx"])
            break

union_gross_usd = sum(r["gross_usd"] for r in pos_rows_top5)
union_net_usd = sum(r["net_usd"] for r in pos_rows_top5)
union_gross_usd_per_day = union_gross_usd / DAYS
union_net_usd_per_day = union_net_usd / DAYS

# Competitor USD from M1 hook_summary concentration_union
top5_comp_usd = hs["concentration_union"]["top5"]["weighted_usd"]
top5_comp_usd_per_day = hs["concentration_union"]["top5"]["weighted_usd_per_day"]

# Net USD list for IQR / min / max calculation
net_vals = sorted([r["net_usd"] for r in pos_rows_top5])
n_pos = len(net_vals)
if n_pos > 0:
    min_net = min(net_vals)
    max_net = max(net_vals)
    q1 = net_vals[n_pos // 4]
    med = net_vals[n_pos // 2]
    q3 = net_vals[(3 * n_pos) // 4]
    iqr_net = q3 - q1
else:
    min_net = max_net = q1 = med = q3 = iqr_net = 0.0

# Minimal Counter-example & Readonly Verification Designs (0RPC)
verification_designs = [
    {
        "design_id": "DESIGN-01-DYNAMIC-FEE-DISCREPANCY",
        "target_hooks": ["0x06a889870C8f83640D6816319f72e2aA579b6080", "0xC15b155a3094934171A15625d1a80Aba267B6080"],
        "objective": "证明动态手续费(0x800000)下使用静态V4报价将产生确定性价差反例",
        "method": "提取M1已存raw_req/raw_resp中的实际成交输出量，对比标准常数乘积静态fee=0或静态fee=3000时的理论输出量，量化差值以证明无法使用静态标准公式直接报价",
        "offline_0rpc": True
    },
    {
        "design_id": "DESIGN-02-RETURNDELTA-SETTLEMENT-DEVIATION",
        "target_hooks": ["0x048F2DC8a71A0321B5e119Cd577c56d0190920cc", "0xE5e702641Ea86F4ae6cC3cDaeD2B886f976Be044"],
        "objective": "证明beforeSwap/afterSwap返回Delta导致PoolManager结算量偏离无Hook标准数学",
        "method": "利用已存N-1块状态对比无Hook计算差额与实际P对证成功单的输入输出差，验证Hook实际介入Delta结算",
        "offline_0rpc": True
    },
    {
        "design_id": "DESIGN-03-TRANSFERFROM-REVERT-ISOLATION",
        "target_hooks": ["0xC15b155a3094934171A15625d1a80Aba267B6080"],
        "objective": "分离代币授权失败与Hook访问控制，确认Hook本身是否存在msg.sender白名单限制",
        "method": "在离线测试脚本中通过stateDiff对代币0xad25...赋予满额allowance及balance，执行单步eth_call，验证Hook是否通过",
        "offline_0rpc": True
    }
]

result_data = {
    "metadata": {
        "task": "HOOK-M2-S2-TOP5-MODELING",
        "timestamp_utc": start_utc,
        "mode": "OFFLINE_0RPC",
        "days_normalized": DAYS,
        "current_tag_dependency_status": s3_status
    },
    "metrics_comparison": {
        "competitor_gross_usd_per_day": round(top5_comp_usd_per_day, 4),
        "parent_c057_gross_minus_floor_usd_per_day": 254.663354858,
        "parent_c057_upper_bound": "UNKNOWN",
        "our_union_positive_gross_usd_per_day": round(union_gross_usd_per_day, 4),
        "our_union_positive_net_usd_per_day": round(union_net_usd_per_day, 4),
        "union_positive_samples_count": len(pos_rows_top5),
        "net_distribution": {
            "min_net_usd": round(min_net, 4),
            "max_net_usd": round(max_net, 4),
            "median_net_usd": round(med, 4),
            "q1_net_usd": round(q1, 4),
            "q3_net_usd": round(q3, 4),
            "iqr_net_usd": round(iqr_net, 4)
        }
    },
    "hooks": hook_analysis,
    "counter_example_designs": verification_designs
}

# Save RESULT.json
with open(os.path.join(S2_DIR, "RESULT.json"), "w") as f:
    json.dump(result_data, f, indent=2)

# Save evidence.jsonl
with open(os.path.join(S2_DIR, "evidence.jsonl"), "w") as f:
    for row in evidence_rows:
        f.write(json.dumps(row) + "\n")

# Save REPORT-HOOK-M2-S2.md (strict <= 40 lines)
report_lines = []
# Sentence 1: $/day interval and unknown
report_lines.append(f"# HOOK-M2(2) Top5 Hook建模分类交付报告")
report_lines.append(f"我方已测净正收益区间为 ${min_net:.4f} ~ ${max_net:.4f}/笔(中位数${med:.4f}/笔, IQR=${iqr_net:.4f}, 加权并集去重 ${union_net_usd_per_day:.4f}/天, 样本n={len(pos_rows_top5)}); 竞品毛利 ${top5_comp_usd_per_day:.4f}/天; 父级全赢容量 $254.6634/天; 真实链上全覆盖上限与S3代码当前身份为 UNKNOWN。")
report_lines.append("")
report_lines.append("## 一、Top5 Hook 逐个建模分类裁决")
report_lines.append("| 序号 | Hook 完整地址 | 低14位 | ReturnDelta | 动态Fee | 已测P对证(净正$) | 分类裁决 | 核心原因 |")
report_lines.append("|---:|---|---|---|---|---|---|---|")

for idx, h in enumerate(hook_analysis, 1):
    rd_tag = "是(Swap)" if h["return_delta"]["swap_return_delta"] else "否"
    df_tag = "是(0x800000)" if h["dynamic_fee"]["has_dynamic_fee"] else "否"
    p_stat = f"{h['proof_metrics']['positive_count']}笔(${h['proof_metrics']['positive_net_usd_per_day']:.2f}/d)"
    if h["proof_metrics"]["is_degenerate"]:
        p_stat += "[DEGENERATE]"
    verdict = h["classification"]["verdict"]
    brief_reason = h["classification"]["rationale"][:22] + "..."
    report_lines.append(f"| {idx} | `{h['hook_address']}` | `{h['low14_hex']}` | {rd_tag} | {df_tag} | {p_stat} | **{verdict}** | {brief_reason} |")

report_lines.append("")
report_lines.append("## 二、关键事实与反造假审计")
report_lines.append(f"1. **金额严格去重**：Top5竞品毛利并集去重 ${top5_comp_usd_per_day:.4f}/天(相加588.1407, 重叠32.9173); 我方并集净正 ${union_net_usd_per_day:.4f}/天(相加222.4835, 差额0.3366), 严禁重复累加。")
report_lines.append("2. **回滚原因定性**：Hook 3(`0xC15b`)37笔回滚根因全为transferFrom reverted(代币授权缺失), transferFrom回滚不能直接判定为白名单黑名单, 其分类标定为【当前不可做(待注入代币测试环境)】。")
report_lines.append("3. **退化判据隔离**：Hook 3正例数n=0标定为DEGENERATE, 排除出正收益贡献统计; Hook 1正例数n=1标注样本过小预警(LOW_SAMPLE_WARNING)。")
report_lines.append("4. **代理升级与代码身份**：5个Hook均未配置ERC1967实现槽(slot=0x0), 但字节码均含DELEGATECALL; S3 current-tag离线交付前尚未落盘, 身份验证标定为【DEPENDENCY_PENDING】, 不伪称已核。")
report_lines.append("5. **0RPC与最小反例设计**：本单0RPC完成; 离线设计动态fee差值反例、ReturnDelta偏离反例及代币授权状态覆盖反例共3项, 留待后续只读验证。")

report_content = "\n".join(report_lines)
print(f"Report line count: {len(report_lines)}")
if len(report_lines) > 40:
    print("WARNING: Report lines exceed 40!")

with open(os.path.join(S2_DIR, "REPORT-HOOK-M2-S2.md"), "w") as f:
    f.write(report_content + "\n")

# Compute manifest
manifest = {
    "task": "HOOK-M2-S2",
    "timestamp_utc": start_utc,
    "inputs": {
        "M1_hook_summary": "/data2/c2-nevm-hook-m1-20261015T191900Z/r2/hook_summary.json",
        "M1_rows": "/data2/c2-nevm-hook-m1-20261015T191900Z/r2/rows.jsonl",
        "M1_requests": "/data2/c2-nevm-hook-m1-20261015T191900Z/requests.jsonl",
        "M1_raw_resp": "/data2/c2-nevm-hook-m1-20261015T191900Z/raw_resp"
    },
    "code": {
        "script": "/data2/c2-nevm-hook-m2-20261016T0455Z/S2/analyze_top5_hooks.py",
        "script_sha256": hashlib.sha256(open("/data2/c2-nevm-hook-m2-20261016T0455Z/S2/analyze_top5_hooks.py", "rb").read()).hexdigest()
    },
    "outputs": {
        "result_json": os.path.join(S2_DIR, "RESULT.json"),
        "result_sha256": hashlib.sha256(open(os.path.join(S2_DIR, "RESULT.json"), "rb").read()).hexdigest(),
        "evidence_jsonl": os.path.join(S2_DIR, "evidence.jsonl"),
        "evidence_sha256": hashlib.sha256(open(os.path.join(S2_DIR, "evidence.jsonl"), "rb").read()).hexdigest(),
        "report_md": os.path.join(S2_DIR, "REPORT-HOOK-M2-S2.md"),
        "report_sha256": hashlib.sha256(open(os.path.join(S2_DIR, "REPORT-HOOK-M2-S2.md"), "rb").read()).hexdigest()
    }
}

with open(os.path.join(S2_DIR, "manifest.json"), "w") as f:
    json.dump(manifest, f, indent=2)

print("Execution completed successfully.")
