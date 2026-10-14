[ESCALATE] S1-SMOKE-R6 新配置授权原文，待一级终审；此文件不构成生效授权。

二级截至2026-10-14T04:18:44.751502+00:00：配置只改 work_dir 一行，冻结代码15项不动；新config SHA ad9aeec2f27d5be30cbab1a809f550f898f515afd03f21bedcb8c1f30e0d43b7，16项r6-frozen manifest SHA 70ddc7ffbaa9c46bb403d323dd2c1549c13531b450264e48208570a91b41b2a6。R3 work只读实核不存在/目录清单为空，0 STOP/熔断/哨兵可复制，新R5 work新建空目录；global LIVE_STOP路径未改，未移除STOP。原配置/R5 manifest完整备份，R5 RPC预算仍73/300/余227，零新链上预飞。

独立codex luna high静态review ACCEPT，远端冻结sender加载自检 PASS/0 RPC/0 key open/0 ledger write（只读stdlib架构检测file -b Python二进制有精确白名单，原失败输出保留），规范路径互不重叠。继承同代码R5已核真实录制fixture/114回归与原一次73请求预飞；R6不再额外做73次链上预飞，每笔签前刷新仍用R5原账，预算不足按原82硬闸0签名停。尚无真实smoke，不能称冒烟已完成。

下文相对R5终稿变更仅：work_dir、新config/manifest pin/文件名、轮次ID及因此必要的配置路径内容型验证表述；窗口和所有资金/链/目标/calldata/gas/费用/nonce/STOP/预算规则原样。R5已因旧write路径BLOCKED，本R6必须用户本人重新贴出；二级不开批、不自行认原授权覆盖新配置。

**一级终审后由用户本人在 t2-c112 贴出以下整段才生效。**

> 我授权 t2-c112 自本人贴出起至 **2026-10-14T23:59:00Z** 内执行本次 Base S1 最小真实冒烟；过窗未发即停止，需新一轮授权。轮次固定 `S1-SMOKE-R6-20261014T0418Z`，重启不得换轮次或清账。
>
> 只用最终提交 `7db2d1bbc3f82c538477a911925e9577c32b76cf` 的发送候选：sender.py SHA256 `479aeede1dc7737bc5ecfa3cf3c24d949f3d2e79593f5ea3bd094d48f3369a10`；prelaunch_check.py SHA256 `ab04a6d3e504304391d699d7aa194e8e030c7c9de9e1b6b42bee0ac35616d50a`；完整16文件冻结manifest `/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013/r6-frozen.json` SHA256 `70ddc7ffbaa9c46bb403d323dd2c1549c13531b450264e48208570a91b41b2a6`（stage config `ad9aeec2f27d5be30cbab1a809f550f898f515afd03f21bedcb8c1f30e0d43b7`、registry `588bb46c7e2753fb73f7804b497aa29460f18c0ec52deef4899fde15726c17c6`）。任一漂移不签发、停止并重新报告；内容型验证按独立复核 ACCEPT、真实录制 golden fixture 回放、同代码R5已完成一次签前只读预飞、本R6配置路径独立复核 ACCEPT 和0RPC加载自检及本次≥1笔真实最小交易上链收口，不再机械等待65min，SHA绑定保持。
>
> 唯一账户/链/目的地：Base chainId8453，owner `0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3`，合约 `0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`，runtime codehash keccak256 `0x2cccd106c808763a1e068791fe28c2f7de9a07cfd89c2197014d35b116b897dc`。value=0，不转账本金、不做额外approve/桥/库存交易。密钥只按既有0600文件引用加载，不复制、不输出、不进入命令行、报告或日志。
>
> 仅运行独立 `--smoke` 路径，带 `--i-have-current-smoke-send-approval` 和上述 `--smoke-round-id`；production LIVE保持false，不改配置、不放崩盘档、不启动普通sender，不移除任何STOP。本轮 sender 的写入目录固定 `/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013/work`；其 fees/events/results/dedup/attempts/STOP/熔断/round 账本均写此目录，原R3 work及R3/R5 RPC账本不得与之重叠；本轮不得换 work_dir 或轮次清账。只允许≤3笔，逐笔串行，上一笔完成收尾且通过才可下一笔；目标先完成1笔最小真实上链，不能把只读PASS当冒烟完成。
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


## 一级终审（2026-10-14T04:21Z）：ACCEPT，原文不改
- 一级逐句 diff R5 定稿 vs R6：仅轮次 ID、manifest 路径 / SHA（e09b2545→70ddc7ff）、stage config SHA（14764b91→ad9aeec2）、内容型验证表述、新增 work_dir 条款（s1-smoke-r5-20261013/work，不与 R3 work 及 R3/R5 RPC 账本重叠，本轮不得换 work_dir 或清账）不同；窗口、资金 / 链 / 目标 / calldata / gas / 费用 / nonce / STOP / 预算规则逐字相同。代码 SHA（sender 479aeede、prelaunch ab04a6d3）未变。
- 远端 config diff（仅 work_dir 一行）与"R3 work 不存在、0 STOP 可复制"以二级 + 独立复核证据为准，一级未 SSH 复核（避免读取含密钥路径的配置）。
- 用户本人在 t2-c112 贴出上方整段即生效；R5 授权作废、不覆盖本次。
