# G024MF 真实 fixture 导航

本索引由 `tools/onchain_research/find_g024_fixtures.py` 离线生成；输入限外置盘 `gen/{g024,g024b,g024c,g018,g023}`。
已接收原结果在外置 `gen/g024mf/accepted-rev1/`，父修后复跑在 `gen/g024mf/parent-replay/`：`pairs.json`、`sha256_manifest.json`、`scan_summary.json` 和逐源字节副本。

- 扫描 2,181/2,181 个 JSON；发现 41 个含完整交易 dict 的 block 响应，2,241 个 receipt txHash，9 个 txHash 精确 join；0 个文件未覆盖。
- 每个 pair 保留完整源响应原始字节副本，manifest 列源路径、源 SHA-256、副本路径及副本 SHA-256。
- 普通成功交易：Berachain `0x32307dcd7ae1250ef016d258693ddcff1c97416bc10bc2987e683254abe853f4`。
- 失败样例：Berachain `0x6071397985bafb2222f2449731e70289a12e604c250c0f50cfd5ab05c2676e0d`；另含 `0xe6d7bbc421e13c4f25396276fd456bf569d5abd48334d0d8dbc0fc40a5d86572`。
- 原“未找到闭环候选”撤回：kind条件导致候选分支不可达；父修一行后复跑2182文件/41完整块/9 join，找到Berachain `0x3a398be4dbf4c4ef177dba9ea9dbe6869adbae8b33ffb4be56b802e860313051`，只为Swap+Transfer候选，完整闭合UNKNOWN。
- 事件 topic0 由运行时 Ethereum Keccak 计算：Swap V2、Swap V3、Transfer；见 `pairs.json`。
- 有界范围：至多 2,500 JSON；目标五目录中发现 2,181 个。扫描只识别当前源文件形态，无法证明外置盘其他目录或非 JSON 输入不存在样本。

> 二级验收附注：原c3a24159只接收三真实样例来源；输出改到外置盘，不合入仓库gen数据与旧残留副本。父小修输出路径及候选选择，8份源副本SHA与新增候选身份匹配过；未第三审G024M、不补采、不将候选冒可执行套利或净利。
