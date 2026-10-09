[DONE] G-001 MODT 只读监视交付（最终覆盖修订）

工作树 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g001-modt`，分支 `gen/g001-modt`。代码与清单：`tools/onchain_research/gen_modt_watch.py`、`configs/onchain_research/gen_modt_manifest.json`；报告 `docs/onchain-research/gen/G001_MODT_WATCH_CN.md`、`G001_WORKER_CN.md`。

T10候选共136地址，非全链枚举。40个实例有已验证实现源码；补入T5已知RH USDe/USDG及2个Monad view-compatible实例，三者源码 UNKNOWN 但view监测成功。其余93条完整市场记录保留在manifest `coverage_unknown`，监视器不推断这些是非MODT或MODT。覆盖清单为43实例、49市场、借款USD约773,236,472.21。T10市场ID、borrow、快照UTC都在manifest。

RPC endpoint已逐一核 `eth_chainId`：Ethereum 1、Polygon 137、Base 8453、Arbitrum 42161、RH 4663、Monad143。每链Multicall3目标地址runtime需与Ethereum已核参考代码SHA256一致；实际六链均匹配。selector由Ethereum Keccak测试核验，`0x0434fe0b`为heal且不允许；只用固定view selector，无交易/签名/JSON-RPC batch。全局request与retry最小间隔≥2.1秒。若runtime不匹配，只有总周期计算≤300秒才执行直call fallback。

告警条件按R-G03修订为 `getDeviation >= 0.70 * deviationThreshold`，每个实例分别读取阈值、timelock及isDeviant。状态变化/首次已challenge也可告警；baseline跨重启，部分失败不清baseline。最终周期以下均未达70%阈值且状态未改变，通知数0。fake/offline测试使用spy/mock notifier并断言低于阈值不调用，不发测试告警。

最终真实 `--once --multicall`：43样本，42 complete；Ethereum `0x9E1031D287416b45C89d62780768d35dF24DF4Be` 的backupPrice/getDeviation/isDeviant失败，错误原样保留。55外部RPC请求，min gap `2.100300833s`，cycle `114.233s`（10:48:27.302Z–10:50:21.537Z）。6链Multicall runtime检查均通过。没有常驻进程启动。

RH `0xE64849bd4AD03DfaBbe02bb521de19997a19055f` 同状态样本UTC10:45:14.707Z：EIP-1167实现`0x6a16d6fe1ba26e6ba52fda03972b1fe2e31ca729`；primary=`1e24`、backup=`999762480000000000000000`、getDeviation raw=`237548211225565`、threshold=0.5%、isDeviant=false、challenge=false、expiry0、lock57600。Monad两实例实现为`0x2fb531f44409359144fac6e43b8c913a8098265c`，Sourcify HTTP404，保留UNKNOWN；threshold1%、lock14400，当前均未challenge。六条实时通知是早期旧规则历史，原始记录未删；后续全量周期使用R-G03新规则。

证据根目录 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/modt/`；samples、raw_rpc、heartbeat、错误、alerts、notifications及RH/Monad专项文件均在此。ecE51 corrected same-state原始记录 `ecE51_sameblock_multicall_corrected_20261009.jsonl`。

完整测试：`PYTHONDONTWRITEBYTECODE=1 python3 -m unittest -v tests.test_gen_modt_watch`，8 tests `OK`（含Keccak selector、阈值边界与实例阈值、mock低阈值不通知、baseline失败保留、RPC节流/重试、multicall ABI与锁）。Python compile与`git diff --check`均通过；测试artifacts只写外置`test_runs/`。

二级验收后再启动，detach PID保存在外置`watch.pid`。启动与stop前用`ps -p "$(cat .../watch.pid)" -o command=`验证PID确实属于`gen_modt_watch.py`的命令见`docs/onchain-research/gen/G001_WORKER_CN.md`。本次未启动，不存在待stop的monitor PID。
