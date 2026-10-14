[ESCALATE] R8授权原文草稿已钉版本；慢canonical实际反例REJECT，当前不可发送，待R8-R2时间闸翻转后更新代码/manifest/轮次再终审。

实际UTC 2026-10-14T08:34:14.502996+00:00。已核commitc86ebcd755fbd94a4f2728a9d9a0d4e7ee6717dd/sender29d76fc59a526100468e2a1e74ba9c81d10d14c3b0f0072d8ea48f09261e7774、16manifest499bcd97451b9435b1a08aaae0ba81381cd3a067bf2e87aafd7c2f613ec29b21；170与8矩阵过，远端真实解释器0RPC/0key/0write加载过，work原样空/R5预算73未变。原系统python无rlp的失败保留，改用既有c112p/venv才PASS。

但是新增只延迟最后canonical3s的原matrix实跑20.982s/exit1：signal105/sign head111/lag6，mocksign/send各1，真实网络/钥/签发0。此版本不能满足签时≤5。以下仅供一级审范围，不能交用户当生效授权。

> 我授权 t2-c112 自本人贴出起至 **2026-10-14T23:59:00Z** 内执行本次 Base S1 最小真实冒烟；过窗未发即停止，需新一轮授权。轮次固定 `S1-SMOKE-R8-20261014T0819Z`，重启不得换轮次或清账。
>
> 只用最终提交 `c86ebcd755fbd94a4f2728a9d9a0d4e7ee6717dd` 的发送候选：sender.py SHA256 `29d76fc59a526100468e2a1e74ba9c81d10d14c3b0f0072d8ea48f09261e7774`；prelaunch_check.py SHA256 `ab04a6d3e504304391d699d7aa194e8e030c7c9de9e1b6b42bee0ac35616d50a`；完整16文件冻结manifest `/home/ubuntu/base/c112/staging/s1-smoke-r8-20261014/r8-frozen.json` SHA256 `499bcd97451b9435b1a08aaae0ba81381cd3a067bf2e87aafd7c2f613ec29b21`（stage config `ad9aeec2f27d5be30cbab1a809f550f898f515afd03f21bedcb8c1f30e0d43b7`、registry `588bb46c7e2753fb73f7804b497aa29460f18c0ec52deef4899fde15726c17c6`）。任一漂移不签发、停止并重新报告；内容型验证按独立复核 ACCEPT、真实录制 golden fixture 回放、R5历史一次73请求预飞证据保留、本R8独立复核与170回归/真实73响应fixture/8格矩阵及0RPC加载自检及本次≥1笔真实最小交易上链收口，不再机械等待65min，SHA绑定保持。
>
> 唯一账户/链/目的地：Base chainId8453，owner `0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3`，合约 `0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`，runtime codehash keccak256 `0x2cccd106c808763a1e068791fe28c2f7de9a07cfd89c2197014d35b116b897dc`。value=0，不转账本金、不做额外approve/桥/库存交易。密钥只按既有0600文件引用加载，不复制、不输出、不进入命令行、报告或日志。
>
> 仅运行独立 `--smoke` 路径，带 `--i-have-current-smoke-send-approval` 和上述 `--smoke-round-id`；production LIVE保持false，不改配置、不放崩盘档、不启动普通sender，不移除任何STOP。本轮 sender 的写入目录固定 `/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013/work`；其 fees/events/results/dedup/attempts/STOP/熔断/round 账本均写此目录，原R3 work及R3/R5 RPC账本不得与之重叠；本轮不得换 work_dir 或轮次清账。只允许≤3笔，逐笔串行，上一笔完成收尾且通过才可下一笔；目标先完成1笔最小真实上链，不能把只读PASS当冒烟完成。
>
> 每笔含L1费用的最坏上界≤$0.03，所有本轮真实费用合计严格<$0.10；gasLimit固定200000（不抬），预期早退gasUsed<130000。保留余额<$40及累计净亏$10停机、日闸现值不抬；每次签名前最新ETH/USD及GPO上界实测，未知/越限不签。不得因预期revert而跳过止损/费用账。
>
> 只针对已审批健康仓位：market `0x9103c3b4e834476c9a62ea009ba2c884ee42e94e6e314a26f04d312434191836`，borrower `0x085f06b314c71849288b9636ea73fe570d5dde2f`，calldata SHA256 `fc430afa155960fb685e7d8202e50173981c8de42325cb9ae08c75b953e62893`。每笔先完成身份、nonce、余额、费用准备，再由sender在当前块直接读position/market自取signal并对同一unsigned calldata做该块eth_call；距旧pin≤5块走当前健康重验，>5块最小刷新且健康早退通过后才推进pin，最多3轮，祖先hash或任何未知不符即不签。随后对同一unsigned calldata做当前块eth_call，必须仍是健康早退selector `0xddeb79ba`，非空仓位、codehash/owner/registry/config/nonce/余额/费用账全部通过；签前signal不得超过5块。第一笔latest=pending=1，后续按已确认nonce顺序，不替换/加价/跳nonce；任一不符停止并报。
>
> 不执行真实清算盈利路径；健康检查若不再是上述早退即不签。真实回执必须status=0且gasUsed<130000，保存早退验证证据；status=1、gas异常、selector变化、reorg/回执不明、nonce冲突、RPC403/429或预算不足、任何UNKNOWN/账本写失败/STOP都立即停新增签发，不自动重启，不为凑3笔重试。出现实际路径偏离，仅核验已发这笔并报，不能扩展套利、提现或其他账户处置。
>
> 免费publicnode/drpc走公共共享≤1rps（本smoke代码间隔1.05s）、禁key2、禁付费端点。S1不使用observer keyed端点、不计其独立namespace预算；dRPC公共与keyed同族共享429暂停。使用固定新profile `S1-SMOKE-EXEC-R5-20261013T1954Z` 的300请求账本 `/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013/r5-rpc-budget.json`；此次签前只读预飞已用73、余227，后续所有签前刷新/发送/轮询/收尾请求含失败均计入，不重置、不另开profile。旧R3 profile与198/250账本保持只读不变。每笔签名前代码硬闸要求剩余请求≥完整单笔路径上界70+收尾保留12=82，不足即0签名并STOP；收尾预算耗尽记UNKNOWN+STOP，不当0。首笔静态预算上界为既用73+启动7+刷新34+发送边界2+保留82=198/300，属保守规划不保证三笔。head/receipt轮询至少间隔2s，确认深度仍15块；因此≤3是上限，不承诺3笔。资金收尾未知时不得标完成。
>
> 每笔receipt后等头块≥receipt.block+15确认，再核latest/pending nonce一致、receipt.txhash/blockhash稳定、gasUsed/effectiveGasPrice/实际l1Fee，实际费用=gasUsed×effectiveGasPrice+l1Fee，以新鲜ETH/USD记账，与前后余额差对上，记录dailyGas/cumulativeNet/roundSpend/txhash并续用原ledger（不排除此tx费用）。最后0未决交易、没有新增allowance/token仓位/合约余额/残余债务须核实；ETH差额只允许已证gas费用。未知不记0，留STOP/现场并报；收尾不授权额外资金处置。
