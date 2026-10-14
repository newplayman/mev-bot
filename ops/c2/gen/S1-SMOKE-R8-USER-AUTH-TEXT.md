[ESCALATE] S1-SMOKE-R8最终授权原文已备，交一级终审；未经用户本人在t2-c112贴出，二级/三级均不得签发。

最终commit `2fcfc956c9f7fcce87c1b364844bd6a7ff4f34dc`；sender `5917a293b7a6d7130f3eeb4ba70fc5a049c3ed835b83db34e7c985928892fe85`；manifest `7206e1309fb757b48ed9b6e4588ebaa7f6f7dc7ca9797d60dcfcb8a8c6135665`。独立复核ACCEPT，已钉SHA的5395基线对最终sender实测11行新增/1行删除（只smoke实际HTTP间隔闸）；全量172/172、8/8矩阵、三个dispatch后延迟与原0.654875s反例最终1.054289s翻转；0RPC/key/sign/send。模型测试最小HTTP间隔1.050014s/签时滞后≤5/预算上界198/300；旧失败日志原样保留。真实73录制fixture未改，状态/位置矩阵中的合成字段标mock，不冒称链上预飞。

新机冻结16文件仅sender/test_sender两pin更新，其余14与R6一致；production解释器离线加载自检10:03:22Z PASS，审计0网络/0key/0write，缺用户授权smoke明确拒绝，R5 work原样空、RPC预算73/300且SHA未变。NTP已独立只读验证同步，chrony UTC偏差610ns/rootdispersion247us；2s与250ms前提须执行前再核。原文只承担本次最小健康早退，不构成普通LIVE批准。未进行新链上预飞，真实最小交易仍是用户授权后的必需收口步骤。

以下原文须经一级终审后由用户本人贴到t2-c112：

> 我授权 t2-c112 自本人贴出起至 **2026-10-14T23:59:00Z** 内执行本次 Base S1 最小真实冒烟；过窗未发即停止，需新一轮授权。轮次固定 `S1-SMOKE-R8-FINAL-20261014-5917a293`，重启不得换轮次或清账。
>
> 只用最终提交 `2fcfc956c9f7fcce87c1b364844bd6a7ff4f34dc` 的发送候选：sender.py SHA256 `5917a293b7a6d7130f3eeb4ba70fc5a049c3ed835b83db34e7c985928892fe85`；prelaunch_check.py SHA256 `ab04a6d3e504304391d699d7aa194e8e030c7c9de9e1b6b42bee0ac35616d50a`；完整16文件冻结manifest `/home/ubuntu/base/c112/staging/s1-smoke-r8-final-20261014-a48b595b/r8-final-frozen.json` SHA256 `7206e1309fb757b48ed9b6e4588ebaa7f6f7dc7ca9797d60dcfcb8a8c6135665`（stage config `ad9aeec2f27d5be30cbab1a809f550f898f515afd03f21bedcb8c1f30e0d43b7`、registry `588bb46c7e2753fb73f7804b497aa29460f18c0ec52deef4899fde15726c17c6`）。任一漂移不签发、停止并重新报告；内容型验证按独立复核 ACCEPT、真实录制 golden fixture 回放、R5历史一次73请求预飞证据保留、本R8独立复核与172回归/真实73响应fixture/8格矩阵及0RPC加载自检及本次≥1笔真实最小交易上链收口，不再机械等待65min，SHA绑定保持。
>
> 唯一账户/链/目的地：Base chainId8453，owner `0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3`，合约 `0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`，runtime codehash keccak256 `0x2cccd106c808763a1e068791fe28c2f7de9a07cfd89c2197014d35b116b897dc`。value=0，不转账本金、不做额外approve/桥/库存交易。密钥只按既有0600文件引用加载，不复制、不输出、不进入命令行、报告或日志。
>
> 仅运行独立 `--smoke` 路径，带 `--i-have-current-smoke-send-approval` 和上述 `--smoke-round-id`；production LIVE保持false，不改配置、不放崩盘档、不启动普通sender，不移除任何STOP。本轮 sender 的写入目录固定 `/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013/work`；其 fees/events/results/dedup/attempts/STOP/熔断/round 账本均写此目录，原R3 work及R3/R5 RPC账本不得与之重叠；本轮不得换 work_dir 或轮次清账。只允许≤3笔，逐笔串行，上一笔完成收尾且通过才可下一笔；目标先完成1笔最小真实上链，不能把只读PASS当冒烟完成。
>
> 每笔含L1费用的最坏上界≤$0.03，所有本轮真实费用合计严格<$0.10；gasLimit固定200000（不抬），预期早退gasUsed<130000。保留余额<$40及累计净亏$10停机、日闸现值不抬；每次签名前最新ETH/USD及GPO上界实测，未知/越限不签。不得因预期revert而跳过止损/费用账。
>
> 只针对已审批健康仓位：market `0x9103c3b4e834476c9a62ea009ba2c884ee42e94e6e314a26f04d312434191836`，borrower `0x085f06b314c71849288b9636ea73fe570d5dde2f`，calldata SHA256 `fc430afa155960fb685e7d8202e50173981c8de42325cb9ae08c75b953e62893`。每笔先完成身份、nonce、余额、费用准备，再由sender在当前块直接读position/market自取signal并对同一unsigned calldata做该块eth_call；距旧pin≤5块走当前健康重验，>5块最小刷新且健康早退通过后才推进pin，最多3轮，祖先hash或任何未知不符即不签。随后对同一unsigned calldata做当前块eth_call，必须仍是健康早退selector `0xddeb79ba`，非空仓位、codehash/owner/registry/config/nonce/余额/费用账全部通过；签前signal不得超过5块；最后latest/canonical之后，结合latest header墙钟年龄与monotonic后续耗时执行签前时间闸，UTC时钟需同步且相对可信时间偏差≤250ms、当前规范块间隔按≥2s核验，任一前提未知/异常或保守界>5则不签。第一笔latest=pending=1，后续按已确认nonce顺序，不替换/加价/跳nonce；任一不符停止并报。
>
> 不执行真实清算盈利路径；健康检查若不再是上述早退即不签。真实回执必须status=0且gasUsed<130000，保存早退验证证据；status=1、gas异常、selector变化、reorg/回执不明、nonce冲突、RPC403/429或预算不足、任何UNKNOWN/账本写失败/STOP都立即停新增签发，不自动重启，不为凑3笔重试。出现实际路径偏离，仅核验已发这笔并报，不能扩展套利、提现或其他账户处置。
>
> 免费publicnode/drpc走公共共享≤1rps（本smoke代码在实际HTTP发出边界以monotonic锁循环补睡至至少1.05s，原529共享guard保持）、禁key2、禁付费端点。S1不使用observer keyed端点、不计其独立namespace预算；dRPC公共与keyed同族共享429暂停。使用固定新profile `S1-SMOKE-EXEC-R5-20261013T1954Z` 的300请求账本 `/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013/r5-rpc-budget.json`；此次签前只读预飞已用73、余227，后续所有签前刷新/发送/轮询/收尾请求含失败均计入，不重置、不另开profile。旧R3 profile与198/250账本保持只读不变。每笔签名前代码硬闸要求剩余请求≥完整单笔路径上界70+收尾保留12=82，不足即0签名并STOP；收尾预算耗尽记UNKNOWN+STOP，不当0。首笔静态预算上界为既用73+启动7+刷新34+发送边界2+保留82=198/300，属保守规划不保证三笔。head/receipt轮询至少间隔2s，确认深度仍15块；因此≤3是上限，不承诺3笔。资金收尾未知时不得标完成。
>
> 每笔receipt后等头块≥receipt.block+15确认，再核latest/pending nonce一致、receipt.txhash/blockhash稳定、gasUsed/effectiveGasPrice/实际l1Fee，实际费用=gasUsed×effectiveGasPrice+l1Fee，以新鲜ETH/USD记账，与前后余额差对上，记录dailyGas/cumulativeNet/roundSpend/txhash并续用原ledger（不排除此tx费用）。最后0未决交易、没有新增allowance/token仓位/合约余额/残余债务须核实；ETH差额只允许已证gas费用。未知不记0，留STOP/现场并报；收尾不授权额外资金处置。

## 一级终审（2026-10-14T10:06Z）：ACCEPT，原文不改
- 一级核：提交 2fcfc956 存在；该提交下 sender.py SHA256 = 5917a293…92fe85、prelaunch_check.py = ab04a6d3…（未变），与原文一致。
- 一级逐句 diff R6 定稿 vs R8：仅轮次 ID、提交 / sender SHA、manifest 路径 / SHA（→ 7206e130）、验证表述、签名信号自取与 ≤5 块 / 最小刷新 / 祖先核验、签前时间闸（header 墙钟年龄 + monotonic、时钟偏差 ≤250 ms）、HTTP 物理间隔 ≥1.05 s、S1 不用 keyed 端点、预算规划 198/300 不同；资金 / 链 / 合约 / 目标仓位 / calldata / gas 200000 / 每笔 ≤$0.03 / 合计 <$0.10 / ≤3 笔 / nonce / STOP / 止损 / 15 块确认 / 收尾规则逐字不变；stage config SHA 与 work_dir 与 R6 相同。
- 远端 manifest / 新 stage 内容以二级 + 独立复核证据为准，一级未 SSH 复核。用户本人在 t2-c112 贴出上方整段即生效；R6 授权作废。
