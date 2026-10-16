首段硬线：禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/os.replace/apply_patch Delete File/覆盖重建；只能在本任务新唯一目录追加产物。禁宽 ps/args/cmdline/environ/pgrep-f 查询，只按已知 PID 查 pid/stat/comm/rss/lstart 安全字段。禁读取/搜索/转写密钥、签名交易原文；不做真实签名/发送/部署（既有离线测试仅可用合成测试key）不触钱包/锁/LIVE/停机文件，不改 AGENTS、agy2 或任何生产源/配置。不启停任何服务，不新开任何 feed 或 WS，不重启已停影子。临时目录 mkdtemp 只建不删。允许现有 SSH 安全引用，不复制 credential。
执行器：codex exec gpt-6-luna effort xhigh；独立单模型，禁止转派子模型/后台 Agent。必须真正执行而非只出计划。新源码/测试/报告写本任务 ROOT，新 AMD 产物只在 /data2，nice10/单进程≤4GiB；Mac 单进程<300MB，流式读大 raw；不在 Ohio/live 编译或跑代码 agent。原件一律只读。20min 交实际材料或明确缺口，不先写结论。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
交付要求：REPORT≤60行；review.json(审查类)如实记录作者和复核者，实际模型 PID 从本任务 dispatch.json 读取，不用 shell/test 子进程代替，不要求模型仍活；全源/输入/原输出 SHA 清单；每条实际命令 stdout/stderr/exit 用 subprocess.returncode 原值，禁止finally覆盖真实rc；测试实际复跑到新目录。先扫描交付脚本中的禁止删除调用(命中写明，机械替换只可在新副本，不抹掉原件)；≥3条原始 req/resp 独立抽核SHA/id/参数/结果与报告数字。数值或缺输入不满足不得用worker自判ACCEPT放行资金。




# T386 Stage D 第二档luna xhigh第2次：真实交易绑定+遗漏合同闭环
ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t386-staged-luna-r2-20261016T064719Z/evidence-20261016T064719Z
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t386-staged-luna-r2-20261016T064719Z
AMD_ROOT=/data2/liq-g2-staged-luna-r2-20261016T064719Z
CONTROLLER=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t386-staged-luna-r2-20261016T064719Z

这是签发代码增量作者修复，不是独审；0真实key/0真实签名或外网提交/0部署。只synthetic key+loopbackTLS+UDS测试。阶梯v3第二档第2次，前T369(69406)部分实现，未完成已批合同与交易字段绑定；再次不达标交一级sonnet，不自动第三次。禁止转派子代理。必须实际修改/测试，不能只计划。先读主repo绝对路径 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/specs/T369-G2-STAGED-CODE-LUNA-XHIGH-20261016T052954Z.md(含完整T366与A1–A5)，新WT可能没有后续报告，根结论绝对路径 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t385-staged-v6-intake-20261016T064600Z/ROOT-T385.json。

冻结基线：AMD /data2/liq-g2-staged-luna-20261016T052954Z/candidate-v6/worktree，Mac /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-stage-d-luna-20261016T052954Z/evidence-20261016T052954Z/candidate-v6/worktree；根540/540SHA0差。新D模块g2_stage_d.rs SHA1379855d9eadcde56be1b928fa8c5e7520f6ab139cc8537a3fa54a056062ccff；已审g2_stage_a_runtime.rs SHA6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14保持逐字；Cargo.lock ba1c1886ff26cbe40c5ffc26a900f516f043e49ff86f3e4427f992610d9df631离线不下载。保留S原MANIFEST375269127eabe1d84d7c1aeeec705853d8ce0b8900dc721809cb892fb7852482与ABI overlay历史，不从v31c复制在途源码。原D早期candidate/v5/v6均只读，增量到新ROOT。

必须首先闭合F0交易编码与绑定：
- :1444–1451 resident test是sign(ASCII core_candidate_sha256)得到64字节ECDSA签名，直接作为signed_payload eth_sendRawTransaction。这个不是Ethereum交易。原1000p50.854/p991.314ms仅签名片段+本地I/O/TLS组件，不算真实candidate→typedtx提交耗时，不抹原数据。
- :505 prepare_after_sign接受任意Vec<u8>，没解析交易字段/恢复EOA，再persist intent+submit。必须收成私有字段的VerifiedSignedTx（或等价不可伪造的类型），只有对完整EIP1559/type2原始交易成功解码/恢复EOA且逐字段与最终候选/令牌一致才能构造。禁止调用方传任意bytes绕候选。至少核chain4663/nonce/to真实executor/value0/calldata/gasLimit/maxFee/maxPriority/accessList；hash=最终完整wire的Keccak。route/amount/minProfit/maxBlock从calldata与候选绑定一致，费用帽不变。
- 复用冻结S已有审过的签名/EOA恢复和现成Ethereum编码部件；若已有签名前原语仅ECDSA，不谎称已审过交易编码：可新增最小typed-transaction编码与解码校验于D独立模块，显式列为新增A类审查面，不能改既审原语源码或偷跨到v31c。真实合约runtime adc63869 与executeArbN ABI仅需golden真实已验calldata+synthetickey离线签名；不部署、不拿真钱私钥。
- 至少一个Ethereum兼容独立现成解码器/库离线恢复EOA+字段对照golden，复用现成依赖不下载。签名字节/原始tx/HTTP完整body不可落盘，即使synthetic也只留SHA/长度/公开字段，独立校验在内存。正常路径+篡改to/value/chain/nonce/calldata/fee/签名各应在意图或提交前失败，证明submit_count=0与key闸顺序。

第二优先：把已批而缺失的失败矩阵落实于同一真实runner API（不能只测试同义助手）：
1 A1 mock idle-close→按同主机hostledger计一次重建/预算与退避/不重发旧tx；默认off保温不变。冷连TLS握手测单列，实际官方idle UNKNOWN，不联网。应用读写超时有界（synthetic config数值测试；生产timeout未给则unarmed/failclosed，不能自批默认）。partial write/读EOF/慢ACK/坏JSON/过期证书/4xx429/Cloudflare永久停跨重开都实际测试，无任何重试回退。TLS一次application write_all，内核短写不从头重发，真实请求格式完整不是sigblob。
2 全生命周期wallet flock/crosssender ledger：用新ROOT test-only镜像跨进程持锁与二sender冲突，production路径仍固定/home/ubuntu/ohio_research/probe-wallet.lock，不实际拿此锁或读账本。ledger损坏/截断/权限错/nonce重复/并发任务预留、UNKNOWN不得释放nonce预算。生产host submit ledger未有审批路径属外部依赖，继续构造硬拒；用明确test-only schema镜像证明合同，绝不猜生产路径/替换空账本绕帽。
3 恰1fdatasync：实际runner写盘失败、torn intent、fdatasync返回错误、STOP发生在签前/签后/同步后均0submit(或已开始写入则UNKNOWN并绝不重发)，所有intents保全。SIGKILL四切点每点3次（签后同步前/同步后写前/部分写/ACK前等，列清定义），新进程只读恢复 UNKNOWN+不自动重发，跨进程锁自然释放不删除文件。每次新增独占run目录，父supervisor不被子kill误杀，只已知本测试PID。
4 原13?以实际StageD v6 8项+StageA ledger storm1项回归，新失败矩阵每条记录真实原stdout/rc/数据计数。继承7处tempdir自动删未跑的不能直接全suite执行；机械转换只新副本keep/mkdtemp并保留diff，不改旧源。

A3性能重测release常驻>=1000个真实typedtx合成候选，计最终gate→读key→真实type2签名/恢复→1fdatasync→submit_begin p50<=1ms/p99<=2ms，10ms仅硬限；ACK为mock明确标，不是实网。分报fdatasync/热key/不能证冷cache则UNKNOWN(禁drop_caches)。真实key读取不做；key错误/提前读/metadataTOCTOU/fstat原文件验证与零化缓冲错误路径审查，k256内部副本不能无证宣称已清零。若热/冷读取>0.2ms提案报一级，不自行改常驻钥匙。生产盘同步p99/官方RTT仍UNKNOWN，不凭loopback过生产验收。

资源：所有新写AMD/data2，nice10/-j2/单进程<=4GiB/本单新增<=8GiB；仅Mac轻量会话<300MB，禁止在live/Ohio编译/跑agent；0外部连接，strace目标只127.0.0.1/UDS。不要复制/复用旧target写入，CARGO_TARGET_DIR新唯一。测试仅synthetic TLS根/测试key私密文件引用，禁止真实secrets读取。目录/产物只建不删。

整合状态更正：v31b已被T375真链布局阻断，不得因旧ACCEPT标签解除；等待一级原作者v31c新包及预检，本单不动/不复制其在途ROOT。D生产路由/鉴权/hostledger/timeout审批项主代理已向一级询问，未齐保持unarmed，代码合同可完成，勿称这些外部缺失阻碍所有离线测试。
交付只新final candidate+完整diff(对T369v6)+S原语SHA仍同/新接口schema/真实命令stdoutstderrreturncode/source+outputmanifest/REPORT<=60行与A1–A5逐项状态/冻结所需新增配置清单。20min首个真实typedtx功能检查点，40min首轮合同收口，有阻断一次性列，不再堆v10字符串替换生成器。完后非作者A类独审由c2另派，你是作者不能自造independent ACCEPT。
