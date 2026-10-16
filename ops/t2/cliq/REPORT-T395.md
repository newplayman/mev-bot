[DONE] T395 POSTHOC新规格已实际派第二档luna xhigh（规格修正后第1次）
一级07:15裁为输入spec缺陷，之前两轮不计档，不升Sonnet；继最新T395裁改为v31c自有候选+同冻结源码模块离线重建，不改影子/不阻起跑。
actual81075，specSHA3f867c79a0743a2d43e9860a8d9028564d0b5e9c6fafb3c74dd11c6f1ef36fae，controller /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t395-posthoc-spec-reset-20261016T072041Z；20min检查+退出守护。
源码ee406d02:904目前仅calldataSHA/长度；有block/hash/parent/ts/basefee/discoverylegs与amount/gross。独立Rust小CLI调用相同g2_calldata模块重建unsigned executeArbN，SHA+长度双同才允许绑定，不猜minOut/poolKey/minProfit/deadline/maxBlock。
cd0(minProfit1)与最终cd(gas+margin)分列；缺真实重建参数先交MISSING-FIELDS，首6h后是否v31d补unsigned日志由一级定。本线不加记录、不改v31c包。
沿T382 strict binder/篡改反例，N末报价→N+1执行与原REVM N环境分列；有真前缀才N_PREFIX。缺raw字段/引用不凑网络成功，0提交/不解税闸。
