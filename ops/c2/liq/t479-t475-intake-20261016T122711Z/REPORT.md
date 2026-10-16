[DONE] T475 | 独立代码审查 REJECT

## 判定范围

非作者独立审查，session UUID `01a14428-863f-78d0-ae17-d25a66eea116`，model `gpt-6-luna` / effort `xhigh`。C2 派单未提供本审查 OS PID，因此记录 `UNKNOWN_NOT_PROVIDED_BY_C2`，没有用测试进程 PID 代替。只审查冻结候选、授权材料、源码与本地离线测试；没有运行生产追加、生产账本/锁、节点 RPC、真实 key、签名或发送。

总判定为 **REJECT**。主要原因是派单冻结 pin 与实际候选不一致，且追加入口没有强制同轮对账快照晚于取锁。gas 算法和授权 deployment 地址大小写变化通过静态/回放预审；gas qualification 仍为 `NOT_FINAL`。下游 T1J/level-1/readonly/生产追加事项单列为条件，不作为本次 REJECT 的理由。

## 来源与授权核对

派单要求 manifest SHA `355ad250…914fe5`、411 项，`early_smoke.py=9769d9e2…a18f4dd`、`native_wei.py=5739d37b…36ede4`。本次终态 manifest SHA `c56f8bc871dd47eac7c77b858e55ed0d693e362d23a4f3c918b0cbb48e5e49a0`、410 项、closure `b85885812df763e805f1ab66104070254700b5371e51de7a2a1c50e4011eda45`；逐项 410/410 SHA 与 size、closure 均通过，但 manifest/native 均不匹配派单 pin。`early_smoke.py` 与派单 pin 一致。与旧基线 93 项比较为 317 新增、9 修改、0 移除。第一份 410 项测试副本与终态有 2 个清单成员不同，因此其旧日志未被当作终态结果；随后从终态 c56/410 建立保留副本并重跑。

候选 `inputs/deployment-evidence.original.json` 到 `inputs/deployment-evidence.json` 仅 `/contract_address` 由小写地址变为授权的校验和大小写 `0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE`；544 字节文件的 unified diff 只有该字段一行。最终 deployment evidence SHA 与旧基线材料 SHA 相同，为 `4845e132…716cf`。`r2_sender.py`、`create_entrypoint.py`、`native_ledger_rebuild.py`、冻结合约、runtime/initcode 与六项 wei cap 均核为基线一致。细节见 `SOURCE-PINS.json`、`SOURCE-DIFF.json`。

## Gas 审查

`early_smoke.py:467-492` 以待签交易字典的 `gas` 与 `maxFeePerGas` 计算 `gas × maxFeePerGas`，要求最新 `baseFee <= maxFeePerGas`，并保留 reserve、单笔/day/envelope、rollback 与余额底线检查；`early_smoke.py:604-609` 在闸通过并写 gate 后才构造 signer。录制 RPC42 回放安全摘要为 baseFee `20,150,000`、maxFee `60,096,000`、gas `156,000`、成本 `9,374,976,000,000 wei`，reserve `9,454,536,000,000 wei`；+0.6%/+1% 仍低于实签上限通过，超过实签 maxFee/费用帽及 stage cap 的拒绝项通过。回放止于内存合成 signer，submit/network 均 false；没有保留 signed raw 内容。

因此 gas 逻辑为 `PRELIMINARY_PASS`，但 `gas-plan.template.json` 的 `gas_bound_review_sha256` 是 null，且当前绑定的 manifest 不等于派单 pin，不能作为 final gas qualification。完整 18 键由终态 `early_smoke.main` 行 687/688 AST 和本地 `SmokeBundle.verify()` 算得，见 `EXPECTED-BINDINGS-PRELIMINARY.json`；没有复用旧 qualification。

## 新 RID 终态与追加入口

按授权原文核对 RID `rh-smoke-26553611c0af462da7698afc7af0ae60`、nonce 319、reserve `9,454,536,000,000 wei`、失败 `FINAL_SIGN_COST_CAP_BOUNDARY`。候选记录 `signer_constructed=true`、`key_read_state=true`、未调用签名、未返回 signed transaction、无 submit audit、无链上痕迹，符合用户给出的历史事实；没有伪造 `final-sign-gate.json`，而是在锁内用 lstat 检查该文件及 submit-audit 缺失。入口仅允许该 RID，并核对 8 行账本 SHA、单次目标、nonce/reserve、0 实费和固定 post-state。保留副本字节测试证明原 seq0..7 行不变；目标终态后 `next_nonce=319`、累计 envelope `70,145,101,650,000 wei`。generic settle/held 是 T1J 10:20 已裁定的旧基线限制，本审查不扩大它。

追加入口仍为 **REJECT**：`append_t472_final_sign_boundary_once.py:15-18` 在获取 lock 前先读取 reconciliation JSON；随后 validator 只在 `native_wei.py:93-97` 检查 `captured_utc` 到校验时不超过 120 秒。代码不记录 lock-acquired 时间、不要求 `snapshot_utc > lock_acquired_utc`，也不在持锁期间重新取 chain/latest/pending/balance。故取锁前不足 120 秒的快照仍可能通过，无法满足授权的“取锁后同轮只读”条件。runbook 可约束未来操作者，但不能补足入口中缺失的时间绑定。

## 测试与安全边界

从当前 c56/410 manifest 建立的最终保留副本为 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t443-smoke-a-native-independent-20261016T100105Z/evidence-t475-20261016T120420Z/t475-final-test-copy-brzr4qzf`，复制及测试后逐项完整核验。受进程内网络 guard 保护的定向套件 14/14 exit 0；另一个原 8 行字节保留测试 1/1 exit 0。确切测试名、命令、stdout/stderr/exit 均已保存。早期一次 harness 设置失败也保留，未计入通过数。这里只跑定向回归，没有声称完整候选测试套件通过。

静态检查未发现候选测试引用 `TemporaryDirectory`、删除/替换 API 或宽 `cmdline/environ` 检查。源码中存在 socket/urllib/subprocess 等 runtime/test API 引用，但本轮未执行外连；`sitecustomize.py` 阻断 socket、urllib/http、`subprocess.Popen` 与 `os.system`。`freeze_manifest.py` 会对候选配置/模板/manifest 调用 `Path.write_text`；审查没有运行该生成器。候选源码未改，OUT 仅追加本轮文件。完整扫描见 `SAFETY-SCAN.json`。

## 下游条件

`REJECT` 意味着此候选不能凭本审查进入生产追加。以后若有新冻结候选，应按新 SHA 重审；之后还需 T1J 专项 append 审、锁内新鲜 same-round 对账、按授权至多追加一次、readonly/stat 与 level-1 final review。其后最多一次真实 smoke 仍须单独通过相应闸门。bootstrap `2026-10-17T00:00:00Z` 到期；过期需重建当日 proof 并重审。这些下游事项不是本次 REJECT 的理由，也不构成生产放行。

## 可复现原件

见 `review.json`、`MANIFEST-CHECK.json`、`SOURCE-PINS.json`、`SOURCE-DIFF.json`、`EXPECTED-BINDINGS-PRELIMINARY.json`、`TEST-INDEX.json` 与 `EVIDENCE-SHA256.txt`。旧 T443/T458 review 未修改，也未被复用作本次判决。
