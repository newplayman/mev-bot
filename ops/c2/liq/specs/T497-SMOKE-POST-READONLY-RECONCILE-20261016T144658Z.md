# T497 冒烟后只读复核（T1J14:44，0签发/0写账）
禁止rm/unlink/shutil.rmtree/os.remove/os.replace/TemporaryDirectory/TempDir自动清理/覆盖重建。只追加新唯一路径/xb，mkdtemp保留。禁止宽ps/cmdline/environ/密钥搜索，0key读取/复制/签名/发送/生产锁/生产账本写，不运行任何sender/append/live/readonly CLI，不改资金代码/闸/帽/影子。禁止记录签名交易原文/原始signed bytes。网络只已知实盘机SSH复用ControlMaster及自家Ohio节点8547只读白名单，禁官方RPC/feed/外部节点；不在节点执行代码，不建隧道，不改服务。

执行器agy2 gemini-3.8-flash effort high档1第1次；ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t497-post-smoke-readonly-20261016T144658Z/evidence-t497-20261016T144658Z，controller=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t497-smoke-post-readonly-reconcile-20261016T144658Z。先出真实产物不只规划。用户T468在t2已贴，一级gate5 ART8b6d205b60ef82a265ce61b5a36070d3a657ff46只供授权事实；仅t2自行执行一次，本任务不下任何t2指令。

## 固定对象
实盘ubuntu@18.188.1.151，SSH ~/.ssh/aws-rh.pem只按路径引用；现有ControlMaster复用（不改配置/不新隧道）。BASE=/home/ubuntu/ohio_research/rh-smoke-newrid-ready-20261016T140535Z；live输出execution/live-out-001（readonly-out-002不是live，别混）；package410/manifest62c/early9769/native62241。
账本/home/ubuntu/ohio_research/rh-native-wei-ledger.jsonl，冒烟前9行SHA1094b19c3dc96e9707f36b4008859c69ad7abf5b835d79563466618cc58546a2；旧9行字节应保全。nonce319，原余额1798090000727195wei，累计真实实费70145101650000wei。
EOA0xb9848821eeffeec00f0ca06ec3155f6f2b9fa91a；合约0xfa63e26DCD9524Fe7b55ff69b9Bf13934F919abE；runtime adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4；PM0x8366a39CC670B4001A1121B8F6A443A643e40951。
expected早退：receipt status0/logs[]，节点重模拟BAD_LEG_COUNT，非经济盈利；reserve→settle/revertedTrue、nonce320、余额差=gasUsed×effectiveGasPrice，gasUsedForL1已包含在gasUsed，不能重复相加。smoke费帽3e13/累计帽2e15/余额底线4e14不变。

## 关键收尾语义
冻结early_smoke.py main末行只对status READY_FOR_REVIEW返回0；live成功status EXPECTED_REVERT_SETTLED会返回2。此为只读代码事实（/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t473-terminal-reload-fix-20261016T115027Z/early_smoke.py:698），不修不重跑。请报告真实rc(无t2原命令记录则UNKNOWN)，不能把rc2推导为未上链，也不对t2下重发建议。

## 按序只读复核
1. 先从固定live-out及生产账本读取公开收尾材料（只读SSH，无生产lock），保留文件SHA/UTC/摘要。submit-audit只取公开txhash/status/route/RTT，不记录signedrawbody；原始签名字节/key任何材料禁读。pre-sign/final-sign proof包含unsigned calldata可读。只取已知文件名，若CLI没启动/未见txhash，写WAIT_SUBMIT与真实账本状态（保留UNKNOWN，不记0）；最多10min按60s复查固定文件，每次复用SSH，不启动sender、不重启。无txhash时不刷节点RPC。
2. 有txhash后自家节点 http://172.31.20.134:8547 只读（可在实盘机执行轻量HTTP读取，计算在Mac），方法只eth_getTransactionReceipt/eth_getTransactionByHash/eth_getBlockByNumber/eth_blockNumber/eth_getTransactionCount/eth_getBalance/eth_getCode/eth_call/eth_getStorageAt/eth_syncing/eth_simulateV1，严禁eth_send*。<=2rps，目标<=20逻辑请求(本单自限，不改生产帽)；每req/res/id/HTTP/UTC/SHA各新名保存到本地ROOT，单响应<=2MiB。健康头age>30s/syncing!=false暂停，连续2正常才恢复；不拖节点。
3. receipt/tx/同N header绑定同blockHash，currentHead>=N+15（不到则WAIT_CONFIRM不伪PASS）；from/to/nonce319/value0/chain0x1237/expected calldata hash与本次proof一致。tx查询响应如含r/s/v，只在内存算原响应SHA，落盘用明确标注的公开字段白名单（hash/from/to/nonce/value/chainId/input/blockHash/blockNumber/gas/maxFee/maxPriorityFee/type），禁落signed transaction正文。其余receipt/header原响应按新名保存。reorg/不一致UNKNOWN即报。
4. 记录receipt gasUsed/effectiveGasPrice/gasUsedForL1(缺则UNKNOWN，非0)、真实fee=前两者乘积；读latest/pending nonce须320与余额；余额基线优先取本次final-sign-snapshot逐wei1798090000727195，比receipt fee严格相等，若nonce或余额不符如实UNKNOWN。必要按交易所在N/N-1余额及EOA本窗变化查原证，不能以latest有其他活动就猜费用。真实RTT只取submit-audit实测字段，无则UNKNOWN不拼旧probe。
5. 用冻结native对实机生产账本仅_load（只读，无锁无修改）确认最新reservation匹配该txhash、settle actual_fee/revertedTrue/receipt block，nextnonce320/unknownfalse、累计70145101650000+fee与日费；旧0..8前缀字节hash等原1094。若runner仍reserve或UNKNOWN，不自行settle/补账；报告链上状态与账本状态分开，交一级。
6. contract code SHA/owner/PM/locked/paused/资产无变化尽量复用本次runner已采原RPC，用本次raw证据核SHA；缺关键证据才在20预算内补只读。绝不读真实key；key仅stat已在gate5完成，本任务无需再stat。

## 交付
REPORT.md/POST-SMOKE-READONLY.json、每项原文件/RPC SHA和命令stdout/stderr/真实exit、明确PASS/UNKNOWN/WAIT_SUBMIT或WAIT_CONFIRM，分开成功早退/实付gas/账本收口/合约不变量/确认数/余额差。未发生签名发送不能报成功。0所有生产写。冒烟gas不是利润，旧would收益不混入。关键状态出来立即通过/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t497-smoke-post-readonly-reconcile-20261016T144658Z/PROGRESS.json新文件及最终报告交C2，20min检查。
