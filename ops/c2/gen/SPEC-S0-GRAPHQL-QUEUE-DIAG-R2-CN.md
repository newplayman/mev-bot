unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
Do NOT use run_in_background, background execution, background task waits, nohup, or spawn agents. Execute every diagnostic command synchronously, write REPORT and finish. A plan/background wait is a failed delivery.
第二质量轮agy high（medium22984无REPORT、harness后台等待退出杀任务，已有raw但关键归因未证明），截止2026-10-13T23:30Z。只local/mock诊断，不改源码/生产/外联/RPC/SSH/钱包/密钥/安装/删除/提交。单实验<=60s，总计算<=120s，RSS<300MiB，全fixture持久外置。
ART=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
参考SPEC-S0-GRAPHQL-QUEUE-DIAG-CN.md，但下列修订优先。WT为当前提供的独立wt-gen-s0-graphql-queue-diag-r2-20261013@4173ff15，DATA兄弟s0-graphql-queue-diag-20261013/r2。
原DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-graphql-queue-diag-20261013；原driver_results26.893s/28.38MiB。场景A第二GraphQL仅相隔0.5s却native endpoint10s，绕过实际MorphoApiClient.query本地10swait，不能当生产分页因果；场景Bgraphql成功1.9797s，不能宣复现饥饿；没有REPORT/manifest。保所有原证不改。
实证source hostguard3f60f558fd8dbd6287b2313bf0380c9cb2f106f3603930b5c5f41d7bc871ba0a、observer c158 SHA c32e25e4ad5a36b9077ad431a75455e19ae114cbf8b1eb1ff7acd7808adde0b2，源在兄弟s0-rpc-429-shared-gate-20261013/parent-review/observer-c158-source.py。S0生产3410663/watch52dd…最新fixture见watch-worker/r2/parent-review/deploy/api-gatetimeout-a1fd3663/monitor.jsonl，75s总耗时不全归native5s。
必须通过真实MorphoApiClient.query（不模拟跳过本地10s）运行mockurlopen，连续observer/candidate/GraphQL三方；真实AST limiter/真实guard。明确local10s、hostlock、nativeflock、endpointready、budgetmutex、socket各段walltimestamp；每请求名/状态与物理预算一致，>=1rps，所有真实HTTP由mock/网络禁闸截断。每实验独立UUID避免污染；硬deadline收尾。
核wait_and_dispatch是否持native sleep、S0预算锁整个get_watchlist查询持锁多久、GraphQL75s由页数/超时/本地wait/锁哪段组成。生产CLI未实核，interval值只能已知默认/UNKNOWN；禁止把C158默认0.56推断全机1rps已达。
若实复现native timeout与deadlineexhaustion给raw；不能复现写UNKNOWN，不人为连续持原flock就宣等同生产。还要核S0 watch本地query retry last_request_time只在成功更新的边界；给最小修建议和旧C158共享state兼容/预算/429600s/rollback影响，不能拆GraphQL出共享总闸或增额度绕1rps。
交REPORT<=40行、manifest具体SHA、driver/stdout/exit、事件timeline；逐命令实际输出，明确实验不是生产恢复证书。不改源码，不操作生产，二级决定后续实现。两质量轮不足自行部分接受不第三。
