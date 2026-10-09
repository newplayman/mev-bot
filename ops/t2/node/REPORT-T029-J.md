[DONE] T029-J候选a141离线回放及可复现对比已交：两Mac基线各6/6字节相同，样本覆盖退化，不部署

冻结源码a1416b36f85861ff4004786885564dda90225914，直接父0f428f3de83f3aa88bc4d030f1a21190b29da29a。三级Git snapshot与二级实际git rev-parse/status均匹配、clean，源码/commit/正式分支未改。只构建Mac默认rh-replay release，不是rh-engine live二进制，更不是Linux节点门。

AGY标准gemini-3.8-flash-medium前台40min首轮CLI0，实际构建与4次回放完成。首交缺对比脚本，记1次有效未达要求；同级补交仅保存compare_scopes.py并重算既有18文件、CLI0，未重建/重跑回放/改旧原件，未升级执行器。原日志与两个阶段产物完整留存。

| 作用域 | 实际byte equal | 边界 |
|---|---|---|
| 保存Mac formal pre2bc | 6/6，新差异0 | 同冻结输入legacy回归 |
| 保存Mac int5c0a | 6/6，新差异0 | 同冻结输入legacy回归 |
| 保存Linux int5c参考 | 2/6，差异4 | 历史文件参考，本次未Linux实跑，不当Linux门PASS |

legacy f1/f2实际各exit0；输出state/signal既有mismatch f1=19/256，f2=12/4，与旧Mac输出字节一致。两个BF实际各exit1，orders=null/evaluation_performed=false/financial/canonical UNKNOWN，缺recorded_applied_jobs，不是完整回放PASS。补交对比脚本的BF详情exit_code固定写1，不能作为通用动态BF判据；本报告该数取实际commands.json四组运行与原wrapper的assert输出，不采固定BF判词充当验证。

冻结输入15件由wrapper在每次运行前核bytes/SHA，基线commands/source绑定留input_baseline_provenance.json。回放profile运行argv与exit保存在commands.json/rawlogs；comparison-recomputed.json为三作用域18文件实际重算，计数与原comparison相符。性能performance.json排除，不据运行时长宣布性能提升或CPU根因。

f1实际orders0，f2实际orders13，覆盖DEGENERATE；补交脚本从订单block字段读到f2分布9个不同触发块（block81063528有4条、81066470有2条），分组不是独立样本证明，有效独立样本仍UNKNOWN。给定fixtures字节相同不推导非退化覆盖、套利E2E、策略盈利或生产放行。

保留Mac二进制SHA256=3e6cb358fda9472c348cf1e154d2ac5b5e958079e451c8d65dd14505585504a9，3270096bytes；二级实际shasum exit0匹配（chunk3bab0b）。二级单文件cmp f2-legacy/orders.jsonl对保存Mac2bc的orders文件实际exit0（chunkf3f383），仅1文件抽查，不冒称亲自重算18文件/重跑构建回放。

产物根ops/t2/node/T029-candidate-replay/output/candidate-a1416b36f85861ff4004786885564dda90225914-20261008T215930Z/；audit-comparison/含独立脚本、实际argv/exit0、raw_stdout、新comparison及supplement manifest。原wrapper因根目录需先放bin改为要求根存在、四子目录/log拒覆盖；原脚本与patch/SHA留存。新补交报告使用非标准首标签，父级本REPORT以实际验收[DONE]记录，不采作者文字直接放行。

Shared CARGO_TARGET_DIR实测12270068KiB（2026-10-08T22:02:40Z）<41943040KiB，TMPDIR8997624KiB；无新target、Node/RPC/feed/真实发送、部署或生产启动。Linux门及完整BF评价尚缺证据；完整候选仍待主脑复审，默认两个开关OFF，不能据本报告实盘放行。
