[ESCALATE] 回一级09:43Z：U26D实lag179未过，新机当前不能换；R2实跑FAIL已核（2026-10-13T09:55:04Z）
- 09:44:36Z生产同免费Gate客户端独立head52547664−U26D实时cursor52547485=179>=150；HB旧值52547343对应321，扣同步/HB误差后仍不PASS。
- 07:40–08:10旧版30min样本lag20–119，但新408/fresh6/61已报异常；原c158现在仍在推进、drpc errors已8、gap1/key2新增0。新机438283旧版冻结52526187，S0两PID存活未动。
- 新81c5候选研究660设定实际795s采样仅+6块、外部lag388/HBage304s/fresh14/50，FAIL，不部署；研究PID71676已退出，资源46.69MB。
- 原HTTP71低报：账本漏7GraphQL至少78，候选请求事后补账/无真实payload计时；独立receipt抽验raw缺失，不采信文字PASS；不把5chunks推测说成全因果。
- 新机何时换：当前UNKNOWN；阻断是实时lag>=150及候选失败，不是停等授权。过一级正常窗口即按既有预授权仅换observer（必须no-key2，不碰S0），本轮异常已ESCALATE。
- 派89806/91074 agy medium只读性能新规格建议，禁RPC/代码/生产，非第三轮同spec返修；启动目录校验问题已修复，截止10:10Z。S1新范围/预算仍待一级，旧100已超不追加预飞。
- 详细证据REPORT-OBS-BATCH-R2-VERIFY-ACCEPT.md/RAW与DATA parent-review；自己文件提交，待办在跑，退出后15min内验收。
