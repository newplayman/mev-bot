禁止 rm/unlink/shutil.rmtree/os.remove/TempDir自动清理/TemporaryDirectory/os.replace/Delete File/覆盖重建；新产物只追加到新唯一路径，临时目录mkdtemp只建不删。禁止宽ps/args/cmdline/environ/pgrep，仅已知PID安全字段。不读/打印/复制/搜索任何key/token值。不得签名、发送、部署、操作钱包/生产锁、删除STOP、改AGENTS/agy2；0官方feed/8548探测/第三方RPC。仅SSH d3-111-claude使用家庭本机127.0.0.1:8547只读；不得接触Ohio节点进程目录或管理接口。
执行器gpt-6-luna effort xhigh，阶梯v3第二档，规格修正后第1次，不计此前输入缺项为失败：同题两次agy输出仍未满足入口绑定/证据安全，本次不是以资金模拟名义越级。不是非作者独审，是修复作者；不得编造reviewer/PID/命令返回码。
先读当前仓库ops/c2/PROTOCOL_C2_CN.md末节及旧任务spec；上级指令优先。AMD所有新产物/data2新唯一ROOT，nice10，RSS<=4GiB，-j2，新增磁盘<=8GiB；Mac仅轻量会话/文件核，单进程<300MiB。脚本禁止任何未核外连：默认socket阻断，在线仅显式开启、白名单127.0.0.1:8547、禁proxy/redirect；方法只读白名单，响应先限长、错误/空/id不符UNKNOWN不填0。共享pacer必须成功导入/data2/liq-m3-four-gates-20261016T003232Z/rpc_pacer.py claim(task)，缺则拒。健康chain0x1237/syncing=false/headage<=30s，异常暂停每60秒查、连续2正常恢复、>15min终止。首轮真实采集<=128logical/64MiB，call前计数拒超额，单响应<=16MiB，累计包括健康/失败；不自动扩帽。输出保全request/response原字节与SHA、JSONRPC id、方法完整params、UTC/mono、节点与固定块前后canonical哈希。
只可写本任务新WT与AMDROOT，不得写v31b/v31c/D作者ROOT或旧候选。新目录必须独占；所有证据关键写失败立即停止，不能except pass。代码与测试必须真执行；命令stdout/stderr/returncode由真实subprocess记录，不硬编码日志。先20min可验收组件并自然退出，后台采集/编译须真实PID与产物可续核。代码/输入/输出完整manifest，README+REPORT<=60行，数据组件与production准入分开；全局税/收益UNKNOWN不作0。



# T395 POSTHOC 规格修正后第1次：v31c真实候选 + 冻结编码模块离线重建
WT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t395-posthoc-spec-reset-20261016T072041Z
ROOT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t395-posthoc-spec-reset-20261016T072041Z/evidence-20261016T072041Z
AMDROOT=/data2/liq-t395-posthoc-spec-reset-20261016T072041Z
CONTROLLER=/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t395-posthoc-spec-reset-20261016T072041Z
只用当前单模型直接执行，禁止再次codex/agy/agents/子模型转派。20min检查点，40min首个可验收闭环；资金代码不改，不签名、不发送。

## 最高优先新裁（一级T1I07:15+本轮T395）
之前T382两轮缺calldata与上下文是spec缺陷，不计档、不升sonnet；现在第二档codex gpt-6-luna effort xhigh，spec修正后第1次。v3.1c保持冻结照常起跑；验证器不阻起跑。输入必须变成v31c影子自己的would-send/候选原记录，不把任意metadata手改成natural。
先把实际输入字段与重建依赖做逐字段矩阵；cd0（首次REVM模拟minProfit=1）与最终cd（minProfit=gas_cost+margin）不可混。独立离线CLI调用**同一冻结源码g2_calldata编码模块**重建executeArbN，raw calldata SHA256及字节数必须同时等于记录；字段缺/不一致→MISSING_REBUILD_INPUT/CALLDATA_MISMATCH，0 RPC模拟，绝不猜值凑hash。不得修改影子源码/包或生产记录。若确缺最终minProfit/maxBlock/deadline/poolKey/逐腿minOut等先完整列清交二级/一级；可能6h后v31d补unsigned calldata_hex，但当前无权做。
允许把公开unsigned calldata另存新证据；**禁止签名交易全文/密钥/签名落盘**。不是另写一份与冻结源码不等价的编码器；须pin冻结源码SHA，Rust小CLI在新AMDROOT从只读source复制+原Cargo.lock构建release nice10/-j2/<=4GiB，不在live/node编译。完整测试可用真实历史T373输入但只能诊断；模拟/经济结论不得冒作v31c自然事件。

## 冻结输入/代码路径
v31c AMD /data2/liq-g2-stagec-v31-universe-20261016T0324Z/
源码 src-copy/worktree/rh_preexec/src/bin/g2_live_shadow.rs SHA ee406d02336bae0ecd0c7c93200fea5f4613431babee1988e7d850ba380b564e（若后续变，先核out/SHA-v31c-final-src原pin，不读未知新作者改版冒同SHA）。
同crate的g2_calldata.rs、g2_universe.rs、rh_discovery source从该冻结source路径只读定位并逐项pin，禁止改原ROOT。
包 deliver/g2-live-shadow-pkg-aarch64-v31c-20261016T0648Z/SHA256SUMS SHA7692965d1b692a5aab90915ec7334d222ece06f2c563b44df2061f3d8f0a13d0；
layout-v31c/layouts.json a8a59124ed757b9914b0599d6bf6c6c354f9690322bc7cc9b6dc9caf9a25d832。
live新BASE=/home/ubuntu/ohio_research/g31c-20261016T070248Z，当前未起跑。你不能SSH live、不能等不存在runs自动联网！二级起跑后会提供只读冻结记录。先用AMD原始真实v31c回环输出（若只有合成必须明标，不当naturals）与旧真实影子行做字段缺项清单/CLI缺项拒绝；工具可等真实记录到来再执行，不硬要求本轮不可能的真wouldsend成功。
原新任务目标是使真实记录可达，不要以缺raw字段停在计划；直接写独立重建CLI+strict adapter+篡改合同，报告确可重建/不可重建字段。
root已核source：
:362 nodestate记录block/hash/parent/head_ts_s/head_basefee；
:780 discovery记录legs/amount_in/out/gross；
:789 prefix逐腿报价产生outs；:756 leg_specs按pool种类编码poolKey/fee/minOut；
:795 cd0 = minProfit1；
:818最终cd minProfit=gas_cost+margin、deadline=ts+60、maxBlock=block+checked_slack；
:655实际REVM caller从executor slot0读，state=N末但blockenv=N；
:904只记录calldataSHA/bytes/fee等。不能把前一次试算cd0的gas/profit直接证明最终cd可执行。
重建时严格标每输入由何公开记录/冻结代码/config推导，缺逐腿minOut不能用最终out均分，不用网络当前状态替代历史。
v31c nodestate用于状态N末的wouldsend，真实可发送上下文是N+1；与原REVM N末state+N blockenv的quote_reproduction分列。POSTHOC最终以N_POST_BLOCK(Nstate,N+1execution)为主，沿T365同块prefix模式只在真有prefix证据才用N_PREFIX，不逼无意义的prefix字段导致永拒N_POST_BLOCK。

## T382基线可复用组件（只读）
AMD /data2/liq-t382-posthoc-luna-r2-20261016T063512Z
Mac上级WT /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t382-posthoc-luna-r2-20261016T063512Z/
公开证据 evidence-20261016T063512Z/T382-MANIFEST-final-v2.json SHAc76fa5888bf2bc859c7295fbef79299666ad5f96f46762c3428574bc56192642。531项已作者报，二级将根核；元数据外部T378 anchor路径应MANIFEST.json而非T378-MANIFEST.json，保留旧件，新包修引用。
当前入口AMD candidate-source-v10/t382_posthoc_cli_v3.py SHA9345deaa269c95f9c59553fa030c95f969e82a9e61aa288a9631945013b6ae6a；
Mac真实源在WT/candidate-t382-posthoc-luna-r2-20261016T063512Z/同名文件，不在evidence下。其依赖strict binder按导入只读复制到新候选，不能改旧原件。旧T378 strict manifest48be...与T382真实tamper CLI原件可复用。

## 工具合同与验收
1. 输入=v31c源日志原文件SHA/行号/原行SHA+运行source/package/layout/universe/config冻结manifest，外部可信锚明确--source-anchor及SHA；不能同一个candidate文件自报expectedSHA洗白。若v31c尚无新真实行，输出输入契约与字段缺口，不借旧v31同名行当v31c自然事件。
2. 重建CLI调用同一冻结g2_calldata模块；至少真实已知calldata历史向量逐字节roundtrip+mutate每腿关键字段、minProfit、deadline、maxBlock、poolKey、minOut的hash/len翻转；可用固定历史完整输入，按diagnostic分列。缺原字段不可假造negative“有区分度”。
3. 绑定层沿T382 strict bind/真实命令篡改：文件字节/行/行号/source anchor/self-wash拒；新加calldata重建input篡改从BOUND→MISMATCH，基线须可绑定，不接受baseline与所有反例同UNKNOWN来证明有效。
4. 完整绑定后才允许家庭127.0.0.1:8547 eth_simulateV1；按state=N末、execution=N+1正确group blockOverrides，或N−1+同块原prefix真证，canonical before/after。执行from=部署owner经同N storage证，不用synthetic签名EOA冒生产owner；to0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe/runtime adc63869382c378d3d5447e3dd17919e9b4d4e6406a8a23baad47d6ceb96e8d4、value0。
5. execution/binding/economic单列，成功用ArbExecutedN净WETH差/借还款对账，fee=gasUsed×effectiveGasPrice含L1不重复加。未真实发送无receipt effectiveprice时可给固定已绑定price情景成本，必须标simulated非实费，实际净利仍UNKNOWN。全局税与生产准入恒不放行。
6. 修健康闸已是单latestheader/sync/chain，不要求顺序两头不动。限量/pacer/暂停恢复护栏沿首段。当前无可重建自然事件时0新RPC，不为凑成功重放旧T373。
7. root业务R4旧唯一wouldsend后续可作对照，字段不足只列缺，不为它改影子/重启R4。
交付：真实可运行CLI/help、输入字段矩阵MISSING-FIELDS.json、数据flow与冻结来源、至少一份CLI实际原输出/rc与重建测试、完整新manifest/README/REPORT<=60行；若字段足则交真正模拟raw与判定，若不足可收工具组件但自然结论未齐。不抄假success、不写万能框架、不并入影子。仅当前单模型，禁止子模型转派。
