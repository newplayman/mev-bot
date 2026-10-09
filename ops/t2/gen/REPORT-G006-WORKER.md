[DONE] G006 follow-up correction; original commit `e9e94bc3fd9f42690a79e414d8f8ab0cb09aae9c` remains in history and no evidence files were deleted.
工作树 `/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-g006`，分支 `gen/g006-modt-eth`；原始证据与新证据均保留在外置盘gen/g006。
修正首版偏离分母表述：9F983/D08d链上getDeviation采用backup分母；ecE51采用primary/backup算术均值。第三raw `0x3768470843bd00`=15595778009709824，Decimal(raw)*100/1e18=1.5595778009709824%；独立backup分母计算1.571834794230359785…%。
Selector核实：`getDeviation()`=0x89ab3532；0x0434fe0b是nonpayable `heal()`，未调用。新snapshot同块直接view数据见snapshot_1038_decimal.json。
最新命令：`python3 tools/onchain_research/gen_g006_snapshot.py '/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g006/snapshot_1038_decimal.json'`；输出block 26154311 / 10:39:47Z / hash `0xa0b8aa7430361caf7207fe941b85b36f34fae543cd81fe4166cc343ef8da70c9`；阈值2/2/5%，全部未挑战且primary选中。
新snapshot SHA256 `f6a5838d5f069b227ad23b8f015c27367244b8c3eb0e721d34e4a6a83f18fbe2`；对应block 26154311代理code命令输出第三clone→0xcC319…，实现6166 bytes。
源码复核：Blockscout HTTP200、verified=true、fully_verified=true；第三source SHA256 `cee38f5d922e63827d17c27e0ec5b1b7d77f2f1349a0b8229481440361a72bb6`，源码逐字匹配；同块onchain runtime与verified deployed bytecode exact match=True。
code命令：`python3 tools/onchain_research/gen_g006_codecheck.py 26154311 '/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g006/codecheck_1039.json'`；输出第三runtime 6166 bytes、clone地址正确，文件SHA256 `584dfc5ac6949ba41e451ee653fb955268524ca19dfc7e0ec8d8707aef6d35da`。
历史审计基于保存的same-block raw getDeviation selector 0x89ab3532，Decimal计算：一周前0.6435415321848255–0.6712356103388675%，一天前0.1322141675398057–0.1334884430974201%，一小时前1.4455068831496448–1.5740555326026426%；不声称连续。
Morpho T10 snapshot估算不变：债务总额$24,517,537.72；HF≤1.05且shares≥1过滤集新增跨HF<1为0、gross=$0；当前全量仓位/页计数/dust仍UNKNOWN。
源码语义：三实例均无caller权限限制/押金、challenge和accept非payable；需caller支付ETH gas；接受到期仍需偏离超阈值且需人调用。第三仅偏离公式不同。
所有Ethereum HTTP请求间隔≥4.2秒；只读public RPC/API；未签名、发交易、调用状态变更、加feed/WS或执行正式测试。
原主报告SHA256 `500d7f0c06cbb89923f780df1fdc920371df0c2c57c3263e39feeb0ceba7e273`保留于前一提交；本次修订主报告20行SHA256 `f1caa8ef5a8fc5e41ac95d91f0162c2289d90173a412d029ee9ff33336a0aaea`。外置证据manifest SHA256 `ec5c0171939af044f947369aedbb4cb55b413b8a0eee59936c282f7678b5d107`；follow-up commit与clean status由末尾实际git命令确认。
