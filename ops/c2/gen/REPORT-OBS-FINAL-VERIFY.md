# C-OBS-STALL 最终观察器版本实跑核验报告 [VERIFIED_FOR_TIER2_DEPLOY]
- 判定结论：`VERIFIED_FOR_TIER2_DEPLOY`。最终代码复验通过，满足全部实跑条件；生产部署仅由二级执行，三级不部署生产。
- 源码校验：最终 blob `c15806a9c406093145e6f39cd1c971fc93d91ca0`，SHA256 `c32e25e4ad5a36b9077ad431a75455e19ae114cbf8b1eb1ff7acd7808adde0b2`，ART提交 `5c41774a`。
- 远端研究目录：U26D `/home/u00/mev-research/gen/c112_base_shadow/observer-final-stage-20261013t065808z`。未改生产路径与现有进程。
- 运行窗口与PID：PID `501410`，06:58:59Z~07:10:28Z（轮询660.0s + 引导11.5s，总墙钟689.4s），退出码0；nice 10，--no-key2。
- 滞后与新鲜度修正：R2原述“全lag0”修正为内部采样真实滞后0–1块（第1次1，后续0）；每30s独立外部链头校验22次（全200），外部滞后5–24块，全窗口<150；心跳更新时间最大22.98s<30s，心跳与运行环境持续fresh=true。
- 事件与收据证据：成功处理326块，含Morpho事件块123个，事件214条（`out/morpho_events.jsonl`，SHA256 `c0649877...`）；抽检块52542705交易`0xf149de90...`固定收据与单笔回退费用字段完全匹配。
- 缓存与内存表现：收据缓存仅保留当前事件块（源码L1067-1070）；RSS采样前40,044KB、中43,996KB、末43,800KB（最大44,168KB<<3GB），无线性增长。
- 请求预算与端点纠正：全局总请求855次（观察器RPC 824 + GraphQL 7 + 外部链头22 + 抽检2 <= 2000）；免费端点只读探针可用不足以证明不同源，mainnet.base.org 403根因仍UNKNOWN。
- key2新增为0证据：U26D `ats-budget-journal.jsonl`在运行前后均为2078行/312,132 CU，本轮新增调用0、新增CU 0。
- 主机共享锁与限速根：`/tmp/c112_candidate_observer.lock`、`/tmp/c112_host_rate_limiter.json`（单端点<=1.0rps，主机<=1.8rps）。
- 原始日志与采样SHA256：
  - `stage_observer.log`: `6e0cfe5a0fb69d8d4e1fa8e930c3d9f502e506e0b0b3d858b996cc23dedd30fd`
  - `runtime/continuous_samples.jsonl`: `b47d04b53f9c46d89d5be3008fa9423eec4eb9d25f4180765e86bef93848f8f8`
  - `runtime/final_verification_summary.json`: `98945159d797e47759a94969b3249b9445bc73fa8ddaf9afc21c0ff5f26ceca9`
  - `runtime/event_receipt_spotcheck.json`: `cc6f8b91f48ffc3c10d8b09bfa322b00185ea08a50339bd754acea4c857fc924`
- 二级生产部署预授权执行步骤（仅由二级执行；新机路径纠正为既有目录，切勿抄错覆盖）：
  1. 先U26D：备份后向PID 1463113发TERM；部署最终代码，启动`run_7d`，确认缺口自52526121记录为UNBACKFILLED_GAP并自head-5恢复，观察30min稳定。
  2. 再新机：确认U26D正常30min后；只读核实新机根目录`/home/ubuntu/base/c112`，脚本`/home/ubuntu/base/c112/observer/gen_c112_base_shadow.py`，生产目录`/home/ubuntu/base/c112/run_7d`；停PID 438283，记录52526188缺口，启动并观察；绝不触碰S0管线（2133741/908277）。
