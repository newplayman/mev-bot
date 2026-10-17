# T686 本地有界定位0339完整runtime/代理与两池既存资格，0网络
新gpt-6-luna/high，ROOT/OUT=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t686-local0339-runtime-pool-provenance-luna-high-20261017T011150Z/evidence，TMPDIR=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t686-local0339-runtime-pool-provenance-luna-high-20261017T011150Z/tmp。只查既有本地原件，不SSH/RPC/HTTP/浏览器/IPFS/Sourcify/公共来源、不安装、不写旧档、不重跑T668、不读生产真key/钱包/账本/锁、不签发。所有产物只新OUT/TMP；不git/TASKS/主仓、不另派模型。

## Root直接提供的候选事实（不能冒本执行器重新读生产）
Root只读反向25MiB事件日志匹配最新5条journal，均无source143完整3腿。最新候选e65f58cb…为2腿WETH↔0x0339f5459fc690ac85f1782e15782a151b4a9e1b；池0x9501a20bedb8bea0798fe5d4c411f5e270965d49/0x4371bdecf8fb7d6679e49dfa0baaa1f27437d8c3；recordSHA30aeb975e42c25dd8d3f3fa9a0e99b62226800d7042e27b0bfccbf25e49552e6。本题只本地有界定位该token完整runtime/codehash及代理原件/已审普通两池资格具体路径。不能把source143受限域外推到新币；若与aa07精确runtime字节相同，可报告语义审复用线索但先原件核同，不自行给生产PASS。
RH WETH是0x0bd7d308f8e1639fab988df18a8011f41eacad73，aa07是0xaa07a0e9209e16ac99708c3ec70159c6ef3128a3。codehash指Ethereum Keccak256，SHA256另列，不能hashlib.sha3_256冒Keccak。

## 固定优先搜索root与预算
先rg --files只列相关目录/文件；限以下本地root，不全机/全仓/其它会话搜索，不扫描新生产日志：
- 工作树ops/c2/liq/t440-v31d-live-precheck-20261016T095343Z（原四输入/299池/138token）
- 工作树ops/c2/liq/t416-r2-dispatch-and-inventory-20261016T083444Z
- 工作树ops/c2/liq/t429-tax-r2-component-intake-20261016T091800Z
- 工作树ops/c2/liq/t390-tax-independent-intake-20261016T070409Z
- /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t408-alltoken-tax-20261016T080911Z
- /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t416-tax-balance-r2-20261016T083444Z
- 工作树ops/c2/liq/t632-t600-approved-frozen27-once-20261016T220346Z/originals（仅aa07对照raw）
- 工作树ops/c2/liq/t375*/t388*/t392*中已有池布局审查元数据（先glob定位，最多各1个目录，不拓展全pool研究）。
只读metadata .json/.jsonl/.md/.txt，优先文件名manifest/index/inventory/identity/token/pool/proof；排除.git/node_modules/cache/test-artifacts/component.log/巨producer日志。总metadata读取≤64MiB，最多12000个候选路径；selected原RPC/完整runtime额外总≤16MiB、最多12个具体文件，超即停止报预算/缺口。不根据未找到就开新采集。不遍历旧测试缓存。
若metadata给出确切其它本地绝对路径，可跟随最多12条、仍受上述读帽，并列来源指针；/data2路径若本地无映射就标REMOTE_ONLY_UNAVAILABLE，不能SSH。tar中原件只在索引已点名成员时按指定member读取、单个≤4MiB，总仍16MiB；不全tar爆展开/抄全部产物。

## 核实必须原件闭合
1. 对0339：找eth_getCode原request/response pair，地址/tag/N/hash/HTTP/id/requestSHA/responseSHA，完整result0xcode解码bytes/len/SHA256/Keccak256；空code/摘要/截断不冒完整。记录来源文件绝对路径或archive+member及内容SHA。
2. 代理：对应已有EIP1967 impl/beacon storage原req/resp，同N关系；完整proxy runtime hash不能锁实现。若有非零impl/beacon，找对应既存实现code同法，不能将slot0推断无其他代理；code里delegatecall线索和STATICCALL语义分开，不在此做全静态税研究。
3. aa07对照：优先T632 27原件中aa07完整runtime与槽；逐字节对比0339，报告同/不同/缺材料，附各len/Keccak/SHA。仅完全相同才说可复用已审语义线索；时间/代理/状态/溢出限制仍需Root裁，不代表生产税scope。
4. 两池：在universe/evidence/layout/原code/审查记录中定位9501…/4371…的pool type/factory/codehash/token0/token1/fee及资格路径；区分观察收录/布局比对通过/原普通池执行资格/production_eligible=false。Root已知T440宇宙/allowlist是observation，不能翻false或把Transfer_screen冒完整swap/生产税。给具体已审来源commit/文件SHA/行或JSONpointer；若没有现有审定就明确没有，不造结论。
不重新算全币税矩阵、不取新code/公共源码、不对新候选RPC。Root正另审source143三币/WETH/5fc/aa07，不重复派其静态审。

## 输出
先完成实物索引/原req-resp拷贝（只必要小原件），PROVENANCE.json逐SHA/JSONpointer/区块scope，RUNTIME-COMPARISON.json，POOL-QUALIFICATION-PATHS.json，SEARCH-ACCOUNTING.json（路径数/读字节/跳过与边界）与简明REPORT/manifest。无法取得完整code/资格时明确NOT_FOUND_WITHIN_BOUNDED_LOCAL_SCOPE或UNKNOWN，列最小缺件给Root，不发新请求。工具每次<=200行/12KB，不打印bytecode全文/巨日志。只事实定位，生产资格仍NOT_READY。
