[ESCALATE] T208：新scope作者high80492只读8次/240s超时，无source/test/RUN；10:29“不过报一级不自动循环”已遵守，未重派。
既有8dfa/生产gate副本不变，旧试跑批准已用尽；无新SHA可审，observer停，新增0CU/$0。
A（建议）：准二级接手≤30行业务小修，仅_pause_state按native字段做严格读取映射与native计数独立校验；随后固定生产副本三例由一次非作者high实跑。
B：一级指定原作者接手同一scope；不新增功能、不变预算/阈值，仍一次非作者high+三例，过后新包重批。
原证REPORT-T208及DATA/observer-native-pause-adapter-code-_6cq625r/ROOT-INCOMPLETE-T208.json；未作任何第三轮/新启动。
