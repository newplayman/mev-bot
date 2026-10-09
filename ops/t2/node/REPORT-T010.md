[DONE] T-010

第二轮双候选启动包已交付到 `ops/t2/node/T010-staging/`，仅本地staging，未部署、未执行节点或生产动作。

## 双候选与参数

| 候选 | 源码 SHA | Linux LIVE 路径 | binary SHA256 |
|---|---|---|---|
| A / int5 | b56d907503084faf38385ce893b8ceb151789ef3 | /home/ubuntu/hotpath/p4r2_b56d9075/bin/rh-engine | a5b104b82b27da0898ac3d0de8ba0d6dbc1fc59b3a290b9063a59b4d37d92bb1 |
| B / int5b | 204974c20bf1009dafe64e42277142f018c8ce74 | /home/ubuntu/hotpath/p4r2_204974c2/bin/rh-engine | ceebd5419d41de2cdb95361ab93f06a59663e2f4e6e77319659b6e3c48504302 |

A 使用其既有legacy路径，不传其不支持的quote CLI。B binary默认legacy，草案两阶段engine数组与DRYRUN明确带 `--quote-mode block-final`。开关取自T018 `calibration-headproof-results/supervisor.jsonl` 的真实 `record=launched,label=block-final,argv`；原记录SHA `2d7ea0a0589eaef244165f0cfd0e11241dadce3f409a88ccc014d712b3c88a0a`，完整原样记录已复制包内 `evidence/t018-actual-command.json`。该实际argv没有独立seal/canonical/completion CLI；B按固定204源码canonical RPC worker的parent/hash/getLogs/header复核封块，rpc-timeout默认800ms、argv未显式覆盖。T018使用后续a752 binary，不声称后续封块优化进入204，也不把其影子观察当204实测。其它影子参数不是封块开关，未擅自移植。

Canary 1单/gas2e14；window engine上限200单/gas2e15/21600s（6h）、K3五时序和ETH起始价格均沿用第一轮。两阶段bridge用window stage、共享governor上限200含canary，成功canary后最多剩199名额，不清零账本。可调项已列 `--min-net-profit-usd` 默认0.03与plan `target_net_usd` 0.03两个独立利润门槛，以及engine/governor/signer/bridge多层额度；当前没有修改数值。

## C缓存验收

两套全部tax路径、manifest cache key与TTL检查引用统一 `/data/taxcache_staging/20261008c/trace-slots/rh_tax_probe_cache.engine.20261008c.json`，SHA256 `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc`。

父级实跑既有 `VALIDATE_STAGED_CACHE_C.py` exit0/VALID_PARTIAL：B的1471旧key零丢失，record/slot/timestamp零变更；C1524条、新增53 OK，剩3失败与1native排除如实列。最早expiry `2026-10-08T18:10:28.472655Z`；23:48:16Z剩66131.7s、覆盖当时6h计划，但必须启动时重新验TTL，未续期。证据 `T010-logs/parent-cache-revalidation.json/.log`、`parent-cache-ttl-snapshot.json`，已复制包内evidence。

首次误用旧B轮固定1443基线验收器，因1471基线不匹配未通过；没有放宽校验，随后使用现有C专用器通过。失败结果保留 `cache-first-attempt.json`。

## 包与实际验收

每候选有p4_go/p4_stop草案与相对T007的最小unified diff；A stop无需改动，diff为空。README、candidate-manifest、九项proposed manifest、原始检查输出及evidence均在staging。原T007文件hash全部保持不变。

三级14/14、父级独立14/14：四份脚本 `bash -n`；每候选go默认/--window-only及stop的 `P4_DRYRUN=1` 实跑exit0；每候选normal go/stop实跑exit78，既有最前guard在任何副作用前拒绝。未设置武装变量、未启动engine/bridge/RPC或触碰任何STOP。初轮B window-only DRYRUN漏显示flag（13/14）已修正，失败日志保留。

父级最终检查：四脚本hash与十四项实测记录一致、四diff与actual source逐字相符、manifest全部payload hash一致；SHA256SUMS的17个文件全部OK/exit0。脚本在文档补全前后未改，无需重复引擎或完整工程测试。本地shell输出不冒充节点参数加载、生产输入或实盘放行证明。

最终candidate-manifest SHA256 `4f053c26eab940d90be5c5f3a0f8cd979ec62b3a1487a375901cccd2cf2ddf08`；SHA256SUMS自身SHA256 `af07050830d93a7689e96a3f8d531ebaa9b80c308e70aec32d9b63bc44f92e9c`。实际命令/argv/env/exits：`worker-checks.json/.log`、`parent-package-validation.json`、`parent-final-package-integrity.json`；包内evidence含父级检查副本。

AGY优先两轮前台100秒均timeout124、无交付，保留真实log/exit，不把wrapper完成当worker成功。其后现有Luna bprime制包、jf独立核合同/脚本/最后文档增量，父级逐项验收。独立报告 `INDEPENDENT_CONTRACT_CN.md`、`FINAL_STAGING_REVIEW_CN.md`、`FINAL_STAGING_DELTA_CN.md`及逐文件hash JSON。

## 启动前清单与交付边界

清单已覆盖nonce latest=pending、余额、LIVE_STOP及Governor停止标志、研究暂停与P4_WINDOW建立顺序、watchdog/PID/starttime、engine socket→bridge、canary receipt/ACK/settled后再升window、150秒drain与账户收尾证据。live-trading-gate技能仅用于检查该清单，没有执行放行。

生产FORMAL_INPUT_MANIFEST_T002_FINAL.json未读取/写入/验收；go未执行部分要求assembled_files_sha256恰九项，旧cache key未换C会fail closed。包内FORMAL_INPUT_MANIFEST_T010_PROPOSED.json是8份公开档案+C真实hash的provisional/approved=false清单，不是生产就绪或审批依据。其P4_USER_COMMANDS档案仍指向旧p4_fd293730，二选一后需据实际候选用户命令重建正式清单，不能直接部署该proposal。继承TTL helper不逐条拒绝malformed/future timestamp，此固定C另经严格验收timestamp_errors=[]；运行前需重复严格验收，不能只靠宽松helper。

本轮无待批事项。二选一、实际部署与启动是后续决策，当前包的non-DRYRUN guard保持exit78。没有访问rhlive/~/rh、生产.env、钱包/私钥、节点或真实sequencer，没有执行启停或交易。
