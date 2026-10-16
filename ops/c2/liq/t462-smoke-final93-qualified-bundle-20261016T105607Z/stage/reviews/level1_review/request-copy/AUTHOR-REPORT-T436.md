[DONE] T273 失败 smoke 证据地址与单笔 UNKNOWN 终态离线修复

时间：2026-10-16 09:40Z。候选目录：`ops/c2/liq/rh-smoke-t273-nonsubmitted-checksum-20261016T094022Z/`。基于 T361 目录复制；T361/T420/T425/T427 原件均未修改。

## 本阶段交付

用户选 A：新建 `inputs/deployment-evidence.json`，只将 `contract_address` 的大小写规范为 `0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`。字段集合和值比较测试确认，除该字段外 JSON 内容完全相同，地址小写后的数值相同。原副本留在 `inputs/deployment-evidence.original.json`。

`native_wei.py` 新增仅针对 `rh-smoke-3e5ddb0623504d39ae0f19e9e2a85ccb` 的 `not_submitted` 终态及专用 `append_not_submitted()` API。它要求钱包锁 token、reservation 仍为 nonce 319 / 9,360,000,000,000 wei、UNKNOWN 未结、证据字段精确匹配、失败与只读对账原件 SHA 和内容校验通过。验证逻辑检查只读输出中的 latest/pending=319、余额=1,798,090,000,727,195 wei、`submit_audit_exists=false`，以及原失败报告。普通 `append()` 拒绝该事件类型。

终态仅撤销此 reservation 的 9,360,000,000,000 wei 预留，不推进 nonce、不记实费；seq 0–4 原行保持字节不变。目标 UNKNOWN 被解除后仍逐 reservation 跟踪其他 UNKNOWN；测试证明别的 UNKNOWN 仍会阻止 ledger 正常加载。没有修改 `native_ledger_rebuild.py`、提交原语、early smoke 业务代码或合约。

## SHA 冻结

- `native_wei.py`: `25c5a577c7b45b20990cbc6540af9e2912468682836b2b7cf41bf37cc703c302`
- 更新后的 `early-smoke-config.json`: `d42b2480720faaf469f8191aa5c670f03b032ffe938f33ac0659b67927d4f545`；`runtime-config.json`: `cc2d49bb2fe8e49e81e8c149bb59f1c5c77b10cbd9eb48677932e1c0bef286dd`
- 修复材料 `inputs/deployment-evidence.json`: `4845e132df8e0b54f8484904532a53281818e09aaed772724492910df84716cf`
- 原材料副本: `6390cbb885e7c968502730b122a0bb0e4c711394302923fa8ce5b686403cdc6f`
- 真实只读 ledger 测试夹具: `caece7c1b68b6c6aa73c36eb3b694822207d99c5154d7671960765a0b2fea234`
- 新测试: `3de986e3a75947a71383fffcb8f1b93fac2d3ad0a571de23e9b93d3311ca68fd`
- 被测试引用的失败报告副本: `b31e3a361b0421f377b49e5561c8684f36301d0c592aeeb4d6e3b9c39d6ed59f`；只读对账 stdout 副本: `a7f5eae4c264b2e4b2c98af6cb88c5c69f2e10a88efcd8ae883dda53b493d3f0`
- 新 SOURCE manifest: `48777478dac064b3d1bb80d0d2f38cca37efd356400fd1b12f7b5ce57c835c70`（91 项；闭包 SHA `d53e5baa12bb9e8f73f173ea5ec1368623d5907ad6a7eb0645796fae26a24367`，逐项校验全 PASS）
- `early_smoke.py` SHA 与基线相同：`19a1deffaf370478bc1a0bafcf014ad6bd5faee75c7cb7825c9e569a0416b653`。

冻结脚本同步更新 early-smoke/runtime 配置中的 `native_wei.py` pin，并将两份材料、真实只读账本副本、原始失败/对账文件和新增测试纳入清单。

## 离线测试证据

定向测试：`python3 -m unittest discover -s tests -p 'test_t273_non_submitted_terminal.py' -v`，6/6 PASS。覆盖真实生产 ledger 副本的临时拷贝追加、哈希链/旧行保留、reserve 释放及累计、重复终态、篡改证据、nonce/余额变化、其他 UNKNOWN 保留、材料只变地址，以及 synthetic key 对小写 `to` 失败、checksum `to` 成功。

全量回归：`python3 -m unittest discover -s tests -v`，118 tests PASS，退出码 0。原始输出 `T273-full-regression.stdout` SHA `fc9ad122596d72d413ecc55e48ec4ec2ff2a75518fdeccb1d1b1b35ccd4feb74`；退出码文件 `T273-full-regression.exit` 内容 `0`。

## 生产状态与下一闸

本阶段没有运行 readonly/live CLI，没有 RPC/SSH，没有读取真实 key，没有获取生产锁，没有读写生产账本，没有签名、提交或发送；也没有追加生产 `not_submitted` 终态。已做的余额/nonce/submit-audit 内容校验针对保存的原始对账文件，不代表当前链状态。

生产 ledger 终态追加仍须按用户条件等待：非作者独审 ACCEPT、18 键双角色资格、一级“终态追加专项审” ACCEPT；随后才可在生产钱包锁下复核同轮只读证据并追加一次。追加后需以新材料/新 SHA 重跑同一 CLI readonly、key 仅 stat、一级逐 SHA 最终 ACCEPT。bootstrap 在 2026-10-17T00:00Z 过期；届时须先按既有审定程序重建当日 proof 并重做相应闸门。以上均未执行，本报告不构成 live 放行。

## T1J 10:05Z 补充：单次追加入口

本节最终 93 项 manifest 与 122 项回归取代上文第一阶段的 91 项 manifest 与 118 项回归记录；上文 SHA 保留为阶段历史。

此项属于 v3 已授权的“通过审查后在生产锁内重核并只追加指定终态一次”的实现准备，没有扩大终态范围或资金行为。候选目录新增 `append_not_submitted_once.py`：硬钉生产 ledger、probe wallet lock、T273 原运行目录及 ledger 旁专用证据目录；先持有原生产 wallet lock，再核 ledger 完整 SHA/状态、T273 submit audit 缺失及失败报告 SHA；随后只读请求 chainId、latest/pending nonce 与余额。任一字段不符即停。四份请求/响应原件与对账/终态 proof 以独占创建写入 ledger 旁目录，证据文件 0400；唯一调用 `append_not_submitted()` 后立即 `_load()` 并断言 nonce=319、envelope=70,145,101,650,000 wei、目标无 pending/UNKNOWN。入口二次运行会因 ledger SHA 漂移停止；已有证据目录、submit audit 或 ledger 变化也会在追加前停止。

入口采用固定生产路径，并要求显式 `--i-have-current-t273-terminal-append-approval` 参数；本轮未运行该入口。测试通过 monkeypatch 到临时目录、fake lock 和 fake RPC，未发生真实 RPC、生产锁或账本访问。

本次最终冻结清单更新为 **93 项**：manifest SHA `e051568b6df8ab71ccfeab0d6d17105df43bda732a421d7fb8a21eb5f6524528`，source closure SHA `033a4e8e90c0ef3cb3823dea495f8b11642fe7a83deff7bfc3f815ccd7b4efc6`，93 项逐项 SHA 全 PASS。

- `append_not_submitted_once.py`: `28e4454a24eb00b6a87d44b298f3ae5751a38962c62a9b3ac0eebe270da188f2`
- `tests/test_t436_append_entrypoint.py`: `df384be2b98842188e68180a934e97394fb38e2b85a0312036df8a062580e3b1`
- 最终全套离线回归：122 tests PASS，退出码 0；输出 `T436-full-regression.stdout` SHA `f64cad4612cf273fa5cdd2106d11e87e3c3e801d7b455899f3ea82b38d5979df`。

新增 4 项编排测试验证成功追加一次及证据 0400、nonce/余额/chainId 不符不追加、ledger 漂移和现存 submit audit 不触发 RPC、二次运行在 RPC 前停机。新增入口和测试 SHA 均已进入最终 manifest。生产终态仍未追加；非作者审查及一级专项审查未在本轮执行，真实 readonly CLI、key stat 与 live smoke 也未执行。

## T1J 10:11Z 补充：失败材料固定在证据目录

按预审意见修正 `append_not_submitted_once.py`：持有锁后，将候选目录中的失败报告复制到 `EVIDENCE_DIR/original-failure-report.md`，以独占创建方式写入并设为 0400；复制后重新计算 SHA，必须等于 `b31e3a361b0421f377b49e5561c8684f36301d0c592aeeb4d6e3b9c39d6ed59f` 才继续。终态 proof 的 `artifacts.failure.path` 现在引用证据目录内的副本，候选暂存目录搬移后不影响账本引用。没有改失败报告原件。

成功路径测试新增断言：`failure` 和 `readonly_reconcile` 两个 artifact 均解析到 EVIDENCE_DIR 下；逐个校验其内容 SHA，另核失败报告副本文件名、0400 权限及固定 SHA。定向 `test_t436_append_entrypoint.py`：4/4 PASS。先运行 `freeze_manifest.py` 更新源 pin 和清单，再跑全套离线回归：122 tests PASS，退出码 0。原始 stdout 在 `T436-full-regression.stdout`（SHA `9b3072b009c56d81f4d13e8c5efaad4a77520d220884e0abd00aba5f5bef0528`），退出码文件 `T436-full-regression.exit`（SHA `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa`，内容 `0`）。

本补充后的 93 项 manifest SHA 为 `e184cc5aa1af280c0ca564aa0beb473ad2268cb464b7de7b06c7449def0e37c8`，source closure SHA `e591385bc6782a27d71b22630493f45f3581dd8e08260fdd1a8e56fa4ec3779f`；逐项路径、SHA 和大小复核无差异。更新文件 SHA：`append_not_submitted_once.py` `aee69098bd31c157decb53213582e3384c2669da71414eaa133f35702c2f03ef`；`tests/test_t436_append_entrypoint.py` `9ecc25dc961191e3a0b5a4c8b0fea8cbdc7144d92a92431956baf7f9555703ce`。

本补充仅为离线实现与测试；未调用入口、RPC、生产锁或生产账本，未追加终态，也未签名或发送。

## T1J 10:20Z 补充：测试产物保留

按要求仅改 `tests/test_t436_append_entrypoint.py`：将其中三处 `TemporaryDirectory` 生命周期改为 `tempfile.mkdtemp()`，并去掉 cleanup/context cleanup，测试目录和账本副本均保留。入口 `append_not_submitted_once.py` 与 `native_wei.py` 未改。

定向测试 4/4 PASS。更新源清单后，全量回归 122 tests PASS，退出码 0；原始输出 `T436-full-regression.stdout` SHA `b392c1027d199e963f540d351dddf6bac68391b3c25c20dcdb79eff54464dffc`，退出码文件 SHA `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa`。93 项 manifest SHA `1ef84a3b09570260d25b53b2a82188c998869456beed9257c19cf5f7ecf9d26f`，source closure `42a2931dc07cd2955a9ae737f6b9b1c5b18d6d46e16a6ce22a5e3ba034fe713c`，逐文件 SHA/大小校验无差异。测试文件 SHA `8ed35f2734c5325e337b8eab77ba89acab5c15002cc687f4a703f7bc80bed048`；入口逻辑 SHA 保持 `aee69098bd31c157decb53213582e3384c2669da71414eaa133f35702c2f03ef`。

本轮只运行离线测试；未取锁、未访问 RPC、未写任何账本。

## T1J 10:22Z 补充：终态测试夹具保留

仅修改 `tests/test_t273_non_submitted_terminal.py`：其中三处 `TemporaryDirectory` 改为 `tempfile.mkdtemp()`，去掉自动清理，运行生成的测试账本副本保留。生产逻辑和 T436 追加入口未修改。

定向测试 `test_t273_non_submitted_terminal.py`：6/6 PASS。重新冻结后全量回归 122 tests PASS，退出码 0。原始输出 `T436-full-regression.stdout` SHA `882a8d5e1ada8ccd664a553a32f8641d15f9f141d20e7f69d40c79ded2253961`；退出码文件 SHA `9a271f2a916b0b6ee6cecb2426f0b3206ef074578be55d9bc94f6f3fe3ab86aa`，内容 `0`。

当前 93 项 manifest SHA `af881af30606fd96d751eb4e76fb84b09b8bca8375419eeece650d90a9db0315`，source closure SHA `f76be5dfabdf35f9ff2037823283fed7795c2b90fc1f5e2059e536cae7ac4255`，逐文件核验无差异。测试文件 SHA `07319aa381ad919bece977445cd544117458dd974ac69e0dccc534001c3e833b`；`test_t436_append_entrypoint.py` SHA 保持 `8ed35f2734c5325e337b8eab77ba89acab5c15002cc687f4a703f7bc80bed048`，追加入口 SHA 保持 `aee69098bd31c157decb53213582e3384c2669da71414eaa133f35702c2f03ef`。

本轮仍仅离线测试；没有获取锁、访问 RPC 或写账本。
