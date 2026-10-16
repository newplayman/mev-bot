[DONE] T482 独立补审：REJECT

# T482 锁内终值 delta 非作者独审

审查时刻：2026-10-16T12:55:16Z。身份：session `01a14428-863f-78d0-ae17-d25a66eea116`，`gpt-6-luna` / `xhigh`；C2 dispatch 的实际 PID `14025`（dispatch SHA `725d9844f851287801bd575fa5404ab71685f9449e72c66e505ba469779c59c4`）。作者 UUID `01a13b70-334d-7e31-b459-41195823c178`。

## 裁决

**总体 REJECT。** 声明manifest的410条目与closure可内部重算一致，但从指定FINAL路径复制时只有407/410个成员字节匹配。`append_t472_final_sign_boundary_once.py`、`native_wei.py`、`tests/test_t472_cost_terminal.py`的复制字节分别不符合manifest SHA。按本单约束，已保留副本且不继续读取这三份不匹配内容，不追随后来变化的源路径。

因此：`NEW_ENTRYPOINT_VERDICT=REJECT`、`TERMINAL_EVIDENCE_VERDICT=REJECT`，含义是本轮无法在匹配的冻结字节上认证；不声称不可见源码仍有T477锁前快照缺陷。`GAS_CODE_VERDICT=REJECT`：匹配的`early_smoke.py` evaluator静态子项通过，但导入的`native_wei.py`未匹配，无法认证整合费用帽。GAS plan材料状态`NOT_FINAL`。T475/T477原review及测试原件均未改写或复用。

## 清单和增量

新manifest SHA `1ffa90285bce8e9c1f2968d193d1418de70b7d61e3485ee5af805a1efc4c40df`，410项；closure `c6ea60b6785f3797a6267982de27de104029dbf79320279347bb23fdb45b9a46`重算匹配。相对T477 c56/410清单，预期hash变化6项、未变404项、增删均0。全410路径/hash/size及三项复制差异见`MANIFEST-CHECK.json`与`SOURCE-DIFF.json`。三个不匹配文件没有正文diff；只记录预期与实际复制SHA/size。

本轮授权文件SHA为`20c59b83a4e192b7bb489921032540af322c3fb44bc5d2ec9464f597cad94ae4`。原gas-plan与asset/deployment/cross-sender输入已字节复制到`stage-inputs-original/`；后三份材料SHA保持`acf81687…`、`4845e132…`、`afa452f2…`。新gas plan只改source pin、review路径/hash和ART元数据占位；gas_rules对象与`45e5024d549a6ea08665805c6432ff3bc07fda77fab171377182ce6def6a7f8f`保持。新gas opinion为REJECT，未复用旧6654 plan/review资格。

Gas evaluator静态子项按匹配`early_smoke.py:274-334,390-437,438-499,589-609`审阅：source/rule绑定、L1 zero/positive条件、upper 120000、ceil×1.3、maxFee×3、最新baseFee比较、实际交易gas×maxFee、signer在final gate后。公式探针exit 0，边界包括+0.6%、+1%、超过实际签名maxFee及SMOKE/CREATE帽；这是独立算式校验，不执行候选代码，不能作为本轮集成测试PASS。

## 回归与18键

因410/410复制完整性失败，本轮候选集成测试运行0项：不运行新锁内delta、T472、T273、T436、RPC42至synthetic signer或完整套件。T475/T477的历史结果没有代替本轮结果。唯一实际运行的`GAS-ARITHMETIC-PROBE.py`只校验固定规则算式，stdout/stderr/exit留存于OUT。

`EXPECTED-BINDINGS.json`含按`early_smoke.main` 687-688算法构造的18键，候选manifest条数410、trusted root文件与SHA显式给出。由于SmokeBundle无法基于407/410副本通过、且ART commit尚未提交，状态为`PRELIMINARY_NOT_FINAL`，不能当作最终绑定。C2需重冻结、补齐回归、提交真实ART commit/path及可由候选验证器核实的dispatch/output provenance，再机械重算gas plan SHA与18键。当前dispatch真实提供`actual_pid=14025`；它不含候选review verifier要求的executor review字段，本审未造wrapper或伪造字段。

## 边界

0网络、0 RPC、0 SSH、0生产锁、0生产账本读写、0真实key、0签名、0发送、0服务启停。没有生产追加资格或生产放行结论。T1J/level1、生产readonly/stat及任何后续smoke仍属独立下游闸。T1J已裁为非阻断的generic settle/held旧基线限制未重开。
