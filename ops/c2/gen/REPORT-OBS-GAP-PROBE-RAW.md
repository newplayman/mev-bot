[DONE] OBS缺口免费归档可行性小测：drpc支持单块收据与历史状态调用，publicnode封档
- 预算与执行：总尝试严格控制20/20（drpc 12次，publicnode 8次），单步串行间隔>=1.2s，未重置未超额。
- Head探测：drpc 52546348（09:00:43Z），publicnode 52546349（09:00:45Z），Base chainId 0x2105(8453)。
- publicnode封档限制：对缺口深度[52526121, 52543427]历史调用（getLogs/getBlockReceipts/eth_call）全报HTTP 403，错误提示明确“Archive requests require a personal token”，不可用作免费历史归档源。
- drpc归档与执行能力：
  1. eth_getBlockReceipts在gap_start(52526121)成功返回214笔完整收据（HTTP 200，1.445s）。
  2. eth_getTransactionReceipt(0x936d...3c47)成功（0.602s），与getBlockReceipts同块hash/gas/egp/l1Fee字段100%一致（gasUsed 0xb48a，l1Fee 0x0，effectiveGasPrice 0x0）。
  3. 历史eth_call在gap_start对Morpho.market(0x0068a...1b0)成功返回真实状态hex（0.643s），证实drpc支持该深度的只读合约状态查询。
  4. eth_getLogs对drpc因参数序列化反序列化要求报-32602，日志过滤免费支持阈值标记UNKNOWN。
- 局限与断言：测试仅验证指定块小窗口只读能力，不能外推整个17307块已回填或零清算；UNBACKFILLED_GAP账目保持不变。
- 免费补数分片估算（假设drpc限速1rps且稳定支持）：17307块单块拉取约需17307次RPC，理论时长约4.8小时；若按批次并发/分片需考虑408/429上限。
- 原始证据：DATA/observer-gap-probe-20261013/raw/（20个req json）及probe_ledger.jsonl。
  - probe_ledger.jsonl SHA256: 19a849dc944fcc4a13024b5b22f09b8a653104ef52116b9e19da10ec72b9c06f
  - req_13(drpc getBlockReceipts) SHA256: c4ea054e65ef93e8a32481e8aa29db72e38d527a3762db8a382ba154ad1ac06d
  - req_14(drpc getTxReceipt) SHA256: 17945da0d85d41dbb27c9f98fd38f3a7a02d6b66b9c8ba12efeb60168d29174c
  - req_20(drpc eth_call market) SHA256: 5047d106f05a353931aa3b88dc5ae3a022b2b8d336b9fa8e8198b4689b2ceb6e
- 独立只读：未修改任何repo文件、未碰生产进程599177/438283、未触碰S0/S1。
