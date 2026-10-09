[DONE] T-007 b56d907503084faf38385ce893b8ceb151789ef3

int5 已推送至 `origin/r20/rust-p4-int5`，本地 HEAD、远端 SHA 一致，工作树 clean，diff --check 退出 0。完成 int4 + obs + B′3 集成、本地验证、最终节点只读闸门和启动包 staging 草案；没有部署或启动生产进程。证据目录：`ops/t2/node/T007-logs/`；草案：`ops/t2/node/T007-staging/`。

## 源码与复审

基线 int4 `0fc5d5d2`；obs `8379c3c3` 合并提交 `0d0e81b3`，B′3 `852b579b` 合并提交 `000d2999`。两次合并没有内容冲突，父级以实际父提交、祖先关系与 merge-tree 树对账。AGY 第二轮中断前留下两次合并；未将其中断当作完成验收。两轮 AGY 失败后改由现有 Luna 执行器补齐，证据见 `dispatch-evidence.log`、`WORKER_INTEGRATION_CN.md`。

追加 `54acb1b5`（fastpath 既有 lint 修复，来自独立 `9b45ac97`）和 `b56d9075`（拒单 observation 装箱降低错误值尺寸；burst 对照测试固定 Synthetic 时钟）。局部 range/type alias/分支整理保持逻辑与 API，两个既有高参数 API 局部保留 ABI；没有全局屏蔽 warnings。装箱前后 obs JSON/拒单代码、成功 Sent 判定与 B′ 票据补记保持。burst 改动仅测试，保留完整 JSON 子集断言与 Instant 测时，生产时钟不改。最终相对 int4 共 15 文件、1247 插入/71 删除，未改 rh_core/rh_quote 或 int4 运行文档。见 `parent-final-source-remote.json`、两份 INDEPENDENT_*REVIEW_CN.md。

独立 B′ 复审来自 `ops/rusthot/BPRIME3_REVIEW_852b579b_CN.md` 与 t2-p4 REPORT-T017：ACCEPT_WITH_MINORS，故保留 B′。minor 为同一 Pipeline 实例 Gate true→false 到提交的完整竞态 E2E 尚待未来集成补验，不能以当前测试替代。

## 本地实际验证与范围

逐命令清单 `commands/exits.json` 共 51 项，真实历史统计 44 项 exit0、6 项 exit101、1 项 exit1；`commands/exits-validation-v3.log` 核实全部日志存在、退出码无不符，exit0。成功覆盖如下：

| 验证 | 实际结果及证据 |
|---|---|
| release/default 全套 | 11 个 RH/rust crate 各有通过日志；rust_fastpath 无 Python features 4/4，默认 Python features 补验 4/4。各命令见清单 |
| engine test-mock | 完整套 131 passed / 9 ignored，含 mock-live 19/19；`test-debug-rh_engine-test-mock-final.log` |
| 最终测试小修复测 | release lib 64/64；burst 跨秒定向两轮均退出0；最终 review 2/2；父级直接抽跑最终 mock review 2/2，`parent-final-review-e2e.log` |
| clippy | 各 crate default all-targets -D warnings 通过；engine test-mock 通过，清单列最终日志 |
| release+live | 最终源码、独立外置 target build exit0，`build-release-rh_engine-live-final-b56d9075.log` |
| 禁用测试符号 | 默认 release 4 文件、live 1 文件，各35模式、0违规；父级另扫3个新增票据测试 hook 均无，`parent-final-release-hookscan.json` |
| 构建身份 | 父级实际 --build-info 退出0、features=[live]、test_bypasses_compiled=false，`parent-live-build-info.log` |

测试范围说明：engine default 全套曾通过；随后一次重跑暴露 burst Live 时钟跨秒 deadline 差 1 秒，exit101 原日志保留。最终仅该测试 fixture 改 Synthetic 后做上述定向复测，没有再次运行完整 release integration，不声称最终提交所有全量命令都重跑。ignored 用例保留其原外部桥等前置，不当通过。

其他历史失败均有真实修复/前置解释：rust 缺 ignored panel 时首次101，使用仓库原 `build_07_quoter` 对跟踪输入生成后整套0，生成/输入/输出 SHA 见 `generate-panel-07-quoter.log`；Python 链接补宿主 embed 参数后4/4；共享 target 首次 live build 出现 ruint 类型身份错误，隔离外置 live target 后成功。未改变策略断言或制造行情数据。清单校验首次解析遗漏 COMMAND_RC 标记导致1，修正验证器后0。

Mac arm64 LIVE 二进制 SHA256：`2435cf35779c69c6e17e04628998ae4d10b166a7108377b33c895a102309e3e5`。build-info 没有 git SHA 字段，源码身份依赖最终提交、构建命令、clean 树与包字节核验，不伪造字段。所有 target/cache/temp 位于外置盘，工作树 target 整体移出保存，未删除。

## 最终节点闸门（T-007 已预批）

最终 source.tar SHA256 `6f062cc9b572e9ebbe894fdfd98fc96e8b1af484c32415e511d54420c27fe1f1`，58142720 bytes、402 项；包内逐文件对应最终 git 提交。见 `source-package-b56d9075.json` 与 validation.log。

首次最终准备因 peer cargo 使用 `/data/hotpath_target` 在创建目录前 exit75（BUILD_BUSY）；保存原日志并等待。确认 peer 构建结束后 attempt2 使用新 `~/hotpath/gate_b56d9075/`、校 SHA、不覆盖解包、nice19、指定同构建目录运行既有 sha_gate，最终 NODE_GATE_EXIT=0。实际 `node-gate-b56d9075-attempt2.log` 与父级 `parent-node-gate-b56d9075-validation.json`：

- f2/f1：summary.json、orders.jsonl、mismatches.jsonl 全部 SAME（基线5d8af92）。
- run3：6759 logs、3301 signals、1802 estimates、0 orders；miss0、fallback0/14538。
- run5：27037 logs、56875 signals、28576 estimates、65 orders；miss0、fallback0/70880。
- default rh-replay SHA256 `cf569a11311e4644ff1bfee236b26b2f7caaaf51aad5b90e0d5009e6b5440976`。
- default rh-engine SHA256 `5058e14862122081f5749ca822278adfd546743fade731ed96a8a00b523a96b2`，实际路径 `/home/ubuntu/hotpath/gate_b56d9075/rh-engine`。

初始000d闸门只是历史证据，不代替本轮最终提交闸门。这些节点产物是 default release，不是 Linux LIVE。

## 启动草案与预留边界

交付 `T007-staging/p4_go.draft.diff`、`p4_stop.draft.diff`、对应 draft.sh 和 `STAGING_LAUNCH_DRAFT_CN.md`。计划 LIVE 路径 `/home/ubuntu/hotpath/gate_b56d9075/bin-live/rh-engine` **尚未构建、哈希 pending**，没有把 Mac LIVE 或 default 节点二进制当可部署 Linux LIVE。未来真实 Linux LIVE 构建、manifest 更新与部署另行准备/批准。

税缓存采用已经超集核验的 B：`/data/taxcache_staging/20261008b/trace-slots/rh_tax_probe_cache.engine.20261008b.json`，SHA256 `ace2664dd07fea074e8bb39157c294de62f79a05f15b059b061a6ad81c482e39`，1471 OK，保留旧1443，57未解/跳过；最早 expiry `2026-10-08T18:10:28.472655Z`。未续旧时间戳，未来启动仍须检查 TTL/实际 manifest。生产 manifest 未读取/改写或宣称已通过。

最终脚本路径与 diff 已同步 b56；父级实际 bash-n 两项、go/window-only/stop DRYRUN 三项均0；普通 go/stop 两项均在任何副作用前78拒绝，七项符合预期。见 `parent-draft-final-checks.json`、`parent-draft-final-b56d9075.log`。未部署，未调用正常启停。

blockfinal 不等待、不合入。旧快照000d vs f3db9fdc 的 merge-tree 实际退出1、冲突于 runner.rs/pipeline.rs；这不是最新 tip 检查。预留合同见 `BLOCKFINAL_INTEGRATION_POINT_CN.md`：同批同 fingerprint 要同步逐评估提交或等价批内去重；成功 Sent 自身票据补记不得丢失，Gate/发送失败不得提前写入。未来合入需重新解决两文件冲突及定向回归。

## 待批与安全边界

T-007 无待批动作，预批闸门已完成。本轮不碰 rh/rhlive/P4 window、资金/钱包/私钥/nitro/生产服务，无真实交易或放行。

独立自提 T-006-S 已完成具体本地补丁、30/30父级测试、推送及新的 C 源码包/只读补探脚本；新的 beb0b45b/20261008c 节点补探待一级批准，集中申请见 REPORT-T006-S.md。本任务不借原 b5/20261008b 批准执行新包。

## 后续 T-008 更新（20:42Z 批准后）

T-007交付时的Linux LIVE pending边界已由T-008补齐：实际 `/home/ubuntu/hotpath/p4r2_b56d9075/bin/rh-engine`、SHA a5b104b82b27da0898ac3d0de8ba0d6dbc1fc59b3a290b9063a59b4d37d92bb1，build-info/live与符号扫描通过。T007-staging已同步并重验7项，仍仅草案、未部署，生产manifest/启停仍未来准备。T006-S新C补探也已批准并完成，1524OK/新增53/旧1471不变，详见 REPORT-T006-S.md。以上不改本报告历史验收范围。
