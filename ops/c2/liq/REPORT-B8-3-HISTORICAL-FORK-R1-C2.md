[ESCALATE] B8-3 a0b0a67f 部分验收：测试已证，真实历史 fork 未执行

来源为一级 B.8 离线范围及 c2 输入/读预算指令；不是用户资金授权。
作者 WT wt-liq-b8-tri-compile-four-20261014，a0b0a67f7446c78d49de375c5089650ff03154fa clean。
先扫描新增 Python/Rust diff：禁删除/自动清理调用 0；没有签名、发送或部署路径。
c2 核上一阶段134项清单，逐文件与88b3提交及AMD stage-final-r2b均一致，清单2073286c…。
本轮95项清单9edd0985…与提交均一致；AMD有94项一致，Cargo.lock构建后变化，不能称全源same-SHA。
Cargo.lock提交a3b5d9b…，AMD实际d7ae0266…；变化为sha2及block-buffer/cpufeatures依赖解析，原差异另存。
原首次cargo exit101/0B日志留存；第二次3578984 exit0，6+1+5+11=23PASS。
c2将第二次stdout/stderr/PID/exit与远端原件逐一核SHA，全一致；测试事实接受。
实际CLI3582672 exit2，原stdout/stderr/PID/exit也与远端一致，明确BLOCKED。
代码run_preflight即使有state_bundle仍确定Err；SettlementFacts的callback/repay是调用方输入，非真实VM观察。
因此本轮只接受fixture边界、纯验证器与预飞拒绝行为，不接受真实借款/三腿/还款/fork PASS。
只读请求账本22条，raw id/bytes对应，最小发送间隔1.05s；全部家庭节点只读方法，写请求0。
第17条原ABI错误计入预算；补充5条单独保存，总22/24，余2关闭未用。
历史合约code、WETH供给余额、V3状态及C018/manager状态原值可保留；未证明真实flashLoan回调和经济闭环。
历史收益、RH完整gas、报价误差上界、实测延迟后日净均UNKNOWN；四条仅工程目标，不通过$20/日部署闸。
独核原件目录：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/b8-20261014T0220Z/c2-hist-fork-audit-0345Z。
已接新阶段route01真实EVM后端：新codex luna high，因上次交付超过10min不复用旧agent；截止04:00Z。
新阶段仅自身家庭RPC最多24次（含health/错误），串行≥1.05s；优先旧缓存，不重置旧阶段统计。
新任务实现历史eth_call/stateOverride或可信VM执行，不再交恒BLOCKED壳；真实代码/回滚可验，不宣称盈利。
本轮不合作者实现到生产，不动feed/producer/服务/LIVE/STOP；一级只需接收未通过部署闸的状态。
