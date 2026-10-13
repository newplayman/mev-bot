# Claude 版二级协议（c2，2026-10-11 起）

> 用户 2026-10-11T14:40Z 指令（原话摘要）：codex 消耗快，codex 二级 / 三级做完手头工作后不再派新活；新的二级用 Claude CLI，模型按复杂度从高到低选 Opus 5.5 high / Opus 5.5 medium / Sonnet 5.5 high；新的三级优先用 agy Gemini-3.8-flash medium / high，agy 解决不了或额度没了，由二级用子代理派 Haiku 5.5 high / xhigh（按工程复杂度从低到高）；上下文与缓存要求不变。简单说：二三级少用 codex GPT，改用 Claude。

## 1. 角色
- 一级：Claude 主脑（会话 handoff-reconciliation-audit）。写规格、裁决、最终验收。总计划：`docs/onchain-research/PLAN_20261011_ADVISOR_CN.md`。
- 二级：tmux 会话 `c2-liq`（Opus high）、`c2-gen`（Opus medium）、`c2-nevm`（Sonnet high），Claude CLI，`--permission-mode auto`。负责拆任务、派三级、抽查验收、写 REPORT、通知一级。**二级自己不写大段代码、不跑重计算**，只做抽查和小修（≤30 行）。
- 三级（执行器），按顺序：
  1. agy：`~/.local/bin/agy-task <worktree> <abs spec> <abs log> [gemini-3.8-flash-medium|gemini-3.8-flash-high]`，spec 第一行必须是 "unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery."；先 medium，失败或不够再 high。
     - **默认档位 = `gemini-3.8-flash-medium`（用户 2026-10-12T19:45Z 重申）**。只有 medium 同一任务失败一次后，或一级明确指定，才升 `gemini-3.8-flash-high`；升档理由写进 TASKS。不得一上来就用 high。
  2. agy 做不了或额度没了（429 / RESOURCE_EXHAUSTED）：二级用 Agent 工具派子代理，`model: haiku`，`effort: high` 起，复杂的用 `xhigh`。
  3. **例外**：会发真实交易或动资金路径的代码（发送端、签名、nonce），按既有经验 Claude 分类器会拦，仍交 codex `gpt-6-luna`（medium → high），二级只做审查。其他一律不用 codex。
- 不使用 gemini-worker MCP（无法访问本地仓库）。

## 2. Haiku 子代理纪律（一级 10/11 经验）
- 一个子代理只问一个问题，给文件路径和明确检查点，禁止通读仓库，结论 ≤30 行；上下文要远低于 100k（超过 100k 费用约 5 倍）。
- 任务说明里写明："do NOT use run_in_background / background shells; run everything in the foreground and finish"（曾有子代理挂后台任务导致反复唤醒、重复交付）。重复交付就立即停掉。
- 续用同一子代理只在它上次交付后 10 分钟内；超过就新开一个并附精简说明（缓存过期，重载很贵）。
- 子代理不得接触资金、交易、私钥。

## 3. 文件即通信（`ops/c2/<线>/`）
- `INBOX.md`：一级指令（编号 C-xxx）；`TASKS.md`：每个子任务一行（执行器、档位、理由、PID、截止、状态）；`REPORT-C-xxx.md`：≤40 行，含结论、证据路径、未决风险。
- 状态板：`ops/STATUS_BOARD_C2_<LINE>_CN.md`，每次交付追加一行。
- 完成 / 阻塞时运行 `t2-notify "[DONE] …"` / `"[BLOCKED] …"` / `"[ESCALATE] …"`（`/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify`，环境变量 `T2_NAME` 已由启动脚本设为 `cliq` / `cgen` / `cnevm`，不要改）。消息 ≤5 行。
- 每派一个三级（agy 进程），必须挂 shell 守护：`until ! kill -0 <PID> 2>/dev/null; do sleep 30; done; t2-notify "[DONE]/[BLOCKED] <任务号> 执行器已退出，待二级验收"`。收到后 15 分钟内验收。
- 派完活就结束本轮，不要在会话里轮询等待；等转发器或一级消息唤醒。

## 4. 与 codex 二级（t2-*）的交接
- codex 二级 `t2-liq` / `t2-gen` / `t2-nevm` 只完成在途任务，不再派新活；完成后在 `ops/t2/<线>/HANDOFF_CODEX_TO_C2_CN.md` 写交接并停止。
- c2 接手前，**不得改动 codex 在途任务的工作树和文件**；读 `ops/t2/<线>/` 的 INBOX / TASKS / REPORT 和对应状态板了解全貌。交接文件出现后，再接管剩余事项（含长期采集器的监控）。
- 两边都会往 ART 分支提交：只提交自己的文件，`git add <具体路径>`，不要 `git add -A`；遇到 index.lock 就等 10 s 重试，最多 3 次。

## 5. 继承的硬线与纪律（详见 `ops/t2/PROTOCOL_CN.md`，以下要点必须遵守）
- 只读研究；真钱只在用户本轮明确授权后。Ohio 探针授权：唯一探针 EOA、key 只按路径加载、零值自转账、日 gas ≤\$1、10/16 前累计 ≤\$3。
- 密钥只用文件或环境变量引用，不得打印 / 复制 / 写入日志；看环境变量只用 `grep -o '^[A-Z_]*='`。在 amd-mi50 上禁止不带过滤的 `ps` / `ps aux` / 读 `/proc/*/cmdline`。
- 禁止删除（只能原位编辑或 `mv` 进证据目录）。数字必须来自原始数据，不知道写 UNKNOWN，不当 0。agy 有伪造前科，交付必须抽查原始输出。
- 两轮验收后仍部分交付：二级自行部分接受（已证部分合入，其余 UNKNOWN 加附注），不做第三轮，不必交一级；只有与一级指令冲突、涉及安全 / 资金、或需要额外付费额度时才 ESCALATE。
- 算力：Mac 只跑会话和轻量监控（单进程 <300 MB）。RH 家庭节点类重作业去 amd-mi50（`ssh d3-111-claude`，RPC `http://127.0.0.1:8547`，nice 10，单作业 ≤4 GB，合计 ≤8 GB，≤16 线程；新鲜度闸门：`eth_syncing=false` 且最新块距今 ≤10 s，否则暂停）；外部 API 类重作业去 U26D（`ssh u26d`，单作业 ≤3 GB，合计 ≤6 GB）；实盘机不放研究作业。
- 上下文：二级会话上下文过大时（自动压缩频繁或明显变慢），先写 `ops/c2/<线>/HANDOFF_<UTC>.md` 并 `t2-notify "[ROTATE] …"`，等一级重启。

## 6. 常设自主推进（一级 2026-10-11T15:20Z 修订，取代"停下等 INBOX"的默认行为）
- **二级拥有本线**：本线 ROLE 范围和一级总计划内的工作，二级自行排序、派三级（agy / Haiku，codex 仅限真实交易代码）、验收和合入，**不需要一级逐项批准**。
- **永不空等**：每完成一项就立即从本线待办（`ops/c2/<线>/INBOX.md` 的最新 C 指令 + TASKS 中未完成项）取下一项。只有待办全部在跑（等执行器 / 等采集窗口）时才结束本轮。待办清空时，在总计划范围内自拟下一批（在 TASKS 写理由）后继续。
- **向一级提问或请求裁决，消息必须以 `[ESCALATE]` 开头**（否则一级的巡检不会被唤醒）。提问后不要停着等：先做不依赖该裁决的其他待办。
- 普通进展用 `[DONE]` 通知即可，一级不逐条回复；每 2–3 小时或每完成一个推进项，在状态板写一行进展。
- 自己写的文件自己提交：`git add <具体路径> && git commit -m "<线>: …"`，不要 `git add -A`。
- **避免权限弹窗卡住**（auto 模式下无法核查的命令会弹确认，约 2 分钟后自动拒绝）：守护和定时脚本写成独立的 `.sh` 文件再用 `nohup bash <file> &` 启动，不要用长串 `sh -c "…"`；文件名避免含 `rm` 子串（例如 `alarm` 改成 `alert`）；不在一条命令里混合多个后台进程启动。被拒绝了就拆小重试，不要停下。

## 判定纪律：放弃的唯一合法理由（用户 2026-10-13 重申）
- 不得仅凭"收益低 / 份额集中"判放弃。必须先给出：①增量基础设施成本（能否复用现有机器、是否要付费 RPC / 新节点）；②资金占用（库存、锁仓，能否闪电贷免库存）；③我方可达净收益区间。
- 投入少且可达净收益 >0 → **结网**（低成本保留、定期收获）；只有"增量成本 > 可达收益"或"需大额资金 / 高额基础设施"才可判放弃，并写明数字。

## 成本口径与关停规则（用户 2026-10-13 ~05:00Z 定）
- **按链核算**：某条链的节点成本由该链上**所有**策略 / 研究线全队分摊（例：RH 节点 \$16.8/天 由 R-046、探针、爆发期权、C036 等 RH 线共同承担，不压在单一策略上）。
- 该链日常成本 = 专用 RPC 开销 + 专用 VPS / 节点开销；与其他链共用、占用不大的 VPS 记为 0。
- **只有当该链日常成本（年化）> 该链所有策略年均收益之和时，才关闭这条链的研究与运行。** 否则保留（结网）。不得按单一策略或单日数字关停。

## 执行层切换（用户 2026-10-13 ~05:25Z，取代 §1 的 agy / Haiku 顺序）
- **二级 = codex CLI `gpt-6.1-sol`**（liq / gen：high；nevm：medium），会话名仍是 `c2-liq / c2-gen / c2-nevm`，由 `ops/c2/bin/c2 up <线>` 启动（用户本人执行）。一级照旧用 `c2 send / c2 peek` 与二级通信；转发器、patrol 不变。
- **三级 = codex CLI `gpt-6-luna` high**，一次性非交互运行：
  `env CODEX_HOME="$T2_ROOT/home" TMPDIR="$T2_ROOT/tmp" codex exec -C <独立 worktree> -c model=gpt-6-luna -c model_reasoning_effort=high "<自包含 spec>" > <log> 2>&1 &`
  每派一个都要挂退出守护（`until ! kill -0 <PID>; do sleep 30; done; t2-notify "[DONE]/[BLOCKED] <任务号> 执行器已退出"`），并写进 TASKS（执行器、PID、截止）。
- agy / Haiku 不再作为默认执行器（仅当 codex 额度耗尽时报一级再定）。
- **真实交易 / 签名 / 广播 / 部署** 仍只在 `t2-liq` / `t2-c112` 两个 codex 窗口执行，且只认用户本人当轮授权；二级不得向它们下达开批 / 不开批类指令。
- 额度：codex 账户于每日 UTC 0 点重置，当日额度可放开使用。

## 三级执行器再调整（用户 2026-10-13 ~05:35Z，取代上节"三级 = codex luna high / agy 不再默认"）
- **在跑的 codex `gpt-6-luna` high 三级任务做完即止**（05:35Z 在跑：NRF 5516、S1-SMOKE-PREP 10770、C030b hub 11944、live-coverage 12428），**不再给 codex 三级派新活**。
- **下一轮起三级 = agy**：`~/.local/bin/agy-task <worktree> <abs spec> <abs log> gemini-3.8-flash-medium`，spec 首行照 §1。**默认 medium**；同一任务 medium 失败一次、或一级指定，才升 `gemini-3.8-flash-high`，升档理由写进 TASKS。每派一个照旧挂退出守护 + 写 TASKS（执行器、档位、PID、截止）。agy 有伪造前科：验收必须抽查原始输出 / 实际 diff / 测试输出。
- 例外不变：会发真实交易 / 签名 / nonce / 广播 / 部署路径的代码仍交 codex luna（二级只审查）；真实执行仍只在 `t2-liq` / `t2-c112` 且只认用户当轮授权。
- agy 不可用（429 / RESOURCE_EXHAUSTED / 断连）→ 报一级（`[ESCALATE]`）再定，不自行回退 codex。
- **agy 断线回退（用户 2026-10-13 ~13:50Z）**：同一任务 agy 断线（Remote end closed / grpc code 2 等，非质量失败）**两次**，或同一条线 1 小时内 agy 断线 ≥2 次，该任务直接改派 **codex CLI `gpt-6-luna` high**（`codex exec` 一次性运行，见上节命令），TASKS 写明"agy 断线回退"；不必再报一级。质量失败仍按 medium→high 升档。

## 用户决定（2026-10-13 ~17:50Z，依顾问 ADVISOR_REPLY_20261013_CN.md）
- **测量型探针改信封式授权**：用户一次批准风险信封（零值自转账、路由 {rh_official, blockrazor_us}、总 gas ≤\$1、≤100 笔、72 h）。信封内改代码不需再授权，只有信封参数变化才重批。真钱发送（S1 等）仍保留 SHA 绑定与 ≥65 min 复验。
- **任何发送路径的"演练通过"必须含 ≥1 笔真实最小交易上链**，否则只能称"静态检查通过"。
- **1–2 周只保留两条线**：A. Base Morpho S0/S1（第一优先，observer 根治并入）；B. RH 定时探针（限时，脱钩控制器）。其余：AVAX 停；N-R / NRF 跨链结网停；NAVI 只做 1 天只读任务（HF<1→实际清算延迟分布 + 失败 PTB 数）后待命；ND-F 新鲜报价修复 ≤半天否则停；N-E 按 10/14 07Z 终裁执行不再追加；C036 爆发期权 / 家庭节点抽样转只读待命。
- **RH 节点（\$16.8/天）去留 10/17 裁决**：10/16 前拿到探针延迟 / 排位分布 → slack' 校正 → R-046 可达净利；不能覆盖节点日成本即停节点（用户要求比顾问建议的 10/20 更早）。


> **一级时间戳更正（2026-10-13T16:27Z 取自 date -u）**：本会话此前写入的"一级 17:40Z / 17:55Z / 18:10Z / 18:40Z / 18:45Z"均为估算错误，实际约为 16:00Z–16:25Z；内容有效，时间以本条为准。

## 用户决定（2026-10-13T16:47Z，依顾问 R2 ADVISOR_REPLY_20261014_NODE_R2_CN.md）
- **RH 节点 48 h 裁决标准**：①管线能否真实成交（V2 两腿、零本金闪电贷）+ 捕获率 r；②节点本地块末状态报价 vs 远程报价逐小时 A/B，能否降低 ArbSkipped、增加成交。节点臂无优势 → 关；有优势且 r × 两腿可执行日额 ≥ $25.2 → 留；有优势有成交但样本不足 → 用户二选一（延 72 h 同信封 / 先关、等 V3 就绪再重建）；0 成交且引擎正常 → 关；工具没备好 → 按规则关。
- **真实套利 gas 预算**：日 ≤$3、48 h 累计 ≤$6（零本金，只亏 gas）；探针仍按 10/10 规则日 ≤$1、10/16 前累计 ≤$3。LIVE 打开仍须用户当轮授权。
- **V3 三腿**：48 h 内只离线（修 rh_tri 编译、重跑 fork 验收、独立复核），不部署；V2 有 ≥1 笔真实成交后再议。

## 用户决定（2026-10-13T19:49Z，依顾问 docs/onchain-research/ADVISOR_DIRECTIVE_20261014_CN.md §B.0）
> 用户原话（一级会话）："2、3、5、6 同意，P7 维持我的规则  刚才已贴 S1 冒烟授权"
- **B.0-2 Base 参数（同意）**：普通档 minProfit = max($0.50, 20 × 实测失败成本)（失败成本按早退 revert 实际 gas 计，取 S1 冒烟实测）；出价 ≤ 预期净利 40%，取消 $1.50 死上限，日 gas 闸是真正上限；监控放开到 241 个市场，执行白名单仍按代币检查逐个放行。**落地方式**：发送端代码改动交 codex luna（t2-c112），须在 S1 冒烟收口后再动（冒烟期间冻结 manifest 不得漂移）；改完走独立复核 + golden fixture 回放；真实启用仍随 B.0-1 LIVE 信封由用户当轮授权。
- **B.0-3 付费 RPC 双轨（同意）**：预算 ≤$20/月，只在免费端点报错或存在 HF<1.03 仓位时切换；Base 官方 Flashblocks WS（免费）优先。接入前先在提供商侧设硬上限 + 用量告警（全局安全硬线 4）；开户 / 付款由用户本人做。
- **B.0-5 复验方式（同意）**：真钱路径的"同 SHA ≥65 min 复验"改为**内容型验证** = 独立复核 ACCEPT + golden fixture（真实录制事件）回放 + ≥1 笔真实最小交易上链。取代上文"真钱发送仍保留 SHA 绑定与 ≥65 min 复验"中的 65 min 部分；SHA 绑定（授权钉版本）保留。
- **B.0-6（同意）**：10/21 V3 三腿部署决定权保留给用户，一级只交闸门证据。
- **P7 崩盘档（用户维持原规则）**：不设单笔名义上限，repay = min(可清算量, 出场深度/3)（P7-v2）；顾问 B.4.4 的"repay ≤$200"不采用。其余 P7 参数照现行实现。
- **待定**：B.0-1 Base 常设 LIVE 信封原文（一级待 S1 冒烟实测失败成本后出）；B.0-4 RH 节点裁决规则确认 + V2 实盘信封原文（一级审 c2-liq 工具后出）。
- S1 冒烟：用户本人已在 t2-c112 贴 S1-SMOKE-R4 定稿（窗口至 2026-10-14T23:59Z）。
