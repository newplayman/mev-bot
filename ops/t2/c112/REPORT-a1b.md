[DONE] (a)1 被动排序采集脚本与离线单测已交付，待 c2 在新机运行

## 交付
- `tools/base_liq/research/a1_flashblock_order.py`：只连接 Flashblocks WS，不含 RPC；读取原始 `diff.transactions`，按 EIP-1559/legacy 规则解码有效 priority fee，以 index 0 base fee 计算，按 `(block,index)` 统计降序排列和反转数。
- `tools/base_liq/research/run_a1.sh`：默认 200 个有至少两笔可解码交易的子块，超时 90 分钟；Python 默认 `$HOME/base/c112p/venv/bin/python`，结果在 `$HOME/base/c112/a1/frames.jsonl`。
- c2 运行及结果解释见 `tools/base_liq/research/README_CN.md`。

## 本机验证
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPYCACHEPREFIX=... python3 -m unittest -v tools.base_liq.research.test_research`：7/7 PASS（a1 两项包含原始签名 type-2 交易解码）。
- `python3 -m py_compile ...`：PASS；`bash -n run_a1.sh run_a3.sh run_s0.sh`：PASS。
- 本线未执行联网采集或 SSH；200 子块实测由 c2 在新机完成。

## 交接
- 解释结果时报告总采样子块数、eligible 子块数、可解码交易数、费用降序子块比例、反转分布与 decode_errors。WS 断流/连接失败需按脚本错误原样上报，不以不足 200 的样本作结论。
