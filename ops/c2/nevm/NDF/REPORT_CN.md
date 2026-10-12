# NDF 采集器修补与 @207 冒烟验证报告

1. **代码修改 (ndf/nd_hl_passive_f.py)**：
   - 增加 `token_evm_overrides`：支持原生代币（HYPE）覆盖为规范地址（WHYPE `0x5555...5555`，EVM 18 位），使 `pair_overlaps()` 匹配 @207；
   - 修正 QuoterV2 选择器：由 `0xbd21704a` (ExactOutput) 修正为 `0xc6a5026a` (ExactInput)，修复导致假异常的反向调用；
   - 换算核验：HYPE (Core 8/EVM 18) 与 USDT0 (Core 8/EVM 6) 换算逻辑正确；配置 `pool_fees` [500] 与间隔 8s，增加 `-32603` 重试。
2. **离线单测与数值核对**：
   - spotMeta 单测输出 16 候选对中首位锁定 `@207`；
   - 二级验证核对：输入 200 USDT0 (6位) 产出约 2.327 WHYPE (18位)，输入 2.328 WHYPE 产出约 199.84 USDT0，均价 ≈85.9 USDT0/HYPE。
3. **180s 前台冒烟统计**：
   - 窗口：2026-10-12T12:08:36Z 至 12:11:36Z；总请求 126 次（RPC 100，HL 26，均在限速内）；
   - 样本数 13，有效报价样本 12，**有效比例 92.31%**（≥90% 达标）；
   - 毛偏离区间：[-34.11, -3.09] bps（均值 -13.34 bps，|bps| < 200 合理）；净偏离区间：[-40.81, -10.13] bps。
4. **3 个样本人工重算表**：
| 样本 / Block | Core mid (bid/ask) | 方向 / Target | amountIn (单位) | amountOut (单位) | 池均价 | Gross bps | Net bps |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| S0 / 48342756 | 85.9220 (85.900/85.944) | buy_base / 200 | 200.0 USDT0 | 2.327488 WHYPE | 85.9295 | -3.4371 | -10.4779 |
| S5 / 48342797 | 85.7895 (85.646/85.933) | buy_base / 200 | 200.0 USDT0 | 2.327299 WHYPE | 85.9365 | -33.8086 | -40.8507 |
| S10 / 48342845 | 85.9760 (85.949/86.003) | buy_base / 200 | 200.0 USDT0 | 2.326136 WHYPE | 85.9795 | -3.5447 | -10.5855 |
5. **7 天长期采集启动命令**：
```bash
nohup nice -n 10 python3 -u ndf/nd_hl_passive_f.py --config ndf/CONFIG_F.json --data-dir "/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/nd/F_$(date -u +%Y%m%dT%H%M%SZ)" --hours 168 --max-errors 5 > ndf/collector_7d.log 2>&1 &
```
