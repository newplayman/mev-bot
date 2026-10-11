# G024BB：V2 Sync informational 事件

- 仅识别 `Sync(uint112,uint112)` 标准 topic；topic 由运行时 Keccak 计算。
- 合法 shape 为恰好 1 个 topic、64 字节 data，两个 word 均校验 uint112 零填充与范围。
- 储备值写入 `informational_events`；不进入 Swap、Transfer、actor ledger 或资金流。
- Sync topic 不能证明池/协议身份，事件 `identity` 保持 `UNKNOWN`。
- 畸形 Sync 与未知 topic 继续产生 UNKNOWN；其它日志及原 Swap 严格规则不变。
- 不解锁 full closure、净利润、wrapped native、FX 或内部资金流结论。
- 回放：固定 G024AU 12 对与 G024AV 5 对，原 BA helper 深验 body/ledger SHA 与 JSON pointer。
- Before 使用父基线 `09828cae` 导出的旧模块；after 使用本次模块，SHA 分列在外置 manifest。
- 正例 2 个（sample-03、sample-07）；条件为 observed cycle、多 Swap、独立单 actor 正净流入且其它 token dust=0。
- 固定输出位于外置 `gen/g024bb/out`；含 before/after、独立 actor flows、coverage 与输入输出 SHA manifest。
- `full_closure` 仍为 UNKNOWN；完整内部/native trace、估值与 FX 证据不足。

父首验接受：source13/main14tests；36原inputSHA/5outputSHA、3数据产物复跑一致、2正例原body深等。补真实正例回归与正确原receipt的2Sync整数抽测。仅观测token循环，full经济闭合/净收益/G015仍UNKNOWN；这不完成经济闭合fixture闸门。
