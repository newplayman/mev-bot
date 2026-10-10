# 三级协议（liq 线，2026-10-09 起）

## 角色
- 一级：Claude 主脑（会话 onchain-arbitrage-research）。只写规格、做裁决和最终验收。周额度紧张，**汇报请简短**。
- 二级：`t2-liq`（codex gpt-6.1-sol medium）。负责拆任务、按难度选三级执行器、抽查、合并到本线分支、写 REPORT。**二级不亲自写代码，不跑全量测试**，只做抽查。
- 三级执行器（由二级逐任务评估后选择，并在 TASKS.md 记录理由）：
  - 有边界的编码、测试和数据脚本：优先 agy `gemini-3.8-flash-medium`（`~/.local/bin/agy-task <worktree> <abs spec> <abs log>`，spec 开头写 "unattended, do not ask Proceed"）。
  - 合约安全、资金路径、复杂并发：codex 子代理 `gpt-6-luna`，思考深度 medium 或 high，按难度选。
  - 同一任务失败 2 次才升级；不得直接使用 sol 子代理，除非一级批准。

## 文件即通信（`ops/t2/liq/`）
- `INBOX.md`：一级下达的指令，按 T-xxx 编号。二级只执行最新裁决，过期的排队消息一律忽略。
- `TASKS.md`：每个子任务一行，列出执行器、分支、状态和升级证据。
- `REPORT-T0xx.md`：每个任务一份。≤40 行，包含结论、证据路径、未决风险。
- 完成或阻塞时运行 `t2-notify` 发告警（工具自带）。

## 工作树与分支
- 本线分支：`claude/onchain-arbitrage-research-b5afe3`，所在工作树就是本仓库。子任务用独立分支和独立工作树：`liq/<task>`，工作树放在 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-<task>`。验收后由二级合入本线分支。
- 编译共享一个目录：`CARGO_TARGET_DIR=/Volumes/My Passport/Local-Migrations/cargo-target-liq`（需显式 export）。Foundry 的 out 和 cache 放在各自工作树里。

## 权限矩阵（硬线）
| 动作 | 谁可以做 |
|---|---|
| 写合约、写机器人代码、单元测试、fork 测试、零发送彩排 | 三级执行，二级验收 |
| 读取、复制或打印任何私钥或助记词 | **任何人都不得**。代码只接受“密钥文件路径”参数；下述探针授权仅允许已审 runner 在运行时按指定路径加载，不得人工读取、打印或复制 |
| 部署合约、向主网广播交易、给钱包充值 | **只有用户**，使用一级审过的命令；仅下述用户明确授权的探针零值自转账例外 |
| Ohio 探针钱包真钱测试（用户本会话授权，2026-10-09） | **t2-liq 及其三级执行器可自主执行，无需用户逐次运行**；仅限下述范围与条件 |
| 连接 RH 官方 sequencer feed | 用户 R028/R029/R032 已授权本线；全机器同时仅 1 条连接，R028 runner 可持有唯一连接，统一 `/home/ubuntu/ohio_research/liq-feed.lock`（flock）与阶段 2 互斥；无法排除已有连接即不新连，4xx 即停 |
| 登录 Ohio 机 3.18.104.246 | 只读检查和部署机器人文件可以；可执行下述已授权探针测试；启动其他实盘进程仍只能由用户执行 |

### Ohio 探针授权范围（用户 2026-10-09）

- 执行主体：t2-liq 及其三级执行器；地点仅 Ohio 机。
- 唯一探针 EOA：`0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A`。
- 唯一私钥文件引用：`/home/ubuntu/rh/secrets/probe_key`，只允许 runner 按路径加载；不得读取、打印或复制私钥。严禁使用 `live_key` 或其他任何钱包。
- 交易类型仅限**零值自转账**，用途仅发送延迟与全链路延迟测试。
- 限额：每日 gas ≤ **$1**；截至 **2026-10-16** 合计 gas ≤ **$3**。运行与收尾须核对费用，遵守两项限额。
- 每次运行前必须**预飞 PASS**；只能运行一级审过的 runner 版本，其 **SHA256 写入当次 REPORT**。
- 出现 **UNKNOWN 即停，不重试、不释放 nonce**；journal 必须保留。
- 每次运行后必须对账，并通过 **t2-notify** 报告。
- 本授权不涵盖合约交互、转出资金、改动钱包或实盘引擎；超出以上范围仍须用户另行批准。其他安全硬线继续适用。

## 资源
- RH HTTP RPC：按 R-004 使用轮询池 `tools/onchain_research/rh_rpc_pool.json`，每个端点按实测限额运行，遇 429 退避并轮换；Alchemy 免费 key 只作兜底。
- 只读影子预测器 PID 24301 在跑（`/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/shadow/`），不要停它，数据可以读。

## 研究与验收纪律
- 数字必须来自数据或测试输出，不知道就写 UNKNOWN。声称"通过"必须贴命令和输出。
- 防伪造：agy 曾伪造模拟回执和 gas 数据。二级对每份 agy 交付都要抽查原始输出。

## 上下文与计费纪律（一级 2026-10-09）
- 二级会话的上下文长度一旦超过约 200K tokens（或 codex 显示上下文已用 ≥60%），先写 `HANDOFF_<UTC>.md` 并 t2-notify `[ROTATE]`，等用户重启会话后接手。原因：据第三方资料，gpt-6.1-sol 单次请求输入超过约 272K 时，整次按溢价计费；该资料未经官方核实。
- 三级任务一律使用新的子代理或新的 agy 进程，交给它的 spec 要自包含、只给相关片段，不要把二级的长上下文传下去。
- 一个会话只负责一条研究线；短期、有边界的分支题目，优先开新的三级执行器，而不是堆进二级会话。
