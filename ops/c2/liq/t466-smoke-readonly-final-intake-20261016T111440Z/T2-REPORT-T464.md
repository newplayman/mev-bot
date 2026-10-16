[DONE] T464 readonly 全路径通过，提交一级终审

- UTC：2026-10-16 11:13Z；按 T1J 11:11Z APPROVED 的 `EXACT-COMMANDS.json` 运行一次，SHA `046b9b73b0ac75d40512c456857f5e90c7231bee8f8ee507c7d7ee088753e0f3`。
- 执行前：生产账本与 readonly 副本 SHA 均为 `81020cf021ec534c9f397c85b19e746465c2639f83aef631322b39c75f81967c`；`readonly-out-001` 不存在。五输入 SHA 均与批准清单相同：gas `6654003f…`、asset `acf81687…`、deployment `4845e132…`、cross-sender `afa452f2…`、qualification `40c6a609…`。
- CLI：远端 `/home/ubuntu/ohio_research/rh-smoke-ready-20261016T110531Z/package`，使用批准的 `/home/ubuntu/probe_venv/bin/python3` 与精确 readonly argv；exit=0，result status=`READY_FOR_REVIEW`，rpc_count=33。
- `readonly-result.json` SHA256=`e99169d0f7b1ba32b0392ee70eb8dc6171672e19dc15e9bdb5b71d0ba9d19173`；`key_read=false`, `sign=false`, `send=false`, `signer_factory_called=false`。此外 `production_lock_touched=false`, `ledger_written=false`, `data_pass=true`。
- 签前快照：nonce latest=pending=319；native balance=`1798090000727195` wei；latest baseFee=`20274000` wei；latest head age=`0.7834455967`s，execution head age=`0.4323673247`s；head number=`90033439`。gasLimit=156000，maxFee=60582000 wei，最坏成本=`9450792000000` wei。
- 运行后生产账本与只读副本 SHA 仍一致（`81020cf0…`）。readonly key 检查仅 stat：regular file、owner ubuntu、mode 0600、65 bytes、1 link；未读内容。原始 stdout SHA=`f23629c1c4176e71d510ea938e6e8a3f712aa53a1bed26318a474a610d79e74d`，stderr SHA=`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`；远端证据在 `/home/ubuntu/ohio_research/rh-smoke-ready-20261016T110531Z/verification/`。
- 无签名、无发送、未执行 live。按 T1J 指示交一级逐 SHA 终审；终审 ACCEPT 前保持 0 签发。
