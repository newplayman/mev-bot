[BLOCKED] T525：AMD 缺可用的 aarch64 musl + Zig 缓存链

## 结论

- 按 T1J 16:11 的最小解冻范围核对了 v3.1d 冻结包与源码 pin。包内 6/6 项哈希通过；原编码器 `g2_calldata.rs` SHA256 为 `fa94e00f…d4224`，原交易运行时原语 SHA256 为 `6562f431…72b14`，`Cargo.lock` 经附录更正后的 SHA256 为 `8ae6f7c6…2c5140`。
- AMD 的 587 项冻结源清单全量校验通过。与接受包 255 项源码 pin 对齐后，255/255 哈希一致、无缺项或差异；另外 332 项在实际 Cargo crate 根之外。详见 [BASELINE-RECEIPT.json](</Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/evidence-t525-20261016T161741Z/prechange-baseline-lcw1m6kf/BASELINE-RECEIPT.json>) 与 [BASELINE-RECEIPT-ADDENDUM-001.json](</Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/evidence-t525-20261016T161741Z/prechange-baseline-lcw1m6kf/BASELINE-RECEIPT-ADDENDUM-001.json>)。初始收据保留原样；附录纠正其中一处 Cargo.lock SHA 录入错误，并更正缓存目录检索的范围描述。
- AMD `d3-111-claude` 上只有 x86_64 Rust target；`zig`、`cargo-zigbuild`、`aarch64-linux-musl-gcc` 均不可用。对已知 `/data2` 交叉构建候选目录和缓存归档做了定向文件名检查，未找到可用 Zig/musl 交叉链。依据“不下载、缓存不可用先报告”，停止在改码前。

## 证据

- 只读构建手册：`HANDOFF-V3.1d-CN.md` SHA256=`0c2e799514355491f30db31b7770c740f08953cdb71070c0d223b8a72e41d4df`。
- AMD 冻结清单 `out/SHA-v31d-final-src.txt` SHA256=`4e3584d6105809f04724eae098657f152895113974f2e8a4366f049d3c5f5446`；命令输出 `manifest_check_rc=0 entries=587`。
- 接受包 `SHA256SUMS` SHA256=`12661501e82bc97a9b1940f395cca4fa053ebdf0edec3f74efb2d30f1ec1f263`；`sha256sum -c SHA256SUMS` 输出 6 项 `OK`。
- 源 pin `SRC-SHA256-Mac-v31d.txt` SHA256=`25b75ebce129ed642ed06510d20d52d72302afc0904ceecf4929485d80d74f4b`，255 项校验通过；AMD/package-pin 对照输出 `common=255 mismatches=0 mac_only=0 amd_only=332`，额外项在六个 Cargo crate 根下均为 0。
- 原包构建记录为 `release --locked --offline -j2 --target aarch64-unknown-linux-musl`；记录版本 rustc 1.93.0、Cargo 1.93.0、Zig 0.17.0。原记录没有编译器二进制 SHA；收据单列了当前实测值，不将其冒充历史 pin。
- AMD 当前 `rustup target list --installed` 仅 `x86_64-unknown-linux-gnu`；版本工具与 SHA 及定向路径检查结果见收据。

## 未执行项

- 未改源码、旧 v3.1d ROOT、生产服务、账本或控制器目录。
- 未编译、未运行测试、未下载工具链、未访问 RPC/feed、未签名或发送。

## 下一步所需

- 提供 AMD 上现成 R044A Zig/musl 交叉工具链的精确路径；或由一级裁定是否可走符合要求的 Mac 受控 pipeline 与外置共享 target。路径或裁定到位后再继续 v3.1e 第一轮。

## 追加更正（__TIMESTAMP__）

追加核对确认 Cargo.lock SHA256 为 `8ae6f7c6f3c88a889e44a867dfce8bc12dbb5bff623a3cc1c373d7a7242c5140`，与 `SHA-v31d-final-src.txt:387` 及 AMD 源文件 `sha256sum` 一致。初始收据和附录 001 中的该值均为录入错误；两者均保留不覆盖，以 [BASELINE-RECEIPT-ADDENDUM-002.json](</Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/evidence-t525-20261016T161741Z/prechange-baseline-lcw1m6kf/BASELINE-RECEIPT-ADDENDUM-002.json>) 为准。

### 更正附注

上一段和附录 002 的 `__TIMESTAMP__` / `__UTC__` 是未替换的时间占位；实际追加时间为 `2026-10-16T16:29:20Z`。Cargo.lock 权威 SHA256 为 `8ae6f7c6f3c88a889e44a867dfce8bc12dbb5bff623a3cc1c373d7a7242c5140`，详见 [BASELINE-RECEIPT-ADDENDUM-003.json](</Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/evidence-t525-20261016T161741Z/prechange-baseline-lcw1m6kf/BASELINE-RECEIPT-ADDENDUM-003.json>)。
