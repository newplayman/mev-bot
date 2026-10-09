[DONE] R010 Ohio 四源纯 HTTP RPC 对比完成，独立复算与父抽查通过。
- 实际 UTC：15:39:16.222–16:09:10.990（29m54.768s）；1800s 外墙内自动收尾，保留末5s宽限；runner3931239/timeout3931237已退出，不重跑。
- 本会话仅三授权 env 只读 source；没有 feed/WSS/签名/交易，也未触其他 ~/rh 文件。解封前所有机器继续禁 feed。
- 513 四源共同精确高度/哈希目标（84268753…84286314），缺源0/hash冲突0；511 四源共同 price() 目标值全部一致。
- 首见差用同N响应完成时间减最快源，单位ms；调用延迟为同N price() RPC RTT，单位ms。
| 源 | 首见 p50 / p90 / p99（n=513） | call p50 / p90 / p99 | 有效call n |
|---|---|---|---|
| 官方 | 759.131 / 1414.833 / 1711.697 | 25.276 / 28.803 / 39.213 | 513 |
| Chainstack主 | 0 / 24.646 / 552.818 | 74.344 / 83.035 / 111.197 | 512 |
| Chainstack影子 | 0.674 / 33.695 / 343.119 | 74.601 / 83.668 / 119.838 | 512 |
| Alchemy | 445.297 / 713.314 / 864.668 | 198.907 / 283.283 / 306.656 | 513 |
- 全方法每源最小start间隔：官方1.070144s/主1.114843s/影1.115325s/Alchemy1.090641s；1s滚动窗最多1请求，汇总0.859–0.927rps。0 4xx/429，两Chainstack各1 URLError，除此均HTTP200。
- stop16:09:10.989636Z之后0新请求，hard16:09:15.989636Z之后0完成；重算counts/quantiles/hash/ABI与summary一致。
- 首见null→header有左界：官方121、主11、影11、Alchemy0；其余左界UNKNOWN。1.05s方法门与轮询相位影响差值，不能推断真实网络领先或可交易领先；call RTT也不是服务端计算耗时。
- raw未保存返回原始JSON-RPC id，独立审只能核valid标志及实现校验；脱敏raw无法证明真实endpoint别名关系，UNKNOWN；429/4xx只在fixtures验证，现场未触发。
- SSH前台收尾本地255，wrapper原退出码/完整stdout UNKNOWN；summary正常结束、远端PID已消失。stdout.reconstructed明确为派生，未冒原stdout。
- 归档：/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq-r010-final-20261009T153442Z；manifest SHA efde3f5a467aea456f8f21fa38cd1df29ce14c8afd240d65665d3a6ef49fca15。
- summary SHA e5c9d3b78ff7ab347dcd79938a370c6543dc6eb3603e7ed643589295c48e9542；父9文件SHA/bytes全部匹配，首末N哈希及8 ABI/selector样本PASS。
- 代码冻结d8bace42（runner fd7fc950…119），作者12 fixtures/父2定向PASS；独立最终f04fb2a0 clean、12fixtures及离线重算PASS，T001/r010-final-REVIEW.md、r010_final_audit.py。
- 两次预审失败与修复史保留T001/r010-preflight-REVIEW.md、r010-host-delta-parent-REVIEW.md及TASKS；仅新研究脚本合入，不改C1/runtime、不构成C2/C3/真钱放行。
