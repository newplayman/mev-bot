# T-005 离线 Rust 解码微基准

仅 Mac 离线审计，不连接节点或 feed，不签名或发送交易。
计时包含 JSON/base64/batch/RLP、公开签名恢复、hash 与字段构造；不含文件读写、预热、输出和返回值析构。已核验 264 块 hash/顺序与 180 笔字段。未知协议、type1 向量及完整生产适配未闭合。

从原件重建忽略的 data：`python3 prep_dataset.py`（目前路径指向本次外置盘工作区）。
构建：`CARGO_BUILD_JOBS=1 cargo build --offline --locked --release`。
测试：设置 `T005_REF_PATH` 指向报告中的 `reference_180_normalized.json` 后执行 `cargo test --offline --locked`。
从本 crate 目录执行 release binary，并以 `OUT_DIR` 指向外置盘输出目录。默认 5 轮预热、30 轮计时；原始数组与参数在 result.json。计时不可外推为节点前向净提前。

父级结论与复跑证据在 artifacts/ops/t2/feed/REPORT-T005.md；worker 的自动 DELIVERY 文本不等于验收。
