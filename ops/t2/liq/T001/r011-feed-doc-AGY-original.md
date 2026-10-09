[DONE] R011A Robinhood Feed 文档调研报告 (BlockRazor vs EIRA)

### 1. 服务商对比表 (依据 2026-10 官方公开文档，无实测)
| 调研维度 | BlockRazor (Robinhood Sequencer Feed) | EIRA (Pulse gRPC / Nitro Feed) |
| :--- | :--- | :--- |
| **RH 适用性** | 支持 RH 节点/免节点 Feed，提供标准与 Ultra 版 | 专为 RH 构建，提供 Pulse 交易/日志流及 RPC |
| **接入方式** | WSS/WS (us-east-2.blockrazor.io/ws/[ultra/direct]/{authToken})；Node 版替换官方 Feed URL，Direct 免节点 | 明文 gRPC (pulse.eiranodes.dev:8443 无TLS, robin.pulse.v1.Pulse)；非 Nitro drop-in，接收结构化流 |
| **免费额度** | RH Feed 无公开免费额度 (UNKNOWN)；仅导航提及通用试用 | Pulse 仅 2 小时邀请试用；Eira Send HTTP 免费 2 rps (20k/日) |
| **付费报价** | 标准版 $80/stream/日或 $800/月；Ultra版 $200/日或 $2000/月 (USD) | Starter $250/月(无Pulse)；Pro $2,000/月(全功能)；Day $200/日；Week $900/周 (USDG) |
| **宣称延迟** | 宣称比官方快数毫秒，相对基准 0ms；Ultra 版微秒级网络优化 | 宣称 p99 0.35ms (11,674 笔中 82.7% 首发领先)；RECEIVED 阶段早于封块 |
| **连接限制** | 每购买 1 stream 额度限 1 个连接；多区域共享配额 | Pro/Pass 限 4 个 gRPC 流 (RECEIVED 仅限 1 个)、4 个 WS、RPC 200 req/s |
| **IP白名单** | 否，文档明确采用 URL authToken 鉴权；是否可选 IP 白名单 UNKNOWN | 是，强制绑定 1 个源 IP ("Source IPs: 1", "Access controlled by IP, without API keys") |
| **Primary URL** | docs.blockrazor.io/streams/node-stream/robinhood-chain/*, /get-started/pricing | eiranodes.dev/pricing, /docs/pulse, /docs/robinhood-nitro-feed, /docs/limits-and-errors |
| **证据来源** | docs.blockrazor.io__get-started__pricing.html 等 (见 manifest.json) | eiranodes.dev__pricing.html, eiranodes.dev__docs__pulse.html 等 (见 manifest.json) |

### 2. 核心证据与字段说明
- **BlockRazor**: Pricing 页面明细标注 RH 4 档 Feed 价格；接入指引标明通过 `/ws/{authToken}` 访问；FAQ 确认 1 stream = 1 connection；无 IP 白名单要求。
- **EIRA**: Limits 页面规范 2026-09-18 方案；Pulse 文档指定 `pulse.eiranodes.dev:8443` 与无 TLS；明确 "Access is controlled by IP" 且 Source IPs 限 1。
- **缺失与限定 (UNKNOWN)**: BlockRazor RH Feed 无明示免费配额；Provider 宣称延迟为各自文档宣称数据，本任务无建立连接实测。

### 3. 对当前禁 Feed 窗口的影响
- **状态评估**: 本次研究严格通过普通公开 HTTPS 抓取文档，未发起任何 Feed/WS/gRPC/RPC 握手或流量，无网络越界。
- **放行边界**: 当前处于禁 Feed 窗口期，本次结果仅供离线评估，尚无任何连接测量、流量放行或生产上线许可。
