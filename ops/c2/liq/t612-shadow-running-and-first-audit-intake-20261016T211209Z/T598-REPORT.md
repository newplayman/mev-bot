[DONE] T598 最终完整 sender 全调用链非作者审查完成

## 结论

- 完整冻结源码 verdict：**REJECT**。
- production materials：**NOT_READY**；独立下游 A 审和 T1K final binding 均未完成。
- 本任务只完成非作者静态审查、隔离复制测试和只读合成回归；实际生产动作计数为 0。未读取生产 signer、未向生产 RPC/SSH/feed 连接、未写 production ledger、未签发 FINAL-BINDINGS、未启停服务。
- 未修改 candidate、原测试、旧 root 或程序。被测树在本次记录中始终通过复本运行；workspace tracked diff 为空。没有委派。

## 身份与冻结

本会话 `CODEX_SESSION_ID=01a1466e-f8e0-7452-bbc0-5328cbbea13a`；`CODEX_SESSION_UUID` 环境变量未提供值；本轮身份探针 shell PID=25164（不是测试 PID）。任务执行器委派数 0。测试 runner PID 分开记录为 full suite 14193、targeted 15363、collect-only 20737，不作为本会话 PID。

唯一入口冻结索引为 `/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t598-t579-t595-fullchain-nonauthor-20261016T201627Z/AUTHORITATIVE-FREEZE.json`，SHA256 `643d5d0837b72e8036b26a43207fb7db8909c439edca68dfbceb79ee3d0a1874`。原作者 PID 81604 已在 `2026-10-16T20:37:10.945260+00:00` 退出，冻结器记录 exit observed=true、RC=0。候选仅为 T595 frozen `candidate-final-r3`。T579 manifest SHA256 `6764763cd8910aa2c4031533fb026e2562de69438a0701c55c1da074719768f3`；T595 manifest SHA256 `c7f2056751d75aa8f0e10d095217b25d0849da9c4af50f3795491992a9951766`。禁止从移动目录另猜 final；本审未这样做。

复验：T579 清单文件 1396/1396、root artifacts 79/79、dependency files 989/989（26 distributions）；T595 清单文件 5947/5947、root artifacts 118/118、dependency files 989/989（26 distributions）；错误 0，freeze pins 9/9 匹配。代码差分：4 修改、3 新增、0 删除。完整文件 SHA、依赖与 pins 在 `SOURCE-CHECKS.json`。

冻结 pin 全 SHA：

- native wei `62241a8a81a6f5ad4d9ad55473caaae991368981bc5a9fffeec72b0741619f59`
- early smoke `9769d9e2c921eaea229e64dd105fa0fd32c785cc9931943c946747e54a18f4dd`
- R2 sender `98ab1262c08f1e363bbda8ab5f3761249cd1fdcec1135ae9c552933787dc2262`
- create entrypoint `ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b`
- frozen bridge `d8566d32d31a94cc54f4fda220f65e74266f526b8daf190f24b0a924cc3959b9`
- native ledger rebuild `8a1a4523e659c9c18034ad26fdf7a2f7ecdf98212a2a7f9eec399a0e566c20d8`
- runtime `adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4`（14,231 bytes）
- chain id 4663；owner `0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A`；executor `0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`；required WETH `0x0bd7d308f8e1639fab988df18a8011f41eacad73`。

授权/边界原件：R7 最终用户授权 `USER-AUTH-FINAL.txt` SHA256 `7d241507a03179e2c04b24e50d4cd44c11e5725b3f1fed1f7c5ba8ce03994b8e`；T574 read-boundary approval SHA256 `014a11a6e1f46302bdcfbfbd4bfc87c4a3f99a12e6a205bdf23c01ac9cc52b2f`。后者实现 read boundary，不授权实机访问。旧 T558/566 组件 ACCEPT 未继承成整链 ACCEPT。

## 全链检查结果

入口 `arb_candidate.main` 直接委托 `r7_batch.main`。正式批量入口按每行记录绑定 T551 原文/完整 calldata，要求 `NODESTATE_WOULD_SEND` 并与同条 producer journal 的 event id、calldata SHA、sequence、signed-tx hash 一一绑定；然后由 `record_inputs.derive_intent` 读同一当前 N、紧缩 maxBlock、准备 tax scope 并保留 producer mono/boot/clock。`CALLGRAPH.md` 给出从 T570 producer 到 signer primitive、submit、receipt、native 和 arb extension ledger 的逐级路径及源码行。

T570 原件 events SHA256 `7ad173b1987d0edee93c166c1777a6296665d2fd152c62e18c48b0e94509835c`（181 rows：36 WOULD_SEND、99 FAIL_CLOSED_PRE_SIGN、46 UNKNOWN）；producer journal SHA256 `b3b6e2d454c89aae06660a3bfcda1bc0c9d5024dfde959169be60688e60981be`（36 rows）。36/36 身份和原始 bytes/hash 绑定；producer submit_attempts、broadcast_count 均为 0。36 条 route 全含 V2，候选 pure-V3 route gate 36/36 返回 `R7_NON_V3_ROUTE_REJECTED`。因此真实 NODESTATE 输入的 eligible positive 数为 0；合成完整 CLI positive 不替代生产来源。

R7 固定限制在源码和合成用例中覆盖：20 submit_started、0 probe、单次 `1e14 wei`、UTC 日 `5e14 wei`、累计 envelope `2e15 wei`、余额 floor `4e14 wei`、rollback 日帽 `3.9e14 wei`；不按 FX 转换，日帽和回滚帽分别计算。producer→签前上限为 300,000,000 ns，路线为纯 V3、2–4 腿、WETH 闭合、无 hook；只收紧 maxBlock 到 N_obs+1、deadline 不放宽。正式 sender 在 WalletLock 内执行 nonce/ledger/budget/estimate/tax refresh/reserve/sign/submit/receipt 闭环，提交一次且 UNKNOWN 停止；receipt 要求至少 15 confirmations，closeout 要求 nonce+1 和 balance delta 等于实际 fee。相关限定不等于本机 Mac 计时具备 Linux 生产 <=300ms 证明。

## Findings

1. **F-001 / REJECT：status=0 回滚在正式 batch 输出被改成 `settled`。** `arb_runtime_adapter.py:2149-2153` 返回 `settled_rollback`；`r7_batch.py:476-477` 无条件覆盖顶层 status 为 `settled`。nested settlement 与 ledger 仍有 status=0，所以这是正式输出分类失真，不是账本状态被覆盖。反例源行命令 stdout `STATUS-FINDING.reproduce.stdout.raw` SHA256 `35add1363aa7b82540af814c1fb7d722a23795e5aa7bb795a640f04f8b032a63`、RC=0；源 SHA 在原件中。
2. **F-002 / REJECT：扩展账本 genesis 320 没有正式完整 CLI bootstrap 调用。** `ArbExtensionLedger.initialize` 有实现，但 live CLI `_verify_extension` 只 load 已有 ledger；直接 initialize 调用来自测试，测试 fixture 在 CLI 前完成初始化。production extension ledger 路径为 null。`rg` 调用点原输出 `SOURCE-GENESIS-CALLSITE-FINDING.raw` SHA256 `f3713b6c262813e639b06b49e6eaa67ab7f8d1529929add3e945d052da014760`。因此“CLI 自身 genesis 320→settled 321”的完整闭环尚无证据；合成 coordinator 双笔测试覆盖了已初始化 ledger 上 320→321。
3. **F-003 / REJECT：没有 signer key 零化。** `R2FileSigner` 检查 key 文件 metadata/SHA/address 并关闭文件描述符，但把 key 派生为 Python `Account` 并保存在 `self._account`，没有显式清除局部 raw/text 或对象内存。只能确认测试用合成 key 在内存签名，不能确认生产 key 零化。源码输出 SHA256 `5cda7d799322e5a18f0c80f07abd50fb5e4af48cc5917a074ea05f3a8a422da9`。未输出真实签名正文、原始 key 或 raw signed tx。

## 测试与反例

执行测试前检查 runner、CLI wrapper、fixture setup、teardown 和危险文件操作扫描；测试 temp 用保留式 `mkdtemp`，删除/重命名 guard 阻断，网络 egress guard 仅允许 loopback/候选 UDS，未发现 teardown 删除文件路径。清理预检证据 `CLEANUP-PRECHECK-02.raw` SHA256 `80f925b4af8ef026f6e53aeeb818a43cdb05addbe69cf5ba8961eba7d39fed96`。首次完整重跑在隔离副本缺少冻结 `FROZEN-PINS-T545.json`，因此 142 passed、1 failed（copy packaging 的 FileNotFoundError）；原失败保留。补入经 SHA 校验的原件到新副本后最终完整套件 143 passed in 27.42s、RC=0；Pytest stdout SHA256 `e440689f752f33fa0ad254769da1790595844a8b52ec35bb78b6384b07f415eb`，egress guard allowed=1358、denied=0。另跑 12 个专项测试，12 passed、131 deselected、RC=0；stdout SHA256 `09ec49960f49d4d04fde9a89e61b938bd371870e853c4e3738c3040de1850346`，egress allowed=533、denied=0。143 项 collect-only 成功；142 个语法 test function 加继承测试项形成 pytest 143 collected，不是遗漏。

专项包括 exact scope 完整 CLI 合成正例、range scope 不可伪装 point proof、完整 300ms、固定 wei 帽、UTC 日帽/回滚帽、V2 提交前拒绝、native nonce 320→321 双笔、lowercase RPC address 规范化及错误身份拒绝、URL exact allowlist、正式 argv pre-sign positive、golden130 原字节 floor 拒绝。正式 CLI 正例是合成输入，结果 `NOT_READY_PENDING_FINAL_LEVEL1_BINDING`、stage `pre_sign_readonly`、signer_read=false；不会被报告为 production pass。range scope 审查 harness 走真实正式 readonly CLI，RC=2、`TAX_SCOPE_CANDIDATE_BINDING_INVALID`、0 submit、scope ledger 不变、signer 路径不存在。

T551 golden130 的 `minProfit=14,373,384,492,287 wei`，固定签前费底线 `20,000,000,000,000 wei`，缺口 `5,626,615,507,713 wei`；正式 CLI 以 `MIN_PROFIT_BELOW_SIGN_TIME_FEE_FLOOR` 拒绝，不能改阈值或篡改原件。source143 仅为 N90211074 历史锚，不能作为实时资金许可。期待的 RPC045 receipt 原件 SHA `f63e365785e025b92f8f5f36526712bd74f1cb54ee38f27b1aa0cc45bdd70a17` 在 104+9 个原件中命中 0；本轮无网络调用，仅做合成格式回归。

## production materials

`PRODUCTION-MATERIALS-CHECK.json` SHA256 `5f0d56709ae4452a2474426acad58964cf3bd184198b707056e7c34e2e6bdb0c`；T595 manifest state=`NOT_READY`、production scope evidence=`MISSING_AS_LISTED`、production actions=0。16 个未填字段逐项列在该 JSON，包括批准池、attempt history、tax scope manifest 与同 N/同交易/余额归因/代理实现材料、extension ledger、final-level1、pool registry 与 SHA、readonly extension ledger/wallet lock、signer path/SHA、stop sentinels。T440 shadow 的 138 tokens/299 pools 全部 `production_false`；不能提升为 live tax proof。税源缺失包括 N90211074 精确身份及实现代码证明、3 token/2 implementation/3 pool 编译与静态代理审查、同 N 同 final tx 每腿金额/方向余额归因与实际税 ruling。没有可用 production scope，结论保持 `NOT_READY`。

## 查阅范围与交付

已审冻结索引、T579/T595 全量清单及源码变化、9 个 freeze pins、T570 events/journal 与 producer trace、R7 用户授权、T574 boundary approval、T595 inputs/tax/source inventory/production pending、正式 CLI、记录绑定/intent、bridge、tax scope、nonce/budget/lock/signer/submit/receipt/native+extension ledger、全部 143 个 collected 测试和 cleanup runner。未审任何生产节点文件、key 文件或实时 feed；未取得可核验的真实 RPC045 receipt；因此没有 production gas/tax/receipt readiness 证明。

角色卡 `ops/t2/cliq/ROLE_CN.md` 在 workspace 与 artifacts 的预期路径均不存在；遵循用户本轮明示限制（无委派、只读、不修候选）。不输出 FINAL-BINDINGS；最终 A 由 T1K 另行亲自裁决。完整调用图见 `CALLGRAPH.md`；逐命令、stdout、RC、SHA 见 `COMMANDS-AND-OUTPUTS.md`；完整来源 SHA 与文件清单见 `SOURCE-CHECKS.json` 与 `MANIFEST.sha256`。
