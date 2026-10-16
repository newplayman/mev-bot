# T633 离线命令与退出记录

工作树 cwd：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3`

## 最终分析命令（rc=0）

```sh
OUT='/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t633-source143-trace-bilateral-matrix-luna-high-20261016T221124Z/evidence'
IN='ops/c2/liq/t632-t600-approved-frozen27-once-20261016T220346Z/originals/raw'
python3 "$OUT/analyze_trace.py" --request "$IN/requests/5685-6308-debug_traceCall.json" --response "$IN/responses/5685-6308-debug_traceCall.json" --frame-index "$OUT/FRAME-INDEX.json" --balance-matrix "$OUT/BALANCE-MATRIX.json" > "$OUT/analysis-final.stdout" 2> "$OUT/analysis-final.stderr"
printf '%s\n' "$?" > "$OUT/analysis-final.exit"
```

stdout/stderr/rc：`analysis-final.stdout`、`analysis-final.stderr`、`analysis-final.exit`。

## 最终离线测试命令（rc=0）

```sh
cd '/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/t633-source143-trace-bilateral-matrix-luna-high-20261016T221124Z/evidence'
python3 -m unittest -v test_analyze_trace
```

stdout/stderr/rc：`offline-tests-final.stdout`、`offline-tests-final.stderr`、`offline-tests-final.exit`。网络socket在测试进程内被替换为抛错函数；测试分析过程没有打开socket。

## 失败尝试的原样记录

- `offline-tests.stdout/.stderr/.exit`：曾把绝对文件路径交给 `python -m unittest`，加载器不接受路径模块名，rc=1，测试未运行。
- `offline-tests-rerun.stdout/.stderr/.exit`：修正调用形式后暴露一次delegate去重测试断言错误，rc=1。
- `analysis-rerun.stdout/.stderr/.exit` 与对应的 `offline-tests-rerun.*`：重构余额归因时测试暴露缺少transfer帧order字段，rc=2/1。
- 随后的 `analysis-final.*` 与 `offline-tests-final.*` 是修复后最终复跑，均rc=0。以上失败记录保留，未改输入使其变绿。

未执行RPC、SSH、网络请求、key操作或资金动作。
