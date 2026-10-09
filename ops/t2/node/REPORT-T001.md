[DONE] T-001 fd293730fc662310dbfc8400267ebf80874612f3

# T-001：JF 偶发失败修复

更新时间：2026-10-07 11:57:41Z。本机实现、验收和快进推送完成；初次节点闸门失败已排障，最终严格闸门完成，见末尾追加。T-001 已完成，按序开始 T-002。

## 结果与提交

- `r20/rust-p4-int4 @ fd293730fc662310dbfc8400267ebf80874612f3`：本地和 origin 已独立核对一致，`git status --short` 空。
- 原版 JF 已实际复现 exit 101 / `orders_sent=1`：固定 1000ms 注入与启动 bridge 后才触发的断流存在时序竞争，订单发生于 halt 前；旧子串等待还会先看到 MSG_RX reason，早于完整 BRIDGE_HALTED 事件。
- 修复为完整事件等待和明确阶段同步：bridge halt → halt 后基线的新 head 回复 → 外部 trigger → 正常 OrderPath 的真实 halted 拒绝。新断言检查 fresh head、NODE_HEAD_STALE_PROLONGED latch、1 次处理/1 次拒绝、精确 submit_halted 拒绝计数、0 次发送、mock sequencer 为空、持久 alert 存在。bridge checkout 缺失改为失败，禁止静默跳过。
- test-mock 专用同步/观测参数仅在该 feature 编译；父级检查 release 二进制，新参数字符串计数均为 0。没有改变 release RPC 锁或生产安全判定。
- JD 版本拒绝用例暴露代理在 bridge 正常关闭连接后对 BrokenPipe unwrap；改为写入失败时结束代理 loop，保留版本拒绝断言，单测和最终全套通过。
- diff：3 文件，125 insertions / 20 deletions，限于 `rh_engine/src/runner.rs`、`rh_engine/tests/common/joint_support.rs`、`rh_engine/tests/joint_bridge_e2e.rs`；`rh_core/rh_quote/rh_replay` 全目录 diff 为空，exit 0。源码钩子扩展已经父级授权并写入 SPEC-T001。

## 实际验收

| 检查 | 实际结果 | 证据（ops/t2/node/ 下） |
|---|---|---|
| 最终 JF 连续20次 | 20/20，逐次 exit 0、1 passed | T001-logs/jf-final-01.log 至 jf-final-20.log |
| 最终联合全套（include-ignored） | 3/3，逐次9 passed、0 failed、0 ignored | T001-logs/joint-include-ignored-final-1.log 至 -3.log |
| rh_engine release default 全量 | exit 0，19个结果行全部零失败，累计104 passed | T001-logs/rh-engine-release-default.log |
| rh_engine test-mock 全量（最终树） | exit 0，19个结果行全部零失败，累计123 passed | T001-logs/rh-engine-test-mock-full-final.log |
| 父级独立JF抽样 | exit 0，1 passed；fresh head/latch/refusal/1 processed/0 sent | T001-logs/parent-jf-sample.log |
| 父级逐份核验 | 20份完整事件顺序/恢复/拒绝证据＋3份9/9全套；SHA/remote/status/diff | T001-logs/parent-verification.log |
| 节点 sha_gate（初次，历史） | exit 1，缺源码目录 | T001-logs/node-sha-gate.log |
| 节点 sha_gate（最终，严格pipefail） | **exit 0，两次release真实构建成功，f2/f1 SAME/SAME/SAME、run3/run5精确** | T001-logs/node-sha-gate-final.log |

节点实际错误：

```text
/home/ubuntu/hotpath/sha_gate.sh: line 6: cd: /home/ubuntu/hotpath/gate_fd293730fc662310dbfc8400267ebf80874612f3/rh_replay: No such file or directory
BUILD_FAIL_replay
```

父级实际 push 输出：`2e3bb647..fd293730 HEAD -> r20/rust-p4-int4`（普通非force快进）。此前失败日志仍保留：`repro-original.log` 和 `joint-include-ignored-2.log`；后者是已修复JD代理失败，不计入最终三连。

具体环境与命令、逐次27条退出码见 `T001_WORKER_DELIVERY_CN.md`；全部临时文件、构建和日志在外置盘，Mac mock-only，LIVE_TRADING 只作用测试启动的bridge子进程。未访问 ~/rh 或 LIVE_STOP，未真实交易，未启停节点服务。无 mutation：本任务属测试同步修复，采用逐次明确阶段/真实拒绝的正向证据，没有声称运行变异。

## 原待批事项与可审查产物（已获 INBOX 11:50Z 批复）

[NEED-APPROVAL] 依据 `ops/t2/node/ROLE_CN.md` 的“节点上除上述只读闸门外的任何命令”需一级批准。现有脚本不准备新SHA源码目录。需要批准：在 `~/hotpath/gate_fd293730fc662310dbfc8400267ebf80874612f3/` 新建目录，上传已备好的源码包，验证SHA256并以禁止覆盖已有文件的方式解包，再执行现有 sha_gate。不访问 ~/rh、不删任何文件、不改服务/账号/网络配置、不启动代码agent或引擎进程。

本机已生成 `T001-logs/node-source-fd293730.tar`（约55M），仅包含本SHA的11个Rust crate及其Cargo文件，完整包含本地path依赖；已检查tar成员无绝对路径和上级目录跳转。

SHA256：`e37407ab53bea9685beb38eefc4f7eac3134e2132ca18013460e8c658bfc6729`。

准备步骤脚本：`T001-logs/PREPARE_NODE_SOURCE_APPROVAL.sh`，原先未执行，批复后按短SHA目录执行成功。远端目录必须不存在，已有目录时脚本停止；tar使用 --keep-old-files，禁止覆盖。

## 后续顺序

审批后：源码准备 → 节点f2/f1 SAME、run3/run5精确 → 更新本报告为[DONE] T-001 fd293730fc662310dbfc8400267ebf80874612f3 → T-002 基于该tip新建r20/rust-dedup-bprime2。旧r20/rust-dedup-bprime不动。T-002当前因T-001节点验收未完成而未启动。

## 批复后节点闸门完成（UTC 2026-10-07 12:08:56Z）

1. INBOX 11:50Z 批准节点源码准备与闸门；实际使用短SHA目录 `~/hotpath/gate_fd293730/`。原源码包远端校验 `source.tar: OK`，解包使用 `tar --keep-old-files`，未覆盖、未删除。
2. 原git源码包漏掉根目录config编译输入：严格管道检查拿到 `rh_core/src/v2_math.rs:128` 的 `include_str!("../../config/v2_fee_table.toml")` 读取失败。rh_quote也需根目录config。补充包来自同一个fd293730的tracked `config/`，远端hash校验通过，不覆盖解包；包SHA256 `c29ae3a26b7f50eedcbdcfac6ad7a77a3f9fa7293235de3fc3d8d87355903ae8`。
3. 发现现有sha_gate在 `cargo build ... | tail -1` 管道中会掩盖cargo失败并复用共享target旧二进制。该次表面exit0结果不计验收；完整排障日志保留。没有修改节点脚本，最终执行原脚本时使用 `bash -o pipefail`，两次release构建真实成功（12.67s、25.55s）才继续回放。
4. 最终node gate **exit 0**；新二进制：rh-replay SHA256 `03ff391b67c4b43eec7a91562944bba16bb9043e7516ff411745a094ebdd1df6`；rh-engine SHA256 `233efd42c8076fd671d75670637a293124e97cea4a085ab4abe64d97d2ab10f6`。与错误构建时复用的旧hash不同，构建来源已核实。

```text
GATE f2: rc=0 summary.json=SAME orders.jsonl=SAME mismatches.jsonl=SAME
GATE f1: rc=0 summary.json=SAME orders.jsonl=SAME mismatches.jsonl=SAME
run3: Logs 6759/6759; Signals 3301/3301; Order matches 0; Tape misses 0
run5: Logs 27037/27037; Signals 56875/56875; Order matches 65; Tape misses 0
INT3_GATE_DONE
```

实际命令：`ssh -i ~/.ssh/aws-rh.pem ubuntu@18.191.158.48 'CARGO_TARGET_DIR=/data/hotpath_target bash -o pipefail ~/hotpath/sha_gate.sh fd293730'`。

证据：`T001-logs/node-source-preparation.log`、`node-config-preparation.log`、`node-sha-gate-strict-trace.log`、`node-sha-gate-build-diagnostic.log`、最终 `node-sha-gate-final.log`。节点仅default release，未重编live release，因此无新增live build-info；本轮不声称live构建验收。未接触~/rh、未动服务/资金。当前T-001无待批项；后续所有gate须保留真实cargo退出码。

T-001交付分支 `r20/rust-p4-int4@fd293730fc662310dbfc8400267ebf80874612f3`；JF最终连续20 pass/0 fail，原版失败与已修复JD失败日志保留；复审由一级转交。现在继续T-002。

环境补充（T-002核查时发现）：T-001时只显式指定TARGET/TMP，没有指定CARGO_HOME；默认公开registry在Mac主盘 ~/.cargo/registry，已有缓存并非外置软链。后续已复制公开registry到 /Volumes/My Passport/Local-Migrations/codex-t2/cargo-home 并显式设置CARGO_HOME；未复制凭据、未删除原缓存。原测试/节点证据仍有效，不能把此前默认registry写入称作外置盘。
