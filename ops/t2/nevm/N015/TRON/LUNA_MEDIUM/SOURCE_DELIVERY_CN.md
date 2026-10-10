# N015-TRON v2 交付

- 执行：gpt-6-luna medium，45 分钟上限；本轮只读离线重算，没有网络请求、子代理或后台任务。
- 冻结缓存：`/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/n015/TRON/20261010T204320Z-high-luna`，从 high 缓存复制 raw、manifest、price cache 与 audit_old；总计 4.2 MB，未改旧缓存。
- 代码：`tools/onchain_research/n015_tron_v2.py`、`tools/onchain_research/n015_tron_v2_test.py`。旧 analyzer 的“signed net<0 与 signed net>0 取交集”数学必空；v2 改为单独累计 signer gross out/gross in，再验 A 净正差与其它 signer 资产 dust。
- 运行：`python3 tools/onchain_research/n015_tron_v2_test.py`。
- 实际输出：synthetic positive PASS (gross_out=100, gross_in=110, net=10)；wrong owner、dust=1001、negative intermediate、single swap 均 REJECT；`raw_blocks=60 raw_receipts=60 txs=14899 missing_receipts=0`；`failed=238 failed_fee_sun=91577500 failed_energy=15078035 swap_events=9 ge2swap_txs=1`；`strict_candidates=0 strict_status=NO_CANDIDATE_OBSERVED_DEGENERATE coverage=60/1200 (0.050000)`；三笔真实排除样本 SHA 与 signer flow assertion PASS。
- 三例：`c6957d…` 两个 Swap、owner A gross out 244045173360670000000000、gross in 0；`ca26b…` 单 Swap、owner gross out 1000000000、gross in 0；`1cb8bd…` OUT_OF_ENERGY，fee 200 SUN、energy 2、无 Transfer。完整记录含浏览器链接与 raw file SHA 在 RESULT。
- 真实循环毛利、USD 净利、日化、覆盖比、严格候选同 actor 失败费用、native TRX/rent/资源抵扣、小费、total execution cost 均 UNKNOWN；旧价缓存时间在交易窗口外，且 token decimals/定价未证。
- 原 manifest 记录窗口 2026-10-10T19:47:45Z–20:47:42Z、block 86996281–86997480、均匀 60/1200、seed 20261010；TronGrid wallet 查询为 JSON POST。120 条区块/回执响应状态、耗时和 raw response SHA 保存在 manifest；逐请求采集 UTC 时间未保存，故 UNKNOWN。无新网络请求。
- 公开源 URL 见 RESULT；此前设施 HTTP/耗时/响应 SHA 见保留的 manifest；报价信息未重采，商业报价 UNKNOWN。
- 报告建议 `WAIT_T1_RULING`；负结论可接受且无粉饰，数据覆盖不足以外推总体零。负候选不等同于判据测试退化：synthetic positive 确认判据可翻转。
- 代码/结果提交：`279fd944ab1d59c79577b0d36922c38fa4fa4317`（`Fix N015 Tron gross flow cycle accounting`）；提交后 `git status --short --branch` 输出 `## nevm/n015-tron-luna`，工作区 clean。
- 当前工作树分支实际为 `nevm/n015-tron-luna`；要求的 `nevm/n015-tron` 已在另一 worktree 检出，本次未触碰另一 worktree/分支。
