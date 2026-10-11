# GH / RH incumbent：有限只读采样

- 仅允许链 ID 4663 的 home RPC `http://192.168.3.111:8547`；runtime endpoint 仍校验到该主机与端口。
- 每次最多 3000 次派发、单进程单 RPC、串行；每个 HTTP pre/post 都 fsync 到账本，原始响应独占文件并记 SHA256。
- `eth_getLogs` 每次最多 5000 块；每个 callTracer 请求严格一个区块；429、超时、错误 ID、超大响应均停止当前样本并留诊断。
- 首次冻结 chainId、safe head/hash/timestamp；最近七日按 safe head 时间二分，墙钟尾部单独报告为陈旧未覆盖。
- P3 六段按原始不连续区间独立保留，每段只选确定性中点样本；另选 safe-head 七日窗末端一个样本。
- 最终采样安全头 85,627,382（`2026-10-11T06:31:26Z`），落后墙钟 4,640 秒；七日块窗 79,725,279–85,627,382。
- 7/7 样本块处理完成：132 笔区块交易、19 条 Swap 日志、3 笔达到候选定义；3 笔在 P3 段中点，recent-head 单块没有候选。
- manifest 同列完整目标区间、抽样计划、已处理点和剩余 unknown 子区间；抽样不能代表整段或整周。
- 候选定义为同一交易至少两个 canonical Swap topic 日志；事件 topic/emitter 不是工厂或协议部署证明，也不是闭环套利证明。
- 整块 trace 必须逐笔匹配完整区块交易 hash 顺序；收据还核对 block、transaction、index 与日志绑定。
- ERC-20 以 Transfer 方向计整数净流；包装日志与 mint/burn 配对只计一份；wrap-only 事件计入并标注 emitter 身份 UNKNOWN。
- 原生币只计 CALL/CREATE/CREATE2/SELFDESTRUCT；DELEGATECALL、CALLCODE、STATICCALL 不作余额转移；revert 子树整体排除。
- 执行手续费按 gasUsed×effectiveGasPrice；L1 费字段缺失或链规则未证实时保留 UNKNOWN。
- 样本 topic 计数为 V3/Slipstream/Algebra 共享签名类 9、V4 签名类 10；工厂部署与 V4 hook 归属未证实，V2/Slipstream/Algebra strata 仍 UNKNOWN。
- 无同块可信定价、库存结算与受益归属证明时，USD/严格已实现现金 PnL 均为 UNKNOWN；MTM 不等于已实现。
- 外部顾问提及的 fleet 10.6k/day 与 Bitquery 46k/day 未在可用本地来源找到定义/期间，本轮不验证且不作为 RH 实测利润。
- P3 继承基线 14458 笔、14278 已定价、180 未知，净估值 $2450.61、gross $2722.23；不是本轮复算或实现值。
- 外置产物：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/gh_rh_incumbent/final-repair/repair-out8/`；本轮含历史保守预留共 449/3000 次请求、约 8.51 MB/2 GiB 响应预算。
- 离线复放：`python3 tools/onchain_research/gen_gh_rh_incumbent.py --out '<repair-out8>' --replay`；校验 pre/post、请求体/响应 SHA、JSON-RPC ID，并由原始 HTTP body 重建样本发现。
- 复跑测试：`python3 -m unittest tests.test_gen_gh_rh_incumbent -v`；有限采样命令见同目录 `manifest.json` 的参数。

二级第二最终有界附注：14tests、repair-out8的49原响应SHA/ID离线replay通过；3候选tx的receipt/block/trace身份、ERC20整数净流、native及gas独立父核过，首验WETH+10/DELEGATECALL0反例通过。仅7样本块132tx/19topic类Swap/3候选，不代表六段/全周已扫；449为含旧400保守预留账，不是精确请求数（全任务已落盘pre426，另3手工烟测仅交付声明无法验证）。父证据gen/gh_rh_incumbent/parent-review2/evidence.json。from/to角色流可验，真实受益归属/合并受益经济账、同块可信定价、协议factory/hooks与周量/capture/USD净利仍UNKNOWN。collector跨新run全任务预算/通用恢复未认可；仅已有raw诊断有界接受，不第三轮返修。后续范围普查须共享全任务硬账及范围checkpoint。子ops REPORT-T181未导入。
