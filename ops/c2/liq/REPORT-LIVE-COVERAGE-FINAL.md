[DONE] C014/C018实时路径离线准备验收：接受已证接线；生产行为、实际捕获与外部数据测试未证

- medium77679已退出；实际提交f56a414228ddab9560fa8bc06dafded5d41546ee/WT clean。二级逐项审8文件28增12删，未改sender/signer/nonce；源基准ada0d904。
- 原tri日志E0432/E0425与ada源码types无HookFeeC018AtState导出吻合，属于真实代码缺陷；修复types导出、pipeline crate/生命周期及Config.bootstrap_v2默认字段。原黄金fixture另补齐。
- 发现范围外弱化：arbitrary_precision缺run3即return；二级恢复原断言(仅撤4行)，提交f2bee33aba12f5857b573932ec151060693b243b，未删测试。原“156全部功能通过”不能据此成立。
- 最终源码11/11 SHA与AMD专属stage一致，WT clean；source-sha-check.json含完整值，不仅核短SHA。已交付源码保持独立分支liq/live-coverage-offline-20261013（主分支无完整engine，未混入C038未提交文件）。
- 一级06:16Z/06:42Z与PROTOCOL §5授权算力，不是用户本人授权。执行器8545/26181873闸声明无效，不作为RH闸证据；历史执行前正确闸UNKNOWN。
- 二级当前RH8547闸实测syncing=false/block87343986/headage0.872s通过后，nice10、jobs2、threads2抽样复跑；首次SSH环境cargo不在PATH退出127已留日志，改明确/home/d3/.cargo/bin/cargo后有效复跑。
- 独立命令/退出码见c2-audit-summary-r1.json；5命令全部exit0：quote C01810PASS、tri stock1PASS、pair fee-context1PASS、engine runtime路径1PASS、恢复后arbitrary_precision3PASS，共16PASS。
- run3真实原数据补专属目录，float bit comparison 902 numeric samples/0 mismatches；不是缺文件跳过。root复跑峰RSS765812KiB<4GiB，不在Mac编译，不连feed/签发。
- 原始全量日志与远端SHA核同：quote22PASS；tri11PASS；replay117PASS/2ignored；engine156个test-result记录/1ignored（含原弱化case及其他原有外部数据条件跳过）。原日志没有独立exit码，执行器宣称exit0不当独立证据；root抽样exit码已实证。
- 接受：C018受限hook进入pair prescreen/two-leg与TriContext/graph/size/quote；PoolId/方向/状态块fee-context失配、缺失/错误fail-closed；stock include/exclude离线双轨；CLI参数接线。
- 未证：全真实股票清单加载、完整实时RPC/重连/生产覆盖、V2工厂动态费率、我方捕获份额；原有依赖外部数据的测试未执行情况保留UNKNOWN。TOML仍示例，不声称自动加载。
- 原始证据目录外置c2liq/live-coverage-amd-verify-r2-20261013；二级修正/抽样/11SHA证据外置c2liq/live-coverage-c2-final-20261013。原弱化提交保留审计，不直接把f56a单独部署。
- 完成本机自有截止78192已确认脚本身份后停止；无残留cargo/rustc(核07:40Z)。无生产变更/真钱放行。
- 下一项C030B-C038只读离线兼容核：agy medium14078/守护14587/14596、08:30Z截止；不第三轮consumer返修、不改资金路径。
