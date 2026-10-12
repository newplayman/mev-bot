#!/bin/bash
until ! kill -0 33424 2>/dev/null; do sleep 30; done
/Volumes/My\ Passport/Local-Migrations/codex-t2/bin/t2-notify "[DONE] NDS 执行器(agy medium)已退出，待c2-nevm验收"
