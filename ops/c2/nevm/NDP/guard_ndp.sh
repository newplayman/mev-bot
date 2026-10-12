#!/bin/bash
until ! kill -0 80996 2>/dev/null; do sleep 30; done
T2_NAME=cnevm "/Volumes/My Passport/Local-Migrations/codex-t2/bin/t2-notify" "[DONE] NDP 执行器(agy)已退出，待c2-nevm验收"
