# S1 Base Morpho 实盘操作手册（RUNBOOK）

> **目标**：S0 影子首条“本可发送”记录后 15 分钟内完成 S1 受限实盘上线。
> **主机环境**：新机 `ip-172-31-17-139`；仓库 `~/base/c112-s1/repo`；工作目录 `~/base/c112-s1`；配置 `config.json`。
> **前置约束**：不广播未审交易，不改本地代码库 live，不读 key 内容。前 3 次尝试后强制人工评估（PROPOSAL §7）。

---

### 一、T−15 至 T0：上线准备与授权

1. **[一级] 复跑上线前只读检查**（要求 `PASS` 或 `PASS_WITH_SKIPS` 且仅 `check_e` 因公共节点跳过）：
```bash
~/base/c112p/venv/bin/python tools/base_liq/sender/prelaunch_check.py --config tools/base_liq/sender/s1_config.live.json \
  --expected-creation-sha 5a09e654ffa25f5210e229937831b44d0734d843e2832b487b488301546d4629 \
  --expected-runtime-sha f27ad9ff1a5a546b954258434dd23aca48752744ed22665f852b12cc89cc0532 \
  --contract 0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF \
  --expected-source-sha "$(sha256sum tools/base_liq/contracts/MorphoLiquidator.sol | awk '{print $1}')" \
  --hot-wallet 0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3 --rpc https://mainnet.base.org
```

2. **[c2] 刷新 Chainlink 价格并生成上线配置**：
```bash
python3 tools/base_liq/sender/refresh_prices.py --config tools/base_liq/sender/s1_config.live.json \
  --evidence ops/c2/gen/p2/config_evidence.json --out ~/base/c112-s1/config.ready.json
```

3. **[一级/c2] 复核价格 diff**：
```bash
python3 -c 'import json; c=json.load(open(__import__("os").path.expanduser("~/base/c112-s1/config.ready.json"))); print("ETH/USD:", c["eth_usd"], "Tokens:", c["loan_token_usd_by_address"])'
```

4. **[用户] 用户明确授权语句模板（对话中直接回复）**：
```text
同意按 PROPOSAL §7 及最终修订条款启动 S1 Base Morpho 实盘：热钱包 0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3，合约 0x67d8300Eb619e2199D1b1FF3B90E3bbc19f78DaF，日 gas <= $4，单笔利润 >= $5，日尝试 <= 20，止损 $40 / 累计 -$10，前 3 次尝试后强制人工评估。
```

---

### 二、T0：实盘启动（主机：ip-172-31-17-139）

> **c2 审核注（2026-10-12）阻断项**：①`sender.py` 是批处理（读一次 `--opportunities` 即退出，sender.py:805–841），尚无把 S0 实时候选（s1_eligible 且有 S0 引用）持续喂给 sender 的常驻循环——本步骤在该循环（codex）交付前**不可执行**；②`~/base/c112-s1/repo` 为 f161a40a 检出，不含 POSTDEPLOY（2c45e0b7）与本包文件，上线前须更新检出并复核 SHA。

5. **[c2] 部署上线配置并启动 S1 Sender**（结合 `run_s1.sh` 真实参数，带 `--i-have-live-gate-approval`）：
```bash
# 生成并在目标机写入 live=true 配置
jq '.live = true' ~/base/c112-s1/config.ready.json > ~/base/c112-s1/config.json
# 启动 S1 sender 进程（后台守护，记录 pid）
nohup ~/base/c112-s1/repo/tools/base_liq/sender/run_s1.sh --i-have-live-gate-approval >> ~/base/c112-s1/sender.log 2>&1 & echo $! > ~/base/c112-s1/sender.pid
```

---

### 三、启动后 5 分钟核查项（T+0 至 T+5）

6. **[一级/c2] 四项健康核查**：
```bash
# ① 进程存活与心跳
kill -0 $(cat ~/base/c112-s1/sender.pid) && tail -n 5 ~/base/c112-s1/events.jsonl
# ② P7 Morpho 崩盘闸门状态（确认 paused=false）
cat ~/base/c112-s1/morpho_crash_state.json | jq .
# ③ 停机开关路径存在性检查（确保无残留文件，触发器路径待命）
ls -la ~/base/secrets/LIVE_STOP_BASE 2>/dev/null || echo "LIVE_STOP_BASE absent (healthy)"
# ④ 热钱包 ETH 余额核查（必须 >= $40）
python3 -c 'import urllib.request, json; res=json.loads(urllib.request.urlopen(urllib.request.Request("https://mainnet.base.org", data=json.dumps({"jsonrpc":"2.0","id":1,"method":"eth_getBalance","params":["0xA66a5FF884Cd651145dd0297CF61D77024C38Fa3","latest"]}).encode(), headers={"User-Agent":"curl","Content-Type":"application/json"})).read()); bal=int(res["result"],16)/1e18; print(f"Balance: {bal:.6f} ETH（按 config.ready.json 的 eth_usd 折算，须 ≥$40）")'
```

---

### 四、停机三法与回滚

7. **[一级/c2/用户] 紧急停机三法**：
   - **法一（软件闸门，推荐无损）**：`touch ~/base/secrets/LIVE_STOP_BASE`（sender 1 循环内自闭）。
   - **法二（进程级强杀）**：`kill $(cat ~/base/c112-s1/sender.pid)` 或 `pkill -f sender.py`。
   - **法三（P7 锁停 / 熔断器）**：`touch ~/base/c112-s1/SEND_STOP` 或写入 `circuit_breaker.json`。

8. **[一级/c2] 回滚与前 3 次评估**：
   - **配置回滚**：`jq '.live = false' ~/base/c112-s1/config.json > ~/base/c112-s1/config.json.tmp && mv ~/base/c112-s1/config.json.tmp ~/base/c112-s1/config.json`。
   - **强制评估**：累计达到 3 次尝试时 sender 自动熔断暂停，必须由一级+用户人工核对 `results.jsonl` 与 `fees.jsonl`，评估通过后方可追加 `--i-reviewed-after-three` 参数继续。
