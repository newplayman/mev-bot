# 执行方式（最重要，先读）

**不要写方案、不要列任务清单、不要问"是否认可"、不要等待任何批准——没有人会回复你。** 直接起草，直到两个交付文件都存在、验证全部打印完。以方案或提问结束 = 不达标。

# 这是第三版起草；先读本文，再读旧 spec

旧 spec：本工作树 `SPEC-T1L-AUTH-DRAFT.md`（含其"2026-10-18 更新"头）。**本文与旧 spec 冲突处一律以本文为准。** 旧交付 `USER-AUTH-R8-DRAFT.txt` / `DIFF-VS-R7.md` 作废，不得修改它们；本轮新建两个文件（见文末交付物）。

记 `A` = ART 根（只读）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3`。本工作树里的同名文件是旧版本，**下列文件一律读 A 下的绝对路径**：
- 基线原文：`A/ops/c2/liq/t560-batch-auth-r7-paste-final-20261016T181008Z/USER-AUTH-FINAL.txt`（R7，sha256 `7d241507a03179e2c65a6c8e317c24fef7f2d592f7dc484196144e5cf4ce4ae6`）
- 裁决：`A/ops/c2/liq/reviews/T1L-ASSET-TAX-RULING-20261017T0600Z/RULING.md`（读修订 1.3、2.1、2.4、**修订 3 全部**）
- (b) 规格：`A/ops/c2/liq/reviews/T1L-SENDER-T595-A-REVIEW-20261017T0530Z/CHANGE-SPEC-B.md`（读 §3.2、§7、**§8 全部**）
- 白名单 v3：`A/ops/c2/liq/t1l-posthoc-pop-20261017T0455Z/whitelist-v3-9tokens.json`
- 影子包批准：`A/ops/c2/liq/reviews/T1M-SHADOW-G31F-CUTOVER-20261018T0622Z.json`
- Fable 挑刺：`A/ops/c2/liq/reviews/FABLE-CHALLENGE-FIRST-ROUND-20261018/CHALLENGE.md`（B1、B3、S3、S5）

# 相对 R7 必须做的改动（逐条，不得多也不得少；每条在 DIFF 表里单独一行）

**1. 判据替换（旧 spec 第一节，按 D′ 写）。** (a) 按修订 1.3/2.1/3：固定锚定块 `eth_simulateV1` 差分，三档金额（1、1e12、持币方余额一半）池→EOA 精确，**外加两方向**（池→我方合约、我方合约→池）精确；代码身份 + 代理闭包钉死（EIP-1967 / EIP-1167 解析；DELEGATECALL 目标不能静态解析的代币不得入白名单，例如 beacon 代理）；签前 `eth_getCode` keccak 比对，EIP-1967 代理另比对实现槽。(b) 按 CHANGE-SPEC-B §3.2 **及 §8**：锚点 = 观测块号本身，响应 `parentHash` = 观测块哈希、`number` = 观测块号+1；无任何 override；恰好一个调用（owner→合约，value 0，data = 收紧后 calldata）；`status` 成功；**`returnData` 必须为 `0x`**；由本合约发出的 `ArbExecutedN` 日志恰好一条，其第 1 字 = 腿数、第 2 字 = amount_in、**第 3 字（净利）≥ 链上 minProfit**；签前只模拟一次（最终交易形状确定之后、签名之前）。必须写明两段分工与"模拟成功不保证下一块成交"那句限制。【判据替换】

**2. 白名单 = 9 代币 / 43 池（取代 R8 的 5/27）。** 代币照修订 3.2 表中 9 个 PASS 行的 checksum 形式逐字抄；43 个池照 whitelist v3 的 `approved_v3_pools` 逐字逐序抄。写明本轮内不得扩充、`approved_v3_pools` 与 sender 配置完全相等、仅纯 V3、含 V2 腿 fail-closed 不计次。代码哈希钉死集合 = 9 代币 + 3 实现 + 43 池 = 55 个。【白名单】

**3. 自动运行结束时刻（Fable B3①）。** R7 的 `2026-10-18T00:00:00Z` 改为 `2026-10-21T19:38:20Z`（= R2 窗口末端）。DIFF 里归【放宽】，说明写："自动运行子截止由 2026-10-18T00:00:00Z 延到 R2 窗口末端 2026-10-21T19:38:20Z；用户已于 2026-10-18 在 T1M 指令中亲自指定该时刻"。

**4. 影子引擎口径变更作为最小项（Fable B3②）。** 改写 R7 自带前置第 1 条：实时候选通道为影子包 g31f——与 v3.1e **同一二进制**（sha256 `8b4ee0279baadb4ee4fb8a4bbb701892123b1592b138992253dabed6fd8c1fd1`），仅启动参数增加 `--safety-margin-bps 6667 --min-profit-wei 10000000000000`；其效果是候选门槛变为"毛利 − gas 费 − 毛利×6667/10000 > 1e13 wei"、写进 calldata 的链上 minProfit = gas 费 + 毛利×6667/10000（**只升不降**）；包清单 `SHA256SUMS` sha256 `18aed70f1748f2f564cb8e7fd66eb483d8dd9134b2196a79361db1440b317662`；一级批准记录 `ops/c2/liq/reviews/T1M-SHADOW-G31F-CUTOVER-20261018T0622Z.json`。保留"搜索/税闸/上限不变""任何重启必须一级批准"。DIFF 归【口径收紧】并说明 sender 签前地板 `1.3×gas×min(maxFee,3×baseFee)+2e13` 未改。

**5. RPC 只读方法白名单新增 `eth_simulateV1`（Fable B3③）。** 写明构造约束：锚观测块号（十六进制字符串，不得 latest/pending）、无 stateOverrides/blockOverrides、一个 blockStateCall 内恰好一个 call；以及签前读 EIP-1967 实现槽用 `eth_getStorageAt`。不新增任何写方法。DIFF 归【新增只读方法】。

**6. 执行者 = 用户本人（Fable B3④）。** R7"我授权t2启动最终审定sender"改为"由我本人在t2-liq窗口亲手执行一级逐字交付的最终审定sender命令"；R7 第 5 条"t2启动前须：(1)(2)(3)"三步自核保留，执行主体改为"我本人启动前按一级交付的逐字核验命令执行"，任一失败即 0 发送；"FINAL-BINDINGS 以一级（T1J）"改为"一级（T1M）"；"本段不授权二级签发"保留。DIFF 归【执行主体变更】。

**7. POSTHOC 固定人口重钉（Fable B3⑤）。** 自带前置第 2 条的"最近20条样本固定人口/源SHA"写明为：影子 run `20261017T045044Z` 全部 191 条 would-send，journal sha256 `7ef2f71ccb406f106c0595a5260873f441277bb2607ea3537f1d53984ed9ee39`，样本 = journal 最后 20 行；门槛"至少 14/20 精确 BOUND 且真实合约 eth_call 成功"一字不改。DIFF 归【人口重钉】。

**8. readonly 耗时（Fable S3）。** 自带前置第 3 条的"实盘机同正式CLI readonly到签名前全路径PASS"后追加：须报出每笔"候选块观测→签名完成"耗时的中位与 p90；**本原文仍只允许 `max_block_number` 收紧为 N_obs+1**，若需 N_obs+2 须用户另行明确。DIFF 归【前置加严】。

**9. 预期（Fable S5）。** 在"成功定义"段后加一句：本轮目标是至少一笔 canonical status1 且扣实费净利为正；本轮总体按设计接近零和；连续 10 笔回滚熔断可能在出现首笔成功前结束本轮。DIFF 归【纯说明】。

**除以上 9 条外，R7 每一句照抄**：数值、地址、哈希、窗口、次数帽、资金帽、余额底线、熔断阈值、扩展账本、nonce 记账、费用/minProfit、收尾，一个字符都不许改。R8 草稿里与上述 9 条无关的改动一律不得带入。

# 交付物（本工作树根目录新建）

1. `USER-AUTH-R9-DRAFT.txt`：格式与语气照旧 spec "交付物 1"（纯文本、第一人称、从"我同意…"开始、无标题/无"草稿"字样/无旁注、段内不换行段间空一行）。
2. `DIFF-VS-R7-R9.md`：一张表逐条列 R9 相对 R7 的**每一处**差异（旧句片段 / 新句片段 / 类别 / 依据章节），类别只能用上面 9 条给出的那些；表后「放宽项清单」只列第 3 条（若你认为还有别的放宽项，单列并解释，不得隐藏）；「照抄未改项清单」列出次数帽、各资金帽、余额底线、熔断阈值、窗口、EOA、合约、runtime SHA、扩展账本、nonce 规则等及其 R7 原值。

# 约束

只读 A 下文件与本工作树；只创建上面两个新文件；不改任何既有文件；不跑写入性 git；不连网/RPC/SSH；不发明任何数值（每个地址/哈希/数值都必须能在上列文件中原样找到）；不得放宽上面 9 条以外的任何闸门；前台串行，不启动后台进程。

# 验证（stdout 末尾原样打印）

1. `grep -niE "草稿|供一级|NOT_READY:|禁止现稿执行前缀|draft" USER-AUTH-R9-DRAFT.txt | head` —— 只允许出现 R7 原有的"此前保持NOT_READY/禁止现稿执行"那一处；打印命中行。
2. 用 Python 读 whitelist v3：9 个代币（用修订 3.2 表的 checksum 形式）与 43 个池逐个 `in` 检查在 `USER-AUTH-R9-DRAFT.txt` 中，打印 `TOKENS 9/9`、`POOLS 43/43`；并确认旧 5/27 版里**不在** v3 的地址一个都没有出现（v3 是 v2 的超集，应打印 `STALE 0`）。
3. `grep -F -c` 逐项确认存在：`100000000000000`、`500000000000000`、`2000000000000000`、`400000000000000`、`390000000000000`、`4663`、`0x1237`、`adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4`、`2026-10-21T19:38:20Z`、`18aed70f1748f2f564cb8e7fd66eb483d8dd9134b2196a79361db1440b317662`、`8b4ee0279baadb4ee4fb8a4bbb701892123b1592b138992253dabed6fd8c1fd1`、`6667`、`10000000000000`、`eth_simulateV1`、`7ef2f71ccb406f106c0595a5260873f441277bb2607ea3537f1d53984ed9ee39`、`20261017T045044Z`、`T1M`。
4. `grep -c "2026-10-18T00:00:00Z" USER-AUTH-R9-DRAFT.txt` 必须为 0；`grep -c "T1J" USER-AUTH-R9-DRAFT.txt` 必须为 0。
5. `wc -l` 与 `shasum -a 256` 两个交付文件；`git status --porcelain`。
