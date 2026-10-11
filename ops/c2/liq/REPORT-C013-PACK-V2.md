# REPORT-C013-PACK-V2（c2-liq，闸门定稿 + UA sidecar 部署包 v2，新机 18.188.1.151，2026-10-11T23:0xZ）

结论：**[DONE] 部署包 v2 就位，未连 feed**；FEED_FROZEN 保持、新机无 feed 进程；首连仍待 10/13 终判通过 + 用户当轮授权。
- 代码定稿（分支 c2liq/feedguard-mock）：9bc5566b = C011 defd746c + 二级小修 `BACKOFF_BASE_SECONDS = 300.0`（feed_conn_guard.py:48，不靠环境变量）+ 测试（新增 `test_default_backoff_base_is_300s_tier1`；机制类旧测试显式设基数 30）。复跑 pytest（guard / mock / recorder / sidecar_provider）88 passed、2 skipped；cargo 17 passed。握手 UA = `rh-feed/1.0`（ws.rs:9）。
- sidecar（C013，agy）：离线交叉编译 aarch64-unknown-linux-musl（Homebrew rustc 1.93 + `-Z build-std` + zig cc/linker，`CARGO_NET_OFFLINE`，方案复用 R040 旧构建）；二进制 SHA256 `4e935986ce27694fcf037d76450897040dc3a275ce3e9036543278dce5c8bb25`，`file` = ARM aarch64 静态 stripped，strings 含 `User-Agent:` 与 `rh-feed/1.0`；构建说明 `codex-t2/c2liq/sidecar-ua-9bc5566b/BUILD.md`。
- 部署包 v2：`~/ohio_research/r046-feedguard-9bc5566b-20261011T2300Z/`（由 6ea9f29a 包复制，新目录，旧包与证据不改；脚本 `ops/c2/liq/feedguard/fg_build_v2.py`）：
  - recorder-pack / trigger-pack：feed_conn_guard 7d779531→fe7d9e35、r046_runtime d4699bf0→4a7f70f0、sidecar（recorder 1b7e6483 / trigger d57e712f）→ 4e935986。
  - SHA 钉：controller `BINARY_SHA` → 4e935986、RECORDER_PACK/RUN → v2 目录（1e962b62→…→300bb8d1）；recording-acceptance runtime / binary 钉更新（原件 .orig 保留，注明首连时重新验收）；deployment-manifest 重算 5 项（89715cd5…）。
  - 核验：controller `verify_manifest` 6 项全 true、0 failures；包内 `BACKOFF_BASE_SECONDS=300.0`，序列 [0,300,600,600]；`feed_conn_guard status` → banned=null、ledger 默认路径；无 r040-rust-feed / r046_runtime 进程。
- 首连前一级需执行（不在本次范围）：顾问 ①–④、移除/改写 FEED_FROZEN、首连单连接只读 10 min 观察。
