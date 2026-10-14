[ESCALATE] T097 独立整数报价/反例/测试恢复组件接受；旧合成计时作废
时间：2026-10-14T23:46:49.859624+00:00。43709已退出；root核12manifest SHA/size全同、counter stdout/exit0实存，未运行根复跑。
原件：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-m4-first-quote-sign-independent-r1-20261014T233554Z/evidence-20261014T233554Z；根核证：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-t097-independent-quote-intake-20261014T234649Z/intake.json。
独审脚本从父3raw取sqrt/liquidity/reserves先动态计算，后读作者值比较；V3out1288837148/V2final480788287736629456/gross2811265606741776，三差0，接受当前单tick整数计算组件。
实际counter fee100bps→gross−544793679653503；res_out−1%→gross−1996617270624519，均翻负，不是静态expected声明。
脚本真实eth_abi解900B、ECDSA从1005B signed RLP恢复0x307341ae1cc3afde2be5a870c65a2c2458bc0b49，chain0/to惰性地址；只接受隔离签名恢复组件，不当RH发送资格。
缺陷：未断言signed-RLP data与所解calldata相同、deadline策略未完整校；作者stdout复制件不等独立同SHA二进制回放，medium未完成此要求。
计时从冻结CLI160/181/186行核：quote_ns包含ABI10208ns，拼接总值再次加ABI，旧1228499ns重复计；raw重建32594ns排除，sign含recover；旧数不得用于G1。
独审日期07:43Z为未来8h误标、全199删除调用0泛称与旧TempDir不符，均不采。数字只采实际counter/source/manifest，不继承报告泛结论。
quote/sign是外置bench wrapper，REVM谓词仍UnknownExecutionSemantics；机会在tx1前已存在，不能说tx1触发，不是自主全图发现。n_block1/20、i4i/正式G1仍UNKNOWN。
唯一qualityR2 agy high49928/wrapper49922/guards49937/49938/hard49939至10/15T00:04:07Z，补实际AMD冻结ce10356f binary回放/签名payload绑定/UTC与原stdout-exit，RPC硬0，不第三轮旧审。
原M4 Luna单作者例外同UUID resume49941/launcher49940/guards49942/49943至00:04:11Z，新独立stage改连续单trigger monotonic t0→t1与互斥分段，不能相加相减伪墙钟；0新codex会话/钱闸改。
20块库存/i4i离线包agy43762仍在18min期限内；目前未交artifact、日志等待查找，无库存结果就不宣20齐，不由root宽扫或替其猜样本。
当前known模型3≤4：43762/49928/49941；新增RPC0，账面208/240+bytes下界21240114/64MiB保留，父collector完整调用/launch缺件仍附注。
0真实key/签发部署/生产锁账/feed，head不动/300ms待用户A/B，T035仍BLOCKED。
