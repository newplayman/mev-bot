# REPORT-C031 C020 batch1 实跑（16:16Z，约 40 s）只读诊断 — c2-liq 16:30Z（顾问 #8 核查清单）

数据：新机 shared journal 第 92–158 行、activation-20261012T1615Z、c020b1 录制（`codex-t2/c2liq/c031/data/`，配置已脱敏）；只读 RPC 在新机上发出（16:24–16:26Z）。未发交易、未连 feed。agy C031 的离线分析在跑，作交叉核验。

## ① nonce 256 能否释放（顾问 #8 ① 四条）——**四条全部满足**
1. 距 SEND_START（16:16:46.582Z）已超过 120 s（16:24:49Z 核查）。✔
2. `eth_getTransactionByHash(0x228af42b…)` 与 receipt：rh_official = null；家庭节点（Tailscale，`eth_syncing=false`，head 86,812,419，块龄 3 s）= null。✔
3. nonce pending / latest：rh_official 256/256，家庭节点 256/256；余额 0x6bb45baa71b7b 未变。✔
4. 批次录制 `feed-20261012T16-0000.jsonl.gz`（16:16:39–16:17:16Z，2,598 条）中查无此 hash，也没有 from=探针 EOA 的交易。✔
→ 可以释放。按顾问意见，若复用 256，第一笔用同 nonce 的零值替换交易（本批本来就是零值自转账，符合要求）。

## ② 57 个 TRIGGER_STALE——**闸门正确工作，不是缺陷，也不是 feed 历史积压**
- 原因分布：`ARRIVED_BEFORE_ARMED` 43 个、`AGE_GT_50MS` 14 个（age 52–5,892 ms，p50 2,563 ms）；**seqdiff 全为 0**。event_seq 86,807,612–693，录制首条 seq 86,807,610，序号连续。
- 机制：feed 在 16:16:39Z 连上，runner 约 16:16:45Z 才 armed（预签名准备），中间约 6 s 的事件进了队列；armed 后按"到达早于 armed"或"年龄 >50 ms"逐条丢弃（runner `stale_reason` 257–270 行）。积压排空后，第一个新鲜事件（age 34 ms，seqdiff 0）在 16:16:46Z 正常触发。
- 对顾问 #8 ② 的意见：若改成只看序号或块号差，这 43 个排队数秒的事件（seqdiff=0）反而会被当成新鲜事件放行，会**更差**。建议保留现有时间闸门，改的是**激活顺序**：先 arm 或预签名完成，再连 feed；或者 arm 时把队列一次性清空并只计数，不逐条写 journal。根治仍是 C030（长录制分流，不再临时连 feed）。

## ③ rh_official 没收下这笔交易——**交易没到达节点；具体原因因代码吞掉了异常而无法确定**
- 时间线：SEND_START 16:16:46.582 → `UNKNOWN errorclass=route_send` 16:16:46.592（**约 10 ms**，不是超时）→ 30 s 后 receipt_timeout → runner `_recover` 判 "canonical outcome UNKNOWN; nonce remains reserved"，fail-closed（controller.log）。
- 响应体未记录：`r028_trigger_runner.py:902-906` 的 `except Exception` 只记 `errorclass="route_send"`，并以 `from None` 丢掉异常；transport `r011_send_prepare.py:405` 对 HTTP ≥400 抛 `HTTPError(..., None)`，不读响应体。
- 已排除：
  - chainId 4663 ✔；
  - base fee 0.0202 gwei < maxFee 0.05 ✔；
  - gas_limit 30,762 ≥ estimateGas 21,000 ✔；
  - nonce 来源（rh_official 与家庭节点都是 256）✔；
  - UA：transport 用 `rh-probe/1.0`（r011:29），16:26Z 用同 UA 读 rh_official 返回 200（Python 默认 UA 返回 403 / 1010）。
- 仍可能（10 ms 级快速失败）：
  - (a) Cloudflare 对新机 IP 上的 `eth_sendRawTransaction` 拦截（403 / 1010 / 429）——只读方式验证不了；
  - (b) 复用了已被对端关闭的 keep-alive 连接，发送只给 1 次尝试（r011:351 `attempts = 1 if is_send`）。
  - 历史上 rh_official 成功结算过 2 笔（旧机 IP，budget-carry-settlements）。
- 修复建议（交 codex）：
  - route_send 的 journal 记录异常类、HTTP 状态、响应体前 512 字节和耗时；
  - 发送前若连接空闲超过 N 秒就重建连接（不重发同一笔）。
  - 若要直接验证 (a)：发一个非法字节的 sendRaw 请求（不是交易），或重发零值交易——属于发送端动作，须用户授权。

## ④ 批后长录制——**未重起**
- 16:26Z 核查：新机上没有 r040-rust-feed / r046_runtime 进程，长录制自 16:17:16Z 起中断（超过 9 min，超出 2 min 规则；当时 feed 会话不足 300 s，feedguard 有退避）。按一级规则 c2 只报告，不向 t2 下指令。

## agy 交叉核验（C031，执行器 agy flash-high，16:5xZ 验收：部分接受）
- 接受：STALE 判据、阈值与 file:line；分布与 c2 一致（43 + 14，seqdiff 全 0）；"预签名约 6.17 s 导致 armed 滞后、队列积压"；UNKNOWN 路径（runner:904-907、:963-965）；录制中查无该 hash（2,598 行）；新增发现 r011:451 / :466 也丢弃错误信息（已补进 C032 spec）。
- 驳回：修复建议①"移除时间闸门、改为 seqdiff>1"——本次 seqdiff 全为 0，照此改会放行 6 s 前的事件；保留时间闸门，改激活顺序 / armed_seq 截断（C032 ③）。
- 更正：④录制已于 16:27:43Z 恢复（一级告知）。

## 一级补充：③(a) 网关拦截已排除（2026-10-12 ~16:34Z，用户"同意 A"）
- 新机向 rh_official 发 2 个请求（UA `rh-probe/1.0`）：只读 `eth_chainId` → HTTP 200、`0x1237`；不合法的 `eth_sendRawTransaction("0x00")`（不是交易）→ HTTP 200、JSON-RPC error `-32000 typed transaction too short`，耗时约 30 ms。→ 新机 IP 的 sendRaw 能到达节点并被正常处理，**不是 Cloudflare 拦截**。
- 结论：10 ms 级的快速失败最可能是 (b) 复用了已被对端关闭的 keep-alive 连接、发送只给 1 次尝试。C032 的 ②（发送前空闲连接重建）对症，①（记录异常详情）用于下次确证。
