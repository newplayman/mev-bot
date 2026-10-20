# RH Morpho shadow v3.2 存档（2026-10-20T09:5xZ，T1S）

依据：顾问裁决 `ADVISOR_T1S_SHADOW_V32_RULING_CN.md`（sha256 `0ec55a56abc74e14…`）——关闭 v3.2 并存档，换低频观察器，不并入 RH 主线（T1T）任务要素。用户委托顾问决策。

## 起止
| 项 | 值 |
|---|---|
| 启动 | 2026-10-19T17:18:48Z（用户本人，替换 v3） |
| 停止 | 2026-10-20T09:47:38Z，SIGTERM，`STOP_REASON: SIGNAL_SIGTERM`（一级执行） |
| 运行时长 | 约 16 小时 29 分 |
| 位置 | amd-mi50 `/data2/rh_morpho_shadow_v32_20261019/`（199 MB，**保留不删**） |
| 代码 | `rh_shadow_observer_v32.py`（分支 `t1s/rh-shadow-v3-20261019` 提交 `0719d3c73`），predict.py sha `ce75ebcf…0c6e` |
| sha256 清单 | amd-mi50 `/data2/t1s_accept_20261019/SHADOW_V32_SHA256_20261020.txt`（15 个文件，停前生成） |

## 运行量
- 轮数 43,126；主循环 RPC 16,538,180 次（只连家庭节点本机，无预算上限，8 并发）；每轮约 0.3 秒、179 个仓位。
- 粉尘过滤累计 630,197 次（每轮 14 个仓位）。

## 结果
- **前向清算：0 笔**（全 83 个市场），forward_windows 0 个。
- **预测：2 条首见，均 `NO_PREDICTION`**：wsNET `0x80b23b59d3019da27113c05314fe16895b3c6404` HR 1.001294；USDe `0xefa911756a790e0f9e806189dfa97e3fc96fb096` HR 1.010783。预测误差项无可比样本。
- **每秒首块到达滞后（家庭观测链路，非发送延迟）**：59,153 个样本，min 159 / p10 239 / p50 323 / p90 568 / p99 12,327 / max 100,284 ms。p99 与 max 来自节点落后时段。
- **节点落后告警 273 条**（>5 秒即降到 1 并发），按小时（UTC）：10/19 17 时 140、18 时 1、19 时 1、23 时 80；10/20 01 时 9、02 时 8、04 时 8、05 时 19、07 时 2、08 时 4、09 时 1。最大落后 100.4 秒。v3 低速运行期（10/19 16:05–17:18）无 >5 秒落后。

## 重启条件（顾问 §4，满足其一即报用户）
1. 近 7 天 wsNET ②类 ≥3 笔（开火判据）；
2. 普查 A 四张表给出 wsNET 在场精确派/连发派命中率，使投入判据 Σp≥4 可算且成立；
3. 用户决定在 Ohio 起相位只读测量（任一 Ohio 机 ws newHeads，无需钥）。

重启命令（用户本人执行；若重启建议加 `--concurrency 2` 以减节点落后——由用户定）：
`ssh d3-111-claude 'setsid nohup nice -n 10 python3 /data2/rh_morpho_shadow_v32_20261019/rh_shadow_observer_v32.py --daemon >> /data2/rh_morpho_shadow_v32_20261019/daemon_stdout.log 2>&1 < /dev/null &'`

## 运维教训
- 远端停止用 `pkill -TERM -f "[r]h_shadow_observer_v32.py --daemon"`：不加方括号时 `pkill -f` 会匹配到 ssh 远端 shell 自身命令行，把会话一起杀掉（返回 255），进程本身仍正常停止。
