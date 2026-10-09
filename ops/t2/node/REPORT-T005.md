[DONE] T-005 852b579b4edb560f644e0ba0baa1fe4f6f153cdf

本地修正及二级验收完成，已普通推送 `origin/r20/rust-dedup-bprime3`；INBOX 19:09Z 批准的新 SHA 节点源码准备与离线闸门已完成，exit 0。f2/f1 各三文件全部 SAME，run3/run5 精确复现且零 miss/fallback。T-004 已先行完成并获 ACCEPT，暂存税缓存未部署；T-005 工程交付完成，独立最终复审由一级另派。

## 修正及来源

- 基线 `55ba672a679fa2d08fb93f2a9ce75aa8beada067`；新提交 `852b579b4edb560f644e0ba0baa1fe4f6f153cdf`，commit 存在、工作树 clean，远端 SHA 相同。证据：`T005-logs/parent-final-source-check.log`、`parent-push-final-state.log`。
- winner 的原始 `(pool_a,pool_b,block)`、fingerprint 和 block 作为 `#[serde(skip)]` 内存票据随候选传递，不从订单 JSON 重算。live B′ winner 不在 builder 提前写；runner 同步调用真实 `OrderPath::handle_order`，只对精确 `OrderResult::Sent` 补记，随后才处理下一条 signal。`RefusedByMode/Refused/Error` 不补记，因此 false→true 被拒不留下提前 winner 去重。
- 在途期间其他信号与 best1 non-winner 保持原快照规则；Shadow/default replay 保留原模拟行为。run3 A/B harness 对构造订单显式模拟 Sent 并使用同一补记 API；不把模拟成功解释为真实提交。
- 仅 7 文件、388 insertions / 16 deletions：`rh_replay/src/compare.rs` 内存票据；`pipeline.rs` 延后 winner 写入/API/分层测试；`rh_engine/src/runner.rs` Sent 后同步补记及 test-only 注入观察；两个 `Cargo.toml` 仅连接 test-mock 观察 feature；`rh_engine/tests/common/mod.rs` 与 `mock_live_e2e.rs` 为真实 Pipeline/OrderPath 离线 fixture。未改 rh_core/rh_quote、Gate/submit 安全判定或他人分支。
- 新 getter 限定 `all(feature="test-mock", debug_assertions)`；注入字段限定 test-mock，交给 OrderPath 前剥离。原 release 禁测试 bypass 保护未改。

## 实际命令与测试结果

所有 Cargo 前台串行，显式外置 `CARGO_HOME`、`CARGO_TARGET_DIR=.../cargo-target/t005-bprime3`、`TMPDIR=.../tmp/t005-bprime3`。完整 worker 命令见 `T005_WORKER_DELIVERY_CN.md`；二级复跑脚本 `T005-logs/PARENT_LOCAL_VALIDATION.py`、退出表 `parent-validation-exits.json`，最终统计 `parent-final-test-counts.json`。

| 命令/验收 | 实际结果 | 日志（T005-logs/） |
|---|---|---|
| rh_replay release 全套 | exit 0；32 passed / 0 failed | rh-replay-release-final.log |
| rh_engine release default 全套 | exit 0；105 passed / 0 failed / 1 ignored | rh-engine-release-final.log |
| rh_engine debug test-mock 全套 | exit 0；125 passed / 0 failed / 9 ignored | rh-engine-test-mock-debug-final.log |
| mock_live_e2e 全套 | exit 0；19 passed / 0 failed | mock-live-e2e-final.log |
| 二级 `cargo test ... --features test-mock --test mock_live_e2e review_ -- --nocapture --test-threads=1` | exit 0；2 passed / 0 failed | parent-orderpath-review.log |
| 二级 `RH_DET_REQUIRE=1 cargo test --offline --release --manifest-path rh_replay/Cargo.toml bprime_dedup_tests -- --nocapture --test-threads=1` | exit 0；6 passed / 0 failed，真实数据未 SKIP | parent-replay-required.log |
| 两受改 crate × default/test-mock，`cargo clippy --offline ... --all-targets -- -D warnings` | 四命令均 exit 0 | parent-clippy-{replay,engine}-{default,testmock}.log |
| 原 `check_no_test_symbols.sh` | exit 0；11 files / 35 patterns / 0 violations，PASS | parent-release-symbol-scan.log |

另对最终 release/rh-engine 检查 `_test_local2_dedup_ticket`、`local2_ticket_committed`、`local2_ticket_is_committed` 字节出现数均 0（只作为这些新增测试 hook 的附加检查，不替代原符号扫描）：`parent-release-ticket-hook-absence.json`。

真实回归 `review_snapshot_true_to_false_sent_commits_exact_pipeline_ticket`：真实 Pipeline fixture 在估值入口读到 true，候选/ticket 同源；经 test-mock 注入到 runner 后，真实 Gate 空闲，真实 OrderPath 返回 Sent，runner Pipeline 的精确票据已记录，mock sequencer 收到 1 笔，hot-thread RPC=0。`review_false_to_true_gate_refusal_does_not_commit_pipeline_ticket`：估值入口 false，前一笔真实 MockLive Sent 占用 Gate，后候选遭实际拒绝；`orders_processed=2/orders_sent=1/refused_in_flight=1`，精确票据未记。

分层边界：上述两测试复用测试注入路径，fixture Pipeline 与 runner Pipeline 是不同实例；不声称同一 Gate 的旧 flight→outcome+ACK→新 submit 全链路，亦不声称原生 handle_log 到 runner 接线被动态覆盖。原生 signal 接线已静态核对，Pipeline 层另用 AtomicBool 模拟反转和同指纹阻断。拒绝测试断言 in-flight 类计数和 refused，不单独断言具体 Gate enum；非 Gate submit Error 是真实 predicate 的 enum 分支测试，未注入远端发送失败。false→true 的处理保证不被 local2 提前写误抑制，不改变 OrderPath 既有 duplicate/Gate 拒绝规则。

Mutation 将真实 Sent 补记 predicate 临时置为 false：实际订单仍 Sent，但 `local2_ticket_committed=false`，正式 true→false 实路径回归 **exit 101、0 passed / 1 failed**。恢复后 **exit 0、2/2**；最终源码仍为 Sent 条件，mutation 未提交。证据 `mutation-disable-real-sent-commit.log`、`review-orderpath-cases-restored.log`。变异直接捕获未记票据；再次同指纹阻断由 Pipeline 层测试证明，不冒称变异日志本身重新发出了第二笔订单。

早期 AGY 两次无交付后按协议降级 luna；原失败日志保留。release+test-mock 的错误组合被既有 build guard 拒绝（exit 101），不计入 PASS。独立只读预验收见 `T005-logs/independent-preacceptance-audit.md` 最新补记，非一级最终复审。

## run3 A/B 与兼容性

严格真实 run3：相同偶数 logIndex 在途 schedule，3723 点；OLD/B′ 均 **6759 logs / 3301 signals / 1802 estimates / 0 orders / 0 tape misses**，逐条差异 0，明确 **DEGENERATE**，不能据此宣称真实订单恢复或收益。二级抽跑再次得到相同结果；非退化合成差异仅作机制回归。

二级 `git merge-tree --write-tree 852b579b4edb560f644e0ba0baa1fe4f6f153cdf 8379c3c32cc1afb29ddadfcefb8cec5cfd15e082` **exit 0**，无冲突 tree `2c556c1c7ce25565cbf64a5e95ca3c761f83ec45`：`parent-obs-merge-tree.log`。未实际 merge，未构建合并树或改观测分支。

blockfinal 预期重叠：只读快照 `r20/rust-p4-blockfinal @ 16da6812bfb9ff893274661927c1ab5296463e5d` 当前未提交 pipeline/lib/block_batch 改动。本修复和 blockfinal 均触及 Pipeline candidate/Best1 评估路径；其 `evaluate_verified_batch` 及未来 runner block-seal dispatch 必须保留原始票据、winner/non-winner 池对身份及同步 Sent 补记顺序。批次若先构造多个同指纹 winner 再统一消费，须另核时序；runner 是预期接线重叠点。此处只列当前/预期重叠，没有合并或评价尚未交付的 blockfinal 实现。

## 节点批准请求归档（INBOX 19:09Z 已批并已执行）

依据 `ROLE_CN.md`「节点上除上述只读闸门外的任何命令」需一级批准，以及 INBOX T-005「节点只读闸门，按原流程申请批准」。T-002 批复仅涵盖旧 `gate_55ba672a`，不能用于此次新目录写入。

具体可审脚本：`T005-logs/PREPARE_NODE_SOURCE_APPROVAL.sh`。已 `sh -n` 通过；未设置批准变量时实际 **exit 2、SSH 未到达**（`node-prep-approval-guard.log`）。此为申请时的未执行状态；批复后已执行，下节为实测结果。

1. 创建不存在的新目录 **`~/hotpath/gate_852b579b/`**；上传 `node-source-852b579b.tar`。源码取自 exact commit 的 config + 原闸门所需 11 crates；402 archive entries、58,122,240 bytes；7 个修改文件逐字节与该 git SHA 核对一致，见 `node-source-manifest.json`。
2. 源码包 SHA256 **`eb7acccb2c111fdfedc70eb7e5326f9f60e0384b1db8fe6145da0077c163eb27`**；先校验，再 `nice -n 19 tar --keep-old-files` 解包，目录已存在则失败，不覆盖旧文件。
3. 运行既有 **`CARGO_TARGET_DIR=/data/hotpath_target nice -n 19 bash -e -o pipefail ~/hotpath/sha_gate.sh 852b579b`**，带 SSH keepalive；核 f2/f1 与 5d8af92 三文件逐字节 SAME、run3/run5 check-determinism，保留完整输出和退出码。新 SHA 已完成，**exit 0**，实测见下节。

| 新节点 gate 必验项 | 历史基准/预期，非本 SHA 已测结果 |
|---|---|
| f2 / f1 | 各三文件 SAME/SAME/SAME，与 5d8af92 字节相同 |
| run3 | 6759 logs、3301 signals、1802 estimates、0 orders、0 tape misses、0/14538 fallback |
| run5 | 27037 logs、56875 signals、28576 estimates、65 orders、0 tape misses、0/70880 fallback |

批准范围仅新源码目录准备与既有离线 gate；nice 19。没有节点代码 agent、RPC 探针、引擎/bridge 启动或生产部署，不碰 ~/rh、/home/ubuntu/rhlive、P4 window 进程/标记、nitro 或实盘放行。闸门已通过并更新本报告为 DONE；独立最终复审由一级另派。

T-006 旁线只读离线分组已产出 `T006-logs/OFFLINE_ROOT_CAUSE_CN.md`；85 键为 82 SLOT（46有代码token+零地址1）与3 TAX（另1有代码token），总48token。现有元数据不足以鉴定代理/rebasing或逐请求失败原因；补探设计已列，尚未运行新探针/产出新缓存，整个 T-006 未完成。

## 节点实测结果（二级核实于 2026-10-07 19:17Z）

启动前实际只读 `ps` 未发现 cargo/rustc/sha_gate 作业；/data 55% 使用、748G available，load 0.17/0.23/0.25。已按批复 nice 19 准备新独占目录，`source.tar: OK`，不覆盖解包。主代理前台执行器 exit 0，日志 `T005-logs/node-gate-852b579b.log` 同时包含 `INT3_GATE_DONE` 与 `NODE_GATE_EXIT=0`。

```text
GATE f2: rc=0 summary.json=SAME orders.jsonl=SAME mismatches.jsonl=SAME
GATE f1: rc=0 summary.json=SAME orders.jsonl=SAME mismatches.jsonl=SAME
run3: logs6759/6759 signals3301/3301 gate3301 estimates1802 orders0 misses0 fallback0/14538
run5: logs27037/27037 signals56875/56875 gate56875 estimates28576 orders65 misses0 fallback0/70880
INT3_GATE_DONE
NODE_GATE_EXIT=0
```

节点闸门二进制 SHA256（default release，非实盘部署）：
- `~/hotpath/gate_852b579b/rh-replay`：`12c519e2a2ebebb8df747708b2c54e42be12482bd636c6e915ed11f2396ecced`。
- `~/hotpath/gate_852b579b/rh-engine`：`b3c07006d1e17497b08ed5f29463c0e8ec79204e1ed926a12278e0cdc1fda046`。

仅本批获准源码目录和既有离线 gate；未运行节点代码 agent/新 RPC 探针，未碰 ~/rh、rhlive、nitro、P4 window 进程或实盘放行。源码 SHA、Mac clean/remote proof、本地矩阵、mutation、run3 A/B、obs 无冲突、节点新 SHA 字节/精确闸门均已实际核对。

## 自提 T-005-C 兼容性合同（只读已交付）

`T005-logs/BLOCKFINAL_TICKET_CONTRACT_CN.md` 已产出并由父级核文件与最新HEAD；实际命令记录 `parent-blockfinal-current-snapshot.log`。blockfinal HEAD已推进为 `8f27f1b6197eb46d2f50bbb4ffa5ea6c4187b120`，工作树仍dirty；该合同逐项列出canonical与legacy两个dispatch分支需保留ticket/真实Sent补记、batch pair closure与nonwinner身份、失败无提前key的未来回归。此前16da6812是历史观察快照，不是当前最终tip。未修改、合并或验收尚未交付的blockfinal源码，不替代一级Bprime独立复审。
