# T246 S0 角色监视与恢复方案（待一级裁，不执行生产动作）

已证事实：first_sendable_watch.sh 的2=一份s0_pipeline候选/观察名单管线+一份s0_continuous影子签名器，匹配式不含observer。现pipeline3696337在、continuous908277不在。不能因为observer已停就将这条总体期望改1。

建议监视改造（仅Mac守护脚本，约8–15行，先报审不落原脚本）：
1. 分开按脚本身份统计pipeline与continuous，显示 pipeline=1/expected1、continuous=0/expected1；observer独立显示STOPPED_BY_POLICY，不放入这条计数。
2. 健康键改为(pipeline_count,continuous_count)；仅首次缺失或键改变发BLOCKED；状态恢复发一次DONE，避免每30min重复同一“管线=1”。仍保留真实角色缺失状态，不改为健康。
3. first_sendable条件与真实signed原证检查保持；不启动服务、不读取key、不产生签名。先做本地桩0/0、1/0、0/1、1/1与重复状态序列检查，不SSH/RPC。一级接受监视方案后再原位改Mac脚本（保原件），无需改新机服务。

恢复顺序（运行另批，当前不做）：
- 先由一级确认旧continuous是否另有已批准停机决定；目前已检INBOX只见保护908277、不动它，没有“等同observer停跑”的证据。实际退出时刻/原因仍UNKNOWN，需查旧启动日志/STOP元数据，不猜为429或正常7天到期。
- 现持续签名源需要observer新鲜与S0→sender引用链，当前observer按裁停、方案(a)代码尚未过验；单独盲起旧continuous无新鲜输入，也可能重连官方feed并载入key，不能作为无资金研究随意恢复。
- 完成现有方案(a)gen/S0与t2三文件、原B/C验收和真实只读预飞后，形成精确启动命令/输入/STOP/日志/新PID/回滚方案交一级；涉及key/签名仅由t2在本人信封范围执行，新feed/生产启停仍另批。不复用旧PID或移除STOP。

影响：研究pipeline仍有心跳/预算闸，候选扫描可继续；缺少新的continuous_signed/S0签名引用输出，首条本可发送与S1对S0引用资格不能视为齐备。Base LIVE关闭，无新增资金风险。
