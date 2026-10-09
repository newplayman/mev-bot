[ESCALATE] R-G05 Alchemy 重探取得目标链与当前头区块；执行次数超出限定

- 指令依据：MSGLOG 2026-10-09 13:01:08Z；不复用 G002b 旧 403 作为新结论。
- 凭据仅从 `~/.config/mev-research/base_rpc.env` 纯文本解析 `RPC_RH_ALCHEMY_HTTP`；脚本不 source/eval，不打印凭据、URL、header、body 或异常 repr。
- 首轮解析因文件含其他变量而在发 RPC 前拒绝；脚本修订后仅识别其他变量名并跳过 RHS。目标键要求唯一、单行、值非空且无展开；仅进程内存暂存。
- 外置审计脚本：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/rg05_reprobe/reprobe_alchemy.py`；SHA-256 `41d1b12a098dbef3410917a6df0c25149f7e9a409bf9906e9ac23944325173d5`；`py_compile` 通过。
- **执行偏差**：修订 parser 后的首次 RPC 运行中，虽然传 `opt_in_alchemy=False`，配置副本仍含 `opt_in:true`，构造函数因此自动做 chainId+head；脚本又手动做同两项。输出 attempt count 由 3 增至 4，实际为 2 次 `eth_chainId` 与 2 次 `eth_blockNumber`，违反单次 chainId 限制。已停止探测；未再尝试修订版。
- 实际命令：`python3 /Volumes/My\ Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/rg05_reprobe/reprobe_alchemy.py`
- 实际非敏感输出：`chain_id=0x1237 probe_count=3 utc=2026-10-09T13:23:40Z`；`probe_status=HEAD_VERIFIED block_number=0x5049f6c probe_count=4 utc=2026-10-09T13:23:41Z`。
- 探测前共享 `rh_alchemy_lastresort` cooldown 已过期；请求经 `EndpointPacer` 与共享 DB `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/pacing.db`；未关闭或重启任何进程。
- HEAD 可标记 `HEAD_VERIFIED`；`eth_call`、archive state、`eth_getLogs` 仍为 `UNKNOWN`，不得放行其能力。无后台采集启用证据，不声称当前采集正在用 Alchemy。
- 下一 runtime 接入：由 runtime 安全注入该单一 env 引用，使用 pool 的 Alchemy opt-in、共享 pacer 与 cooldown；先记录端点尝试/成功及 fallback share，运行期兜底占比目标 <10%；其余 method capability 保持关闭，另行授权和实测后再评估。不要重启现有 G002b PID 22557。
- 本脚本已修正配置副本 `opt_in=false` 的构造问题；只做静态语法核对，未再发 RPC。
