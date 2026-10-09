[BLOCKED] L2 frozen review / conditional read-only smoke
Snapshot: 2026-10-09 08:34:17 UTC; wt-liq-l2-shadow HEAD=bc82d144043a796d51bb65adbe1121f16ed6b8a0; git status --short empty.
RPC计数=0（未启动冒烟；静态发现成本模型错误，符合“代码错误先报告，不运行”条件）；没有发送任何请求。
配置证据：whitelist SHA256=c35675d23070297bb0b55e78f6eb5b923122753f9eb0846e3c3f436f6c88564d；runtime bin SHA256=2828da95b7a11a92a072c8160b58639f06a95c11c1c5e80e7581f983c5f14662。
已修首轮点：`quoter.py:27-39,136-164` selector由Keccak签名计算并核对 `0x2abd0d64`；参数 ABI 与 `contracts/UniversalOpportunityQuoter.sol:287-295` 一致。
返回结构七个word共224B（合约 `UniversalOpportunityQuoter.sol:277-295`；解码 `quoter.py:166-188`）。真实冒烟须验证收到>=224B并成功ABI解码；transport `shadow_poller.py:179-184` 把空result变成0x，不能算报价成功。
V3 pool地址走第一/三地址参数、空key；V4五字段key编码与合约PoolKey匹配（`shadow_poller.py:288-320`、合约`:258-274`）；完整V3/V4 USDG机会存在，如whitelist rank15 SPY（`:211-249`），标 `CONFIRMED_REAL_PROBE`。
税白名单来源记录在 `whitelist.json:2-16`，含输入manifest hashes、32 confirmed/31 executable；缓存only标 insufficient且不可执行（如rank4 `:19-60`）。该文件摘要已记录；哈希语法/摘要本身不等于链上真实性证明。
只读传输allowlist为eth_blockNumber/eth_call（`shadow_poller.py:120-146`），CLI默认offline（`runner.py:51-68,128-152`）；无签名、无广播调用。HTTP异常会限速处理429（`shadow_poller.py:156-173`）。
[BLOCKER] WETH成本仍伪固定：无gas price时 `gas_eth=0.000008`（`quoter.py:229-242`），同时直接决定 `is_positive`（`:233-235`）；不能报告净利/正机会，须改为UNKNOWN或显式MODEL并禁止据此确认。
[BLOCKER] USDG以$1 peg假设（`quoter.py:243-249`），gas price缺失时默用0.05 gwei且最少扣$0.02（`:247-252`）；目前CLI没ETH/USD或gas price注入参数，真实运行net_profit_usd为UNKNOWN、`is_positive`仍按gross USDG阈值判定（`:253-258`）。必须将peg与gas成本标模型/未知，不能称已实现净利。
V3/V4报价执行语义仅静态核对；本轮未获取任何链上响应，不能宣称实时池状态/报价有效。
结论：selector、编码、gap/UNKNOWN路线静态复核可接受；成本模型阻断未解，故本次授权的最多3次只读RPC没有使用，需修复并重新核验后再安排预算。
