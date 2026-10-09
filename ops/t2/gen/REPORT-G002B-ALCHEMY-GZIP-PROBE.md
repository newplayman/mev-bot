[DONE] G002b Alchemy 引用与 Pocket gzip 只读验收

采样于 2026-10-09 11:49–11:50Z。只在子进程读取指定引用 `~/.config/mev-research/base_rpc.env`，不输出文件内容或变量值。文件存在，`RPC_RH_ALCHEMY_HTTP` 非空；通过共享 SQLite pacer 的 `rh_alchemy_lastresort` alias 发出一次 `eth_chainId`，预期 `0x1237`，HTTP 403，未取得 chainId。只记录状态码，没有保留响应体；这不能区分凭据、权限或提供方侧原因。探测失败后按共享 pacer 写入了 Alchemy alias cooldown，不影响 Pocket/官方端点。

Pocket 对同一个近头 10 块窗口重复 `eth_getLogs`（USDG/USDC/WETH 与抵押资产 8 地址，Transfer topic），间隔共享 alias `rh_pocket` 的 pacing：

- 请求 `Accept-Encoding: identity`：HTTP 200；响应未带 `Content-Encoding`，分块传输；响应体 16,328 bytes，解码后 16,328 bytes；26 logs；请求耗时 1,210.81 ms。
- 请求 `Accept-Encoding: gzip`：HTTP 200；响应同样未带 `Content-Encoding`，分块传输；响应体 16,510 bytes，解码后 16,510 bytes；26 logs；请求耗时 744.35 ms。
- 两响应的规范化 log-key（address、block、tx hash/index、log index、topics、data）数量均 26，SHA-256 均为 `61c017cb9d9be74b80ae22abe774c46d99ce45502ea14706f73853c73a7f40ab`。此小样本 key 一致；gzip 请求未获得 gzip 响应，故无压缩节省。耗时是单次观测，不能据此推断速度差。

选窗：`0x4b0029d`–`0x4b002a6`（10 blocks），取自当时 G002b 已成功的 Pocket 扫描分区。identity/gzip 两份完整请求、原始响应体与解码响应仅存于外置文件：

- Alchemy 状态：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/rpc_pool/g002b_alchemy_gzip_probe/alchemy_chain_id_20261009T114933Z.json`；SHA-256 `32337be261637752d380581d2714910f5b03dd4d32772ebe5beff9486a9b8e55`。
- Pocket 对照：`/Volumes/My Passport/Local-Migrations/onchain-research-data/gen/g002b_alchemy_gzip_probe/pocket_identity_gzip_20261009T115029Z.json`；SHA-256 `e91190ac21c9d8ae586b76fe551b7e9e60f3e8dc362c76c776e6ad71c3b946e2`。

执行记录：第一组 Pocket 对照请求已完成，但因输出目录路径拼错未落盘；随后用相同窗口重新请求并保存了上列配对证据。因此 Pocket 共发出两组 identity/gzip 对照、共 4 个只读请求，均由共享 pacer 限速。没有改代码、配置或运行中进程。
- 审计补充：隔离子进程变量提取方式/原命令未留在交付中，执行器无法可靠还原，方式UNKNOWN；不以此报告声称dotenv解析或未执行source/eval。未为追溯重读凭据或重复RPC；后续须仅解析指定变量并留非敏感代码/命令证据。
