[DONE] T252 旧 PendingStore 只读盘点与30市场输入冻结

- UTC 2026-10-15T20:42:17.148122+00:00：SSH只读新机 observer/receipt-pending，发现2个 journal（observer-explicit-ua-20261015T1328Z-r1 与 observer-bundlepath-20261015T1104Z-r1），均0字节/0行，待处理0；未对生产调用会a+b打开的PendingStore构造器，未清空/迁移。目录外未据此推断全机pending。
- 注册表 collateral_registry.json SHA 588bb46c7e2753fb73f7804b497aa29460f18c0ec52deef4899fde15726c17c6：241市场，approved且eligible恰30，其余211 excluded。APPROVED-30已保留。
- 单SCALE_FACTOR ABI 0xce4b5bbe发现已被一级实算确认并纳入95d456a18 R3；不造双getter原证。原始返回先采、判定待冻结fix1。
- 原证/结果：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t252-pending-input-0_pxm3w7/ROOT-PENDING-RESULT.json；SSH原输出/注册表/路径均在同目录。0 RPC/0 CU/0生产服务变动。
