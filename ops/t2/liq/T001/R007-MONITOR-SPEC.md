unattended, do not ask Proceed.
你是t2-liq三级agy flash，有边界只读数据监控脚本任务。仅在工作树 /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-r007-monitor 工作，分支liq/r007-monitor。根线协议见ops/t2/PROTOCOL_CN.md、ROLE及INBOX R007。最多5项：
1. 只读核对Mac原T8源PID24301/镜像92879、source heartbeat与真实events/predictions，Ohio C2四PID3684436/3684439/3684453/3684454及L2 PID3666539；SSH只读环境和末条心跳/文件metadata，保存实际raw JSON+UTC+sha。不停止/重启进程。参考HANDOFF_20261009T1204Z.md里C2/L2路径和REPORT-T001-R001-CONTINUE.md；可读它所指父检查JSON确定文件位置。
2. 实现wsNET流量监测快照工具，优先从T8原始日志抽取最近六小时真实清算数、utilization与borrow APR、source observedUTC和age。不够数据就UNKNOWN，不能把预测/模拟计实际清算。核对市场为0xaa586d26 wsNET，不把PONS混入。APR利息单位和utilization须来源明确。禁止RPC/feed、禁止新增付费或访问token。若现有日志不够则报告缺口，不造数据。
3. 当前执行一次真实快照，保存小尺寸输出（不复制大文件），提供原始来源paths与SHA。增加每六小时快照能力（有界watch/明确截止，后续启动前交二级；本任务只执行一次，不私自挂长进程）。
4. 针对字段缺失/坏行/市场隔离/窗口边界测试，输出原文。
5. 提交自己的分支，≤40行中文报告在ops/t2/liq/T001/r007-monitor-REPORT.md，列SHA/git status/实际命令输出/数据快照/UNKNOWN，注明报告仅只读健康而非C2最终PASS。L1优先，L2只核健康，无重启。
安全：不读取真实私钥/token/助记词、只引用ssh -i ~/.ssh/aws-rh.pem；不碰~/rh，不真实交易/钱包/资金/P4/feed/路由；不删除任何文件、目录、分支，禁止rm-rf/reset/forcepush。文件修改原位写，无Delete File。tmp/cache仅外置TMPDIR。SSH仅ubuntu@3.18.104.246只读；不登录18.191.158.48。不得改共享主树，不宣称假输出通过。
