[DONE] PROBE-LITE Stage A 首笔真实上链独立核验通过；Stage B 仍在途，尚不作批次收尾结论。

- 来源：t2本人终审信封后执行；c2仅只读验收，未下批次指令、未读key/签名/发送/改LIVE/STOP或启停feed。首发时间18:14:47.408Z，route=rh_official，nonce257。
- 真实tx `0x801e460da639ee38e3f8840b2327400ef7ebae336aaafe54b99f7b7060c04b7f`：c2自新机官方RPC只读4请求（UA明确、间隔1s）独立取tx/receipt及前后块余额；status1、from=to=探针b984…、value0、input0x、chain4663/type2。
- feeWei=gasUsed21729 × effectiveGasPrice20100000 = 436535610000；gasUsedForL1=729已含gasUsed，不加算。gasLimit28789≤60000，maxFee40200000wei≤50000000、priority0≤1000000。
- 链上前块余额1894334490915195wei→本块1893897955305195wei，差436535610000wei严格等于gas fee；账本StageA fee与balance_delta亦同，nonce_before257→after258，A_PASS。历史块余额差是独立链上复核，不伪称读取了发送前RPC原响应。
- 账本unique txhash/SETTLED回执已持续增加，StageB rh_official在跑；未把UNKNOWN发送中间态累计为故障，不把旧v5 RECONCILED_NOT_ONCHAIN继承汇总行当本批未上链。正式总数/预算/0未决/LIVE复原留最终收尾核。
- t2窗口一度把fee写成436535610（少1000倍），c2已给只读单位校正反馈；原账本与链上都是436535610000wei。
- 原证外置 `codex-t2/c2liq/probe-lite-first-onchain-c2-20261014/{stage-a-chain-check.json,ledger-filtered-snapshot.json}`；保留NTP发送UTC+mono/boot、receipt块/index、逐笔费，后续join测量由离线工具处理。
- 这证明rh_official首笔最小真实发送；EIRA/BR真实提交、全批收尾、feed首次recv/排位与全栈ms差尚UNKNOWN，不能将StageA等同三路全通过。
