[DONE] C030B/C038离线兼容诊断验收：consumer可保留，当前演练接口不兼容，生产合入未通过

- agy medium14078已退出；7/7候选快照SHA独立核同；git status只见二级预置的7个C038只读源修改，执行器未返修/未提交其他变化。
- consumer35项原日志33PASS/2FAIL(exit1)；旧feedhub7PASS(exit0)；旧回归80PASS/6FAIL/1deselected(exit1)，offline CLI exit1均实存。
- 两项consumer/controller演练失败在c020_controller.py:786→runner refresh config：fixed ETH/USD quote policy missing or malformed。二级独立复现同一最短pytest：1FAIL/34deselected(0.40s)/exit1，原日志c2-reproduction.log。
- 根因已证：旧C030B演练夹具无C038 eth_usd_quote_policy；其余旧回归同时有过期runner pin和旧输入。不把这组旧测试失败解释为主C038当前回归失败。
- 接受兼容核诊断与consumer既有离线边界；不接受“当前C038同controller演练PASS”。自动接生产/生产重连/实时行为UNKNOWN，组件仍保留独立已提交分支d092f3a0，不合入当前发送控制路径。
- 未改任何资金路径或弱化闸；HubProductionBackend.execute_fund_subrun及Inert signer/send硬阻断仍在。当前失败在quote policy闸，先于签名/发送。
- 按两轮consumer验收纪律不第三轮返修；未来若正式接生产，必须在该接入任务中重建当前候选夹具/完整演练，不以旧35PASS代替。
- 证据外置c2liq/c030b-c038-compat-20261013/{C038-source-snapshot.json,c030b-pytest.log,test-c030-feed-hub.log,controller-regressions.log,offline-cli.log,c2-reproduction.log}。
- 自有本机完成任务deadline14596核身份后停；继续一级07:55Z新C036-POP，脚本短单medium21503/20min，长计算待下一启动单；C038现有timer在途。
