[ESCALATE] R-G05 Alchemy 重探取得目标链与当前头区块；执行次数超出限定

- 指令依据：MSGLOG 2026-10-09 13:01:08Z；不复用 G002b 旧 403 作为新结论。
- 凭据仅从 `~/.config/mev-research/base_rpc.env` 纯文本解析 `RPC_RH_ALCHEMY_HTTP`；脚本不 source/eval，不打印凭据、URL、header、body 或异常 repr。
- 首轮解析因文件含其他变量而在发 RPC 前拒绝；脚本修订后仅识别其他变量名并跳过 RHS。目标键要求唯一、单行、值非空且无展开；仅进程内存暂存。
- 当前外置脚本 SHA-256 `41d1b12a098dbef3410917a6df0c25149f7e9a409bf9906e9ac23944325173d5`，`py_compile` 通过；执行版重建副本 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/rg05_reprobe/reprobe_alchemy_executed_version_reconstructed.py` SHA-256 `d0ea13624428ef4d18608301a6d856531725eecc3ade708eb947d104ce4d6ad2`，匹配运行前 shasum 输出；原始源码未单独留存。
- **执行偏差**：修订 parser 后的首次 RPC 运行中，虽然传 `opt_in_alchemy=False`，配置副本仍含 `opt_in:true`，构造函数因此自动做 chainId+head；脚本又手动做同两项。输出 attempt count 由 3 增至 4，实际为 2 次 `eth_chainId` 与 2 次 `eth_blockNumber`，违反单次 chainId 限制。已停止探测；未再尝试修订版。
- 实际命令：`python3 /Volumes/My\ Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/rg05_reprobe/reprobe_alchemy.py`
- 工具输出转录（非 raw capture）：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/rg05_reprobe/tool_stdout_transcript_20261009T1326Z.txt`，SHA-256 `faf361c1abe9096e48354d9c83ecab958944ac9c921a667a2bed8ca8b8c80a54`；exit code 未被工具历史捕获。
- 探测前共享 `rh_alchemy_lastresort` cooldown 已过期；请求经 `EndpointPacer` 与共享 DB `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/pacing.db`；未关闭或重启任何进程。
- HEAD 可标记 `HEAD_VERIFIED`；`eth_call`、archive state、`eth_getLogs` 仍为 `UNKNOWN`，不得放行其能力。无后台采集启用证据，不声称当前采集正在用 Alchemy。
- 下一 runtime 接入：由 runtime 安全注入该单一 env 引用，使用 pool 的 Alchemy opt-in、共享 pacer 与 cooldown；先记录端点尝试/成功及 fallback share，运行期兜底占比目标 <10%；其余 method capability 保持关闭，另行授权和实测后再评估。不要重启现有 G002b PID 22557。
- 本脚本已修正配置副本 `opt_in=false` 的构造问题；只做静态语法核对，未再发 RPC。
