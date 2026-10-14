[ESCALATE] S1-PROBE-LITE-K1 授权原文草案：最终独立复核与新机无 key 完整只读 dry-run 已通过，交一级终审

冻结 commit `f42212228132cf40b10dc1a47969828b2fbbd152` / sender SHA256 `7e2a01728db2d1680afee207f3f2a66156d728e48e4b0f74a1a6e5a231fbb00e`，144 行；一级16:15代码 ACCEPT。作者16/16回归（171.219s）和独立39/39判据已验，二级抽样复跑独立counter同39/39。旧56320复核钉cf747而工作树已前移，是SUPERSEDED，不冒称最终通过；最终66275已退出exit0。本次改文本strip载key，并把execute载key/owner检查放在第二auth之后、baseline/intent之前；旧悬挂intent永不改写。

新机同SHA完整真实只读dry在2026-10-14T16:23:05Z–16:23:23Z完成，16 HTTP200，健康块52602825、末次latest52602828（差3块），健康早退selector0xddeb79ba，sign_head_age_s=0.199148178s，socket最小间隔1.142776349s，nonce latest=pending=1，余额$48.483255，费用上界$0.005358011319/笔，L1 fee上界9066096470wei；R5 121→137/300余163，未reset。root未读key、未签名、未广播；`key_owner_match=false`明确表示真实key检查留待用户授权后的t2第一步，不能称key已核。新gas账未建立；旧gas账SHA前后均`186878d3b06dfbb5e7fe195f7f0cf3df30cfce5af10b93620f37919d2aa77f48`。16条实际响应0网络golden回放通过；改健康selector则第12请求HEALTH_SELECTOR拒绝。

逐请求原始响应/时刻/耗时与socket证据：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/lite-k1-root-stage-_2u2m2jl/real-dry-trace.jsonl`、`real-dry.stdout`、`ROOT-DRY-STEP-OUTPUTS.md`、`ROOT-DRY-PASS.json`、`GOLDEN-RECORDED-RPC-REPLAY.json`。已知差3块在≤3闸边缘，真钱阶段可能新鲜度拒绝；拒绝必须保现场，不能临时放宽。此处只证明预原文只读通过，尚无真实最小交易上链。

以下整段仅在一级终审后、用户本人于t2-c112贴出才生效，本文件和二级转送均不构成批准。

> 我授权 t2-c112 在我本人贴出本段起至 2026-10-14T23:59:00Z 完成轮次 S1-PROBE-LITE-K1-20261014T1600Z 的最小真钱冒烟；到期停止。仅Base mainnet chainId8453，EOA 0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3，合约0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF，runtime keccak 0x2cccd106c808763a1e068791fe28c2f7de9a07cfd89c2197014d35b116b897dc。仅固定market 0x9103c3b4e834476c9a62ea009ba2c884ee42e94e6e314a26f04d312434191836 / borrower 0x085f06b314c71849288b9636ea73fe570d5dde2f / calldata SHA256 fc430afa155960fb685e7d8202e50173981c8de42325cb9ae08c75b953e62893（selector0x2bef3c6d），模拟必须返回健康早退0xddeb79ba；不得换目标、calldata、代码或费用参数。
>
> 执行仅冻结commit `f42212228132cf40b10dc1a47969828b2fbbd152`，sender SHA256 `7e2a01728db2d1680afee207f3f2a66156d728e48e4b0f74a1a6e5a231fbb00e`，sender是stage内`ops/c2/gen/probe_lite_money.py`，不是旧`tools/base_liq/sender/sender.py`。新机目录`/home/ubuntu/base/c112/staging/s1-probe-lite-k1-final-lite-k1-root-stage-_2u2m2jl`；20项`lite-final-frozen.json` SHA256 `5500cf633a438f1a18fa5dbb22053634d9a43ad6fd7f406b65968e9417203235`；pins SHA256 `7a0578f5bfb69d2f4ec6402642d1e826be23b8086e9437fb6a4898aebacb8d54`，R4以来nonce基线证明SHA256 `ec0b53403f029f9603a159794d27845241d9ed208b2332626c6f83777b061f34`。授权JSON sender_sha256须为上述完整7e2a0172 SHA，round_id须为K1，expires=1792022340；5bdf/78c4旧轮次原文不适用于本轮。
>
> 固定 `--rpc https://base-rpc.publicnode.com`，冻结源码User-Agent Mozilla/5.0，共享物理HTTP间隔≥1.05s（源码acquire1.15s）；只用免费公共端点，禁key2、付费RPC和observer keyed端点。私钥只能由t2-c112在本授权后按既有EOA安全文件引用加载，权限0600，禁止打印/复制密钥/写入报告或命令行值。
>
> t2-c112执行前第一步必须用同SHA源码跑完整 `--dry-run --key-file "$PROBE_LITE_KEY_FILE"`（路径引用），只读取文本strip并比对公开owner，绝不签名、广播或写intent/gas账；须返回DRY_SIGN_STOP与`key_owner_match=true`，并保存真实只读计数、nonce、费用、新鲜度和零签发证据。key缺失/格式异常/owner不符或其他闸失败即停止，不能把无key结果false冒称通过。二级此前的无key真实dry不能替代本步。
>
> 本轮至多3笔串行、无并发、无加速/替换交易，每笔value=0、gas≤200000、maxFeePerGas=11000000wei、maxPriorityFeePerGas=1000000wei，gas+L1费用上界≤$0.03，累计严格<$0.10；扣预计费用后ETH余额≥$40，日gas<$4及净亏≤$10原闸不变。费用、余额、nonce、chainId、codeHash、owner、STOP、canonical及块新鲜度任一未知或不符则不签不发。健康块至末次latest≤3块，末次header年龄≤6秒；闸在dry返回/intent之前；execute载key比owner在第二auth之后、baseline/intent之前，sign前再次查STOP。两停机文件`/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013/work/SEND_STOP`与同目录`circuit_breaker.json`均保留，不移除、不删除、不清熔断。
>
> 原R5 RPC profile `S1-SMOKE-EXEC-R5-20261013T1954Z`，文件`/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013/r5-rpc-budget.json`，总上限300不抬不reset，出原文时used137/余163满足一级本轮工程门槛163。真实启动另须余≥142，签时余≥82；所有失败/签前/发送/轮询/收尾照原账发出即计。本授权第一步key-dry预估16请求后余147，execute签前再16后余131，发送1+最多30轮receipt/head共60+canonical1后余≥69；这是单笔费用查询预算核算，不保证重跑或3笔。预算不足即停；不得将163工程门槛错误用作发送启动门槛。
>
> 只使用新gas账`/home/ubuntu/base/c112/staging/s1-probe-lite-k1-money-20261014T1600Z/ledger.jsonl`，首笔初始化零花费必须链上latest nonce==pending nonce==R4以来基线1；不等则拒绝，不能手工把未知花费记零。旧账`/home/ubuntu/base/c112/staging/s1-probe-lite-money-20261014T1340Z/ledger.jsonl`的baseline+悬挂intent原样留证，SHA256 `186878d3b06dfbb5e7fe195f7f0cf3df30cfce5af10b93620f37919d2aa77f48`，不得清掉/覆盖/重用。新账记录每次intent/settled/unknown，不删不减。
>
> 仅intent之前的纯新鲜度或共享暂停/429失败，才允许预算内最多3次原样尝试；每次启动余≥142，代码/目标/参数不变。不包括intent之后失败、key/owner错误、其他风控/身份/费用异常或预算耗尽；这些停止并升级。不得清共享ban、不绕暂停、不自动重启。lite每笔发送后即便有receipt仍以UNKNOWN保守停止，≤3仅总上限、不承诺3笔；UNKNOWN未核清不得下一笔，更不得改账开批。
>
> 收尾只读核tx哈希/receipt/canonical/≥15块确认、latest与pending nonce、0未决交易，实测gasUsed/effectiveGasPrice/l1Fee与新鲜ETH/USD，对gas账与前后余额差，核无新增allowance/token仓位/合约资金/残余债务。查询均计原R5。未知必须写UNKNOWN保停止，不称安全收尾或冒烟成功；≥1笔真实最小交易上链并完成收尾核验才称真钱链路通过。不授权套利LIVE、token approval、提款、桥或额外资金处置。

接口只供t2-c112在用户贴出后使用；root没有执行下列命令。先核20项manifest和原文/授权JSONSHA，再按顺序：

```sh
/home/ubuntu/base/c112p/venv/bin/python -B /home/ubuntu/base/c112/staging/s1-probe-lite-k1-final-lite-k1-root-stage-_2u2m2jl/ops/c2/gen/probe_lite_money.py --dry-run --rpc https://base-rpc.publicnode.com --key-file "$PROBE_LITE_KEY_FILE"
/home/ubuntu/base/c112p/venv/bin/python -B /home/ubuntu/base/c112/staging/s1-probe-lite-k1-final-lite-k1-root-stage-_2u2m2jl/ops/c2/gen/probe_lite_money.py --execute --rpc https://base-rpc.publicnode.com --auth-file "$APPROVAL_FILE" --approval-sha "$APPROVAL_SHA" --user-approved --key-file "$PROBE_LITE_KEY_FILE"
```

新轮次授权JSON草案`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/lite-k1-root-stage-_2u2m2jl/USER-AUTH-ENVELOPE-DRAFT.json`，准确字节SHA256 `ecf20b685d72b3577e9ee1b3b0a5e7864657e5ee6f853951a70809dcff053ce8`。只在用户本人贴出后由t2-c112将获批数据追加到新唯一授权文件并核实际字节SHA，不复用旧授权JSON、旧stage、旧gas账，不预置开批进程。
