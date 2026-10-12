# C033d 授权版本内 runner SHA 绑定矛盾（T-023 阻断）——执行器 codex t2-liq；只写代码+测试，不部署不发送

事实（c2 18:3xZ 核实）：
- controller e79dd69d `ops/c2/liq/c020_controller.py:12` `ACCEPTED_RUNNER_SHA256 = 99f9b550…`（不可变旧 runner），:43 不一致即 `C020Blocked`；
- manifest `runner_sha256_required = 99f9b550…`；
- 仓库候选 runner `scripts/liq_wsnet/r028_trigger_runner.py` = f3738b21…（含 C032/C033b 的修复）。
- 风险：若仍指向不可变 runner 99f9（其 src 树里带旧 r011 / funds_path），C032 的空闲连接重建与错误可观测、C033 的 RECONCILED 终态识别都**不会生效**，很可能重演批 1 的发送失败。

要求：
1. controller 的被接受 runner SHA 改为 f3738b21…（或改为从 manifest 读取，manifest 本身由 SHA 钉住；二选一，说明理由）；manifest 的 `runner_sha256_required` 同步改为 f3738b21…。
2. controller 在激活前还要校验 runner 同目录树里实际被 import 的配套模块 SHA：`r011_send_prepare.py` = 2d8a3f4d…、`r028_funds_path.py` = d85b8ccf…、`r046_runpack.py` = 4085c721…（按 manifest），任一不符即 `C020Blocked`。防止"runner 对、旁边模块是旧的"。
3. 部署说明（写进报告，不执行）：新机上的 runner_path 必须指向一套完整的候选 src 树（上述 4 个文件 + 其余未改文件按 manifest SHA），不得混用 probe-timed-06151d32 旧树。
4. 测试：
   - runner SHA = f373 → verify 通过；= 99f9 → 拒绝；
   - 配套模块任一被换成旧版 → 拒绝；
   - 真实 journal（含 RECONCILED_NOT_ONCHAIN 的 nonce 256 行）下，controller 认定 nonce 256 已释放、下一笔从 256 开始；
   - 4 组回归贴尾行：reconcile、r011、r028、`ops/c2/liq/tests/ -k 'not real_cadence'`。
5. 交付：报告追加到 `ops/c2/liq/REPORT-C033.md` 的 C033d 节，写清新 controller / manifest SHA（其余 SHA 应不变）。notify c2-liq。之后 c2 复跑 → 一级审 → 一级重拟授权 → 用户本人授权。

## 一级 18:32Z 补充（以 INBOX 末节「T-023 … → C033d」为准，与上文合并执行）
- 钉住旧 runner 99f9 的"当前要求"共 4 处，全部改为 runner 文件的实际 SHA：
  - controller `c020_controller.py:12`
  - manifest `c020-stage-manifest.json:238` `runner_sha256_required`（:5 / :47 / :110 是历史记录，保留并注明"已被 C032b/C033 取代"）
  - 生成器 `ops/c2/liq/feedguard/make_c020_batch1_config.py:25`
  - 模板第 5 行
- **一致性测试**：controller pin == 生成器 pin == 模板 pin == manifest `runner_sha256_required` == `scripts/liq_wsnet/r028_trigger_runner.py` 实际 SHA，任一不等即失败。
- **离线走一遍部署和预飞路径上的全部 SHA 校验**：`verify_accepted_runner()`，以及 controller / ProductionBackend / stage-budget 中所有 sha 比对。用将部署的确切文件集合，输出表格"校验点 / 期望 / 实际 / PASS"写进报告，证明不会再撞第二处。上文第 2 条（同树 r011 / funds_path / runpack 校验）的结果也列进这张表。

## C033d 追加（c2 18:5xZ，落实一级 18:45Z"暂存环境全链路演练"硬要求）——新增 `--rehearse` 模式
原因：`run()`（c020_controller.py:328-345）在激活前要过 `check_feed_processes_and_lock()`（长录制持锁，必拦）和 `start_single_feed_and_recorder()`（连官方 feed）；`prepare_fund_subrun()`:480 又要求 `feed is self.feed`。要在**不停录制、不连官方 feed** 的前提下演练到最后一道闸，需要演练模式。
- `--rehearse`：与 `--activate` 走**同一个** `run()` 路径，只有以下差异：
  - feed 锁路径改为暂存目录内的独立锁（不碰生产 `liq-feed.lock`）；
  - `start_single_feed_and_recorder` 换成连本地 mock feed 服务器（复用 C011 mock / 回放 golden fixture，127.0.0.1，零外网），返回的对象作为 `self.feed`；
  - 钱包锁用暂存路径（不和 C006 抢锁）；
  - journal 以只读方式打开共享 journal 做 ledger / 终态汇总（不写入任何行）；
  - 其余全部照真实：C028 生成器的配置、凭证文件引用（只引用不打印）、`r046_refresh_preflight` / canonical + rh_official 只读预飞 RPC（带 UA）、stage-budget、证据绑定、nonce 256 RECONCILED 识别、全部 SHA 校验。
- 停在 `execute_fund_subrun()` 调用之前，**不加载 key、不签名、不发送**；输出全表 JSON：每一道闸"名称 / 期望 / 实际 / PASS|FAIL"。
- 测试：rehearse 与 activate 的闸门序列在 execute 之前逐项一致（断言同一函数列表）；rehearse 模式下任何代码路径都不可能调用 sign / send（打桩断言 0 次）；rehearse 不写共享 journal（文件 SHA 前后相同）。
