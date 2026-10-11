[NEED-APPROVAL] T-002：既有隧道进程参数曾显示凭据；需负责人评估轮换。L-H1 在线状态采集另因参考头暂停。

- 官方参考头探测于 2026-10-11 14:03Z 和 14:04Z 返回 HTTP 403；d3 本地 chainId=4663、head=85,888,254。reference head UNKNOWN，`lh1_head_gate.py` 返回 PAUSE；未发历史池重型 RPC。
- 闸门仅探测 `eth_chainId`、`eth_blockNumber`；共享 RPC flock 已获取并释放。UNKNOWN/lag>50 时暂停；50 块通过、51 块暂停、HTTP错误暂停、恢复要求新鲜探测且保留 checkpoint。
- 新模块：`lh1_head_gate.py` SHA `589360e22d3e04bdcdac56513b02e7b32dd44f4c03e195c8965580b3e41c8d0b`；`lh1_v3_model.py` SHA `0eb273bdc035891389ae41b4d8a0cd70c5bfc9f3b1180d313dba239f64f4c7ab`；`lh1_followup.py` SHA `1aa5cd36eeb30ea7c0056529c7fe029307711d94c77ae9d285c2288a7fba7539`；`lh1_sample_audit.py` SHA `b48f4b150248e8a293349406b63e8c81e36e9e910baef8c8eb5833ecb2d54b77`。
- 测试在 amd-mi50 执行：`test_lh1_head_gate.py test_lh1_v3_model.py test_lh1_followup.py test_lh1_sample_audit.py test_lh1_trace_sample.py`，30 passed / 0.12 s；包含有效 Geth trace、失败/畸形绑定、闸门 50/51/403/恢复、V3 单边方向/费用/退化测试。
- 离线重算命令：`nice -n 10 python3 lh1_followup.py --summary summary-repaired-high-v4-20261011.json --gate gate-result-20261011T1412Z.json --out offline-output-20261011T1412Z`；exit 0，0.16 s，峰值 RSS 22,296 KiB，1 线程，网络发送/接收 0。
- 输入摘要 SHA `920fe7fcc07508a48fddf96f21d3d3b74e3fcb10cbab44c6453e92e98b5042be`；原始 trace SHA `949f5f5b35661cefce269fc8ba78dae1e64721325eb42ed4f6f552ad79cfc5ea`；状态样本 SHA `ea6d469a06471cf721bdffc23859053139f4dbe8931969a9b85c91a9b159d3bf`。
- q1 source SHA `e7fa6e124072d1d6b9677d46937e6a4e2bd68d6afe97344a7431695ebe0f20f1`；q3 receipt SHA `e5c3c70974cf843f1db82e29278f1b2247c5802b842a3980ee75b0a1bfdb4b52`。
- 输入 28 tx、verified trace+flow 28；36 个 Swap 事件、2 个 pool 地址。抽样 tx：`0x0239ef38ee7b0fc77536170472fc17c48f679a3dbd22ed356b5cac7f73b344e2`、`0x22aa0869dc9a5f7e2954181a38bd9c6bcb17a715fcd4de1b8c5f8d55fb1cf144`、`0x26ef9d950b7f528186de137b8bd430055b6adbe6f4fffa08b47925c92f056bab`；事件顺序、pool、原始金额与收款地址流在 CSV 中。
- 28/28 sell-leg 资产/池/数量绑定 UNKNOWN；L1 fee 缺失时保持 UNKNOWN。情景 CSV 504 行（3 带宽×3资本×2资产×28 tx），已建模 0、DEGENERATE 0、排除 504；USD net / median / sum / winrate / 30 日频率 / 日净均 UNKNOWN。
- 单区间公式使用 token1/token0 原始单位；价格在 band 上界时 token1 单边有效，token0 单边无效。资产排序与 decimals 未证实，因此 USDG/wsNET 方向仍 UNKNOWN；不将 USDG 视为 USD。
- 抽样审计：3/3 canonical tx 的 receipt/trace/full-block raw request、响应ID/SHA、status=1、块号/hash、txIndex membership 检查通过；audit JSON SHA `700bab00df66d9db4797c74a43a09c030e534c157c164abe685fb281474e18d2`。
- 交付目录：`/Volumes/My Passport/Local-Migrations/onchain-research-data/20261009/T8/lh1_followup_20261011T1412Z_v1/`；报告 15 行；事件 CSV SHA `0974f0dc992916170771d2d08712fe3c017e3ecf8f208fb6449a9bc8af5fb73e`；情景 CSV SHA `ad7f0531a21c43ef16d172dbe789727f232c9e4ecceb3c8e418fda97980739a6`。
- 结论为负或 UNKNOWN 可接受，甚至是预期结果；目前数据不支持可行性判定。未启动常驻作业，无遗留后台 PID；未改旧报告、共享 INBOX/TASKS/STATUS、节点服务或用户配置。
- 只读 `ps` 检查输出包含一个既有隧道进程的命令行凭据；未写入文件、代码、报告值字段或外部请求，也未再次传播。未更改服务或密钥；凭据轮换/重发需负责人评估。
- 后续解除阻断需新的 secretless approved head reference；恢复时先跑新鲜闸门并从 checkpoint 继续。当前没有另需批准动作。
