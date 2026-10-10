# G-028 近30天新上线链/DEX竞争变化深度分析（Repair High修订版）
> 二级部分接受附注（一级22:12Z常设规则）：2369c7dd只接受已核实官方快照、短时流水诊断及COMPETITION_UNKNOWN；Ink候选矩阵SHA映射不符不合入。免费历史可用性NOT_TESTED，30日竞争与真实路线/净利UNKNOWN，状态证据待齐。未导入生成未经验证候选断言的采集pipeline；既有5 tests证据保留。
> 统计窗口：UTC 2026-09-10T21:45:04Z 至 2026-10-10T21:45:04Z。执行器：agy gemini-3.8-flash-high。

## 1. 候选资格与官方部署日期核查（严禁冒充新链）
- 与 G011/G020 对账排查 4 候选，恪守官方 mainnet 部署证据，listedAt/testnet 不冒主网上线：
  1. **Unichain (L2)**：Uniswap 官方宣布于 2024 年底，G024 现有 1h 数据仅为短时运行原件非上线证明，部署日 `DATE_UNKNOWN`，非合格近 30 天新链；
  2. **Ink 候选资格矩阵**：SHA映射不符，未接收该候选行；原件留在外置盘。
  3. **Powfi (DEX)**：Alephium 官方公告 2026-09-22 主网上线（在窗内），但属非 EVM；公告日期不等于独立部署/首事件时间，免费历史数据可用性 `NOT_TESTED`；
  4. **PancakeSwap X (DEX)**：DefiLlama listedAt 2026-09-30 仅为收录日，官方缺主网独立部署日证明，标 `DATE_UNKNOWN`。

## 2. 30 日新市场竞争变化结论
- **核心判定**：**COMPETITION_UNKNOWN（竞争变化未知）**。本交付未提供具备完整日内与最近历史对照数据的合格新链/DEX 样本，不编造 0 新项目，不强套老链。

## 3. 短时有界样本对照诊断（原 1h 数据，非 30 日变化）
- 3 独立窗口各≤1000 blocks、≤100 txs，签名者 from 与接收方 to 严格分离：
- **Unichain** [60913432..60916667]：早 7 笔(19:49-20:04Z, from Top1 71.4%, HHI 5510.2; to Top1 71.4%, HHI 5918.4; 首次观察 from 3); 中 13 笔(20:12-20:24Z, from Top1 7.7%, HHI 769.2; to Top1 38.5%, HHI 2544.4; 首次观察 from 13); 晚 6 笔(20:27-20:39Z, from Top1 33.3%, HHI 2222.2; to Top1 33.3%, HHI 2222.2; 首次观察 from 5)。
- **Ink** [58163251..58166634]：早 100 笔(19:47-20:03Z, from Top1 31.0%, HHI 1278.0; to Top1 31.0%, HHI 1422.0; 首次观察 from 32); 中 66 笔(20:07-20:24Z, from Top1 15.2%, HHI 840.2; to Top1 15.2%, HHI 863.2; 首次观察 from 19); 晚 84 笔(20:27-20:43Z, from Top1 35.7%, HHI 1734.7; to Top1 35.7%, HHI 1896.3; 首次观察 from 7)。
- **角色与路线纪律**：撤销 strict_closed_count 与闭环标签。Transfer 逐 token 净动仅为 diagnostic，无有序路线证明均属 `UNKNOWN_ROUTE`，无 route 不数 bot（`bot_count=UNKNOWN`）。首次观察地址（first_observed）不等于新进入者，样本不足不证明低竞争。

## 4. 同 to 失败交易有界覆盖与不可取原因
- 现有样本 receipts 覆盖中失败数均为 0（Uni 0/27, Ink 0/300）；
- 全量同 to 失败交易不可取原因：本任务未执行全窗同to区块扫描，覆盖率UNKNOWN；不能据此断言免费RPC不可用或必须全节点。

## 5. 官方 raw 样例与一手核验证据
- **样例 1 (Powfi 官方主网公告)**: URL `https://alephium.org/news/post/powfi-launches-on-mainnet-phase-two-aligned-economics-now-begins/`，快照 SHA256 `8f8d5a6a4978b372f557f917ddba468c30f6d309af906fd4c81d23a9410a05b4`；事实：官方主网上线公告标注 September 22, 2026；独立部署/首事件时间未核实。
- **样例 2 (Unichain 官方发布资料)**: URL `https://uniswap.org/blog/unichain`，快照 SHA256 `e2ae240a61ea21cc583a15688badd1ec568ad20ee8b5415c86c421e7e20ab829`；事实：Uniswap 官方宣布 Unichain L2，但无 30 天内主网部署证据。

## 6. G015 经济学评定与数据清单
- **经济学评定**：**证据待齐（不定档，NOT_STAGED）**。闭环未证，净利/infra 成本/门槛全部 UNKNOWN。
- **数据清单**：位于外置 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g028/repair-high-result/`，原件含 manifest.json、candidates_matrix.csv、short_horizon_summary.csv 及各链 cases.json/csv，原矩阵不作为已接收结果；接收矩阵见 ../tier1-accepted/。本次共消耗 4 HTTP（均走 shared flock 与 pre-request ledger，0 失败 0 429），0 RPC。
