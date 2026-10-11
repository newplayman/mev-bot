[DONE] R045t 两轮部分接受；候选 4c8b20b4，纯离线、0 RPC、0 交易。
根复跑：15 passed in 0.34s；真实 top20 全量生产入口重跑七个产物 SHA 与冻结 commit 全同。
最终 commit 的 output_sha256 清单逐项吻合；先前读取到的中间 SHA 差异不作为最终缺陷。
raw3：三组各一条完整 receipt 头、log 身份、topics/data、来源行 SHA 独立核过，见 T001/R045t-ROOT-RAW3.json。
20 组共 11611 事件；跨组去重 4193 tx，分组 tx 求和 8670 不作为唯一分母。
仅 1 组 LOCAL_SIGNATURE_ONLY：872/11611=7.5101% 事件，333/4193=7.9418% tx。
本地 Exchange(address,address,address,uint256,uint256) 来自 gen_g024w_signatures.py:612；不是部署 ABI 证据。
该组 872 事件、333 tx、286 块；与已列 Swap 共现 315/333 tx，仅关联。
其余 19 组 NO_MATCH；真实 decoded=0，20 组均 PRIMARY_UNKNOWN，经济净利 UNKNOWN。
生产合成 fixture 验证三组实际解码、状态冲突隔离、布局歧义与坏 source pin；indexed+string 合法 offset32 已修。
限制：每组最多两条样本进入 ABI decoder，不接受全事件 ABI 解码覆盖声明。
限制：配置化 fixture 的摘要 provenance 仍引用默认输入；这里只接受固定真实输入复跑及已核正例行为。
限制：坏形态 receipt 先剔除，再比较冲突；不承诺所有坏变体都能整 tx 隔离。
两轮后事实部分合入，不做第三轮；协议身份、余额/价格/trace 与策略收益保留 UNKNOWN。
