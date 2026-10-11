# GA4 迁移到 U26D

- 任务：GA4 Base10/8，4107 个 delta 状态点；沿用原有排序、raw 绑定和隐式 checkpoint resume 语义。
- 远端：`u26d` (`/home/u00/mev-research/gen/ga4_base_scope/{tools,tests,data,runtime}`)。
- Mac 原件：GA0、GA1、GA4 `out`、`continuation-out` 与 key2 shared journal 均保留；路径映射记录在 migration evidence。
- 远端副本只把原绝对路径映射为运行时变量；脚本算法不变。原/修改后 SHA 与输入 SHA 见外置 `migration/ga4_base_scope/evidence.json`。
- 远端凭据只引用 `ATS_ALCHEMY_KEY1`；key 值不进入日志、ledger 或参数。Key2 shared ledger 与 ATS 运行账分开，旧 PRE/orphan 保留累计。
- 限制：任务总额不超过既有 25,000 RPC / 650,000 CU 与原 UTC 截止；远端不超过 3 GiB 地址空间、`nice 10`、单线程，最多 5 rps，429 即停。
- 当前运行状态、PID、退出码、预算和资源写入远端 `runtime/`；Mac guardian 每 30 秒核实远端 PID，并以 `exit.json` 排除僵尸，结束后回存到外置 migration 子目录并通知。
- GI/GJ 后续 API 作业可复用 `tools/onchain_research/remote_research_launcher.py`，每任务单独目录；每个 collector 仍须实现自己的 API 预算、速率与 429 stop 闸门。


父验收附注（T215）：迁移doc有界接受，辅助代码/子REPORT不合入、不泛称通用全机资源控制已验证。medium13:06:45Z rc0/工作树整洁；父核远端3302494存活、checkpoint3181已记录点（语义未最终验），两份ATS历史call的request/response ID、参数、rawSHA与预扣绑定过。原Mac guardian54057已退出，父用独立session重挂55719+守护55720，实际状态13:10:58Z更新/SSH失败0，原PID匹配排除旧exit3296815。ATS别名元数据账已补记runtime/ats-key-alias-ledger.jsonl并引用CU账，0CU非RPC；本次预算快照Mac258063+ATS10032=268095CU，原800000总限及GA4 deadline13:14:41Z不变。原Mac2993与远端进度有重新原件验证/查询差异，不视为完全复用；最终状态/HF/net/G015仍UNKNOWN，等退出后验。
