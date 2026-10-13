unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
你是 c2-liq 三级 agy gemini-3.8-flash-high。medium97146首轮质量失败，c2反例已证，依协议同任务升high。本单≤20min，仅纯离线工具/测试，不碰资金代码、私钥、节点服务、feed/WS、生产配置，不删除文件或改AGENTS。中文报告≤40行。worktree已在39313aff，只提交自己具体文件，不add-A。
最新一级2026-10-13T16:36Z R2取代旧工具清单：信号永远官方feed；节点价值是块末报价，比较节点/远程报价源，绝非节点feed发现速度。必备逐机会现金桥+报价源逐小时AB；覆盖扩展不必备、V3不部署。
先读 tools/rh_proof_ledger.py、tools/rh_proof_ab_tagger.py、对应tests/fixtures与ops/c2/liq/REPORT-RH-PROOF48H-OFFLINE.md。修纯离线模块，不改引擎/签名/发送路径。
已复现必须修：
1 receipt_status=1但submission_tx_hash缺失、全部金额/余额缺失默认0，当前认CERTIFIED_FILLED/RECONCILED；缺关键链证/余额/价格/费用/腿一律UNKNOWN，不当0。
2 pending_remnant/unpriced记录即便gap=0仍RECONCILED，不能证明现金桥完成。缺失/未定价/未决应整日UNKNOWN，已证子集独列。重复hash是DUPLICATE，不谎称REORG；最终canonical回执、hash/block/index覆盖与重组后替代有明确证据才认证。
3 realized_gross max(0,gross)抹亏，且token/native不同单位直接相加；用明确币种/原子单位整数或Decimal+事件时价格换统一美元，保留负净、未知不算收入。不要float超大整数/NaN通过，外部转入不能出现在利润。gasUsed×effectiveGasPrice与独立L1fee按明确包含字段避免双扣，缺字段UNKNOWN。cash桥起止快照与UTC日收据时点明确，跨日不按信号日期错记。
4 当前不同host且NTP=SYNCED直接相减monotonic，root已复现999999999999999ns伪延迟；跨机monotonic永远不可相减；只有同host+同boot/clock域可减。跨机只允许带实测offset/error bound的UTC比较，不确定范围明确UNKNOWN/区间；缺host也不默认same_host。
R2台账添加：opportunity id/触发块/官方signal source/detection slack/quote source(node|remote)/quote block与hash/状态phase必须BLOCK_END/decision ATTEMPT|SKIP+理由/send UTC ns/receipt block/index/status/netUSD/gas/事件价格来源。未知字段不填0；可保存原始opportunity再派生成cash桥。
新增纯离线 quote source AB 工具或原位演进：相同opportunity+目标块+phase BLOCK_END，node/remote报价raw借款币单位、block/hash、lag、时钟、决策skip原因；UTC小时确定node/remote选定臂并记录，不启动任何线上切换。单源缺失、块错配、midblock、gap、重复标UNKNOWN；输出两报价块偏差/价格差及attempt/ArbSkipped分布，不能声称成交胜率/节点收益。保留旧feed工具仅历史分析并标R2非必备。
测试需真实负例覆盖上述4错误、跨日、重复/重组、注资、负利润、未定价、巨整数/NaN、L1已含/另含、midblock拒、两臂错块/缺臂；贴原始unittest输出及exit，不弱化原测试；如旧测试期待错误改并解释。
外置原始证据 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/rh-proof48h-ledger-r2-20261014/，测试仅Mac小于300MB，无cargo重活。保留所有原产物、不清理。
报告 ops/c2/liq/REPORT-RH-PROOF48H-LEDGER-R2.md，源码SHA/commit/git status/原测试/fixture输出/UNKNOWN边界。仅自己的tool/fixture/test/report提交；不改TASKS/INBOX。缺实时真实数据留UNKNOWN。本轮完成立即退出，不陪跑03:30。

## 一级16:47Z裁决与预算追加
V2真实套利gas日≤3USD、48h≤6USD，probe独立，不混费用池；本台账记录UTC日/fixed48h epoch、两种gas来源。捕获率r分母=明确可执行V2两腿机会，含attempt和有证skip，未知人口/缺报价不得当0或成功；节点/remote分层r、成交与ArbSkipped减量以及报价错块率，已实现现金另列。节点臂无优势关、有优势且r×可执行日额≥25.2留，缺关键证据UNKNOWN、用户决定延期/关；本工具不启动执行或停节点。V3只离线，信号始终official。
