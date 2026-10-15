[BLOCKED] RH CREATE qualification｜2026-10-15 04:48Z 真发送机只读轮；供一级终审，未生产接受。

1. 范围：冻结B闸+费用双边界CREATE；source4091bb0ce98c2b6d3e984c1443e45fd0f62842347cba23ab7cc28b9043c44563，delivery72e54b83e7289e7c7cdedf143a149b36f3341dca8c941ca8ad6faef0b6c921ae。
2. 全部源/配置SHA：rh-head-gate-b-fee-r2-20261015T040200Z/{SOURCE-MANIFEST-FEE-R2.json,DELIVERY-SHA256-FEE-R2.json}，29/39项逐文件核；本轮前后39项SHA全同。
3. 授权5358cf6c87faa28f7efbd95b9a94798e3a2f609b34583438cbabed2ac53e933b；runtime adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4；initcode789a9f874035d837486b0b09e1d07a258f36046b5045e1f63161446ed4c7444d。
4. 独审：root-fee-review-intake-20261015T0430Z，原36有效反例+4纠正夹具输入均符合判据，费用窄修组件接受；mock原25测试exit0，未据测试数推生产成功率。
5. 实际发送机ubuntu@18.188.1.151；包/home/ubuntu/ohio_research/rh-fee-r2-readonly-20261015T043538Z/package；Python /home/ubuntu/ohio_research/r033-smoke/run-20261010T032717Z/venv/bin/python。
6. 实际命令：PYTHONDONTWRITEBYTECODE=1 /home/ubuntu/ohio_research/r033-smoke/run-20261010T032717Z/venv/bin/python /home/ubuntu/ohio_research/rh-fee-r2-readonly-20261015T043538Z/run_actual_readonly.py。
7. readonly wrapper 9dd9e65e1d31537ef0a5b1cd3cd03ff39d88466e14b4f7b352738f082a722135；6项guard原测试exit0；运行时已加载依赖4文件及SHA见下述loaded-dependency-shas.json。
8. 原件根：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-rh-fee-real-readonly-20261015T044756Z/；remote-evidence下96文件，含readonly-result/harness-manifest/root-preflight-summary及15请求响应原body。
9. RPC全局15/16，跨父子scope；原result.rpc_count=8不是总调用数，以harness 15 req文件为准。15响应id匹配且无JSONRPC error；不自动重试，余额预算剩1。
10. 当前链4663/nonce latest=pending=318/余额1868235102377195 wei；estimateGas(CREATE含L1)=3204112，gasLimit=4165346，冻结maxFee=62706000，priorityFee=0。
11. 最坏费用261192186276000 wei，CREATE帽300000000000000，余38807813724000；扣最坏费用及400000000000000底线后余1207042916101195 wei。
12. 签前B gate PASS：prepared后链头推进51块仍经canonical核验；sample98.964056ms，latest baseFee20938000，frozenMaxFee满足baseFee≤maxFee≤3baseFee；nonce/余额/SHA闸均过。
13. 实际总预飞exit2/BLOCKED_DATA_GATES：唯一失败bootstrap_eligible=false，BOOTSTRAP_NOT_CURRENT_UTC_DAY_RECONCILE_REQUIRED。输入proof为10/14 20:29Z，本轮10/15；正式账本不存在，不把它当0，不初始化/写账。
14. 资格链未签署是流程待办：stage_qualification=BLOCKED/ACCEPTED_REVIEW_MANIFEST_MISSING，未伪造生产ACCEPT。日帽1e15/window2e15/早退3e13等冻结原生wei约束不改；早退/ARB未验收仍UNKNOWN。
15. 0真实wallet key读取、0钱包flock获取、0sign/submit、0生产ledger写。CLI只有readonly分支，未开feed。生产尚未到可发送状态。
16. t2命令草案仅给一级审阅：使用上述同包create_entrypoint.py --mode live --stage create --out "$RH_T035_OUT" --bootstrap-dir "$RH_T035_CURRENT_BOOTSTRAP" --bundle "$RH_T035_ACCEPTED_QUALIFICATION" --authorization "$RH_T035_AUTHORIZATION" --key-file "$RH_T035_WALLET_KEY_FILE"；这些是t2沿既有配置提供的输入变量，本页不猜key路径，不下执行指令。
17. 后续：只读核当前UTC外部bootstrap重建输入，不改冻结资金代码/旧证明/生产账；保留本轮失败原件，完整数据预飞PASS前不报证据就绪。一级最终ACCEPT后仅一级通知t2按信封自核。
