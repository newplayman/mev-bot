# N011 六链成交量代理与公开执行定价交付报告

- **任务编号**: N011 (Six-chain volume proxy and public execution pricing)
- **授权时间**: 2026-10-09 20:27Z
- **执行时间**: 2026-10-09T20:35:51.286037+00:00
- **执行角色**: 单一工作者 (ONE agy flash-medium)，未派生子工作者或审查者
- **工作目录**: `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-nevm-n011-volume-cost` (分支: `nevm/n011-volume-cost`)
- **外部数据缓存路径**: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n011_20261009t202959z`
- **全线红线核查**:
  - 只读公共Web/API调研，无交易/签名/发交易代码/私钥/桥接/注册/生产/节点/路由器变更。
  - 无 git reset / force push / 分支篡改，未修改主库被跟踪的 N003 文件。
  - 严格遵守公共未认证 HTTP <=0.5rps 限速标准。

---

## 一、DefiLlama 90天每日 DEX 交易量爆发代理汇总表 (全6链)

| 链代码 | DefiLlama Slug / 确认身份 | 统计区间 (90完整UTC日) | 有效点数 / 缺失日 / 重复 | 中位数 (USD) | 90分位数 (USD) | 峰值 (USD) / 峰值日 | 峰值/中位数 (peak/median) | p90/中位数 (p90/median) | 代理属性 |
|---|---|---|---|---|---|---|---|---|---|
| **SOL** | `solana` / `Solana` | 2026-07-11 ~ 2026-10-08 | 90 / 0 / 0 | $1,981,793,559.82 | $3,045,124,982.27 | $3,776,897,028.70 (2026-08-22) | **1.9058** | **1.5366** | `proxy=true` |
| **SUI** | `sui` / `Sui` | 2026-07-11 ~ 2026-10-08 | 90 / 0 / 0 | $31,752,976.50 | $70,197,860.90 | $130,720,322.00 (2026-08-22) | **4.1168** | **2.2107** | `proxy=true` |
| **XRPL** | `xrpl` / `XRPL` | 2026-07-11 ~ 2026-10-08 | 90 / 0 / 0 | $4,557,405.00 | $11,519,256.60 | $39,829,083.00 (2026-08-21) | **8.7394** | **2.5276** | `proxy=true` |
| **STRK** | `starknet` / `Starknet` | 2026-07-11 ~ 2026-10-08 | 90 / 0 / 0 | $4,574,464.00 | $12,565,329.80 | $41,222,262.00 (2026-09-20) | **9.0114** | **2.7468** | `proxy=true` |
| **XLM** | `stellar` / `Stellar` | 2026-07-11 ~ 2026-10-08 | 90 / 0 / 0 | $1,247,839.50 | $4,370,602.90 | $8,696,607.00 (2026-09-28) | **6.9693** | **3.5025** | `proxy=true` |
| **SEI** | `sei` / `Sei` | 2026-07-11 ~ 2026-10-08 | 90 / 0 / 0 | $7,130,339.27 | $12,464,174.85 | $21,170,505.00 (2026-09-28) | **2.9691** | **1.7480** | `proxy=true` |

> **方法与口径说明**:
> 1. API规范：首选测试 `api.llama.fi/summary/dexs/<chain>` 返回 HTTP 400 指引转向 `/overview/dexs`；次选按指引获取 `api.llama.fi/overview/dexs/<chain>?dataType=dailyVolume` 提取 `totalDataChart`，完整抓取成功。
> 2. 统计周期：截止于抓取日前一日 23:59:59 UTC 的最新 90 个完整日（2026-07-11 至 2026-10-08），严格排除抓取当日未完成数据。
> 3. 分位数算法：采用标准线性插值（linear interpolation）。
> 4. 代理性质：用户最新 N011 范围明确将 DEX 成交量作为突发潜力代理（burst proxy），坚决不声称其代表实测套利利润。

---

## 二、六链公共免费配额与公开付费定价

| 链代码 | 公开免费 RPC & WS 配额限制 | 商业付费起始价 (USD/月) | 方案范围与服务商 | 单执行器免费层可行性评估 (桌面估算) |
|---|---|---|---|---|
| **SOL** | 官方RPC: 40 req/10s; Helius: 1M credits/天 (10 RPS); QuickNode: 10M/月 | **$49.00** | Helius Developer ($49, 100M credits/mo) 或 QuickNode Starter ($49) | **部分可行但存在极端竞争劣势**: 公共层无法抗衡Jito/专线竞争，仅适合长尾冷门监测 |
| **SUI** | 官方Fullnode/GraphQL (~10-20 RPS); Shinami: 3M req/月; Chainstack: 3M req/月 | **$49.00** | Chainstack Growth ($49, 20M req/mo, 多链共享) 或 Shinami Starter ($99) | **可行**: 官方GraphQL与第三方免费额度能覆盖日均数千至数万次低占空比长尾调用 |
| **XRPL** | Ripple官方 `s2.ripple.com` & XRPL Cluster: 免费公开, 支持WS流式推送 | **$49.00** | QuickNode Starter ($49, 20M credits, 专属稳定节点与WS) | **完全可行**: 官方与公用WS集群长连接零费用且稳定，维持长尾账本监听边际成本为0 |
| **STRK** | Cartridge免费节点; Blast API: 12M credits/月 (25 RPS); Infura: 3M req/月 | **$49.00** | Chainstack Growth ($49) 或 Blast API Developer ($50, 40M credits) | **完全可行**: Blast 12M免费配额充裕覆盖每月1-3M低占空比事件监听 |
| **XLM** | SDF Horizon: 免费公开 (~1 RPS, 原生SSE流推送); Soroban RPC: 免费 ~10 RPS | **$49.00** | QuickNode Starter ($49, 20M credits); Blockdaemon为企业级定制(UNKNOWN) | **完全可行**: 原生Horizon SSE流式推送账本/交易，零HTTP轮询开销，长尾待命成本为0 |
| **SEI** | Sei官方EVM RPC/WS: 免费公开 (~15-30 RPS); Chainstack: 3M req/月 | **$49.00** | Chainstack Growth ($49, 20M req/mo, 多链共享) 或 QuickNode Starter ($49) | **完全可行**: 官方EVM WS支持newHeads订阅，低占空比长尾过滤完全在免费限速内 |

> **多链共享方案说明**:
> 共享提供商（如 Chainstack Growth $49/mo 或 QuickNode $49/mo）单次订阅即可跨链使用，6条链分摊成本仅约 **$8.17/月/链**，绝非 6 个独立累加方案 ($294/mo)。

---

## 三、N003 三列建议指标与三档分类

| 链代码 | 我方可达净利 (USD/天) | 同期覆盖比 (coverage_ratio) | 保本净利需求 (USD/天) | 突发代理倍率 (peak/median & p90/median) | 提议三档分类 | 分类判定依据与敏感性状态 |
|---|---|---|---|---|---|---|
| **SOL** | UNKNOWN | **UNKNOWN** | 免费: $0.00 / 共享: $0.27 / 独占: $1.63 | 1.9058 / 1.5366 | **低成本待命** | 中位成交量近20亿美元，流动性充沛；但竞争处于专线/Jito垄断，不可盲目推进；基于零成本/低成本长尾待命可行，提议低成本待命 |
| **SUI** | UNKNOWN | **UNKNOWN** | 免费: $0.00 / 共享: $0.27 / 独占: $1.63 | 4.1168 / 2.2107 | **低成本待命** | 中位成交量3175万美元，峰谷比达4.12x，脉冲明显；免费层维护可行，候选闭环未验收，提议低成本待命 |
| **XRPL** | UNKNOWN | **UNKNOWN** | 免费: $0.00 / 共享: $0.27 / 独占: $1.63 | 8.7394 / 2.5276 | **低成本待命** | 官方公用WS零成本维护；DEX成交量爆发比达8.74x；虽检测器输出0，但取消自动关闭，保留长尾待命价值 |
| **STRK** | UNKNOWN | **UNKNOWN** | 免费: $0.00 / 共享: $0.27 / 独占: $1.63 | 9.0114 / 2.7468 | **低成本待命** | 突发倍率高达9.01x(居首)，免费配额充裕覆盖；候选收益尚未完全验收闭环，提议低成本待命 |
| **XLM** | UNKNOWN | **UNKNOWN** | 免费: $0.00 / 共享: $0.27 / 独占: $1.63 | 6.9693 / 3.5025 | **低成本待命** | 原生Horizon SSE流零成本运行；突发倍率近7倍；保本门槛极低，不因绝对规模较小直接放弃 |
| **SEI** | UNKNOWN | **UNKNOWN** | 免费: $0.00 / 共享: $0.27 / 独占: $1.63 | 2.9691 / 1.7480 | **低成本待命** | 官方EVM WS免费支持；中位713万美元，突发倍率2.97x；出块快且竞争劣势大，但零边际成本待命可行 |

> **覆盖比口径与退化声明**:
> 覆盖比公式为 `可达日净利 * 30 / 月执行设施费`。因 N003/N010 裁决本方可达净利仍为 `UNKNOWN`（不以在位者利润或候选上界充数），覆盖比数学上仍为 `UNKNOWN`；若按免费层设施费为0计算，分母为0且分子未证，属于数学退化（`DEGENERATE`），严禁虚构无穷大。

---

## 四、原始证据与3样本独立重算验证

- **样本1 (SOL)**:
  - 原始JSON SHA256: `dc1f92ed3b0673e233dbd7976b2c3b2a44cf3ae0edee20ea6a7aec01f6c087c6`
  - 压缩gz SHA256: `c50c7d9831f7d37a917c8f46d22be8bf9f2b05a3fa33240eff75c05ffbee7015`
  - 数组重算: count=90, median=1981793559.82, peak=3776897028.70, peak/median=1.9058 -> **验证通过 (MATCH)**
- **样本2 (XRPL)**:
  - 原始JSON SHA256: `3d312ac2ac57cc175ea30a6f91d99c914f08035126caf2303df4adc936f99606`
  - 压缩gz SHA256: `671d1df844f05b50cb2132368dd05e91a7a2e948e1a5bad62ac651ea49d775a4`
  - 数组重算: count=90, median=4557405.00, peak=39829083.00, peak/median=8.7394 -> **验证通过 (MATCH)**
- **样本3 (STRK)**:
  - 原始JSON SHA256: `589e3fd56955672249b696fe3995d91e2332abed3d30492fcaabbc26efc53c36`
  - 压缩gz SHA256: `8765db630c2395b031ea0354431b6737a18e315ad4fbe1aea553804c1b724652`
  - 数组重算: count=90, median=4574464.00, peak=41222262.00, peak/median=9.0114 -> **验证通过 (MATCH)**
- 全部六链数组重算日志记录于: `/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n011_20261009t202959z/verify_checks.log`

---

## 五、Git提交与环境状态

- **工作树提交**: `d1cf6d81342341ca3a16bd9fa7a5c12baf40af18`
- **提交信息**: `docs(nevm): add N011 six-chain volume proxy and public execution pricing research`
- **工作树状态**: Clean (`nothing to commit, working tree clean`)
- **主库状态**: 未修改主库任何被跟踪文件。

交付完毕。

