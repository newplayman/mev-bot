二级验收附注：接受有界诊断。25笔Fraxtal闭环均未验证，不能称真实闭环0；3笔抽样失败执行费9530754196836 wei已核实，完整窗费用/net/路线/G015仍证据待齐。193请求/192bodySHA，1无body超时保留。

# G024K Fraxtal
- 免费端点 chainId=252（0xfc）；首快照 block 42431856 / 2026-10-10T23:20:21Z。
- 实际窗口 block 42430056–42431856，timestamp 1791670823–1791674423 UTC，3600 秒；二分法锚定真实时间戳。
- 窗口返回 204 条受支持 Swap topic logs，25 个合格候选 tx（>=2 真实 shape-valid V2/V3 Swap）；全量候选 25。
- 确定性 hash 排序抽样 25/25（上限50），真实 tx/receipt 完整保存；调用公共 `cycle_closure.analyze(tx,receipt)`。
- `closed_loop=true` 0；observed token cycle 0；closed fixture NOT_TESTED，WETH/native NOT_VALIDATED。
- 路线、净利、bot 数量、基础设施成本均 UNKNOWN；证据不足不做 G015 定档。V4/hook 日志 0 条，非标 UNKNOWN。
- 抽样 receipt 地址指标：样本 top1 from 为 `0x2e8d0cc9...`（12/25，48%）；样本 top1 to 为 `0x00000000d680...`（12/25，48%）；样本 to HHI 3472.0。from 签名者与 to 分开列出。
- 同 to 费用：20/1801 blocks（1.11%）抽样；top3 candidate `to` 在抽样块匹配 3 笔 status 0（revert）交易。
- 抽样失败执行费 9530754196836 wei；L1 fee 原始字段保存，全窗失败费、未扫块费用 UNKNOWN，不折算 USD。
- 唯一请求 122（含断点重试恢复）；ledger 事件 244，1 次早期读取超时已在断点记录并成功恢复，无 429，raw SHA 均验证一致。
