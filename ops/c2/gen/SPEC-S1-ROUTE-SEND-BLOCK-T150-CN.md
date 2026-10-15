unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建，产物只追加到新路径；临时仅mkdtemp外置，不自动删除/覆盖旧证据。前台执行，不后台。
T150一级02:09Z裁A真实资金代码例外：仅复用原codex gpt-6-luna high /root/s1_live_observer_fresh_gate，不新Codex会话。只写码+离线测试，不读真实key、不签名广播、不SSH/联网/新RPC/生产启停。RH第一，本线1槽，实际派发起10min硬限。
WT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-atomic-fresh-code-i8qa1fb3/worktree
OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-route-send-block-move-g4hg66rz；TMPDIR/PYTHONPYCACHEPREFIX指定OUT新目录，所有新产物只OUT，不删旧账/pycache/test。允许源码改仅tools/base_liq/sender/sender.py；源码diff必须仅+1/-1，别改任何其他源码/阈值/参数/状态/RPC。不得改他人branch，不reset/清理。
BASE HEAD56d57dd9f7d87fcd6e8bcde264033da71c6eead3 / sender SHAb158e9f0e282a3bfd9ecc07b2ed72ebf6b3c1f9cc4bfc8beaca551f61690bef4，先确认HEAD/status与SHA，异常停。
唯一改动：把当前3379 send_block = int(self.cache.get("block_number",signal_block)) 前移至3365路由if self.s1_live之前，删除原位置；+1/-1，不改变赋值表达式/取值来源，后续独立头/fee/祖先/年龄/STOP/余额/费用闸全部保持。
根真实原AST反例 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-send-block-root-repro-o_0arxoc/REPRO.json/EXTRACTED.py。局部gate真实SenderError<-UnboundLocalError，route/RPC/sign/send0，不是full_submit。新增回归脚本写OUT(不改repo测试)从新源码真实AST/方法复现控制flow，展示缓存正常route进入、取值blocktag正确，signal fallback同原语义、route异常仍拒，所有network/key/sign/send hooks拒。旧源码反例与新源码正例分开，不能以复制手写逻辑作为修复证明。
同一新SHA前台安全回归120(98 sender+22 prelaunch；排除14Anvil/RPC/network tests)，复用你上轮 safe120 runner，先扫描删除/自动清理；若历史测试不符防删，允许只在OUT生成保留式测试副本(机械替换mkdtemp)再跑，不能改生产源码超过2diff行。不跑真正签名/Anvil、不读生产key。
Golden：已有真实F-R1 raw于 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-fr1-real-pool-golden-foreground-nclkpxt3/stdout 及 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-fr1-real-pool-spacing-zo1t0cau/stdout。可同SHA局部函数回放此前真实pool/factory/tickSpacing结果(原block52607740)，若缺输入标UNKNOWN，严禁造raw或新RPC；不称全部LIVE goldenPASS。独立差异核另外交agy，作者回归不叫独立。
交付REPORT-FINAL.md(<=35行)/RESULT-FINAL.json/COMPLETED.json，实际git commit/parent/head/完整senderSHA/gitstatus/source diff全文/+1/-1、测试名与实际stdout/exit、局部fixture判词计算/Golden覆盖未覆盖与raw SHA。完成最后才写COMPLETED.json status ARTIFACT_READY_NOT_ACCEPTED，不预写PASS。
所有网络/密钥/sign/send尝试0，R5不reset/24预算不动；生产crashstate与observer未补，四验未齐/LIVE不放行。本轮不修其他问题，发现只报告。
