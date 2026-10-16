[ESCALATE] T572 正式只读RPC边界提案已落地；HTTPS配置限制属实，300ms未实测不放行。

提案：ops/c2/liq/t572-read-rpc-boundary-proposal-20261016T185400Z/READ-RPC-BINDINGS-PROPOSAL.json
SHA256 74058a96112705e242b0878f11f86ed961ea8e4252e8c41c0d0132bfff5636eb

需变边界仅：正式读入口精确允许 http://172.31.20.134:8547（请求target /，test_only_fixture=false），不泛化其它HTTP地址；无auth/query/fragment/DNS替代/重定向。读取方法白名单保持；提交唯一rh_official原语与六pin不变。不新建代理/服务/隧道或改生产网络。交T1K先审，尚未改码/新建生产config。

原T545 load_config:239–240拒此URL，底层_single_http_post:1012已支持HTTP。CURRENT-SOURCE-EVIDENCE.json保全源码SHA与行；表达式探针仅证明原条件拒绝，非真CLI证据，0RPC。T566实际17650仍在跑，未重复派。

300ms=真实producer构造mono至最后签前门，同boot。现每RPC新建连接且8s超时，不能保证全路径300ms。须最终同CLI实盘readonly记录逐段耗时/总age/真实estimateGas最终shape来源；超时拒不放宽。当前可行性UNKNOWN，不能写PASS。

下一步：一级先审精确读取边界；作者最终新ROOT实现/测试并冻结真实config；再按既有独审/A审及获准实机只读收口。0真实key/签发/生产启停/锁账写入。
