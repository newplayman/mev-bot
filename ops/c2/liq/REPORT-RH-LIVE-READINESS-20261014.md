[DONE] RH 实盘就绪只读盘点完成；节点仍同步，部署引擎与生产风控未闭环，本报告不放行实盘。

依据：一级 16:22Z 盘点要求、16:36Z 顾问 R2 修订；历史误标 17:40–18:45Z 已按一级 16:27Z 更正。全程只读，无签名、发送、feed 连接或生产起停。
证据目录：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/rh-live-readiness-20261014/。

1. P4 二进制/版本：coverage 源树 wt-liq-live-coverage-offline-20261013，HEAD f2bee33a；rh_engine 0.1.0，default=[]，live/tri3 为显式 feature。runner SHA d92fe748960d2fc6e4be0c814b14747e53e1ea0f005e404f8f95c1b0c0965030（source-shas.json）。新机 /home/ubuntu/rhlive 限深非秘密目录扫描未见 rh-engine，指定引擎进程未见；其他目录部署状态 UNKNOWN，不能据此断言全机无二进制。旧 int6.1 da242df2 不等于新覆盖版本。
2. 执行合约：16:23:53Z 新机发起 dRPC 7 次公共只读调用全部 HTTP200，chainId=4663。V2=0x742A5a4734c8Fd002C7d0a4a6C868873cb34718D；代码 15426B，SHA 9675976418b9fe141587523699b925b22c4e9eece66894a507439cbf0853b396；owner=交易 EOA 0x25Fdb76Eb2208a6f03231eF3FC8076cAbd316726，paused=false。探针 EOA 为另一账户 0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A，不混用。旧 V1=0xD5285F7F548794EB09e1834A94B7a344Fd72bFE9，代码 13563B。ACL、Morpho 可借量、当前池路由、链上 minProfit 单位兼容性仍 UNKNOWN。
3. 钱包：EOA=0x25Fdb76Eb2208a6f03231eF3FC8076cAbd316726，latest 原生余额 2561684917535870 wei（0.002561684917535870 ETH）；未读私钥/secret，ERC20 库存及美元估值 UNKNOWN。rh_engine 的 TEST_SIGNER_ADDRESS 是测试夹具，不能当生产钱包。
4. C014/C018/live-coverage：f2bee33a 源码有 tri graph、V4 fee-context/C018 状态接线与股票筛选入口；既有离线验收见 REPORT-LIVE-COVERAGE-FINAL.md。新作业 97146 的 rh_tri/engine 构建产物待二级独立核验，不等于生产覆盖已部署。按 R2：覆盖扩展不再必备；V3 仅离线修编译及 fork 验收，不部署。
5. 风控/kill switch：runner.rs:1034–1110 要求 live feature、显式实盘确认、RH_LIVE_ARMED=1、限额/nonce/receipt 参数及 STOP 不存在；STOP 在 key load 前拒绝。submitter.rs:716/816 在提交前后再核 STOP。config/live_limits.engine.toml approved_by_user=false，旧金额声明不是本轮有效授权；生产非秘密限额配置与实际 STOP 路径/状态 UNKNOWN。未设置 ARMED 或移除 STOP。
6. 新节点接入：16:31:20Z 从新机只读访问 http://172.31.20.134:8547，chainId=4663；eth_syncing blockNum=86297416，executionSyncTarget=87656527，差 1359111 块，仍初始同步。新机 NTP=yes（节点时钟 UNKNOWN）。未 SSH 节点，未访问 ~/rh，未接 WS/relay；原始值见 node-link-snapshot.json。04Z 可用是估计，48h T0 尚未开始。

R2 必备缺口：① PROBE-LITE（独立审查中）；② 发布 V2 两腿引擎实际二进制 SHA/源码/features 与非秘密配置，信号官方 feed，报价可切节点/远程并标来源，只用完整块末状态；minProfit 明示借款币原子单位与事件时价格转换，≥3×预期 gas；③ 每机会记录 slack/报价块/决策/receipt 与真实现金桥；④ LIVE 默认关、停机、gas 预算待用户定、50 次内 revert>70% 熔断、单 feed 主机闸；⑤ 逐小时报价源 A/B（或同机会双源离线偏差）。需源码/单测/新机不签发 dry-run，不以工具齐备代替真实成交。
节点门槛：以实际同步完成且最新头与官方偏差≤2块持续10min等既定健康证据确定 T0；实时作业仍守 head≤10s。本单不改变节点服务或闸门。
经济边界：零本金闪电贷+链上 minProfit，不设库存/单笔名义上限；探针 60000 gas 上限不冒充套利 gas 上限。零值自转账不证明创收；真实收益须逐笔 receipt、事件时价格与现金桥，外部注资/未确认/未定价不能当利润。
用户硬线：节点实际可用后 48h 内证明创收>$16.8/日，否则由用户/一级裁决关节点；不因工具未就绪自行延长，不由二级关节点。03:30Z 前交 R2 五项汇总。

16:47Z更新：以上旧>$16.8/日节点硬线依用户R2裁决细化为成交+捕获率r及节点/remote报价AB；节点臂无优势、0成交且引擎正常、工具未备好按规则关；有优势且r×两腿可执行日额≥$25.2留；有优势有成交但样本不足由用户选延72h同信封或先关。V2套利gas日≤$3/48h≤$6，候选配置/持久Gate交luna实现，不与probe预算混用。
