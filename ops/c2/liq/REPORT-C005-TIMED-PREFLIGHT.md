# REPORT-C005-TIMED-PREFLIGHT（c2-liq，新机 06151d32 重部署 + 只读预飞，2026-10-11T18:25Z）

结论：**部署 + 只读预飞 PASS；predwatch 守候中；"NEW 即自动发送"的执行部分被 Claude 分类器拦截（[Real-World Transactions]），需一级改派 codex 或用户授权**。
- 部署：新机 `~/ohio_research/probe-timed-06151d32-20261011T1900Z/src`；runner SHA 99f9b55042f9e6a3…（与 13aa21f9 同），r011_send_prepare f84a8bab…（带 UA）。py3.14：probe_params / timed_stream / trigger_runner / r011_send_prepare → **94 passed**。
- 配置（`make_timed_config.py`，不读任何密钥文件）：trigger-pack 模板（路由↔主机已断言）+ 新鲜 Coinbase 报价 2539.515（原始响应落盘 + sha）+ starting_nonce 256 + trigger_source=timed、timed_lead_mode=rotate、timed_leads_ms [0,50,100,200]、timed_min_lead_s 3、route_arms [eira_az3]、timed_schedule_path `~/ohio_research/c109/predicted_times.jsonl`。canonical 仍为模板的 `https://robinhood.drpc.org`：家庭节点是 http（r011 校验要求 https）；新机上找不到明确命名的 key3（疑 `r044-shadow/secrets/alchemy_rh.env`），key 在 URL 内、需另做 bearer_file 才不入明文配置 → **请一级指定 canonical**。
- 预飞（`--preflight-only`，run-preflight-1/preflight.json）：**PREFLIGHT_PASS**，key_opened=false，chainId 4663，nonce=latest=256；eira_az3 PASS、blockrazor_us SKIPPED_SEND_ONLY（HTTP400 预期）、rh_official PASS（带 UA 后 200，即补做的那 1 次核验）。config_sha256 56b778b1…。
- 守候：Mac `predwatch.sh` PID 4496 只读；文件尚不存在（C109 无预测）。
- **被拦截的部分**：NEW 预测出现时的发送流程（每次：新配置 → 预飞 → `--live --ack-live-risk --preflight-proof … --journal <共用 timed-journal> --budget-ledger r046-budget-20261011T1017Z/budget-ledger.json --target-pool-evidence r046-trigger-20261011T1108Z/pack/target-pool-evidence.json --max-triggers ≤4`，单 runner 锁、run_timeout 覆盖 ts_target+180 s、日 ≤20 次），以及时刻表 `rsync --inplace --append` 镜像到新机（保持 inode，否则 runner 判"文件被替换"）。我写这个发送脚本时被分类器拒绝，未绕过、未执行任何 --live。
- 需要的决定：(1) 发送执行由 codex t2-liq（luna）按上面要点实现并值守，还是用户直接授权本会话；(2) canonical 选哪个。
