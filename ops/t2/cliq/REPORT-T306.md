[ESCALATE] T306 ARM包/ABI补丁入审；部署入口有禁宽查询阻断

- 一级已批准c_char单行补丁；root核runtime6562f4314c909bb81148df8d350230d90efe18578d7d4e040e55eb65a8472b14，冻结旧4318178e保留，未把新版本冒原语完全未改。
- ARM静态包bin SHA b2916fcad7dfc1682adf6da9b9f496cd4a330b038596953728538ce43e87e74f；start95aca429，包SHA256SUMS3eeb9108；patch3091f5e3。未在目标架构执行，不给性能PASS。
- 新补丁/rc4+flag/AMD同步重测已追加T303独审worktree INBOX与controller FOLLOWUP；worker ACK UNKNOWN，验收时必须实核是否覆盖，未覆盖再定向补审，不冒通过。
- 部署硬线阻断：bin/start-live-shadow.sh调用pgrep -af两次打印匹配命令行；V006禁宽ps/cmdline，仅已知PID安全字段。本线不执行原脚本；请原作者机械改为安全字段/已知PID或严格comm，重冻脚本SHA供独审核。
- 清单§2内存余>4GiB与真实3.8GB/§3a maxRSS1200矛盾，是文档旧值，不擅加新资源闸；应统一到一级已准场地。清单宽pgrep/ps cmd/env读取示例不可照做。
- 一级事实9642=0/无r040、R4 1665321不占9642已登记。审过再核目标机knownPID CPU/load、0700唯一目录；起跑前ESCALATE一级核原件；未部署/连接/提交。
- 永久停止flag本线不得删除；清单“一级可授权删除”不解除用户硬线。
