[DONE] R033 探针触发冒烟 5/5 已结算；分段计时存在缺口，R035 已派返修。
批准版本 b854a1b8，合入 17aa2e84；父级 fake/main 与热路径抽测 2 PASS，Ohio 全部署 SHA 复核通过。
runner SHA256：203eda90f20c9b8cd7bafe303e1c1175c112887490938fe442ff789b6db77247
配置 SHA256：ea7d800fb6391da7facff42b84d50085a9526a1efb463b7a5b90798444518737
2026-10-10 03:30:03Z 预飞 PASS；启动前无其他 feed、统一锁可取；仅授权探针零值自转账。
03:31:12Z–03:33:17Z，125.293s，max_triggers=5/run_timeout=900/外层960，退出0；交易 UNKNOWN=0。
位置均由 canonical receipt + block 核实；竞争者栏是触发至我方之间首个同池真实 Swap，未证明 bot/backrun 因果。

| nonce | trigger (block,idx) | 我方 (block,idx) | 竞争者 (block,idx) | recv→match ms | match→send ms | send→ack 上界 EIRA/BR ms | 花费 USD spot |
|---|---|---|---|---|---|---|---|
| 219 | (84685077,1) | (84685093,4) | 无 | 未保存 | 未保存 | 49.659/7.604 | 0.001058230 |
| 220 | (84685233,3) | (84685242,1) | 无 | 未保存 | 未保存 | 48.506/7.282 | 0.001066997 |
| 221 | (84685521,4) | (84685522,4) | 无 | 未保存 | 未保存 | 36.298/7.462 | 0.001059497 |
| 222 | (84685825,2) | (84685826,5) | 无 | 未保存 | 未保存 | 51.101/7.486 | 0.001059391 |
| 223 | (84685908,4) | (84685936,1) | (84685927,3) | 未保存 | 未保存 | 26.959/6.941 | 0.001057280 |

批准 CLI 丢弃内存 results，未落盘 match 与适配器实际 send_start；两段无法复原。上表 ACK 从 journal SEND_START 起算，仅是上界。
recv→journal SEND_START 为 13.565/12.556/127.546/134.542/12.325 ms；recv 戳是消费时刻，不能当网络到达戳或完整热路径。
花费 spot=$0.005301395346820910；保守上界/当日=$0.0058315348815030010，累计上界=$0.0256833362808269390，限额内。
余额下降 2129916994000 wei 与五笔 receipt gas 逐 wei 相等；nonce 219→224，latest=pending=224，无未决签名，feed 锁已释放。
journal SHA256：69e0d575faa31ea8948d593ceebe735a0fab18eca60058df6c70116dc93883bc
证据：T001/R033-SMOKE-EVIDENCE/（配置、预飞、部署 manifest、journal、回执、Swap 日志/区块证明、对账及重算 SHA manifest）。
R035 luna medium 已派至04:08Z：线程到达戳、陈旧闸门、ARMED预落盘/零热路径fsync、分段计时及G018竞争池；新 diff 审过后跑20次。
