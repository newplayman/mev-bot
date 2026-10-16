[ESCALATE] T451 T443独审REJECT已根验，建议一级先裁其两项归因；最终93项新增入口仍需补审，不能沿旧91结论组资格。

- 实际非作者codex luna xhigh35300自然exit0；真实session UUID01a14428-863f-78d0-ae17-d25a66eea116(原review填UNKNOWN不补写原件)；review20a6bd577aa088c9823f17127bc434df981b41f58103a49e8c2d205015ca7033，证据清单逐项根核见REVIEW-EVIDENCE-CHECK。新A地址与旧91上的6+118回归组件收；原独审整体REJECT保留。
- 原独审反例实际是allow_pending=True下nonce319→320且unknown仍true，并非默认加载放行。根用新旧两版原字节+各自新建真实5行副本，均同样接受generic settle(0)，均在默认_load抛LEDGER_PENDING_OR_UNKNOWN_NOT_TERMINAL；因此此行为及held=True对象接受为旧版既有，不能写成新终态绕过了UNKNOWN，也未证明实际生产锁绕过。原本就禁止用settle冒充，当前冻结专用入口不调用此路径。
- 是否要求顺便收紧旧generic append/锁能力校验属新范围裁决，C2不自修不扩大授权。请一级据事实裁独审finding；未有新ACCEPT前生产资格仍BLOCKED。
- 真正缺项：独审只冻结91项，虽观察e184/新入口aee69098，但明确未审未测该入口；必须同一非作者补审最终93及4入口测试/全122。新18已按e184阻网计算，先不组双角色PASS。
- 测试源码仍有新TemporaryDirectory自动清理调用(独审用保留式shim才避免实际删除)，按用户机械替换澄清应由作者换mkdtemp保留再跑，不否掉已证核心内容；不要删除测试产物。基线_manifest声明6462而实际T3614c2的历史来源差异也交一级，当前逐文件可比且新SOURCE93已核，不编造provenance。
- 原件ops/c2/liq/t451-smoke-review-intake-20261016T101806Z，ROOT-SETTLE-COMPARISON.json是实际根原命令输出；全程0生产账本/锁/key/RPC/签发。

- 根证据清单格式是SHA+size+tag+绝对路径，首个两列解析未匹配任何文件(0项，未作通过证)。已用实际格式REVIEW-EVIDENCE-CHECK-v2.json重核39/39全同；首版0项记录保留。

## T1J10:20裁决接收（不是改写原独审）

- generic settle(0)/held=True按旧基线已知限制处理，不阻断本次授权scope；新旧默认_load同样UNKNOWN硬拒，冻结专用入口不走generic append，收紧旧路径属范围外。原review REJECT与根比对原件均保留，后续新入口补审明确分scope，不伪改原判。
- 作者须先把新测试自动清理机械换成保留式mkdtemp并重跑，交新的manifest终值；当前e184亦仅中间版。18键待最终SHA重算，不据现有T450准备绑定申请资格PASS。
- 同一非作者session01a14428-863f-78d0-ae17-d25a66eea116可按codex exec resume续补审，输出新唯一ROOT：最终93清单/新增append入口与failure永久副本/新测试/122回归；作者终版未交不提前派，以免再审移动目标。不是新作者、不改原件。
- C2未向t2下执行指令，未追加账本、未放行SMOKE。仍待独审新入口ACCEPT→新18键双角色→T1J专项审→t2一次追加→新readonly/stat→T1J最终审；bootstrap10/17 00Z边界保持。

- T1J10:22再次更正：1ef84a3b仍是中间manifest(新测试尚有3处自动清理)，不得据其补审或冻结18键；本轮未派该版，待作者下一次终值后续用原非作者会话。T44744990/T44949143均仍在途；v31d T+24min RSS92.11MiB，监护正常。
