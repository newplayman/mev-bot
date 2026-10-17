# T682 真实T677 import收口

仅T682 `import_perf_only.py` 与 `test_perf_execution_materials.py` 相对T681有差异；receiver按原字节复制。没有修改T672/T677源码、harness、config、policy或包。`T681-T682-minimal.diff`仅含这两个文件。

正式Linux helper的required runtime根为`eth_utils`、`Crypto`，按原perf harness→r7 imports路径实际导入验证。`eth_account`只作为lazy signer-only metadata记录，不在perf-only import阶段强制加载。每个实际加载的受支持第三方distribution根均记录module path和file SHA；要求模块路径真实可读，冻结perf模块路径必须等于固定bundle的`perf_cursor.py`且SHA与T677 harness相同。正式入口仅接受固定解释器、固定bundle和Linux aarch64 CPython 3.14.4；测试seam不进入CLI。

回归在Mac本机fresh `python3 -B -c` 子进程导入原T677 bundle的真实`perf_cursor.py`，再把真实module object与该子进程`sys.modules`交给同一个`verify_loaded`验证路径。子进程未预塞任何第三方假模块，模块名不是`__main__`，不调`main/run`；T677自己的网络guard计数0。原始命令/CWD/白名单环境/输出SHA见`T677-REAL-IMPORT-COMMAND.json`。观测ABI是Darwin CPython 3.13.2 arm64，故只证明Mac真实import控制回归，不代表Ohio Linux。

本轮0 SSH/远程/RPC/密钥/钱包/锁账/初始化/运输/性能扫描。Linux实际import与perf argv仍DRAFT、待根审，不因本回归或T680 metadata变为Ohio可运行。
