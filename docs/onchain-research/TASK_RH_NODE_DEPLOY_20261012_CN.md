# 任务：在 AWS Ohio（us-east-2）az2 部署 Robinhood Chain Nitro 全节点，并给新实盘机提供内网 RPC 与 feed 中继

> 下发：一级主脑，2026-10-12 ~16:40Z。执行：独立 agent（用户转交）。用户负责在 AWS 控制台创建实例和磁盘；agent 负责机内部署、同步、内网开通和验收。
> 参考上次部署（10/05，已终止）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot-artifacts/ops/node/NITRO_NODE_DEPLOY_RECORD_20261005_CN.md`，配置原件 `…/ops/node/deploy_20261005/`（systemd 单元、防火墙脚本、快照流式下载脚本、L1 代理源码）。**先读这两处再动手。**

## 1. 目标
1. 在 **us-east-2 的 az2（use2-az2，与新实盘机同一可用区）** 运行 Robinhood Chain（chainId 4663）Nitro 全节点，**链数据放 EBS，机器 Stop 后不丢**。
2. 同步追平链头。
3. 只对新实盘机开放内网 RPC（HTTP 8547 / WS 8548）和 feed 中继（9642），公网一律不开。

## 2. 机器与磁盘（用户在控制台创建，agent 核对）
| 项 | 值 |
|---|---|
| 实例 | **i4i.2xlarge**（8 vCPU / 64 GiB），Ubuntu 24.04 LTS，us-east-2 **az2**，与实盘机**同一 VPC 和子网** |
| 系统盘 | EBS gp3 **100 GB**（系统、docker、密钥文件、日志、systemd） |
| 链数据盘 | EBS gp3 **2 TB**，挂载 `/data`（fstab 用 UUID + `nofail`）。**同步期间** IOPS 16000、吞吐 1000 MB/s；追平并稳定 24 h 后降回默认（3000 / 125）以省钱 |
| 实例自带 NVMe（约 1.7 TB） | **临时盘，Stop 即清空**。不放链数据；可留空，或只作可丢弃的缓存 |
| 弹性 IP | 不需要（内网访问即可）；出网用实例默认公网 IP |
| 费用参考 | 实例 \$0.686/h ≈ \$16.5/天；2 TB gp3 平时约 \$5.5/天，高性能档约 \$8.7/天；系统盘约 \$0.3/天 |

## 3. 网络与安全
- 新实盘机：公网 18.188.1.151，**私网 172.31.17.139**，主机名 ip-172-31-17-139（use2-az2）。SSH：`ssh -i ~/.ssh/aws-rh.pem ubuntu@<节点IP>`（与实盘机同一 key，用户确认）。
- **安全组**：入站只开 ① 22/tcp 给用户指定的来源（或只走 Tailscale）；② 8547–8548/tcp 和 9642/tcp，来源 = 实盘机的安全组（或 172.31.17.139/32）。其余全部拒绝。
- **主机防火墙**（与安全组双层）：8547 / 8548 / 9642 只放行 lo 和 172.31.17.139，其余 DROP（沿用上次的 `nitro-firewall.service`，改 IP 即可）。
- RPC 只绑私网地址或 0.0.0.0 + 防火墙；**不得**对公网开放 RPC 或 feed 中继。验收时要从外网实测端口不通。
- 可选：装 Tailscale 便于运维（不替代安全组）。

## 4. Nitro 节点配置要点
- 镜像：`offchainlabs/nitro-node`，版本与所用快照的构建版本匹配（10/03 快照是 v3.12.1-rc.2 构建；若有更新的快照，用其对应版本）。docker `--network host`，systemd `nitro.service` 开机自启。
- 链配置：`robinhood-chain-info.json` / `robinhood-genesis.json`（从官方获取并核 sha256，上次为 cf6c0aa2… / 353e6f64…），`--execution.caching.state-scheme=path`（与 Full-path 快照匹配），`--node.staker.enable=false`。
- **快照**：先查官方是否有**比 10/03 更新**的 Full-path 快照（越新同步越快；从 10/03 起追约需 25 h）。边下载边 `tar x` 解到 `/data`（不落暂存文件），逐段核对 sha256。上次 967 GB 两段，8 并发约 40 min。
- **官方 feed（硬约束，曾因多连接被封 IP）**：
  - 节点是**全队唯一**的官方 feed 连接：`--node.feed.input.url` **只配一个**官方 feed URL（不要再配"主 + 延迟"双连接）。
  - 断线重连退避 ≥300 s（`--node.feed.input.reconnect-initial-backoff` / `reconnect-maximum-backoff` 等相应参数），任何时刻并发 1。
  - 启用 `--node.feed.input.rest.enable`，断档用 REST 回补。
- **feed 中继输出**：`--node.feed.output.enable`，端口 9642，只给实盘机用（防火墙同上）。
- **L1（以太坊）执行 RPC**：免费公共端点不可用（见上次记录）。沿用本机 L1 轮询代理 `l1_rr_proxy`（`http://127.0.0.1:8645`，源码在 deploy_20261005 / 分支 `r20/node-lat-compare` e3689d6）。key 从 U26D `~/.config/ats/secrets.env` 取 **ATS_ALCHEMY_KEY1 和 KEY3**，复制到节点 EBS `/home/ubuntu/node/secrets/l1_alchemy_keys.env`（目录 0700、文件 0600）。**不要用 KEY2**（另一条研究线的额度快到硬停线）。每个 key 每 UTC 日 CU 上限 600k，`/stats` 计量，每天报一次用量。
- beacon：`https://ethereum-beacon-api.publicnode.com`（免费）。
- 调优参考上次：database-cache 8192 / trie-clean-cache 8192 / snapshot-cache 4096 / persistent.handles 4096 / GOGC=200。

## 5. 硬性约束
1. **密钥**：只用文件或环境变量引用，不进命令行、代码、日志、文档。
2. **不得**动新实盘机 18.188.1.151 上的任何进程、配置或文件（那里有在跑的录制和实盘组件）；只允许从实盘机做第 6 节的**只读**连通性测试。
3. **不得**从节点以外的任何机器连接官方 feed；节点自身 feed 连接遵守第 4 节的限制。
4. 实盘引擎改为读节点（切换）**不在本任务范围**：由一级主脑负责，并须用户确认。
5. Terminate 实例前必须经用户确认（EBS 链数据会随之丢失或需另行保留）。
6. 未经用户同意，不新增任何付费服务。

## 6. 验收（逐条附原始输出）
1. `lsblk` / `df -h`：`/data` 在 2 TB EBS 上，fstab 用 UUID。
2. 快照版本、来源、sha256 核对结果；节点启动块号与当时链头。
3. **同步完成判据**：节点 `eth_syncing=false`，且 `eth_blockNumber` 与官方公共 RPC 相差 ≤2 块，持续 10 min；写明追平时刻。
4. **从实盘机只读测**：`curl http://<节点私网IP>:8547` 的 `eth_blockNumber` / `eth_chainId`（0x1237）；WS 8548 订阅 newHeads 收到 ≥10 块；9642 feed 中继能连上并收到消息（测完即断）。
5. **公网不通证明**：从实盘机以外的公网地址测 8547 / 8548 / 9642 超时或拒绝。
6. **Stop 不丢证明**（追平后、征得用户同意再做一次）：Stop → Start 后节点从原块号继续，无需重新下载快照。
7. 一致性抽查：随机 20 个块的 hash、或 20 个池子的 `slot0`，与官方公共 RPC 比对一致。
8. 费用与资源：nitro CPU / 内存、`/data` 用量、L1 代理当日 CU、实例与 EBS 每日费用。

## 7. 交付
- 部署记录 `mev-bot-artifacts/ops/node/NITRO_NODE_DEPLOY_RECORD_20261013_CN.md`（格式同 10/05 那份）：实例 ID、AZ、私网 IP、安全组 ID、磁盘卷 ID 和规格、镜像版本、快照、启动 / 追平时间、所有验收输出、每日费用。
- systemd 单元、防火墙脚本、L1 代理配置（不含密钥）放 `…/ops/node/deploy_20261013/`。
- 交付后通知一级主脑：节点私网 IP、8547 / 8548 / 9642 可用、追平时刻。随后由一级安排实盘机切换（须用户确认）。
