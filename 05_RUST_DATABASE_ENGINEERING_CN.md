# Rust + 数据库技术开发规范 v1.1

## 1. 范围

本规范是对v1.0的显式技术扩展。新代码独立于旧LP项目，不迁移旧数据库、不改运行服务。第一阶段单主机、一个RPC预算协调器、一个权威状态分支、只读网页。是否允许正式采集取决于完整验收，不由Demo能运行决定。

## 2. 栈与依赖

| 层 | 选择 | 约束 |
|---|---|---|
| 主语言 | Rust 2024 | bootstrap使用stable；实际构建后固定rustc/lock；不是不断追最新 |
| 异步 | Tokio | IO与CPU线程分离；所有channel有上限；signal驱动关闭 |
| RPC | reqwest + rustls | 复用Client为最终实现目标；骨架低频预检先使用简单Client；只读类型化请求 |
| EVM金额 | ruint U256 | onchain原始量与bytes分开；JSON十进制字符串；价格显示可用decimal |
| HTTP | Axum | GET-only；无通用RPC代理、钱包API或控制台任意URL |
| 数据 | SQLx + SQLite WAL | 单writer、本地SSD、FULL同步保护预算账；大块证据放文件 |
| 原始证据目标 | NDJSON.zst + hash | 程序崩溃不改已封存文件；骨架仅接口/SQL，不假装实现归档 |
| 离线分析目标 | Parquet/DuckDB可选 | 不引入常驻服务；骨架尚无Parquet exporter |
| 前端 | 本地HTML/CSS/原生JS | 无CDN/外部字体；无前端RPC调用；演示与真实严格分离 |

Cargo.toml 选择的版本是代码 API 基线。当前本地开发环境已通过 bootstrap_build.sh 完成工具链固定（pinned rustc 1.98.1），生成并锁定了完整的 Cargo.lock。本地离线引擎已编译测试，49 项单元与集成测试全部通过。但正式市场采集/真实 Nitro/真实四品牌/168h 均未运行或未实现，绝不能表述为 FULL_IMPLEMENTATION。

## 3. 文件和进程

```text
/opt/rh-ats/                  # 新项目根，不覆盖旧lpbot
  bin/ats
  config/                    # 不含密钥
  data/preflight/            # 链身份预检，与正式市场库分离
  data/demo/                 # 合成演示专用
  data/runs/<run_id>/         # 未来正式运行目录
    control.sqlite           # quota跨run可另持久化在account-store/
    evidence/
    raw/
    checkpoints/
    reports/
  account-store/             # 账期配额持久化，不随run删除
```

正式系统的配额账本必须独立于run数据清理。骨架的同一路径/同一period可证明重启不归零，但防止运维复制多数据库/切换新period规避配额，还需单coordinator和部署锁；不得认作分布式配额系统已完成。

正式collector与分析worker进程隔离：collector持续采集和权威写入；worker读取immutable checkpoint与文件。面板只读聚合快照。第一版无需Redis/PostgreSQL。

## 4. 数据库规范

真实DDL见`rust/migrations/0001_initial.sql`。包括quota_accounts、rpc_attempts、runs、providers、state_anchors、episodes、curve_points、capital_events、evidence_files、audit_events、dashboard_snapshots。骨架目前只调用quota/rpc_attempts/dashboard表；其他是目标schema，不是已产生数据。

- 所有金额以TEXT原始整数保存，Rust层U256校验；SQL不得`SUM(CAST(amount AS REAL))`计算收益。
- 时间：wall UTC用于审计，boot_id+monotonic ns用于同机延迟。骨架Knowledge的ms是纯函数测试用单位，不足以宣称50ms采集精度。
- 锚点用chainId+blockHash+完整前缀，不能只用blockNumber。
- quota单位使用整型millionths；`spent<=cap`由SQL约束和条件UPDATE双重控制。失败调用保持已预留直到对账。
- 并发预留+请求记录同事务。正式实现还需持久化限流滑窗、待处理订阅预留、外部账单差额、账户周期授权变更。
- `live_pnl IS NULL`为只读探测器硬约束；真实交易程序不得复用该库伪造已获利。
- schema migration只前进，禁止drop旧证据、无确认重置配额或自动清理旧任务。

SQLite WAL要求本地磁盘和单writer。官方2026年WAL-reset修复门禁见S26；正式入口必须查询链接库版本，而不是只读取系统命令版本。本包SQLx依赖是否最终链接已修复SQLite仍需在目标主机验证。

## 5. 编码规则

1. crate禁止unsafe；库函数不用panic/unwrap。测试fixture允许unwrap。模块失败必须带稳定reason code；不能用`unwrap_or(0)`填未知经济量。
2. 金额计算checked_add/sub/mul、显式舍入；不同TokenId/工作币不能隐式相加。Float只用于仪表显示，不能决定是否盈利。
3. 外部输入视为不可信：schema、正文/帧/解压限制、超时、嵌套深度、UTF-8/十六进制校验。token metadata不进入命令行/HTML。
4. 只有transport可构造网络Client；adapter纯计算或调用受控RPC接口。HTTP redirect默认拒绝，端点host白名单，URL与错误body不写日志。
5. 每请求关联request_id、evidence_id、quota_id、pricing版本和anchor；保存metadata先于发送。
6. 缓存key包含完整调用上下文；核验走独立故障域并绕开共享cache；latest不能成为永久cache。
7. source文档不能直接产生runtime能力VERIFIED；必须小额实际探针。
8. 配置变更创建segment；研究范围、随机种子、大小网格、阈值冻结。不通过多次试错挑最赚钱一段汇总。
9. 不实现签名/广播，无私钥字段，无live feature；不能因“shadow成功”自动升级交易。

## 6. CLI已提供与待实现

| 命令 | 当前骨架 |
|---|---|
| `ats check-config --config config/demo.toml` | 源码已提供；离线验证安全字段/分组 |
| `ats demo --config config/demo.toml` | 源码已提供；mock RPC/cache/独立源示例、demo库；无网络 |
| `ats serve --config config/demo.toml` | 源码已提供；localhost只读网页，GET快照 |
| `ats preflight --config config/providers.example.toml --allow-network` | 仅链身份，小额、有双开关；不证明其他能力 |
| `ats collect / replay / registry` | 显式UNSUPPORTED，非零退出 |
| 7日市场报告/完整验收命令 | 待实现，不能从Demo导出市场报告 |

真实预检需要用户本机配置环境变量、设置enabled、确认合法端点host、network_authorized=true及CLI开关。所有真实provider默认disabled；不在本包生成真实key。

## 7. 本地上手

```bash
# 在解压后的项目根，先检查规格与代码，不需要API key。
python3 tools/validate_package.py
bash scripts/bootstrap_build.sh
bash scripts/run_demo.sh
# 浏览器访问 http://127.0.0.1:8787
```

bootstrap会联网下载Rust依赖，这是构建动作，不是访问RH/RPC。锁文件首次生成后必须审查并固定，正式流程使用`--locked`。本包没有自动安装全局Rust、修改系统代理或连接私有服务器的脚本。

## 8. 测试与性能门槛

Rust测试在`rust/tests/contracts.rs`，覆盖安全白名单、同账户持久配额、缓存核验旁路、状态/时钟、整数、资金锁定、未知adapter、SQLite版本门禁。**这些测试在交付环境未执行。** Python离线校验测试文件结构、SQL约束和预算算式，不能代替cargo。

目标机进一步测试：合法Provider的429/重试、WS回填、水位、重组、磁盘满、对账、时间漂移、全路径模拟；全部是正式采集前门禁。关键本地处理p99目标10ms只是仪器门槛，不代表链或网络有此精度。存储写入速率与吞吐目标必须来自P0测得数据，不承诺4核能跑全链。

推荐主机4核/8–16GB/100GB以上本地SSD；较广回放8核/16–32GB/200–500GB。无GPU/完整RH节点要求。Mac可做开发与Demo，七日主要观测应在成都目标机；准确支持情况由构建和预检确认。
