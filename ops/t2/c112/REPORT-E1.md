[DONE] E1 出价经济学离线脚本、runner 与 mock 单测完成，待 c2 主机运行真实输入

## 交付
- `tools/base_liq/research/e1_bid_economics.py`：读取 C107 winners + k distribution、a4 k0 逐笔文件、C1 k_results、C2 exitnet；按 txhash 关联，聚焦 k=0/1，输出 x=10/25/50% 的候选胜场/期望胜场、样本净额及月净，并同时拆 k0/k1 与 quiet/crash。
- `tools/base_liq/research/run_e1.sh`：由环境变量接收 C107/C1/C2 输入路径，结果写主机 `$HOME/base/c112/e1/`；输入字段与口径见 `tools/base_liq/research/README_CN.md`。
- Crash：C107 事件最低 priority fee 取逐笔实测费 +1 wei，k0 费率用 a4 同 hash 记录覆盖；gas 成本含 priority fee、base fee、L1 fee。利润按 C107 gross bonus，未扣 swap 退出滑点。
- Quiet：C1/C2 按 txhash 匹配，使用同 k 的 C107 fee 样本 bootstrap。quiet 行没有 baseFee/tip 拆分，净额保守下界可能重复计入历史 priority 部分；期望胜场可为小数。
- 月净按 exitnet 首末日期窗口将样本净额线性折算 30 天。10/08 只有一个 crash wave，不能据此推断崩盘频率；假设均写入输出 summary。

## 验证
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPYCACHEPREFIX=... python3 -m unittest -v tools.base_liq.research.test_research`：10/10 PASS，含 E1 fee+1 wei、gas 成本、quiet hash join、k/日期筛选及 x cap 情形。
- E1 Python 编译和 `bash -n tools/base_liq/research/run_e1.sh`：PASS。
- 本线只运行 mock 单测，未执行真实数据计算；胜场/月净实际数值待 c2 主机运行后验收。
