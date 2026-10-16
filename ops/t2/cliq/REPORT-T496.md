[DONE] T496 cross-sender源依赖已补为必备；out-002精确命令差异已留档

UTC 2026-10-16T14:42:44.025109+00:00。原件 `ops/c2/liq/t496-cross-source-required-input-20261016T144243Z`。

- T1J14:40指出readonly#1漏create-closeout-archive，采信并保留失败原件，不按旧静态qualification PASS冒称全路径PASS。新必备输入原字节取旧T464包，SHA bc60e8e4396d4e5ec2c0f7c1ff7acd2c87efd5c4c667c57c9b2fe51c36f451ee（与cross-sender source_files一致），已归入REQUIRED-CROSS-SENDER-INPUTS清单。
- 新只读装配助手 `ops/c2/liq/bin/check-readonly-input-dependencies.py` 逐项校验source_files路径/普通文件/存在/SHA；2实测：原缺失包rc2 BLOCKED，完整原件包rc0 PASS。助手无网络/钱包/写文件；新清单已入模板，资金代码和410 manifest未改。
- EXACT-COMMANDS-READONLY002仅readonly out变002；原live argv数组逐字未动，两命令仍恰四差。复制补档与重跑由t2按T1J14:40裁自行操作，本线未操作实盘复制/未跑CLI/0RPC/key/锁/账本写/签发。
- 后续需按新实际readonly结果+key仅stat交终审，不复用#1或旧最终闸；bootstrap10/17 00Z到期不变。
