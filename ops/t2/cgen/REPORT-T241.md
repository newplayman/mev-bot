[ESCALATE] T241 首轮独审部分接受拒收证据；已派第二质量轮在已批范围补真实接线

时间：2026-10-15T18:58:44.716229+00:00。T240 agy2非作者53618到600秒被controller按时停自有树（不涉及生产），留下PROBE.py/stdout/PROBE-RESULT、RESULT、SAMPLES与fixed-tests-01，未交REVIEW.md。旧产物原样留存，缺书面不抹掉实质证据。

可接受：非作者固定driver真实25项/0fail/0err/0skip/0网络进程deny，原stdout齐；负向probe实调用schema与candidates。root额外离线复算两个：NaN b_hf issues=0（应拒）；S90→B100无覆盖证明/空events输入仍输出1候选，acquired_at_utc被改为当前墙钟（应拒）。这不等于“空日志必有事件”，问题是没有完整覆盖证明却按完整重放放行。外国feed单独判据在review被写为固定false，未隔离复现，不当独立反例数。

源码接线缺口接受为未实现：gen oracle缓存只有初始化/赋空/append，无消费；receipt drain只有定义未调用；S0无registry/candidates导入/调用，live仍传DEFAULT_PER_POSITION_BUDGET=120；head source未接poll。receipt wrapper物理重试/耐久计数与完整IRM等仍待修与行为验证。25小测通过不能升完整PASS，未合并/未跑新机预飞/未启动生产。

拒收review部分：PROBE.py:251–291把真实oracle与合成token11/22、IRM33、feed1/2拼成“GENUINE_T233”，其3/3UNKNOWN不是3条真实registry入参测试；只可标TEST_SYNTHETIC。报告含抄错行号/硬编码预算数，数值120已用源码常量独立核，不照抄文字。root已从原T233样本真实market raw解5词重派生market_id，核3/3；12条feed原件SHA与解码proxy逐项一致，真实params/feeds入新helper得到3/3UNKNOWN（缺vault/scale仍不准执行），无合成值。证据 /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t241-root-audit-e27gqpar/THREE-RAW-RECHECK.json。此补证范围仅params/feeds，不冒称新LIVE市场准入。

第二质量轮已实际派原批准范围作者 agy2 PID66753，model=gemini-3.8-flash/原生effort=high；retained exec61285、独立双wake82377，1200秒自有树硬停。明确8min落差异/未完成，12min先实跑固定driver，未完必须部分交付。OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t241-quality-r2-code-xvob250l。工作树/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-cgen-scheme-a-t235-x5y55bqu从17c62214f续写，仅同7业务+5测试；4冻结计费/运输/store、t2三文件、原资金闸不改。要求真实gen/S0入口接线、严格身份/快照重放与IRM、原时间保留、NaN/未来拒、receipt真实物理80/h、S0 live4/2、head注入/原paid4s兜底接线；真实原证不足UNKNOWN，不造假。

0生产RPC/付费/key/SSH/新feed/生产启停；t2按本人原文继续，本线不下启用令。修后仅余一次非作者质量复核；再不过按两轮条款报一级裁，不自行第三轮/退旧CPA。本报告升级是拒收事实和修复进度，不新增请批事项。

证据：旧T240 OUT全部原件、controller DEADLINE-STOP.json；root /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/scheme-a-t241-root-audit-e27gqpar/NEGATIVE-RECHECK.json/stdout、THREE-RAW-RECHECK.json；T241作者SPEC/LAUNCH/PID已落。
