unattended，直接执行，不询问Proceed。
禁止 rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir 自动清理/覆盖重建/Delete File；产物仅唯一新路径追加，测试mkdtemp/Rustkeep只建不删。禁宽ps/args/cmdline/environ/pgrep-f，仅knownPID安全字段。0真实key/真签发/部署/生产锁账/LIVE/STOP/AGENTS改动/新official及relay feed；禁止节点SSH/agent/~/rh/nitro/生产服务。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负是可接受、甚至预期的结果，不要粉饰。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。


M4-COMPATIBLE-SEED-POPULATION-EXPAND-R1 CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-m4-compatible-population-20261015T024703Z；唯一OUT=CWD/evidence-20261015T024703Z；截止2026-10-15T03:05:03.693248+00:00。agy flash-medium首轮新数据发现任务，不是人口审查第三轮，不改已有脚本/引擎/driver，不重跑泛审。一级02:25：只做M4/G1，不新luna/不做P0/CREATE/早退sender；本任务0RPC/SSH/网络，Mac流式<300MB。
目标：在所有既有公开离线原件中找20不同真实套利块、标准前缀+与当前冻结引擎实际兼容的seed/同两池，而非再重复6候选结论。不要假造兼容/全链上限；不足按实际coverage输出。先落脚本与候选表再扩来源。
根实际新采5块完整full block/arb receipt/parent header在 /Volumes/My Passport/Local-Migrations/codex-t2/c2liq/root-m4-stage1-historygate-20261015T024323Z/remote-capture，真实18raw及source/meta/result，raw4/7/10/13/16是对应81711493/81714821/81718038/81718214/81718894块，之后1receipt/2parent。前一次strict-sync false停2call原件另root-m4-stage1-capture-20261015T024147Z，不当采齐。
已证关键瓶颈：81711493 idx1只有idx0内部0x6a，无standard trigger，不合格；其他4块有标准prefix但自定义packed calldata，word0 3个为360442462895740210112729995356251837703047762880860949749539262759194336333、另一为大地址，不是WETH金额，冻结CLI calldata_word0+registry_amount.as_u64门会拒绝，不能改原tx.input凑种子。6同池归因覆盖仅主case1有效，不能把种子金额源当利润引用强行放行。
冻结引擎=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-m4-g1-standard-tx20-20261014T170437Z/ops/c2/liq/m4_g1_amd20_admission_r2_20261015T003951Z/source/rh_preexec/src/bin/m4_g1_trigger_prefix.rs；binary b5e5b6ad...实际release已验证，单作者luna旧UUID不动。当前模型两池V3=0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca，V2=0x8803c117ccae7b5146297876c2a25df135141c4d；WETH0x0bd7d308f8e1639fab988df18a8011f41eacad73，token1=0x5fc5360d0400a0fd4f2af552add042d716f1d168，V3fee100/V2fee30bps。
主要发现路径：全量流式txmeta_cw.jsonl.gz逐条直接计算与这两池相关transfers，而非只信attribution.incumbents；列所有同池contact、完整双向token净流、同tx闭环/不闭环/多腿/聚合器未知，不把venuecombo当ABI标准。与已有attribution、native40 receipt、registry、logs cache交叉，列新增未归因候选及coverage漏斗/同N去重。根已核5个输入SHA见上轮candidate_inventory.metadata，源目录 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/census/p3_seg1/raw。
可扩现有本地公开cache：只用census已知dir的rg --files/source manifests定位相关p3_seg*、reports的原件，不全盘find、不读secrets、不执行历史脚本(可能联网/删除)。任何压缩大文件逐行，无法流式的大JSON只读<=20MB，禁止吃Mac内存。输入不存在UNKNOWN。需要新RPC的候选只列plan不发；不下载/安装。
交两个独立表：（1）current冻结CLI兼容：具备真实input可解析word0金额+真实同池route/seed证据+标准trigger已知或待证；（2）真实同池但packed calldataseed不兼容/其他池，需要的数据适配界面证据，不改Rust。可从真实receipt V3 token_in transfer推导WETH种子，但必须标ENGINE_ADAPTER_REQUIRED，不能据此把原始input改写/把receipt毛利当quote输入。完整给blockN/hash/arbtx/index/trigger原件或UNKNOWN、sourcepath+row+SHA、payload金额语义与币种、已有raw/缺件。
若无法找到足20当前兼容块，给能直接改变闸门的最小范围方案：现有4块receipt-bound seed适配需要的明确接口/不变rawhash/历史金额与fee证明；或其他真实V3→V2池参数化需要的人口/metadata清单。只交设计差异和数据，待root/一级处理单作者与额度，不自行变更scope或用相邻非arb块凑数。不以“只有6已归因”断言全链上限。
预算新快照=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/M4-FAMILY-FIXTURE-ACCOUNTING-SNAPSHOT-20261015T0243Z.json：charge289calls/67995569B，余191calls/200439887B；本任务新增0，不用旧211。G1 1/20，只首事件1.612784ms，不给p50或总PASS。
交<=30行报告、候选/排除表、完整source manifest、实际脚本stdout/stderr/exit、低impact反例验证；不把dict字段常量当动态检测。无需写纯镜像tests，至少缺字段与同N去重/非闭环/packedword0非法金额拒例有真实执行。
