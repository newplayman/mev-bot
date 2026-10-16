[ESCALATE] T428 新授权极短A/B合并草稿已齐，交一级逐SHA审；未交用户、未改代码/生产账本、未重试。

- 草稿 ops/c2/liq/t428-smoke-new-scope-user-choice-20261016T091600Z/USER-CHOICE-DRAFT.txt，SHA 9a2c082615d364598d02a62d86d889294e0c0df3302219fe2ff2f9f23da13aab，正文5段。用户须选A(地址材料字段转换)或B(签名前地址/真实key_read/安全诊断窄修)并本人t2贴。
- 两方案共同账本最窄新范围已明示会改native_wei：只释放已证未submit该reservation，不消耗nonce，旧seq3/4/hash链/已付累计保留；不允许settle fee0、全局清UNKNOWN、重置累计、新建空账本。
- 包含非作者独审、18键、真实同CLI readonly、key stat、一级终审；只读对账终态追加本身也须一级审与t2持锁执行，追加后重飞，不以旧T420假绿。新唯一输出目录允许且只再1次smoke，仍3e13帽/原窗，proof10/17 00Z过期重建。
- T426已按撤销裁仅SIGTERM实际模型84723，libproc仅查此已知PID子代(0个)，退出已核；候选85源SHA全同(0改动)，仅副本/调查原件保留，不应用不续派、不计质量失败。
- seq4生产UNKNOWN保持原样。POSTHOC-lite/最小sender/TAX独审不受本窄修撤销影响。

补正：首版授权顺序把readonly放终态前会循环，首版保留作废；采用USER-CHOICE-DRAFT-v2.txt SHA 030e234eaf45445e0e15936d4c01605ba10d5239b1dac2bb4163d23dda557552，独审/18键/一级终态专项审→t2持锁对账追加一次→新readonly/key stat→一级最终审→最多1次smoke，账本阶段不签发。
