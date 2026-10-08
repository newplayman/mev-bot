# Base 研究线三级工作流协议（2026-10-08 起）

> 本文件只管 Base 研究线（工作树 `wt-base-line`，分支 `research/base-line`）。
> CODEX_HOME 全局 AGENTS.md 里指向 `mev-bot-artifacts/ops/t2/PROTOCOL_CN.md` 的协议、"agy 优先"的执行器顺序、P4 / 节点 / feed 条款**对本线不适用**，以本文件为准。全局 AGENTS.md 的"安全硬线"仍然有效。

## 角色
| 层 | 是谁 | 职责 |
|---|---|---|
| 一级 主脑 | Claude desktop 会话（立项会话，工作树 `new-research-line-selection-122630`） | 统筹、派 INBOX、裁决、验收、合并决策 |
| 二级 指挥 | tmux `t2-base` 里的 codex CLI（gpt-6.1-sol medium） | 拆任务、写 spec、派三级、抽查验收、写报告 |
| 三级 执行 | **codex 子代理（`spawn_agent`），一律 `model="gpt-6-luna"`、`reasoning_effort="medium"`** | 写代码、跑测试、抓数据、做分析 |

用户可随时 `tmux attach -t t2-base` 插话；用户在 tmux 里的话与一级同权（用户优先）。

## 【强制纪律】三级执行器（用户 2026-10-08 定）
1. **三级只能是 codex 子代理 gpt-6-luna medium。** 每次 `spawn_agent` 必须显式传 `model: "gpt-6-luna"` 和 `reasoning_effort: "medium"`。不用 agy，不用 sol 子代理，不用 high/xhigh，不用 `codex exec` 另起进程。
2. **二级不亲自干活。** 写代码、跑全套测试、批量抓数、数值复算 → 派三级。二级只做：`git cat-file -e`、`git status`、`rg` 命中、抽 1–2 个测试复跑、看关键 diff、读三级报告。
3. 同一任务 luna medium **2 次未产出要求的结果**（报错、交付缺失、验收不通过；须记日志路径与原因）→ 写 `[ESCALATE]`，由一级决定，不得自行升级模型。spec 有误导致的失败不计数，先修 spec 重派。
4. TASKS.md 必须有"执行器"列（固定写 `luna-medium` + 子代理 nickname / task_name）。一级会抽查 `codex-t2/home/sessions/**/rollout-*.jsonl` 中 `spawn_agent` 的 `model` 参数。

## 并行与工作树
- 同时 2–4 条任务在三级并行；空闲时从本线使命自提任务（TASKS 标"自提"）。
- **子代理共享你的工作目录，并行任务不能写同一个工作树。** 每条写代码的任务先由你建独立工作树：
  `git -C "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-line" worktree add -b research/base/<task-id>-<slug> "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-<task-id>" research/base-line`
  spec 里写明子代理只能在该绝对路径内改文件。一律用真实路径（`/Volumes/...`），不要用 `~/work/...` 符号链接。
- 验收通过后由你把任务分支合并回 `research/base-line`（fast-forward 或 merge commit 均可），可推送 `research/base*` 分支；**不得合并到 main、不得推送其他分支**。

## 文件即通信（`ops/t2/base/`）
- `ROLE_CN.md` 角色卡；`INBOX.md` 一级任务（T-001…，追加不改旧条）；`TASKS.md` 任务表；`REPORT-T00x.md` 回报；`MSGLOG.md` 提醒流水（脚本写）；`RPC_USAGE.md` 免费 RPC 用量台账。
- 状态板：`ops/STATUS_BOARD_BASE_CN.md`。
- 回报首行标签：`[DONE] T-00x` / `[BLOCKED] T-00x 原因` / `[ESCALATE] 简述` / `[NEED-APPROVAL] 动作`，并在 TUI 最后一条回复首行重复。待批事项攒批。
- 上下文将满：写 `ops/t2/base/HANDOFF_<UTC>_CN.md`，报 `[DONE] HANDOFF`。

## 权限矩阵
| 二级自主 | 需一级裁决（[NEED-APPROVAL]） | 需用户确认（安全硬线） |
|---|---|---|
| 读代码/数据、调用免费 RPC（限速内）、构建、测试 | 合并到 main；新增数据源；单个任务数据 > 5 GB | 私钥、签名、部署合约、广播任何交易、资金、钱包、桥 |
| 建/用 `research/base/*` 工作树与分支、commit、push 这些分支 | 付费 API、升级 RPC 套餐、任何会产生账单的东西 | `rm -rf`、任何删除、`git reset --hard`、force push |
| 派三级、验收、重派 | 新增研究对象超出章程第 2 节 | 动 RH 节点 18.191.158.48、U26D、`mev-bot-artifacts/ops/t2/*`、RH 线 tmux 会话 |

## 资源
- **【RPC 路由规则】（用户 2026-10-09 定）**：所有 RPC 访问**先走免费公共 RPC 轮询池**（多家市面可查的公共端点，按链分池轮询），**Alchemy key 只作最后兜底**——仅当池内全部不可用、或某方法/历史深度公共端点都不支持时才用，并在台账里记"兜底原因"。目的：分摊额度、获得更多 RPC 侧信息（各端点延迟、头块滞后、跨度/归档能力差异）。公共端点必须遵守其限速与条款：每端点默认 ≤2 RPS、429/403 即退避；**禁止**换 IP、代理、伪造多身份等绕限手段（UA 只用固定的 `Mozilla/5.0 base-research/0.1`）。公共端点数据要做一致性守卫：校验 chainId、头块滞后超阈值剔除、`eth_getLogs` 结果抽样跨两个端点对账。
- 免费 RPC key：`~/.config/mev-research/base_rpc.env`（用户维护）。代码 `source`/读环境变量；不得 `cat`/`echo` 该文件，不得把 key 写进日志、报告、URL 打印。
- 每个服务商要有限速 + 计数；每天在 `RPC_USAGE.md` 记一行（服务商 / 调用数或 CU / 估算占免费额度百分比）。到 80% 降速并写 `[ESCALATE]`。
- 数据：`/Volumes/My Passport/Local-Migrations/base-research-data/<task-id>/`，全线上限 20 GB；临时文件和缓存放外置盘（TMPDIR、CARGO_TARGET_DIR 已指向 `codex-t2/`）。
- 本线**不连接** RH 节点、RH 官方 feed、U26D；不在其他机器上跑东西。

## 研究纪律
- 章程：`docs/base/LINE_CHARTER_20261008_CN.md`（六问、停止条件、14 天期限 2026-10-22）。
- 结论分三档：有证据 / 证据不足 / 证伪。理论价差 ≠ 可达利润；不可达机会单独记账；不得用短样本外推日收入。
- 合约地址与接口只认官方文档或链上验证，报告里给来源链接或调用证据。
