# Ohio RH Nitro 节点备份（代码与配置部分，2026-11-27）
来源：AWS Ohio 节点 ubuntu@18.116.73.149（用户决定不保留该节点）。本目录只放代码/脚本/配置，已做密钥扫描（无 API key、私钥、带 token 的网址；URL 均为公开端点或本机地址）。

## 内容
- etc/systemd/system/：nitro.service（nitro-node v3.12.1-70fa99a 启动参数）、l1proxy.service、nitro-watchdog、nitro-firewall、feed-budget、relay-* 等单元。
- home/ubuntu/node/：l1_rr_proxy.py（L1 RPC 轮询代理）、bin/（看门狗、防火墙、快照脚本）、config/（Robinhood 链 chain-info 与 genesis）。不含 node/secrets/（L1 key 文件）。
- home/ubuntu/morning-r9x-20261127T043020Z/：最后一版发射工具包（r9x）。
- data/eipd/live-r7usdg-pkg19-ca939f21/：最后一版实盘脚本包（live_prep/live_start/live_stop/live_status/live_supervisor 等）。更早各版在 Mac 外置盘备份里。

## 不在 git 里的
- 私钥（owen1_key、sender1–4.key）：用户自行保管于本机 ~/rh-keys/。
- 账本、授权文件、运行日志与数据：只在 Mac mini 外置盘 /Volumes/My Passport/ohio-nitro-backup-20261127/（tier1/tier1.tar.xz sha256 db731a9a…，tier2 为各局运行目录）。
- 1.2T 链数据库：可重新同步，不备份。
