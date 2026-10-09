[DONE] T-002 55ba672a679fa2d08fb93f2a9ce75aa8beada067

最终结论：本地实现、完整验证、独立抽样、推送及新 SHA 节点闸门均完成。16:00Z 批准后的实际节点脚本 exit 0；f2/f1 三份输出与 5d8af92 逐字节 SAME，run3/run5 精确、0 tape miss。无剩余待批项。P4 window 与 /home/ubuntu/rhlive 未触碰。

以下保留批复前的历史记录；其中“待批/未完成”状态已由末尾的批准后结果关闭。

提交 `55ba672a679fa2d08fb93f2a9ce75aa8beada067`，分支 `r20/rust-dedup-bprime2` 已普通推送，远端 SHA 与本地一致、工作树干净。基线为 T-001 最终 int4 `fd293730`；旧 `r20/rust-dedup-bprime` 仍为 `5c8afae2da325b348b9fbac28f9fa501f31e78b1`，未改。仅变更 runner 的 Gate 接线、Pipeline B′ 逻辑及相关测试三个文件。T-002 **尚未整体完成**，节点 f2/f1 字节对比与新 SHA 的 run3/run5 闸门未通过验收。

本地结果已由二级核实 SHA、git status、变更范围、日志结果、文件存在及源码包内容，并独立复跑 release B′ focused 四项。三级实现与完整验证由 codex luna 完成；agy 两次无交付的调度记录见 `T002-logs/agy-dispatch-evidence.log`。

实现：live/refuse Pipeline 在真正估算入口读取真实 Gate.has_in_flight()，把该次快照带到 winner 与 best1 non-winner，共用唯一 B′ 条件；在途时不写 local2_last_quoted。已存在的订单自身 dedup 保留，Gate 结束后的同一机会可恢复。Shadow 没有 Gate reader、默认 false；估算、window scheduling 和产品安全门未改变。实现行号与从 `git show HEAD` 核验的短引文见 `ops/rusthot/DEDUP_BPRIME2_DELIVERY_CN.md`。

本地验证：

| 配置 | engine | replay | hotpath | ctl | submit | 合计 |
|---|---:|---:|---:|---:|---:|---:|
| release default（各最终有效日志一次） | 104 | 30 | 72 | 133 | 50 | 389 passed / 0 failed |
| debug（engine/submit test-mock、ctl test-helpers，其余 default） | 123 | 30 | 72 | 160 | 164 | 549 passed / 0 failed |

额外 engine debug default 104 passed；联合 bridge 九项明确含 ignored：9 passed / 0 failed。二级独立 release focused：4 passed / 0 failed。最终三个 clippy 命令 `--all-targets -- -D warnings` 均 exit 0；发布符号扫描全新外置 target：11 files、35 patterns、0 violations、VERDICT=PASS。测试 feature 禁止用于 release 的既有保护未改，失败的错误配置不计 PASS。

唯一共享生产条件 mutation：移除抑制条件后实际 candidate builder 用例 exit 101、0 passed / 1 failed；恢复后 exit 0、1 passed / 0 failed。最终源码随后完成受影响的 engine/replay release 复测；提交后由二级再跑 focused。完整命令、退出码与每份日志：`ops/t2/node/T002-COMMANDS-EXIT.md`。二级逐行聚合原样 test result 摘录、Git/归档核验：`T002-logs/parent-verification.log`。

A/B：真实 run3 完整 Pipeline OLD/B′使用同一显式在途 schedule（logIndex 偶数，3723 个点），两次均 6759 logs / 3301 signals / 1802 estimates / 0 orders / 0 tape misses。旧挡而 B′允许的差异为 **0，DEGENERATE**；不能宣称真实数据提供正向订单恢复证据。非退化合成差异逐条为 `(500,5,c:d)`、`(500,6,e:f)`，真实 winner/suppressed builder 路径另有 mutation 保护。运行命令、可配置输入及节点复用模板在交付文件；二级实际复跑输出为 `T002-logs/parent-focused-release.log`：

```text
RUN3_OLD logs=6759 signals=3301 estimates=1802 orders=0 tape_misses=0
RUN3_BPRIME logs=6759 signals=3301 estimates=1802 orders=0 tape_misses=0
RUN3_AB_DEDUP_DIFFERENCES=0
RUN3_AB_DEGENERATE=no old-blocked signal was allowed by B′
test result: ok. 4 passed; 0 failed; 0 ignored; 0 measured; 16 filtered out; finished in 8.48s
```

节点实测：已按 ROLE 允许的只读闸门尝试：

```sh
ssh -i ~/.ssh/aws-rh.pem ubuntu@18.191.158.48 'CARGO_TARGET_DIR=/data/hotpath_target bash -e -o pipefail ~/hotpath/sha_gate.sh 55ba672a'
```

实际 exit 1；原样输出（`T002-logs/node-sha-gate-attempt.log`）：

```text
BUILD_FAIL_replay
/home/ubuntu/hotpath/sha_gate.sh: line 6: cd: /home/ubuntu/hotpath/gate_55ba672a/rh_replay: No such file or directory
```

没有上传、解包或在节点部署本次源码。T-001 的 11:50Z 批复明确限定 `gate_fd293730`，不能套用到 T-002 的新目录。ROLE「需一级批准」原文是“节点上除上述只读闸门外的任何命令”；因此以下源码准备写入动作需一级批复。T-003 已转交 t2-p4，本线不执行。

待批事项（一次攒批，均已准备成可审查结果）：

1. 在节点新建 **`~/hotpath/gate_55ba672a/`**，只上传本次 exact-SHA git archive 源码包，不覆盖旧目录。包来自 `55ba672a679fa2d08fb93f2a9ce75aa8beada067` 的 11 个 Rust crate 和根目录 config，已核归档中三个变更文件逐字节等于 Git 提交；不含 .git 或凭据。
2. 本地包：`ops/t2/node/T002-logs/node-source-55ba672a.tar`。SHA256：**`19d1694e0cd50b192b26cc0692ca14b20b97be7b5fae506d0008ecb791950f43`**。上传后 `sha256sum -c` 校验成功才以 `tar --keep-old-files` 解包；不覆盖、不删除。可审查脚本 `T002-logs/PREPARE_NODE_SOURCE_APPROVAL.sh` 已做 `sh -n` 检查，未执行，并有显式批准环境开关。
3. 准备成功后继续已授权只读 `sha_gate.sh 55ba672a`，强制真实构建退出码，验收 f2/f1 summary/orders/mismatches 与 5d8af92 逐字节 SAME、run3/run5 精确及 0 tape miss；通过后更新本报告首行为 `[DONE] T-002 <sha>`。只做 default release gate，不涉及 live 构建、实机 mock-live 或 P4。

T-001 已 DONE（含批准后严格节点 gate）；本次不碰 ~/rh，不进行真实交易/武装、资金、服务或网络改动。当前仅待上述 T-002 源码准备批准，批准后续完节点验收，再停下等 INBOX。

续作核对（2026-10-07 13:29:05Z）：已按 12:40Z 更正继续 T-002，T-003 仍归 t2-p4。重新核实远端55ba672a、干净工作树与源码包SHA256一致，再执行已授权只读gate；实际仍exit 1、新源码目录缺失，日志 `T002-logs/node-sha-gate-resume-20261007T132839Z.log`。INBOX未追加T-002源码准备批复，未执行上传/解包；原攒批申请与待批标签继续有效，不重复本地测试。

## 16:00Z 批复后节点闸门结果（最终）

执行时间：2026-10-07 15:54:57Z。按 INBOX 主脑 16:00Z 批准，源码只准备到 `~/hotpath/gate_55ba672a/`，未覆盖已有目录或文件；远端 `source.tar: OK`，解包 `tar --keep-old-files`。源码包 SHA256 为 `19d1694e0cd50b192b26cc0692ca14b20b97be7b5fae506d0008ecb791950f43`，包含根目录 config，来源为已推送的 exact SHA 55ba672a。

实际执行本地批准脚本：`T002_NODE_PREP_APPROVED=1 sh ops/t2/node/T002-logs/PREPARE_NODE_SOURCE_APPROVAL.sh`，整个脚本真实 exit 0。远端 gate 命令：

```sh
CARGO_TARGET_DIR=/data/hotpath_target nice -n 19 bash -e -o pipefail ~/hotpath/sha_gate.sh 55ba672a
```

构建成功输出：11.37s（replay）、25.75s（engine），随后复制的 gate 二进制 SHA256：

```text
rh-replay 17be78cfd7d99de0b144602da3e9ea722635ee4c5406a6d8e7a16fcadbda84b7
rh-engine dbf9e745113892db53e3616b56aeddf2caeea1dc814a4825820240fedd86de45
GATE f2: rc=0 summary.json=SAME orders.jsonl=SAME mismatches.jsonl=SAME
GATE f1: rc=0 summary.json=SAME orders.jsonl=SAME mismatches.jsonl=SAME
```

| 数据 | logs | signals / gate matches | estimate matches | order matches | tape misses | fallback |
|---|---:|---:|---:|---:|---:|---:|
| run3 | 6759/6759 | 3301/3301 | 1802 | 0 | 0 | 0/14538 |
| run5 | 27037/27037 | 56875/56875 | 28576 | 65 | 0 | 0/70880 |

两次 `[Determinism Check] PASSED exact reproduction`，最终 `INT3_GATE_DONE`。完整原样输出：`T002-logs/node-approved-preparation-and-gate.log`。这是 default release、离线 corpus/tape 回放，没有启动实盘、没有改动或检查 P4 window 进程、没有访问 /home/ubuntu/rhlive 或 ~/rh，没有删除或启停服务。nice 19 从 gate 继承到构建与回放。

结尾再核：远端新分支为55ba672a，工作树干净，旧B′分支仍为5c8afae2。真实 run3 A/B 0差异 DEGENERATE 的结论保留；本次节点 run5 的65个 order match 是 shadow确定性证据，不冒充B′在途正向差异。所有T-002必需项已交付，待主脑或下一任主脑复审，停止等待INBOX。

同时已读交接§9：wip-local分支、旧工作树target与已结束孤儿进程属于保留/历史记录，本轮未触碰、未清理；其11:40Z旧状态不作为当前P4状态依据。
