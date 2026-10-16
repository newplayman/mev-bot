[DONE] 部分闭合

## 样本闭环

- N88367970：借出/归还 211025053499111183 WETH；两池腿 transfer、两币 10 组持有人余额差均闭合；`ArbExecutedN` 利润 263253297857423 wei。
- N88414793：借出/归还 449735970480069620 WETH；中间币两腿各 1614945379391996562241；WETH 输出 450691199681159445；余额差闭合，事件利润 955229201089825 wei。
- 两笔均核对 6 笔真实 transfer call/event，排除 4/6 个 delegatecall 重复帧；贷款净额为 0。只对本样本金额/状态观察到零转移损耗。
- 绑定旧 calldata、runtime SHA `adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4`、执行器覆盖和固定块前后 canonical hash；补采前后余额与旧状态一致。
- 模拟 gas 与 trace gas 分别相差 -23 / +13437；gas 价格/费用未证，费用结论 UNKNOWN。

## 采集、安全与边界

- 原始 27 request/response 的 SHA 和 JSON-RPC id 全匹配。新采集两笔 `eth_simulateV1`，完整 request/response 原字节、params、id、时间、SHA 均保留；共 15 逻辑请求 / 131061 字节。
- d3-111-claude 只读 loopback 健康为 chain `0x1237`、`syncing=false`、head age <1 秒；共享 pacer 导入并成功 claim。原始帽为 128 / 64 MiB / 16 MiB，未扩帽。
- 合同测试最终 13 项通过；最终全源码扫描 31 文件、0 禁项匹配，端点 / allowlist / size-cap 检查通过。结果见 `analysis/forbidden_scan_new_v4.json`。
- N88416710 回滚，不作为税证。139 项中 136 未测、3 个样本涉及 token 全部资格 false；全局税与策略收益 UNKNOWN。
- T376 指定 `TAX-ROOT-CHECK.json` 在本 WT 对应仓库路径缺失。旧 159 项 manifest 的 forbidden-scan 文件与旧清单不符；原件未改，新清单记载漂移。
- intake v1 曾读取不存在的 `eligible` 字段，属于空集式检查；本报告使用真实 `production_eligible_recommendation` 字段重算 139 项，全为 false。
- 过程中的早期 owner-slot 解析、测试 fixture 与审计器尝试均保留真实返回码；修正版本复跑通过。独立 reviewer 未分配，本人为作者自核。
