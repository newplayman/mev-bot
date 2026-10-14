[ESCALATE] T118 U26D observer 原样活着推进；Base 新鲜源仍 BLOCKED，未盲重启。

时间：2026-10-14T20:22Z。一级19:59允许只读查因/能原样恢复则恢复；原进程599177未退出，恢复并非所需动作。
- PID599177、--no-key2、原源码SHA c32e25e4ad5a36b9077ad431a75455e19ae114cbf8b1eb1ff7acd7808adde0b2 已核；真实fd1/2日志为observer-final-20261013T072249Z.log，旧stderr.log不是本进程。
- 20:00:30→20:03:16：cursor52607308→52607396，88/166.898127s=0.527268块/s；错误/gaps/key2增量0，无当前429暂停。短样本不作全日吞吐证明。
- 20:04:41独立免费链头52609467/链上时间年龄0.169s；与早85s cursor52607396差2071，异时读数仅表明真实落后约2k，不能叫同秒精确lag。
- 20:22:13再核原PID仍有fd、cursor52607939/状态写入年龄0.002s；相对20:03样本推进543/1136.639685s=0.477724块/s；dRPC错误增量1，backoff0/gap1/key2累计401且新增0。
- HB在20:06:19长catchup结束后更新一次，此时20:22年龄954s，HB仍写旧52607473/lag0；cursor缓存头52609524也非当前真头，不借此声称lag1585或0为实时值。
- 源码1491–1503长for/catchup；1569仅外层读头；1583同步追完；1587才写HB。旧版在长追块内无新head/HB，解释心跳停更，原样重启不能修该结构。
- 实际fd日志历史有dRPC大eth_call 408/SSL异常，不能用累计错误推断本短窗一直429；后窗新增1错误需按其时间另解释。
- agy medium98444/guard98442已20:05退出0，OUT u26d-observer-diag-agy-moz5_t3k。接受进程/推进/结构证据；其用缓存头算lag91并称2033是假警，已拒，ROOT-REVIEW-CORRECTION.md留证。
- 已保持599177原样；新机observer209868仍停；S0/S1/908277不动。现两源均无可证LIVE新鲜度，G1⑤/LIVE资格仍BLOCKED。
证据：DATA=/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112；u26d-observer-urgent-92utzf3r/{before,after-fd,source-snippets,head}.stdout、ROOT-URGENT-RECALC.json；u26d-observer-final-readonly-tz1zh619/ROOT-SAFE-SUMMARY.json、ROOT-FOLLOWUP-RECALC.json。
唯一新链上请求是只读真头1次，已计原R5 208→209/300余91，不reset；本次后核0RPC/0key/0签发。下一observer一页设计质量轮已派agy high，RH不占/本线1执行器。
