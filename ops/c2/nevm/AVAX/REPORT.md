# Avalanche(43114) 6-Hour N-C Census Launch Report
- **Disk Free**: `Filesystem: /dev/sda2, Size: 196G, Used: 165G, Avail: 22G (89%), Mounted on /` (>15G OK).
- **Price Check**: `{"coins":{"coingecko:avalanche-2":{"price":10.351159132707497,"symbol":"AVAX","timestamp":1791860523,"confidence":0.99}}}`.
- **Endpoints Kept**:
  - `avax_official` (`https://api.avax.network/ext/bc/C/rpc`): rps 1.0, max_range 2048 (eth_getLogs & blocks; eth_getBlockReceipts auto-disabled).
  - `avax_publicnode` (`https://avalanche-c-chain-rpc.publicnode.com`): rps 1.0, max_range 1000 (eth_getBlockReceipts OK).
  - *Dropped*: `https://avax.drpc.org` (404), `https://1rpc.io/avax/c` (rejects eth_getBlockReceipts).
- **Window**: `avax_20261011_12_18` (chain 43114, 2026-10-11T12:00:00Z -> 2026-10-11T18:00:00Z, 21622 blocks).
- **Process PID**: `3823134` (`kill -0 3823134` OK, nice -n 10, ulimit -v 3145728).
- **First avax.log Lines**:
```
[avalanche] window blocks 97277059..97298680 (21622) 2026-10-11 12:00:00Z -> 2026-10-11 17:59:57Z
  stage1 chunk 1/6 logs so far 4623
  stage1 chunk 2/6 logs so far 9175
```
