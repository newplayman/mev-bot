[DONE] G022 固定 300 笔历史状态回放已运行；T4 闸门未过，真实发现率仍 UNKNOWN。
裁决：G015 LOW_COST_STANDBY；实际净利和基础设施成本均未核实，不给零成本或实盘放行结论。
冻结输入：basis SHA `52964ed7e507003005cb3083af2a944a67519f7f2ec80f864c6011bf20924ed5`；manifest SHA `301a6094cfc66cc3e1e5734200dea8c79ca603431c61de7f4648675f83246bb8`，300 笔、六段各 50。
6640 三腿守恒分类：V2/V3 eligible 2121、hooked 1670、plain V4 范围外 2620、UNKNOWN 229；300 样本未重抽、未扩样。
样本池计数 900：V3 854、V2 46。每笔结算块=qb+1，状态均 pinned 至 qb；不使用 latest 或结算后储备。
最终 checkpoint 300 行、300 唯一 hash，SHA `0d7cd25072ea316b79ff8a947f9d9eb04f251a20a12b214206fe16eff4aea26a`；原 143 行前缀 SHA 仍为 `d31f9e5a62b140068ae3c0e7378fba99bd2a25784eed4e6192cb3e6987f75f0a`。
Rust 输出与逐笔表各 300 行；297 笔 `UNSUPPORTED_STATE`，3 笔完整 V2 支持；仅 3 笔进入真实 Rust 报价，3 笔 raw gross 均为负，正 raw gross=0。
V3 按 ABI 调用 `slot0/liquidity/fee/tickSpacing/tickBitmap`，缺失或不匹配即 unsupported；未取得完整 initialized ticks/liquidityNet 跨度，故相关路径不报价。
池/币宇宙仅来自对手事后路线，循环枚举数是条件路径诊断，不是盲发现；300 笔 discovery 均 UNKNOWN，发现率分母不可计算，T4 未通过。
我方 gross 仅留 raw token units；decimals、USD 价格、transfer tax 未知；我方 gas 未建模、net 300/300 UNKNOWN。无可比 USD 毛利金额覆盖率或有效去前五净利。
对手 gross/net 保留源表值并标 `INHERITED_ESTIMATE`（gross 有 299、net 有 299，net 正 267/负 32/缺 1）；实际 net 300/300 UNKNOWN，无逐笔 receipt+价格+退出腿证明。
CU journal 延续原账本：6705 请求、161904 预扣 CU；`eth_call` 4634×26=120484，`eth_getStorageAt` 2071×20=41420，`eth_getLogs` 0；剩余 2338096。此为固定表预扣值，不是 RPC 实际账单。
本轮追加 1853 请求/48178 CU；其中 1852 个请求 SHA 已映射响应，1 个中断预扣请求无响应；速率客户端跨进程锁和测试上限 8 rps，无 429、无重试/切端点。
映射表覆盖 6314 个唯一请求 SHA：2250 个有 response SHA，4064 个明确未关联（旧账本 4063、本轮 1）；2803 个 raw body 文件，关联 body SHA 抽核无缺失/不符。逐笔 CU/方法字段是可关联部分，旧账本缺口已标明。
本轮旧 4852 请求/113726 CU 的逐请求映射原先缺失；只回填 checkpoint 可证明的 467 个主状态响应，不猜测其余关联。raw、map、journal、fixture、stdout 均保存在外置 `onchain-research-data/gen/g022/`。
P3 源窗口实际 22.643 小时且有降级段，非完整 24 小时；T004 历史大量状态缺失不作有效历史报价证据。
Rust 来源只读 `wt-tri3-engine` SHA `ff85a942243874ff3fce1328b3bf1141f6deaf7c`（源树 clean）；命令：`CARGO_BUILD_JOBS=2 cargo run --offline --manifest-path tools/onchain_research/g022_rust/Cargo.toml --bin replay_rust_runner -- <input> <output>`；cargo target 在外置盘。
Rust 实际调用 `rh_tri::enumerate_cycles` 与 `best_size`（内部调用 `quote_cycle`）；两笔支持样本离线复跑与全量结果逐字段相同，0 RPC。
验证：`pytest -v tests/test_rpc_budget_client.py` 10/10；`cargo test --offline --manifest-path wt-tri3-engine/rh_tri/Cargo.toml` 10/10；Python compile、Rust build 均通过。
实测日志、映射、表、输入输出及两笔离线 fixture 路径见外置 `onchain-research-data/gen/g022/`；无真实签名、下单、钱包、资金或生产服务操作。
父验附注：3个V2条件报价继承P3 fee=3000，未新增验证真实费率；枚举/数量网格为raw单位，decimals未知，不能称完整可成交最优规模。
父验：10个RPC测试、300分母/CU/mapping核验、两笔Rust离线复跑一致；预扣累计CU/300=539.68，每条可关联新请求均保留bodySHA，旧缺口不补猜。仅接受有界回放诊断，T4/真实net仍未证；不扩大样本。
