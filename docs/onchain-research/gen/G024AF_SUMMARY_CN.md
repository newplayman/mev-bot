# G024AF 三链主网普查

- 执行时间：2026-10-11 00:49–00:50 UTC；公共免费 RPC；单链 ≤1 rps、总 ≤3 rps；无 429。
- Viction 原窗约 1h，21 请求（累计 21），chainId 88，支持 V2/V3 日志 0、候选 0。
- Neon 原窗口 UNKNOWN；chainId 探测 HTTP 404，1 请求（累计 1）；没有把错误视作空数据。
- Oasys 原窗约 1h，16 请求（累计 16），chainId 248，支持 V2/V3 日志 0、候选 0。
- 所有候选总量分别为 0 / UNKNOWN / 0；receipt 样本分别为 0 / 0 / 0；费用块 0（无候选）。
- 实际覆盖仅 timestamp bounded topic 查询；节点同步、日志完整性、保留范围 UNKNOWN。snapshot freshness 阈值不证明同步。
- V4/hook/非标事件 UNKNOWN；费用/完整 native fee、USD、净利、route、bot/infra UNKNOWN。
- closure 仅调用公共 `cycle_closure.analyze(tx, receipt)`；本轮无 pair 可分析；closed fixture NOT_TESTED、WETH/native NOT_VALIDATED。
- observed token cycle 不作为经济闭合；G015 均 NOT_RATED。无证据支持三档。
- 每链原窗与累计请求见本页/逐链页；逐笔 pre/post ledger、raw SHA/body、manifest 和 actualstdout 在外置 `onchain-research-data/gen/g024af/`。

- 二级附注：38PRE/POST/37bodySHA/1无body全核；4真实锚，Viction3599s/Oasys3596s；Neon404仅端点证据。父修逐链UTC开始文本错误（原写00:29实23:49），raw窗口未改。两链仅标准topic候选0，不证活动0。 原窗口与累计请求分开，未测经济闭环/net/infra/G015均证据待齐，不追加采集。
