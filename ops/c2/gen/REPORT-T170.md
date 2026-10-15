[DONE] T170 PendingStore689e5c6f首验有限接受，关键未覆路径已交独立high。

2026-10-15T05:59:44.276121+00:00。21925 canonical exit0/双投递正常；实际git HEAD689e5c6f02992dc989fa876c00ac91718d31b9ec、clean、show仅2新增文件（197行组件+206行测试），模块SHA4f6efac68486eb5490801b8913c097ff27c28dd42997d10f0047e44566828a33。
- 两新文件AST禁删调用0。实际test_results.raw外层EXIT0、7/7通过/0.009s，有坏构造ResourceWarning未关file；保留该范围，不等组件准入。RESULT.json缺交，REPORT.txt数7/0/0与raw一致，NOT_INVOKED不伪造0。
- root源码初审：int('0x...')非RPC hex解析；UNKNOWN也加入resolved并移除pending，后续补L1可能冲突；构造即flock到close阻塞双进程；恢复直接信VERIFIED/fee而未重算；blockNumber仅非None未验证。这些待实际反例，不提前称已证漏洞/修好。
- 独立high25569/supervisor25568已派至06:03:17Z，OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-pending-store-independent-667p7qz7，5个小反例与正常控制，外层真实进程退出/0网络，只读模块不改码；锁反例子进程有0.5s超时仅回收自己的测试child。
- HEAD55617/1a71 observer主源未改，本组件尚未接入，也不起drainer/生产进程。费用阈值/S1/R5最后209余91/24均未动；独审后按第二质量小组件修订，不扩大生产范围。
