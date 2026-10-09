# R011C 预飞包（供用户执行）

R026 已接受并合入 R025：runner SHA-256 `cc904c3e7ce62e1a52349ee8ea41b1acc8e995434c3bd5fc54ca74d0102f971b`，配置 SHA-256 `c2a0ef0ce7f8962854ab2de1ea501e6ee8d3a82f5c81e10ca069b362a7339de2`。配置新增 `min_round_interval_seconds=6`；间隔从上一轮两路实际 `SEND_START` 的较晚时间起算，睡眠后重新检查 quote 时效。R026 已接受这两个 SHA；实际运行授权与原预飞条件仍需按一级指令执行。

runner 固定为 `scripts/liq_wsnet/r011_send_prepare.py`，其 SHA-256 由本轮交付报告给出。配置模板 `r011c-live-config.json` 仅含 credential 路径，不含任何 key/token。三路 HTTP schema：`header_file` / `bearer_file`，`send_method=eth_sendRawTransaction`，`send_params=["$raw_tx"]`；canonical dRPC 为 auth none，且与三路发送 host 不同。BlockRazor 配置 `read_methods:false`：跳过其 chainId 身份校验，仍用真实 transport 发一次只读 warm 请求；仅 HTTP 400 且响应体为 `Invalid JSON request method`、socket 持续复用时接受为预期探测结果。此状态不证明 send 支持，`send_support` 仍为 `UNKNOWN`。预飞仍会读取 EIRA 和 BlockRazor 路由 credential 文件以发出对应 HTTP 请求，`key_opened:false` 只证明 runner 未读取 `probe_key`。配置中的 `fee_semantics_confirmed=true` 是 runner schema 必需项，表示操作者确认字段，不能当作本轮链费语义的实测证据；`reorg_policy`、`usd_source` 和 `chain_id=4663` 也都是必需字段。

## 步骤 1：Mac 本机复制；Ohio 只做接收和 SHA 校验

以下命令在 **Mac 本机终端** 执行。它们只创建 Ohio 的专用目录并传 runner 与配置文件：

```bash
cd "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3"
ssh -i ~/.ssh/aws-rh.pem ubuntu@3.18.104.246 'install -d -m 700 /home/ubuntu/ohio_research/r011c'
scp -i ~/.ssh/aws-rh.pem scripts/liq_wsnet/r011_send_prepare.py ops/t2/liq/T001/r011c-live-config.json ubuntu@3.18.104.246:/home/ubuntu/ohio_research/r011c/
shasum -a 256 scripts/liq_wsnet/r011_send_prepare.py ops/t2/liq/T001/r011c-live-config.json
```

随后在 **Ohio** 执行并逐项核对本机 SHA 与上一步 Mac 输出。当前已审版 runner SHA 为 `cc904c3e7ce62e1a52349ee8ea41b1acc8e995434c3bd5fc54ca74d0102f971b`；配置模板 SHA 为 `c2a0ef0ce7f8962854ab2de1ea501e6ee8d3a82f5c81e10ca069b362a7339de2`。上述版本为 R026 已接受的本线版本。

```bash
cd /home/ubuntu/ohio_research/r011c
sha256sum r011_send_prepare.py r011c-live-config.json
```

## 步骤 2：Ohio 取新报价与当前 nonce，生成有效配置

以下全部在 **Ohio** 执行。原始 Coinbase 报价和 latest/pending nonce 响应保存为证据文件。nonce 必须从 RH 官方 RPC 现查；若 latest 与 pending 不相等，停止，不生成配置。不要沿用历史 nonce。

```bash
set -euo pipefail
cd /home/ubuntu/ohio_research/r011c
curl --connect-timeout 10 --max-time 30 --fail --silent --show-error --location 'https://api.coinbase.com/v2/prices/ETH-USD/spot' --output eth-usd-coinbase.json
sha256sum eth-usd-coinbase.json | tee eth-usd-coinbase.sha256
date -u +'%Y-%m-%dT%H:%M:%SZ' > eth-usd-asof-utc.txt
curl --connect-timeout 10 --max-time 30 --fail --silent --show-error 'https://rpc.mainnet.chain.robinhood.com' -H 'content-type: application/json' --data '{"jsonrpc":"2.0","id":1,"method":"eth_getTransactionCount","params":["0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A","latest"]}' --output nonce-latest.json
curl --connect-timeout 10 --max-time 30 --fail --silent --show-error 'https://rpc.mainnet.chain.robinhood.com' -H 'content-type: application/json' --data '{"jsonrpc":"2.0","id":2,"method":"eth_getTransactionCount","params":["0xb9848821eEFfeec00f0Ca06ec3155F6f2B9FA91A","pending"]}' --output nonce-pending.json
curl --connect-timeout 10 --max-time 30 --fail --silent --show-error 'https://rpc.mainnet.chain.robinhood.com' -H 'content-type: application/json' --data '{"jsonrpc":"2.0","id":3,"method":"eth_chainId","params":[]}' --output chain-id.json
python3 - <<'PY'
import hashlib, json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

d = Path('/home/ubuntu/ohio_research/r011c')
cfg_path = d / 'r011c-live-config.json'
cfg = json.loads(cfg_path.read_text())
quote_raw = (d / 'eth-usd-coinbase.json').read_bytes()
quote = Decimal(json.loads(quote_raw)['data']['amount'])
sha_evidence = (d / 'eth-usd-coinbase.sha256').read_text().split()
raw_sha256 = hashlib.sha256(quote_raw).hexdigest()
if len(sha_evidence) < 1 or sha_evidence[0] != raw_sha256:
    raise SystemExit('STOP: sha256sum evidence does not match raw Coinbase response')
if not quote.is_finite() or quote <= 0:
    raise SystemExit('STOP: Coinbase amount is not a finite positive ETH/USD quote')
latest_doc = json.loads((d / 'nonce-latest.json').read_text())
pending_doc = json.loads((d / 'nonce-pending.json').read_text())
chain_doc = json.loads((d / 'chain-id.json').read_text())
if any('error' in doc or 'result' not in doc for doc in (latest_doc, pending_doc, chain_doc)):
    raise SystemExit('STOP: official RPC returned an error or missing result')
latest, pending = latest_doc['result'], pending_doc['result']
if int(chain_doc['result'], 16) != 4663:
    raise SystemExit('STOP: official RPC chainId is not 4663')
if not isinstance(latest, str) or not isinstance(pending, str) or int(latest, 16) != int(pending, 16):
    raise SystemExit('STOP: official latest/pending nonce missing or unequal; config not generated')
cfg['starting_nonce'] = int(latest, 16)
cfg['eth_usd'] = str(quote)
cfg['eth_usd_upper_bound'] = str(quote * Decimal('1.1'))
cfg['eth_usd_sha256'] = sha_evidence[0]
cfg['eth_usd_asof_utc'] = (d / 'eth-usd-asof-utc.txt').read_text().strip()
reserve = (Decimal(cfg['reserve_factor']) * Decimal(sum(cfg['pair_counts']) * 2 * cfg['gas_hard_limit'])
           * Decimal(cfg['max_fee_gwei']) / Decimal(10**9) * Decimal(cfg['eth_usd_upper_bound']))
if reserve > Decimal(cfg['budget_usd']):
    raise SystemExit(f'STOP: worst-case reserve ${reserve} exceeds ${cfg["budget_usd"]}; do not reduce caps or pair counts')
cfg_path.write_text(json.dumps(cfg, indent=2) + '\n')
print(f'nonce_latest=pending={cfg["starting_nonce"]}')
print(f'ETHUSD={cfg["eth_usd"]}; upper_bound={cfg["eth_usd_upper_bound"]}; evidence_sha256={cfg["eth_usd_sha256"]}; asof_utc={cfg["eth_usd_asof_utc"]}')
print(f'worst_case_reserve_usd={reserve}; budget_usd={cfg["budget_usd"]}')
PY
sha256sum r011c-live-config.json
```

ETH 报价上界为 spot × 1.1；以 15 对、每对两笔、`gas_hard_limit=60000`、`max_fee=0.05 gwei`、`reserve_factor=1.2` 计算，预算 $1 要求 `eth_usd_upper_bound ≤ 9259.259259…`。超过时 runner/生成片段会 fail closed；不可改低 gas、reserve 或预算校验来放行。此阈值只是按最坏 gas 预留的数学上界，不是报价预测。

## 步骤 3：只读预飞

在 **Ohio** 确认步骤 2 刚生成的报价仍在 3600 秒有效期内，然后运行。runner 的 `--preflight-only` 查 canonical endpoint 的 chainId、空 code、pending nonce、最新块 base fee、estimateGas，并探测三路 endpoint；它在读取 signer key 之前返回，不签名、不发送。runner 自身即使 pending nonce 与配置不符也可能正常返回，因此下面的本地结果核对是硬闸门：若任何条件不满足，必须 STOP 并把输出交一级，不能执行后面的真钱命令。核对 `key_opened:false`、回显 `nonce` 等于 `starting_nonce`、EIRA 和 rh_official 均为 `identity=PASS` / `readonly_reachability=PASS`，BlockRazor 必须为 `identity=SKIPPED_SEND_ONLY` / `readonly_reachability=HTTP400_EXPECTED`；三路 `send_support` 均保持 `UNKNOWN`。BlockRazor 状态只表示特定只读方法拒绝并保持 warm socket，不构成发送能力证明。保存完整 stdout/stderr，交一级审阅。

预飞会向 EIRA 与 BlockRazor 发送只读 `eth_chainId` 请求，因此会按路径读取这两份 API credential；它不会读取 signer 的 `probe_key`。标准库满足预飞依赖；后续真钱运行的 `eth_account` / `eth_utils` 依赖应由用户先检查是否已安装，不要在预飞步骤擅自安装。

```bash
cd /home/ubuntu/ohio_research/r011c
set -euo pipefail
timeout 120 python3 /home/ubuntu/ohio_research/r011c/r011_send_prepare.py --live --ack-live-risk --preflight-only --config-file /home/ubuntu/ohio_research/r011c/r011c-live-config.json 2>&1 | tee preflight-output.txt
python3 - <<'PY'
import json
from pathlib import Path
d = Path('/home/ubuntu/ohio_research/r011c')
cfg = json.loads((d / 'r011c-live-config.json').read_text())
out = json.loads((d / 'preflight-output.txt').read_text())
routes = out.get('routes', {})
if (out.get('status') != 'READ_ONLY_PREFLIGHT' or out.get('chainId') != 4663
        or out.get('key_opened') is not False
        or out.get('nonce') != cfg.get('starting_nonce')
        or set(routes) != {'eira_az3', 'blockrazor_us', 'rh_official'}
        or any(not isinstance(r, dict) or r.get('send_support') != 'UNKNOWN'
               for r in routes.values())
        or any(routes[n].get('identity') != 'PASS' or routes[n].get('readonly_reachability') != 'PASS'
               for n in ('eira_az3', 'rh_official'))
        or routes['blockrazor_us'].get('identity') != 'SKIPPED_SEND_ONLY'
        or routes['blockrazor_us'].get('readonly_reachability') != 'HTTP400_EXPECTED'):
    raise SystemExit('STOP: preflight result mismatch; do not run live command')
print('preflight_gate=PASS; send_support remains UNKNOWN')
PY
```

R020 已知限制：若之后的真实对账遇到 receipt gas 校验失败，runner 在 `CANONICAL_WINNER` 后不会记 `SETTLED`，nonce 保持锁定，必须人工对账；配置必须显式带 `gas_hard_limit=60000`，省略时默认 21001 会导致 L1 gas 分量大于零时无法启动。

## 待一级审预飞输出后才可执行（本包不构成真钱授权）

只有一级审阅预飞输出并另行放行后，用户才可考虑在 Ohio 执行下列命令。每次使用全新 `task-run-id`，并跨运行复用固定 journal ledger；先确认同一 EOA nonce 没有未解决记录。若 `timeout 900` 以 124 中断运行，保留 journal 与 UNKNOWN reservation / nonce 锁供人工对账，不能清 ledger 或自动重跑。当前没有真钱执行授权。

```bash
cd /home/ubuntu/ohio_research/r011c && timeout 900 python3 /home/ubuntu/ohio_research/r011c/r011_send_prepare.py --live --ack-live-risk --config-file /home/ubuntu/ohio_research/r011c/r011c-live-config.json --journal-file /home/ubuntu/ohio_research/r011c/journal-r011c-live.jsonl --task-run-id r021-user-run-$(date -u +%Y%m%dT%H%M%SZ)
```
