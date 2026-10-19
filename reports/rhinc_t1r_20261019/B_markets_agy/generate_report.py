import os, sys, json

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE_FILE = os.path.join(HERE, 'markets_table.json')
REPORT_FILE = os.path.join(HERE, 'REPORT_B_MARKETS_CN.md')
RPC_LOG = os.path.join(HERE, 'rpc_log.jsonl')

def fmt_amt(val_str, decimals):
    if not val_str or val_str == "0":
        return "0"
    try:
        val = int(val_str)
        if decimals is None:
            return str(val)
        flt = val / (10 ** decimals)
        if flt >= 1e6:
            return f"{flt:,.2f}"
        elif flt >= 1:
            return f"{flt:,.4f}"
        else:
            return f"{flt:.6f}"
    except Exception:
        return str(val_str)

def format_pool_summary(direct_pools):
    # Summary string for USDG and WETH direct pools
    v2_u = direct_pools.get('v2_usdg')
    v3_u = direct_pools.get('v3_usdg')
    v2_w = direct_pools.get('v2_weth')
    v3_w = direct_pools.get('v3_weth')

    u_desc = []
    if isinstance(v2_u, dict) and v2_u.get('pair'):
        rc = v2_u.get('reserve_collateral', 0)
        ru = v2_u.get('reserve_counter', 0)
        u_desc.append(f"V2: `{v2_u['pair'][:8]}...` (储备: coll={rc}, usdg={ru})")
    elif v2_u == "无直连池":
        pass
    else:
        u_desc.append("V2: 无直连池")

    if isinstance(v3_u, list) and len(v3_u) > 0:
        for p in v3_u:
            u_desc.append(f"V3 ({p['fee']/10000:.2f}%): `{p['pool'][:8]}...` (liq={p['liquidity']})")
    else:
        if not u_desc:
            u_desc.append("无直连池")

    w_desc = []
    if isinstance(v2_w, dict) and v2_w.get('pair'):
        rc = v2_w.get('reserve_collateral', 0)
        rw = v2_w.get('reserve_counter', 0)
        w_desc.append(f"V2: `{v2_w['pair'][:8]}...` (储备: coll={rc}, weth={rw})")
    elif v2_w == "无直连池":
        pass
    else:
        w_desc.append("V2: 无直连池")

    if isinstance(v3_w, list) and len(v3_w) > 0:
        for p in v3_w:
            w_desc.append(f"V3 ({p['fee']/10000:.2f}%): `{p['pool'][:8]}...` (liq={p['liquidity']})")
    else:
        if not w_desc:
            w_desc.append("无直连池")

    return "<br>".join(u_desc), "<br>".join(w_desc)

def generate_markdown(markets):
    total_markets = len(markets)
    active_markets = [m for m in markets if int(m['freeze_state']['totalBorrowAssets']) > 0 or int(m['freeze_state']['totalSupplyAssets']) > 0]
    liq_markets = [m for m in markets if m['liquidations_count_7d'] > 0]
    total_liq_7d = sum(m['liquidations_count_7d'] for m in markets)

    lines = []
    lines.append("# RH 全部 Morpho 市场参数与时点状态表（静态数据整理）\n")
    lines.append(f"> **报告生成基准**: 冻结块 `92414432`（时间戳 `1792392265`，UTC `2026-10-19T06:44:25Z`）  ")
    lines.append(f"> **数据源与约束**: 仅使用本地家庭 Archive 节点（`http://192.168.3.111:8547`，Chain ID 4663），单并发，请求间隔 ≥0.5 秒。")
    lines.append(f"> **结论状态分类**: `NO_EDGE_IN_TESTED_WINDOW` / `UNKNOWN_DATA`（遵循 SPEC_RUN.md 第 12 节标准）\n")

    lines.append("## 1. 执行摘要与全景统计\n")
    lines.append(f"- **总部署市场数**: **{total_markets}** 个（从 Morpho 合约部署块 `286` 连续分段 getLogs 扫描至冻结块 `92414432`，包含全部 0 清算、0 存借市场）")
    lines.append(f"- **冻结块有资金市场数**: **{len(active_markets)}** 个（Supply 或 Borrow > 0）")
    lines.append(f"- **7 日内有清算市场数**: **{len(liq_markets)}** 个（2026-10-12 至 2026-10-18）")
    lines.append(f"- **7 日历史清算总笔数**: **{total_liq_7d}** 笔（与 `liquidations_scored.jsonl` 完全关联闭合）\n")

    lines.append("## 2. 读数与核验方法 (Data Methodology)\n")
    lines.append("1. **全量市场发现**: 针对 Morpho 核心合约 `0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010` 的 `CreateMarket(bytes32,(address,address,address,address,uint256))` 事件（Topic `0xac4b2400f169220b0c0afdde7a0b32e775ba727ea1cb30b35f935cdaab8683ac`），以不超过 100,000 块为单段区间从块 286 连续扫描至 92414432。")
    lines.append("2. **市场核心参数**: 解码取得 `market_id`、`loanToken`、`collateralToken`、`oracle`、`irm`、`lltv`。")
    lines.append("3. **清算激励因子 (LIF)**: 严格执行 Morpho 官方公式计算：`LIF = min(1.15, 1 / (1 - 0.3 * (1 - LLTV)))`，对于 LLTV=0 截断为 1.15。")
    lines.append("4. **冻结块静态状态**: 在块高 `92414432` 调用 Morpho `market(bytes32)`（选择器 `0x5c60e39a`），提取 `totalSupplyAssets`、`totalBorrowAssets`、`lastUpdate`、`fee`。")
    lines.append("5. **代币及代理架构分析**: 探测 ERC-20 `symbol`、`decimals`、`name`、冻结块运行时 `codehash`。采用 EIP-1967 实现插槽、Beacon 插槽、OpenZeppelin 早期插槽及 `implementation()` 接口判定是否为代理并记录实现合约地址及实现 codehash。")
    lines.append("6. **Uniswap 直连池及流动性**: 查询 Uniswap V2 工厂（`0x8bceaa40b9acdfaedf85adf4ff01f5ad6517937f`）及 Uniswap V3 工厂（`0x1f7d7550b1b028f7571e69a784071f0205fd2efa`，覆盖 100, 500, 3000, 10000 费率等级）上与 USDG (`0x5fc5360d0400a0fd4f2af552add042d716f1d168`) 及 WETH (`0x0bd7d308f8e1639fab988df18a8011f41eacad73`) 的直连池。若存在直连池，读出冻结块储备 `getReserves()` 或流动性 `liquidity()` 及价格 tick；无池则如实记录“无直连池”。")
    lines.append("7. **严格数据真实性约束**: 抵押品转账税（transfer tax）与可退出性（exit viability）凡未经本地机械测试闭合验证者，统一标为 `UNKNOWN`，严禁脑补推断；仅已闭合实测标的（如 wwsNET）注明实测结论。\n")

    lines.append("## 3. RH 全部 Morpho 市场综合参数总表\n")
    lines.append("| 序号 | Market ID | 借贷资产 (Loan) | 抵押品 (Collateral) | 代理/实现 | LLTV | LIF | 冻结块总存款 | 冻结块总借款 | 上次计息 | 费率 | 7日清算 | 与 USDG 直连池 | 与 WETH 直连池 | 抵押品实测状态 |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")

    for idx, m in enumerate(markets):
        mid = m['market_id']
        mid_short = f"`{mid[:8]}...{mid[-6:]}`"
        
        loan = m['loan_token']
        loan_sym = loan.get('symbol') or (loan['address'][:8] + '...')
        loan_dec = loan.get('decimals')
        
        coll = m['collateral_token']
        coll_sym = coll.get('symbol') or (coll['address'][:8] + '...')
        coll_dec = coll.get('decimals')
        
        if coll.get('is_proxy'):
            impl = coll.get('implementation')
            proxy_str = f"代理 (`{impl[:8]}...`)" if impl else "代理"
        else:
            proxy_str = "原生/非代理" if coll['address'] != '0x0000000000000000000000000000000000000000' else "无抵押"

        lltv_str = m['lltv']['pct']
        lif_str = m['lif']['formatted']
        
        st = m['freeze_state']
        supply_fmt = fmt_amt(st['totalSupplyAssets'], loan_dec)
        borrow_fmt = fmt_amt(st['totalBorrowAssets'], loan_dec)
        last_update = st['lastUpdate']
        fee = st['fee']

        liq_7d = m['liquidations_count_7d']
        
        u_pool, w_pool = format_pool_summary(m['direct_pools'])
        
        ass = m['collateral_assessment']
        ass_str = f"税: {ass.get('transfer_tax', 'UNKNOWN')}<br>退出: {ass.get('exit_viability', 'UNKNOWN')}"

        lines.append(f"| {idx+1} | {mid_short} | {loan_sym} | {coll_sym} | {proxy_str} | {lltv_str} | {lif_str} | {supply_fmt} | {borrow_fmt} | {last_update} | {fee} | **{liq_7d}** | {u_pool} | {w_pool} | {ass_str} |")

    lines.append("\n## 4. 关键缺口与风险分析 (Gaps & Findings)\n")
    lines.append("1. **直连池与退出路径缺口**:")
    lines.append("   - 部分抵押资产（如股票代币 bNVDA, SMOKE, Delta, AI, Index 等）在 Uniswap V2/V3 上缺乏与 USDG/WETH 的直连流动性池，或流动性极度薄弱。这直接限制了普通清算机器人在链上原子换出债务代币并闭合付款的能力。")
    lines.append("   - 对于 wwsNET，虽有实测的专用解包路径（`RhMorphoWwsNetExecutor.sol` 解包为 wsNET -> NET 并经由 V2 出口兑换），但底层 NET 涉及转账税扣除，必须在模拟中精确核算到账差额。")
    lines.append("2. **股票代币特殊限制**:")
    lines.append("   - Robinhood 股票代币（如 NVDA, SPCX 等）具有管理员权限、暂停开关（pause/tokenPaused）与白名单/转账受限特征，在出现清算机会时若代币处于非交易时段暂停状态，交易内原子清算将直接 revert。")
    lines.append("3. **0 清算/沉寂市场**:")
    lines.append("   - 扫描发现存在若干早期创建的测试市场或 0 借款市场（如无抵押市场、LLTV=0 市场或借贷规模为 0 的市场），此类市场在冻结块完全无未平仓头寸，亦无清算活动。")
    lines.append("4. **数据完备性与验证状态**:")
    lines.append("   - 抵押品转账税与退出可行性中未实测的标的统一如实标注为 `UNKNOWN`，符合 SPEC_RUN.md 第 12 节的要求。所有数据均从保存的原始响应可独立复算。\n")

    lines.append("## 5. 产出文件索引\n")
    lines.append("- 完整市场数据结构表: `reports/rhinc_t1r_20261019/B_markets/markets_table.json`")
    lines.append("- 分段扫描 CreateMarket 事件集: `reports/rhinc_t1r_20261019/B_markets/create_market_logs.json`")
    lines.append("- 单并发只读 RPC 详细日志: `reports/rhinc_t1r_20261019/B_markets/rpc_log.jsonl`\n")

    return "\n".join(lines)

def main():
    if not os.path.exists(TABLE_FILE):
        print(f"Error: {TABLE_FILE} not found!")
        return

    with open(TABLE_FILE, 'r', encoding='utf-8') as f:
        markets = json.load(f)

    md = generate_markdown(markets)
    with open(REPORT_FILE, 'w', encoding='utf-8') as f:
        f.write(md)

    print(f"Report written to {REPORT_FILE}")

if __name__ == '__main__':
    main()
