[DONE] T-001 C3两项软件闭环冻结；C3/真钱仍NOT_READY

- 分支 `liq/l1-c3`；新提交 `b685ee375a158d724a44bb37f9e491f8a2cd396f`（父 `4fbbd6ae7fa8c0f37070dccd43b5fc2a6c75d153`），工作树clean；本提交8个文件全M、无D。
- BlockRazor路线：仅可信approval manifest显式 `route=blockrazor`、`enabled=true`、固定Ohio endpoint、token env名和绝对global ledger路径，且既有Level1 hash绑定及runtime ack有效时才构造发送器；缺项拒绝。读/预检/receipt/canonical/recovery全部经外部hash pin的官方RPC池；只将已签raw tx交Ohio BR，不自动转官方、重试或盲重发。
- BR按同一审批global ledger以跨进程锁限1 tx/5秒；429持久指数冷却，不换区域。省略实际token；适配器协议/限流和完整start路径仅用合成token/fake opener与fake sender测。无BR现场验证。
- 全部route共用同一journal：event K≤3、pending nonce与日native/USD预算。每event至多1次BR，余数走获批官方route（K=3即至多2次）；未知发送/receipt不释放预约、不重发同nonce。fake跨route运行 `official nonce0 → BR nonce1 → official nonce2`，预算quote累计$0.90；K=3第四次拒绝，另测同event第二次BR拒绝。BR STOP负例0 fake send。
- `CandidateSkipped(address,bytes32)`仅从同交易/区块/区块hash、合约地址和borrower匹配的receipt topics解码；识别HEALTHY/ORACLE_REVERT等reason并产出终态 `SKIPPED`，同event禁止自动重试。收据gasUsed×effectiveGasPrice记实际native wei；USD按签名前gas上限×ETH/USD引用价保守结算预算，实际fee USD与利润仍UNKNOWN。未知reason hash仍保留原hash并标 `UNKNOWN_REASON`。
- 成功外层receipt缺少匹配Attempted/Skipped事件时保留 `UNKNOWN` reservation/nonce（含recover路径）；canonical/reorg不明仍UNKNOWN，永不自动重发。单次CLI返回FAIL/SKIPPED后不循环重试；后续另次调用仍受稳定event_id、K与nonce账本约束。
- 定向验证50 passed；stdout SHA256 `c921698d765b243c5fe3911a981820c01226229dfdf9d2c2fd76809887d6fd3a`：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq-c3-route-skip-final-tests.stdout`；`git diff --check`、compileall通过。
- 既有零发送彩排仍可复核：Anvil部署/原生ETH充值stdout SHA256 `fc2b5487590285befa9b6b1845b2528dcb5c8e3314c417b78c2e57c96789c7be`；完整fake start stdout SHA256 `27dcd1cd3321152b1ae657f79a78a34c77e80bd030c169e9912d11b7b83acb7f`；命令输出SHA256 `04971a927dbeac905b36fb166697fe8121039f47dd2f2e397d27b0d45fea26dd`，均在codex-t2/tmp/liq-c3-*。
- 旧 `cli.py --real`硬拒绝保留。C1据R005通过；仍缺真实C2、独立认可pool测量/配置及用户实际审批/凭据。此次公网RPC=0、SSH=0、用户token/key读取=0、真钱发送=0；等父资金路径high复审后再合入，不能据此放行。
