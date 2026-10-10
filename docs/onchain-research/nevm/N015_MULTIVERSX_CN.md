# N015 MultiversX 当前验收状态

- [DONE] medium严格普查拒收；源83a364e6，三真实对象与原始HTTP批次一致，hash/owner/status/fee/shards/SHA已核。
- 原验证器以receiver合约dust代替signer库存；显式合成A盈利但B大额流失仍strict，误判已复现。
- collector/verify对A是否算dust不一致；函数/event重复计数、SCR/跨shard完整性缺证。
- 背景100随机索引未下载，不是实测覆盖；旧strict0/921与tip0拒收。
- 全链候选、日净额、可达、执行成本覆盖比UNKNOWN；三档待证，保留免费观察条件。
- high45min按v2接续，优先冻结缓存离线修复；失败/三raw/STARTED证据在N015/MULTIVERSX。
