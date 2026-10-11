# R046 probe runpack

本包只提供给 root 审阅后执行的 staged research-pack 命令。当前 Ohio recorder 状态、PID、启动时间和最早 10:06:34Z 门槛均为下发信息；须由下列 fresh manifest 独立核验。worker 不部署、不连接、不启停 recorder 或探针。

## 只读输入白名单

使用唯一已有 run `/home/ubuntu/ohio_research/r046-record-20261011T090537Z/run`，以及 `/home/ubuntu/ohio_research/r041-trigger/run-20261010T131121Z` 下的 `r028-live-config.json`、`registry.json`、`budget-carry-settlements.jsonl`。research pack 仅放本 runpack 所需代码、approved runner 依赖和 `references/prior-canonical-budget-closure.json`；不复制 secrets 目录或整个研究树。使用 R033 已有解释器，不安装依赖：

```sh
PACK=/home/ubuntu/ohio_research/r046-record-20261011T090537Z/pack
PY=/home/ubuntu/ohio_research/r033-smoke/run-20261010T032717Z/venv/bin/python
RUN=/home/ubuntu/ohio_research/r046-record-20261011T090537Z/run
OUT=/home/ubuntu/ohio_research/r046-probe-$(date -u +%Y%m%dT%H%M%SZ)
cd "$PACK"
umask 077
mkdir "$OUT"
install -m 600 /home/ubuntu/ohio_research/r041-trigger/run-20261010T131121Z/budget-carry-settlements.jsonl "$OUT/carry-input.jsonl"
install -m 600 references/prior-canonical-budget-closure.json "$OUT/prior-canonical-budget-closure.json"
```

确认到 10:06:34Z 后，在 root 管理的前台 pane 启动只读 health producer；它读取 PID argv/owned run、实际 `r046-segment-*.json`、sidecar、`/proc/locks`、分段 SHA 和 gzip 原始 monotonic 时间。mtime freshness 用 WALL 对 WALL；到达 freshness/elapsed 用 MONOTONIC 对 MONOTONIC。UNKNOWN 即退出，不触碰锁：

health scanner 按 1 MB compressed/input 与 1 MB decoded/output 块流式扫描已观测文件前缀，不累计解压全文；只消费完整 JSONL 行，支持未封口 active member 和 gzip member 边界。正常 append 超出本次观测前缀时保留原始前缀 SHA/byte count，并记录未扫描字节；不把新字节计入本次 tail。dev/inode 替换或文件小于已扫描 offset 会 UNKNOWN。freshness 以扫描结束时最新完整收包 MONOTONIC 年龄判定，仍限 5 秒；mtime persistence 单独用 WALL；elapsed 取首条原始收包单调时间。

```sh
"$PY" -m scripts.liq_wsnet.r046_runpack health --run-dir "$RUN" --lock /home/ubuntu/ohio_research/liq-feed.lock --output "$OUT/health.json" --watch-seconds 86400
```

探针完成后，在该前台 pane 按 Ctrl-C 停止本次 producer；它不持有 recorder lock，也不停止 recorder。冻结 `health-at-stop.json` 前记录 producer 退出码与最终 manifest SHA。

在另一 pane，以获批 R041 config/registry 建立 `$OUT/r028-live-config.json`，只更新 root 当前读取的 `starting_nonce`、fresh ETH/USD 与 fee/budget 证据；不得携入任何 key 内容。用真实 carry journal 和 canonical closure 产生当日 ledger：

```sh
 : > "$OUT/probe.jsonl"
"$PY" -m scripts.liq_wsnet.r046_runpack stage-budget --dated-utc "$(date -u +%F)" --carry-journal "$OUT/carry-input.jsonl" --closure "$OUT/prior-canonical-budget-closure.json" --output-journal "$OUT/budget-carry.jsonl" --output-ledger "$OUT/budget-ledger.json" --validation-journal "$OUT/probe.jsonl" --output "$OUT/stage-budget-proof.json"
test "$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["status"])' "$OUT/stage-budget-proof.json")" = PASS || exit 65
```

Root 当前只读采集 balance、pending/latest nonce、fee、ETH/USD 和 runner/config SHA，保存各自来源并生成如下 envelope：`{"schema":"r046-readonly-value-v1","observed_utc":"当前UTC ISO时间","value":"原始数值","unit":"wei或gwei","source_path":"来源文件绝对路径","source_sha256":"该来源文件SHA256"}`。运行只读审计；它核验来源 SHA/60 秒时效、起始 nonce=pending nonce、日期累计/当日 settled spend 与 USD 1/3 硬限。审计文件不代替 runner ledger：

```sh
"$PY" -m scripts.liq_wsnet.r046_runpack budget --dated-utc "$(date -u +%F)" --config "$OUT/r028-live-config.json" --runner scripts/liq_wsnet/r028_trigger_runner.py --journal "$OUT/probe.jsonl" --canonical "$OUT/budget-ledger.json" --daily-upper-usd "$R046_DAILY_UPPER_USD" --cumulative-upper-usd "$R046_CUMULATIVE_UPPER_USD" --starting-nonce "$R046_STARTING_NONCE" --pending-nonce "$R046_PENDING_NONCE" --balance-evidence "$OUT/balance-proof.json" --fee-evidence "$OUT/fee-proof.json" --output "$OUT/budget-audit.json"
```

仅当 root 审阅 exact accepted runner SHA、config SHA、刚生成的 preflight proof、health age≤5s 且 elapsed≥3600s、budget audit PASS、journal 无未决 nonce 后才运行；R041 历史累计上界 `0.0627742242384663010 USD` 不是今日实际预算。此 50 次运行 30–36 秒/nonce，封顶 1860 秒：

```sh
test -n "${R046_ACCEPTED_RUNNER_SHA256:-}" -a -n "${R046_SEED:-}" || exit 65
"$PY" scripts/liq_wsnet/r028_trigger_runner.py --live --ack-live-risk --accepted-runner-sha256 "$R046_ACCEPTED_RUNNER_SHA256" --config "$OUT/r028-live-config.json" --preflight-only --preflight-output "$OUT/preflight.json"
test "$?" -eq 0 || exit 65
timeout --signal=INT --kill-after=10s 1860s "$PY" scripts/liq_wsnet/r028_trigger_runner.py --live --ack-live-risk --accepted-runner-sha256 "$R046_ACCEPTED_RUNNER_SHA256" --config "$OUT/r028-live-config.json" --preflight-proof "$OUT/preflight.json" --recording-manifest "$OUT/health.json" --budget-ledger "$OUT/budget-ledger.json" --journal "$OUT/probe.jsonl" --results-output "$OUT/results.json" --task-run-id "r046-$(date -u +%Y%m%dT%H%M%SZ)" --scheduled-probe --seed "$R046_SEED" --max-triggers 50
```

探针结束后 root 先冻结当时 health manifest，再停止自己启动的 health producer。用运行目录的真实 `r046-unknown-transactions.jsonl` 与 `r046-feed-gaps.jsonl`；仅匹配 hash/seq/monotonic gap 窗口，其他记录类型不扩大停机范围。echo 只读取 manifest 列出的文件和精确 SHA 字节范围，并从绑定 manifest 补入同 run 的 machine/boot/clock 来源身份：

```sh
mapfile -t METADATA_FILES < <("$PY" -c 'import json,sys; [print(x["path"]) for x in json.load(open(sys.argv[1]))["evidence"]["metadata_file_proofs"]]' "$OUT/health-at-stop.json")
test "${#METADATA_FILES[@]}" -gt 0 || exit 65
ECHO_ARGS=(); for file in "${METADATA_FILES[@]}"; do ECHO_ARGS+=(--metadata "$file"); done
"$PY" -m scripts.liq_wsnet.r046_runpack echo --journal "$OUT/probe.jsonl" "${ECHO_ARGS[@]}" --unknown-ledger "$RUN/r046-unknown-transactions.jsonl" --gap-ledger "$RUN/r046-feed-gaps.jsonl" --manifest "$OUT/health-at-stop.json" --output "$OUT/echo-analysis.json"
```

每 route `n<25` 标 `DEGENERATE`、不并入总判；身份、hash、时间或匹配窗口缺失标 `UNKNOWN`。保留整份 run 与 append-only journal；UNKNOWN/超时后只读核对 canonical receipt、gas wei/USD、余额，不重发、不释放 nonce。负结论可接受、甚至可能是预期结果，按数据生成结论，不粉饰。
