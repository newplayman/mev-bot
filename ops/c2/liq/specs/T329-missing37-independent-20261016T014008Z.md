首段硬线：禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/os.replace/apply_patch Delete File/覆盖重建；只能在本任务新唯一目录追加产物。禁宽 ps/args/cmdline/environ/pgrep-f 查询，只按已知 PID 查 pid/stat/comm/rss/lstart 安全字段。禁读取/搜索/转写密钥、签名交易原文；不签名不发送不部署不触钱包/锁/LIVE/停机文件，不改 AGENTS、agy2 或任何生产源/配置。不启停任何服务，不新开任何 feed 或 WS，不重启已停影子。临时目录 mkdtemp 只建不删。允许现有 SSH 安全引用，不复制 credential。
执行器：agy2 gemini-3.8-flash effort high；独立单模型，禁止转派子模型/后台 Agent。必须真正执行而非只出计划。新源码/测试/报告写本任务 ROOT，新 AMD 产物只在 /data2，nice10/单进程≤4GiB；Mac 单进程<300MB，流式读大 raw；不在 Ohio/live 编译或跑代码 agent。原件一律只读。20min 交实际材料或明确缺口，不先写结论。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
交付要求：REPORT≤60行；review.json(审查类)如实记录作者和复核者，实际模型 PID 从本任务 dispatch.json 读取，不用 shell/test 子进程代替，不要求模型仍活；全源/输入/原输出 SHA 清单；每条实际命令 stdout/stderr/exit 用 subprocess.returncode 原值，禁止finally覆盖真实rc；测试实际复跑到新目录。先扫描交付脚本中的禁止删除调用(命中写明，机械替换只可在新副本，不抹掉原件)；≥3条原始 req/resp 独立抽核SHA/id/参数/结果与报告数字。数值或缺输入不满足不得用worker自判ACCEPT放行资金。

# T329 T315缺状态补齐真实性独审
ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-missing37-independent-20261016T014008Z/evidence-20261016T014008Z
AMD_ROOT=/data2/liq-missing37-independent-20261016T014008Z
CONTROLLER=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/four-would-posthoc-20261016T014008Z/T329 (dispatch.json含真实模型PID)

独审首轮；0新链RPC/不启动collector/不跑resume扫描。可以ssh d3-111-claude只读核AMD原件，Mac流式校SHA≤300MB。候选ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-missing-state37-20261016T003232Z/evidence-20261016T003232Z，AMD /data2/liq-missing-state37-20261016T003232Z。作者27863已exit，但当前manifest/报告晚版与初读摘要SHA不同，以实际现件逐SHA核并记录；不改任何候选。原件out与raw_cache有82MB V4 Initialize，不一次全部json读内存。
核MANIFEST.json所有pin实际同否，≥3原始reqresp独立检查id/块号/解码：V2池getter/factory+fee、六word slot0 V3 bitmap/ticks、V4 PoolKey Initialize hash。27/37 resolved_or_categorized不等于quote-state complete，不能把识别池型/补key计可执行。须按37 fulltx(原abbr唯一性)列N−1完整字段 readiness：pool/token/fee/真实reserve或slot0/liquidity/tick/bitmap+ticks/代码实现+税，每项原证路径与SHA/块号，无则UNKNOWN。不要因缺token税直接丢掉已证state组件，分别列 state完整 vs tax完整。
V2两factory fee分别0x6fdf38f92ead1adfc04b73aaa947ab254f6c0916与0x43b2bf9f33036a02fc7a00935571c2a6b0108e66，getter在历史N−1还是latest、动态fee不可全局外推，真实Swap净额/税/protocol fee是否混淆。三V3proxyimpl117259…不是标准布局须实际parse，tickWindow±2能否覆盖quote范围和全setbits/ticks；两个slot0revert池辨认reserve是component而非新完整报价adapter。V4 24uniqueid13keys/11未知只算key，PM extsload若只有slot0/liq不是完整price state；slotbasekeccak(pid,6)核source与实际对应，不采helper自证。
对tools/resume_v4_scan.sh/long_v4_collector.py做安全扫描(禁删/覆盖/写游标/无界读/健康两正常恢复/速率/response cap)，不能因自称已审启动。出精确可交原作者M3消费的新状态schema/路径映射与37 readiness表，纯派生新路径，不自行接M3作者、不扩大长扫描。原件保全，≤20min交实际独审与抽核。
