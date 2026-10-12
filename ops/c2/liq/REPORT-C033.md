[DONE] C033d（C033b/C033c 记录见下文）

## 结果

C033 核对 CLI 与 append-only 终态仍按原审查条件工作；本节记录 C033b 修复及最终复测。未部署、未连 RPC/feed/SSH、未签名发送、未写生产 journal。

`PRE_ARM_DRAIN` 已加入 `AppendOnlyJournal.ALLOWED` 与 `AsyncAppendOnlyJournal.DRAIN`。真实 runner + `AsyncAppendOnlyJournal(AppendOnlyJournal)` 测试确认 `ARMED` 和 `PRE_ARM_DRAIN` 落盘；AST 静态守卫确认 runner/controller 写入 R028 journal 的状态字面量均在 ALLOWED 中。R011 的 `INVALID`、`LOSS_ACK`、`ROUND_INVALID_SETTLED` 属于 `SafetyJournal`，不进入 R028 journal。

录制核对支持重复 `--recording`；仅接受完整封口的 gzip/plain JSONL。合并文件须连续覆盖 `[SEND_START−5s, SEND_START+20s]`，任意相邻间隔 ≤2.0s，且窗口内无目标 hash / EOA 命中；缺口、截断或无关文件 fail-closed。N=20s、G=2.0s 由 C031 真实录制 2,598 行确定：覆盖 −6.826104356s 至 +30.520098382s，窗口最大间隔 0.296084969s。

真实夹具 `tests/fixtures/c033/feed-20261012T16-0000.jsonl.gz`：285,910 bytes，SHA256 `4badf470bd8bf02f02651802faf54705b4cbad0593675ee84a9d5fb5febc75cc`。原始录制未修改。

## C033b 文件 SHA256

- `scripts/liq_wsnet/r028_funds_path.py` — `d85b8ccfd25aa1ab82c0e0e1ac3de071aa5175299ed87262eac446147a3a4f20`
- `scripts/liq_wsnet/reconcile_not_onchain.py` — `ad9e3e1c9c49e996ba5194bb39b576ce1f412cf08e1de7f4dbbaa98991d48a39`
- `tests/test_reconcile_not_onchain.py` — `6b4e23cfef6c474175bb463d70244383d67fb8df02371b9c6b68dfb2e08e181b`
- `tests/test_r028_trigger_runner.py` — `d59c7675ff01baf79699cb6f8a4f5c4d898f6608c6d0abd53df376c3365c51d6`
- `ops/c2/liq/c020-stage-manifest.json` — `60359cbe84c6bbf47f1d39741669ee86d2386e67fec71866c1e93b7bea34f0de`

manifest 保留 C032/C032b/C033 内容并追加 C033b SHA 与结果；C033b 未改 runner/controller 源码，C032b transport 与不可变 accepted runner 未改。

## 四组最终回归尾行

```text
python3 -m pytest -q tests/test_reconcile_not_onchain.py
32 passed in 0.14s

python3 -m pytest -q tests/test_r011_send_prepare.py
30 passed in 0.44s

python3 -m pytest -q tests/test_r028_trigger_runner.py
38 passed in 1.24s

python3 -m pytest -q ops/c2/liq/tests/ -k 'not real_cadence'
48 passed, 1 deselected in 36.68s
```

`git diff --check` 通过。等待 c2 复跑与一级审核；通过后仍须用户本人对新 SHA 重新授权，才能另行核对并写入 nonce 256 终态。

## C033c（T-022 诊断与只读 RPC 错误处理修复）

T-022 在新机完成 8 次只读 RPC 调用（间隔 ≥1.2 s）。`rh_official` 的默认 UA 对 `eth_blockNumber` 与 `eth_getTransactionByHash` 均返回 HTTP 403 / `error code: 1010`；显式 `User-Agent: rh-probe/1.0` 的 `eth_blockNumber` 返回 HTTP 200。Alchemy 五个请求均 HTTP 200，tx/receipt null，pending/latest `0x100`。未打印凭证，未签名、发送或写 journal。独立诊断详见 `ops/t2/liq/REPORT-T022.md`。

修复 `reconcile_not_onchain.py`：每个请求显式设置 `rh-probe/1.0`；HTTP/URL/超时错误携带 endpoint label、method、状态码（可用时）与最多 200 B 的 r011 规则脱敏响应片段，CLI 以 JSON 输出到 stdout；仅对 READ_METHODS 内的 HTTP 429 最多重试两次，退避 0.5 / 1.0 s，其余状态立即 fail-closed。启动时检查 endpoint env 与 Alchemy bearer 文件引用，不输出凭证或含 key 的 URL。

## C033c 文件 SHA256（旧 → 新）

- `scripts/liq_wsnet/reconcile_not_onchain.py` — `ad9e3e1c9c49e996ba5194bb39b576ce1f412cf08e1de7f4dbbaa98991d48a39` → `da827ee478876a57ba255002ec14fa485fe0058bc996def214a54e07f60eeba9`
- `tests/test_reconcile_not_onchain.py` — `6b4e23cfef6c474175bb463d70244383d67fb8df02371b9c6b68dfb2e08e181b` → `74cae4a4eadb9cad3bb6dfcdf24b3bdece7ad12c39f690df076e8af9c189a858`
- `ops/c2/liq/c020-stage-manifest.json` updated with T-022 results, retry policy, test tails and old/new SHA.
- manifest SHA256: `60359cbe84c6bbf47f1d39741669ee86d2386e67fec71866c1e93b7bea34f0de` → `462220085fa15543466b1d3f5e62b6c732f0f2a4fedb03b8085412e96898f367`

## C033c 四组回归尾行

```text
python3 -m pytest -q tests/test_reconcile_not_onchain.py
36 passed in 0.18s

python3 -m pytest -q tests/test_r011_send_prepare.py
30 passed in 0.51s

python3 -m pytest -q tests/test_r028_trigger_runner.py
38 passed in 1.27s

python3 -m pytest -q ops/c2/liq/tests/ -k 'not real_cadence'
48 passed, 1 deselected in 37.19s
```

## C033c 用户授权执行记录（2026-10-12T18:18Z 授权）

Step 1 已完成：C033c reconcile CLI 在目标机对旧 run / nonce 256 读取两端证据并 append `RECONCILED_NOT_ONCHAIN`。两端 tx / receipt 均 null，pending/latest 均 256；SEND_START 年龄 7818.846618 s；C031 录制文件 2,598 行、0 命中、最大间隔 0.296084969 s。详见 `ops/t2/liq/REPORT-T023.md`。

Step 2 前停止：授权 controller `e79dd69d…` 内 `ACCEPTED_RUNNER_SHA256` 与 manifest `runner_sha256_required` 均固定为 `99f9b550…`，本轮授权 runner 是 `f3738b21…`。controller 的 `verify_accepted_runner()` 会拒绝该 runner，故未部署、未跑 stage-budget / ProductionBackend 预飞，也未停长录制或启动 batch1。新机长录制 PID `1137834/1137836` 保持运行；未签名或发送。

## C033d（T-023 SHA 绑定修复与离线部署 / 预飞核对）

四处当前 runner pin 已统一为实际候选 runner SHA `f3738b213a2b8beabf53c409eb1d42ebd0907661b863917f865bf3cf6249f974`：controller、manifest `runner_sha256_required`、batch1 配置生成器、C020 配置模板。manifest 的 C024/C032/C033 历史 `99f9b550…` 值保留，并在 `historical_runner_pin_superseded` 注明已由 C032b/C033 候选 runner 取代。模板 `runner_path` 指向新的 `c020-c033d-candidate/src/` 树；部署时须将完整候选 `src`（runner、r011、funds_path、runpack 及 manifest 其余文件）放在该目录，不得复用 `probe-timed-06151d32` 旧树。

`verify_accepted_runner()` 现在同时检查 runner 与同树 r011 / funds_path / runpack SHA；如进程缓存了其他目录的配套模块，也 fail-closed。真实 ProductionBackend 的预飞路径继续调用该校验，runner 与 config SHA 需一致。测试确认当前候选通过，旧 immutable digest `99f9b550…`、三种配套模块哈希不匹配、以及其他树的缓存导入均拒绝。C020 正例以真实 C033 journal 终态 `RECONCILED_NOT_ONCHAIN` nonce 256 为历史输入、fake rh_official transport 返回 pending/latest 256；后续 20 笔均从 nonce 256 开始，全部网络与签名边界为离线 fake。

### 离线部署 / 预飞 SHA 矩阵

| 校验点 | 期望 | 实际 | 结果 |
|---|---|---|---|
| controller 当前 runner pin | `f3738b213a2b8beabf53c409eb1d42ebd0907661b863917f865bf3cf6249f974` | 同左 | PASS |
| generator `RUNNER_SHA256` | `f3738b213a2b8beabf53c409eb1d42ebd0907661b863917f865bf3cf6249f974` | 同左 | PASS |
| C020 template `runner_sha256` | `f3738b213a2b8beabf53c409eb1d42ebd0907661b863917f865bf3cf6249f974` | 同左 | PASS |
| manifest `runner_sha256_required` | `f3738b213a2b8beabf53c409eb1d42ebd0907661b863917f865bf3cf6249f974` | 同左 | PASS |
| 候选 `r028_trigger_runner.py` 实际 SHA | `f3738b213a2b8beabf53c409eb1d42ebd0907661b863917f865bf3cf6249f974` | 同左 | PASS |
| `verify_accepted_runner()` | runner + 3 个配套模块均匹配 | 返回 `f3738b213a2b8beabf53c409eb1d42ebd0907661b863917f865bf3cf6249f974` | PASS |
| 同树 `r011_send_prepare.py` | `2d8a3f4d187cc7863ae86aa72b782477fab690c9d6141eec35f8d2edfaa58d28` | 同左 | PASS |
| 同树 `r028_funds_path.py` | `d85b8ccfd25aa1ab82c0e0e1ac3de071aa5175299ed87262eac446147a3a4f20` | 同左 | PASS |
| 同树 `r046_runpack.py` | `4085c721fdabbed755d6db8411148daf04eb06695b25bd35f27cfe77d1b92616` | 同左 | PASS |
| controller `verify_v2()` `feed_conn_guard.py` | `fe7d9e35aa1845a1d33c9da940c6c884efdcc0e74d25d0aee898cf0ee4a439a6` | 同左 | PASS |
| controller `verify_v2()` `feed_spill_queue.py` | `9c9c8de1c1321d3765a3b25c4c2e18fe5ebda333a43111fc9cbc841519e3dacd` | 同左 | PASS |
| controller `verify_v2()` `r028_feed_provider.py` | `210568effea4a3d04ed6bd19220357ec59950cb9f67fe87b6a6dc3479fc40dc5` | 同左 | PASS |
| controller `verify_v2()` `r040_sidecar_provider.py` | `f0f4cc44d8168e270e0a13b038c7366dcb050a4fd82ea632b8b49d08d3ac3151` | 同左 | PASS |
| controller `verify_v2()` `r046_recorder.py` | `0bf21cb6add351f048a1a067177ba0b4b63a5bca2cb5252528e82853094e1e60` | 同左 | PASS |
| controller `verify_v2()` `r046_runtime.py` | `95d2f868205e7107531f1ce0161aef9fcff415c5680e7fb7b8c1a3c22380838c` | 同左 | PASS |
| controller `verify_v2()` `r046_triggered_mode.py` | `f365828d31d8404c6b33ff54f58535e8d4e886c019102ab5ca4d1cbb77d67123` | 同左 | PASS |
| generator accepted template input | `82c6ed01883f025b647e34a424bf2545028d9b1618c567984717d230944a2fbf` | 同左（root staging copy） | PASS |
| generator accepted registry input | `407f9c8c47bbe571d19c809ec98f76c24931056777bf836b03ed48667f140a1f` | 同左（root staging copy） | PASS |
| generator accepted pool evidence input | `f3c8a8a82bb34feeb0e36721aaf89aa4932dfadc6f737ab95dca1785d655d1bb` | 同左（root staging copy） | PASS |
| controller CLI runner/config binding | `runner_sha == config.runner_sha256 == f3738b21…` | offline `--verify-only` returned `READY_FOR_ROOT_REVIEW`, 20 `rh_official`, 0 ms; `network=false`, `signing=false`, `broadcast=false` | PASS |
| ProductionBackend proof runner binding | `runner_sha == config.runner_sha256 == f3738b21…` | offline fake E2E completed in liq suite; preflight proof pin and recheck both resolve to f3738b21… | PASS |
| ProductionBackend R040 binary comparator (fake fixture only) | `1a13219717f054087cd885f0d0689f8682e7081b39d38f8f53c4b1eaf3453527` | same local fake-binary SHA | PASS |
| stage-budget imported runner | `f3738b213a2b8beabf53c409eb1d42ebd0907661b863917f865bf3cf6249f974` | same repo-root `PYTHONPATH`, helper PASS; ledger validator today / cumulative `$0` / `$0` | PASS |

R040 二进制的模板期望 SHA 为 `4e935986ce27694fcf037d76450897040dc3a275ce3e9036543278dce5c8bb25`，但该已审二进制不在本机只读 staging 三文件中，因此没有把远端实际二进制写成离线 PASS。ProductionBackend 的二进制 SHA 比较仍由 fake 本地二进制测试覆盖；root 部署时仍须对 recorder-pack 中的已审二进制实算并匹配该 SHA。`--verify-only` 及 stage-budget 使用隔离临时输入，不读取生产预算/journal，也不表示新机 fresh 预飞已完成。

### 文件 SHA256（C033d 前 → 当前）

- `ops/c2/liq/c020_controller.py` — `e79dd69d65cec49d10b54ccb71761fd175d4544b63dd7fc6bd153595ab2d9c6e` → `0564ce1e4a501e2e01a8256a1b2ed4f6c7b6c820886f413607cceb4fd95d14d6`
- `ops/c2/liq/c020-stage-manifest.json` — `462220085fa15543466b1d3f5e62b6c732f0f2a4fedb03b8085412e96898f367` → `92e693888fbb31aa197ecd7ada9693de4ab843b36b2bb5c1b7c13edd34058bb3`
- `ops/c2/liq/feedguard/make_c020_batch1_config.py` — `b85201259ec95c293ccd6c95ab452bd9fcdb0f7dbfcecd341ba69e24b31ca5b6` → `2840f2cfaec58d227c35e70c94b6d35770c13fc6902ac45aace34f9c273771e2`
- `ops/c2/liq/c020-config.template.json` — `7b8c1954e88da256aa6d420900ab9603a9dbd177345b7c9868646f608cf17a1e` → `07dca11046b954752415e52b1fc1316ba566a00bd393834c61895aee453d0cf3`
- `ops/c2/liq/tests/test_c020_controller.py` — `f6b4eb781798c194b35a20c79c3054969b1d07999cebb6142abf3e0fdb2db824` → `1a37d6a1d0387f9735561ee217d0efcbba5189ba9eec64828e8d3d014a437817`
- `ops/c2/liq/tests/test_c020_production_e2e.py` — `f711ac90196ee2c7a0b344934b70c5ec7b68bf8739480a0745233ba68fe71686` → `e3cf43b78d002d76aa42a42cbafd29cb87a6f48d0985886554d6cd8be448bdf9`
- `ops/c2/liq/tests/test_make_c020_batch1_config.py` — `a424263ee0cbe08be20887ca676293b4a85a5ba29a350b9a5b1734397d172dee` → `ce1d6d0edd3164329fd557e319b3d3e408a48e38f96ba1e0fa4721a5c5b55b13`
- 新增 `ops/c2/liq/tests/test_c033d_runner_pins.py` — `3d8fc08647afdd86c18ea5d36c4bfac5505cdd2a9087fe7488ecfa40761f00dd`
- 未改 SHA：runner `f3738b213a2b8beabf53c409eb1d42ebd0907661b863917f865bf3cf6249f974`、transport `2d8a3f4d187cc7863ae86aa72b782477fab690c9d6141eec35f8d2edfaa58d28`、funds_path `d85b8ccfd25aa1ab82c0e0e1ac3de071aa5175299ed87262eac446147a3a4f20`、runpack `4085c721fdabbed755d6db8411148daf04eb06695b25bd35f27cfe77d1b92616`。

### 四组最终回归尾行

```text
python3 -m pytest -q tests/test_reconcile_not_onchain.py
36 passed in 0.17s

python3 -m pytest -q tests/test_r011_send_prepare.py
30 passed in 0.44s

python3 -m pytest -q tests/test_r028_trigger_runner.py
38 passed in 1.24s

python3 -m pytest -q ops/c2/liq/tests/ -k 'not real_cadence'
54 passed, 1 deselected in 36.38s
```

`git diff --check` 通过。未部署、未连接 feed/RPC、未读取凭证、未签名或广播，未写生产 journal。C033d 交付供 c2 复跑与一级审核；root 后续须以完整候选 src 树、fresh production stage-budget 和 ProductionBackend 预飞重新核验，再按新的授权决定部署步骤。

### C033d 追加：`--rehearse`（一级 18:45Z）

实现 `--rehearse` CLI，运行同一个 `C020Controller.run()` 且固定只选 batch1。使用接受的 C024 golden event fixture，loopback WebSocket 绑定 `127.0.0.1`；Rust sidecar 配置 `offline_mock=true`，其实现拒绝非 loopback URL。feed/wallet lock、record、proof、notify 与 stage-budget ledger 均在 rehearsal root；共享 journal 由 `O_RDONLY|O_NOFOLLOW` 读取，要求 nonce 256 的 `RECONCILED_NOT_ONCHAIN` 行，结束比较前后 SHA。C028 生成配置和 credential 引用仍按配置路径读取，不输出引用值。执行在调用 `execute_fund_subrun()` 前返回 `REHEARSAL_READY`，runner adapter 不加载 signer、不签名、不发送；JSON 附逐闸 `name/expected/actual/status` 表，失败也输出已过/失败闸门。

新增测试覆盖：rehearsal 与 activate 在 execute 前调用序列相同；rehearsal 中 key/sign/send 计数为 0 且 execute 未调用；只读 journal append 被拒并验证 SHA 不变。测试未启动 rehearsal CLI，也未进行 RPC、feed、凭证或新机操作。

| 文件 | C033d 追加前 SHA | 当前 SHA |
|---|---|---|
| `ops/c2/liq/c020_controller.py` | `0564ce1e4a501e2e01a8256a1b2ed4f6c7b6c820886f413607cceb4fd95d14d6` | `5f757fbbc7ddaf16cc08b63a9da162ff12d3025f04e29f024395ce499800a1d2` |
| `ops/c2/liq/tests/test_c020_controller.py` | `1a37d6a1d0387f9735561ee217d0efcbba5189ba9eec64828e8d3d014a437817` | `a6cd1c946a53bc5621d29ce300bceabcc41abd07b68eddf69758436f337a22ef` |
| golden fixture | `8ada22ada9ee381e85bd15389e2e67d93c1f5b1ddc943c8955802e9ccf00bf8a` | same |

本次复跑尾行：controller `30 passed`；reconcile `36 passed`；r011 `30 passed`；r028 `38 passed`；liq suite `56 passed, 1 deselected`。`git diff --check` 通过。旧 C033d 记录的 liq suite `54 passed` 是本追加测试前的结果。未部署、未实际运行 `--rehearse`、未连任何 RPC/feed、未加载 key、未签名/广播、未写共享 journal。
