[BLOCKED] R040 bfc3baec 解码已由一级接受；传输未完成，按12:06Z R040b spec澄清同档重派，不计执行器失败。
完整候选diff SHA256 44c4058037d6ec1718880c77603781c04e4f770d2e37d1eb4906f54012123683，根实算一致；未合根。
根独立真实首匹配frame0→Python字段→Rust匹配tuple校验PASS；重算Rust排序事件SHA97d516c4c7437f5b3debe0b0229f8da2ff9fb626b130f995811946c4c98f1e29，与双端JSON一致。
全量作者oracle：17509帧、82818 tx、13778事件，双向差0；245错误=179 trailing RLP+66 contract destination/calldata missing，两端类别一致。
原cargo10、fake11、回归60 stdout存在；原runner/funds与base字节一致。
Ohio Neoverse-N1/Linux6.17；Rust原无间隔replay p50/p99=36,496/822,215ns（n17509）；Python=776,045/17,491,399ns（n13778）。
旧基准无间隔连灌，不能当真实节奏表现；Python仅聚合统计，原latency数组未存，新基准要求可复算ns样本。
根真实socket反例：peer发event2+heartbeat100后断开；消费暂停时latest_seen_seq=None，next_event仍返回event2/latest2。
原Python无后台reader，cadence等候期间不读socket；无法持续水位更新和优先发现终态，需有界reader/队列/终态优先。
原Rust仅command=replay，无实时TLS/ws/deflate/pong入口；原close测仅Python读socket，需验证Rust子进程退出和锁释放。
旧manifest冻结源码核25项：tests/test_r040_sidecar_provider.py SHA错误（manifest c644...，bfc3baec实际984fe...）；已要求新稿冻结后复核清单。
rlp.rs来自da242df2但经rustfmt排版及尾逗号变化，不能宣称字节原样；来源及变化需说明。
R040b新规格T001/R040B-RUST-TRANSPORT-SPEC.md；luna medium同档重派60min，截止13:07:50Z，沿原writer独立树保留已做返修。
补TLS+permessage-deflate+pong/本地fake服务器、Python管理进程+配置选sidecar、断链/队列overflow/close≤2s及NOT_SENT_DISCARDED。
Ohio按R029原始间隔1x回放约1800s，保存每事件raw timing、帧调度偏移、CPU/binarySHA和原stdout；optional2x可省，不代替1x。
仍只offline/mock，不连真实feed/不签名/不广播/不碰~/rh；最终diff交一级审，未获新真钱确认不运行。
根证据T001/R040-PARENT-INITIAL-VERIFY.json；原候选全diff T001/R040-CANDIDATE-bfc3baec.patch；本轮派完即结束，执行器完成notify。
