[DONE] C3 离线软件交付；生产状态仍为 NOT_READY

- 冻结分支 `liq/l1-c3`，SHA `f093d798644b645e3c390e2d1dd674ce0e7b9336`，tree `706d80d32abe0e2cd6614372f39a7d11a409579f`；merge parents 为 `b685ee375a158d724a44bb37f9e491f8a2cd396f` 与 runner `cb8355393003e22cf3f815c3d6e1836f3f845321`。
- 冻结后 `git status --short --branch` 仅显示 `## liq/l1-c3`；相对base无删除文件。旧 `start --event` 继续零IO硬拒，新入口为持续 bounded `continuous-start`；fake runner验证自动启动只读 adapter、f09 clock observer、Coinbase ETH-USD refresher，三者就绪才启runner，结束时回收子进程。
- Quote refresher按受pin的Coinbase public ETH-USD源35秒独立刷新；缓存保留原response/hash、单位、TLS固定URL、接收时间与偏差校验，启动要求fresh；签名热路径只读fresh缓存，UNKNOWN/过期拒绝。Fake时间累计105秒的刷新测试通过。
- 镜像duration默认runner+300秒并复用失败退避脚本；clock observer用独立共享官方RPC限速器、5.37秒节奏，不改chrony。adapter设置1.5rps且runner前等heartbeat、adapter source_fresh和LEARNED时钟证明。
- Ohio补充探针由父执行，只读、显式 `RH-Liq-Shadow/1.0`，2026-10-09 11:51:49–51Z HTTP 200；chain 4663，latest block 84134863，timestamp 1791546710，RTT 2054.851ms。首个默认urllib UA曾HTTP 403，记录为已修复原因，不计成功。
- liq派生pool证据 `ops/t2/liq/T001/clock-rpc-derived-probe.json` SHA256 `e472bdf5c5de3d1393318c5ea804dce24fc5868d8dd39829454897714974d61f`；来源原始gen probe SHA `735cbd687976f16a0aefe0ebcbcd62af28e9d5d75f12b3e0fd7f90bc94eab042`，实际latest补充probe SHA `2d82b86f0851f11398ced4759159e562a3e97df11065a5a85ab427e102a1a46c`。它只补 `rh_official` 的 `eth_getBlockByNumber latest,false`实测；本地normalizer/loader接受clock capability，未发网络请求。运行使用需一级外部pin该派生文件SHA。
- 定向命令：六套 operator/CLI/RPC/USD quote/continuous launch/runner pytest，`76 passed in 6.65s`；`py_compile`、三脚本 `bash -n`、`git diff --cached --check`通过。实际离线 `operator_cli commands` 输出 `/Volumes/My Passport/Local-Migrations/codex-t2/tmp/l1-c3-commands-zero-send-final.stdout`，SHA256 `dcb68c8fd49660f129b9b81bcf9027274e1bd530e2f3a51b158bff88b0ff2adf`，状态 `OFFLINE_REVIEW_ONLY`、`broadcast=false`、`network_access=false`，包含部署、executor原生ETH gas充值及continuous启动命令草稿。
- 本代理本轮外部RPC=0、SSH=0、用户密钥读取=0、签名/真钱发送=0；真实探针由父另行执行且仅两次只读请求。
- 生产放行仍NOT_READY：派生pool SHA/Level-1 route manifests须外部审核绑定；需确认当前持续T8/Ohio adapter输入 freshness、C2证据/预算状态和LIVE_STOP；真实executor凭据/报价源仅由用户运行环境引用；BlockRazor route只有按一级pin和用户token引用配置后可用。不得把offline fake/本地验证当实盘就绪。部署/充值/启动真实命令仅用户在一级与用户批准后执行。
