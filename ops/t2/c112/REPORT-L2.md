[DONE] L2 部署前校验脚本已写，未运行

- 新增 `tools/base_liq/sender/deploy_s1.py`：校验 B5 commit 为祖先、B6 源码/创建字节码 SHA pin、部署后 runtime 字节码（屏蔽 immutable）、owner 热钱包和 Morpho 地址。
- 主网部署须同时 `LIVE=true`、Base chain、当前主机 ID、唯一 allowlisted HTTPS RPC、key 文件 0600、`--deploy` 与显式 `--ack-user-final-contract`；key 仅按路径读取且不打印。
- 广播 RPC 单并发、4xx 停止、瞬时错误指数退避；发送请求无重试，避免不确定广播重复。
- 验证：脚本通过 `py_compile`；依指令未运行部署脚本、未访问 RPC、未生成或读取密钥。
- 上线前由 c2 在已审 B6 commit 编译并锁定三个 SHA 环境 pin；本机工作树的 Git 元数据不可读，脚本需在 c2 可读的仓库 checkout 验证 B5 ancestry。
