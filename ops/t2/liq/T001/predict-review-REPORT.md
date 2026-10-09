[DONE] L1 predictor 冻结 SHA 只读审查（2026-10-09 08:20:59 UTC；`c2569bb5d60212f13c4b2079e6d0a9538f0d2bda`，HEAD一致、工作树clean）

审查范围：`bot/liq_wsnet/predict.py`、`fixtures.py`；对照本地 T8 `tools/onchain_research/t8_shadow.py` 与已冻结 timer schema。未改代码、未跑测试/数值回放、未访问 RPC/SSH。

## 可采信范围与已满足项
- 该实现确实沿用 T8 的可见点分段线性插值公式 `pa + (pb-pa)*(t-ta)//(tb-ta)`；T8 同公式见 `tools/onchain_research/t8_shadow.py:83-87`，新实现见 `predict.py:184-194`。不把“未用精确 Oracle rational”列为缺陷；预测仍是采样点间插值假设，不是链上 oracle 全时序证明。
- oracle 调用 revert/price≤0 时，`predict_position` 返回 `T_star=None, trigger_kind=oracle_revert`（`predict.py:304-340`）。T8 row schema含 `market/S0/last_obs/top`；timer消费 `market`、`top[].u/T/kind`（predict.py:225-237,240-278；timer.py:58-72），格式兼容。
- 完全缺 `m600` 或缺 market/position state 键时，历史回放入口拒绝（`fixtures.py:221-238`）；旧日志审查也明确标为不能回放（`:188-218`）。因此现存历史数据不可作为真实回测指标。

## 必修与剩余限制
- **horizon 超出最后曲线点会冻结价格并产生未来预测**：`price_at(t)` 在末点后直接返回 `curve[-1][1]`（`predict.py:173-194`）；默认 horizon 为 3600s（`:281-289`），预测会在 `eval_timestamp+3600` 判断并二分（`:449-489`），而 `future_points` 可为空或末点早于 horizon（`:90-99,401-418`）。这会以末价不变假设将未来利息增长变成 `interest_tick` / `safe_in_horizon`，不得描述成完整未来 oracle 预测。T8实现也持有边界价，但只扫描至采样曲线 `horizon=curve[-1][0]`（`tools/onchain_research/t8_shadow.py:83-91,100-112`）；本实现把搜索范围扩展到3600秒，造成额外冻结段。应限制预测范围于最后有效采集点，或超出点返回 UNKNOWN。
- **future_points 的“verified”仅注释、无来源/因果校验**：快照字段称 verified（`predict.py:90-100`），构造器仅筛 `pt_t>t0`、price>0（`:157-171`），无区块/hash、采样时间、来源字段，也无本目录中的 T8 数据采集接线（rg范围仅见字段消费处 `:164-167,401-408`）。远期点可使曲线超出 eval time；调用端来源需独立证明并约束因果与 horizon。此快照本身不能宣称这些未来点来自真实 Oracle call。
- **hash 语法不等于链上真实性**：`validate_block_hash` 只查 `0x`/长度/hex及少数重复模式（`fixtures.py:35-55`）；`attempt_historical_replay` 随后可称 `SNAPSHOT_VERIFIED`（`:228-246`），未与链上 block hash 或权威原始清单比对。状态标签须改成格式校验，除非另有真实性校验来源。
- **m600 只检查键存在，不检查完整性/绑定**：`market_state`、`position_state` 即使是空 dict 也过存在检查；只比较 `ts_X < ts_B`，然后返回空 `{}`，未重放模型（`fixtures.py:235-246`）。当前旧数据确实会因缺键拒绝，但正向校验不能证明“完整 m600”或实际 replay。要求缺任一必需槽位、block/time/hash对不上时拒绝，并把此函数结论限定为准入检查。
- **oracle revert row**：明确传 `oracle_revert_now=True` 才输出 `top=[]` 和 flag=true（`predict.py:251-262`）；若仅 predictions 内全是 `oracle_revert`，过滤后也会 `top=[]`，但 flag 默认 false（`:264-277`）。调用端须统一传播 market-level revert，避免把“无可预测仓位”与“Oracle revert”混同。

## 结论
可采信：代码结构采用 T8 同款分段插值、revert 单位置 no-prediction、T8 timer 字段兼容；历史缺失 m600 的样本拒绝。
不可采信：远超最后 Oracle 点的预测时间、未证来源的 future_points、语法合格的 hash 所谓 authentic、仅有 m600 两键存在便称 snapshot verified/replayed。冻结版本仍需修 horizon 与 replay 校验表述/完整性。
