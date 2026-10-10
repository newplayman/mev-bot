# N015-KADENA 交付文档

## 1. 任务概述
本任务执行 Kadena (KDA) Chainweb / Pact 生态的只读链上与协议普查，恪守硬线只读约束，不使用任何私钥、签名、交易发送、付费 API 或 Alchemy 密钥。

- **工作区路径**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n015-kadena`
- **独立分支**: `nevm/n015-kadena`
- **唯一缓存路径**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/KADENA/20261010T221355Z-quota-resume-high`
- **缓存占用**: 8 项 HTTP 完整探测落盘，约 250 KB，远低于 <=2GB 外置盘限制。

## 2. 官方协议状态与公共端点核查
通过对官方渠道及代码库的第一性原理核实，确认以下关键事实：
1. **官方实体运营终止**: Kadena LLC 于 2025 年 10 月 21 日正式停止商业运营（官方网站 `https://kadena.io` 公告及官方 X 声明）。
2. **官方主网永久停止出块**: 依据核心代码仓库 `kadena-io/chainweb-node` 归档版本 2.32.0 (commit `d82d11d6`, CHANGELOG.md)，Kadena Mainnet 于 **2025-11-15T23:26:15Z** 永久停止出块，全网最终 Cut 高度为 `127147019`（20 条链高度在 6357349 - 6357352）。
3. **官方免 Key 公开节点与端点全面下线**: PR #2282 移除了所有内置 bootstrap 节点；经 Cloudflare DoH 实测，`api.chainweb.com`、`explorer.chainweb.com`、`us-e1.chainweb.com` 均返回 DNS `NXDOMAIN`，在线免 key API 可得性为 0/5。
4. **社区前端现状**: `balance.chainweb.com` 与 `wallet.ecko.finance` 仅为静态托管前端，内部依赖已失效的官方域名，无法获取在线历史与实时数据。

## 3. 数据落盘与 Manifest 审计
所有网络探测请求的完整 raw bytes、SHA256、UTC 时间戳、HTTP 方法、状态码与延迟均落盘至唯一缓存目录：
- Manifest 文件: `manifest.json`
- Manifest SHA256: `5185f247dff84b36de73c2e4e0498e3b425e7d84248a51f3d7b0642713bc1e8e`
- 探测端点数量: 8 个独立端点，严格遵从 <=0.5rps 未知速率限制。

## 4. Pact 严格循环判定规则
分类器由判据变量动态驱动，禁止硬编码固定结论：
- 状态要求: 交易状态为 `success`。
- 资产闭环: 同一 signer/owner 在同一笔原子交易内对资产 A gross out > 0 且 gross in > 0，且净收益 gross in - gross out > 0。
- DEX 执行: 包含 >= 2 次实际 DEX pool swap 事件（如 `kaddex.exchange.SWAP`），并具备池流动证明。
- 残余控制: 所有中间非 A 资产的净差额严格满足 `|net| <= 1e-6` raw dust。
- 排除规则: 跨链异步转账（`pact.X_YIELD` / `pact.X_RESUME`）、单向兑换、LP 增减等不冒充循环。

## 5. 判据退化说明与裁决建议
- 由于 Kadena 主网停止产块且官方节点全面下线，在线冻结窗口出块数为 0，严格循环证明数为 0 笔。
- 样本分母为 0 触发 **`DEGENERATE`** 退化判定，并在 `RESULT.json` 中标明 `strict_empty_set_degenerate = true`，排除出总裁决。
- 空检测集（n=0）绝不可外推为全网总体 0，亦不构成有效上限。
- 所有会计指标（gross_profit_usd、gas_cost_usd、net_profit_usd、设施覆盖比）均保持 **`UNKNOWN`**。
- 裁决建议: **`待一级裁决`**（研究建议：低成本待命）。

## 6. 候选样本与排除断言 (>=3 笔真实/典型用例)
1. `synth-kda-swap-unidirectional-001` (单向兑换)
   - Sender: `k:4a2f8b...`，coin gross out 100.0，swap 次数 1。
   - 排除断言: `INSUFFICIENT_DEX_SWAPS` (observed=1, required>=2)。
2. `synth-kda-xchain-transfer-002` (跨链异步转账)
   - Sender: `k:8f1e2d...`，调用 `pact.X_YIELD` 发起跨链步骤。
   - 排除断言: `CROSS_CHAIN_ASYNC_EXCLUDED` (cross_chain_steps=1)。
3. `synth-kda-two-hop-arb-003` (标准两跳闭环套利)
   - Sender: `k:111122...`，coin gross out 200.0，gross in 208.5，净利 +8.5 coin，中间资产 kapybara 净残余 0.0，swap 次数 2。
   - 判定断言: `STRICT_CYCLE_PROVEN` (满足双向可翻转测试)。

## 7. 测试实跑命令与输出
测试套件与普查命令：
```bash
python3 tools/onchain_research/n015_kadena_census.py
python3 tools/onchain_research/n015_kadena_test.py
```
实跑输出：
```
......
----------------------------------------------------------------------
Ran 6 tests in 0.000s

OK
```
