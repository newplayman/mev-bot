[DONE] C071 HOOK-M2-S3首轮原始读取部分验收；质量1后同档第二次修正
UTC 2026-10-16T05:12:42Z。执行器第一档agy2 gemini-3.8-flash/high第1次34008退出。首轮166response raw SHA全部核符，无PENDING；20storage/extsload原文相等、5个excluded条目production_eligible=false可保留；不是布局语义/生产就绪全通过。

已证数字：3/5池取得非零bitmap与tick liquidityGross；hook2=350837371457998、hook3=1109369973955122、hook5=40182678928414232885。hook1/4探测tick liquidityGross=0，不能冒充非平凡5/5。
确定质量缺陷计第1次：
- 报告硬写“hook1 word=-654”但JSON实际-4；hook2/3/5 tick gross分别硬写23e18/3.9e18/6.3e18，与原件明显不符，未采信判词。
- 客户端健康缓存30s、全部Exception(包括chain/HTTP)进可重试BAD、deadline=now+86400滚动，违背固定窗口与旧硬停止闸。任务已退出，无继续后台；本轮观察无HTTP/chain错误，不伪称已发生节点损害。
- getStorageAt与extsload读取相同槽的相等不足以独立证明slot6语义；手写布局JSON与GitHub main URL不构成钉SHA的源码证明。StateView缺口可标UNKNOWN，不能宣称链上不存在。
- 固定anchor0x559c385沿用R2且未留header UTC/hash，代码身份只锚定旧tag，不是当前latest；原始f4字节搜索亦不能证明DELEGATECALL。此类结论剔除。
- “本单未交易”可记事实，不能写未知策略收益=0；M1 254.66/day只是已测部分全赢点值，不是全量确定界。

已派同档第2次agy2 flash/high accept-edits：worker53534/launcher53529/guard53879，20min至05:32:42Z，原WT hookm2-layout，新增S3/r2不改原件。spec要求继承已审client护栏、固定本轮10:55:06Z、完整request fsync/参数留证、复用旧166raw、不重发已证布局读取；仅允许新鲜健康与Top5当前代码有限请求，继续单网<=1rps。
补证优先本地钉SHA的Pool/StateLibrary/Slot0源码+身份链已证/未知，以及已有raw的TickMath/bitmap→初始化tick语义自洽。无独立依据则报告候选布局PARTIAL，不用相等冒全证。S2r2仍纯离线，当前依赖读取不并发访问节点。
证据：ACCEPT_S3/的原代码/结果/layout与C2_AUDIT，完整原件AMD S3/。新spec SHAbff99a9893d78fb5ca52307761e3b98634f506cc2ed269e3aaee36010b794478。
第4项设计仍后置；同任务再质量失败按v3升luna/xhigh，不直接sonnet。每次交付区分$/天容量与实得收益，UNKNOWN保留。
