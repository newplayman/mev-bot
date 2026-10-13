[DONE] T-030 预算合计核对与闸门可见性

## 结论
- 未发现硬限额漏算：T-029 stage-budget 的 `$0.0627742242384663010` 是 carry-in；T-028 20:13Z SETTLED 的 `$0.0011714409657720` 在 shared journal。C020 预算闸实际按两者相加，累计 `$0.0639456652042383010`，高于该结算额且低于 `$3` 上限。
- T-029 的 `T029-GATES.tsv` 第 1 行只显示 carry-in；第 8 行只有泛化 `PASS`，没有打印合计。因此数值由 T-029 实际 stage-budget 值、T-028 实际 settlement 回报及 T-029 通过的 C020 硬闸实现复核得出；原始 gate 日志本身未留合计数。
- 不会静默重复计入：预算闸比较 carry 与 shared 的 `(task_run_id, nonce)` SETTLED 键，交集非空即拒绝；T-029 shared-budget gate 为 PASS，且 T-028 结算发生在 carry 截止之后。若未来重建 carry 把该 shared 行纳入，闸会 fail closed。

## 改动
- `c020_controller.py`：预算 gate 返回 carry/shared/combined 的今日与累计值及 settled 行数；gate 标题/期望文案明确合并两来源。fresh-preflight gate 删除过期 nonce 256 文案，prepared 输出显示当前配置 nonce（T-029 为 257）。
- 未改预算计算、runner、stage-budget reducer、资金参数或任何运行配置；未发现需做预算漏算修复的证据。Controller T-029 SHA `0a2579b7199922bfa411202a3a6a1c3199a8c03a0dbf189fe00b9a22f5d4088a` → 当前候选 SHA `73b7e507d50915f748e452a21e4c42852f4c1a9ecb2d365a4878fde3dc2d913b`。测试 SHA `5c26ba8356f495b99ccd60294a78d7ad0b6eafa6e0e8cd7929e20e803fefbb0f`。

## 验证与范围
- 回归：`pytest -q ops/c2/liq/tests/test_c020_controller.py` → `37 passed in 0.47s`；覆盖合计显示、0.0011714409657720 shared SETTLED 纳入累计、重复/UNKNOWN 拒绝及当前 nonce 257 文案。
- `git diff --check` 通过。仅本地代码与测试；未部署、未连 feed/RPC、未加载 key、未签名/发送、未改远端 journal 或录制进程。
- T-029 原 gate 没有数值合计列；本次补丁使下一次演练/预飞报告可直接审计该合计。当前 controller 候选 SHA 尚未部署/接受。
