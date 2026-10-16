[DONE] T545

# T545：R4 原生账本 SHA 锚与串行 nonce 窄修

## 结论

已在新候选中完成 T545 窄修和离线回归。候选保持生产关闭状态，结论仍为 **NOT_READY**；本轮未做生产只读检查、未读取真实 signer、未取生产钱包锁或写生产账本、未连接官方 RPC/feed、未 SSH、未签名或发送。非作者 delta review 和最终 A 类审查尚未完成。

## 基线与候选

- 唯一基线：T538 候选 `candidate-r4-native-authority-t538-20261016T165304Z`，T538 根 `SOURCE-MANIFEST-T538.json` SHA-256 为 `3bc01b6318cc2b11dac41726221645b146bae8df257eab99174372e4e6856d09`（50 项）。
- 新候选：`candidate-r4-two-attempt-native-anchor-t545-20261016T170942Z`。T545 源清单 SHA-256 为 `e379510e5bfc6dcd8f38527feaa4ffe5e1f607cbeccf56c877ac24f0bbb365a0`（51 项）；完整输出清单另列根目录全部文件和原始测试产物。
- 相对 T538 的代码差异限定在 5 个修改文件和 1 个新增测试：`src/arb_runtime_adapter.py`、`test_t500_native_rebase.py`、`test_t506_r4_policy_and_tightening.py`、`test_t518_native_loader_authority.py`、`test_t538_nonce_authority.py`、`test_t545_two_attempt_serial_sender.py`。逐文件补丁见 `DIFF-T538-to-T545.patch`；对 T518 的完整差异见 `DIFF-T518-to-T545.patch`。
- 冻结原件 pin 未变：native ledger `62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59`，bridge `d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9`，R2 sender `98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262`，early smoke `9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd`。其它 pin 和两条 bridge fixture hash/长度见 `FROZEN-PINS-T545.json`。
- 原 11 行 native ledger 副本 SHA-256 仍为 `b1a090720174fb1b90ad14b037f78b94d66cb78bfe28be4843be5278f3b5d41a`。测试通过显式离线 artifact mapping 使用原始 fixture；它不代表当前生产账本。

## 行为与测试证据

R4 扩展账本以 native 原始字节 SHA 锚定 genesis；严格重放 extension，只允许已签名期望 tx hash、匹配提交 tx hash、确认回执闭环后推进 nonce。Native 状态仍由冻结 `NativeWeiLedger._load()` 提供；不修改 native/evaluate、冻结发送原语、wei 帽或资金规则。active coordinator 的读取、readonly preflight、持锁后 snapshot、签名字典、提交和 settlement 都使用同一验证的 extension 进度。具体导入和行号见 `CALL-GRAPH.md`。

最终完整回归为 70 tests，exit 0；T545 的真实共享 `ArbCoordinator.send_once` 合成服务测试连续完成两笔，签名 stub 收到 nonce `[320, 321])，链上 mock nonce 观测按 `320/320` 后 `321/321` 变化。Extension 最终 next nonce 为 322；native 仍为 nonce 320、累计 `70810646466000 wei`，原始 SHA 未变。两笔合成 fee 各计 21000 wei，extension 累计及当日费用各只增加 42000 wei；没有把 synthetic 锁或 ledger 写入生产路径。

负例覆盖 external latest=pending=321 而 extension 仍为 320、latest 与 pending 不一致、native 原始 SHA 变化但解析数值相同、extension 未闭环/UNKNOWN/跳 nonce、错误 signer/receipt 绑定、缺失或类型不明 nonce。完整测试名和断言在候选测试源码及原始 stderr 中。

固定提交路径核对：`ArbCoordinator.send_once` 在未注入 `submit_post` 时走 `official_submit_post`，再进入冻结 `R2Submitter`；源码不是死码。T545 集成回归在该默认分支边界注入仅映射到 127.0.0.1 的假服务，断言固定官方 URL/UA、无 Authorization、8000 ms、一次提交且无重试；继承测试也覆盖显式 callback 与 `post=None`。这不是生产 transport 调用。

最终原始回归目录：`raw-tests/T545-run-1ybk7x6a`。其 exit 记录为 70 tests/0；socket guard 记录外部尝试 0、127.0.0.1 loopback 连接 36、请求 nice 10、4 GiB 上限。stdout 原件为空（测试 runner 输出保存在 stderr）；stdout/stderr/exit/egress 的 SHA-256 依次为：

- `stdout.raw`：`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`
- `stderr.raw`：`0238be2a0baabcb45b8a375f4831010c4fe9472ffcef7537f4027137178f33f6`
- `exit.json`：`5b90664e3e7bf40b4c9beaa37fa873fedea90c9571c4a83d1982ae2838351ff2`
- `egress.json`：`1ff5415f1fb2952edb4bd0e0fe5228783cc3649942c784b2c211bdf381364cd1`

开发迭代中的 7 个失败 raw run 以及 2 个没有 exit 文件的空 run 目录均保留，未清理或覆盖；最终通过轮次单独列明，所有可用原始 stdout/stderr/exit/egress 均收入输出清单。

## 限制与后续审查

历史 bridge 样本的绑定 hash/长度回归仍通过，但其 V2 非空 pool key 被冻结 sender decoder 拒绝；两笔 coordinator 串行闭环因此使用 frozen bridge builder 生成的明确 synthetic、当前 sender 支持的 keyless 测试记录。它只证明 nonce 状态机，不使历史两条样本自动成为可发送候选。不得据此扩大路由或改写原始 calldata。

T542 的旧审查不能覆盖本次 delta。尚缺非作者复审、最终 A 类完整审查、生产主机源文件可用性逐 SHA 核验、6 小时证据、POSTHOC 门槛、最新 nonce 对应日 proof/最终绑定和用户当前批次授权；本轮没有据此生成授权或作 READY 声明。生产保持只读/禁用。

## 产物索引

- 候选源码：`candidate-r4-two-attempt-native-anchor-t545-20261016T170942Z/`
- 清单、冻结 pin、差异、调用图、限制：本 OUT 根目录
- 原始测试：`raw-tests/`
- 测试运行器：`run_t545_tests.py`
- 完整文件清单：`OUT-MANIFEST-T545.json`
