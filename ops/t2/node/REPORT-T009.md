[DONE] T-009 204974c20bf1009dafe64e42277142f018c8ce74

## 交付源码与基线

自己的分支 `r20/rust-p4-int5b` 已正常推送（非force），最终merge SHA `204974c20bf1009dafe64e42277142f018c8ce74`，工作树干净。第一父为blockfinal `332b31ee8d741fe759d23e3ffddcc977f64c6fdb`；第二父为已接受int5 `b56d907503084faf38385ce893b8ceb151789ef3`，包含B′3 `852b579b`、obs及之前lint修复。没有把b56说成B′原始SHA。最终22:40:54Z再次查远端blockfinal仍332；不等T-018结论，若其后出新tip，需在本线新提交重新整合并重跑相应闸门。

实际证据：`T009-logs/push-int5b.json`、`remote-int5b-final.log`、`final-commit-status.log`、`blockfinal-remote-check-final.log`。AGY两次普通失败/超时后改用Luna； launcher exit0不算三级实现完成，两轮历史输出均留存。

## 合并与竞态语义

实际五处冲突逐文件处理，未整文件选边：diag_writer保留块末诊断并保留拒绝观测装箱；order_adapter保留块末/拒绝码与Box观测；order_flow保持真实OrderPath/结果；runner将legacy和canonical batch全部发送入口接到同一`handle_order_and_commit_sent`；pipeline保留verified batch proof/fencing、All/Best1整批候选，同时接入live Gate读者和原始精确票据。

只在真实`OrderResult::Sent`后、处理下一条信号之前，在**原Pipeline**按pair+block、fingerprint、block同步补记；Refused/Error不补记，非winner不冒领winner票据。Shadow不安装live deferred读者。块末票据来自真实`evaluate_verified_batch`评估。

同实例E2E使用真实runner/Pipeline/Gate/OrderPath与mock sequencer；离线输入经真实`seal_canonical`，并以同Gate空闲及outcome ACK已处理的有界同步点测试true→false→Sent和false→true→Refused。测试注入钩子仅`test-mock && debug_assertions`。它不是实际RPC acquisition或生产封块完整性证明。

逐处记录与独立核验：`MERGE_RESOLUTION_CN.md`、`INDEPENDENT_IMPLEMENT_REVIEW_CN.md`、`INDEPENDENT_CANONICAL_LINT_DELTA_CN.md`、`FINAL_COMMIT_REVIEW_CN.md`。最终git show哈希映射实现14/14与矩阵287/287匹配，first-parent17条变更均在已审集合；机器明细`final-commit-hash-mapping.json`。

## 本地实际验收

实现侧19条最终有效命令与稳定crate矩阵21条有效命令均exit0，详`commands-exits.json`、`crate-matrix/commands-exits-final.json`和父级`parent-local-manifest-log-audit.json`、`parent-stable-matrix-validation.json`。包括engine release/default全套、debug/test-mock全套（mock_live21/21）、replay release/default全套；engine default/mock与replay all-target clippy -D warnings；release/default+live构建；其余core/quote/hotpath/ctl/submit/sender/signer/plan/rust/fastpath矩阵。

最后等价lint/私有参数收拢后，canonical组default/mock/release各8/8、engine lib76/76、块末18/18、同实例E2E2/2及最终clippy再通过；更早完整engine/replay suites未在纯lint最后小修后整套复跑，不把它写成最终字节全suite复跑。父级独立在最终debug测试二进制抽跑同实例E2E2/2 exit0，日志`parent-final-same-pipeline-gate-races.log/.json`。

有效负mutation：移除Sent补记，真实Sent但map未写令E2E exit101；真实batch pair闭包重复令唯一性assert exit101；均恢复后复跑通过。不敏感的早期重复注入保留、明确不作为负证据。没有专门的dispatcher人工重复同ticket双发负例，不声称该覆盖。首次fixture/UDS前置条件/clippy失败与ignored用例均保留，不把ignored计为pass。

本地旧symbolscan default11/live14文件、35模式0违规，但原始argv与逐文件当时hash未留存；manifest路径集合是规则/计数/fingerprint重建，旧default后来被live覆盖，不补造历史hash。节点default/live检查均绑定新鲜文件与实际hash。

## 节点预批闸门（已完成 exit0）

源码包每文件与最终git show字节校验，SHA256 `b5b278abda1be622dc38c8e0b69a1ad03b867a1cd805fe69374fe8f23fbab29d`，58,337,280字节；脚本也核hash，不覆盖解包。新目录 `/home/ubuntu/hotpath/gate_204974c20bf1009dafe64e42277142f018c8ce74/`，独立target `/data/hotpath_target_gate_204974c20bf1009dafe64e42277142f018c8ce74`，nice19/jobs2/offline+locked。

旧f2/f1 summary/orders/mismatches各3件与5d8af92 SAME；旧run3/run5 check-determinism均exit0；新run3 A/B六件cmp0；新run5 A/B六件cmp0。新run3：2287块/6759日志/39867信号/0订单，DEGENERATE；新run5 A：6851块/27037日志/921391信号/21候选，非fill record；均canonical/window completeness UNKNOWN，不推断收益。

f1/f2 oracle-only新模式均预期exit1，orders=null、evaluation_performed=false、schedule UNKNOWN，明确INCOMPLETE，不塞空jobs伪造通过。performance.json含真实Instant耗时，执行前已声明不参与决策确定性比对；不删除/改写差异文件。

P4_WINDOW运行前/运行中护栏、8547链头lag<=2s护栏已启用；节点重负载串行，新目录与target不复用。门控脚本及实测输出：`node_int5b_gate.py`、`launch_int5b_gate.py`、`node-source-204974c20bf1009dafe64e42277142f018c8ce74-manifest.json`、`node-204974c20bf1009dafe64e42277142f018c8ce74-attempt1-gate.log`。

节点闸门父级复核：`parent-node-gate-proof.json`（SHA256 `f0678c0b1111ce9b5fdbec85ffa18e28d270e38799acf2a1acba33d447f38a7f`），33条命令全部符合预期，其中f1/f2新模式2条明确exit1，其余31条exit0。76次健康采样最大lag0.905821s。default engine SHA256 `813a3935deac9177cb65deef8a96226179fc73fa980008447cfe061c12a11918`；replay SHA256 `b1527d8b86d298d1c08b9ee028bc34da8b8fa20b6771c5324326693f3df6e075`；显式default engine符号1文件/35模式/0违规，新fixture钩子4项额外字节检索计数均0。旧run3实际6759/3301/1802/0订单、旧run5实际27037/56875/28576/65候选均精确、tape miss/fallback0。

## Linux LIVE（已完成 exit0，未部署）

由父级串行执行 `build_int5b_live.py`，新目录与独立target，不覆盖；同一已校验源码包，nice19/jobs2/offline+locked。构建日志 `live-204974c20bf1009dafe64e42277142f018c8ce74-build.log/.exit`，实际退出0，构建产物与target文件cmp相同。

- 路径：`/home/ubuntu/hotpath/p4r2_204974c2/bin/rh-engine`
- 独立target：`/data/hotpath_target_live_204974c20bf1009dafe64e42277142f018c8ce74`
- 二进制SHA256：`ceebd5419d41de2cdb95361ab93f06a59663e2f4e6e77319659b6e3c48504302`
- `file`：ELF 64-bit x86-64；`--build-info`：release/opt_level3、`features=[live]`、`test_bypasses_compiled=false`。
- 显式二进制符号扫描1文件/35模式/0违规；父级再次读取实际文件哈希、重跑build-info与扫描，exit0，新fixture钩子4项额外字节检索全部0。记录 `parent-live-binary-proof.json`、`recheck_live_proof.py`；源码包hash亦与Mac manifest相同。

最终git复核 `parent-final-git-state.json`：22:40:54Z，本地HEAD、远端int5b一致、工作树干净、远端blockfinal仍332，无新增tip。后续T-018若推新tip需重整合与验收，本版基础明确锁在332。

没有部署/启动实盘、没有触碰rhlive、~/rh、生产服务、LIVE_STOP或武装变量；本任务无待批事项。独立复审/候选基线选择和实盘放行仍归一级与用户。
