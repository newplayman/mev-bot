[DONE] T-008 b56d907503084faf38385ce893b8ceb151789ef3

按 INBOX 20:42Z 批准，int5 候选基线的 Linux release+live 二进制已在新目录构建并验收；实际路径与 SHA 已补入本地 T007-staging 草案。未部署或正常启动引擎/桥，不碰 rhlive/rh/P4 window、钱包/私钥/资金、nitro/生产服务。

## 实际产物

- 路径：`/home/ubuntu/hotpath/p4r2_b56d9075/bin/rh-engine`
- SHA256：`a5b104b82b27da0898ac3d0de8ba0d6dbc1fc59b3a290b9063a59b4d37d92bb1`
- 架构：ELF 64-bit Linux x86-64。
- 构建：`nice -n 19 cargo build --release --locked --features live`，独立 `CARGO_TARGET_DIR=/data/hotpath_target_p4r2_b56d9075`，TMPDIR 为本次新构建目录 tmp；实际 release build 1m22s、wrapper0。
- build-info 实际输出：`{"bin":"rh-engine","version":"0.1.0","profile":"release","opt_level":"3","test_bypasses_compiled":false,"features":["live"]}`。
- check_no_test_symbols：显式扫描本次单个 LIVE 二进制，35 patterns、0 violations、PASS、exit0。父级二次独立调用也通过。

源码来自 T007 最终 b56d9075 的已逐文件核验 archive，SHA256 `6f062cc9b572e9ebbe894fdfd98fc96e8b1af484c32415e511d54420c27fe1f1`；上传后 source.tar 校验 OK，不覆盖解包。新源码目录与独立target先确认不存在再创建，不复用 peer target。父级重新 ssh 核二进制/source SHA、ELF、--build-info、与独立target产物 cmp、符号扫描，全部通过：`T008-logs/parent-node-artifact-recheck.log`、`parent-artifact-validation.json`。build-info 本身没有 git SHA 字段，身份由包字节/构建路径/命令链确定。

首次非登录 SSH PATH 缺现有 Cargo，exit127、未编译；核实 `/home/ubuntu/.cargo/bin/cargo` 后只补 PATH，在同一获批目录继续构建，未重新覆盖解包。保留 `node-live-build-b56d9075.log`、`node-cargo-path-check.log`；成功日志 `node-live-build-b56d9075-resume.log`，对应确定性脚本 PREPARE_AND_BUILD_NODE_T008.sh / RESUME_NODE_T008_BUILD.sh。没有安装或更改工具链/系统配置。

## 草案更新与实际检查

`T007-staging/p4_go.draft.sh`、`p4_stop.draft.sh` 的引擎变量、DRYRUN 展示、embedded 校验及进程匹配全部改为上述实际 Linux LIVE 路径；go期望 SHA 为本次实际值。相对原 `ops/t2/p4/p4_go.sh`、p4_stop.sh 的两个最小 diff 已重生成，原基线哈希保持。只有本地草案改动，未改生产脚本。

三级和父级均实际跑七检查：bash-n两项0；go/window-only/stop DRYRUN三项0；普通go/stop均在任何副作用前78拒绝。原非DRYRUN无条件拒绝保留。证据：`draft-updated-validation.log`、`draft-updated-checks.json`、`parent-final-draft-check.log`、`parent-final-draft-checks.json`。保存的diff与正确label下重新生成输出完全一致，diff rc1为预期差异，见 `draft-diff-validation.log` 与 `parent-final-diff-validation-v2.json`。

验证工具历史失败如实保留：worker首次diff参数调用exit2；父级首次比较使用无label头导致exit1，七脚本检查已通过。统一为保存diff的a/b label后精确匹配；不涉及产品修复。汇总见 `commands-exits.json`。

说明与启动前检查清单已更新：`T007-staging/STAGING_LAUNCH_DRAFT_CN.md`、`T008-logs/WORKER_DRAFT_UPDATE_CN.md`。税缓存按原T007任务仍指向已核验B1471、SHA ace2664d…；C1524是新候选，结果另见 REPORT-T006-S.md，未自行替换或部署。真实生产manifest集合/落点/TTL及启停授权尚待未来准备；本草案不证明发布或实盘放行。

## 后续边界

int5 b56d9075 已由一级收为第二轮候选，blockfinal 尚未合入，本轮不等待它。未来 int5b 再按新提交/新目录构建及验收，不能复用本二进制身份。T-008 无待批动作，交付仅构建产物与本地草案。
