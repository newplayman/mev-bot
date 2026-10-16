[ESCALATE] T307 K1 50项采集遍历完成，M3状态仍不齐；交原S作者复用

- T305实际285.137s exit0/run_end，50/50项已处理、44查询结束/6V3基础读取错误。不是完整状态50/50。
- 累计15806raw/13737844响应B；新增1421；全量request SHA/response SHA/id差0、截断0、ids1..15806唯一；旧14385行SHAb13b2696不变，RPC错误累计7。
- 116池条目complete0：V2 10（4fee未知/6layout身份未证）、V3 78（72窗口未证/6基础读取缺）、V4 28身份未知。
- 最新420方向绑定税上下文270零税/4短收/146UNKNOWN；非全球token无税/可执行准入，不给生产注册。
- 50receipt及9未知池tx的Swap候选已在原缓存；未知池身份不从sentinel补造。
- 原件冻结描述 /data2/liq-k1-capture-final-20261016T000529Z/HANDOFF-MANIFEST.json，SHA 15309aa48fde3bfc31b057ec902000c53a7170bd9664f792a7c78a9f31f52e4e，含原ROOT11文件SHA/大小、6缺口逐tx/块/池/错误。原raw SHA40c65004a9e010ba22128245eda1cf558d7be2af059384a0c225503830d10e5f。
- 6缺口含slot0 execution reverted与short ABI，是机制/身份输入缺口，root不再盲重试同collector，不把负/UNKNOWN改0。后续交一级现S作者据固定raw补quote窗口/fee/layout/PoolKey并复跑M3；不另起S作者。
- 新5健康均normal，整个采集收口/不再自动续采；0官方feed/签发。
- 本地root脚本+原输出证据 ops/c2/liq/t307-k1-final-receipt-20261016T000703Z。
