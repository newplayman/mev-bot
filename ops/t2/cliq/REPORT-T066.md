[ESCALATE] T066：三条通用执行器历史机械接受；保护/费用/部署尚未放行，M4/G1 UNK2026-10-14T16:46:40.416048+00:00N。
时间：2026-10-14T16:46:40.416048+00:00；用户目标=尽快一笔正向套利上链，本轮0真实交易/部署。
- 67244非作者审核：报告SHA754560d587559b4096e8dc8ea919419a99dc0a07b2d82bb317129f1169bec824；独核AMD job-result.json与三route result SHA、真实trace零error。
- 冻结source1244a476794bc4023e38b4abc2f66e9ea0ad2d24fa0acf4243364b56c2d8114e；runtimeadc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4；locked实际slot2，旧slot3失败保留。
| 路线 | 状态块 | 借=还 WETH wei | 毛增 WETH wei | VM gas |
|---|---:|---:|---:|---:|
|01|83350115|10493884169504808|13739110446457|475036|
|02|84204008|15619964996976246|10598026718256|534907|
|04|83423284|186891988173227847|9253388728073|785094|
- 历史闸仅非初始重同步/目标<=同步head−100；只覆写空dummy runtime与控制slot0/1/2，不覆写真实AMM/lender/token资金。job3145021/三child已结束。
- 累计34/120 RPC、198573/64MiB。peer“1.049>=1.05”错误，跨route Client reset节奏未证，不接受cadence PASS；新单统一>=1.10s保留原件。
- 机械minProfit=0、VM gas非L1-inclusive全费、日频UNK2026-10-14T16:46:40.416048+00:00N；禁止据此宣布正净收益/部署闸通过。
- 保护负例 ETA：资金luna96466本轮16:56Z截止交首结果；c2预计17:10Z前抽验（非完成承诺）。
- golden ETA：同单16:56Z三路线离线原件回放；源码/运行时/请求/返回绑定后c2抽验；缺件即逐项UNK2026-10-14T16:46:40.416048+00:00N，不拿旧专用合约代替。
- 含L1费用 ETA：同单16:56Z给三条same-N/same-calldata NodeInterface估算或明确阻断，c2预计17:10Z核单位/边界/minProfit>=3×gas。历史估算不称实付。
- 如上述原件齐备且通过，预计17:30Z前交新增证据非作者复核；全部过闸立即报一级等用户确认部署，不承诺部署时点。来源或计费语义缺失则当轮报阻断及下一ETA。
- 67030验收：reportSHA c4b7f14a838c621f22c09f1edbebd6f4854fcea80255d6dfdf934126cc354b5b；源码实际仅拒0x64/0x6a、未编译，两块首笔均0x6a，prestate数组未接cache、真实V3后态/环路缺，G1有效n0/DEGENERATE。
- Mac73MiB≠AMD剩余内存；不接受以此放弃已授权AMD编译。独读先前AMD原日志12PASS只证明准入/组件测试，非全块G1。
- 当前M4系统R2 luna96244（已有agy断线回退）；V3 cache/cycle R1 agy medium96454；保护/golden/fee luna96466（资金计费例外）；deadline各16:56:07–08Z，双守护已记TASKS，实核在跑3=agy1+luna2。
- PROBE61原账本SHA db20d540…c245、61 settled nonce257..317；原sender未存ACK接收时钟。root旧regex误匹配send_*，新correction已排除；提交ACK耗时与transport timeout数仍UNK2026-10-14T16:46:40.416048+00:00N，零值探针不作套利成交。
- 官方文档明确公共sequencer https://sequencer.mainnet.chain.robinhood.com；只读chainId HTTP200/-32601、21.859358ms仅HTTP可达，不是发送耗时/提交鉴权证据；旧worker“无端点”已纠正。
- LAT4仅准备WSS/TLS/有限handler/恢复包，未生产切换；rolling attempts上次4=软上限；须新核<=2且原recorder恢复命令可证，再交一级审；不额外占M4/合约执行器，不新开官方feed。
- 原件：AMD /data/stage/rh-history-root-data-gate-20261014T160848Z；独立审WT wt-liq-rh-2to4-independent-review-r1-20261014T161349Z；当前批 codex-t2/c2liq/rh-close-required-gates-20261014T163805Z/items.json；root修正 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-closeout-20261014T164640Z。
部署后预期早退单笔冒烟准备（现在仅清单，不能借旧零值探针信封发送套利）：
1. 锁定最终source/ABI/runtime/storageLayout/构造参数；独立ACCEPT、三路线golden、保护负例、含L1费闸证据齐全；用户本人确认部署及单笔冒烟风险范围。
2. 部署后只读核chainId4663、地址codehash、owner/paused/hook白名单与PoolManager配置；dummy历史override不代表真实部署。
3. 固定一条真实路线，以超过已证毛额的minProfit构造预期早退；历史/当前只读call核预期error selector、退出点及gas上界；不使用approve/转账/非零value，不修改真实池。
4. 复用PROBE-LITE已证signer/单路transport/nonce锁/STOP/预算/15s回执轮询，补executor to+calldata与预期revert处理；旧zero-value-self-send校验不能直接放行合约调用，代码交luna、独立复核+golden，不碰真实key。
5. eth_estimateGas对预期revert可能报错：不得忽略后盲发；按只读trace得到含L1受审gas上界，预算不足/费用未知/nonce未决/STOP即停，不回退不重试风暴。
6. 用户授权后只由t2-liq执行一次；核canonical receipt.status=0且预期退出可证、nonce恰+1、余额差=gasUsed×effectiveGasPrice、资金/借款零残留，记录实际失败成本。非预期即UNK2026-10-14T16:46:40.416048+00:00N+停止，禁止据失败冒烟直接开套利LIVE。
