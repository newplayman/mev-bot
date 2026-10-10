# G-025b：运行时 topic 与协议范围实测

> 一级裁决附注（21:46Z）：部分接受并收口。Maker 实际 keeper 和 take 利润、Silo / Synthetix / Euler 事件 = NOT_TESTED / UNKNOWN；G-025 系列状态 = 证据待齐。今晚不再派第三轮，也不升级。

- 结果 PARTIAL：Aave沿用已接受证据；Maker/Sky、Silo v2、Synthetix v3、Euler v2均未得到可配对的部署版本与清算 ABI，均不推断事件数为0。
- Aave Arbitrum frozen 511410201..513624752：57 logs / 52 tx / 22 tx.from signers；不重采。gasUsed×effectiveGasPrice 3,807,039,433,330,345 wei；完整 Arbitrum L1 gas UNKNOWN。
- Aave reserve decimals/bonus、价格、滑点、融资、库存退出及净利 UNKNOWN；状态证据待齐。
- Maker官方dog.sol与clip.sol快照SHA分别 `274f7c5d…78671de`、`1ea897fc…0d167de`；从源声明运行时Keccak生成 Bark/Kick/Take topic，完整签名与topic见外置 high-result/maker_events.json。
- Maker源码显示 dog.bark / clip.take 无 auth，clip.kick 有 auth；Kick事件recipient不能代替真实tx.from权限判断。部署registry候选返回404，官方release路径TLS EOF，地址/版本未核实，未发日志查询。
- 旧Maker冻结窗26159592..26164592约16.72h；部署身份未证，事件数UNKNOWN。Take利润、gas及净额UNKNOWN。
- Silo官方站当前页面为V3文档；v2 registry/event ABI未核验。Synthetix官方部署README给出系统registry入口，但清算市场ABI/实现版本未映射；注册router代码读取HTTP 403。Euler官方地址页响应未含静态地址，v2 vault/ABI未核验。三者事件数均UNKNOWN。
- Ethereum公开时间锚：26164465 timestamp 1791664583 至26164765 timestamp 1791668183，精确3600秒/300块；raw body与响应SHA在high-result/raw。
- 证据累计350次HTTP尝试（继承331，新19；未重采Aave），429=0；预算3000，所有新增body/status/request/SHA及累计manifest位于外置 `gen/g025b/high-result/`，旧raw未覆盖。
- 至少两份旧raw样例可复核（Aave日志、receipt）；新增Maker官方源码body亦保留。没有新的协议事件raw样例，事件样本UNKNOWN。
- 当前无新协议事件可计；价格、成本、资金需求/准入本金均UNKNOWN。仅在部署+ABI、receipt、同块价格与全成本/所需库存均可验证后补齐证据后再定档。
- 离线测试输出与二级最终审报告：外置 `high-result/tests.stdout`、`ops/t2/gen/REPORT-T047-G025B-FINAL.md`。按UTC时钟于2026-10-10T21:38Z开始最终交付，原截止为22:08:05Z。
