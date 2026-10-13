unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是c2-gen三级agy gemini-3.8-flash-medium，单问题OBS-BATCH-R2-VERIFY：只验R2候选真实10min链头运行，不修代码、不部署。不是OBS-BATCH-FIX第三轮返修；两轮本地修复已按PROTOCOL部分接受收口。沿用一级05:55Z已明确“U26D或Mac修订版链头>=10min/lag<150/含Morpho事件”只读验证授权。本次Mac暂存，因为U26D599177持有全主机candidate lock，不能绕锁/杀生产让路。
候选源码tools/onchain_research/gen_c112_base_shadow.py blob81c5ffebc5715d5634f933bc89da36568f227077/SHA256c0ef096ddebb72e01c43116a1f646abea0d63fc91cd510cdcbc54faf231fe4f4，tests SHA58e3f1e…72a61。二级独立20tests/0.191s/OK；70position包body23830/12566；102markets拆5包（publicnode getLogs1+drpc5，未计head的理论极限0.19048块/s，持续大集合可能跟不上）。禁止调包cap/限速/挑更少positions/删HF查询/强跳head/改源码来造PASS。
仅读候选源码CLI/ConnectionGate/bootstrap/run与R2验收parent-review，所有新脚本、out/runtime/sample/raw/report放DATA/stage-<UTC>，不修改worktree/ART任何文件、不SSH/生产；依赖stdlib既有环境，不大量安装/构建。
1. Mac只运行1个candidate，nice10、--no-key2、--duration660（bootstrap另记），全程RSS<300MB。候选使用tempfile.gettempdir()的全主机共用限速/序列锁，record exact path；如锁占用报告BLOCKED，不另换路径绕过。环境TMPDIR外置。脚本只能创建自己的暂存out/runtime，不读钱包/生产cfg或ledger。
2. 验证总RPC/API实际HTTP attempts含失败/重试/独立head/receipt最多2000，endpoint<=1rps、主机<=1.8rps，全任务有实存counter/append-onlyledger，每HTTP发出前占预算（跨监督器/候选统一计），达到上限立即停止研究stage；不得拿逻辑rpc_call次数当HTTP尝试数。Base RPC仅免费publicnode/drpc，bootstrap仅源码已用公共Morpho GraphQL，均计请求。不加载key2/Alchemy或token、不代理换IP。
3. 运行/观察在前台受控监督脚本内完成，候选子进程可Popen但监督必须前台等待且自己收尾（仅研究子PID），不要nohup/无限后台/额外守护；660s轮结束后正常退出抓结尾。总stage从bootstrap至收尾<=20min，若需含事件延长也在这个界限/2000内，最多45min交最终report。
4. 每10–30s采样UTC/PID/RSS、HB age、head/last/lag/fresh、counter、gap/missing/sourceSHA/Morpho事件；另通过共享真实HostRateLimiter独立eth_blockNumber每30s（<=30次）与UTC对比cursor，外部head不是自报旧head。所有HTTP时间/raw错误保留；probe不能写HB/head/cursor，不得把UNKNOWN当0。若lag>=150记录失败，不把失败段删掉重新计算“全窗口PASS”。
5. 额外需记录为何5chunk性能是否实际触发：按已有source路径gate请求payload/响应长度（安全schema无秘密）、单位块RPC数分布/已编码calls大小，位置数/危险市场数实测若能纯读即可采；不得改实际逻辑或造数据。bootstrap后的initial全刷慢与常态区分，吞吐cursor delta/elapsed真实计算；列data_fresh true占比/HB最大age及HTTP403/408/429增量。
6. 至少1个真实Morpho事件块已成功cursor推进，raw对应固定blockreceipt方法/txhash/blockhash/gas/egp/l1fee/topic有据，可再免费独立抽1笔（<=3额外calls算2000）核对；系统deposit无Morpho topic不算。--no-key2源码入口没有read_secret_key2，实际endpointledger无key2，写证据不写私钥。
7. DATA/REPORT-OBS-BATCH-R2-VERIFY.md<=30行首行标签，明确 VERIFIED_FOR_TIER2_REVIEW 或 BLOCKED/UNKNOWN，实际窗口>=600s/外部lagmax/进度/全采样fresh/错误/request数/事件证据/SHA/RSS。只有完整全窗口外部lag<150且含Morpho实际处理及包版本不变才说满足部署读数；不叫你部署，原一级对“30min正常”的fresh/408争议仍待裁决。
8. 若实跑体现5chunks使积压，就如实给失败原因，不返修第三轮，不加钱/key2、不停止任何生产；两轮部分已证代码保留，二级报一级裁定之后范围。
硬线：不真实签名/广播/交易/资金/钱包/私钥/桥/生产cfg/live/stop/删除resetforcepush/节点18.191.158.48或~/rh/路由器；本次网络仅上述只读RPC与已有公共Morpho bootstrap，不S1额外预飞，S1旧100预算已超不许复用。
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-observer-batch-fix-20261013
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-batch-r2-verify-20261013
DATA_R2: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-batch-fix-r2-20261013
TMPDIR: /Volumes/My Passport/Local-Migrations/codex-t2/tmp
