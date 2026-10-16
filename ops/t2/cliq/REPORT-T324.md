[ESCALATE] T324 影子首运行收口：三连DIFF正确停止、不重启；全部原件已交AMD

- 区间：2026-10-16T00:26:24.158Z–2026-10-16T01:14:33.186Z，运行2889.068s（48.15min，未满1h）。01:14:30Z监护仅写本run STOP；实际PID2031668消失，9642/8548连接均0，旧R4 PID1665321仍活，未动。STOP保留、无重启。
- 事件29329；候选事件98=Profit拒94+dirty would-send4；control0。其他FAIL_CLOSED_PRE_SIGN28081、UNKNOWN1150。98不是98条独立路线；4条也不等于4次可盈利成交。
- 最终audits28179：MATCH27989、DIFF190（0.6743%）、UNKNOWN0、hash错0。触发原因是连续3DIFF而非2%比例；监护触发瞬时190/28135与最终多44条尾部MATCH分母区分。190/190均绑原同seq事件+冷读上下文。
- 3连N=89679692/89679693/89679694，UTC01:14:13.503/13.791/13.810，epoch17；首块Gap、后两Extend；三块均仅v3:0不等。冷read数1668/4814/1179，冷执行326.492/427.156/114.298ms（不是单RPC RTT）。机制根因待原作者，未用现象填结论。
- 影子标准用户tx数4/74/26；家庭全块原件5/75/27（各多1笔内部交易）。全部107笔hash/index/status见THREE-BLOCK-TX-INVENTORY；receipt里N89679694 index2 0x2eba19d522bc3bf07f55917cd18a79c1aab6dd2559af4558ffaaee65b474e73a对被追V3发日志。其他两块无该两池emitter日志，仅作上下文不当因果归因。3块hash全等feed原hash，9次家庭只读RPC原req/resp全存。

稳态定义为chain_action=Extend且outcome非UNKNOWN；不按延迟筛样。无冷读514事件全部有用户tx；含冷读27650事件。下表单位ms，p50/p99（n），分位不相加：

| 段 | 无冷读暖态 p50/p99(n) | 含冷读 p50/p99(n) |
| --- | ---: | ---: |
| WS解码 | 0.003249 / 0.012709 (514) | 0.001773 / 0.012480 (27650) |
| 帧解析 | 0.016140 / 0.031884 (514) | 0.023409 / 0.221224 (27650) |
| 队列等待 | 0.051437 / 364.868272 (514) | 0.060102 / 732.933646 (27650) |
| 交易解码 | 0.739496 / 6.859511 (514) | 3.457399 / 29.059000 (27650) |
| 池态热执行 | 0.232252 / 1.861116 (514) | 1.412917 / 12.405387 (27650) |
| 池态冷读段 | 0.000000 / 0.000000 (514) | 13.395416 / 182.246865 (27650) |
| 池态执行总段 | 0.232252 / 1.861116 (514) | 14.935311 / 195.155182 (27650) |
| 找环 | 0.080639 / 0.083011 (6) | 0.081115 / 0.552462 (4016) |
| 接收→影子结束 | 1.714829 / 365.738047 (514) | 22.863215 / 832.147574 (27650) |

- 暖态找环仅n6（小样本）；签名/意图记录发生在4个含冷读候选，不能拼作暖态全链。4条synthetic签名+recover p50/p99=0.842313/1.509407ms，恰1次journal fdatasync=2.950615/3.150194ms，候选→影子结束=3.940332/4.799556ms（n4）。
- 冷读单RPC RTT分布 **UNKNOWN**：冻结输出仅有含探测+fetch的cold_ns，不能用ns/batches伪造RTT。冷读执行段已如表；全run冷read3660757、batches692018、cold累计726.148s（非并行网络RTT和），原始计数保留供作者加实测RTT。
- RSS采样最大100392KiB=98.04MiB，final97284KiB；load1采样最大1.895020、停前0.086914，无持续3次>1.8触发。131样本覆盖00:29:44–01:14:30，不冒称每瞬时最大/CPU全程实测。
- reader：1次连接/0断连；frames28665（heartbeat71另列），本地queue enqueued28665/dropped0/maxdepth48，frame_parse_errors0。**本地drop0已由最终summary真实暴露**，不表示语义无缺口：Gap16、resync992、unsupported type4 UNKNOWN251、unsimulated L1 kind12 UNKNOWN2。
- submit_attempts=0、broadcast_count=0。would4在N89679511/518/519/522，01:13:56.181–57.270，同一路V3→V2，local gross合计13911356568098wei（未校验、非收益）。gas固定假定100000、未精确模拟，税scope未齐，不计真实经济可执行数。
- 四条接收→影子结束=59.734746/27.306789/41.228702/24.858880ms；真实排序器ACK无数据，不能判整链≤20ms通过。四条毛利率0.0155%–0.0225%均<1%，quarantine0仅描述标记，不豁免准确度与税闸。
- 首阳性未由旧监护逐条即时通知（旧监护仅FIRST/HOURLY/STOP）；本次随停机披露并已保全四原件。下次监护必须逐would即时通知，现不为补通知重启进程。

原件交付（原件不删不改、三端SHA核）
- AMD **/data2/liq-g2-stagec-stopped-20261016T011709Z/**：raw/完整events49333775B、audits15610772B、summary、rollup、journal；COPY-MANIFEST.json最初12文件0差。
- derived/all-diff-audits.verbatim.jsonl + all-diff-events.verbatim.jsonl为全部190条原始行；diff-context.jsonl含逐条完整event/cold_reads、原line/byteoffset/行SHA；related-blocks.json、three-consecutive.json、RUN-SUMMARY.json。供一级派原作者直接读取，不另派重复修复。
- triple-block-raw/：9次家庭原req/resp/ledger及THREE-BLOCK-TX-INVENTORY/MANIFEST；c2-receipt-20261016T0124Z/：9份附证0差，含停机/ps/ss/复制前后SHA/tx清单。Mac控制缓存/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t324-shadow-stop-20261016T011709Z。
- T318 15历史同输入数字按一级采信收口，前置a仍待全量；当前并未放行生产套利。
