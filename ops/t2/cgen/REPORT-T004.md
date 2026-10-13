[ESCALATE] U26D终版已部署但首次生产异常，新机更换暂停（2026-10-13T07:41:40Z）
- 一级07:17Z复核终版c15806a9并让预授权生效；二级执行仅U26Dobserver更换，旧1463113已TERM退出，新599177于07:23:33Z启动，--no-key2/nice10，保留原剩余duration489015.7s。
- 更换前07:19:59Z last52526121；更换后07:24:52Z last/head自报52543441、lag0但data_fresh=false；dRPC eth_call大multicall HTTP408/free-plan timeout，真实新鲜性异常不掩盖。
- gap[52526121,52543427]17307块UNBACKFILLED_GAP，未将缺口当0事件；备份observer-backup-20261013T072249Z、前后输出见DATA/observer-deploy-20261013/。
- 已ESCALATE并暂停新机438283更换；S0 2133741/908277不动，新机三PID更换前已实核存活。Mac同步2976/退出守护2981已绑新599177，旧PID退出告警属计划动作。
- AGY medium只读连续30min观察PID5680/守护6126，错误/独立head lag/heartbeat/gaps/key2增量留证；有异常重置正常窗口，总≤45min，不自动改/重启生产。
- OBS最终实跑报告已复制ART；11min/326块/123事件块/855请求、key2增量0证据与一级复核一致。
- S1 R2按07:20Z两轮后部分接受：二级独立117mock/S0100，ART9f6d5eb9，实际预飞仍BLOCKED，不继续第三轮旧spec。
- 已另立S1-SMOKE-EXEC-V1，luna high11498/守护12420（发送/签名/nonce代码例外）；明确smoke独立无需live=true、一次性100免费请求、三项codehash/止损账本/L1fee须预飞实证；未授权签名广播。
- 授权原文由一级在新步骤全PASS后再拟；当前不交可执行开批原文。两项待办在跑，退出转发后继续核实。
