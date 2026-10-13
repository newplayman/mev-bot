unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background / background shells; run everything in the foreground and finish.
你是c2-gen三级agy gemini-3.8-flash-medium。单问题OBS-PERF-REPLAN：把真实阶段失败和生产实时lag179梳理成一级可裁定的新性能实验规格，只读分析不改代码，不是第三轮同spec返修。全程无网络/SSH/RPC/生产访问，不派下级，20min交DATA/REPORT-OBS-PERF-REPLAN.md<=30行。
只读ART/tools/onchain_research/gen_c112_base_shadow.py中bootstrap/ConnectionGate请求/receipt/process_block/run、DATA_STAGE的samples/probes/gate/stdout/stderr/supervisor，DATA_STAGE.parent-review验证摘要，以及ops/c2/gen/REPORT-OBS-U26D-MONITOR.md（旧c15830min实际lag20–119）。禁止通读仓库。
事实必须区分：候选81c5固定50call/24000chars拆102markets5包；真实50采样795s/cursor+6/extlag388/fresh14/50/HBage304s/3Timeout，RSS46.69MB。源码计数证明少量网络请求也慢，不足以单凭5chunk说明全部瓶颈。HTTP账本事后补记44gate+27probes=71，漏7GraphQL，至少78；没有候选真实payload/端点/起止响应trace，不能编造p95/p99危险集合或每块包数实測。production09:44:36独立head52547664−实时cursor52547485=179，HB321，扣同步/陈旧HB仍不达150。
要求给一个可审查的新实验方案，不改实际代码：1) 对现有证据可定位的冷启动/api HF刷新、单RPC超时、method级端点切换、固定拆包/无限重试、宿主限速共享与loop sleep分别分清“已证/推测/未知”；给最少file:line。2) 列最少2个互斥可选方案（例如正常保留单bundle、仅超时按编码二分；receipt优先免费drpc单笔/按块cache再publicnodefallback；复用已证chain状态避免GraphQL刷新重置；其它方案要说明不改因果）。提供RPC/块理论预算与0.5块/s边界假设，不假定网络延迟=0就宣称实跑可用。
3) 明确任何改变30市场范围/HF更新频率都须一级改规格，不可丢市场/查询来假PASS。保留B0/k因果、receipt费用真值、未回填gap、key2禁用、endpoint<=1rps/host<=1.8rps；不降低STOP/真钱闸，不碰S0sender/交易代码。
4) 新实验必须预先记录真实每HTTPattempt方法/alias/block/payload长度/call数/dispatch&结束时间/响应或错误SHA，全部请求含GraphQL/探针/抽验先占统一2000硬预算，不再使用事后gate计数补账；无此证据不能归因。给阶段性小窗口排错/<=10min候选实跑的明确通过和停止条件，生产启停仍需一级（当前没有PASS，不部署）。
5) 交明确推荐和剩余不确定性；不执行新实验，不写补丁或重跑。一级裁定新的规格后才能开启新的代码任务，按两轮纪律已经部分收口，不能换名自开同规格第三轮。
WORKTREE: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-gen-observer-gap-probe-20261013
ART: /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
本任务读取ART当前source81c5，不读WORKTREE旧c158，WORKTREE只作为符合harness的独立只读工作目录。
DATA: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-perf-replan-20261013
DATA_STAGE: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-batch-r2-verify-20261013/stage-20261013T091813Z
DATA_PARENT: /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-batch-r2-verify-20261013/parent-review
