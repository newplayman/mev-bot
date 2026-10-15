禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；临时目录用 tempfile.mkdtemp() 只建不删。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。
   明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；
   做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，
   不得混入总裁决。

T253 非作者 B 类 high 复核，第1次。model gemini-3.8-flash effort high；你不是作者。立即实际执行，不仅计划。
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-cgen-t253-review-xxmcmnez，冻结95d456a18。OUT=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t253-fix1-independent-a_8utoi8。20分钟硬截止。禁止改业务源码或生产/密钥/网络/RPC/服务；只写OUT新文件，不提交、不cherry-pick。
审阅完整变更 830e73687→95d456a18（共12白名单），并单独 b5531ab96→95d456a18 fix1。原规格 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/gen/SPEC-SCHEME-A-T250-TIER3-DRAFT-CN.md 及 SCHEME-A-SCOPE-T234-CN.md。优先看端到端真实接线而非小函数测试。
先rg diff/交付脚本防删调用，任何自动清理命中列出待机械替换，不销毁证据。
原作者材料 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t250-tier3-sonnet-fix1-out-20261015T203423Z 仅待验数字，不能照抄结论。
运行固定driver /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t250-tier3-escalation-_3e3vfw0/FIXED-TEST-DRIVER.py，参数CWD与OUT下新路径；只这3模块+2类，不跑discovery。环境C112_TEST_DATA_ROOT/TMPDIR外置盘，0网络，留真实stdout/exit。
核：R1公共物理≤2、paid eth_call≤12（失败也计）且报价路径≤6s；冷预热不在触发路径，日≤60；第13次拒。R2 RAW_LOCAL_ROOT可配置，空/相对/不存在路径fail-closed，无根外raw；R3单SCALE_FACTOR 0xce4b5bbe、官方mulDiv整数floor逐位匹配price()，双getter/零价/缺vault样本拒。
核 B/H/S/C/N 分离、S≤B−1且coverage完整、B价而非B0、当前3/6/30/STOP/身份/白名单/费用闸不放宽，UNKNOWN拒、feed无latestRoundData的局限如实列出。四计费模块与t2 sender/freshgate/continuous不改。抽≥3原件/反例，合成fixture明标synthetic，不伪称真实。3条本地旧raw链可参考 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t241-root-audit-e27gqpar/THREE-RAW-RECHECK.json，但其缺vault不得补常量。
交付 REVIEW.md（逐项PASS/REJECT/UNKNOWN带file:line）、RESULT.json、SAMPLES.json≥3条原raw路径/SHA/字段解码/差值、DIFF.stat、固定driver原输出/exit、源码SHA与git status。任何阻断先出书面报告再退出，不把exit0等同PASS。不要自行修业务码。
