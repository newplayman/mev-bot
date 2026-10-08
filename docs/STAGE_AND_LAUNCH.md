# T-007 影子实验节点部署与启动运行手册 (Stage and Launch)

本手册供下一级已授权操作员在目标节点执行真实串行实验（Phase A 基线 3023池 vs Phase B 扩展并集 3101池）。

## 1. 节点目录准备与配置部署

在目标节点执行（严禁在 /home/ubuntu/hotpath 写新文件，全部写入 /data/census_work）：

```bash
# 1. 创建工作目录
mkdir -p /data/census_work/t007_shadow_expansion/inputs
mkdir -p /data/census_work/t007_shadow_expansion/run
mkdir -p /data/census_work/t007_shadow_expansion/tools

# 2. 从已有输入源 /home/ubuntu/hotpath/t018_inputs_601901e86935 拷贝基础输入文件至工作区
cp /home/ubuntu/hotpath/t018_inputs_601901e86935/watchlist.json /data/census_work/t007_shadow_expansion/inputs/watchlist.json
cp /home/ubuntu/hotpath/t018_inputs_601901e86935/pool_whitelist.json /data/census_work/t007_shadow_expansion/inputs/pool_whitelist.json
cp /home/ubuntu/hotpath/t018_inputs_601901e86935/plan_config.json /data/census_work/t007_shadow_expansion/inputs/plan_config.json
cp /home/ubuntu/hotpath/t018_inputs_601901e86935/tax_cache.json /data/census_work/t007_shadow_expansion/inputs/tax_cache.json

# 3. 将本交付包中的扩展输入 extended78_watchlist.json 拷贝至工作区
# （由下一级部署脚本同步至 /data/census_work/t007_shadow_expansion/inputs/extended78_watchlist.json）

# 4. 同步工具脚本至 /data/census_work/t007_shadow_expansion/tools/
# 包括: t007_shadow_expansion_supervisor.py, t007_shadow_expansion_fillsim.py, 
#       t007_netmetrics_collector_adapter.py, node_experiment_bundle.json
```

## 2. 预飞 SHA256 强校验 (Fail-Closed)

在启动前必须先验证 SHA256，任何不一致立即退出：

```bash
cd /data/census_work/t007_shadow_expansion

# 1. 验证引擎二进制 (必须精准匹配 8c5c52dc...)
sha256sum /home/ubuntu/hotpath/t018_build_9c6884f0f1c923ffa84c197da8913b9856125939/rh-engine-shadow
# 期望: 8c5c52dc39d2d2132041c4fd41bf0a6256f118a1d2792acac9c3bf8107b941ab

# 2. 验证输入文件
sha256sum inputs/watchlist.json
# 期望: 83d328569691e28a01cb691333fb8534e8fcb17a939bf344cd2850e8e8125ea3
sha256sum inputs/pool_whitelist.json
# 期望: 73ac9f5ce3550e8bd3a6d0a7b65bd99bdb037211dd53d99298c35c59db9d0308
sha256sum inputs/plan_config.json
# 期望: bde4fd80e964a9c048f02768b24af46d63fb7a036fdea0dadeda9df09551f6ba
sha256sum inputs/tax_cache.json
# 期望: 69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc
```

## 3. 配套 18600 研究网关与守护检查

确保节点 18600 只读研究网关已运行且健康（严禁裸连 8547）：

```bash
# 检查 18600 端口可用性与区块滞后
curl -s -X POST http://127.0.0.1:18600 \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"eth_getBlockByNumber","params":["latest",false]}' | jq .

# 检查当前没有存活的竞争 rh-engine 进程
pgrep -fl "rh-engine" || echo "无竞争 engine，安全"
```

## 4. 启动串行监督器 (断联守护)

启动串行监督器，按顺序调度 Phase A (基线) 与 Phase B (扩展并集)，节点保证同一时刻最多 1 个 engine，nice 19：

```bash
cd /data/census_work/t007_shadow_expansion/run

nohup python3 /data/census_work/t007_shadow_expansion/tools/t007_shadow_expansion_supervisor.py \
  --config /data/census_work/t007_shadow_expansion/tools/node_experiment_bundle.json \
  --work-dir /data/census_work/t007_shadow_expansion/run \
  --fillsim-script /data/census_work/t007_shadow_expansion/tools/t007_shadow_expansion_fillsim.py \
  > supervisor.log 2>&1 &

echo "监督器已在后台启动，PID: $!"
```

## 5. 进度跟踪与日志监控

```bash
# 实时跟踪监督器事件流
tail -f /data/census_work/t007_shadow_expansion/run/supervisor_events.jsonl | jq .

# 查看当前阶段状态
cat /data/census_work/t007_shadow_expansion/run/supervisor_state.json

# 阶段日志查看
# Phase A:
tail -f /data/census_work/t007_shadow_expansion/run/phase_a/engine.log
tail -f /data/census_work/t007_shadow_expansion/run/phase_a/fillsim.log
# Phase B:
tail -f /data/census_work/t007_shadow_expansion/run/phase_b/engine.log
tail -f /data/census_work/t007_shadow_expansion/run/phase_b/fillsim.log
```
