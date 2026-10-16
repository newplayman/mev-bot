# T308 阶段C最终ARM包+ABI窄修定向非作者high审，0新RPC
禁止rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir自动清理/Delete File/os.replace覆盖目标/Path.replace覆盖/覆盖重建；所有产物新唯一OUT追加，临时目录mkdtemp或Rust keep/into_path只建不删。禁宽ps/args/cmdline/environ/凭据搜索转写，仅已知PID安全字段；禁secrets/生产key/真实签发/部署/LIVE/STOP/生产锁/账本/服务/节点~/rh/AGENTS。AMD仅/data2 nice10/≤4GiB/-j2，0新RPC/0外部或9642/官方feed连接；测试仅loopback/UDS，socket默认拒。单一模型前台交付，不派后台Task/Agent/子模型，不只计划，不请求再确认；modelgemini-3.8-flash原生efforthigh，档1第1次。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。


本单非作者架构无关补充审，不是生产作者。agy2 flash high第一档，T303审后新增交付的定向补审，不是对原审失败伪清零。禁止改候选/编译ARM/下载依赖/登录实盘机/连接真实9642/发新RPC/部署。AMD已知ROOT只读；如需局部测试用新/data2审查ROOT、合成key、socket默认拒非loopback/UDS，不补跑完整660s。
原T303 agy高90313已交审查：本地 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-stagec-live-source-review-20261015T234246Z/evidence-20261015T234246Z/review.json SHA3a6583e566b466576989b8eae7bad2b765f5ead5d6f24b0e004197442f9847a2。架构无关source/原660s loopback部分PASS，补充ABI同步重测PENDING且旧start pgrep-af阻部署。本单只消除这两缺口并覆盖新永久停rc4、flag拒启和新脚本；旧原件保留。
候选AMD /data2/liq-g2-stagec-live-20261015T220500Z，最新根manifest已读44d48ff5eac3ae8b3f44650bf0c016eab156f4e13af09945535766a0ceb1afa5/1560项（如作者后续更新，冻结实际值别冒同SHA）。**唯一部署包** deliver/g2-live-shadow-pkg-aarch64-20261016T001000Z；旧2355Z包已作废不得部署。
期望SHA256SUMS6cd005f318f03a2cf9a35b261c1bc19bb37338400dd7149ac0fbdd4174eef4cd；bin b2916fcad7dfc1682adf6da9b9f496cd4a330b038596953728538ce43e87e74f；start8f060ce1abe55598208ef28d8088570e5371d680dea253c58fda68427f9410d0；stop70c53c85fab2f4b53f2d3c7e02731f3877591f36634d994196ed8b686846b7a3；conf f9829f3917296540db92548e9fbf24fb65e48eddedaf21bb9065c6a7f5dd6f18；fee5595032fe63830f9b976f82cc8f074e874984e06904c698d02162063b437dd65；checklist ed054b24d8fee0055b67c111bcaa9347826aa5738ac31bb10c3558b62849e036。
一级已批准runtime354一行i8→std::ffi::c_char，newSHA6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14，旧4318178e备份out/g2_stage_a_runtime.rs.PRE-c_char-4318178e。两侧181源SHA同据out/SRC-SHA256-AMD-after-cchar.txt和Mac SRC-SHA256-on-Mac.txt；找实际文件路径，禁止为复核读Mac秘密/大构建缓存。x86重建c8e1acecfa63c0404d7f58b80d3e6d1ee59934f323a9cfff1cb7c00ef96fa951，与ARM同源但不同工具链(rustc1.93/1.98,abort/unwind)风险记录，不冒跨架构已执行。

必核：
A. manifest/SHA256SUMS全校验；最终包ELF=ARM aarch64静态、无动态解释器，不是x86。base3源/lock/lib对T303 pins与新c10ed548bin(779-780 rc4逻辑)核增量；runtime只一行差，签名/意图/额度其他逻辑0改。新审产物manifest不可拿旧a8/75结论套44。
B. 先grep最终脚本/新diff删除/覆写重建/自动清理/宽ps/pgrep/cmdline/env值打印/签名字节日志。作者修复只按已知PID安全comm字段、ss不带-p；stop script原/proc cmdline已移除。shellsyntax核真输出。不要因为脚本列字符串禁令注释误当真实调用，保留file:line证据。
C. start/stop端到端分支审：唯一0700根、run锁、主机共享连接账本flock（不因新唯一安装目录清账）、9642已建/待建检查都不新增socket；已知PID文件验证不误杀，不把R4存活当占9642；permanent ledger不绕，4xx→binary rc4→wrapper flag持久→第二启rc6，0新connect；无自动重启/服务修改/旗标删除。原语fdatasync约束不变（影子0broadcast），synthetickey无productionfile读取。flag本线不得删除，即使文档误称一级可授权也不执行。
D. AMD同步重测原件：out/TEST-STAGEA-after-cchar.txt 14/14、TEST-LIVE-after-cchar.txt13/13、TEST-LIVE-unit.txt62/62；按同newsource/c8binary绑定并核原command/stdout/exit（未有独立rc不编造）。w/smoke-cchar60s 460事件/2dirtywouldsend/control0/0submit；strace仅UDS/127.0.0.1。新t8/t9/t10实际目录从作者REPORT找：t8缺目录2/权限2/重复实例3/STOP；t9 403→4+flag→再启6且连接数不增；t10 knownpid活→4拒启且只comm=sleep。若要复现只新OUT+loopback/UDS，禁止真实网。
E. 清单已统一aarch64/1200MB/nice10，可用≥2GiB/磁盘5GiB是作者建议，非我方擅加用户硬闸；资源不满足则报一级不擅停R4。目标2vCPU/3.8GB，上线前只读CPU/load/9642原件待二级执行。0官方feed，0提交；新批量RPC/健康/冷读/税未知限制沿原审，**原28wouldsend gas100000固定假设，不当真实盈利或20ms通过**。
F. 核CLI --help是否能在env-i下只打印/退出而不打开RPC/WS/读key，以便审过后实盘同ARM首执行只测ABI（可执行代码/分支证据，别登录实盘机）。如不确定明确UNKNOWN，不要求首个真实9642会话才能反过来通过代码审，避免循环。首次目标机真实执行/性能UNKNOWN不是包源码预检失败；分开 PACKAGE_PRELAUNCH_READY（可提交一级审预检并准备首次影子启动）与TARGET_EXECUTED（未发生，仍UNKNOWN）。

交本地 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-stagec-final-package-review-20261016T000457Z/evidence-20261016T000457Z / 远端 /data2/liq-stagec-final-package-review-20261016T000457Z：review.json只对上述增量逐项数与diff/file:line/SHA，REPORT-CN≤60行，完整原check命令stdout/stderr/exit+source/产物SHA清单，不能只计划或结论表。实际派单PID/specSHA独立身份，报告子PID不冒模型。20min检查点，25min内交已核/最小未决；负结论可接受，不新开第三轮全审。审后仍由二级起跑前ESCALATE一级核真实预检原件，本任务不得生产启动。
