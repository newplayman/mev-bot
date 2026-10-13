[ESCALATE] 首medium共享闸REJECT-1；6测试通过但确定性排队反例仍违反1rps，observer兼容patch不安全，未部署。

- medium90109/guard95328已退出；候选hostguard184152a4.../blob08a7759...、测试274bdfe3...及实际diff核过。二级6tests/7.264s OK（imports明确指WT，不用模糊部署目录），原测试S1/OBS实际重用新函数而非冻结源码，不能作为真实兼容证明。
- parent-review/counterexamples.json：持C2 host锁→S0先native timestamp后排队→observer下一native dispatch→松C2锁，真实模拟socket间隔0.0003159046s；要求>=1s FALSE。先native后host锁的队列延迟破坏实际派发闸，源码双层逻辑入口不能当socket安全。
- observer patch按原source209附近持global lock sleep<=60后return；调用者照常请求，既不能保证暂停又阻塞其他端点。report_rate_limit吞native失败、坏ban/last写失败仍放行也需failclosed。未部署/未改observer/U26D或S1。
- 新机observer脚本只读取得原源78394bytes，SHA c32e25e4ad5a36b9077ad431a75455e19ae114cbf8b1eb1ff7acd7808adde0b2，保留供AST提取纯gate测试。S1冻结源码822fd138...只读提函数，不初始化钱包。
- 首质量失败→同任务high R2 16208 PPID1/guard16387 PPID1，deadline18:45Z。须实际3参与者/确定性排队翻转/坏状态0socket/原budgetmutex真实回归；若observer需生产兼容只准备最小安全patch后一级批，不能自己部署。两轮不足部分收口，不第三。
- 18:13:35实只读：S0 3077954/observer2684789/shadow908277均alive；candidateHB loop1600/line338/offset130672。watch第4轮18:03:13再429，65RPC/144.69s/319仓/coverage0，ban到18:13:13。预算仍125/250。不是报价恢复，不签发；不凭429推provider精确限额或确证因果。
- 独立新408诊断medium16949/guard17116只local/mock，deadline18:45Z，保留成功cache/分批进度原因需实证，不改sharedgate/S1/生产。
