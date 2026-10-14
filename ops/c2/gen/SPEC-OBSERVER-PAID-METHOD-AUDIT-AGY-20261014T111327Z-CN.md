unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；验收先 grep 交付脚本与 diff 中这些调用，命中先停止执行该版本并让执行器机械替换后复跑；实质内容按原证据保留，不因此否掉实质内容。
临时目录用 tempfile.mkdtemp() 或 Rust tempfile.keep()/into_path() 只建不删、留给系统清理；禁 TemporaryDirectory/TempDir Drop 自动删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。
一级11:10执行器纠偏，明确派你 agy gemini-3.8-flash-medium；新OUT唯一产物，仅该OUT写入。只读源/交付，不改源/测试/branch/生产，不SSH/RPC/HTTP/key/sign/send，不spawn后台、不管理生产PID、不git提交。每case<=60秒/内存300MiB，前台脚本实际stdout/exit，先AST/rg防删。任何钱包keyfixture内容不得打印。最终未commit不可冒终验PASS，草稿发现写PRE_REVIEW；root后续提供finalSHA再执行最终验收，11:35交本轮结果。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/agy-r9-paid-review-20261014T111327Z-5d808359/observer-paid-method-audit
DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112
只读新付费部署请求构成/路由方案独立审计，0新RPC。读 ops/c2/gen/OBSERVER-COMBO-ACTIVE.json、REPORT-OBSERVER-METHOD-COMPOSITION-ACCEPT.md、SPEC-OBSERVER-DRPC-PAID-10USD-20261014T1057Z-CN.md、INBOX末两节。新计费码唯一codex /root/observer_paid_10usd_code_prep 还在写，你不改计费码/transport/observer。现bundle DATA/observer-final-today-root-d548e6ff4fa14ceea1a8695226da3226/bundle source5ead/core044/transport2e7。用已落原physical metrics/paused windows raw重算每block logicalgetLogs/eth_call/head/receipt路径，keyedonlyeth_call，对paid升级后哪些公共仍可能瓶颈明确数字/UNKNOWN；新paid预算3美元/10MCU+eth_call20CU，0.5blk/s需要MC几次/日CU50/80/1.9M阈值何时，runtimecaps3.4/1.4不同defaults3.5/1.5。根metadata最终free36req/4291/4082/gaps5，先前retry84req/0err/601s/262blocks；实际method分布UNKNOWN不把endp合计假映射。诊断publicdrpc family pause会阻paidnamespace，公开statepause仍生效，root10:57授权head20+gapC/10minlag<150且趋势不升/paused0/paid429>1%停，响应头/err码脱敏不能打印key。给root只读10min判据、S1public1rps账本独立的保护核对点；不提出绕pause或重启后未核无限retry。原报告已accept，本轮是付费部署新增风险/资源验证，不重做旧任务第三轮。