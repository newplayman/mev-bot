# ArbPlan Calldata 验证摘要

- 会话内总记录数：764
- 跳过数（arb_executor_v1_calldata 或 arb_plan 为空，通常对应该条记录自身的 arbplan_error）：15
- 参与 calldata 解码自检的记录数：749
  - 解码结果 OK（selector 与全部字段均与 arb_plan 一致）：749
  - 解码结果 MISMATCH（selector 或字段值与 arb_plan 不一致，指向编码 bug）：0
  - 解码本身报错（DECODE_ERROR，calldata 结构损坏/长度不合法）：0

- 本次 eth_call 抽样记录数：20（--max-calls=20，硬上限=50）
- 预计 / 实际发出的 JSON-RPC 请求数：20
- dry_run：True（为 True 时上面这些请求从未真正发出）

## eth_call 结果分类（仅统计被抽样的记录）

| 分类 | 记录数 | 占抽样数比例 |
| --- | --- | --- |
| DRY_RUN_NOT_SENT | 20 | 100.0% |

## eth_call 使用的状态基准（block 引用来源）

| 基准 | 记录数 |
| --- | --- |
| RECORD_BLOCK | 20 |

说明：RECORD_BLOCK 表示该条记录携带了自身的 quote_block_number_used，eth_call 按该区块号执行；STATE_DRIFT_LATEST 表示该记录未携带可用区块号，eth_call 改用 latest 执行，其结果反映的是**当前**链上/池子状态，而非该机会最初被报价时的状态，二者不能等同。

说明：REVERT_MIN_PROFIT / REVERT_MAX_BLOCK 是合约按预期拒绝（机会已消失 / 目标区块已过期），属于预期结果，不代表 calldata 编码存在问题；REVERT_OTHER 携带的具体 revert 原因需逐条核对是否指向编码错误；RPC_ERROR 是节点/传输层问题（无法识别的区块、连接失败等），既不是合约 revert，也不代表机会已消失，不得计入 REVERT_* 或 OK_PROFIT 中的任何一类。

