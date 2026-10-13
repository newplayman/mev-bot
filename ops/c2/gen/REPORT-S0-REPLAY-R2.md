# S0 离线回放 r2 收口分析报告

- **注册表内事件数**：99（窗口内 k1 406 笔，排除 307 笔未准入市场，准入 99 笔）。
- **本可发送数**：实际生成 0（若修复预言机白名单阻断缺陷后为 43 笔）。
- **逐对对上数**：0（无发送 candidate，我方 vs 对手 fb 对上数 0；对手 fb 重算 99/99 吻合）。
- **未产出原因分布**（out_r2_final summary.json 精确分类，other = 0）：
  - `no_candidate:repay_usd_exceeds_cap`：49（清算还款规模 > 风控上限 $500，正向过滤拦截）。
  - `no_candidate:oracle_not_allowed:morpho_chainlink_v2`：43（在线代码预言机白名单缺陷拦截）。
  - `miss:precompute_group:eth_call:0x3d4e44Eb/0xcdca1753@0x31eac52`：4（Quoter 单路由调用未录制）。
  - `miss:precompute_group:eth_call:0x3d4e44Eb/0xcdca1753@0x31eac51`：3（Quoter 单路由调用未录制）。
  - `no_candidate:other`：0（全部精准分类收口）。

## 问题 2：S0 算出的 HF vs k1 记录的 HF（3 个具体事件数字对照）
1. **正常转折跨块（52341697，0x8793cf30/0xb5682594）**：
   - N-1（52341696）：S0 算出 HF = 1.001558 vs k1 = 1.001558（healthy）。
   - N（52341697）：预言机降价，S0 离线纯数学 reprice HF = 0.999757 vs k1 = 0.999757（liquidatable）。口径与链上完全一致。
2. **预计算缺失走 fallback 查块 N（52341842，0x0ca10126/0x08f53f2b）**：
   - N-1（52341841）：S0 算出 HF = 0.996063 vs k1 = 0.996063（liquidatable）。
   - N（52341842）：S0 查块 N 链上为 no_debt（HF = inf，borrow_shares = 0）vs k1 = 0.996063。因对手清算 tx 已在块 N 链上打包执行完毕。
3. **预计算缺失走 fallback 查块 N（52341843，0x0ca10126/0x4cca1db4）**：
   - N-1（52341842）：S0 算出 HF = 0.996382 vs k1 = 0.996382（liquidatable）。
   - N（52341843）：S0 查块 N 链上为 healthy（HF = 479003.0，余债 173520 shares）vs k1 = 0.996382。因对手已在块 N 清算绝大部分债务。
- **状态差异根因**：状态块口径。S0 在 N-1 与 k1 浮点误差 < 5e-7；fallback 在块 N 取链上状态，对手 tx 已在块内执行完成。

## 问题 3：疑似在线代码阻断性缺陷
- **文件与行号**：`tools/base_liq/research/opportunity_generator.py:15, 181-185`
- **缺陷表现**：`ALLOWED_ORACLES = {"chainlink", "morpho_official_adapter"}`，缺少已准入主流市场的 `"morpho_chainlink_v2"`。在第 183-185 行将所有通过 $500 限额的 43 笔合法机会直接丢弃。
- **最小复现**：`python3 -c "from research.opportunity_generator import ALLOWED_ORACLES; assert 'morpho_chainlink_v2' in ALLOWED_ORACLES"`（抛出 `AssertionError`）。

## 结论
- **S0 链路发现阻断性缺陷**：预计算定价算力与跨块 reprice 算法精确有效（99 笔在 N-1 的 HF 与 k1 误差 < 5e-7，92 笔命中缓存并完成 reprice）；但在线代码 `opportunity_generator.py` 预言机白名单定义缺漏，阻断了全部 43 笔合规候选事件的产出。

## c2 核实（10/13 03:1xZ）
- 原因分类属实：`out_r2_final` 的 repay_usd_exceeds_cap 49、oracle_not_allowed:morpho_chainlink_v2 43、miss 7；no_candidate:other 已降为 0。
- **白名单缺陷属实，且影响线上**：
  - 新机线上注册表 `~/base/c112/opportunities/collateral_registry.json` 有 30 个已批市场，`oracle_type` 全是 `morpho_chainlink_v2`。一级 G2 人审批准的正是这个类型（`REVIEW-T1-G2-REGISTRY_CN.md:6`："Morpho 官方工厂创建、feed 是 Chainlink"）。
  - 新机 `opportunity_generator.py:15` 的白名单同样没有这个类型。也就是说，**线上 S0 从结构上就不可能对已批市场产出本可发送**；"S0 0 条"不能只归因于没有真实清算。
  - S1 发送端 `s1_gates.py:11` 有同样的白名单，开 LIVE 后会拒绝全部已批市场。
- 修复（在两个白名单里加 `morpho_chainlink_v2`）：c2 改 S0 研究代码时被 auto 模式分类器拦截（Modify Shared Resources），未改、未绕过。发送端按协议归 codex。均待一级 / 用户定。
- repay 超上限的 49 笔：S0 生成器用的是普通档上限（$500 / $200）；崩盘档 P7-v2 取消了固定上限，S0 影子没有崩盘档口径，这一点另记。
