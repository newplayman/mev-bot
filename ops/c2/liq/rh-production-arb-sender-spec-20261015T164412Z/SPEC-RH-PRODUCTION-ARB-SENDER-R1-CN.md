# RH 慢线生产套利 sender R1 审查稿

禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir自动清理/覆盖重建/Delete File；仅向新唯一OUT追加，临时目录mkdtemp只建不删。禁宽ps/args/cmdline/environ/pgrep-f；禁止读取密钥内容、生产锁账/STOP/LIVE写入、生产服务与节点~/rh。代码任务0 RPC/SSH/网络/真实签名/广播/部署；测试子进程socket阻断。不可改AGENTS。结论/数字必须由实测输出生成，负结果可接受，不硬编码PASS。

写码通道选择：第二条——由一级审本spec及写码原文后转用户本人在t2-liq贴，t2-liq在新唯一目录写码+离线测试；本线不向t2下指令，不另派luna作者。选择理由：生产sender需复用同一已部署包、身份资格与持久账本；R8真实缺arb stage支持，必须先明确接口边界，不能冒充原组件已具备此能力。本文件不授权执行。

范围：仅slack≥2的EXEC registry 9条来源明确的闭环WETH路线；第一笔实盘须冒烟已上链收尾、实盘机真实只读would-send>0、sender四验、用户t2原文全部齐。慢线“存活≥2块”不是允许拿两块前模拟发交易：签前仍用当前/前一块N，严格300ms/250ms门槛。

交付：production_arb_sender.py及所有新增业务适配合计物理行≤300（含空行/注释、不压行规避）；tests单列，禁止把业务分支藏进测试/生成器/新依赖逃过行数。CLI/资产核验/账本适配均计入。依赖一律按DEPENDENCY-PINS.json核SHA，原目录只读引用、不复制改写。业务代码只封装候选入站/校验/交易构造/既有签发/结算，不做路径搜索、revm、debug_traceCall或新状态模拟。

输入schema v1：route_id（绑定完整原txhash/规范腿序摘要）、registry_sha256、amount_in_wei、quote_N/hash/baseFee/stateHash、触发真实tx或BLOCK_TRIGGER、来源/序号/UTC及同boot mono接收时钟、observed_profitable_first_N及当前N/slack证据、自己身份模拟gross_wei、模拟calldata完整解码与SHA、逐请求/响应路径+全SHA、借款容量、逐跳身份与资产快照。producer任意布尔would_send/EXEC/slack不构成证据；sender独立验证原件和registry。任一缺失/跨epoch/缺币/错id/null→SKIP或UNKNOWN并按R2停止语义处理。历史模板只供构造，不是当前盈利证明。

registry：仅ROOT-T214部分接受的真实9条；通过R3后按该原始9条生成规范ABI/池身份静态清单，保留原始缓存3全文件+107raw来源SHA。完整decode executeArbN，逐跳核venue/pool/token0/1/decimals/direction/fee/factory/PoolKey/hook与runtime身份，连续首尾闭环WETH，腿数2–4，Morpho固定。金额可由实时候选给出但贷款容量与模拟须对应此金额。当前池/代币身份不全则该路线NOT_READY，9是范围上限而非允许补造9条都准入。

构造与验收顺序：
1. 先静态核源/依赖/配置/registry/资格/用户窗口，同SHA；readonly与live为同一CLI，允许差异只mode和临时→正式ledger/lock，key参数可存在但readonly绝不读取；live默认关。
2. 唯一已部署目标0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe；chain4663/EOA0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A、runtime全SHA adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4、owner/PM/pendingOwner/paused/locked逐项现核。EOA value0，Morpho0x9D53d5E3bd5E8d4Cbfa6DB1ca238AEA02E651010，WETH0x0bd7d308f8e1639fab988df18a8011f41eacad73。
3. 复用R8 WalletLock、BootstrapProof、原账本哈希链、head_gate(phase=arb)、安全Signer与官方submit；当前UTC日proof承接累计和nonce，未知/旧未决禁止；不新建空账或伪装stage。live持同一probe-wallet.lock inode LOCK_EX|LOCK_NB直到canonical逐资产结算；readonly仅隔离测试锁账且不获取生产锁。
4. 独立核当前报价原件、逐跳身份/额度和strict arb新鲜度。候选模拟的from/to/amount/route与最终签发逐字段一致；deadline/maxBlock/minOut等动态字段改变导致模拟SHA不同，必须由影子提供最终精确字节的有效模拟原件，sender不得无视差异或自行补模拟。
5. 当前estimateGas包含L1，gasLimit=ceil(estimate×13/10)。报价块baseFee记bN，签前最新baseFee记bS；maxFee=min(准备maxFee,3×bS)，要求≥bS且≤3×bS，priority0；C=gasLimit×maxFee。minProfit=max(gasLimit×3×bN+2e13,C+2e13)。精确gross必须≥此值。不得削gas或把gasUsedForL1重复计费。改变minProfit后需保证最终calldata的estimate与模拟原件对应；输入不足则给出缺口，不靠循环猜数掩盖。
6. 所有闸PASS后在同锁内原子reserve，先落签前proof/意图再调用已审signer及单路官方submit一次。signed raw bytes仅内存，不写日志/异常/测试报告。HTTP403/429/其他4xx/拒绝/未知立即停止，无重试/替换/路由回退；不会调用其他发送端。
7. 回执null每300ms查询，最多15s；canonical至少15块，用同包已审等待组件界限（canonical确认另有有限时间/次数）；预算耗尽或重组即UNKNOWN停止。不能将已确定revert与缺证混同；任何异常保留未结预留，仅只读追账。
8. 核tx身份/chain/to/from/nonce/data、canonical、nonce恰+1、实费gasUsed×effectiveGasPrice、原生余额/WETH及全部中间币/合约存量/EOA/债务/allowance变化；ETH+WETH按原子单位合并计算净收益，不能强令成功套利余额差仅等于gas或把借入本金算收益。其他币非零敞口/费用/token税未知→UNKNOWN，不用USD将其冲抵。settle以实费替代预留，未知保留，任一净亏停止。

首要接口阻断（需一级审前裁，禁止执行器擅改依赖）：native_wei.py:166–167对reserve stage=arb拿不到cap，:196–197 evaluate明确ARB_STAGE_NOT_AUTHORIZED_IN_THIS_COMPONENT。仅用_same_SHA原组件不能落可回读的arb reservation；把stage谎报create/smoke、monkeypatch/subclass绕闸、另起不继承旧账的平行账都禁止。建议由一级批准最窄原作者扩展这两处：arb无新增固定单笔帽，仅沿用R2日/累计/余额最紧约束，且stage=arb如实入账，其他代码/常量/历史行为逐字不改；这会产生新的native_wei SHA，须单独非作者high审及重冻引用，未获此例外则sender保持NOT_READY并列明此阻断。native_ledger_rebuild与r2_sender/head_gate仍同原SHA引用，不重写签名/广播。

四验：一次非作者high（密钥读取及原子移动风险按A项明确覆盖）；实盘EXEC影子真实录制golden（非CREATE15raw/非旧61探针/非合成盈利）；实际发送机同完整manifest同CLI readonly到签名器前的录制+全socket阻断回放，证明key/生产锁/签字节/发送均0；一级终审。当前真实golden待R3实盘采得，缺证诚实PENDING，不阻离线写码但不放行。若最终业务依赖在300行内无法覆盖R2，报告NOT_READY，请一级裁；不删门槛。

离线验收必须真正走完整CLI+coordinator到record-only signer边界（测试key也不签）：正例；错runtime/owner/PM；registry外/错币/错路径/fee/未建模hook；伪producer/缺raw/错SHA/null；slack<2与陈旧/跨boot；baseFee升降/最终费用双边界；estimate未知；并发锁拒绝；跨UTC累计/旧nonce未知/CREATE费继承；budget不足；模拟与最终calldata不等；stop；403/429后零额外提交；回执先null后成功/15s超时/重组/确认14和15边界；逐资产残留或净亏；连续revert9/10和日390e12相等/大于；proof先于signer；正确身份缺资格仍不能建signer。业务LOC/全依赖hash/原始stdout stderr exit/安全扫描/diff/真实与mock分类交全。测试不得用单个flags恒真冒充生产校验。

停止：本单仅代码与离线测试，不运行真实RPC/读取key/生产锁/签名/发送/部署；拒绝或权限问题报告一级，不换作者绕过。交付新唯一目录和root_manifest.json（程序、依赖、配置、registry、规则SHA），原件保持不变。
