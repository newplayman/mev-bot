unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.

# C013：交叉编译带 UA 的 feed sidecar（aarch64 静态二进制，离线，不部署）

GOAL：从分支 c2liq/feedguard-mock 的 tip（9bc5566b：Rust 握手 UA `rh-feed/1.0` + 闸门默认退避 300 s）编译 `rust_liq_feed` 的 `r040-rust-feed` 二进制，目标 **aarch64 Linux、静态链接**（与新机现用 `ELF 64-bit LSB executable, ARM aarch64, statically linked, stripped` 一致）。交付二进制 + SHA256 + 构建说明，**不部署、不运行它连接任何网络**。

CONTEXT
- 工作树（当前目录）：`/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-c2liq-fgmock`（分支 c2liq/feedguard-mock，tip 9bc5566b）。crate 目录 `rust_liq_feed/`。
- Mac 工具：Homebrew rustc 1.93.0（`rustc --print sysroot` 只有 aarch64-apple-darwin 标准库，**没有 rustup**）、`~/.cargo/bin/cargo-zigbuild`。此前有人成功编出过 `/Volumes/My Passport/Local-Migrations/codex-t2/cargo-target-feed/aarch64-unknown-linux-musl/release/r040-rust-feed`（10-11 18:59 本地时间），方法未记录：先查清（例如 `CARGO_HOME=/Volumes/My Passport/Local-Migrations/codex-t2/cargo-home`、是否有独立 rust 工具链 / sysroot、`cargo zigbuild --target aarch64-unknown-linux-musl`），找到后复用；**不得**用 `rustup` 在线安装新工具链，除非在报告中说明无其他办法并只下载官方 rust-std（记录 URL 与 SHA）。
- 输出目录：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/sidecar-ua-9bc5566b/`（`CARGO_TARGET_DIR` 指向其下，不要覆盖旧的 cargo-target-feed）。`CARGO_BUILD_JOBS=2`。

VALIDATION
- `file` 输出为 aarch64 静态 ELF；`strings` 中含 `rh-feed/1.0`；SHA256。
- `cargo test`（Mac 本机目标）17 passed 仍成立（贴输出）。
- 若编不出，报告 [BLOCKED] 与原因（缺哪个 target std），不要绕过。

纪律：不连接任何 feed / websocket；不部署到任何主机；禁止删除。do NOT use run_in_background / background shells; run everything in the foreground and finish. 不要 git push；若改了构建配置文件才提交，message 以 `liq: C013 sidecar build` 开头。
DELIVERABLES：`/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/sidecar-ua-9bc5566b/r040-rust-feed` + `BUILD.md`（命令、工具链、SHA256、file / strings 输出）。
