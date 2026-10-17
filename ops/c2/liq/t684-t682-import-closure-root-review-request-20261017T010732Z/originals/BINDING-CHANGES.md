# T682 绑定字段变化

仅必要分类/执行证据字段变更；原T677 tar/config/policy SHA与T680 metadata原件/源行SHA、15条distribution metadata均保留。

- `DEPENDENCY-BINDINGS.json`：schema改为T682；required runtime根为`eth_utils,Crypto`；`eth_account`单列lazy signer-only；填入真实T677 Mac导入模块paths/SHA、ABI、stdout/stderr/rc、main/run/network证据；`actual_import`仅标Mac回归通过、Linux未执行；`ohio_runnable=false`。静态但该路径未观察到的`eth_account`/`sitecustomize`单列。metadata的15包及原始stdout/chunk/source-row SHA保持相同。
- `EXECUTION-BINDINGS.json`：schema改为T682、状态`COMPONENT_PENDING_ROOT_REVIEW`；仅更新import helper SHA/bytes、stdin-framed Linux DRAFT argv与本机回归原件索引；receiver SHA与T681相同；远端/运输/perf未执行。
- T677原包SHA、46成员delivery manifest、harness/config/policy SHA不变。
