[ESCALATE] T123：普查与发送资格均未通过；三项修复已实际起进程。

- 普查 R1：14项SHA无差，pilot账6行/1,901,475B；未交响应body，2,052 Swap只属摘要报告，未独立复现。长跑尚未启动。
- R1采集器无持久请求预算/raw，洞区间会误计完整、未知费用有默认0；拒直接长跑。唯一high R2 PID25843至04:18:58，研究05:40绝对截止保留，0新RPC。
- 发送B独审20166：10源SHA全同，counter原exit0，baseFee300000001/maxFee300000000及600000000/300000000时CREATE与EARLY协调器都PASS，缺baseFee上界，拒收。
- 不采独审“移除降费阻断”建议：原maxFee≤3×latestBaseFee仍须保留。原作者luna26476同UUID窄修双端费用界至04:20，不改其他风控/5358封版授权。
- 3705首次断连仅5文件，20166同档retry已落真实反例；不因退出或原21mock通过给发送资格。生产qualification及ARB实盘接线仍UNKNOWN/阻断。
- M4四块输入16450：24SHA/5,377,184B无差、原assembler exit0、prefix回滚3/0/2/1保留。只收输入组件，不收state_ready等文字判词；新REVM/quote/sign未跑，有效仍1/20。
- M4构建6613被20min守护结束且OUT0件，不算完成；same medium retry27350至04:21直接写新完整source/receipt接线与/data2有限构建入口，不另后台子任务。
- 当前实际3个执行器≤4：high25843、luna26476、medium27350；守护均已排。三级0新RPC/官方feed/真钱，不向t2下执行指令。
- 原始核验：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-t123-intake-20261015T040230Z/{intake.json,census-intake.json}。
