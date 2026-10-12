[DONE] T-025 / C033d rehearsal

实现 `--rehearse`：同一 `C020Controller.run()`，仅 batch1；C024 golden fixture 经 loopback `127.0.0.1` 送入真实 R040/R046 reader，Rust sidecar 使用 `offline_mock=true`。feed/wallet lock 和输出写 rehearsal root；共享 journal 只读，检查 nonce 256 `RECONCILED_NOT_ONCHAIN` 并核对前后 SHA。配置/凭证引用、只读预飞、stage-budget、证据和 SHA 闸门均沿 ProductionBackend 路径执行。

演练在 `execute_fund_subrun()` 前停止；测试确认 execute/key/sign/send 均为 0，且 journal SHA 不变。逐闸 JSON 表包含 name/expected/actual/status。

测试尾行：controller 30 passed；reconcile 36 passed；r011 30 passed；r028 38 passed；liq suite 56 passed, 1 deselected。`git diff --check` 通过。

证据：实现与本节 SHA/限制见 [REPORT-C033.md](../../c2/liq/REPORT-C033.md)。未运行 rehearsal CLI，未连接 RPC/feed，未读凭证，未部署/签名/广播，未写共享 journal。R040 accepted binary 本机 staging 不具备；离线不能声称 ProductionBackend fresh rehearsal PASS，root 部署前仍须在暂存目录复核该 SHA 与预飞结果。
