首段硬线：禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/os.replace/apply_patch Delete File/覆盖重建；只能在本任务新唯一目录追加产物。禁宽 ps/args/cmdline/environ/pgrep-f 查询，只按已知 PID 查 pid/stat/comm/rss/lstart 安全字段。禁读取/搜索/转写密钥、签名交易原文；不签名不发送不部署不触钱包/锁/LIVE/停机文件，不改 AGENTS、agy2 或任何生产源/配置。不启停任何服务，不新开任何 feed 或 WS，不重启已停影子。临时目录 mkdtemp 只建不删。允许现有 SSH 安全引用，不复制 credential。
执行器：agy2 gemini-3.8-flash effort high；独立单模型，禁止转派子模型/后台 Agent。必须真正执行而非只出计划。新源码/测试/报告写本任务 ROOT，新 AMD 产物只在 /data2，nice10/单进程≤4GiB；Mac 单进程<300MB，流式读大 raw；不在 Ohio/live 编译或跑代码 agent。原件一律只读。20min 交实际材料或明确缺口，不先写结论。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
交付要求：REPORT≤60行；review.json(审查类)如实记录作者和复核者，实际模型 PID 从本任务 dispatch.json 读取，不用 shell/test 子进程代替，不要求模型仍活；全源/输入/原输出 SHA 清单；每条实际命令 stdout/stderr/exit 用 subprocess.returncode 原值，禁止finally覆盖真实rc；测试实际复跑到新目录。先扫描交付脚本中的禁止删除调用(命中写明，机械替换只可在新副本，不抹掉原件)；≥3条原始 req/resp 独立抽核SHA/id/参数/结果与报告数字。数值或缺输入不满足不得用worker自判ACCEPT放行资金。

# T360 universe independent retry
ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-universe-independent-retry-20261016T043415Z/evidence-20261016T043415Z
CONTROLLER=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/universe-independent-retry-20261016T043415Z

T360 T352宇宙R2数据首轮非作者high，agy2 gemini-3.8-flash effort high第一档第2次/独审第1轮。不是第三轮写码；前两次是作者质量迭代，此次只审现成数据。20min交真实材料，不转派，不修改候选，不新RPC/HTTP/feed/WS，不部署不碰live/Ohio。允许读Mac现有原件和ssh AMD只读来源/新目录离线复跑；原collector与新collector均不发RPC。只验证元数据，不推真实资金准入。
候选Mac /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-universe-quality-r2-20261016T035544Z/evidence-20261016T035544Z；对应AMD /data2/liq-universe-quality-r2-20261016T035544Z。universe.json SHA8d837802f2539193a0dd3d8d74201d2cc145759752f65677f768ccea161e389e，299=266V3+33V2，excluded551，无V4支持，production_eligible全false。作者actual73255。root初核主树ops/c2/liq/t358-universe-r2-intake-20261016T042432Z/ROOT-R2-SHA-RAW-FIELDS.json，14source/output pins0差，119请求精确json.dumps重构+119response SHA0差、1891id全唯一/无缺，5pool原字段根重解码0差(含两fixture)。你的审查不得抄根结论，至少另选3req/resp与5pool独立重解码，实际源/输出SHA算出来。
原R1问题供定向审：虚报stage1c/R5读入、V4 KEYT仅keccak未Initialize、V2仅fee()全排除、coverage只是tx存在、collector安全不合格；R2号称已修。核：
1) 来源manifest8输入逐SHA，实际读stage1c c6506430/stage3 a14984e7/R5 3992987c/K1 exec_events，逐来源行/唯一tx/池数，R5真56条而非计划/硬编码。203是源exec文件人口，不代表全部7日K1机会，保留type与日期边界。逐事件所有legs确有注册支持才COMPLETE，排除V4/fee未证池不能算覆盖；79/114/10与每日期原事件逐条回指，至少3个complete/partial/missing对照，不能只复跑作者统计函数当独立证。
2) V3 token0/token1/factory/fee_pips/tick_spacing/code来源绑定raw完整id/selector/target/固定block与符号扩展；所有支持token!=与code非空。注意V3名称不证明Uniswap/Pancake接口与fee语义兼容，engine_compatible未实证仍UNKNOWN，production false。5pool含V3非fixture/V2 0bps/V2 25bps和fixture合理覆盖，不硬编“验证通过”表。
3) V2表SHA5595032fe63830f9b976f82cc8f074e874984e06904c698d02162063b437dd65为既已验静态fee table。逐factory verified布尔、fee_bps/denominator数值与pool.factory原getter绑定，33只可称表匹配metadata，不把R20说明文字当新链RPC实证。0bps工厂不能是None/缺省0；有原router或代码/log验证原件则定位SHA，缺就写proof层级而非造补请求。
4) V4 121缺Initialize正确排除，368hook/45key未证不可丢分母，metadata保留证不重开LOW37/全链扫描。V4key来自KEYT时只能叫calldata推得，不能虚称已在链上初始化。原生ETH0不WETH。
5) 包装schema与之前不兼容：R2同rh-pool-universe.v1但顶层supported_pools/excluded_pools，R1是pools/excluded。核SCHEMA与真实registry及声明Rust字段映射，不能假称已与一级v3.1实际loader联调。建议explicit字段映射/版本，不改候选/引擎。evidence_ref SHA需能独立定位到evidence.jsonl确切行/原请求/响应/字段，119响应原件校验+请求重构与原字节不同层级明确。
6) 新安全collector只作静态/离线审，不跑HTTP。先禁删/覆盖安全扫描，不运行会改原候选scratch的测试。可新目录复制后用mock测试failurepacer/redirect/proxy/size限/错误id/gap/同seq冲突/错误不推进/连续2正常恢复；补未测反例可以记录但不修作者。数据真实与collector安全分开裁，允许registry component ACCEPT+collector BLOCKED，不为collector不齐否掉原数据。
交review.json真实reviewer PID从CONTROLLER/dispatch读、author73255 distinct，REPORT<=60行，输入/源/输出完整SHA manifest最后一次新文件名只写一次，真实commands stdout stderr returncode及>=3原raw/5字段证。不得把作者自检叫独审，不伪写UNKNOWN为0。当前v3按旧DIFF规则停且新规则已裁待v3.1，不让你重启或监测实盘。业务目的给v3.1作者可用metadata与证据边界，不给资金放行。

本单已明确授权执行全部只读审查，无需再交计划或要求审阅方案。前次T359 actual94573只输出8616B计划、ROOT零文件，未做任何审查，计第一档第1次不达标。现在先真实运行一条SHA核验并保存stdout，再顺序完成审查；本轮必须在ROOT落实际review/复算脚本/输出。无法完成即写具体缺口，不可把计划或待做清单冒充交付。原件只读，不修改前次日志与候选。不要退出等待用户审阅方案。
