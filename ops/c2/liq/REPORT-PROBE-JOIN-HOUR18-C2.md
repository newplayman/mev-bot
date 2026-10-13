[ESCALATE] 2026-10-13T19:35Z：18点61笔真实join部分终验；①已证录制最早观测，②③因果差距UNKNOWN，不作路线裁决。

输入三份封口gzip SHA前缀2bbe6700/dcefbae5/83ef06b4原机直核与AMD同；runtime fd6已转19段。output逐61 SHA3260f305…63be0与本地/AMD同，61独立算术+ledger receipt核PASS，c2原gzip抽样4笔PASS。
实际探针recv窗口18:14:47.593414Z–18:46:06.111391Z；Linux两端MONOTONIC，同boot42a9c274…；binary SHA4e935986原/proc/2983937/exe独核。两clock差max_abs9.239µs，只证明这些样本一致，非全时段无step。

| 路由 | n | 发出→录制最早观测p50 ms | p90 ms | receipt index范围 | index p50/p90 |
|---|---:|---:|---:|---:|---:|
| rh_official | 21 | 169.1628 | 2368.7615 | 1–9 | 3 / 7 |
| eira_az3 | 20 | 36297.8777 | 66559.3389 | 1–56 | 3.5 / 9.1 |
| blockrazor_us | 20 | 181.7815 | 8800.5604 | 1–39 | 4 / 11 |

全部seq==receipt block，61hash各出现一次；逐笔block/ordinal/index见附CSV。插值index分位数非某笔整数index。
①recv为ws.rs:431整帧应用读取时刻，不是wire-recv。长尾含发布/缓存/消费/录制背压；三路分时顺序发送，不能公平排名。收据轮询15s从提交返回后计（transport≤12s另算），EIRA77s记录不证明中继滞后。
交易row的21处seq跳跃不等于feed gap，空/特殊消息只heartbeat。原run根目录gap-journal实际不存在，不填0；runtime存活不能证明sidecar全程未重连，拒绝high该外推。“已证首次完整覆盖”仍UNKNOWN，仅接受“录制已见最早”。

| 对手腿数 | 本窗已提供有因果锚标签数 | 真实对手n | trigger→arb p50/p90 ms | 我方全栈−对手 ms |
|---|---:|---|---|---|
| 2 | 0 | UNKNOWN | UNKNOWN | UNKNOWN |
| 3 | 0 | UNKNOWN | UNKNOWN | UNKNOWN |
| 4 | 0 | UNKNOWN | UNKNOWN | UNKNOWN |

②旧out/r046_analysis仅85023272–85793039不覆盖本窗87709022–87743517；is_fake_probe仅我方测试probe标记，不代表对手假。缺同期因果标签，禁止邻tx/同池臆断；未复活C036/trace/hook。
③历史P4有原证：一轮引擎3–14ms/T0+75–120ms发出，二轮评估→发出中位65ms（artifacts HANDOFF_20261007b:57–60/20261008:19）；R041 decode→send1.06ms包含发送，非策略决策。当前同版同窗决策分布未给，不能把旧p50加当前p50当实测全栈；全栈及差距UNKNOWN。
medium57147首轮真数据接受但因果/clock/gap报告拒；升high75391后二轮收口，只接已核数值/抽样，保留未知，不第三轮改parser。high已退出并提交28373423，工作树clean；守护78404已结束/19:40提醒78413仅旧截止，退出不作为验收证据。
证据：外置codex-t2/c2liq/probe-join-hour18-20261014/{probe_joined_61.csv,c2-independent-arithmetic.json,high-review/execution_manifest.json,high-review/verify_sampling_stdout.txt}；原AMD join_script.py SHA4c81d60f。root四笔原行工具输出PASS；各数字独立复核，不依赖helper只打印ready的伪CLI。
这是零值自转账时延数据，非套利收入。c2未新连feed、签名、发送或启停生产；V2 reader真实接线继续受控luna，不自行开批。
