[ESCALATE] B8-3 route01 历史机械闭环接受，费用安全及可达日净未证

作者14265c70/2b07d036 WT clean；固定route01，没有扩四路线集合或部署。
先scan新增代码禁删除/自动清理调用0；collector固定OUT/直接write存在覆写风险，冻结不再运行。
c2逐项核92项本地manifest全同；84项与AMD /data/stage-hist-fork-route01-evm-r1-20261014原件同SHA，8项仅本地源码/fixture/编译材料，不声称92远端同。
c2独立已有solc标准JSON重编译exit0，无compiler error；ABI/creation/runtime全部与存档一致，runtime5632B，RSS40,124,416B。
solc输入源码等于128行固定合约，实际RPC codeOverride也等于该runtime；没有池/lender/token余额覆盖。
23个请求id唯一/连续、所有request-response bytes与SHA一致，总72232B、最短1.05s；全部家庭loopback只读，写请求0。
历史chain4663/syncfalse/head88055155，target83350115/hash767c524e…a3728deb；状态块与原tx83350118分列，未证因果创造块。
dummy原code空、WETH余额0及slot0–2零值已保存；只覆写dummy code，无本金预注入。
原错误calldata990107/108仍保留，修正另存990121–123，没有覆盖失败原件。
990123真实成功trace70节点，所有子节点无error；Morpho借10493884169504808wei，两V4 unlock含真实C018 hook、V3回调、approve后全额pull。
ERC20 proxy DELEGATECALL不可重复计流；原transferFrom唯一经济调用金额与assets一致。
V3输出10507623279951265wei、毛余13739110446457wei；只是该历史状态机械差，非USD/net/延迟可达日额。
成功参数minProfit=3/gas=1wei是哨兵；不能由任意caller报气费升级SAFE，费用闸fail-closed未建立。
高minProfit990122三腿后真实ProfitFloor回滚；6个参数/伪回调拒例已由非作者审核。真实underpay、allowance残留及重入负例仍未证。
385281仅成功trace VM execution gas；RH L1-inclusive费用/WETH-native同价证明/误差上界/延迟后状态仍UNKNOWN。
独立非作者luna审核已交REPORT-B8-3-ROUTE01-INDEPENDENT-REVIEW-R1.md，机械ACCEPT、collector复用REJECT、生产SAFE/日净UNKNOWN。
审核报告source→runtime UNKNOWN随后被上述c2独立重编译补证，不回写作者原件或谎称原审已编译。
新R2只读guarded harness交新codex luna high至04:22Z：唯一out、严读闸/预算、原23响应golden、机械/经济结果隔离；本单零新RPC。
原23/24余1关闭不用；下一真实采集须新具体读预算，原collector不复跑。不签发/部署/新feed/LIVE/STOP或生产服务动作。
独核原件外置b8-20261014T0220Z/c2-route01-evm-audit-0400Z/，包含92清单/remote原hash/calltree/独立compiler输出。
