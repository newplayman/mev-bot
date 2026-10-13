[ESCALATE] S1-R3两轮部分接受：签前真实预飞PASS；发送账本残余实反例阻止整体放行，不提交授权原文。
UTC 2026-10-13T15:10:26.556379+00:00。89439/90605已退出；二级独立sender+prelaunch96/15.508s/OK，持久外置fixture（stdout DATA/parent-review/tests-artifact-pinned.log）。首轮94/OK不替代此版。
源码sender blob99fc336abaf0297753d31a8ba34186907f19e17a/SHA6e8a26205cadfb2863ff97aa9d463fe4ade579347be9e575a14f1058cbdc2274；prelaunch blobeb1679dae9b483b4699787f899748ca1c7526f8d/SHA3b52ef6c32740152f6d96933857b2cff4b4e436a4962583cb6bc3d56824985b3，4源/test指纹详manifest.r2.json。
依赖仅stage独立venv，远端Python3.14.4/rlp5.0.0实导入；production cfgSHA95628b0c…f6c756/livefalse/daily$4保留，observer2684789/S02133741/908277实核仍在，未改生产/加载密钥/签发。
二级直接重读52 PRE/52 UPDATE，IDs各唯一且对应，raw52 SHA全部匹配，HTTP均200（健康早退是JSON revert），send/sign/key2请求0；min PRE间隔1.00032s。此数是PRE时间，实际共享闸代码另核1rps，不能把PRE叫socket时间。
R3预算fixed250/profileS1-SMOKE-EXEC-R3-20261013T1352Z/used52/剩198，远端当前52未变；旧超100历史已证>=118、精确UNKNOWN，未reset/挪用。
签前CLI block52556818（14:49:43Z）technicalPASS/NOT_ARMED/signedfalse/broadcastfalse；其stdoutSHA8f15b7b3db7c0ce23ec83ae99a0b784e138d4b6d746b71fa9d5136a9bff60e3c远端一致。
本地preflight.final.exit残留2；二级SSH核同远端stdout/source时exit=0、mtime14:50:18Z，取回parent-review/preflight.final.remote-exit.txt；不是忽略失败或补造退出码，本地旧exit2保留。
原raw二级重算codehash0x2cccd106c808763a1e068791fe28c2f7de9a07cfd89c2197014d35b116b897dc、masked artifactruntime f27ad9ff…cc0532匹配；owner公开0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3，nonce latest/pending1/1，余额19989266450208068wei/$50.44028148。
健康仓位market0x9103c3b4…4191836/borrower0x085f06b314c71849288b9636ea73fe570d5dde2f，非空债务1640965038、HF1.0501698440207718；raw selector0xddeb79ba吻合，健康eth_call实际早退。
Base GPO getL1FeeUpperBound(unsigned530bytes) raw实测13316801239wei，含签名reserve68B；gas200000/tip1000000/maxfee11000000/nonce1，费用上界估算$0.0055850135。是未签名预估上界，不是真实已支付L1费。
缺生产ledger由真实部署tx nonce0/receiptstatus1、owner nonce1/1+stage firstproof过程/账本路径audit支撑初始0，不是缺文件直接当0；proofSHAec0b5340…61f34，生产未初始化。
首轮两项反例翻转：paused used1/PRE1/UPDATE1；expected_limit10000与缺profile实际拒绝，原旧100不可写。send_block15/receiptR+15与summary桥接有测试。
残余二级实反例：mock已经发生fee$0.50，fees存在且breakertrue，但同Sender smoke_prior_spend_usd仍0；settle设置_exclude_fee_tx_hash后未清理，后续成本API漏最后一笔。root未修资金路径/未放行。
超费分支在写fees/outcome后raise，未写results净亏行；累计净亏结果账完整性未证。CLI现有ledger测试只验证既有ledger读出且整体BLOCKED，没有PASS续作入口；stage work_dir与production_ledger_read_path分离后的真实发送重启续作未证。
原始二级证据DATA/parent-review/{audit-recomputed,profile-counterchecks,receipt-fee-countercheck}.json。96tests通过不代表费用止损账完整或发送端全PASS；两轮按协议部分收口，不第三轮同spec。
三级AUTH-DRAFT.md不采作可执行原文：整体代码未过；其债务值1640967719与raw1640965038不符，且$30误写成lifetime（正确普通$20+崩盘$30=$50日硬闸，净亏-10独立，生产$4更低保持）。
只接受签前read-only与本地已证部分，候选留独立WT/证据，未合ART sender/部署；待一级接收剩余真实发送账本问题，当前不向t2-c112下达任何授权/交易指令。
P1原R2 high网络重试15007/guard16343仍在跑（15:30Z）；二级接续此独立待办，observer/S0原PID、Mac新机研究主源与U26D备份不变。
