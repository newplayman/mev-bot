[ESCALATE] S1 冒烟授权原文草稿：两次同 SHA 签前只读预飞已验 PASS，待一级审后交用户本人在 t2-c112 当轮确认；本文件本身不是授权。

预飞证据：first 2026-10-13T16:34:40.411Z、second 18:48:31.824Z，相隔8031.413s（133.857min）；15文件冻结manifest SHA256 5a7933f1c0c52a3501e05cd2ead2b1f28007bde01cecd5f4abe2261694508efa。198次免费请求全HTTP200/raw哈希匹配/key2=0，原250账本余52，未签名/广播。第二轮 nonce latest=pending=1，余额19989266450208068wei（约$50.05173），健康selector0xddeb79ba，实测GPO L1FeeUpperBound4868890471wei，预计总费用$0.00564962（估计，不是已付费用）。历史清算模拟不是本次健康早退smoke必需项，未声称generic run_all通过或策略edge/LIVE已具备。

用户可贴的原文：

> 我授权 t2-c112 在 **2026-10-13T19:15:00Z–20:15:00Z** 内执行本次 Base S1 最小真实冒烟；过窗未发即停止，需新一轮授权。轮次固定 `S1-SMOKE-R4-20261013T1915Z`，重启不得换轮次或清账。
>
> 只用最终提交 `bd6ce236` 的发送候选：sender.py SHA256 `822fd1382e827f3ad00e0e2e9adeb9f6240e025d2da8f7fcd661b65e8fe24dd6`；prelaunch_check.py SHA256 `3b52ef6c32740152f6d96933857b2cff4b4e436a4962583cb6bc3d56824985b3`；完整15文件以冻结manifest上述SHA为准（含stage config `f91bc766cc84c77fc1e21d4d6d8eb7d3b5564b9efd77a26960111b126df91278`、registry `588bb46c7e2753fb73f7804b497aa29460f18c0ec52deef4899fde15726c17c6`）。任一漂移不签发，重新按同SHA至少65min两次预飞再报。
>
> 唯一账户/链/目的地：Base chainId8453，owner `0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3`，合约 `0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`，runtime codehash keccak256 `0x2cccd106c808763a1e068791fe28c2f7de9a07cfd89c2197014d35b116b897dc`。value=0，不转账本金、不做额外approve/桥/库存交易。密钥只按既有0600文件引用加载，不复制、不输出、不进入命令行、报告或日志。
>
> 仅运行独立 `--smoke` 路径，带 `--i-have-current-smoke-send-approval` 和上述 `--smoke-round-id`；production LIVE保持false，不改配置、不放崩盘档、不启动普通sender，不移除任何STOP。只允许≤3笔，逐笔串行，上一笔完成收尾且通过才可下一笔；目标先完成1笔最小真实上链，不能把只读PASS当冒烟完成。
>
> 每笔含L1费用的最坏上界≤$0.03，所有本轮真实费用合计严格<$0.10；gasLimit固定200000（不抬），预期早退gasUsed<130000。保留余额<$40及累计净亏$10停机、日闸现值不抬；每次签名前最新ETH/USD及GPO上界实测，未知/越限不签。不得因预期revert而跳过止损/费用账。
>
> 只针对已审批健康仓位：market `0x9103c3b4e834476c9a62ea009ba2c884ee42e94e6e314a26f04d312434191836`，borrower `0x085f06b314c71849288b9636ea73fe570d5dde2f`，calldata SHA256 `fc430afa155960fb685e7d8202e50173981c8de42325cb9ae08c75b953e62893`。每笔刷新当前块signal并对同一unsigned calldata做当前块eth_call，必须仍是健康早退selector `0xddeb79ba`，非空仓位、codehash/owner/registry/config/nonce/余额/费用账全部通过；签前signal不得超过5块。第一笔latest=pending=1，后续按已确认nonce顺序，不替换/加价/跳nonce；任一不符停止并报。
>
> 不执行真实清算盈利路径；健康检查若不再是上述早退即不签。真实回执必须status=0且gasUsed<130000，保存早退验证证据；status=1、gas异常、selector变化、reorg/回执不明、nonce冲突、RPC403/429或预算不足、任何UNKNOWN/账本写失败/STOP都立即停新增签发，不自动重启，不为凑3笔重试。出现实际路径偏离，仅核验已发这笔并报，不能扩展套利、提现或其他账户处置。
>
> 免费publicnode/drpc走整机共享≤1rps、禁key2。续同 `S1-SMOKE-EXEC-R3-20261013T1352Z` 的250请求账本，已用198，余52，不重置、不另开profile或付费端点；发送/轮询/收尾如共用该账本也一并计入。签前先预留至少12次收尾查询，若不足完整单笔路径就不签；因此≤3是上限，不承诺3笔。资金收尾未知时不得标完成。
>
> 每笔receipt后等头块≥receipt.block+15确认，再核latest/pending nonce一致、receipt.txhash/blockhash稳定、gasUsed/effectiveGasPrice/实际l1Fee，实际费用=gasUsed×effectiveGasPrice+l1Fee，以新鲜ETH/USD记账，与前后余额差对上，记录dailyGas/cumulativeNet/roundSpend/txhash并续用原ledger（不排除此tx费用）。最后0未决交易、没有新增allowance/token仓位/合约余额/残余债务须核实；ETH差额只允许已证gas费用。未知不记0，留STOP/现场并报；收尾不授权额外资金处置。

一级审查提示：只读技术闸已PASS，`approval=NOT_ARMED`/signing与broadcast未到达是预期。S0平静日≥3逐对目标仍未达到，本授权只验证发送/回执路径，不放普通LIVE。S1本轮未发生任何真实交易。


## 一级终审定稿（2026-10-13T19:14Z）
一级审过：设计为对健康仓位注定早退（只花 gas、不动本金）、每笔最坏 ≤\$0.03、合计 <\$0.10、签前 eth_call 确认早退 selector、Base OP-stack 费用口径（gas 费 + l1Fee）、15 块确认与余额差收尾，均认可。唯一修改：原窗口 19:15–20:15Z 只有 1 小时且用户处于深夜，属"授权绑定会过期输入"同类风险，改为自用户贴出起至 2026-10-14T23:59Z；轮次 ID 仅作标识不作时限。**用户本人在 t2-c112 贴出下面整段才生效。**

> 我授权 t2-c112 自本人贴出起至 **2026-10-14T23:59:00Z** 内执行本次 Base S1 最小真实冒烟；过窗未发即停止，需新一轮授权。轮次固定 `S1-SMOKE-R4-20261013T1915Z`，重启不得换轮次或清账。
>
> 只用最终提交 `bd6ce236` 的发送候选：sender.py SHA256 `822fd1382e827f3ad00e0e2e9adeb9f6240e025d2da8f7fcd661b65e8fe24dd6`；prelaunch_check.py SHA256 `3b52ef6c32740152f6d96933857b2cff4b4e436a4962583cb6bc3d56824985b3`；完整15文件以冻结manifest上述SHA为准（含stage config `f91bc766cc84c77fc1e21d4d6d8eb7d3b5564b9efd77a26960111b126df91278`、registry `588bb46c7e2753fb73f7804b497aa29460f18c0ec52deef4899fde15726c17c6`）。任一漂移不签发，重新按同SHA至少65min两次预飞再报。
>
> 唯一账户/链/目的地：Base chainId8453，owner `0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3`，合约 `0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`，runtime codehash keccak256 `0x2cccd106c808763a1e068791fe28c2f7de9a07cfd89c2197014d35b116b897dc`。value=0，不转账本金、不做额外approve/桥/库存交易。密钥只按既有0600文件引用加载，不复制、不输出、不进入命令行、报告或日志。
>
> 仅运行独立 `--smoke` 路径，带 `--i-have-current-smoke-send-approval` 和上述 `--smoke-round-id`；production LIVE保持false，不改配置、不放崩盘档、不启动普通sender，不移除任何STOP。只允许≤3笔，逐笔串行，上一笔完成收尾且通过才可下一笔；目标先完成1笔最小真实上链，不能把只读PASS当冒烟完成。
>
> 每笔含L1费用的最坏上界≤$0.03，所有本轮真实费用合计严格<$0.10；gasLimit固定200000（不抬），预期早退gasUsed<130000。保留余额<$40及累计净亏$10停机、日闸现值不抬；每次签名前最新ETH/USD及GPO上界实测，未知/越限不签。不得因预期revert而跳过止损/费用账。
>
> 只针对已审批健康仓位：market `0x9103c3b4e834476c9a62ea009ba2c884ee42e94e6e314a26f04d312434191836`，borrower `0x085f06b314c71849288b9636ea73fe570d5dde2f`，calldata SHA256 `fc430afa155960fb685e7d8202e50173981c8de42325cb9ae08c75b953e62893`。每笔刷新当前块signal并对同一unsigned calldata做当前块eth_call，必须仍是健康早退selector `0xddeb79ba`，非空仓位、codehash/owner/registry/config/nonce/余额/费用账全部通过；签前signal不得超过5块。第一笔latest=pending=1，后续按已确认nonce顺序，不替换/加价/跳nonce；任一不符停止并报。
>
> 不执行真实清算盈利路径；健康检查若不再是上述早退即不签。真实回执必须status=0且gasUsed<130000，保存早退验证证据；status=1、gas异常、selector变化、reorg/回执不明、nonce冲突、RPC403/429或预算不足、任何UNKNOWN/账本写失败/STOP都立即停新增签发，不自动重启，不为凑3笔重试。出现实际路径偏离，仅核验已发这笔并报，不能扩展套利、提现或其他账户处置。
>
> 免费publicnode/drpc走整机共享≤1rps、禁key2。续同 `S1-SMOKE-EXEC-R3-20261013T1352Z` 的250请求账本，已用198，余52，不重置、不另开profile或付费端点；发送/轮询/收尾如共用该账本也一并计入。签前先预留至少12次收尾查询，若不足完整单笔路径就不签；因此≤3是上限，不承诺3笔。资金收尾未知时不得标完成。
>
> 每笔receipt后等头块≥receipt.block+15确认，再核latest/pending nonce一致、receipt.txhash/blockhash稳定、gasUsed/effectiveGasPrice/实际l1Fee，实际费用=gasUsed×effectiveGasPrice+l1Fee，以新鲜ETH/USD记账，与前后余额差对上，记录dailyGas/cumulativeNet/roundSpend/txhash并续用原ledger（不排除此tx费用）。最后0未决交易、没有新增allowance/token仓位/合约余额/残余债务须核实；ETH差额只允许已证gas费用。未知不记0，留STOP/现场并报；收尾不授权额外资金处置。
