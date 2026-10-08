[DONE] T-000

接手对账完成。更新 UTC：2026-10-08T16:02:13Z（本地日期 2026-10-09）。本次用户明确要求完成后停下等待 INBOX 指令，覆盖 ROLE 第 6 步的“直接开工”；现有 T-001/T-002/T-003 仅登记，不启动三级或调用 RPC。

## 使命与纪律（≤10 行）
1. 研究 Base 及同栈 OP 主网的协议任务型机会，零本金、零新增固定开支、仅免费 RPC。
2. 对象按章程优先级：PoolTogether V5、Morpho Blue、UniswapX 及章程列明的其他同类任务。
3. 14 天窗口为 2026-10-08 至 2026-10-22，给出继续 / 停止 / 证据不足判定。
4. 每个对象回答章程六问；理论价差不等于可达利润，短样本不得外推日收入。
5. 三级只能 spawn_agent，显式 gpt-6-luna / medium；代码、全套测试、批量抓数及数值复算交三级。
6. 同任务两次有效失败则升级一级裁决，不自行升级模型；写代码任务使用独立外置盘工作树。
7. 禁止签名、部署、广播交易、动资金/钱包/私钥/P4，禁止设置 RH_LIVE_ARMED 或移除 LIVE_STOP。
8. 不连接 RH 节点、feed、U26D，不读写 RH ops，不碰家用路由器或节点服务配置。
9. 不删除、不硬重置、不强推、不改他人分支；密钥只通过环境变量或文件引用，不输出值。
10. 免费 RPC 限速计数，80% 降速告警；数据总量上限 20 GB，临时文件与构建产物只放外置盘。

## 命令证据

工作树：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-base-line`；`T2_NAME=base`。

`git status -sb` 初始输出（无变更条目）：
```text
## research/base-line
```

`git log --oneline -3`：
```text
09918b59 docs(base): open Base research line charter, t2-base protocol/role/inbox
24c2c21d Merge pull request #78 from newplayman/r20/raw-capture-gz
6c0c05c0 test(raw_capture_gz): add comprehensive unit test suite for transparent gzip and compression
```

`git rev-parse HEAD`：`09918b59e9df6f7c4e4e22b1fbcac6ddd848ab12`。

已读本工作树协议、base 角色卡、章程及 INBOX。RPC 配置用 `test -f` 确认存在，`stat -f` 输出 `permissions=600`；仅按 ROLE 提取赋值变量名（不读取或输出值）：
```text
RPC_BASE_ALCHEMY_HTTP
RPC_BASE_ALCHEMY_WS
RPC_OP_ALCHEMY_HTTP
RPC_BASE_INFURA_HTTP
RPC_OP_INFURA_HTTP
RPC_BASE_QUICKNODE_HTTP
RPC_BASE_DRPC_HTTP
RPC_OP_DRPC_HTTP
```

文件存在与权限不代表 key 或端点有效；本次未发网络请求，用量为零。

`TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/tmp`；当前 `CARGO_TARGET_DIR` 未设置。本次未构建，后续构建前须显式设置到外置盘。

## 交付与等待状态

- 建立 TASKS.md（含执行器列）与 RPC_USAGE.md（表头）。
- 状态板追加 T-000 对账完成行；既有记录不改。
- INBOX 已有 T-001 入口矩阵、T-002 RPC 客户端、T-003 PoolTogether 普查；登记等待，T-003 保留 T-001 地址确认依赖。
- 按角色卡提交到 research/base-line；提交 SHA 与最终工作树状态由提交后实际命令核实并在 TUI 回报。
- 无待批动作；等待后续 INBOX 指令。本次未派三级、未启动研究、未推送。
- 写入后核实发现新增未跟踪文件 `ops/t2/base/MSGLOG.md` 与 `ops/t2/base/SESSION_ID`，非本次创建，来源未核实；保留原状，不纳入本次提交。交付的三个新文件均通过 `test -f`，状态板 diff 仅新增一行，`git diff --check` 通过。
