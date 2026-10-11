# GAQ2 历史现金退出报价

- 输入是 GAQ 接受的 24 状态矩阵；只选精确块元数据已验证的最早 USDC 25829908、USDT 25829917，选取不依赖报价结果。
- Pendle 官方 `IPActionMarketCoreStatic.swapExactPtForSyStatic(address,uint256)` 四字返回 ABI 与官方部署 JSON `$.routerStatic` 地址都以源快照 SHA 绑定。
- 两块均有 StaticRouter 历史 `eth_getCode` 原始响应；1 PT smoke 两次均成功，均按官方四字 ABI 从 response 重建。
- PT、SY、reUSD 与借款币 decimals 由精确块 token `decimals()` 原始 calldata/response 绑定；block hash 继承输入已接受元数据，未新增 `getBlock` 验证。
- 每块 25/50/100% 的冻结 `seized_raw` 共六档均有只读 StaticRouter 调用；六个原始 response 均为 revert，故状态 UNKNOWN 且没有输出金额。
- SY→reUSD 有六条 UNKNOWN 占位、实际调用为零；上游无可用 SY 数量，不派生下游金额。reUSD→借款币现金报价和净现金均 UNKNOWN。
- 离线审计从原始 response 重建状态、金额、费用、token、decimals、ABI、代码与请求绑定；旧首验 raw/ledger/stdout 未改，修复结果在 sibling `final-repair-out/`。
- G015 仍是经济证据待齐：未知现金报价不能推为净利零或 infra 成本零；无可达净额时不据此推进或放弃整策略。
- 报价/模拟不证明实际清算赢家、成交或捕获率；没有签名或交易执行。
- 复核：`python3 tools/onchain_research/gen_gaq_historical_cash_quote.py --offline-audit --out /Volumes/My\ Passport/Local-Migrations/onchain-research-data/gen/gaq2_historical_cash_quote/out/final-repair-out`。
- 回归：`python3 -m unittest tests/test_gen_gaq_historical_cash_quote.py -v`。

二级第二最终验收 T191：9tests、离线audit与23原请求/响应SHA/ID/params核过；父独立解码两smoke四word及六尺寸原revert，七种重签摘要篡改均拒绝。final修订0新增RPC，旧原raw逐字节未改。仅接受两个冻结块的原报价诊断，不宣称全量通用采集/完整现金链已验；六失败尺寸不能外推所有size或整策略放弃。净USD、捕获和G015覆盖比仍UNKNOWN；无第三审。
