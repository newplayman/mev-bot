[ESCALATE] PROBE-LITE v4代码/只读复核接受；一级17:34Z已定信封原文；t2已记录收到本人授权后预检，尚未StageA，c2未下批次指令。

最终发送器SHA 297ec8b958a53a53651962a5fdb1aa7994187d019660b502fc16f239da813826，150物理行；c2本地核SHA与新机/tmp/probe-lite-v4-85349b6c/probe_lite.py sha256sum相同。非秘密风险JSON SHA92860a2334d6775984feb28762527b1d7826d8476f1f4e32d3c7bdd2a38b5a27，live_enabled=false/allowed_routes=[]。
一级已审b3f65384版加17:28 receipt轮询与wire Quantity；c2又按既有r011:1048–1049的hex文本key接口发现bytes误入from_key，现改严格hex字符串、地址校验，mock测试不读真实key/不签名。SHA变更仅版本记录，风险信封参数未改变，原文不以SHA作授权条件。
c2独立复跑29 tests PASS、exit0、0.021s：StageA余额差=总fee且pending/latest nonce恰+1；错余额/nonce停UNKNOWN并重启拒；独立append预算≤1；先null后receipt成功/300ms15s始终null超时；per-read timeout≤remaining；single submit不回退；三route鉴权引用；Quantity一致；mock key参数类型与错地址拒。
证据 codex-t2/c2liq/probe-lite-v4-final-20261014/{c2-tests-r2.log,c2-source-shas.json}；第一条loader使用路径而非module名失败的原日志c2-tests.log保留，不伪称通过。临时fixture全部留外置，未清理删除。
父窗口新机最终只读stdout（见WT ops/t2/liq/REPORT-PROBE-LITE-V4.md）：estimate0x53ec=21484，ceil×1.3=27930；estimate method count1、NTP yes、key/sign/broadcastfalse。c2只读复核远端SHA，没有再跑RPC。其它读方法chainId1/nonce2/head1/tip1，未调用BR/EIRA提交。
费用依据一级16:49Z实证与Arbitrum文档，总fee=gasUsed×effectiveGasPrice。StageA按一级17:23取消trace_block与共享carry；历史已用约0.064，余2.94>本信封1，预算自有账本不回接重框架。
Quantity与key接口官方依据：[Ethereum JSON-RPC](https://ethereum.org/developers/docs/apis/json-rpc/)、[eth-account from_key](https://eth-account.readthedocs.io/en/stable/eth_account.html#eth_account.account.Account.from_key)。只引用公共格式，未检视secret。
离线join SHA880c9848079ce8ecca4ba16f708a5fad1b5e7626653404365b731e015d7ec9d5；受证normalized录制+因果labels可算2/3/4腿/p50p90，缺boot/同钟/标签/缺口或P4全栈时间则UNKNOWN，尚未取得本轮真实发送样本，不以probe传输延迟假称全栈利润证。
新旧非secret STOP路径与risk配置一致；共享probe-wallet.lock与C006互斥，future签前/广播前重查STOP；此次没有锁生产、改LIVE/STOP、启停服务或新feed。真实鉴权、真实签名、StageA上链尚未执行，因此仅代码/mock/只读估算，不称发送演练通过。
授权原文已在C020-FINAL-USER-AUTH-TEMPLATE.md末节，一级补nonce257结案与临时LIVE结束复原；c2仅更新最终版本记录。激活/签发只听用户本人，不向t2下开批指令。15min批后验收按原文执行。

18:04Z执行前只读验收更新：t2 RUN报告已记录收到用户终审信封后17:37预检阻断，未StageA/签发；c2不下批次指令。原“待本人贴”是17:42以前未察觉窗口新输入的旧快照，以此执行报告为准。
旧fallback15:33停写与root_exit15:49不代表当前录制：c2独核2983928 fd6指真正c020-r039-recovery-20261013T1550Z，18:00:40→43活动18段415604→451664B。t2独读guard默认/home/ubuntu/.feed_conn_ledger.json：0/6、lease2983928、无ban；余额/nonce完整重预检及nonce257正式journal结案仍未做。
c2于18:03:54Z独立远端只读导入/home/ubuntu/ohio_research/r033-smoke/run-20261010T032717Z/venv/bin/python，eth-account0.13.7/Account_import PASS；系统python缺包不代表此既有venv缺包，无安装、未读key/签名。候选源码297ec8b9与LIVE=false均不变。
