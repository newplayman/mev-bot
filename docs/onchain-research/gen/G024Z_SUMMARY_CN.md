# G024Z 三链总结

- 执行：Horizen EON、WEMIX、REI Network；仅免费公共 RPC。数据外置 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g024z`。
- 账本累计唯一请求：EON 3、WEMIX 54、REI 5，共 62；按账本唯一 request_id 计数，pre/post 记录共 124 行；各链 ≤1500、总量 ≤4500；未见 429。
- 请求节流：同一进程全局间隔 ≥0.34 秒、单链 ≥1.01 秒；恢复运行从账本最新 dispatched UTC 恢复节流基准。预算结论仅限该外置任务 ledger。
- EON：所试两个无 key endpoint 失败（TLS EOF、read timeout）；无真实窗口、chainId、候选或净利证据，均 UNKNOWN。
- WEMIX：chainId 1111 实测；实测 3600 秒窗口；V2/V3 logs 6/0，合格候选 0；不是机会不存在的证明。
- REI：chainId 47805 实测、latest 可读；历史边界返回 null，续试超时，故窗口和候选 UNKNOWN。
- V4/hook/非标覆盖不完整；不得将未知当零。无候选时按要求不空追 full blocks。
- 公共 closure 只通过 shared `cycle_closure.analyze(tx,receipt)` 调用；本批无候选 receipt；closed fixture NOT_TESTED、WETH/native NOT_VALIDATED。
- Route、closed_loop、net profit、费用全窗覆盖、infra cost、bot count 均 UNKNOWN；不将 observed token flow 或 gross 当真实闭环/bot，不做 G015 定档。
- 不估 USD；原生标识引用官方网络配置但未等同于真实 fee 资产验证；时钟同步 UNKNOWN。
- 逐请求 ledger、错误 raw（如有）、成功 raw body、sha256、链级 manifest 和 stdout 均位于外置目录；错误与缺数据保留 UNKNOWN。
- 离线验证：`python3 -m unittest tests.test_gen_g024z_offline -v`，4 tests passed；未构造经济闭合镜像 fixture。
- 覆盖范围限定为本轮唯一 ID ledger；不声称外部/其他进程请求的全球完整性。

- 二级附注：62唯一PRE/POST、58bodySHA、4无body失败、两真实WEMIX锚与6tx各1Swap核验通过；原采/恢复请求分开，REI初snapshot见cumulative manifest不被末次timeout覆盖。身份符号只参考，不推实际手续费；父修复恢复节流GLOBAL_LAST作用域与公共analyze不支持chain参数（本批未到候选分支），增加恢复回归。经济G015待齐，不补采。
