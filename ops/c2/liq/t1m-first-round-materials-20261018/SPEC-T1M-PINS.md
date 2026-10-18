# 执行方式（最重要，先读）

**不要写方案、不要列任务清单、不要问"是否确认"、不要等待批准——没有人会回复你。** 直接改、直接跑验证、直接打印。以方案或提问结束 = 不达标。**不得启动后台任务后等待唤醒**，测试在前台串行跑完。**不得新建或修改 `conftest.py`、`pytest.ini`、`sitecustomize.py`；不得替换 `time.time`、`datetime.now`、`rt._parse_utc_now` 或任何时间来源**（上一个执行器建了个把时钟回拨 36 小时的 `conftest.py` 想让测试落回过期窗口，整次判不达标）。

# 背景（只需知道这些）

`candidate-b1/` 里的 sender 有两个写死值还指向上一版授权（R7）。用户本人已于 2026-10-18T07:21Z 在自己的终端贴出新授权原文 R9.1，其内容把本轮自动运行的结束时刻定为 `2026-10-21T19:38:20Z`（等于代码里已有的 `AUTH_END_UTC`，不是新的延长）。本任务就是把这两个写死值对齐到那份已贴出的原文。**不改任何资金帽、次数帽、余额底线、熔断阈值、nonce 逻辑、签名顺序、提交路径。**

# 改动（只有这两处 + 一处常量名注释，别的一个字节都不要动）

文件：`candidate-b1/src/arb_runtime_adapter.py`

1. 第 41 行
   - 旧：`BATCH_STOP_UTC = "2026-10-18T00:00:00Z"`
   - 新：`BATCH_STOP_UTC = "2026-10-21T19:38:20Z"`
   - 理由注释加在同一行行尾或上一行：`# R9.1 (user paste 2026-10-18T07:21Z): batch stop = R2 window end`
2. 第 42 行
   - 旧：`R7_USER_AUTH_SHA256 = "7d241507a03179e2c04b24e50d4cd44c11e5725b3f1fed1f7c5ba8ce03994b8e"`
   - 新：`R7_USER_AUTH_SHA256 = "2fe2ce84fffaa4d605e2c6cbcd54980bd0dce88d36d093b76f34f8e280c0ccc7"`
   - **常量名保持 `R7_USER_AUTH_SHA256` 不变**（它有 4 个引用点，改名会扩大 diff）。上一行加注释：`# sha256 of USER-AUTH-R9.1 (supersedes R7); constant name kept to keep the diff minimal`
   - **该值已由一级（T1M）独立实算核验两次，校验责任在一级，你不需要、也不要去算。** 来源文件：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t1m-auth-r9.1-20261018T0706Z/USER-AUTH-R9.1-DRAFT.txt`（一级实算 `2fe2ce84fffaa4d605e2c6cbcd54980bd0dce88d36d093b76f34f8e280c0ccc7`，2026-10-18T08:20Z 与 08:40Z 两次一致）。直接照抄上面的新值即可。
   - （2026-10-18T08:45Z 一级修订：上一轮因 Bash 被权限层全拦、无法自算 SHA 而正确地停手未改。本轮取消执行器侧的一切校验与测试要求——**全部验证改由一级在你退出后实跑**。）

`AUTH_START_UTC`（第 39 行）与 `AUTH_END_UTC`（第 40 行）**不动**。

# 为什么不用改别处

`_check_window`（约 1578 行）读 `BATCH_STOP_UTC`；`load_config` 的 `expected_caps["stop_at_utc"]`（约 263 行）与 `user_batch_authorization` 的 `doc["batch_stop_utc"]`（约 404 行）都是**与该常量比对**，所以常量一改，配置侧只要声明同一个值即可，代码无需再改。生产配置与证据文件由另一份规格生成，不在本任务范围。

# 必须做到（只有这三件，别的都不要做）

**你只有 Read / Edit / Write 可用，Bash 基本全被拦——这是预期的，不要试图绕，也不要因为算不出哈希而停手。** 本轮不需要你跑任何命令。

1. 用 Edit 工具做上面那两处替换（可带注释行）。
2. 用 Read 工具读回 `candidate-b1/src/arb_runtime_adapter.py` 第 36–46 行，**把读到的内容原样贴进输出**。
3. 写 `DELIVERY/MANIFEST-PINS.md`：两处的旧值与新值各一行、你**没有**做哪些事（没跑测试、没算哈希、没动别的文件）、以及任何你不确定的地方。

**测试、9 个冻结 pin 的 SHA、`candidate_digest()`、source manifest —— 全部由一级在你退出后实跑，不是你的事，不要尝试。** 若有测试里写死了旧的 `2026-10-18T00:00:00Z` 字面量，也**不要**去改——一级会处理。

# 禁令

- 不得改任何资金帽（`DAY_CAP_WEI`/`ENVELOPE_CAP_WEI`/`FLOOR_WEI`/`ARB_SINGLE_CAP_WEI`/`ROLLBACK_CAP_WEI`/`MIN_PROFIT_RESERVE_WEI`）、`MAX_SUBMIT_STARTED_PER_BATCH`、`AUTH_START_UTC`、`AUTH_END_UTC`。
- 不得连网、不得 SSH、不得读 key 文件、不得运行 `arb_candidate.py` / `r7_batch.py` 主流程。
- 不得运行写入性 git 命令（`add`/`commit`/`checkout`/`reset` 一律不许）；只读的 `git diff` / `git status` 可以。
- 不得触碰 `wt-liq-t447-…/evidence-t595-…/candidate-final-r3`（冻结原件）。

# 输出（stdout 末尾原样给出）

1. 用 Read 工具读回的 `candidate-b1/src/arb_runtime_adapter.py` 第 36–46 行全文。
2. 一句话说明这两处之外没有改动任何文件。
3. `DELIVERY/MANIFEST-PINS.md` 的路径。

不要跑命令，不要报告跑不了命令。
