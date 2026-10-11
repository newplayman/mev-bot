# G-A2 ETH 历史状态波次

独立工具 `tools/onchain_research/gen_ga2_eth_wave.py` 核验冻结 GraphQL 原始页 SHA 与每个事件的 block、txIndex、logIndex、txHash、market、borrower 指针。普查仅限 2026-08-25 UTC、ETH、PT-reUSD-10DEC2026 两个指定市场的 33 个事件；按规范链序为每事件读取 +1/+2/+3 共 99 个状态目标，不外推至全资产或全日代表性。

RPC 将 run/request ID、实际 method/params、原始 body SHA 与预算预扣绑定；共享 key2 journal 加锁并在派发前 fsync，速率 1 req/s、日志范围最多 10 blocks，429 即停止。只从环境变量派生 ETH Alchemy endpoint，持久 endpoint 隐去 key；响应含 secret 则停止且不保存 body。

只有 chainId、Morpho 部署代码、三笔历史状态 smoke、区块时间戳与真实回执事件绑定全部验证后才跑全量。位置、market、params、oracle、IRM rate 使用相同历史区块，按向上取整借款资产与 WAD Taylor 利息计算 HF/maxBorrow；零债务清零、HF≥1 健康。状态证据不等于我方捕获、净收益或可执行报价；无同块前态及可证历史路由时保持 UNKNOWN。

本次最终证据见外置盘 `gen/ga2_eth_wave/out`：smoke VERIFIED；33/33 pointer、99/99 状态 method/params/rawSHA/block 绑定及整数复算通过；末状态为 45 零债务、30 健康、24 不健康、0 UNKNOWN。首次全量实现的 oracle/IRM 索引和 price selector 错误所产生响应保留在 RPC 账本；随后用独立 ID 修复重取，最终值均以 `oracle_request_id`/`irm_request_id` 指向的原始响应复核。

对 24 个不健康状态，在各自历史块用官方 [Uniswap V3 部署地址与接口](https://github.com/Uniswap/v3-periphery/blob/main/deploys.md) 检查直接池，测试 100/500/3000/10000 四档 fee，未发现直接池，因此没有可证 direct quote。其他 venue/间接路径未知；报价、捕获量、可达性及净额不作推断。同块清算前 shares UNKNOWN，G0153 多波次证据仍 pending。

二级有界验收附注：10tests/1140请求原件SHA+实际ID+预扣params核过，父99状态整数深复算45清零/30健康/24不健康，96直接池查询原calldata与结果零地址核过；共享74669CU、余725331，GA2预扣40278CU无孤立请求。原首次错误响应全部保留，不将正常入口误称可复跑99状态；父修正一处delta输出缩进及未用Repay topic常量，更新后pytest核过，完整新采集入口未经再次RPC验证。原件artifact/tool SHA与父修后版本分开。另路径/captured/net/同块前态UNKNOWN；本轮只第二波状态数据，不代表三波经济闸门已通过。
