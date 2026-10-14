[ESCALATE] T068：M4系统R2只接受解码/诊断源；G1仍UNKNOWN，已并行接续cache与V3组件。
时间 2026-10-14T17:00:26.253019+00:00。实际96244=codex gpt-6-luna high（转发模板称agy错误）；exit0/16:54:31仅执行器退出，非验收通过。
- 核真实3源SHA：blockpack2f891d51ce990b640507754a7e986d34f73f32c6a125a9c1255cfd40eb1d9136；runner accd3d07a517b91eeb3949ae21ae4b9ec9f9c54032e3f65c8c0befbe65872d4c；tests2b439f76bf2e67b811bd5518930a36b8529a124fb759fd113de734b1929fd30d；删除调用scan0。
- 实际改动=StartBlock严格selector/四word解码+每笔诊断+解析测试源；完整Nitro transition、prestate数组→cache、实际AMD编译/逐笔执行均未做。Rust测试n0、真实有效块n0/DEGENERATE；不把Unsupported诊断当执行结果。
- 三级“AMD无工具链”理由已独核为错误：已有/home/d3/.cargo/bin/cargo、rustc均1.95.0，AMD两次available为14.45/14.20GB。PATH缺不等于工具缺；Mac73MiB亦非AMD不足。root当前安全只读原stdout见 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/m4-cache-v3-follow-20261014T165823Z/root-amd-toolchain-memory.json。
- ArbSys版本三级称4RPC返回0x74=116−55=61；RPC请求/响应逐件SHA及bytes账未独立绑定，版本实测与预算PASS暂不全接受，消耗按4/4上限已用，不追加原单RPC。原报告承认bytes未计，不以scalar小证明计账合规。
- 官方ArbSys源码存在55 offset，ArbOS61至少Nitro3.11.3；支持版本不是家庭二进制精确commit，不能据此宣称锁定真实部署版本。[ArbSys源码](https://github.com/OffchainLabs/nitro/blob/v3.11.3/precompiles/ArbSys.go) / [ArbOS61要求](https://docs.arbitrum.io/run-a-node/arbos-releases/arbos61)。
- 系统大spec两轮部分冻结，未完整adapter不再第三轮同单空转；完整G1依赖仍登记未决。能独立改变准入闸的cache单先实施，保持最高优先。
- 新M4-FIRST-TOUCH-CACHE-SCHEMA-R1 agy medium actual22439/wrapper22426/launcher22424/guards22449,22450，16:58:26→17:16:26Z；只已有真fixtures、RPC0，first-touch per-account/per-slot/schema/knownempty/miss分类+实际AMD compile/test接口，不拿后tx状态补N−1。
- V3原actual96454于16:56:04 rc3 Remoteendclosed/grpc2/error_id8459a2b9-e64c-40cf-9b35-9ff3992fc073-61，无报告；单次传输失败不升级。新同档medium actual22472/wrapper22464/launcher22463/guards22482,22483，至17:16:27Z，累计沿旧16RPC/32MiB，原账缺则禁重置/新调用。
- 两份spec首段防删/禁宽ps/新目录，明确已有AMD cargo绝对路径使用不绕ssh目标shim；nice10/≤4GiB/j1/线程1/oom1000，总8GiB，Mac不重编，不上节点机。
- 当前已实核agy2，资金fee R2 luna11900仍在途（deadline17:07:51Z）；合计3<=4，无下限，不为数量加单。items/source/dispatch/安全PID原件在 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/m4-cache-v3-follow-20261014T165823Z。
- RH合约部署仍等保护/golden/含L1fee与非作者复核；ETA保持T067下一批17:08Z、c2约17:20Z，齐备独审约17:40Z；已部署后单笔预期早退准备六项见T066。0真实交易/部署/签发，LAT4仍未切换。
