[ESCALATE] T469 T459正式交付：calldata精确绑定数据组件收；采集器/全量审计链不收且不续跑。

- actual75805退出，RC UNKNOWN/log12496B，不能凭退出通过；作者CLI原件exit=0。46清单SHA根核0差，N两条hex 1572/a91f03e0、932/f8032e38逐字等journal；父态两条不等已保全。收益与POSTHOC尚未测，不计利润。
- 真实accounting含30行（seq1..15重复两次），不是报告15。拆batch后共990逻辑RPC（仍低于2000自帽），记账总388379B；按请求率统计不能用15个HTTP批次冒充逻辑RPC。最大批205项，原3rps代码仅限HTTP发起，未证逻辑限速。
- 原collector使用fs::write，重跑会覆盖raw。实际第一轮health resp3原1750B/SHAaeb502e2与现1747B不符，其余历史状态响应重复相同；首轮该raw已无法由当前同名文件核回。完整源码/新原件保留，不删不覆盖、不把该collector用于继续采集。不能把46最终清单同SHA冒充全历史raw无覆盖。
- 精确calldata2/2是独立hash事实，可保留作后续工具输入组件；N末态/N−1对照口径仍交T1J裁。尚未放行任何生产资格，后续原作者sender应等SMOKE最终native冻结，避免再错误rebase。
- 原件ops/c2/liq/t469-history-replay-formal-intake-20261016T112730Z。根本轮只离线读/算/归档，0新RPC/0feed/0key/0签发。资金线仍唯一优先新授权草稿T468，用户贴前不改修复/账本。
