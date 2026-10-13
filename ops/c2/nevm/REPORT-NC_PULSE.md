# PulseChain(369) 次级普查终判(2026-10-12T21:50Z)——「放弃」已被 10/13 N-R 重判取代,见 REPORT-NR-RECHECK.md
- 窗口:10/11 12–18Z(2097 块)。阶段1–2 + 阶段3(全窗失败扫描 2097/2097 COMPLETE),U26D PID 1469962,请求 ≈10.7k/60k。原始:U26D `pulse_data/pulse_20261011_12_18/`(1.1G),结果 `NC3/result_pulse_final.json`。
- 数字:已定价 5090 笔循环 tx,毛 \$227.3 / gas \$16.1 / 净 \$211.2;去 top3 tx 净 \$136.1(\$22.7/h);全窗同签名者失败回执 8220 笔,失败 gas 1,171,551 PLS≈\$11.7(PLS \$1.0002e-5,llama);扣失败费后 trimmed 净 \$124.4/6h≈\$20.7/h≈**\$498/日**(刚低于 \$500 线)。
- 集中度:top1 合约 0.41 / top3 0.81;54 个 bot 合约、727 EOA;均笔毛 ≈\$0.045,632 笔尘埃。
- 判定:**放弃**。可达利润=新入场者只能分到小头:日池 ≈\$500 且 81% 在 3 个合约手里,其余 51 个 bot 合计 ≈\$95/日(≈\$2/bot/日);单笔 \$0.04 要求高频、近乎零成本的执行与 PLS 库存,而 PLS 价格 \$1e-5 的小币深度极薄(同类 \$0.04 笔量上量即滑点);基础设施(执行节点+开发)远大于可得收益,也无 FOMO 爆发特征。样本仅 6h(DEGENERATE),但上限已低于线,不值得补窗。
- 覆盖限制(UNKNOWN 不当 0):其他费用归属、价格(289 笔未定价,gas 仅 \$0.68)、事件签名(11 种已识别)均 PARTIAL。
- 守护漏报原因:`pgrep -f "plan pulse_plan.json"` 在 ssh 远端被 `bash -c` 命令行自匹配,恒返回"在跑"(fail-open)。已改 `guards/guard_remote_pid.sh`(按 PID 查 /proc/<pid>/cmdline;ssh 连失败 6 次或超 max-hours 发 [BLOCKED]),旧两个守护(pulse/base2)已停并标 DEPRECATED。
