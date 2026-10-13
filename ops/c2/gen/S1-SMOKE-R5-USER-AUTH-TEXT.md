[ESCALATE] S1-SMOKE-R5 新授权原文草稿，待一级终审；此文件不构成生效授权。

二级核验截至2026-10-13T20:50:09Z：最终源码7db2d1bb、独立复核ACCEPT、114 tests/0 skip、真实Base录制fixture回放通过。新机一次签前只读预飞PASS（范围仅健康早退smoke）：73/300余227，0签名/0广播、NOT_ARMED。源码、gas、calldata、目标和策略未扩大；本轮变更限预算/轮询及获批≤10行路径修补。独立原证与预飞报告见 REPORT-S1-R5-PREFLIGHT-ACCEPT.md。

下文继承R4一级19:14Z终审定稿，变更为新SHA/16文件manifest、新300profile和账本、新轮次ID及B.0-5内容型验证。窗口仍自用户本人贴出起至10/14T23:59Z。签前必须刷新易变读数，当前nonce1、余额约$50.14及GPO费用不作为后续时刻的固定值；刷新仍消耗同一R5账本。真实最小交易尚未发生，不能称完整冒烟通过。

**一级终审后由用户本人在 t2-c112 贴出以下整段才生效；二级不得自行开批，旧R4授权不覆盖本次R5。**

> 我授权 t2-c112 自本人贴出起至 **2026-10-14T23:59:00Z** 内执行本次 Base S1 最小真实冒烟；过窗未发即停止，需新一轮授权。轮次固定 `S1-SMOKE-R5-20261013T2050Z`，重启不得换轮次或清账。
>
> 只用最终提交 `7db2d1bbc3f82c538477a911925e9577c32b76cf` 的发送候选：sender.py SHA256 `479aeede1dc7737bc5ecfa3cf3c24d949f3d2e79593f5ea3bd094d48f3369a10`；prelaunch_check.py SHA256 `ab04a6d3e504304391d699d7aa194e8e030c7c9de9e1b6b42bee0ac35616d50a`；完整16文件冻结manifest `/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013/r5-frozen.json` SHA256 `e09b25454067fa22cff7b550c5b16c3f683535de97e153cf9d528c2b6a9cef1d`（stage config `14764b914fcaf55dce2a9f3f733fea80b0ec96b8a2636ad727f69454cb0a645c`、registry `588bb46c7e2753fb73f7804b497aa29460f18c0ec52deef4899fde15726c17c6`）。任一漂移不签发、停止并重新报告；内容型验证按独立复核 ACCEPT、真实录制 golden fixture 回放、新SHA一次签前只读预飞及本次≥1笔真实最小交易上链收口，不再机械等待65min，SHA绑定保持。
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
> 免费publicnode/drpc走整机共享≤1rps、禁key2、禁付费端点。使用固定新profile `S1-SMOKE-EXEC-R5-20261013T1954Z` 的300请求账本 `/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013/r5-rpc-budget.json`；此次签前只读预飞已用73、余227，后续所有签前刷新/发送/轮询/收尾请求含失败均计入，不重置、不另开profile。旧R3 profile与198/250账本保持只读不变。每笔签名前代码硬闸要求剩余请求≥完整单笔路径上界70+收尾保留12=82，不足即0签名并STOP；收尾预算耗尽记UNKNOWN+STOP，不当0。head/receipt轮询至少间隔2s，确认深度仍15块；因此≤3是上限，不承诺3笔。资金收尾未知时不得标完成。
>
> 每笔receipt后等头块≥receipt.block+15确认，再核latest/pending nonce一致、receipt.txhash/blockhash稳定、gasUsed/effectiveGasPrice/实际l1Fee，实际费用=gasUsed×effectiveGasPrice+l1Fee，以新鲜ETH/USD记账，与前后余额差对上，记录dailyGas/cumulativeNet/roundSpend/txhash并续用原ledger（不排除此tx费用）。最后0未决交易、没有新增allowance/token仓位/合约余额/残余债务须核实；ETH差额只允许已证gas费用。未知不记0，留STOP/现场并报；收尾不授权额外资金处置。

## 一级终审（2026-10-13T21:02Z）：ACCEPT，原文不改
- 一级独立核：提交 7db2d1bb 存在；该提交下 sender.py SHA256 = 479aeede…3369a10、prelaunch_check.py = ab04a6d3…616d50a，与原文一致。bd6ce236→7db2d1bb 的 sender/prelaunch diff 只涉及预算 profile / ledger 路径闸 / 轮询，**无 gas、费用、tip、calldata、nonce、selector、目标仓位改动**（diff 中 research/ 下 S0 文件不在冻结 stage 内，stage 仍用 R4 冻结 host guard）。
- stage config SHA 由 f91bc766 变为 14764b91：以二级报告为准（仅预算 profile 字段），一级未 SSH 复核，记为二级证据。
- 已知效率限制（非安全问题）：本次签前预飞用 73 次；若每笔签前刷新同量，余 227 大概率只够 1 笔（目标本就是 ≥1 笔）。预算不足即 0 签名 STOP，属 fail-closed。
- 用户本人在 t2-c112 贴出上方整段即生效；R4 授权作废、不覆盖本次。
