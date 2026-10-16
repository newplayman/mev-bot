# [DONE] T488 同一非作者最终62c入口delta补审报告

## 结论

**T488补审结论：ACCEPT。** 结论只覆盖62c清单冻结状态下的终态追加CLI增量、对应终态材料、已绑定gas材料及本轮静态18键；不修改或覆盖T483的原始REJECT。T483旧审件SHA `e7f2bf6d…`仍保留为REJECT。

分项结论：`NEW_ENTRYPOINT_VERDICT=ACCEPT`，`TERMINAL_EVIDENCE_VERDICT=ACCEPT`，`GAS_CODE_VERDICT=ACCEPT`，`GAS_METADATA_VERDICT=ACCEPT`。生产资格仍是 **NOT_GRANTED**。T1J终态专项审、生产锁内追加、追加后只读/stat、final gate和真实smoke都属于后续闸门，本报告没有执行或授权这些动作。

## 固定候选与增量

候选在独立新目录` t488-final-snapshot`固定。`SOURCE-MANIFEST-T045-FINAL.json` SHA为`62c066c2…`，410项，closure `ea9868ac…`。复制时410项全匹配；结束时对原候选再次逐项校验，差异0。完整清单、闭包和前后复核见[MANIFEST-CHECK.json](MANIFEST-CHECK.json)。

相对T483的410项清单有3个成员变化：`T473-SOURCE-SHA256.txt`、`append_t472_final_sign_boundary_once.py`、`tests/test_t472_cost_terminal.py`。后两项是本次入口和对应测试；源SHA清单随之更新。完整unified diff保存在[DIFF-T483-TO-T488.patch](DIFF-T483-TO-T488.patch)，SHA `89b4759b…`。native_wei、early_smoke、create_entrypoint、r2_sender、native_ledger_rebuild与合约的pin均未变。见[SOURCE-DIFF.json](SOURCE-DIFF.json)及[SOURCE-PINS.json](SOURCE-PINS.json)。

## 新入口与终态证据

入口顺序在源码`append_t472_final_sign_boundary_once.py:43-81`：非test分支先绑定固定生产路径、`_rpc`对象身份和默认STOP tuple身份；取得锁后先检查STOP/UNKNOWN，再核账本原SHA、live-out两文件缺席、8行账本状态和固定失败原件SHA；这些全部通过后才创建证据目录、写证据并读取四项只读RPC。CLI没有`--evidence`参数；`main()`将锁工厂固定为`nw.WalletLock(LOCK)`。候选CLI未运行。

冻结账本夹具SHA `a479103b…`，8行。固定失败stdout SHA `89c1e146…`，长度87字节，没有长hex载荷。保留副本的非test-only正例使用真实本地`fcntl.flock`，保留候选`_rpc`函数身份，只将HTTP transport替换成进程内合成响应；顺序为chain/latest/pending/balance，socket拦截计数0。终态只释放RID `rh-smoke-26553611c0af462da7698afc7af0ae60`的reserve `9454536000000`：seq0–7字节不变，seq8 fee=0，nonce仍319，累计envelope仍`70145101650000`；历史事实`signer_constructed=true`、`key_read_state=true`、`signing_invoked=false`、`signed_transaction_returned=false`保持。证据目录0500、文件0400，旧seq5证据可重载。细节见[TERMINAL-EVIDENCE-REVIEW.json](TERMINAL-EVIDENCE-REVIEW.json)。

本地负例覆盖STOP/UNKNOWN、错误路径、账本SHA漂移、live-out出现、失败原件SHA变化、注入RPC、替换STOP对象身份和重复追加；都在证据mkdir、RPC或追加之前拒绝。见[NEGATIVE-EXAMPLES.json](NEGATIVE-EXAMPLES.json)。

## 回归测试

本轮新保留副本实际通过42项，全部退出码0；全部测试组socket/HTTP拦截器记录0次外连：

- T472终态15项和费用边界2项；
- T273/T436兼容及T464回放11项，其中42条录制RPC帧送到进程内合成signer边界，未提交；
- T238 gas兼容8项；
- 本轮自建本地flock拒绝/正例4项、非test-only正例1项、路径前置拒绝1项。

每组精确测试名、命令、stdout/stderr SHA和exit记录见[TEST-INDEX.json](TEST-INDEX.json)。T464回放只保存逐帧request/response SHA及合成签名SHA，没有保存原始签名字节。测试夹具早期误配造成的失败尝试也原样留存；随后在全新副本修正并重跑通过，详见[TEST-HARNESS-ATTEMPTS.json](TEST-HARNESS-ATTEMPTS.json)和[TEST-HARNESS-ATTEMPTS-ERRATA.json](TEST-HARNESS-ATTEMPTS-ERRATA.json)。

## Gas材料与18键

`gas-plan.json` SHA `4cadf641…`，ART commit `4711117525ec946be0349f404ba22f9d17853efa`。候选冻结`verify_review_provenance`在socket/HTTP全拦、子进程只提供PATH的条件下，逐字节验证ART、review、executor dispatch和output，PASS。新gas_rules SHA仍为`45e5024d…`，所有原wei帽未变。T487对最终元数据组件独立给出ACCEPT；此前正式gas代码六项ACCEPT按原SHA及early/create不变pin引用。原overall REJECT文件SHA `e7f2bf6d…`没有改写。证据见[GAS-CODE-REVIEW.json](GAS-CODE-REVIEW.json)、[GAS-ART-PROVENANCE-SOCKET-BLOCKED.json](GAS-ART-PROVENANCE-SOCKET-BLOCKED.json)和`gas-materials/`。

用候选`early_smoke.main()`真实binding字典和update算法重新计算18键，候选count=410，trusted root SHA `908a87c7…`。结果canonical SHA `68faf421…`，文件见[EXPECTED-BINDINGS.json](EXPECTED-BINDINGS.json)。这是静态绑定重算，不是level-1或生产资格。

## 限制与安全边界

通用`settle(0)/held=True`已由T1J 10:20裁为旧基线限制，本次没有重开。`append_once`可由Python调用方传入`lock_factory`，函数体检查held/path但不识别WalletLock具体类型；本ACCEPT仅针对当前`main()`这一支持的生产CLI路径，该路径固定创建WalletLock。直接导入函数调用不属于本次接受范围。

未访问真实STOP路径、生产钱包锁、生产账本、真实key或RPC；未签名、未发送、未写入候选；没有宽泛进程/环境读取。AST安全扫描最终版本检查144个Python文件，无删除或自动清理调用；见[SAFETY-SCAN-FINAL-ADDENDUM.json](SAFETY-SCAN-FINAL-ADDENDUM.json)。测试副本、临时目录及所有证据均保留在OUT。派单PID取T488 `dispatch.json`中的56327，session UUID为`01a14428-863f-78d0-ae17-d25a66eea116`，作者UUID为`01a13b70-334d-7e31-b459-41195823c178`。

完整证据SHA列表：[EVIDENCE-SHA256.txt](EVIDENCE-SHA256.txt)。
