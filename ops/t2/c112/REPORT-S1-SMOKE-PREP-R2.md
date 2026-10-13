[BLOCKED] S1-SMOKE-PREP-R2：完成只读 pinned 预飞代码、mock 回归及新机候选暂存；完整发送路径和实际健康仓位预飞仍未就绪。
工作树：`wt-gen-s1-smoke-prep-luna-20261013`；未提交、未改 ART。R1 未提交候选继续保留，本轮增加只读 RPC 采集与结构化闸输出。
代码：`sender.py` 用正式 `calldata_for`，串行 ≤1 rps、硬限 50 次、只允许 PublicNode/dRPC；读取固定块 chainId/code/owner/nonce/balance/ETHUSD，若有批准仓位则同块精确 eth_call，并拒绝未知 L1 fee。
代码：固定合约地址及 approved registry SHA；生产账本只读，缺/空历史为 UNKNOWN；LIVE=false、审批缺失明确 FAIL；stop 模式不构造 Sender、不读 key 内容、不签名/广播。
限制：未来 `--smoke` 签名/广播/回执/replay/fees-attempts-results 共享路径尚未实现；回执 replay、3 笔跨重启记账及所有异常写 stop 的 mock 覆盖未完成。本单不具备发送条件。
本地验证：`python3 -m unittest discover -v` → Ran 117 tests in 10.448s / OK / exit 0；日志见 DATA `logs/unittest-final.log`。
S0：`python3 -m pytest -p no:cacheprovider -q --ignore=research/test_g4_s0_recall.py --ignore=research/test_g5_s1_viability.py research`（cwd `tools/base_liq`）→ 100 passed / exit 0；见 `logs/s0-pytest-final.log`。
候选 blob：sender.py `d9bed3073386f43009406192c939e8021a1de2b6`；test_sender.py `406dc2e4cdb2cc1f38101951139b73bc60459640`；完整 stage manifest 29/29 MATCH，见 `blob-manifest.txt`、`stage-hash-verification.log`。
暂存仅位于 `~/base/c112-s1-stage-r2-20261013T070737Z/`；不覆盖 `~/base/c112-s1/` 或 `~/base/c112/repo/`。依赖安装仅写 stage/vendor 与 stage/pip-cache。
生产配置只读 SHA256 `95628b0c7512412c2b77b43386a330371532b44d77e60e05e226451c53f6c756`；允许字段：contract `0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF`、chainId 8453、live=false、daily gas `$4`、work_dir `~/base/c112-s1`。未改配置。
预飞 8 次 RPC、PublicNode 8/8 成功；固定块 52543106，链 8453，owner `0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3` 匹配；latest/pending nonce 1/1。
余额 `0.019989266450208067 ETH` / `$50.5500703339671`；ETH/USD `$2528.86069931`。raw keccak code hash `0x2cccd106c808763a1e068791fe28c2f7de9a07cfd89c2197014d35b116b897dc`，缺预期 runtime hash，故 chain_state UNKNOWN。
闸：contract/chain config/owner/nonce/balance/ETHUSD/LIVE_STOP/key stat PASS；live switch/approval FAIL；机会输入缺、日账/累计止损/3笔跨重启/health selector/L1 fee/transaction/codehash UNKNOWN；signing/broadcast NOT_REACHED。退出 2、总状态 BLOCKED。
无真实机会输入，故交易 data/nonce-to-sign/gas/fee 均 UNKNOWN；未做健康仓位 eth_call 或 receipt。账本三文件均缺/不可用，未以空账本 PASS。
`prelaunch_check.py` 静态最多 58 次 RPC（9 tokens × 5 spenders allowances + bytecode/owner/ETH/token balances/historical），超过 50 次总预算，故未执行；不以删闸降请求。
OBS 给定证据显示 PublicNode 与 dRPC 普通方法各 12/12 HTTP 200；本轮只用 PublicNode。此前 mainnet.base.org 的 HTTP 403 保持原分类，不推断与其他 403 来源关系。
无 eth_send*、签名 RPC、真实签名、广播、止损写入、生产服务或开关改动。未触碰节点 18.191.158.48、`~/rh` 或指定 PIDs。
交付证据、完整 `change.patch`、`gitstatus.txt`、`changedfiles.txt`、原始预飞 JSON、授权原文草稿均在 DATA：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-smoke-prep-r2-20261013/`。
结论：代码部分完成、mock/S0测试通过、只读生产预飞部分取证；完整任务 A 未完成，预飞/发送授权未通过。候选 blob 在二级合入前不是 ART 发布版。
