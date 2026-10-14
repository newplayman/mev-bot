[ESCALATE] S1-PROBE-LITE 最终授权原文草案：真实只读全路径已 PASS，交一级终审

冻结 commit `5bdf3f465555e070c245719333c2dc402ec5ce60`；sender SHA256 `78c4a5f61ff451db7843ee908ea38d1ef7e8ff95136bb6ce95a8b3f278fc9102`；20项 manifest SHA256 `65ec8399529e4f3501b89d297240a27559409a4c923457b68f1ba77053495d04`。一级已审一行UA修复 ACCEPT；作者12/12回归、独立UA24判据与前版STOP/年龄41判据已核；新机同SHA真实16请求全部HTTP200，健康块52600708返回0xddeb79ba，最终latest52600711（差3块），sign_head_age_s=1.607372284s，socket最小间隔1.148179530s；原R5账89→105/300余195（出原文门槛164）。R5 work空、新gas账未建、key/sign/send=0。真实录制16个RPC响应已0网络回放；篡改健康selector时在第12请求被HEALTH_SELECTOR拒绝。

逐请求原始JSON/时刻/耗时：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/lite-ua-root-stage-bo2h9hb8/real-dry-trace.jsonl`；socket证据`real-dry.stdout`；逐步表`ROOT-DRY-STEP-OUTPUTS.md`；root判据`ROOT-DRY-PASS.json`；录制回放`GOLDEN-RECORDED-RPC-REPLAY.json`。全部保留；旧1c4/e8/ccfb源码和旧manifest作废，不能用于执行。此处只证明签前只读通过，真实最小交易仍未执行。

以下整段待一级终审后由用户本人在 t2-c112 贴出生效；此文件本身不构成用户批准。

> 我授权 t2-c112 在我本人贴出本段起至 2026-10-14T23:59:00Z（到期停止）完成 S1-PROBE-LITE-20261014T1340Z 的最小真钱冒烟，限 Base mainnet / chainId8453，EOA 0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3，合约 0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF，runtime keccak 0x2cccd106c808763a1e068791fe28c2f7de9a07cfd89c2197014d35b116b897dc。仅固定 market 0x9103c3b4e834476c9a62ea009ba2c884ee42e94e6e314a26f04d312434191836 / borrower 0x085f06b314c71849288b9636ea73fe570d5dde2f / calldata SHA256 fc430afa155960fb685e7d8202e50173981c8de42325cb9ae08c75b953e62893（selector0x2bef3c6d）；签前必须在当前块模拟返回健康早退selector0xddeb79ba。不得换目标、calldata、代码、费用参数。
>
> 执行版本必须为 commit 5bdf3f465555e070c245719333c2dc402ec5ce60 / sender SHA256 78c4a5f61ff451db7843ee908ea38d1ef7e8ff95136bb6ce95a8b3f278fc9102；新机目录 `/home/ubuntu/base/c112/staging/s1-probe-lite-ua-final-lite-ua-root-stage-bo2h9hb8`，20项 `lite-final-frozen.json` SHA256 65ec8399529e4f3501b89d297240a27559409a4c923457b68f1ba77053495d04；pins SHA256 7a0578f5bfb69d2f4ec6402642d1e826be23b8086e9437fb6a4898aebacb8d54，R4以来0发送基线证明 SHA256 ec0b53403f029f9603a159794d27845241d9ed208b2332626c6f83777b061f34。授权JSON sender_sha256 必须为78c4a5f6所对应完整上述SHA。固定 `--rpc https://base.drpc.org`，User-Agent为冻结源码中的Mozilla/5.0；只用免费端点、共享物理请求间隔≥1.05s（代码acquire1.15s），禁key2/付费RPC/observer keyed端点。不得临时在审计器改请求头替代源码。
>
> 本轮至多3笔串行、无并发、无加速/替换交易，每笔value=0、gas上限200000、maxFeePerGas=11000000 wei、maxPriorityFeePerGas=1000000 wei；每笔gas及L1费用上界≤$0.03，累计严格<$0.10，保留ETH余额扣费用后≥$40、日gas<$4和净亏损≤$10原闸。费用、余额、nonce、chainId、codeHash、owner、STOP、祖先/canonical与块新鲜度任一未知或不符则不签不发。健康块至末次latest差≤3块，末次header年龄≤6秒；该年龄/STOP闸位于intent及key之前，key加载后sign之前再查STOP。保留两STOP文件：`/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013/work/SEND_STOP` 和 `circuit_breaker.json`，不移除、不删除、不清熔断。
>
> 原R5 RPC profile `S1-SMOKE-EXEC-R5-20261013T1954Z` / `/home/ubuntu/base/c112/staging/s1-smoke-r5-20261013/r5-rpc-budget.json` 上限300，现已用105、余195；所有失败/签前/发送/轮询/收尾均继续计入，不能reset或换profile。出原文余量≥164已满足；真正启动另须剩≥142，签时剩≥82（包括发送、轮询、收尾保留），不足即停止，不能将164错误应用为发送启动硬闸。轮询按冻结lite顺序串行限速，每次receipt之后再读head，至多30轮，确认15块作为收尾硬要求。预算耗尽或任何回执/费用/确认未知，则UNKNOWN+STOP且不得继续。
>
> 新gas账只建于 `/home/ubuntu/base/c112/staging/s1-probe-lite-money-20261014T1340Z/ledger.jsonl`，不得引用R5空work里的gas账。首次初始化0花费之前必须真实latest nonce==pending nonce==R4以来基线1，才能证明此前0发送；nonce不等则停止，不得人工把未知花费写0。私钥只由t2-c112按既有EOA安全文件引用加载，不能打印、复制或写入报告。
>
> lite每笔发送后都保守以UNKNOWN停止（即便有receipt），所以≤3只是总上限、不承诺3笔；UNKNOWN未核清时不得第二笔，更不得删除、改写旧账以开批。遇任何闸失败立即停并保全部日志/账本/现场，不自动重启；不授权套利LIVE、token approval、提款、桥或额外资金处置。收尾只读核交易哈希/receipt/canonical/≥15块确认/latest与pending nonce/0未决交易，实测gasUsed、effectiveGasPrice、l1Fee与新鲜ETH/USD，对gas账及前后余额差，核无新增allowance/token仓位/合约资金/残余债务。未知必须写UNKNOWN保STOP，不能称安全收尾或冒烟成功；至少1笔真实最小交易上链与收尾证据齐全后才报告真钱链路通过。

执行接口仅供 t2-c112 在用户本人贴出后使用，二级未调用：

```sh
/home/ubuntu/base/c112p/venv/bin/python -B /home/ubuntu/base/c112/staging/s1-probe-lite-ua-final-lite-ua-root-stage-bo2h9hb8/ops/c2/gen/probe_lite_money.py --execute --rpc https://base.drpc.org --auth-file "$APPROVAL_FILE" --approval-sha "$APPROVAL_SHA" --user-approved --key-file "$PROBE_LITE_KEY_FILE"
```

授权JSON草案位于 `/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/lite-ua-root-stage-bo2h9hb8/USER-AUTH-ENVELOPE-DRAFT.json`，准确字节SHA256 `2e0e0c51b1d4422054a3361c5947721b756c79a0e17d3a0faadb7da3f27ba612`。t2-c112仅在用户本人贴出之后将获批准数据追加到新唯一文件并按实际字节核SHA；expires=1792022340，上限10/14 23:59Z；不预置任何开批进程或武装标记。

## 一级终审 ACCEPT（收到标记15:30Z；落盘UTC 2026-10-14T15:23:25.083723+00:00）
一级核 commit5bdf3f46 / sender78c4a5f6 / manifest65ec8399 / pins7a0578f5 / baselineec0b5340 / expires1792022340 与冻结代码及ROOT-DRY-PASS一致；费用上界$0.0054/笔、余额$48.4。已交用户本人决定是否在t2-c112贴。原文保持不变。
已知执行边界：dry健康块→末次latest=3块，正处代码≤3闸边缘；真钱运行若超过闸会在intent前停止，无签名/广播/本次gas花费。UNKNOWN账仍须保留，不为继续发送而删除或覆盖。
