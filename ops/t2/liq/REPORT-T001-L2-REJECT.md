[BLOCKED] L2 首次实现验收拒绝；同级agy返工，未部署Ohio。

- 实际SHA f5581170d8d219f432730b3d726eb1d0bd73701d存在，git status干净；审查见T001/l2-code-review-REPORT.md。
- quoteRoundtripUniversal签名对应selector应为0x2abd0d64，代码却硬编码0xdfac877e，真实eth_call不能报价。
- FakeRpcTransport固定成功响应掩盖ABI错误；WETH白名单18decimals被统一按1e6处理，原生余额直叫USD，不能采信净利。
- 归因仅负报价判自然消失，缺receipt/log证据；CLI默认offline无法实际联网；容量/48h截止与采样缺块处理未闭合。
- 原报告声称现役合约不支持V4亦缺链上版本证据，静态源码有V4接口；应UNKNOWN。
- 原报告保留T001/l2-attempt1-RAW-REPORT.md；拒绝合入当前版本或用fake机会统计作为研究结果。
- 返工spec：T001/l2-shadow-FIX-SPEC.md；此次计失败1，仍agy，不提前升级。
- L1优先，合约历史fork已启动；L2不占L1 RPC/编译配额。
