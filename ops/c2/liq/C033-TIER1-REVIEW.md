# C033 一级审核（2026-10-12 ~17:50Z）——退回一轮（C033b）

审核对象：`wt-liq-c033-20261013`（已同步进 ART 工作树），REPORT-C033.md 所列 SHA。

## 一级实跑（证据）
- `tests/test_reconcile_not_onchain.py` 27 passed；`tests/test_r011_send_prepare.py` 30 passed；`tests/test_r028_trigger_runner.py` 37 passed；`ops/c2/liq/tests/ -k 'not real_cadence'` 48 passed, 1 deselected。与 codex 报告一致。
- C032b 基线文件（r011 transport `2d8a3f4d…`、两份 r011/r028 测试、production e2e）SHA 与 ART 一致，未被改动。
- 新终态写入路径合格：只能经 `append_reconciled_not_onchain`（普通 `append` 拒绝）；打开 journal 时只放行指定的唯一未决 nonce；四类证据结构校验齐全；CLI 只读方法白名单、主机白名单、Alchemy 凭证走文件。

## 必修 1（阻断级，C032b 遗留）：`PRE_ARM_DRAIN` 不在真实 journal 的 ALLOWED 中
- `scripts/liq_wsnet/r028_trigger_runner.py:1045-1050` 在 ARM 时写 `status="PRE_ARM_DRAIN"`；该状态不在 `AsyncAppendOnlyJournal.HOT/DRAIN`，同步落到 `AppendOnlyJournal.append`，而 `r028_funds_path.py:206` 的 `ALLOWED` 没有它 → `GateError("journal status not allowed")`。
- 生产触发源 `R046SharedTriggerSource.arm_sequence`（`ops/c2/liq/c020_controller.py:276`）存在，所以**生产批次会在 ARM 时失败**（fail-closed、\$0，但白跑一次、录制要停了再重起）。
- 复现（一级，真实 `AsyncAppendOnlyJournal(AppendOnlyJournal(...))`）：`PRE_ARM_DRAIN REJECTED: GateError journal status not allowed`。
- 为何测试没抓到：`tests/test_r028_trigger_runner.py:144` 用的是假 journal（`journal.rows`），任何状态都收。
- 要求：把 `PRE_ARM_DRAIN` 加入 ALLOWED；新增**真实 journal 集成测试**（runner + `AsyncAppendOnlyJournal(AppendOnlyJournal)` + 带 `arm_sequence` 的触发源，ARM 成功且该行落盘）；新增**静态守卫测试**：runner / controller 里每个写入 R028 journal 的状态字面量都 ∈ `AppendOnlyJournal.ALLOWED`。
- 一级静态扫描结果：runner 22 个状态里仅 `PRE_ARM_DRAIN` 不在 ALLOWED；`r011_send_prepare.py` 的 `INVALID / LOSS_ACK / ROUND_INVALID_SETTLED` 写的是 r011 自己的 `SafetyJournal`（`r011_send_prepare.py:48`）——请确认这三处不会写进 R028 journal，确认即可，不必改。

## 必修 2：录制证据没有覆盖校验，"0 命中"可能是空洞的
- `reconcile_not_onchain.py:53-86` 只统计窗口内命中数，不检查文件是否真的覆盖了窗口。只给一个不含 SEND_START 前后的文件，也会得到 0 命中并 PASS。
- 实情：SEND_START 16:16:46Z 之后录制断过（16:17–16:27Z），单个录制文件覆盖不了 `[SEND_START, 查询时刻]`。
- 要求：①接受多个 `--recording`；②证据行输出每个文件及合并后的覆盖范围（首末 `recv_wall_ns`、行数、相邻记录最大间隔）；③**至少必须连续覆盖 `[SEND_START − 5 s, SEND_START + N s]` 且其中最大间隔 ≤ G s**，否则 fail-closed。N、G 由 c2-liq 依据顾问 #8 和现有可用数据（C031 的 2,598 条记录 / 探针批次自身的 feed 记录）定，并在报告里写明取值与理由；不足就如实报"缺数据"，不得放宽成单文件 0 命中即 PASS。④正在写入的 `.gz`（末尾截断）要明确报错，不要误判；只用已封口的文件。
- 两端 `pending == latest == nonce` 仍是主证据；录制只是旁证，但旁证不能空洞。

## 交付
- C033b 只改代码与测试；不部署、不签名、不发送、不连 feed、不写新机 shared journal。
- 报告追加到 `REPORT-C033.md`（C033b 节）：新 SHA、pytest 尾行（含新的集成测试和静态守卫测试）、N/G 取值。c2 复跑后报一级；一级审过后由用户本人在 t2-liq 对新 SHA 授权。

## C033b 一级终审（2026-10-12 ~18:03Z）——ACCEPT，待用户本人在 t2-liq 授权
- 一级在 ART 主工作区实跑：`tests/test_reconcile_not_onchain.py` 32 passed；`tests/test_r011_send_prepare.py` 30 passed；`tests/test_r028_trigger_runner.py` 38 passed；`ops/c2/liq/tests/ -k 'not real_cadence'` 48 passed, 1 deselected。
- 必修 1 已修：`r028_funds_path.py:210` ALLOWED 含 `PRE_ARM_DRAIN`，且列入 DRAIN（`:356`）；一级复现脚本（真实 `AsyncAppendOnlyJournal(AppendOnlyJournal)`）现为 `PRE_ARM_DRAIN accepted`；新增 `test_arm_pre_arm_drain_is_durable_with_real_async_append_only_journal`（`tests/test_r028_trigger_runner.py:250`）与静态守卫 `test_runner_and_controller_r028_status_literals_are_allowed_and_r011_stays_separate`（`tests/test_reconcile_not_onchain.py:314`）；一级静态扫描 runner 22 个状态全部 ∈ ALLOWED。
- 必修 2 已修：多文件、封存校验（截断 gzip / 未封口末行 / 非单调时间戳 / 与窗口无关的文件均拒）、合并覆盖 `[SEND_START−5 s, SEND_START+20 s]` 且相邻间隔 ≤2.0 s；正例用 C031 真实录制夹具（2,598 行，SHA `4badf470…`）。
- 最终 SHA256（与 manifest 一致，manifest 内各出现 2 次）：controller `e79dd69d65cec49d…`、runner `f3738b213a2b8bea…`、transport `2d8a3f4d187cc786…`（未变）、funds_path `d85b8ccfd25aa1ab…`、runpack `4085c721fdabbed7…`、reconcile CLI `ad9e3e1c9c49e996…`、manifest `60359cbe84c6bbf4…`。

## C033c 一级终审（2026-10-12 ~18:18Z）——ACCEPT（取代 C033b 授权版本）
- 起因：T-021 在 step 1 被 CLI 的 `HTTPError` 阻断；T-022 只读 8 次证实根因——CLI 未设 User-Agent，rh_official 前的 Cloudflare 对 Python-urllib 默认 UA 返回 403 / `error code: 1010`（2/2），`rh-probe/1.0` 返回 200；Alchemy 5/5 为 200，tx / receipt 均为 null，pending = latest = 256。（一级 18:09Z 曾因"r011 同样是 urllib"排除 UA 假设——判断错误，C031 早有实测。）
- 改动只在 `reconcile_not_onchain.py`（`ad9e3e1c…` → `da827ee4…`）与其测试、manifest（`c033c_fix` 记录新旧 SHA）；其余 5 个授权文件 SHA 与 C033b 完全一致。
- 一级读码：`RPC_USER_AGENT = "rh-probe/1.0"` 每个请求都带；429 只对只读方法有界重试（0.5 s / 1 s，最多 2 次），其他 HTTP 状态立即 fail-closed；`RPCRequestError.evidence()` 只含端点标签 / 方法 / 状态码 / 脱敏前 200 B，不含 URL 与凭证；新增 r011 `redact` 导入只依赖标准库，一级已验证可导入。
- 一级实跑：reconcile 36 passed；r011 30 passed；r028 38 passed；`ops/c2/liq/tests/ -k 'not real_cadence'` 48 passed, 1 deselected。
- 最终授权 SHA：controller `e79dd69d65cec49d`、runner `f3738b213a2b8bea`、transport `2d8a3f4d187cc786`、funds_path `d85b8ccfd25aa1ab`、runpack `4085c721fdabbed7`、reconcile CLI `da827ee478876a57`、manifest `462220085fa15543`。

## C033d + T-025 演练 一级终审（2026-10-12 ~19:25Z）——ACCEPT，可交用户授权
- 新机暂存演练（`ops/t2/liq/REPORT-T025.md`，提交 6c08c9ea）：29/29 闸门 PASS、34/34 SHA PASS；只读预飞 nonce 256/256、chainId 4663、key_opened=false；停在 `execute_fund_subrun` 前；共享 journal 前后 SHA 不变。演练中暴露并修复：暂存包缺 `feed_recorder.py` / `r029_offline_decoder.py` / Keccak 回退（已入 `RUNTIME_DEPENDENCY_SHAS` 与 manifest）、系统 Python 缺 `eth_account`（改用长录制同一 venv）。
- 一级核对：controller 本次只新增依赖 SHA 校验（更严）；三份依赖实际 SHA 与 pin 一致；实跑 reconcile 36 / r011 30 / r028 38 / liq 59 passed（1 deselected）。
- 演练未覆盖（需真跑才能验证）：真实官方 feed 连接、真实钱包锁与 C006 抢锁、停 / 重起长录制。16:16Z 实跑已走通过 feed 连接与 ARM；C006 现无输入。
- 最终 SHA：controller `112e91270a179a59`、runner `f3738b213a2b8bea`、transport `2d8a3f4d187cc786`、funds_path `d85b8ccfd25aa1ab`、runpack `4085c721fdabbed7`、reconcile CLI `da827ee478876a57`、C028 生成器 `2840f2cfaec58d22`、manifest `a0691f89073d94a3`。

## T-027 一级审（2026-10-12 ~19:52Z）——ACCEPT；授权原文改版（取代 C033d 版）
- live controller config `/home/ubuntu/ohio_research/c020-t027-20261012T1948Z/output/c020-live-controller-config.json` SHA `17458b496abc5aef…`（生产锁 liq-feed.lock / probe-wallet.lock）；fund config `78ea024a4925742e…`；与 rehearsal config 仅 7 个路径键不同；用该 live config 原地 `--rehearse` 29/29 PASS；nonce 256/256；journal SHA 不变。
- 一级原文错误更正：控制器接管录制（停外部长录制 → 同一 feed 自录 → 批后继续录 ≥24 h），第④步改为"批后确认控制器录制在持续写入"，不再要求"重起长录制"。

## C034 + T-030 + T-031 一级终审（2026-10-12 ~21:15Z）——ACCEPT，授权原文改版（取代所有旧版）
- T-028 偏离根因（C034）：候选 runner 的 `_choose_routes()` 未消费 `route_arms`，退回硬编码 `R028_ROUTES=(eira_az3, blockrazor_us)`；已改为逐 nonce 取 route_arms + 发送入口二次断言 + controller 启动前路由授权闸 + 演练逐笔路由表。
- T-030：预算无漏算（carry \$0.0627742 + shared \$0.0011714 = \$0.0639457），仅补显示；controller → `73b7e507`。
- T-031：manifest `d659103e` 登记新 controller；新机 32/32 SHA、30/30 闸 PASS、20/20 rh_official、预算合计显示正确、nonce 257/257。
- 一级实跑：runner 40 / reconcile 36 / r011 30 / liq 63 passed；20 笔 real_cadence E2E 1 passed（610 s，C034 版）。
- 最终 SHA：controller `73b7e507d50915f7`、runner `e194f6471193a86e`、transport `2d8a3f4d187cc786`、funds_path `d85b8ccfd25aa1ab`、runpack `4085c721fdabbed7`、reconcile `da827ee478876a57`、generator `7ebb346b7856f2e2`、manifest `d659103efdbfb164`；live config `…/output/t031/c020-live-controller-config.json` `53f6ab8a1c0a2931`、fund config `25c02b44abbdeeca`。

## C037-R2 一级终审（2026-10-13 ~05:20Z）——ACCEPT，授权原文 v4
- 一级新机直验：live config `444c6819`（生产锁两条）、live 账本 `02bdfef0` through_utc=2026-10-13T00:00:00Z、workspace controller `ff044a63`；演练输出含 live 账本直验闸（carry \$0.0627742 + shared → 合计 \$0.0639457）。
- 一级本地实跑：runner 40 / reconcile 36 / r011 30 / liq 66 passed（1 deselected）；manifest `4d5032b7` 登记 controller `ff044a63`。
- v4 原文须在 2026-10-13 UTC 内执行；跨日须先重建账本再授权。
