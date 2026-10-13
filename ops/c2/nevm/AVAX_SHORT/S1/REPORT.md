# SHORT S1 离线采样验证报告

- 运行状态：通过（Nice 10 前台短任务，耗时约 4 秒，内存 <300MB）。
- 执行范围：采样前 100 笔候选交易（`max_candidates=100`，未启用 `--full`，无网络请求）。
- 离线网络封锁：`offline_verify.py` 主动覆写 socket/urllib 并通过桩代码自测（自测主动抛出异常验证有效）。
- 6 块范围日志验证：覆盖 97277059 至 97298680（21622 块），6 个分卷日志范围完全一致无越界（`out_of_chunk=0`），共 29,592 条 swap 日志。
- 候选集与分类统计：总候选交易 3,186 笔（>=2 swap logs）；采样 100 笔中分类为 `raw_cyclic=6`, `missing_tx=94`, `native_value=0`, `lp_op=6`, `suspect=95`, `eligible=5`。
- Gas 与资产口径：缺失字段绝不补 0（统计为 UNKNOWN）；全链与全窗口 USD/净利润严格标识为 UNKNOWN。
- 产物 SHA-256：
  - `offline_verify.py`: `e12e72efcdf20e7f7ff56b398efd3a4f87cba4f75386744110bb0662ea672175`
  - `sample.json`: `ef189fdbdd0c1642f5842bc1ff7250f706561fff51286ff646e887dca09cfb7a`
  - `sample_txs.jsonl`: `7443f9c08d0106f7b2a0500ea886977b3d3a92a7f07ef83744cfff7742e14a76`
- 交付与环境约束：远端输出仅写入新建目录 `/home/u00/mev-research/nevm/t106_nc/avax_offline_accept_20261013/short_s1`，源文件严格只读；后续全量运行不自行触发。
