# C006 被动部署包

本包默认 `root_live_activation=false`。watcher、Mac 镜像器、Mac 事件桥均有独立 PID 文件、flock guard、45 分钟最长运行时间和 2026-10-16T23:59:59Z 硬截止；不配置 cron/systemd。

仅在独立复核确认 PROBE_STOP 不存在、来源可读、预算/共用 journal、配置与预飞 PASS 后，由根控会话执行 Ohio 激活：

```sh
cd /home/ubuntu/ohio_research/c006-timed-autofire
python3 -c 'import json; p="config.example.json"; d=json.load(open(p)); d["root_live_activation"]=True; json.dump(d,open("watcher.reviewed.json","w"),sort_keys=True); open("watcher.reviewed.json","a").write("\n")'
mkdir -p logs runs
nohup python3 watcher.py --config watcher.reviewed.json >logs/watcher.log 2>&1 < /dev/null & echo $!
```

Mac 侧（使用现有 SSH agent/key，不安装新密钥）镜像命令：

```sh
nohup python3 "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-c006-timed-autofire/ops/c2/liq/timed_autofire/mirror_daemon.py" --config "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-c006-timed-autofire/ops/c2/liq/timed_autofire/mirror.example.json" > "/Volumes/My Passport/Local-Migrations/codex-t2/tmp/c006-mirror.log" 2>&1 < /dev/null & echo $!
```

Mac 通知/回传桥（仅本机调用 t2-notify）：

```sh
nohup python3 "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-c006-timed-autofire/ops/c2/liq/timed_autofire/mac_event_bridge.py" --config "/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-c006-timed-autofire/ops/c2/liq/timed_autofire/bridge.example.json" > "/Volumes/My Passport/Local-Migrations/codex-t2/tmp/c006-bridge.log" 2>&1 < /dev/null & echo $!
```

上述命令是复核后的启动模板；当前 STOP 存在且时刻表来源不可读，禁止执行。被动包尚无 watcher/镜像/bridge PID。
