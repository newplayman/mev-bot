[DONE] T-007 PATH
结论：官方 helper 具备先拿 tokenOut、callback 换 tokenIn 后偿付的零本金路径，但 OP 官方部署地址及 74-pair 逐一可达路由均未证；WETH/WETH 必须走至少两跳 WETH→X→WETH。
每跳 V3 fee、池深和滑点决定是否输出≥amountIn；receiver 得 tokenIn 余额余量，gas 由调用者承担，历史普通 sender receipt 不能外推该 helper 的 gas 或净利。
资料：官方 PoolTogether reference/source、OP deployment table 与 Uniswap V3 factory；没有新链请求、报价或交易。复核为源码与 docs 离线核对；gas、部署、逐 pair route/深度保持 unknown。
详情：[docs/base/T007_FLASH_PATH_CN.md](../../../docs/base/T007_FLASH_PATH_CN.md)；路径限制已发给 T005；若需新增数据源或部署验证再提交一级裁决，现有只读证据足以完成本次任务。
