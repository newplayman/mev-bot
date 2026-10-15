# T224：方案C observer 真机演练准备（未执行）

本轮15:43裁A只准离线改码/非作者审，0RPC、observer停。本页为审后准备条件，不是运行、免费探测、付费试跑或t2写码授权。旧0953单次批准已用尽，不复用。

## 待审候选

- gen SHA256 05982211344bb2be17f9c5aa5b9d0feb76aa7398bb3f49ec79d33fd8089bd922，原1bee0c55；实际diff +7/-3，仅两个方法变化，另35个类方法AST相同。
- 五模块候选bundle：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-c-gen-root-t224-9w93iilc/bundle；manifest含五个完整SHA，其余四个字节不变。原模块保留。仓库源在ops/c2/gen/scheme_c_t224/gen_c112_base_shadow.py。
- 真机目标仍为实盘机ubuntu@18.188.1.151；只用新唯一隔离目录，禁止覆盖生产run_7d、旧trial、ledger、cursor、gap或S0/S1/U26D。所有临时目录只建不删。
- 17项本地方法测试通过仅支持局部实现；非作者high书面结论待收，未有真机全路径结果。

## 执行脚本须先满足的固定条件

1. 新run_id/新controller与bundle pins/完整SHA需先冻结，不能拿旧controller批准驱动新模块。controller只允许必要run_id/pin变更，不顺改闸；若写部署代码仍按codex例外另派与审脚本，本页不下执行令。
2. 临执行前只读核生产observer仍停、S0/S1/U26D精确PID+cmd hash、生产cursor/gap/两本付费账的SHA/计数、共享暂停与小时余量；任何未知或变动超出预期就不演练。引用旧快照仅供定位，不能把旧余额或旧余量当当前事实。
3. 隔离演练走真实入口preflight→validate_bundle→stage→隔离gap/cursor→子进程启动→停止，生产原cursor/gap/账/S0身份前后不变。候选observer CLI沿用--no-key2，禁止启用key2。真实公共head带Mozilla/5.0、通过现有共享小时/暂停闸，至多3次；403/429/暂停/预算不足不得绕过或换key。当前这一步尚未请求，0RPC条件保持。
4. 除该有限真实public head外，paid/签名/广播全部用强制失败或确定性stub；不得读真实wallet key、不得计真实paidCU、不得调用sendRawTransaction。必须记录外部目标alias/逻辑调用数/物理HTTP计数；paid/sign/send为0才可验收。
5. 至少让隔离子进程实际调用本轮gen的方法、保存其源SHA和事件/仓位/清算UNVERIFIED输出，不能仅“某stub子进程exit0”便称新gen全路径通过。所有stub故障需显式fail-closed，不能造生产新鲜数据给LIVE。
6. 任意演练断言失败保留现场报一级，不自动重跑或清理。日志含step/exit/head/实际模块SHA/隔离cursor-gap变化与生产不变证明。仅生成新的审阅包；真实observer启动与付费试跑须再由用户批准。

## 尚未满足的组合闸

本gen最小改动不构建scheme_c_v1身份/来源证据桥，不修旧Borrow/WithdrawCollateral身份索引，不适配S0字段；当前原样输入缺证据仍必须UNKNOWN拒签。sender仅等用户本人t2-c112贴授权，不能通过本文件派其改码或开启LIVE。

observer组件演练与方案C“observer→候选→sender签前”组合演练必须区分。组合演练须待sender的新冻结版本和候选输入事实可验证，不能用自造当前候选、历史B0、同块其它仓位日志充数。无日志/oracle-only覆盖UNKNOWN，3块/6秒/30秒、STOP与费用/身份闸不放宽。

成本仍按T220模型1,728,980CU/$0.518694/日，非本轮实测；日1.9M CU/$0.57、月$10、余额<$2停、50/80%告警不变，sender不使用observer付费key。新试跑20,000CU/启动≤10min+观察10min也需新授权，不能因本地测试过而花费。
