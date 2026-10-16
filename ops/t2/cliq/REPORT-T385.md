[ESCALATE] T385：D四模块部分实现，完整交易绑定/失败合同未过，第二次luna已派

2026-10-16T06:49:10.474353+00:00
T369实际69406自然exit0；最终v6，不取根目录旧v5 README/milestones。根540源码SHA0差，runtime6562f431/Cargo.lockba1c1886仍同，新D源码1379855d…；原release8 tests exit0、StageA storm1 test exit0。A类非作者审尚未做。
作者1000loopback metrics p50.854256/p991.313925ms，fdatasync p99.447409ms，热synthetic key p99.153834ms，只离线设备测；冷cache/生产盘/真实官方RTT均UNKNOWN，handshake n1 DEGENERATE。
根发现关键缺口：:1444–1451只对ASCII候选hash作k256签名，64B ECDSA signature直接传submit；:505–531 prepare_after_sign接受任意Vec并写intent，没有完整type2 decode/recover/逐字段绑定。假TLS ACK 64B签名blob不是有效Ethereum交易受理，原延迟只能算组件，不认完整candidate→真钱tx发送路径。
作者亦明列缺 idle-close预算/有界I/O超时/过期证书/partial write/slow ACK/torn intent/fdatasync fail/SIGKILL4x3/跨进程锁账本；部分错误HTTP/refusal已有真实loopback覆盖，组件数据留存，不宣称完整A1–A5过。
T386 codex luna xhigh第二次 actual50295已起：新ROOT最窄完整typedtx校验+EOA/chain/nonce/to/value/calldata/fee绑定/1sync，补遗漏合同并重测release1000。复用S原语逐字不改，真实新编码列新增A类审查面；新资金闸不放宽、仍unarmed/test-only，0官方连接/0真实key/0真实签发。
需一级补公开审批输入：生产host-submit主机账本精确路径与schema、已审rh_official route/SNI/auth引用、生产I/O timeout配置引用/值（不读密钥值）。未齐生产构造继续fail-closed；离线test-only合同不因此停等。
v31b真链布局已失败，集成状态实际WAIT_V31C_APPROVED_INTEGRATION，不能凭旧ACCEPT标签解封；不改v31c作者ROOT。若本次仍未闭环按v3交一级sonnet，禁止第三次luna。
证据 ops/c2/liq/t385-staged-v6-intake-20261016T064600Z/ROOT-T385.json 与保全源/原测试输出；新specSHA ba31ec33f3342c2a21b8cbd096079a8a24a023c7f88f0ead5329a4cfd78fe681。
