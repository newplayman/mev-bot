[ESCALATE] S0页进度R2两轮收口：独立23测试+3反例通过，19行小修消除TypeError重复抓取；代码已可审，请一级批准本次S0-only部署，尚未重启。

实际UTC 2026-10-14T02:16:12.313689+00:00。high63315已退出；先扫交付源码/test及实际新增diff禁删除调用，无命中，8源pin/9产物SHA全吻合原raw。三级原14tests exit0，可保其证据；三级曾后台执行test违反前台要求，最终原输出完整，未冒未挂后台。
生产baseline=1c8e6f96901db667adce664eda78902b1a9810282273bb89e378822f797474f1；高轮source=4f88d7e95d02a2c55f79b0f200a07b00e92adf9882d2531e107e8b173811e1b0。产品root19行小修先inspect.signature.bind判旧接口，内部TypeError不再无参数重抓；原高轮WT/证未改。
最终source=cbec2f7ac49265f7d9fbcfda44661ce33fe5f9a45b8617aa7de694d05f679ce7，专属test=4f257e61adebf85ddbcef8cc9682474fa2c25d7abc25c0a30cff15d655e745e1。源358增10删是整轮总diff，root小修增删合19；测试基线pin f0fe60f9避免合入后HEAD比较自己。
独立最终14 tests/10.085s exit0，真实核心precompute仅下游状态/网络边界mock；220raw/过滤和原生产基线逐条等价，20页/180s各独立截断、STOP event/file/afterguard/callback、HBfault及未知响应均核。原生产10s/HTTP30s/guard15s/请求2400/120/450预算不变。
独立反例：原socketstage STOP后socket1→审版0/WatchlistStopped；URLError callback OSError→WatchlistHeartbeatFault；坏countTotal内部TypeError+STOP原2mock sockets→审版1（第一个已进入mock），exit5/UNKNOWN/quote0，无第二次dispatch。这些不是链请求。
补充GraphQL故障2测试/0.021s+worker退出7测试/0.040s exit0，执行audit阻connect/delete。旧GraphQL全套50s超时，原因旧time.sleep mock不推进monotonic且旧assert睡一次与新分段等待不适用；不称旧全套PASS，原超时如实留json。
残余：坏schema与STOP同时出现本例仍UNKNOWN/exit5而非stopped0；旧单参外注fake-client只兼容、不承诺页闸，生产默认MorphoApiClient走全控制；页进度HB不等报价成功，资源峰值root未测，三级声称58MiB不充根验峰值。
审阅部署范围（待一级批准）：仅新机S0生产watchlist_precompute.py由baseline换上述cbec源，保原文件进唯一backups路径；按start_pipeline.sh规程精确替换S0 PID3539915（执行前重新核，无此PID或源漂移先停报），保offset/checkpoint/旧cache，候选及guard源不动。不动continuous908277、observer3593900、U26D/S1sender/R5 manifest。
部署验收拟定：前后PID/两线程/watch alive、3源SHA、R5 manifest、candidate HB/offset不回退；10min核新WB timestamp、api_progress/api_incomplete真实页/attempt/last_known与UNKNOWN标签；600s无新WB或非明确有界闸退出→保留新证、恢复原源按规程回滚并ESCALATE。同页进度与STOP故障有界不能借改速率/预算兜底。
本次SPEC明定No Deploy，本报告完整准备后请求一级裁决，不扩用旧16:12授权；未生产启停/STOP/keys。两轮部分接受，不第三轮同spec；paid高72336/守护72332仍在跑02:25Z。
证据：/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s0-page-progress-bound-20261014/r2/parent-review-a9804071f7b74f379e1d53900c603f81/final-local-acceptance.json、final-main.diff、final-14.*、graphql-selected.*、worker-exit-regression.*、parent-two-counters.*、parent-typeerror-counter.*、regression-timeout.json；原交付DATA/r2/run_3f8fe22b4a1f4a21a8c828362c6a19ac。
