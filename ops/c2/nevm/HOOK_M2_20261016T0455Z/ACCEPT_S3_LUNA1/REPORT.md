本单策略日收益UNKNOWN；C057已测部分全赢容量$254.66/day仅作引用，不是全量min或实得收益。
# HOOK-M2-S3 Luna1 evidence repair
- Status由校验变量生成：PARTIAL；未决读请求=1，原因保留为UNKNOWN。
- 当前快照：head 0x55aa1c4 / 0x145aa22d3974f6eda2088ae84ecc7a8ccfb347e110653aee5885ee7a5d227a45 / 2026-10-16T05:20:33+00:00；新完成响应=32，其中fresh证据记录=20。
- 历史来源S3：原始响应SHA复核=166；原证据记录=71；旧响应不复制进luna1；历史锚块hash未绑定=71项（UNKNOWN）。
- 证据总记录=91；逐对象引用出现=175，唯一可解析hash=91，未解引用=0。
- Fresh health/代码请求数=32；新证据仅覆盖5 hook代码与EIP-1967三槽各一，当前代码摘要见code_identity.json。
- seq33：eth_syncing请求为PENDING-only；r2同号文件与S3旧原件SHA相等=True，mtime相同=True；因O_EXCL冲突终止，不把旧响应绑定为新响应。
- 离线整数TickMath/槽位/位图检查=5池；非零tick样本=3，零样本=2；仅语义自洽检查，不宣称部署布局全证。
- PoolKey→PoolId重算并与S1存档log-derived事件抽核=5；匹配=5；原 receipt/trace payload未在本轮重新打开。
- 来源SHA：PoolManager=3b6ab111dadf613e3cfd617e4b1c6ab75b5445cd15cbe52d7c6207fc02449717；StateLibrary=eebdbc1b6e431072ce5521b9e1b603d43831e3b6e062743e6665e070d5cf8a1a；TickMath.sol=272d4f6d3ff9ae33596ebcdb84a71a3c2d4542ae8fb5c88ddf1aca8043f5d06b；Pool.State/Slot0源码、StateView地址/源码及compiler-to-runtime闭环缺失，布局维持PARTIAL。
- 离线链校验：请求SHA=91/91；raw/result=91/91；block tag=91/91；fresh head hash=20/20；layout原始字段解码=40；fixture=3/3。
- schema v1离线结构验证=PASS（errors=0）；指标限定S3/r2五候选子集，K1七日事件指标=UNKNOWN。
- fail-closed fixture=3/3；同seq异源异raw可分离、缺ref/无source碰撞被拒。
- M1历史收益摘要SHA=aca15807b3f9fb2dd99f9606ca5ab6a023002dbdc11d608b1b6413f273b3e1df；M1 runtime code identity=UNKNOWN，未与当前0x55aa1c4 hook bytes混为一项。
- 网络/RPC新增读取=0；没有交易、签名、部署、资金、外部API或生产操作。
- 关键文件：RESULT.json、entries.jsonl、evidence.jsonl、manifest.json、source_index.json、raw_sha_manifest.jsonl、offline_checker.py。
