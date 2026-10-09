# TASKS（t2-liq）

| ID | 内容 | 执行器 | 理由/升级证据 | 分支 | 状态 |
|---|---|---|---|---|---|
| L1-01 | Morpho 清算合约、回调、即时解包、V2/V4 卖出、隔离失败与利润保护 | luna-high | 本线 SPEC 明定资金路径由 luna high；须核验 NET 5% 税对实际卖出影响 | liq/l1-contract | 进行中：l1_contract，日志/报告 T001/contracts-REPORT.md |
| L1-02 | 预测集合、S0/T*、只读日志与历史事件夹具 | agy flash | 有边界的数据脚本，复用 t8_shadow；原始输出必须可抽查 | liq/l1-predict | 两次agy验收失败3894ef03/c2569bb5；升级luna-high，详见两份PREDICT-REJECT报告 |
| L1-03 | fork ≥5 笔历史复现、实际回执对账、早退出 gas ≤50k | luna-high | 资金路径及 fork 状态因果性验收；依赖 L1-01，C1 | liq/l1-fork（计划） | 进行中：同 l1_contract，先离线准备；只读RPC≤1rps已分配，fork须限速代理 |
| L1-04 | 参数化定时器、预算/失败/LIVE_STOP 闸门、零发送路径及首日对账 | luna-medium | 本线 SPEC 的时序/安全闸建议；只接受密钥文件引用，测试仅进程内一次性测试密钥 | liq/l1-timer | 基础ebffe3d7已验收合入d2d1eded；l1_timer继续adapter/持久化补强 |
| L1-05 | Ohio ≥6h、≥3真实事件 dry-run 验收；用户命令零发送彩排证据 | luna-high | C2/C3 涉及发送前完整闸门；部署/充值/启动实盘仍仅用户执行，远端进程启动先裁决 | liq/l1-dryrun（计划） | 排队，未派发 |
| L2-01 | T9 REAL 白名单、税/陈旧状态排除、已部署合约池型兼容核对 | luna-medium | 路径兼容核实；先读交接与状态板，禁止访问 ~/rh，守卫信息用现有证据 | liq/l2-paths（计划） | 兼容性静态核对完成：l2_compat luna-medium；运行地址/资金可用性UNKNOWN，脚本agy继续 |
| L2-02 | 独立目录只读报价、心跳、机会消失/被吃归因、限流退避 | agy flash | 有边界的轮询/日志脚本；不签名不广播，与 L1 合计 ≤2 rps，L1 优先 | liq/l2-shadow | 首次SHAf5581170拒绝；agy返工，失败1，见REPORT-T001-L2-REJECT.md |
| L2-03 | Ohio 48h 影子采样及可追溯净利/持续性报告 | agy flash | 仅采样与数据报告；依赖 L2-01/02，远端启动权限先裁决，不作收益外推 | liq/l2-observe（计划） | 排队，未派发 |

用户【一级07:48Z】已恢复并明确执行 T-001，四条三级任务并行启动；L1优先。合约资金路径直用luna-high依据本线协议/SPEC及用户本轮指令，不适用一般agy升级顺序。
实际spec/日志/报告目录：`ops/t2/liq/T001/`；开始时间：2026-10-09 07:51–07:52Z（以日志为准）；下一检查点：三级实际SHA/干净状态/测试抽查，之后统一RPC配额及Ohio研究采样。
编译目录：`/Volumes/My Passport/Local-Migrations/cargo-target-liq`，当前不存在；构建前显式 export CARGO_TARGET_DIR；TMPDIR 已指向外置盘。

派发核实：首次nohup子进程随exec结束未存活、日志空；属入口监督问题不计执行失败。07:52Z以标准agy-task+前台监督窗口40min重新启动，PID29504/29520实存活；原空日志保留。
RPC配额：现有预测器约0.3rps；l1_contract新增≤1rps，其余三级离线；以后L2≤0.3rps，总计须≤2rps。

L2兼容性报告已从三级误写的artifacts位置复制到本工作树T001/l2-compat-REPORT.md，原文件保留；历史部署地址不能证明当前链上版本。

异常：l1_timer主动报告Delete File重建cli/timer违反禁删；见REPORT-T001-EXCEPTION.md，已要求零删除继续与补证，INBOX R-001已裁决不收回，记轻微违规，原位编辑继续，再犯换执行器。

L1-02失败1证据：REPORT-T001-PREDICT-REJECT.md + T001/l1-predict-agy-supervised.log + T001/predict-attempt1-RAW-REPORT.md；输入时因果性/伪造hash/无依据数值，不合入。

L2失败1证据：REPORT-T001-L2-REJECT.md + T001/l2-code-review-REPORT.md + T001/l2-attempt1-RAW-REPORT.md；错误selector/WETH单位/不可靠归因，当前不合入。

M2：REPORT-T001-M2.md；父抽样2测试通过；本线HEAD d2d1eded。l1_predict返工PID33217已退出/c2569bb5交付待review；L2返工PID34482/session98470仍进行中。

L1-02失败2证据：REPORT-T001-PREDICT-REJECT2.md + T001/predict-review-REPORT.md + T001/l1-predict-agy-fix.log；末点外冻结预测/缺provenance，按协议升级luna-high。

设计歧义：onlyOwner与多EOA轮换冲突；INBOX R-002已裁决owner+executor白名单，三级实施测试，不用forwarder，实际授权仅用户。
