[DONE] Pocket split raw 对账

- 范围：只读 `.../onchain-research-data/gen/g002b/full7d_20261009T111300Z/manifest.jsonl` 与其 raw gzip；窗口过滤器相同，比较键为 `(lower(blockHash), lower(logIndex))`。
- 判据：子叶窗区间无缝覆盖父窗；子日志键并集与父响应键集逐项相等。下面 raw 路径均相对该目录的 `raw/`。
- 19,538 parent `20261009T111114858340Z_rh_pocket_eth_getLogs.json.gz`; children: `20261009T111118389871Z_rh_pocket_eth_getLogs.json.gz` (7,659), `20261009T111150623325Z_rh_pocket_eth_getLogs.json.gz` (11,879);完整、键集相同。
- 17,625 parent `20261009T111121045899Z_rh_pocket_eth_getLogs.json.gz`; children: `20261009T111131565199Z_rh_pocket_eth_getLogs.json.gz` (7,880), `20261009T111154952048Z_rh_pocket_eth_getLogs.json.gz` (1,749), `20261009T111158115758Z_rh_pocket_eth_getLogs.json.gz` (4,030), `20261009T111200634545Z_rh_pocket_eth_getLogs.json.gz` (3,966);完整、键集相同。
- 15,142 parent `20261009T111208477673Z_rh_pocket_eth_getLogs.json.gz`; children: `20261009T111216615851Z_rh_pocket_eth_getLogs.json.gz` (7,853), `20261009T111220225404Z_rh_pocket_eth_getLogs.json.gz` (7,289);完整、键集相同。
- 32,767 sentinel parent `20261009T111116636526Z_rh_pocket_eth_getLogs.json.gz`;其 6 个 Pocket children 即上述 7,880、1,749、4,030、3,966、7,853、7,289 日志叶窗；总数 32,767，完整、键集相同，没有 child >32,767 的截断证据。
- 复核命令（只读；替换/增加范围三元组即可）：
```python
import gzip,json
from pathlib import Path
D=Path('/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002b/full7d_20261009T111300Z')
M=[json.loads(s) for s in (D/'manifest.jsonl').read_text().splitlines()]
def K(r):
 with gzip.open(r['raw_path'],'rt') as f:return {(x['blockHash'].lower(),str(x['logIndex']).lower()) for x in json.load(f)['response']['result']}
for lo,hi,n in [(78265879,78267878,19538),(78267879,78268878,17625),(78268879,78269878,15142),(78267879,78269878,32767)]:
 p=next(r for r in M if r.get('split') and r.get('endpoint_alias')=='rh_pocket' and r.get('log_count')==n and r['from_block']==lo and r['to_block']==hi)
 c=[r for r in M if r.get('ok') and r.get('leaf_success') and r['from_block']>=lo and r['to_block']<=hi]; I=sorted((r['from_block'],r['to_block']) for r in c); cur=lo
 for a,b in I: assert a<=cur; cur=max(cur,b+1)
 A=K(p); B=set().union(*(K(r) for r in c)); print(n,cur==hi+1,len(A),len(B),A==B,len(A-B),len(B-A))
```
- 判断：Pocket 15k guard 对已测样本保守；若 `len>=cap` 时拆分，可考虑仅 Pocket 将触发阈值提高到 32,767，使 sentinel 仍拆分。只支持这些存档请求，不构成跨窗口/服务端通用保证；服务差异 UNKNOWN。官方 9k guard 未评估、不建议据此放宽。
