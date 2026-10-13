# R011C 第 1 次真钱运行（用户执行，2026-10-09 18:47:59Z–18:48:23Z）— 一级对账

- 账户：探针 EOA 0xb984…A91A；runner ea6adb1f…；config da499e3c…；用 Ohio `~/rh/live_venv` 中的 eth_account 0.13.7。预飞 PASS（estimateGas 21597，baseFee 0.0201 gwei，ETH $2483.305）。
- 结果：5 轮结算后，第 6 轮（nonce 206，EIRA vs BR）的 BR 发送抛出非白名单异常（route_send UNKNOWN）。runner 按设计先完成 canonical 结算（EIRA 落链）再停机，exit=2。
- **对账（已平）**：nonce 202→207，pending 等于 latest，链上共 5 笔落地。余额减少 2,135,494,652,000 wei = 2.1355e-6 ETH ≈ **$0.0053**，与 5 张回执的 gasUsed×effGasPrice 之和逐 wei 相等。BR 那笔 0x6b1d74f3…cd2f 在 dRPC 上查不到回执和交易；nonce 206 已被 EIRA 那笔占用，这笔永远不会上链。无残留。
- 回执：gasUsed 21312–21314，其中 gasUsedForL1 312–314（扣除后正好 21000，B1 校验成立）；tx_index 4–10。

| nonce | 对决 | 胜者 | 败方 ACK | 胜方 ACK 延迟 |
|---|---|---|---|---|
| 202 | BR vs RH | BR | RH LOSS_ACK 94.8 ms | BR 10.0 ms |
| 203 | RH vs BR | BR | RH LOSS_ACK 38.9 ms | BR 6.7 ms |
| 204 | EIRA vs RH | EIRA | RH LOSS_ACK 176.4 ms | EIRA 172.4 ms |
| 205 | RH vs BR | BR | RH LOSS_ACK 70.0 ms | BR 6.1 ms |
| 206 | BR vs EIRA | EIRA 落链（样本无效） | BR 发送异常 | EIRA 54.6 ms |

- 初步结论（n=4 个有效样本，统计上不显著）：官方 RPC 0/4，四次全输；BR 对 RH 3/3；EIRA 对 RH 1/1；EIRA 对 BR 尚无有效样本。BR 的 ACK 只有 6–10 ms，是因为它不校验交易、直接回 hash（见 R-022），不代表上链速度。官方 RPC 的 LOSS_ACK 延迟 39–176 ms，可以当作“官方 RPC 到 sequencer 往返”的粗略上界参考。
- 未知：BR 第 4 次请求为什么抛异常。诊断文本被脱敏，可能是服务端关闭了 keep-alive（BR 在运行中只收到预热 1 次加发送 3 次），属 UNKNOWN。

## 第 2、3 次运行与汇总（一级，19:20Z）
- 第 2 次运行（18:59Z）：nonce 207 BR 胜 RH；nonce 208 BR 发送异常，样本无效。第 3 次运行（19:16:32–19:17:44Z，min_round_interval 6 s，runner cc904c3e）：**10/10 全部完成，exit 0**，BR 无异常。BR 免费档约每 5 s 限 1 笔的假设与此一致，但未直接证实。
- 对账：nonce 202→219，pending 等于 latest。三次运行共 17 笔落链，回执费用合计 7.2685e-6 ETH，约 **$0.018**。第 1、2 次运行的余额减少额与回执费用逐 wei 相等；第 3 次运行期间有外部地址转入，用户确认是外部机器人打的 2 笔，不影响本测试的费用核算。
- **汇总（有效样本 15 个）**：EIRA 对 RH 4:0；BR 对 RH 5:1；EIRA 对 BR 2:3。官方 RPC 合计 1/10。
- ACK 中位数：BR 6.9 ms（不校验，直接回 hash，无参考意义），EIRA 113.5 ms，RH 的 LOSS_ACK 116.5 ms。tx_index 1–10，gasUsedForL1 64–1315。
- 结论：**两个第三方发送通道都明显快于官方 RPC**，方向性结论成立。EIRA 与 BR 之间（2:3，n=5）**无法区分**。累计参与数 EIRA 10、BR 13、RH 11，各自上限 20。
