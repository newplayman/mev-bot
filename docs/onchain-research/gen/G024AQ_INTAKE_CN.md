# G024AQ 冻结原证据索引

- 可重跑：`python3 tools/onchain_research/gen_g024aq_intake.py`；默认只写外置 `gen/g024aq/repair-offline/`，输入只读于 `gen/g024ag/`。
- 修订输出为独立 `repair-offline/index.json`、`REPORT.md`、`actualstdout.json`，原 `out/` 和输入 raw/ledger 不覆盖。
- ledger 按 request id 校验唯一 pre/post、body SHA、raw path唯一性、JSON-RPC 2.0 response id 等于 request id、result 存在与成功状态；无效响应不进有效统计。
- 缺 params 只将 request-intent 标为 UNKNOWN；已通过 SHA/id 的 response result 深等事实单列保留。
- 候选只来自最终成功窗范围内有效 getLogs raw；event identity 为 txhash/block/logIndex/address/topics/data，重复身份只计一次。
- strict Swap shape 要求 address、txhash、block、logIndex、topics 与 data 均为合法完整字节/词长；每笔须至少两个不同 event identity。
- 首轮失败与最终成功窗分别列示，不拼窗；边界用实际 block body/timestamp 定位。
- 样本 saved tx 与 receipt 分别完整深等各自原始 RPC result；request params 绑定状态另列，任何一侧不等或缺失即 UNKNOWN/排除。
- fee 对账使用实际 fullblock/top3 scope 与按 hash 定位的 receipt result；request-intent 与原始结果真实性分离。
- source-worktree 四份 G024AG 文档只读解析，逐数字声明附实际路径/行号；无 claim-specific raw 复算者显式 UNKNOWN_EXCLUDED。
- L1/native/USD/net、infra、closed loop、route、bot、G015 仍 UNKNOWN；M 仅原样诊断，不升档。
- 离线验证覆盖 duplicate single-event、缺 shape/id错误/坏SHA/缺体/重复raw路径、saved tx/receipt 变造及 request intent 缺失。
