unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/覆盖重建/Delete File；产物只追加到唯一新路径，测试 tempfile.mkdtemp() 只建不删。禁止宽 ps/args/cmdline/environ/pgrep-f，仅按已知PID查安全字段。0真实key读取/签名/发送/部署，禁止生产wallet锁/账本/LIVE/STOP/AGENTS/~/rh/nitro/节点机执行；禁止新official或relay feed。worker 0真实RPC/SSH/联网，项目测试强socket拦截，不将其注入AGY控制面。不自派子代理、不后台任务、不commit或改root报告。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。覆盖完整零事件日仍保留全日分母，不因小样本删掉。


ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-landing-timing-design-offline-20261015T104758Z
OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-landing-timing-design-offline-20261015T104758Z/evidence-20261015T104758Z
18min边界；仅OUT新文件。先实体后报告。worker0RPC/SSH/联网，不自派/不后台/不commit。
设计落点测时方案：早退冒烟那1笔记录本地收到上一块feed时刻、发出时刻、最终块内idx，只设计记录方式/所需改动，不改发送代码/不发送/不新连feed。用户现仍有CREATE/早退window但只t2本人执行；本单不下指令。
先读ROOT/ops/t2/liq/REPORT-T038.md与readonly候选early_smoke.py/r2_sender.py及PROBE-LITE既有记录schema(仅rg明确文件名，别读secrets/宽日志)；现官方feed07:38Z按24h正常结束，禁止重启/新增官方或relay连接。方案须说明已有feed不可用时哪些时钟/落点指标UNKNOWN，不能用block timestamp冒充recv/精确ms，不假定块内均匀到达或对手63ms。
给单调钟域/UTC映射、上一块feed锚定义、NTP误差证据、触发->签名/发出->ACK与receipt idx字段、异步落盘避免热路径阻塞、失败/重组/缺口UNKNOWN，兼容已有sender日志不输出签名字节。方案可新增只读测量/离线join代码原型但绝不改发送路径。
按N(如1/10/30)零值探针估gas预算，使用既有61笔receipt gasUsed*effectiveGasPrice实际值/分位，RH L1已含gasUsed，不重复加；缺原件给参数式不假定21000。金额以wei为主，不靠USD现价；列现信封是否覆盖和需要用户另批的测量动作，不能自批探针。
交REPORT<=30行/measurement-schema.json/离线join设计或小原型及测试原件/源SHA，若只设计写清无实测。