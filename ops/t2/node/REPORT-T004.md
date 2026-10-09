[DONE] T-004 5b4e7a6ecc591a353f28d6c408e29e4eaf3aac45

节点 8547 刷新、逐键核验和未武装参数验证已完成，早于 2026-10-08 03:45Z 截止。全部 1528 个候选均已探测：旧 1418 键全部 OK，新 110 键中 25 键 OK、85 键失败并完整列出。新缓存有 1443 个 OK 键，旧键丢失 0；85 个失败新增键仍缺有效税判定。未部署。

## 交付位置与身份

- 分支 `r20/taxcache-node-8547`，本地/远端 SHA 均为 `5b4e7a6ecc591a353f28d6c408e29e4eaf3aac45`，工作树干净。基线为原 S5 依赖版本 `aecf0aafba094917dad3cf9c201e51effad39b95`。
- 节点缓存：`/data/taxcache_staging/20261008a/rh_tax_probe_cache.engine.20261008a.json`。
- 缓存 SHA256：`c61f0dde1338f156744304105bf8064b9a99e17ad74196a52d5468c409ce36b9`，节点与 Mac 证据副本一致。
- 原始探测日志：同目录 `rh_tax_probe_cache.engine.20261008a.probelog.json`，SHA256 `4d6a77234ff0bb809b1c720a1b3f2b72b88eee18a24e910fe44ec901458e1381`。
- checkpoint：同目录 `rh_tax_probe_cache.engine.20261008a.checkpoint.json`，SHA256 `2c3e68875ac0fd98f5a4d7256377653a1c82921471435c8109740cce860d1cf9`。
- 逐键差异、失败详情和校验结果在节点同目录的 `validation/`；本地证据在 [T004-logs](./T004-logs/)。

## 覆盖集与失败事实

旧缓存 SHA 为 `25333701736ef8971982a43317df0fd3522330f3b2592562452be4aa405b007f`。覆盖集为旧 1418 键加新增 110 键，共 1528 键。新增 107 键同时来自当前白名单活跃池和第一轮 watchlist 保守补集；另外 3 键仅来自第一轮保守补集，来源有重叠，不相加。

当前 watchlist 3023 池、白名单 3674 池，两者交集 2938 池，含 481 个活跃代币；覆盖清单逐代币和池级键核验均无遗漏。白名单另外 736 池不在 watchlist，引擎以 watchlist 元数据生成 ingest 地址和 Pipeline，故不属于当前元数据活跃集合。第一轮与当前 watchlist 逐字节相同。第一轮两份诊断共有 89 条 PLAN_TAX_UNKNOWN（59+30），字段无 token/pool，不能精确归因；采用全第一轮 watchlist 保守补集，无法识别 quote 的池加入两侧代币键。证据：[coverage_manifest.json](./T004-logs/coverage_manifest.json)、[独立审计](./T004-logs/T004_COVERAGE_VALIDATION_AUDIT_CN.md)、[父级活跃范围核对](./T004-logs/parent-coverage-scope.txt)。

85 个新增失败键：82 个 SLOT_PROBE_FAILED、3 个 TAX_PROBE_FAILED。完整逐键结果见 [failed-key-details.json](./T004-logs/failed-key-details.json)，纯键列表见 [failed-keys.txt](./T004-logs/failed-keys.txt)。失败未伪造为 OK、未缓存成功时间。失败涉及 48 个代币；只读 eth_getCode 补查显示 1 个地址无代码、47 个有代码，不能据此认定无税或无风险。补查时节点最新块 82682716，时间 18:26:03Z，观测块龄约 0.36 秒。见 [字节码与区块元数据](./T004-logs/inputs/failure-token-code-metadata.json)。

## 实跑与差异

节点固定 `http://127.0.0.1:8547`，实际 chainId=4663。探针 nice 19、5 rps、实际请求硬上限 10000；逐次请求检查 P4_WINDOW，取消/截止及 marker 读取异常停止发送。原探测判定模块保持字节不变：scanner SHA `5408bc17a7467426576834153d824204752fb94dcad5412adff6c782d20b96c2`；cache SHA `7be41ae1aa7180d46c3cffd02227522b702d99af480d7daa34f099fc7ea0f43b`。RPC 客户端禁代理/重定向/写方法，保留原 call_raw 返回结构及合约 revert 后继续原槽搜索的语义，未用第三方 RPC 或付费账本。

原样探针输出（[节点运行日志](./T004-logs/inputs/refresh-20261008a.log)）：

```text
[summary] status=COMPLETE_WITH_FAILURES attempts=3619 cap=10000 failures=85 unprocessed=0 pause_events=0 pause_sec=0.000 cu_estimate=94094
```

另有链检查 1 次、失败代币/最新区块元数据 49 次，共 3669 次只读请求；CU 数字仅兼容估算。P4_WINDOW 没有出现，实际暂停次数 0；暂停/速率等待后重查/marker 异常/截止等行为由本地测试核验。所有节点新文件写入本任务 staging，读取生产输入用于对账，未写 rhlive、未碰 ~/rh 或实盘进程。

启动 SSH 的外层退出码为 255（remote host closed），没有收到 shell 的 PROBE_EXIT；重连确认探针进程已退出、最终缓存/probelog/checkpoint完整，1528 结果逐键齐全，未重发探针。该传输异常及完整结束日志分别见 [node-refresh-launch.log](./T004-logs/node-refresh-launch.log)、[refresh-20261008a.log](./T004-logs/inputs/refresh-20261008a.log)。

独立结果核验：旧 1418 键的判定、sent/received、deficit、rule_version 语义差异为 0；仅 probed_at_utc 全部更新，逐条见 [old-key-result-differences.jsonl](./T004-logs/old-key-result-differences.jsonl)。slots 从 431 增至 443，旧 slot 丢失 0，旧 slot 语义差异 0，逐条时间差异见 [slot-result-differences.jsonl](./T004-logs/slot-result-differences.jsonl)。缓存中 9 个键 deficit_bps 非零，OK 表示有效测量，详见 [nonzero-deficit-results.json](./T004-logs/nonzero-deficit-results.json)。

24 小时 TTL：最早探测 `2026-10-07T18:10:28.472655Z`，最新探测 `2026-10-07T18:22:22.470732Z`，最早过期 **2026-10-08T18:10:28.472655Z**。无非法时间戳或校验时过期键。汇总：[result-validation.json](./T004-logs/result-validation.json)。

## 测试与 Rust 校验

- 三级与父级分别实跑本地回归，11/11、exit 0。覆盖真实 loopback HTTP 返回结构、失败请求预算、拒绝写 RPC/第三方地址/重定向、revert 后原槽搜索继续、有限正速率、等待中出现窗口/提前唤醒、marker stat 异常、取消/暂停中到期零发送、旧失败记录原样恢复、新失败不缓存、断点续跑。父级输出：[parent-unittest-final.log](./T004-logs/parent-unittest-final.log)。
- Mac 与节点真实输入 dry-run 均为 1528 个候选、预计 4328 calls、零 RPC、无候选剪掉。源码包 SHA `eae4d989c386ffe83896fb8ecce79a2d9438f4cb6b3ea63a53cdded7db611514`，节点 sha256 校验后不覆盖解包。证据：[node-source-verify-and-dryrun.log](./T004-logs/node-source-verify-and-dryrun.log)。
- 同 fd293730 的生产 tax_guard.rs（SHA `950cc8989546fb397e1dedf061d23614bfcd034f96a056f23b8f3eec085ac80e`）在 Mac 检查新缓存通过，缺时间戳负例正确拒绝：2 assertions passed，exit 0。证据：[parent-rust-tax-guard-validation.log](./T004-logs/parent-rust-tax-guard-validation.log)。
- 节点既有 rh-engine 二进制 SHA `da449ae83f512c7725bf796213aa1341522dc943569fc81f105b721fc7317458`；build-info 为 release、features=[live]、test_bypasses_compiled=false，help 包含 --tax-cache。完整 staging 参数运行清除武装变量，实际 engine exit 1，脚本验证 exit 0：`L2 armed check failed: --mode live requires environment variable RH_LIVE_ARMED=1`。L2 先于缓存加载/新鲜度和 RPC 启动；本次 CLI 证明参数与未武装拒绝，新鲜度依据上述独立生产函数验证。证据：[node-unarmed-engine-validation.log](./T004-logs/node-unarmed-engine-validation.log)。

部署 rhlive / ~/rh 不属于本任务。85 个新增失败键仍待后续研究或主脑取舍；本任务按 INBOX 允许的“明确列出失败键”完成交付。T-005 已按允许的并行机制在独立 Mac 工作树推进，当前不占用节点；其新 SHA 节点源码上传/闸门批准单独报告。
