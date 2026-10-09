[BLOCKED] G-002b 全窗口采集与G015经济学收口报告

- 任务与窗口：Robinhood (chainId 4663)，7日窗口 78181879..84107863（5925985 blocks）。
- 采集器状态：PID75428与watcher83348已退出；watcher stop_reason=normal、is_full=false；亲生退出码不可知（UNKNOWN），不等于采集成功。
- 采样时间戳：2026-10-09T20:58:54Z；当前 Manifest 去重覆盖 5917648/5925985 blocks (99.8593%)。
- 窗口SHA校验：40ead38b3bd56d52acad2352ee5cd23a52246565593f351405b654c3f50684b1 (匹配原scope：True)。
- Summary核验：summary一致=True，worker errors=0。
- 事实闸门状态：PARTIAL (存在缺口，严禁假fullTop20)。
- 会计纪律：Transfer仅作资金流动凭证，gross!=net，跨token原始整数严禁混加；净利为 UNKNOWN。
- 基础设施成本：公共免费端点可作只读采集；执行所需设施及必要总运维成本UNKNOWN，覆盖比UNKNOWN（不除零）。
- 机制实据路径：Morpho清算样本=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002b/sample_liquidation_receipt.json，事件=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002b/morpho_liquidate_event_amounts_20261009.json。
- G015初判（按净利/成本比率与期权）：STANDBY（低成本待命（待补证））。
- 待命触发与补证条件：按G016接受部分收口，不再自动补采；重新评估需完整覆盖证据或明确限定可用样本，并补逐笔receipt/gas/负债/变现价格与执行成本。
- 政策依据：G015最新判定口径 (policy_hash: edc6ed6e2e686de6...)，交二级验收。
