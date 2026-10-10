unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是t2-liq三级执行器，执行一级INBOX R045b2 21:35Z新任务；模型gemini-3.8-flash-high（一级指定新任务起档），45min绝对截止，独立PID守护。R044最高优先，不触碰它的文件、机器和配额。
目标：补桌面031316d1的四候选链上部署/清算或拍卖测量，不声称已穷尽RH全部借贷市场。链RH=4663。候选地址与官方来源见ops/t2/liq/REPORT-R045b.md（它仅桌面0覆盖）；官方原文冻结在 /Volumes/My Passport/Local-Migrations/codex-t2/r045/R045b-luna-medium/data/sources/，精确读此目录，不扩大搜索。
四地址：LENDS 0x1d8Ed34e0c8E98443a0839B38a43AE2A4E8EdBc6；ArrowLend 0x562ac0d6d140b6e285ACbe2ad642C8c32E1D7dA6；Liquidium WTF 0x853918Ed9f97944ed50Dc50f3C9Fc50469ba7B02；Gage 0x3D979740785ABd8b7Dd5c2Ff7Bf100CBe86fcBDF。先eth_chainId确认4663，冻结head block+timestamp；各地址eth_getCode at frozen head。空code=该head未部署；RPC错误不是未部署。LENDS官方是Morpho vault，不能当独立借贷协议；Liquidium claimDefault不能自动混为抵押清算，事件语义单列。
ABI：仅官方primary repo/部署manifest/官方explorer已验证ABI（非论坛/猜签名）；冻结原始ABI bytes+source URL+UTC+SHA，核对exact合约/代理implementation身份。缺ABI或无法核地址映射则topic UNKNOWN，不把通用Aave/Morpho事件签名硬套。事件topic必须运行时Ethereum keccak256(规范ABI事件签名)；不能用SHA3-256替代，不手填topic。加生产函数单测断言既知标准Transfer签名topic=ddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef，tuple canonical签名、官方清算/拍卖事件hash断言；签名/参数indexed布局可核对后才解码。无ABI写缺证可保留address全logs但不能标清算。
RPC仅R004现成tools/onchain_research/rh_rpc_pool.json的enabled且无鉴权公开端点，不用任何Alchemy/key3/ENV/secrets。优先rh_pocket（既存实测getLogs≤5000块），rh_drpc仅备用其已测≤100块；rh_blxr getLogs403不能作为有效源。选定端点后不为429/额度换端点；不得后台长采集。方法只eth_chainId/eth_blockNumber/eth_getBlockByNumber/eth_getCode/eth_getLogs/eth_getTransactionReceipt/eth_getTransactionByHash/eth_call；总≤0.5rps/endpoint、本任务总≤1500请求元素（批量逐元素），timeout≤15s，每次请求前持久记数，重启不清零。429/额度立即锁存停本任务RPC，不重试不轮换；预算或45min耗尽交实际已覆盖。原上轮B计数≥21单列历史，不谎称全部累计已知。官方ABI抓取也限20个URL/15s timeout/≤5MiB每文件，不开全网爬取。
扫描最近7天，以冻结head timestamp为终点，获取实际block timestamp定位起点（有界二分/采样，不能硬编码RH8.8块/s当精确覆盖）；budget不足先24h。按各端点getLogs硬上限顺序分片，允许相同topic/地址组address数组合并请求节省额度；真实成功返回空list才算该区间零事件。失败原文脱敏保留，未成功/未扫描不计覆盖。区间范围错误可减小range重新补片（请求照计），非范围错误不得循环；连续10错停止。实际尝试/成功union区间、gaps、各地址与事件类型分母/覆盖率分别列；不能用一个地址覆盖其他地址，7天不足/24h不足照实写。先部署+ABI核验，再预估7d请求量/预算，有限采集应优先形成有效24h样本；不需采满才交付。
统计：事件count、unique liquidators、top1份额，按官方事件布局识别liquidator，tx.from不能自动代替清算者；未知标UNKNOWN。清算/拍卖/违约claim分别列。去重tx/log，成功receipt/status与事件交叉核，至少3原始案例（不足全列且DEGENERATE）。单笔收益估值须执行地址在tx内全部Transfer净变化减gas；本金/贷款进出不能当收益，EOA与执行合约分账户不双算；native缺trace UNKNOWN；无同块USD价格缺证UNKNOWN，不写死ETH2500/协议币锚价。不足以核最小参与资金、负债字段时UNKNOWN，并列需要哪项证据。零事件也可能是未部署/无ABI/覆盖不足，不能宣称链上无机会。
交付本树新文件tools/onchain_research/r045b2_collector.py、tests/test_r045b2_collector.py、ops/t2/liq/REPORT-R045B2.md≤30行；实际运行out中manifest/原始RPC与ABI快照/ledger/事件CSV/summary/commands.txt，冻结SHA/时间/区间、budget与错误。三档裁决生产变量生成：推进需可达净利证据与同时间尺度成本，UNKNOWN/小样本低成本待命，无完整覆盖不能放弃。先独立真实RPC小预飞再扫描，不能只交脚本/计划。
测试必须覆盖：runtime keccak+官方ABI签名、getCode错误非未部署、empty logs有效区间、失败不算覆盖、range切片不超限、不跨地址假覆盖、429/额度锁存+重启budget、principal非利润、缺native/USD保持UNKNOWN。合成测试与真实证据分开，打印真实测试输出。
安全：只读，无真钱/签名/发送/钱包/私钥/secret/env/Ohio或节点SSH/feed/WSS/生产变更；禁止删除任何文件、git reset/forcepush、他人分支、改共享TASKS/INBOX/其他树，不spawn不自派后续。搜索必须排除rpc_raw/、secrets/、*.env；仅查明确允许源目录和官方ABI，不rg上层整个onchain-research-data或home。不要导入旧collector模块产生写原data副作用，只读精确源快照。全部临时、缓存、产物外置盘本任务out/TMPDIR；不写源语料/主盘大文件。仅git add本题脚本/测试/报告并commit，结束交commit、git status、SHA、命令真实输出，退出待根验收。

1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

