[ESCALATE] S1同SHA两次签前只读预飞已验PASS，冒烟授权原文已具体备妥，待一级审后用户本人t2-c112当轮授权；未签发。

- first16:34:40.411Z、second18:48:31.824Z，间隔8031.4128587s>=3900；同15文件manifest5a7933f1...一致，sender822fd138.../prelaunch3b52ef6c.../config+registry+artifact+proof均未改。第二原生42481 exit0，历史e为明确NOT_REQUIRED而generic run_all未断言PASS，不带SKIP冒充全场景PASS。
- 真实请求ledger198PRE/198UPDATE/198raw全逐sha匹配，第二73新请求min PRE间隔1.001090s，HTTP200共198，key2=0，methods全只读，signed=false/broadcast=false。原250预算used198/余52，不reset，原失败第二0RPC已单列。
- 独立raw复核：nonce192/193=1；owner余额194=19989266450208068wei；code126/188实keccak2cccd106...；health191含0xddeb79ba；GPO198实上界4868890471wei；receipt197部署tx bc26fa6d.../status1/块52512453（只是旧部署回执，不是本次smoke）。a/b/c/d均PASS。
- 第二block52563969/ETH USD2503.93030578，owner余额$50.05173005；gasLimit200k/maxFee11257158wei/tip1000000wei/预计总费用$0.00564961918。GPO为实测上界，不称实际已付L1 fee。此前独立raw检查把合约余额0误筛作owner余额导致本地assert失败，按owner地址修过滤后证据通过，源预飞结果无改。
- stoploss ledger初始证明基于部署nonce0→当前latest/pending1+无postdeploy sender/attempts，不以缺文件当0；相应初始证据/摘要已存。NOT_ARMED/signing NOT_REACHED正常，是真实只读技术PASS，不是发送演练通过。
- 具体原文ops/c2/gen/S1-SMOKE-R4-USER-AUTH-TEXT.md：钉全部SHA/账户/合约+codehash/market/calldata、窗口19:15–20:15Z、≤3笔/单≤.03合计<.10/注定健康早退/15后续块/费用净额nonce收尾。余52免费RPC保留至少12收尾，若不足完整一笔不签，不能为凑数突破预算。用户仍需本人当轮在t2-c112授权。
- DATA/stage-check/remote-second-retry保存全部只读body+request ledger/result；second-retry.audit.json和second-retry.raw-independent-check.json是二级复算证据。S1累计真实smoke0笔，S0≥3逐对仍未达标；不普通LIVE。
