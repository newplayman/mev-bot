[DONE] T-024 / C033d

已修复当前 runner SHA 四处绑定：controller、manifest `runner_sha256_required`、C020 batch1 生成器、C020 配置模板均为 `f3738b213a2b8beabf53c409eb1d42ebd0907661b863917f865bf3cf6249f974`。历史 `99f9b550…` 保留并标注已被 C032b/C033 取代。配置模板路径现指向完整 `c020-c033d-candidate/src/`。

`verify_accepted_runner()` 验证同树 runner/r011/funds_path/runpack SHA 和已缓存模块路径；旧 `99f9…` digest 与各 companion mismatch 测试 fail-closed。ProductionBackend 离线 fake E2E 包含 RECONCILED nonce 256，后续 nonce 从 fake pending/latest 256 起始。

离线 `--verify-only` PASS（batch1 20 笔、rh_official、0 ms、无 network/sign/broadcast）；隔离空输入 stage-budget PASS（UNARMED，today/cumulative `$0`）。这不替代新机 stage-budget 或 ProductionBackend fresh 预飞。接受的 R040 二进制不在本机 staging 三文件内，报告记录此项留给 root 对 recorder-pack 文件实算。

四组回归：reconcile 36 passed；r011 30 passed；r028 38 passed；`ops/c2/liq/tests/ -k 'not real_cadence'` 54 passed, 1 deselected。`git diff --check` 通过。没有部署、连接 feed/RPC、读取凭证、签名发送或写生产 journal。

完整 C033d SHA 矩阵、输入 SHA、四组 pytest 尾行和旧→新文件 SHA 已写入 [REPORT-C033.md](../../c2/liq/REPORT-C033.md)。
