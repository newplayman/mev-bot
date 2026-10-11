# G024Z WEMIX

- 原窗口：block 125441187（timestamp 1791674928）至 125444787（1791678528），实测 3600 秒；latest snapshot 观测 UTC 2026-10-11 00:28:49，freshness FRESH；本地时钟同步 UNKNOWN。
- Chain identity：eth_chainId 实测 1111；WEMIX/18 decimals 来自官方网络配置说明，未由链上身份接口二次验证。
- 端点：免费 `https://api.wemix.com/`；窗口内 v2/v3 getLogs 完成，日志覆盖/节点归档完整性 UNKNOWN。
- Swap：V2 6 条、V3 0 条；topic 由 runtime keccak 计算并校验 event shape；合格 tx（每 tx 至少 2 条支持日志）全候选 0，抽样 0。
- V4 topic 查询 0 条；hooks/其他非标事件并未穷尽，保持 UNKNOWN。
- 闭环：没有真实候选 tx/receipt 输入公共 `cycle_closure.analyze(tx,receipt)`；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED；closed_loop、route、net profit、infra、bot count UNKNOWN，G015 未定档。
- 费用：无候选，未追空 full blocks；20 块上限未使用。未扫描费用、全窗失败成本 UNKNOWN；不代表为 0。
- 原生 symbol/decimals：WEMIX/18（官方身份资料；实际手续费归属仍 UNKNOWN）；无 actual price，不估 USD。
- 请求账本累计：54 个唯一请求、108 条 pre/post 事件；本轮起始 0、结束 54；无 429。ledger SHA 对应 body 可逐项复核。
- 审计数据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024z/wemix/` 及 `ledger/wemix.jsonl`；stdout `actualstdout.json`。
- 官方网络配置：<https://docs.wemix.com/en/quick-start/account/use-metamask>。
