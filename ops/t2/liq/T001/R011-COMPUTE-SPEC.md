unattended, do not ask Proceed.
你是 t2-liq 新三级 R011B，luna medium，中文交付。仅本地实现与预飞，远端重活须等父明确gate且最早16:45Z C2收尾后。不得真钱/签名/钱包/私钥/~/rh/生产服务/任何feed、WSS、RPC连接，不删除文件目录，不改他branch；所有缓存/构建/临时数据仅外置盘。本 worktree新文件可原位修改；git add指名文件，英文commit，禁止全目录add。

用户R011B：在 Ohio 2vCPU，用已备份历史feed帧回放给现有引擎/热路径，测收到帧→quote/decision p50/p90/p99，对比T023c/int6历史；不以decoder耗时代替真实quote。本地输入 /Volumes/My Passport/Local-Migrations/node-backup-20261009/data_final/，以及 /Volumes/My Passport/Local-Migrations/codex-t2/tmp/liq-r009-latency-20261009T1428Z/initial-feed.raw、resumed-feed.raw.restored（length-prefixed websocket capture，含真实21个payload，嵌套 messages[].seq）。只读原数据，不解压删除原文件，不造frame/engine/state或补齐未知。

请先以 rg 在现有 tools/crates 与 docs/ops中定位真实 Rust/int6/T023c 离线engine热路径及历史metrics，外置原数据仅有界文件名/manifest取样，不整目录扫描海量body。写小而完整offline harness，真实执行engine hook需明确边界：parse/decode/state update/quote/decision，必要poolstate/dirtyevent映射/候选缺失写UNKNOWN/BLOCKED，不拿mock计算冒真实结果。可使用本地public-source fixtures进行网络禁止测试，不能自动删除fixture缓存。CARGO_TARGET_DIR=/Volumes/My Passport/Local-Migrations/cargo-target-liq，TMPDIR已外置。预飞≤45分钟，禁止无限编译；构建若需下载依赖先暂停报告，不联网。

Ohio 3.18.104.246 当前4.8GB空闲/disk83%，C2仍运行，16:45Z前不得SSH复制/执行CPU任务；本阶段不要SSH。给父CPU/文件size依赖预算与具体零网络命令，允许之后只到 /home/ubuntu/ohio_research/ 唯一研究目录，绝不触~/rh/节点18.191.158.48。远端只能已经编好的小可执行与有界输入，不在Ohio跑代码agent。

交付 ops/t2/liq/T001/r011-compute-REPORT.md 首标签≤40行；代码commit/clean、实际测试命令与输出、输入SHA、engine版本SHA、manifest/数据路径，任何缺失明确。尚未Ohio实际执行时p50/p90/p99必须UNKNOWN；不能宣称任务完成或延迟改善。给父发可执行的预飞结果，不自行开启远端阶段。
