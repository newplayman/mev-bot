[BLOCKED] G-009 多链资金流最终G015会计收口报告

- 冻结窗口与链：Sonic (chainId 146)、HyperEVM (chainId 999)、Monad (chainId 143)；原截止 20:50:05Z Controller自然结束。
- Sonic：windowSHA=98f27149e509b14a...(match=True)；blocks=185470/185470 (100.00%)；transfers=521360；analysisSHA=57744b40462a4294...；状态=READY。
- HyperEVM：windowSHA=80197e3140c29d55...(match=True)；blocks=263520/263520 (100.00%)；transfers=1539335；analysisSHA=4deb1234ca686870...；状态=NOT_READY（区间并集虽100%，旧失败记录row90使严格审计未就绪，不能称完整验证）。
- Monad：windowSHA=c5da744dd9d8f295...(match=True)；blocks=503986/858220 (58.72%)；transfers=2913179；analysisSHA=23f2ed1c051b7f0a...；状态=NOT_READY。
- 会计纪律：转账净流不等于已实现net利润，跨token原始整数严禁混加；零价格覆盖，真实net利润为 UNKNOWN (不称已实现套利)。
- 基础设施成本：免费接口可用于只读采集；实际执行基础设施增量/必要总成本UNKNOWN，净利及覆盖比UNKNOWN，不除零。
- G015三档初判（按净利/成本比率与期权）：STANDBY（低成本待命（待补证））。缺失net/cost/机制证据，但有可用免费数据工具，保留待命。
- 待命触发与补证条件：补齐三链主要资产DEX流动性与价格源覆盖以核算净利；明确多链运维节点必要总成本与可达份额。
- Watcher缺口与父审说明：原待验收 d04a2873 watcher 已二轮父审仍存在 PID 仅脚本 substring 和 Hyper 旧 analysis 跳过缺口；本收口不擅自第三轮独审，不修改其 controlflow，已离线fresh收口；一级G016裁决不再开发watcher、不补采缺口。
- 政策依据：G015最新判定口径 (policy_hash: edc6ed6e2e686de6...)，交二级验收。
