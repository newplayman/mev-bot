[DONE] T230 LC-B 按一级17:34Z新单次批准恢复
- 同冻结 v4 清单 d6176dae…、15 项 SHA 全同；旧57446已不在/原pidfile空，未改代码、600s节奏、194资产基线或抓取参数。
- 实际 scheduler 75889（17:37:53Z），pid-guard 75890，1h监护75891；再退出仅报原因，不自动恢复。
- 已核恢复后首次抓取 HTTP200、响应 SHA9db45ddd…与原始字节相同，state.last_utc=17:37:53.682752Z，资产基线未变；未人工加 GET。
- health_tick.sh 只换 LC-B PID 57446→75889，bash -n通过；没有运行其含宽进程查询的全脚本。
- 根证 ops/c2/liq/lcb-t227-recovery-20261015T174500Z/；外置日志与守护路径在 start.json；0资金/0feed/0签发。
